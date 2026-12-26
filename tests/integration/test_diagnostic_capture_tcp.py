"""Sprint 05.7 acceptance A10–A12 with real loopback diagnostic clients."""

import asyncio
from collections.abc import Callable
from importlib import import_module

import pytest
from test_collector_integration_final import (
    MS,
    TIMEOUT,
    DiagnosticSession,
    ObservedClockWaiter,
    cancel_and_join,
    command_table,
    diagnostic_session,
)
from test_runtime_polling_configuration_final import ObservedWaiter

from subaru_mcp.collector.model import SessionState
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    ScheduledFault,
)
from subaru_mcp.simulator.faults import FaultKind as SimulatorFaultKind
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import (
    DataQuality,
    FailureKind,
    TelemetryFailure,
    TelemetryRecord,
    quality_of,
)

ROUGHNESS = "roughness_4"


def make_capture(session: DiagnosticSession):
    capture = import_module("subaru_mcp.telemetry.capture")
    return capture.DiagnosticCapture(
        session_id=session.config.session_id,
        protocol=session.config.protocol,
        catalog=session.catalog,
        limits=capture.CaptureLimits(
            history_capacity=4, event_capacity=2, before_count=1, after_count=2
        ),
        rule=capture.ThresholdRule(parameter_id=ROUGHNESS, unit="count", threshold=8),
    )


def observe_publication(
    session: DiagnosticSession,
    capture,
    after_record: Callable[[TelemetryRecord], None] | None = None,
):
    records: list[TelemetryRecord] = []

    async def consume(record: TelemetryRecord) -> None:
        await capture.on_record(record)
        records.append(record)
        session.completed.append(record.sequence)
        if after_record is not None:
            after_record(record)

    return records, consume


async def run_with_capture(session: DiagnosticSession, capture, consume) -> None:
    try:
        await session.owner.run(consume)
    finally:
        capture.finish()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["6", "3"], ids=["ssm-can", "ssm-kline"])
async def test_a10_captures_roughness_window_on_both_ssm2_transports(code):
    ids = ("roughness_3", ROUGHNESS)
    commands = command_table(Protocol.SSM, code)
    expected = (commands[ids[0]], commands[ids[1]]) * 2
    async with diagnostic_session(
        Protocol.SSM, code, initial_ids=ids, waiter=ObservedClockWaiter()
    ) as session:
        capture = make_capture(session)
        assert capture.snapshot().rule_status == "ready"

        def stop_after_window(record: TelemetryRecord) -> None:
            if record.sequence == 3:
                session.owner.request_stop()

        records, consume = observe_publication(session, capture, stop_after_window)
        await asyncio.wait_for(run_with_capture(session, capture, consume), TIMEOUT)
        session.assert_finished(expected, count=4, revision=0)
        assert session.completed == [0, 1, 2, 3]

        snapshot = capture.snapshot()
        assert snapshot.finished and snapshot.history == tuple(records)
        (event,) = snapshot.events
        assert event.before == (records[0],) and event.before[0] is records[0]
        assert event.trigger is records[1]
        assert isinstance(event.trigger, TelemetrySample)
        assert (
            event.trigger.parameter_id,
            event.trigger.value,
            event.trigger.unit,
        ) == (ROUGHNESS, 17, "count")
        assert event.after == tuple(records[2:])
        assert event.after[0] is records[2] and event.after[1] is records[3]
        assert event.close_reason == "window_filled"
        assert all(
            buffered is published
            for buffered, published in zip(snapshot.history, records, strict=True)
        )


