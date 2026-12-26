"""Acceptance of the scheduler with real clients and virtual ECU time."""

from datetime import UTC, datetime

import pytest

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.scheduler.configuration import PollingOverride, reconfigure_schedule
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.overload import select_next_fair
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.factory import create_ssm_transport
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.telemetry.clock import ManualClock, finish_request, start_request
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, quality_of
from subaru_mcp.transport.tcp import TcpTransport

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def definitions():
    ssm = tuple(
        ParameterDefinition(
            f"c{i}",
            f"Cylinder {i}",
            "",
            Protocol.SSM,
            address,
            1,
            "count",
            "identity",
            Capability(55, 8 - i),
            Priority.CRITICAL if i == 4 else Priority.HIGH,
            10 if i == 4 else 5,
            "synthetic",
        )
        for i, address in enumerate((0xCE, 0xCF, 0xD8, 0xD9), 1)
    )
    obd = (
        ParameterDefinition(
            "rpm",
            "RPM",
            "",
            Protocol.OBD,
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
            "load",
            "Load",
            "",
            Protocol.OBD,
            4,
            1,
            "%",
            "obd_pid",
            None,
            Priority.HIGH,
            5,
            "synthetic",
        ),
        ParameterDefinition(
            "coolant",
            "Coolant",
            "",
            Protocol.OBD,
            5,
            1,
            "C",
            "obd_pid",
            None,
            Priority.LOW,
            1,
            "synthetic",
        ),
    )
    return ParameterRegistry((*ssm, *obd))


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize("name", ["healthy", "p0304_hot_load", "unsupported_parameter"])
async def test_ssm_scheduler(code, name):
    scenario = DiagnosticScenario(name, protocol=code)
    scenario.advance(70)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    client = SsmClient(
        create_ssm_transport(
            ElmDriver(wire),
            {"code": code},
            policy=SsmReadPolicy(definitions(), b"SIM", b"VIRT1"),
        )
    )
    clock = ManualClock(utc_start=STAMP)
    try:
        await wire.connect()
        catalog = resolve_registry(
            definitions(), ssm_identity=await client.initialize()
        )
        tasks = build_schedule(catalog, protocol=Protocol.SSM, start_ns=0)
        original = tasks
        supported = name != "unsupported_parameter"
        assert len(tasks) == (4 if supported else 3)
        records = []
        for sequence in range(60):
            now = clock.monotonic_ns()
            if sequence == 20 and supported:
                tasks = reconfigure_schedule(
                    tasks,
                    catalog,
                    (
                        PollingOverride("c4", target_hz=20),
                        *(PollingOverride(f"c{i}", target_hz=2) for i in range(1, 4)),
                    ),
                    protocol=Protocol.SSM,
                    now_ns=now,
                )
            wake = next_wakeup_ns(tasks, now_ns=now)
            assert wake is not None
            clock.advance_ns(wake - now)
            selected = select_next_fair(tasks, now_ns=wake)
            assert selected is not None
            definition = selected.parameter.definition
            started = start_request(clock)
            reading = await client.read_address(definition.address)
            clock.advance_ns(30_000_000)
            sample = map_reading(
                definition,
                reading,
                finish_request(clock, started),
                session_id="ssm",
                sequence=sequence,
            )
            assert quality_of(sample) is DataQuality.GOOD
            assert sample.latency_ns == 30_000_000
            assert sample.value == (
                17 if name == "p0304_hot_load" and definition.id == "c4" else 0
            )
            records.append(sample)
            updated = advance_deadline(selected, completed_ns=clock.monotonic_ns())
            assert updated.next_due_ns > clock.monotonic_ns()
            assert (
                updated.next_due_ns - selected.next_due_ns
            ) % selected.interval_ns == 0
            tasks = tuple(updated if item is selected else item for item in tasks)
        assert {r.parameter_id for r in records} == {
            t.parameter.definition.id for t in original
        }
        assert all(t.next_due_ns == 0 for t in original)
        assert catalog.get("c4").definition.target_hz == 10
        prefix = "05" if code == "3" else ""
        assert server.commands.count(prefix + "A8000000D9") == sum(
            r.parameter_id == "c4" for r in records
        )
        if supported:
            assert records[0].parameter_id == "c4"
            assert (
                next(t for t in tasks if t.parameter.definition.id == "c4").interval_ns
                == 50_000_000
            )
    finally:
        await client.close()
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize("disconnect", [False, True])
async def test_obd_scheduler(code, disconnect):
    scenario = DiagnosticScenario("p0304_hot_load", protocol=code)
    scenario.advance(70)
    faults = (
        FaultInjectionEngine((ScheduledFault(5, Fault(FaultKind.DISCONNECT)),))
        if disconnect
        else None
    )
    server = SimulatorServer(scenario.adapter, faults=faults)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    clock = ManualClock(utc_start=STAMP)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        catalog = resolve_registry(
            definitions(), obd_evidence=await client.discover_evidence()
        )
        tasks = build_schedule(catalog, protocol=Protocol.OBD, start_ns=0)
        assert len(tasks) == 3
        seen = set()
        for sequence in range(40):
            now = clock.monotonic_ns()
            wake = next_wakeup_ns(tasks, now_ns=now)
            assert wake is not None
            clock.advance_ns(wake - now)
            selected = select_next_fair(tasks, now_ns=wake)
            assert selected is not None
            definition = selected.parameter.definition
            started = start_request(clock)
            if disconnect:
                with pytest.raises(TransportDisconnected) as caught:
                    await client.read(definition.address)
                clock.advance_ns(150_000_000)
                failure = map_failure(
                    definition,
                    finish_request(clock, started),
                    session_id="obd",
                    sequence=sequence,
                    kind=FailureKind.DISCONNECTED,
                    reason=str(caught.value),
                )
                assert quality_of(failure) is DataQuality.ERROR
                assert failure.raw is None
                assert not wire.connected
                assert server.commands[3:] == ("0100", "010C")
                return
            reading = await client.read(definition.address)
            clock.advance_ns(150_000_000)
            sample = map_reading(
                definition,
                reading,
                finish_request(clock, started),
                session_id="obd",
                sequence=sequence,
            )
            assert quality_of(sample) is DataQuality.GOOD
            assert sample.value == pytest.approx(
                {"rpm": 3500, "load": 85, "coolant": 93}[definition.id], abs=0.2
            )
            seen.add(definition.id)
            updated = advance_deadline(selected, completed_ns=clock.monotonic_ns())
            assert updated.next_due_ns > clock.monotonic_ns()
            tasks = tuple(updated if item is selected else item for item in tasks)
        assert seen == {"rpm", "load", "coolant"}
        assert len(server.commands[4:]) == 40
    finally:
        await wire.close()
        await server.close()
