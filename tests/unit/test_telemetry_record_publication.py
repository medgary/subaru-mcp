"""Acceptance of the TelemetryRecord consumer contract (Sprint 05.6.7)."""

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, call

import pytest
from test_collection_loop import AdvancingWaiter, setup
from test_diagnostic_executor import task_for
from test_runtime_polling_configuration import (
    MS,
    TIMEOUT,
    ObservedWaiter,
    cancel_and_join,
)
from test_runtime_polling_configuration import fixture as polling_session

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionState
from subaru_mcp.collector.outcome import DiagnosticOutcome
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.elm.driver import ElmResponseError
from subaru_mcp.obd.client import ObdReading
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import FailureKind, TelemetryFailure, TelemetryRecord


@pytest.mark.asyncio
async def test_consumer_receives_original_records_in_order() -> None:
    config, clock, _, client, read = setup()
    read.side_effect = [
        ObdReading(12, 0, ("410C0000",)),
        ElmResponseError("NO DATA"),
        ObdReading(12, 2500, ("410C2710",)),
    ]
    completed: list[TelemetryRecord] = []
    received: list[TelemetryRecord] = []

    class RecordingExecutor(DiagnosticReadingExecutor):
        async def execute_record(
            self, task: PollingTask, *, sequence: int
        ) -> DiagnosticOutcome:
            outcome = await super().execute_record(task, sequence=sequence)
            completed.append(outcome.record)
            return outcome

    executor = RecordingExecutor(config, clock, obd_client=client)
    loop = TelemetryCollectionLoop(
        config, clock, executor, (task_for(Protocol.OBD),), waiter=AdvancingWaiter()
    )

    class Consumer:
        def __call__(self, record: TelemetryRecord) -> Awaitable[None]:
            return self.consume(record)

        async def consume(self, record: TelemetryRecord) -> None:
            received.append(record)
            if len(received) == 3:
                loop.request_stop()

    await asyncio.wait_for(
        loop.run_records(Consumer(), session_valid=lambda: True), TIMEOUT
    )

    assert [type(record) for record in received] == [
        TelemetrySample,
        TelemetryFailure,
        TelemetrySample,
    ]
    assert [record.sequence for record in received] == [0, 1, 2]
    assert [record.session_id for record in received] == [config.session_id] * 3
    assert all(
        actual is original for actual, original in zip(received, completed, strict=True)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("no_data", [False, True], ids=["sample", "obd-no-data"])
async def test_publication_holds_ready_reads_and_skips_missed_periods(
    no_data: bool,
) -> None:
    config, clock, executor, read, catalog, tasks = polling_session()
    original_read = read.side_effect
    waiter = ObservedWaiter()
    loop = TelemetryCollectionLoop(
        config, clock, executor, tasks[:2], catalog=catalog, waiter=waiter
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    first_publication_finished = asyncio.Event()
    early_reads: list[int] = []
    session_valid = Mock(return_value=True)
    received: list[TelemetryRecord] = []

    async def respond(address: int) -> ObdReading:
        if read.await_count > 1 and not first_publication_finished.is_set():
            early_reads.append(address)
        reading = await original_read(address)
        if no_data and address == 12 and read.await_count == 1:
            raise ElmResponseError("NO DATA")
        return reading

    async def consume(record: TelemetryRecord) -> None:
        received.append(record)
        if len(received) == 1:
            entered.set()
            await release.wait()
            first_publication_finished.set()

    read.side_effect = respond
    running = asyncio.create_task(
        loop.run_records(consume, session_valid=session_valid)
    )
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        assert not running.done()
        first = received[0]
        assert isinstance(first, TelemetryFailure if no_data else TelemetrySample)
        assert first.monotonic_ns == 20 * MS
        assert loop.next_sequence == 1
        assert [task.next_due_ns for task in loop.schedule()] == [100 * MS, 0]

        clock.advance_ns(320 * MS)
        clock.set_utc(datetime(2025, 1, 1, tzinfo=UTC))
        assert not release.is_set()
        read.assert_awaited_once_with(12)
        session_valid.assert_not_called()

        release.set()
        # At 340 ms both tasks are overdue. Each gets one read, then both wait for 400 ms.
        assert await waiter.next_entry() == 400 * MS
        loop.request_stop()
        await asyncio.wait_for(running, TIMEOUT)

        assert early_reads == []
        assert read.await_args_list == [call(12), call(5), call(12)]
        assert [record.sequence for record in received] == [0, 1, 2]
        assert [record.monotonic_ns for record in received] == [
            20 * MS,
            360 * MS,
            380 * MS,
        ]
        assert first.timestamp_utc > received[1].timestamp_utc
        assert [task.next_due_ns for task in loop.schedule()] == [400 * MS, 400 * MS]
        if no_data:
            session_valid.assert_called_once_with()
        else:
            session_valid.assert_not_called()
    finally:
        release.set()
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_consumer_raising_same_diagnostic_error_does_not_add_self_cause() -> None:
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    original = ElmResponseError("NO DATA")
    read.side_effect = original
    consume = AsyncMock(side_effect=original)
    session_valid = Mock(return_value=True)

    with pytest.raises(ElmResponseError) as caught:
        await asyncio.wait_for(
            loop.run_records(consume, session_valid=session_valid), TIMEOUT
        )

    assert caught.value is original
    assert caught.value.__cause__ is None
    session_valid.assert_not_called()
    consume.assert_awaited_once()
    read.assert_awaited_once()


@pytest.mark.asyncio
async def test_absent_validity_provider_does_not_add_validation_error() -> None:
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    original = ElmResponseError("NO DATA")
    read.side_effect = original
    consume = AsyncMock()

    with pytest.raises(ElmResponseError) as caught:
        await asyncio.wait_for(loop.run_records(consume, session_valid=None), TIMEOUT)

    assert caught.value is original
    assert caught.value.__cause__ is None
    consume.assert_awaited_once()
    read.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_kind", [FailureKind.TIMEOUT, FailureKind.NO_DATA])
async def test_cancellation_during_failure_publication_stops_before_validity_check(
    failure_kind: FailureKind,
) -> None:
    config, clock, executor, read, catalog, tasks = polling_session()
    loop = TelemetryCollectionLoop(config, clock, executor, tasks[:1], catalog=catalog)
    close = AsyncMock()
    session_valid = Mock(return_value=True)
    owner = DiagnosticSessionOwner(
        config,
        clock,
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=session_valid,
    )
    read.side_effect = (
        TimeoutError("read timed out")
        if failure_kind is FailureKind.TIMEOUT
        else ElmResponseError("NO DATA")
    )
    entered = asyncio.Event()
    received: list[TelemetryRecord] = []

    async def consume(record: TelemetryRecord) -> None:
        received.append(record)
        owner.request_reconfiguration((PollingOverride("coolant", enabled=True),))
        entered.set()
        await asyncio.Future()

    running = asyncio.create_task(owner.run(consume))
    try:
        await asyncio.wait_for(entered.wait(), TIMEOUT)
        assert owner.configuration_snapshot().pending
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, TIMEOUT)

        (record,) = received
        assert isinstance(record, TelemetryFailure)
        assert record.kind is failure_kind
        assert record.sequence == 0
        assert loop.next_sequence == 1
        assert loop.schedule()[0].next_due_ns == 100 * MS
        session_valid.assert_not_called()
        read.assert_awaited_once_with(12)
        close.assert_awaited_once()
        snapshot = owner.configuration_snapshot()
        assert not snapshot.pending and snapshot.revision == 0
        assert owner.snapshot().state is SessionState.STOPPED
    finally:
        await cancel_and_join(running)


@pytest.mark.asyncio
async def test_consumer_error_remains_primary_after_late_cancel_and_cleanup_error() -> (
    None
):
    config, clock, executor, _, read = setup()
    loop = TelemetryCollectionLoop(config, clock, executor, (task_for(Protocol.OBD),))
    entered_close = asyncio.Event()
    release_close = asyncio.Event()
    primary = RuntimeError("consumer failed")
    cleanup_error = OSError("close failed")

    async def close_resource() -> None:
        entered_close.set()
        await release_close.wait()
        raise cleanup_error

    close = AsyncMock(side_effect=close_resource)
    owner = DiagnosticSessionOwner(
        config,
        clock,
        loop,
        initialize=AsyncMock(),
        close=close,
        session_valid=lambda: True,
    )
    consume = AsyncMock(side_effect=primary)
    running = asyncio.create_task(owner.run(consume))
    try:
        await asyncio.wait_for(entered_close.wait(), TIMEOUT)
        assert owner.snapshot().state is SessionState.STOPPING
        assert running.cancel()
        # Let the cancellation reach the owner with close still gated.
        checkpoint = asyncio.Event()
        asyncio.get_running_loop().call_soon(checkpoint.set)
        await asyncio.wait_for(checkpoint.wait(), TIMEOUT)
        assert not running.done()
        assert owner.snapshot().state is SessionState.STOPPING
        release_close.set()
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(running, TIMEOUT)

        assert caught.value is primary
        assert any(
            "cleanup failed" in note and str(cleanup_error) in note
            for note in primary.__notes__
        )
        assert owner.snapshot().state is SessionState.FAILED
        assert owner.snapshot().failure_reason == str(primary)
        close.assert_awaited_once()
        consume.assert_awaited_once()
        read.assert_awaited_once()
    finally:
        release_close.set()
        await cancel_and_join(running)
