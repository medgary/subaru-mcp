"""RPC-05..08 / A16: runtime configuration over real loopback clients."""

import asyncio
from datetime import UTC, datetime
from inspect import signature

import pytest
from ssm_policy_fixtures_tcp import simulator_policy

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.transport.tcp import TcpTransport


def registry(protocol):
    if protocol is Protocol.OBD:
        definitions = (
            ParameterDefinition(
                "rpm",
                "RPM",
                "",
                protocol,
                12,
                2,
                "rpm",
                "obd_pid",
                None,
                Priority.CRITICAL,
                10,
                "synthetic",
            ),
            ParameterDefinition(
                "coolant",
                "Coolant",
                "",
                protocol,
                5,
                1,
                "C",
                "obd_pid",
                None,
                Priority.CRITICAL,
                10,
                "synthetic",
            ),
        )
    else:
        definitions = (
            ParameterDefinition(
                "roughness_4",
                "Roughness 4",
                "",
                protocol,
                0xD9,
                1,
                "count",
                "identity",
                Capability(55, 4),
                Priority.CRITICAL,
                10,
                "synthetic",
            ),
            ParameterDefinition(
                "roughness_3",
                "Roughness 3",
                "",
                protocol,
                0xD8,
                1,
                "count",
                "identity",
                Capability(55, 5),
                Priority.CRITICAL,
                10,
                "synthetic",
            ),
        )
    return ParameterRegistry(definitions)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,code,ids,values,commands",
    [
        (Protocol.OBD, "6", ("rpm", "coolant"), (3500, 93), ("010C", "0105")),
        (
            Protocol.SSM,
            "6",
            ("roughness_4", "roughness_3"),
            (17, 0),
            ("A8000000D9", "A8000000D8"),
        ),
        (
            Protocol.SSM,
            "3",
            ("roughness_4", "roughness_3"),
            (17, 0),
            ("05A8000000D9", "05A8000000D8"),
        ),
    ],
)
async def test_live_switch_between_supported_parameters(
    protocol, code, ids, values, commands
):
    scenario = DiagnosticScenario("p0304_hot_load", protocol=code)
    scenario.advance(70)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port, timeout=1)
    driver = ElmDriver(wire)
    ssm = None
    closes = []

    try:
        await wire.connect()
        if protocol is Protocol.OBD:
            for command in ("ATE0", "ATL0", "ATS0"):
                await driver.command(command)
            obd = ObdClient(driver)
            catalog = resolve_registry(
                registry(protocol), obd_evidence=await obd.discover_evidence()
            )
            clients = {"obd_client": obd}
        else:
            ssm = SsmClient(
                create_ssm_transport(
                    driver, {"code": code}, policy=simulator_policy(registry(protocol))
                )
            )
            catalog = resolve_registry(
                registry(protocol), ssm_identity=await ssm.initialize()
            )
            clients = {"ssm_client": ssm}
        assert all(
            catalog.get(name).status is CapabilityStatus.SUPPORTED for name in ids
        )
        clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
        config = SessionConfig("runtime-tcp", protocol)
        executor = DiagnosticReadingExecutor(config, clock, **clients)
        tasks = build_schedule(catalog, protocol=protocol, start_ns=0)
        assert tuple(t.parameter.definition.id for t in tasks) == ids

        assert "catalog" in signature(TelemetryCollectionLoop).parameters, (
            "RPC-01: missing catalog keyword"
        )
        loop = TelemetryCollectionLoop(
            config, clock, executor, tasks[:1], catalog=catalog
        )

        async def initialize():
            assert wire.connected

        async def close():
            closes.append(True)
            if ssm is not None:
                await ssm.close()
            await wire.close()

        owner = DiagnosticSessionOwner(
            config,
            clock,
            loop,
            initialize=initialize,
            close=close,
            session_valid=lambda: wire.connected,
        )
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)
            assert isinstance(record, TelemetrySample)
            assert record.session_id == "runtime-tcp" and record.protocol is protocol
            if record.sequence == 0:
                assert server.commands == (*before, commands[0])
                assert owner.configuration_snapshot().revision == 0
                owner.request_reconfiguration(
                    (
                        PollingOverride(ids[0], enabled=False),
                        PollingOverride(ids[1], enabled=True),
                    )
                )
                assert owner.configuration_snapshot().pending
                assert loop.schedule()[0].parameter.definition.id == ids[0]
            else:
                assert owner.configuration_snapshot().revision == 1
                assert not owner.configuration_snapshot().pending
                assert tuple(t.parameter.definition.id for t in loop.schedule()) == (
                    ids[1],
                )
                owner.request_stop()

        await asyncio.wait_for(owner.run(publish), 5)
        assert [r.parameter_id for r in records] == list(ids)
        assert [r.sequence for r in records] == [0, 1]
        assert [r.value for r in records] == list(values)
        assert server.commands == (*before, *commands)
        assert owner.snapshot().state is SessionState.STOPPED
        assert closes == [True] and not wire.connected
    finally:
        if ssm is not None:
            await ssm.close()
        await wire.close()
        await server.close()
