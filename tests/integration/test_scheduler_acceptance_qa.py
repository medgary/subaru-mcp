"""Scheduler acceptance with configuration changes and independent sessions."""

import pytest
from test_scheduler_acceptance import STAMP, definitions

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.resolved_catalog import resolve_registry
from subaru_mcp.scheduler.configuration import PollingOverride, reconfigure_schedule
from subaru_mcp.scheduler.deadline import advance_deadline, next_wakeup_ns
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.scheduler.overload import select_next_fair
from subaru_mcp.scheduler.selection import select_next
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.telemetry.clock import ManualClock, finish_request, start_request
from subaru_mcp.telemetry.mapper import map_reading
from subaru_mcp.transport.tcp import TcpTransport


async def run_cycle(code, session_id):
    scenario = DiagnosticScenario("healthy", protocol=code)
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
            definitions(), obd_evidence=await client.discover_evidence()
        )
        tasks = build_schedule(catalog, protocol=Protocol.OBD, start_ns=0)
        original = tasks
        records = []
        for sequence in range(120):
            now = clock.monotonic_ns()
            overrides = {
                10: (PollingOverride("load", enabled=False),),
                30: (
                    PollingOverride("load", enabled=True, priority=Priority.CRITICAL),
                ),
                50: (PollingOverride("rpm", priority=Priority.LOW),),
                90: (PollingOverride("rpm", priority=Priority.CRITICAL),),
            }.get(sequence, ())
            if sequence == 5:
                with pytest.raises(ValueError):
                    reconfigure_schedule(
                        tasks,
                        catalog,
                        (
                            PollingOverride("load", enabled=False),
                            PollingOverride("c4", enabled=True),
                        ),
                        protocol=Protocol.OBD,
                        now_ns=now,
                    )
                assert any(t.parameter.definition.id == "load" for t in tasks)
            if overrides:
                tasks = reconfigure_schedule(
                    tasks, catalog, overrides, protocol=Protocol.OBD, now_ns=now
                )
            wake = next_wakeup_ns(tasks, now_ns=now)
            assert wake is not None
            clock.advance_ns(wake - now)
            selected = select_next_fair(tasks, now_ns=wake)
            assert selected is not None
            if sequence >= 100:
                assert selected is select_next(tasks, now_ns=wake)
            definition = selected.parameter.definition
            started = start_request(clock)
            reading = await client.read(definition.address)
            duration = 150_000_000 if sequence < 90 else 1_000_000
            clock.advance_ns(duration)
            record = map_reading(
                definition,
                reading,
                finish_request(clock, started),
                session_id=session_id,
                sequence=sequence,
            )
            assert record.monotonic_ns == wake + duration
            assert record.latency_ns == duration
            assert record.sequence == sequence
            records.append(record)
            updated = advance_deadline(selected, completed_ns=clock.monotonic_ns())
            assert updated.next_due_ns > record.monotonic_ns
            tasks = tuple(updated if item is selected else item for item in tasks)
        assert all(t.next_due_ns == 0 for t in original)
        assert catalog.get("load").definition.priority is Priority.HIGH
        assert all(r.parameter_id != "load" for r in records[10:30])
        assert any(r.parameter_id == "load" for r in records[30:])
        assert {r.parameter_id for r in records[:90]} == {"rpm", "load", "coolant"}
        empty = reconfigure_schedule(
            tasks,
            catalog,
            tuple(
                PollingOverride(t.parameter.definition.id, enabled=False) for t in tasks
            ),
            protocol=Protocol.OBD,
            now_ns=clock.monotonic_ns(),
        )
        assert empty == ()
        assert next_wakeup_ns(empty, now_ns=clock.monotonic_ns()) is None
        assert select_next_fair(empty, now_ns=clock.monotonic_ns()) is None
        assert len(server.commands) == 124
        return tuple(records), server.commands
    finally:
        await wire.close()
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
async def test_configuration_overload_recovery(code):
    first = await run_cycle(code, "first")
    second = await run_cycle(code, "first")
    assert first == second


@pytest.mark.asyncio
async def test_independent_protocol_sessions():
    first, first_commands = await run_cycle("3", "kline")
    second, second_commands = await run_cycle("6", "can")
    assert first_commands == second_commands
    assert {r.session_id for r in first} == {"kline"}
    assert {r.session_id for r in second} == {"can"}
    assert [r.value for r in first] == [r.value for r in second]
