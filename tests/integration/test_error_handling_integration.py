"""Session ownership acceptance through real diagnostic clients and TCP."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from ssm_policy_fixtures_tcp import simulator_policy
from test_capability_acceptance import registry

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError, ElmResponseError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.scheduler.model import build_schedule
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
from subaru_mcp.telemetry.clock import SystemClock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure
from subaru_mcp.transport.tcp import TcpTransport


@asynccontextmanager
async def session(protocol, code="6", fault=None, valid=True):
    scenario = DiagnosticScenario("p0304_hot_load", protocol=code)
    scenario.advance(70)
    index = 5 if protocol is Protocol.OBD else 7
    faults = FaultInjectionEngine(
        () if fault is None else (ScheduledFault(index, fault),)
    )
    server = SimulatorServer(scenario.adapter, faults=faults)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port, timeout=0.3)
    driver = ElmDriver(wire)
    client = None
    closes = []
    try:
        await wire.connect()
        if protocol is Protocol.OBD:
            for command in ("ATE0", "ATL0", "ATS0"):
                await driver.command(command)
            obd = ObdClient(driver)
            catalog = resolve_registry(
                registry(), obd_evidence=await obd.discover_evidence()
            )
            kwargs = {"obd_client": obd}
        else:
            client = SsmClient(
                create_ssm_transport(
                    driver, {"code": code}, policy=simulator_policy(registry())
                )
            )
            catalog = resolve_registry(
                registry(), ssm_identity=await client.initialize()
            )
            kwargs = {"ssm_client": client}
        clock = SystemClock()
        config = SessionConfig("acceptance", protocol)
        executor = DiagnosticReadingExecutor(config, clock, **kwargs)
        loop = TelemetryCollectionLoop(
            config,
            clock,
            executor,
            build_schedule(catalog, protocol=protocol, start_ns=clock.monotonic_ns()),
        )

        async def initialize():
            assert wire.connected

        async def close():
            closes.append(True)
            if client is not None:
                await client.close()
            await wire.close()

        owner = DiagnosticSessionOwner(
            config,
            clock,
            loop,
            initialize=initialize,
            close=close,
            session_valid=lambda: valid and wire.connected,
        )
        yield owner, scenario, server, wire, closes
    finally:
        if client is not None:
            await client.close()
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,code,value,command",
    [
        (Protocol.OBD, "6", 3500, "010C"),
        (Protocol.SSM, "6", 17, "A8000000D9"),
        (Protocol.SSM, "3", 17, "05A8000000D9"),
    ],
)
async def test_healthy(protocol, code, value, command):
    async with session(protocol, code) as (owner, _, server, wire, closes):
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)
            owner.request_stop()

        await asyncio.wait_for(owner.run(publish), 3)
        assert len(records) == 1
        assert isinstance(records[0], TelemetrySample)
        assert records[0].value == value
        assert records[0].sequence == 0
        assert server.commands == (*before, command)
        assert owner.snapshot().state is SessionState.STOPPED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False])
async def test_obd_no_data(valid):
    async with session(Protocol.OBD, valid=valid) as (
        owner,
        scenario,
        server,
        wire,
        closes,
    ):
        scenario.adapter.set_obd_payloads({})
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)
            if len(records) == 1:
                scenario.advance(1)
            else:
                owner.request_stop()

        if valid:
            await asyncio.wait_for(owner.run(publish), 3)
            assert isinstance(records[1], TelemetrySample)
            assert records[1].sequence == 1
        else:
            with pytest.raises(ElmResponseError, match="NO DATA"):
                await asyncio.wait_for(owner.run(publish), 3)
        assert isinstance(records[0], TelemetryFailure)
        assert records[0].kind is FailureKind.NO_DATA
        assert records[0].sequence == 0
        assert server.commands == before + ("010C",) * (2 if valid else 1)
        assert owner.snapshot().state is (
            SessionState.STOPPED if valid else SessionState.FAILED
        )
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault,error,kind",
    [
        (Fault(FaultKind.NO_RESPONSE), TransportTimeout, FailureKind.TIMEOUT),
        (Fault(FaultKind.DISCONNECT), TransportDisconnected, FailureKind.DISCONNECTED),
        (Fault(FaultKind.CORRUPTION), ElmProtocolError, FailureKind.PROTOCOL_ERROR),
        (Fault(FaultKind.TRUNCATION, size=2), TransportTimeout, FailureKind.TIMEOUT),
    ],
)
async def test_fatal_fault(fault, error, kind):
    async with session(Protocol.OBD, fault=fault) as (owner, _, server, wire, closes):
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)
            assert owner.snapshot().state is SessionState.RUNNING

        with pytest.raises(error):
            await asyncio.wait_for(owner.run(publish), 3)
        assert len(records) == 1 and isinstance(records[0], TelemetryFailure)
        assert records[0].kind is kind and records[0].sequence == 0
        assert server.commands == (*before, "010C")
        assert owner.snapshot().state is SessionState.FAILED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
async def test_fragmentation():
    async with session(Protocol.OBD, fault=Fault(FaultKind.FRAGMENTATION, size=1)) as (
        owner,
        _,
        server,
        wire,
        closes,
    ):
        before = server.commands

        async def publish(record):
            assert isinstance(record, TelemetrySample)
            owner.request_stop()

        await asyncio.wait_for(owner.run(publish), 3)
        assert server.commands == (*before, "010C")
        assert owner.snapshot().state is SessionState.STOPPED
        assert closes == [True] and not wire.connected


@pytest.mark.asyncio
async def test_active_cancel():
    async with session(Protocol.OBD, fault=Fault(FaultKind.NO_RESPONSE)) as (
        owner,
        _,
        server,
        wire,
        closes,
    ):
        records = []
        before = server.commands

        async def publish(record):
            records.append(record)

        task = asyncio.create_task(owner.run(publish))
        try:
            async with asyncio.timeout(2):
                while server.commands == before:
                    await asyncio.sleep(0)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not records
        assert server.commands == (*before, "010C")
        assert owner.snapshot().state is SessionState.STOPPED
        assert closes == [True] and not wire.connected