@pytest.mark.asyncio
async def test_a11_obd_buffers_reads_when_roughness_is_unavailable():
    ids = ("rpm", "coolant")
    async with diagnostic_session(Protocol.OBD, "6", initial_ids=ids) as session:
        capture = make_capture(session)
        assert capture.snapshot().rule_status == "unavailable"
        assert capture.snapshot().unavailable_reason.strip()

        def stop_after_two_reads(record: TelemetryRecord) -> None:
            if record.sequence == 1:
                session.owner.request_stop()

        records, consume = observe_publication(session, capture, stop_after_two_reads)
        await asyncio.wait_for(run_with_capture(session, capture, consume), TIMEOUT)
        session.assert_finished(("010C", "0105"), count=2, revision=0)
        snapshot = capture.snapshot()
        assert snapshot.finished and snapshot.events == ()
        assert tuple(record.sequence for record in snapshot.history) == (0, 1)
        assert tuple(record.parameter_id for record in snapshot.history) == ids
        assert all(
            buffered is published
            for buffered, published in zip(snapshot.history, records, strict=True)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [True, False], ids=["graceful-stop", "cancel"])
async def test_a12_active_read_stop_or_cancel_finishes_partial_capture(
    stop, monkeypatch
):
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    response_entered, response_release = asyncio.Event(), asyncio.Event()
    async with diagnostic_session(
        Protocol.SSM, "6", initial_ids=(ROUGHNESS,), waiter=ObservedClockWaiter()
    ) as session:
        capture = make_capture(session)
        original_send = session.server._send_response

        async def hold_second_response(writer, response, fault):
            if len(session.server.commands) == len(session.before) + 2:
                response_entered.set()
                await response_release.wait()
            await original_send(writer, response, fault)

        monkeypatch.setattr(session.server, "_send_response", hold_second_response)
        records, consume = observe_publication(session, capture)
        running = asyncio.create_task(run_with_capture(session, capture, consume))
        try:
            await asyncio.wait_for(response_entered.wait(), TIMEOUT)
            session.assert_history((command, command))
            assert session.loop.next_sequence == len(records) == 1
            assert capture.snapshot().history == (records[0],)
            assert capture.snapshot().events == ()
            if stop:
                session.owner.request_stop()
                response_release.set()
                await asyncio.wait_for(running, TIMEOUT)
            else:
                running.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(running, TIMEOUT)
        finally:
            response_release.set()
            await cancel_and_join(running)

        expected_count = 2 if stop else 1
        session.assert_finished((command, command), count=expected_count, revision=0)
        assert session.completed == list(range(expected_count))
        snapshot = capture.snapshot()
        assert snapshot.finished and snapshot.history == tuple(records)
        (event,) = snapshot.events
        assert event.trigger is records[0]
        assert event.before == () and event.after == tuple(records[1:])
        if stop:
            assert event.after[0] is records[1]
            assert isinstance(event.after[0], TelemetrySample)
        assert (event.requested_before, event.requested_after) == (1, 2)
        assert event.close_reason == "session_ended"


@pytest.mark.asyncio
async def test_a12_published_fatal_record_survives_partial_capture_cleanup(monkeypatch):
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    async with diagnostic_session(
        Protocol.SSM, "6", initial_ids=(ROUGHNESS,), waiter=ObservedClockWaiter()
    ) as session:
        capture = make_capture(session)
        # Install after discovery, so this is the second polling command.
        faults = FaultInjectionEngine(
            (ScheduledFault(2, Fault(SimulatorFaultKind.DISCONNECT)),)
        )
        monkeypatch.setattr(session.server, "_faults", faults)
        records, consume = observe_publication(session, capture)

        with pytest.raises(TransportDisconnected) as raised:
            await asyncio.wait_for(run_with_capture(session, capture, consume), TIMEOUT)

        session.assert_history((command, command))
        terminal = session.owner.snapshot()
        assert terminal.state is SessionState.FAILED
        assert terminal.failure_reason == str(raised.value)
        assert session.close_states == session.closed_states == [SessionState.STOPPING]
        assert len(session.cleanup_tasks) == 1 and session.cleanup_tasks[0].done()
        assert not session.wire.connected and session.loop.next_sequence == 2
        assert session.completed == [0, 1]

        snapshot = capture.snapshot()
        assert snapshot.finished and snapshot.history == tuple(records)
        (event,) = snapshot.events
        assert event.trigger is records[0]
        assert event.close_reason == "session_ended"
        assert event.after == (records[1],) and event.after[0] is records[1]
        failed = event.after[0]
        assert isinstance(failed, TelemetryFailure)
        assert failed.kind is FailureKind.DISCONNECTED
        assert quality_of(failed) is DataQuality.ERROR


