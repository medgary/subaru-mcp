"""Final telemetry acceptance with independent sessions and clock correction."""

from datetime import timedelta

import pytest
from test_capability_acceptance import registry
from test_telemetry_acceptance import STAMP

from subaru_mcp.elm.driver import ElmDriver, ElmResponseError
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.telemetry.clock import ManualClock, finish_request, start_request
from subaru_mcp.telemetry.mapper import map_failure, map_reading
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, quality_of
from subaru_mcp.transport.tcp import TcpTransport


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_zero_missing_recovery_and_clock_correction(code):
    scenario = DiagnosticScenario("healthy", protocol=code)
    scenario.adapter.set_obd_payloads({12: b"\x00\x00"})
    server = SimulatorServer(scenario.adapter)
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
            registry(), obd_evidence=await client.discover_evidence()
        )
        definition = catalog.supported()[0].definition
        started = start_request(clock)
        reading = await client.read(12)
        clock.advance_ns(1_000_000)
        first = map_reading(
            definition,
            reading,
            finish_request(clock, started),
            session_id="one",
            sequence=0,
        )
        scenario.adapter.set_obd_payloads({})
        started = start_request(clock)
        with pytest.raises(ElmResponseError, match="NO DATA") as caught:
            await client.read(12)
        clock.set_utc(STAMP - timedelta(seconds=1))
        clock.advance_ns(2_000_000)
        missing = map_failure(
            definition,
            finish_request(clock, started),
            session_id="one",
            sequence=1,
            kind=FailureKind.NO_DATA,
            reason=str(caught.value),
        )
        assert wire.connected
        scenario.adapter.set_obd_payloads({12: b"\x0c\x80"})
        started = start_request(clock)
        reading = await client.read(12)
        clock.advance_ns(3_000_000)
        last = map_reading(
            definition,
            reading,
            finish_request(clock, started),
            session_id="one",
            sequence=2,
        )
        assert first.value == 0
        assert last.value == 800
        assert first.raw == ("410C0000",)
        assert last.raw == reading.raw
        assert missing.raw is None
        records = (first, missing, last)
        assert tuple(quality_of(r) for r in records) == (
            DataQuality.GOOD,
            DataQuality.MISSING,
            DataQuality.GOOD,
        )
        assert tuple(r.sequence for r in records) == (0, 1, 2)
        assert tuple(r.monotonic_ns for r in records) == (
            1_000_000,
            3_000_000,
            6_000_000,
        )
        assert tuple(r.latency_ns for r in records) == (1_000_000, 2_000_000, 3_000_000)
        assert missing.timestamp_utc < first.timestamp_utc
        assert server.commands[3:] == ("0100", "010C", "010C", "010C")
    finally:
        await wire.close()
        await server.close()
