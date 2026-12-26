"""Read-only telemetry acceptance over independent simulator sessions."""

from datetime import UTC, datetime, timedelta

import pytest
from ssm_policy_fixtures_tcp import simulator_policy
from test_capability_acceptance import registry

from subaru_mcp.elm.driver import ElmDriver, ElmProtocolError
from subaru_mcp.exceptions import TransportDisconnected, TransportTimeout
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.resolved_catalog import resolve_registry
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
from subaru_mcp.telemetry.clock import ManualClock, finish_request, start_request
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, quality_of
from subaru_mcp.transport.tcp import TcpTransport

STAMP = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize("name", ["healthy", "p0304_hot_load", "unsupported_parameter"])
async def test_ssm_telemetry(code, name):
    scenario = DiagnosticScenario(name, protocol=code)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    client = SsmClient(
        create_ssm_transport(
            ElmDriver(wire), {"code": code}, policy=simulator_policy(registry())
        )
    )
    clock = ManualClock(utc_start=STAMP)
    records = []
    try:
        await wire.connect()
        catalog = resolve_registry(registry(), ssm_identity=await client.initialize())
        for step in range(8):
            if step:
                scenario.advance(10)
            for item in catalog.supported():
                started = start_request(clock)
                reading = await client.read_address(item.definition.address)
                clock.advance_ns(2_000_000)
                sample = map_reading(
                    item.definition,
                    reading,
                    finish_request(clock, started),
                    session_id="ssm",
                    sequence=step,
                )
                assert sample.raw == reading.raw
                assert sample.latency_ns == 2_000_000
                assert sample.timestamp_utc == STAMP + timedelta(
                    milliseconds=2 * (step + 1)
                )
                assert sample.monotonic_ns == 2_000_000 * (step + 1)
                assert quality_of(sample) is DataQuality.GOOD
                records.append(sample.value)
        expected = (
            []
            if name == "unsupported_parameter"
            else ([0, 0, 0, 0, 0, 2, 8, 17] if name == "p0304_hot_load" else [0] * 8)
        )
        assert records == expected
        request = ("05" if code == "3" else "") + "A8000000D9"
        assert server.commands.count(request) == len(expected)
    finally:
        await client.close()
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_obd_telemetry(code):
    scenario = DiagnosticScenario("p0304_hot_load", protocol=code)
    scenario.advance(70)
    server = SimulatorServer(scenario.adapter)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        catalog = resolve_registry(
            registry(), obd_evidence=await client.discover_evidence()
        )
        assert tuple(p.definition.id for p in catalog.supported()) == ("rpm",)
        clock = ManualClock(utc_start=STAMP)
        started = start_request(clock)
        reading = await client.read(12)
        clock.advance_ns(3_000_000)
        sample = map_reading(
            catalog.get("rpm").definition,
            reading,
            finish_request(clock, started),
            session_id="obd",
            sequence=0,
        )
        assert sample.value == 3500
        assert sample.unit == "rpm"
        assert sample.raw == reading.raw
        assert sample.latency_ns == 3_000_000
        assert quality_of(sample) is DataQuality.GOOD
        assert server.commands[3:] == ("0100", "010C")
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault,error,kind,quality",
    [
        (
            FaultKind.NO_RESPONSE,
            TransportTimeout,
            FailureKind.TIMEOUT,
            DataQuality.ERROR,
        ),
        (
            FaultKind.DISCONNECT,
            TransportDisconnected,
            FailureKind.DISCONNECTED,
            DataQuality.ERROR,
        ),
        (
            FaultKind.CORRUPTION,
            ElmProtocolError,
            FailureKind.PROTOCOL_ERROR,
            DataQuality.INVALID,
        ),
    ],
)
@pytest.mark.parametrize("code", ["3", "6"])
async def test_fault_telemetry(fault, error, kind, quality, code):
    scenario = DiagnosticScenario("healthy", protocol=code)
    faults = FaultInjectionEngine((ScheduledFault(5, Fault(fault)),))
    server = SimulatorServer(scenario.adapter, faults=faults)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port, timeout=0.1)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        catalog = resolve_registry(
            registry(), obd_evidence=await client.discover_evidence()
        )
        clock = ManualClock(utc_start=STAMP)
        started = start_request(clock)
        with pytest.raises(error) as caught:
            await client.read(12)
        clock.advance_ns(100_000_000)
        record = map_failure(
            catalog.get("rpm").definition,
            finish_request(clock, started),
            session_id="fault",
            sequence=0,
            kind=kind,
            reason=str(caught.value),
        )
        assert quality_of(record) is quality
        assert record.raw is None
        assert record.latency_ns == 100_000_000
        assert not wire.connected
        assert server.commands[3:] == ("0100", "010C")
    finally:
        await wire.close()
        await server.close()