@pytest.mark.asyncio
async def test_a12_runtime_frequency_change_keeps_the_capture_sequence_and_count():
    scenario = DiagnosticScenario("p0304_hot_load", protocol="6")
    scenario.advance(50)
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    async with diagnostic_session(
        Protocol.SSM,
        "6",
        initial_ids=(ROUGHNESS,),
        adapter=scenario.adapter,
        waiter=ObservedClockWaiter(),
    ) as session:
        capture = make_capture(session)

        def change_frequency_after_trigger(record: TelemetryRecord) -> None:
            if record.sequence == 0:
                scenario.advance(10)
            elif record.sequence == 1:
                session.owner.request_reconfiguration(
                    (PollingOverride(ROUGHNESS, target_hz=20),)
                )
                configuration = session.owner.configuration_snapshot()
                assert configuration.pending and configuration.revision == 0
            elif record.sequence == 3:
                session.owner.request_stop()

        records, consume = observe_publication(
            session, capture, change_frequency_after_trigger
        )
        await asyncio.wait_for(run_with_capture(session, capture, consume), TIMEOUT)
        session.assert_finished((command,) * 4, count=4, revision=1)
        assert tuple(record.sequence for record in records) == (0, 1, 2, 3)
        assert tuple(record.monotonic_ns for record in records) == (
            0,
            100 * MS,
            150 * MS,
            200 * MS,
        )
        assert tuple(
            start for _, start, _ in session.writes[len(session.before) :]
        ) == (0, 100 * MS, 150 * MS, 200 * MS)

        snapshot = capture.snapshot()
        assert snapshot.finished and snapshot.history == tuple(records)
        (event,) = snapshot.events
        assert event.before == (records[0],) and event.trigger is records[1]
        assert isinstance(event.trigger, TelemetrySample) and event.trigger.value == 8
        assert (
            event.after == tuple(records[2:]) and event.close_reason == "window_filled"
        )


@pytest.mark.asyncio
async def test_a12_idle_after_disabling_polling_keeps_window_open_until_stop(
    monkeypatch,
):
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    waiter = ObservedWaiter()
    wait = waiter.wait
    wait_returned = asyncio.Event()

    async def observe_wait(*, deadline_ns, clock, wake_event):
        await wait(deadline_ns=deadline_ns, clock=clock, wake_event=wake_event)
        wait_returned.set()

    monkeypatch.setattr(waiter, "wait", observe_wait)
    async with diagnostic_session(
        Protocol.SSM, "6", initial_ids=(ROUGHNESS,), waiter=waiter
    ) as session:
        capture = make_capture(session)

        def disable_polling(_record: TelemetryRecord) -> None:
            session.owner.request_reconfiguration(
                (PollingOverride(ROUGHNESS, enabled=False),)
            )

        records, consume = observe_publication(session, capture, disable_polling)
        running = asyncio.create_task(run_with_capture(session, capture, consume))
        try:
            assert await asyncio.wait_for(waiter.deadlines.get(), TIMEOUT) is None
            assert session.owner.configuration_snapshot().tasks == ()
            session.clock.advance_ns(64_000 * MS)
            assert not wait_returned.is_set(), "Waiter returned before stop"
            assert capture.snapshot().events == () and not capture.snapshot().finished
            session.assert_history((command,))
            session.owner.request_stop()
            await asyncio.wait_for(running, TIMEOUT)
        finally:
            await cancel_and_join(running)

        session.assert_finished((command,), count=1, revision=1)
        assert wait_returned.is_set()
        assert capture.snapshot().finished
        (event,) = capture.snapshot().events
        assert event.trigger is records[0] and event.after == ()
        assert event.close_reason == "session_ended"
