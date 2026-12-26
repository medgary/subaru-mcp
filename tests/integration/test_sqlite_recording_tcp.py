"""Sprint 05.8 recording acceptance on a real file and loopback TCP."""

import asyncio
import sqlite3
from collections.abc import Callable
from functools import partial
from importlib import import_module
from threading import Event, get_ident

import pytest
import test_collector_integration_final as collector_acceptance
from test_collector_integration_final import (
    MS,
    TIMEOUT,
    DiagnosticSession,
    ObservedClockWaiter,
    cancel_and_join,
    command_table,
    diagnostic_session,
)
from test_runtime_polling_configuration_final import PROTOCOLS, ObservedWaiter
from test_runtime_polling_configuration_tcp import registry
from test_sqlite_persistence import SESSION, connect, profile, sample, sqlite_api

from subaru_mcp.collector.loop import TelemetryCollectionLoop
from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.exceptions import TransportDisconnected
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.simulator.faults import (
    Fault,
    FaultInjectionEngine,
    FaultKind,
    ScheduledFault,
)
from subaru_mcp.telemetry.capture import CaptureLimits, DiagnosticCapture, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import DataQuality, TelemetryFailure, TelemetryRecord

ROUGHNESS = "roughness_4"


def recording_api():
    return import_module("subaru_mcp.storage.recording")


def bind_profile_observer(monkeypatch, observer):
    monkeypatch.setattr(
        collector_acceptance,
        "TelemetryCollectionLoop",
        partial(TelemetryCollectionLoop, on_profile_applied=observer),
    )


class ObservedCapture(DiagnosticCapture):
    def __init__(
        self,
        session: DiagnosticSession,
        after_record: Callable[[TelemetryRecord], None],
        *,
        rule: ThresholdRule | None = None,
        event_capacity: int = 2,
        after_count: int = 2,
    ) -> None:
        super().__init__(
            session_id=session.config.session_id,
            protocol=session.config.protocol,
            catalog=session.catalog,
            limits=CaptureLimits(8, event_capacity, 1, after_count),
            rule=rule,
        )
        self.records: list[TelemetryRecord] = []
        self._session = session
        self._after_record = after_record

    async def on_record(self, record: TelemetryRecord) -> None:
        await super().on_record(record)
        self.records.append(record)
        self._session.completed.append(record.sequence)
        self._after_record(record)


class WorkerGate:
    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.loop_thread = get_ident()
        self.entered = asyncio.Event()
        self.release = Event()
        self.threads: list[int] = []

    def hold(self) -> None:
        thread = get_ident()
        assert thread != self.loop_thread, "SQLite ran on the collector event loop"
        self.threads.append(thread)
        self.loop.call_soon_threadsafe(self.entered.set)
        if not self.release.wait(timeout=2 * TIMEOUT):
            raise TimeoutError("SQLite worker gate was not released")


async def loop_checkpoint() -> None:
    reached = asyncio.Event()
    asyncio.get_running_loop().call_soon(reached.set)
    await asyncio.wait_for(reached.wait(), TIMEOUT)


@pytest.mark.asyncio
async def test_a02_pre_stop_finalizes_an_empty_session_with_revision_zero(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            Protocol.OBD, "6", initial_ids=("rpm",)
        ) as session:
            session.owner.request_stop()
            await asyncio.wait_for(recorder.run(session.owner), TIMEOUT)
            session.assert_finished((), count=0, revision=0)
            expected = session.owner.snapshot()
    with store_api.SQLiteReader(path) as reader:
        archive = reader.read_session(expected.session_id)
        (revision,) = reader.read_revisions(expected.session_id)
        assert (
            archive.archive_status == "finalized"
            and archive.collector_state == expected.state
        )
        assert (archive.started_utc, archive.finished_utc) == (
            expected.started_at,
            expected.finished_at,
        )
        assert revision.revision == 0 and revision.effective_from_sequence == 0
        assert tuple(task.parameter_id for task in revision.tasks) == ("rpm",)
        assert tuple(reader.read_polls(expected.session_id)) == ()


@pytest.mark.asyncio
async def test_a05_loop_notifies_applied_empty_profile_without_a_following_read(
    monkeypatch,
):
    observed = []

    async def on_applied(revision):
        observed.append(revision)
        assert session.owner.configuration_snapshot().revision == revision.revision
        session.owner.request_stop()

    bind_profile_observer(monkeypatch, on_applied)
    async with diagnostic_session(Protocol.OBD, "6", initial_ids=("rpm",)) as session:

        async def consume(record):
            assert record.sequence == 0
            session.owner.request_reconfiguration(
                (PollingOverride("rpm", enabled=False),)
            )

        await asyncio.wait_for(session.owner.run(consume), TIMEOUT)
        session.assert_finished(("010C",), count=1, revision=1)
        (revision,) = observed
        assert revision.session_id == session.config.session_id
        assert (
            revision.revision,
            revision.effective_from_sequence,
            revision.applied_monotonic_ns,
        ) == (1, 1, 0)
        assert revision.tasks == ()


@pytest.mark.asyncio
async def test_a12_missing_last_revision_prevents_finalization(tmp_path, monkeypatch):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)

        async def stop_without_archiving(revision):
            assert revision.tasks == ()
            session.owner.request_stop()

        bind_profile_observer(monkeypatch, stop_without_archiving)
        async with diagnostic_session(
            Protocol.OBD, "6", initial_ids=("rpm",)
        ) as session:

            def disable_polling(record):
                session.owner.request_reconfiguration(
                    (PollingOverride("rpm", enabled=False),)
                )

            capture = ObservedCapture(session, disable_polling)
            with pytest.raises(RuntimeError, match="revision"):
                await asyncio.wait_for(
                    recorder.run(session.owner, capture=capture), TIMEOUT
                )
            session.assert_finished(("010C",), count=1, revision=1)
    with store_api.SQLiteReader(path) as reader:
        session_id = session.config.session_id
        assert reader.read_session(session_id).archive_status == "incomplete"
        assert [r.revision for r in reader.read_revisions(session_id)] == [0]
        assert [p.record for p in reader.read_polls(session_id)] == capture.records


@pytest.mark.asyncio
async def test_a05_persists_all_effective_revisions_even_at_the_same_sequence(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)

        async def on_applied(revision):
            await recorder.on_profile_applied(revision)
            if revision.revision == 1:
                session.owner.request_reconfiguration(
                    (PollingOverride("coolant", enabled=True),)
                )

        bind_profile_observer(monkeypatch, on_applied)
        async with diagnostic_session(
            Protocol.OBD, "6", initial_ids=("rpm",), waiter=ObservedClockWaiter()
        ) as session:

            def reconfigure(record):
                if record.sequence == 0:
                    with pytest.raises(ValueError):
                        session.owner.request_reconfiguration(
                            (PollingOverride("unknown", enabled=True),)
                        )
                    session.owner.request_reconfiguration(
                        (PollingOverride("rpm", target_hz=10),)
                    )
                elif record.sequence == 1:
                    session.owner.request_reconfiguration(
                        (PollingOverride("rpm", enabled=False),)
                    )
                else:
                    session.owner.request_stop()

            capture = ObservedCapture(session, reconfigure)
            await asyncio.wait_for(
                recorder.run(session.owner, capture=capture), TIMEOUT
            )
            session.assert_finished(("010C", "010C", "0105"), count=3, revision=2)
    with store_api.SQLiteReader(path) as reader:
        revisions = tuple(reader.read_revisions(session.config.session_id))
        assert [
            (item.revision, item.effective_from_sequence) for item in revisions
        ] == [(0, 0), (1, 2), (2, 2)]
        assert [
            tuple(task.parameter_id for task in item.tasks) for item in revisions
        ] == [("rpm",), (), ("coolant",)]
        assert [item.applied_monotonic_ns for item in revisions] == [
            None,
            100 * MS,
            100 * MS,
        ]
        polls = tuple(reader.read_polls(session.config.session_id))
        assert [poll.revision for poll in polls] == [0, 0, 2]
        assert [poll.record for poll in polls] == capture.records


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [True, False], ids=["stop-wins", "pending-wakes"])
async def test_a06_revision_write_precedes_poll_selection_and_honors_stop_or_pending(
    tmp_path, monkeypatch, stop
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    gate = WorkerGate()
    original_append = store_api.SQLiteStore.append_revision

    def append_revision(
        store,
        session_id,
        *,
        revision,
        effective_from_sequence,
        applied_monotonic_ns,
        tasks,
    ):
        if revision == 1:
            gate.hold()
        return original_append(
            store,
            session_id,
            revision=revision,
            effective_from_sequence=effective_from_sequence,
            applied_monotonic_ns=applied_monotonic_ns,
            tasks=tasks,
        )

    monkeypatch.setattr(store_api.SQLiteStore, "append_revision", append_revision)
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        waiter = ObservedWaiter()
        async with diagnostic_session(
            Protocol.OBD, "6", initial_ids=("rpm",), waiter=waiter
        ) as session:

            def reconfigure(record):
                if record.sequence == 0:
                    session.owner.request_reconfiguration(
                        (PollingOverride("rpm", enabled=False),)
                    )
                else:
                    session.owner.request_stop()

            capture = ObservedCapture(session, reconfigure)
            running = asyncio.create_task(recorder.run(session.owner, capture=capture))
            try:
                await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
                await loop_checkpoint()
                session.assert_history(("010C",))
                assert session.owner.configuration_snapshot().revision == 1
                assert session.owner.configuration_snapshot().tasks == ()
                assert waiter.deadlines.empty() and not running.done()
                session.owner.request_reconfiguration(
                    (PollingOverride("coolant", enabled=True),)
                )
                if stop:
                    session.owner.request_stop()
                gate.release.set()
                await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
            finally:
                gate.release.set()
                await cancel_and_join(running)
            commands = ("010C",) if stop else ("010C", "0105")
            session.assert_finished(
                commands, count=len(commands), revision=1 if stop else 2
            )
    with store_api.SQLiteReader(path) as reader:
        revisions = tuple(reader.read_revisions(session.config.session_id))
        assert [item.revision for item in revisions] == ([0, 1] if stop else [0, 1, 2])
        assert revisions[1].tasks == ()
        polls = tuple(reader.read_polls(session.config.session_id))
        assert [poll.revision for poll in polls] == ([0] if stop else [0, 2])
        assert [poll.record for poll in polls] == capture.records


@pytest.mark.asyncio
async def test_a08_latest_event_tracks_only_completed_windows_without_consuming_them():
    definition = registry(Protocol.OBD).get("rpm")
    catalog = ResolvedParameterCatalog(
        (ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "synthetic"),)
    )
    capture = DiagnosticCapture(
        session_id=SESSION,
        protocol=Protocol.OBD,
        catalog=catalog,
        limits=CaptureLimits(2, 1, 0, 1),
        rule=ThresholdRule("rpm", "rpm", 8),
    )
    first, after, second = sample(0, value=9), sample(1, value=0), sample(2, value=9)
    assert capture.latest_event() is None
    await capture.on_record(first)
    assert capture.latest_event() is None
    await capture.on_record(after)
    (event,) = capture.snapshot().events
    assert capture.latest_event() is event and event.trigger is first
    await capture.on_record(second)
    assert capture.latest_event() is event
    capture.finish()
    (final_event,) = capture.snapshot().events
    assert capture.latest_event() is final_event
    assert final_event.trigger is second and final_event.close_reason == "session_ended"
    assert capture.snapshot().evicted_events == 1


@pytest.mark.asyncio
async def test_a08_persisted_windows_survive_memory_eviction_and_keep_failure_context(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            Protocol.OBD, "6", initial_ids=("rpm",), waiter=ObservedClockWaiter()
        ) as session:
            replies = iter(
                (
                    b"410C0000\r>",
                    b"410C36B0\r>",
                    b"NO DATA\r>",
                    b"410C0000\r>",
                    b"410C36B0\r>",
                    b"410C0000\r>",
                    b"410C36B0\r>",
                )
            )
            exchange = session.adapter.exchange

            def respond(command):
                return next(replies) if command == "010C" else exchange(command)

            def stop_at_last_trigger(record):
                if record.sequence == 6:
                    session.owner.request_stop()

            monkeypatch.setattr(session.adapter, "exchange", respond)
            capture = ObservedCapture(
                session,
                stop_at_last_trigger,
                rule=ThresholdRule("rpm", "rpm", 3000),
                event_capacity=1,
                after_count=1,
            )
            await asyncio.wait_for(
                recorder.run(session.owner, capture=capture), TIMEOUT
            )
            session.assert_finished(("010C",) * 7, count=7, revision=0)
            assert capture.snapshot().evicted_events == 2
            assert [event.trigger.sequence for event in capture.snapshot().events] == [
                6
            ]

    with store_api.SQLiteReader(path) as reader:
        assert (
            reader.read_session(session.config.session_id).archive_status == "finalized"
        )
        first, second, partial_event = reader.read_events(session.config.session_id)
        records = capture.records
        assert (first.trigger, second.trigger, partial_event.trigger) == (
            records[1],
            records[4],
            records[6],
        )
        assert (first.before, second.before, partial_event.before) == (
            (records[0],),
            (records[3],),
            (records[5],),
        )
        assert (first.after, second.after, partial_event.after) == (
            (records[2],),
            (records[5],),
            (),
        )
        assert isinstance(first.after[0], TelemetryFailure)
        assert partial_event.close_reason == "session_ended"
        assert tuple(
            poll.record for poll in reader.read_polls(session.config.session_id)
        ) == tuple(records)


@pytest.mark.asyncio
async def test_a10_concurrent_delivery_is_rejected_and_event_loop_keeps_running(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    gate = WorkerGate()
    original_append = store_api.SQLiteStore.append_poll
    original_close = store_api.SQLiteStore.close
    calls = []
    close_threads = []

    def append_poll(store, record, **kwargs):
        calls.append(record.sequence)
        gate.hold()
        return original_append(store, record, **kwargs)

    def close(store):
        close_threads.append(get_ident())
        return original_close(store)

    monkeypatch.setattr(store_api.SQLiteStore, "append_poll", append_poll)
    monkeypatch.setattr(store_api.SQLiteStore, "close", close)
    async with recording.AsyncSQLiteWriter(path) as writer:
        await writer.start_session(
            SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD)
        )
        running = asyncio.create_task(writer.append_poll(sample(0), revision=0))
        try:
            await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
            await loop_checkpoint()
            assert not running.done() and not close_threads
            with pytest.raises(RuntimeError):
                await asyncio.wait_for(
                    writer.append_poll(sample(1), revision=0), TIMEOUT
                )
            assert calls == [0]
            gate.release.set()
            await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
        finally:
            gate.release.set()
            await cancel_and_join(running)
    assert calls == [0] and close_threads == gate.threads
    with store_api.SQLiteReader(path) as reader:
        assert [poll.record.sequence for poll in reader.read_polls(SESSION)] == [0]


@pytest.mark.asyncio
async def test_a10_busy_database_stops_real_polling_without_retry(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    async with recording.AsyncSQLiteWriter(path, busy_timeout_ms=0) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        with connect(path) as blocker:
            async with diagnostic_session(
                Protocol.OBD, "6", initial_ids=("rpm", "coolant")
            ) as session:

                def hold_lock(record):
                    assert record.sequence == 0
                    blocker.execute("BEGIN IMMEDIATE")

                capture = ObservedCapture(session, hold_lock)
                try:
                    with pytest.raises(sqlite3.OperationalError) as raised:
                        await asyncio.wait_for(
                            recorder.run(session.owner, capture=capture), TIMEOUT
                        )
                finally:
                    if blocker.in_transaction:
                        blocker.execute("ROLLBACK")
                assert raised.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY
                session.assert_history(("010C",))
                assert len(capture.records) == 1
                assert (
                    not session.wire.connected
                    and session.owner.snapshot().state is SessionState.FAILED
                )
    with store_api.SQLiteReader(path) as reader:
        assert tuple(reader.read_polls(session.config.session_id)) == ()
        assert reader.read_session(session.config.session_id).archive_status in {
            "open",
            "incomplete",
        }


@pytest.mark.asyncio
async def test_a11_cancel_during_wire_read_leaves_no_committed_poll(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    entered, release = asyncio.Event(), asyncio.Event()
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            Protocol.SSM, "6", initial_ids=(ROUGHNESS,)
        ) as session:
            send = session.server._send_response

            async def hold_response(wire, response, fault):
                entered.set()
                await release.wait()
                await send(wire, response, fault)

            monkeypatch.setattr(session.server, "_send_response", hold_response)
            running = asyncio.create_task(recorder.run(session.owner))
            try:
                await asyncio.wait_for(entered.wait(), TIMEOUT)
                session.assert_history((command,))
                assert session.loop.next_sequence == 0
                running.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
            finally:
                release.set()
                await cancel_and_join(running)
            session.assert_finished((command,), count=0, revision=0)
    with store_api.SQLiteReader(path) as reader:
        archive = reader.read_session(session.config.session_id)
        assert (
            archive.archive_status == "finalized"
            and archive.collector_state is SessionState.STOPPED
        )
        assert tuple(reader.read_polls(session.config.session_id)) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
async def test_a11_repeated_cancellation_waits_for_worker_outcome_before_close(
    tmp_path, monkeypatch, rollback
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    with store_api.SQLiteStore(path):
        pass
    if rollback:
        with connect(path) as db:
            db.execute("""
                CREATE TRIGGER test_rollback AFTER INSERT ON polls WHEN NEW.sequence = 1 BEGIN
                    SELECT RAISE(ABORT, 'fixture rollback');
                END
            """)
    gate = WorkerGate()
    outcomes = []
    original_append = store_api.SQLiteStore.append_poll
    original_close = store_api.SQLiteStore.close

    def append_poll(store, record, **kwargs):
        if record.sequence == 0:
            return original_append(store, record, **kwargs)
        gate.hold()
        try:
            original_append(store, record, **kwargs)
        except sqlite3.IntegrityError:
            outcomes.append("rollback")
            raise
        outcomes.append("commit")

    def close(store):
        assert get_ident() == gate.threads[0]
        outcomes.append("close")
        return original_close(store)

    monkeypatch.setattr(store_api.SQLiteStore, "append_poll", append_poll)
    monkeypatch.setattr(store_api.SQLiteStore, "close", close)

    async def record():
        async with recording.AsyncSQLiteWriter(path) as writer:
            await writer.start_session(
                SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD)
            )
            await writer.append_poll(sample(0), revision=0)
            await writer.append_poll(sample(1), revision=0)

    running = asyncio.create_task(record())
    try:
        await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
        for _ in range(2):
            running.cancel()
            await loop_checkpoint()
            assert not running.done() and outcomes == []
        gate.release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
    finally:
        gate.release.set()
        await cancel_and_join(running)

    assert outcomes == (["rollback", "close"] if rollback else ["commit", "close"])
    with store_api.SQLiteReader(path) as reader:
        assert [poll.record.sequence for poll in reader.read_polls(SESSION)] == (
            [0] if rollback else [0, 1]
        )


@pytest.mark.asyncio
async def test_a11_cancel_after_worker_admission_preserves_event_commit_once(
    tmp_path, monkeypatch
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    gate = WorkerGate()
    original_append = store_api.SQLiteStore.append_poll
    committed_events = []

    def append_poll(store, record, *, revision, event=None, **kwargs):
        if record.sequence == 1:
            assert event is not None
            gate.hold()
        original_append(store, record, revision=revision, event=event, **kwargs)
        if event is not None:
            committed_events.append(event)

    monkeypatch.setattr(store_api.SQLiteStore, "append_poll", append_poll)
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            Protocol.SSM, "6", initial_ids=(ROUGHNESS,), waiter=ObservedClockWaiter()
        ) as session:
            capture = ObservedCapture(
                session,
                lambda record: None,
                rule=ThresholdRule(ROUGHNESS, "count", 8),
                after_count=1,
            )
            running = asyncio.create_task(recorder.run(session.owner, capture=capture))
            try:
                await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
                session.assert_history((command, command))
                running.cancel()
                await loop_checkpoint()
                assert not running.done() and committed_events == []
                gate.release.set()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
            finally:
                gate.release.set()
                await cancel_and_join(running)
            session.assert_finished((command, command), count=2, revision=0)
    with store_api.SQLiteReader(path) as reader:
        archive = reader.read_session(session.config.session_id)
        assert (
            archive.archive_status == "finalized"
            and archive.collector_state is SessionState.STOPPED
        )
        (event,) = reader.read_events(session.config.session_id)
        assert committed_events == [event]
        assert event.trigger == capture.records[0] and event.after == (
            capture.records[1],
        )
        assert tuple(
            poll.record for poll in reader.read_polls(session.config.session_id)
        ) == tuple(capture.records)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "storage_failure",
    ["poll", "finalize", None],
    ids=["poll-failure", "finalize-failure", "stored-diagnostic-failure"],
)
async def test_a12_primary_diagnostic_failure_survives_storage_and_reopen(
    tmp_path, monkeypatch, storage_failure
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    command = command_table(Protocol.SSM, "6")[ROUGHNESS]
    storage_error = sqlite3.OperationalError("synthetic archive failure")
    original_append = store_api.SQLiteStore.append_poll
    attempts = []

    if storage_failure == "poll":

        def append_poll(store, record, **kwargs):
            if isinstance(record, TelemetryFailure):
                attempts.append(record.sequence)
                raise storage_error
            return original_append(store, record, **kwargs)

        monkeypatch.setattr(store_api.SQLiteStore, "append_poll", append_poll)
    elif storage_failure == "finalize":

        def fail_finalization(store, *args, **kwargs):
            attempts.append("finalize")
            raise storage_error

        monkeypatch.setattr(store_api.SQLiteStore, "finish_session", fail_finalization)

    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            Protocol.SSM, "6", initial_ids=(ROUGHNESS,), waiter=ObservedClockWaiter()
        ) as session:
            faults = FaultInjectionEngine(
                (ScheduledFault(2, Fault(FaultKind.DISCONNECT)),)
            )
            monkeypatch.setattr(session.server, "_faults", faults)
            capture = ObservedCapture(
                session, lambda record: None, rule=ThresholdRule(ROUGHNESS, "count", 8)
            )
            with pytest.raises(TransportDisconnected) as raised:
                await asyncio.wait_for(
                    recorder.run(session.owner, capture=capture), TIMEOUT
                )
            session.assert_history((command, command))
            assert (
                session.owner.snapshot().state is SessionState.FAILED
                and not session.wire.connected
            )
            assert (
                session.close_states == session.closed_states == [SessionState.STOPPING]
            )
            assert session.loop.next_sequence == 2
    with store_api.SQLiteReader(path) as reader:
        archive = reader.read_session(session.config.session_id)
        records = capture.records
        stored = tuple(
            poll.record for poll in reader.read_polls(session.config.session_id)
        )
        events = tuple(reader.read_events(session.config.session_id))
        if storage_failure == "poll":
            assert raised.value.__cause__ is storage_error
            assert attempts == [1] and stored == tuple(records[:1]) and events == ()
        elif storage_failure == "finalize":
            assert any(
                str(storage_error) in note
                for note in getattr(raised.value, "__notes__", ())
            )
            assert (
                attempts == ["finalize"] and stored == tuple(records) and events == ()
            )
        else:
            assert stored == tuple(records)
            (event,) = events
            assert (
                event.after == (records[1],) and event.close_reason == "session_ended"
            )
            assert isinstance(event.after[0], TelemetryFailure)
        if storage_failure is None:
            assert (
                archive.archive_status == "finalized"
                and archive.collector_state is SessionState.FAILED
            )
        else:
            assert archive.archive_status in {"incomplete", "open"}


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_a14_loopback_archive_reopens_with_exact_records_revisions_and_events(
    tmp_path, monkeypatch, protocol, code
):
    store_api, recording = sqlite_api(), recording_api()
    path = tmp_path / "telemetry.sqlite"
    name = "rpm" if protocol is Protocol.OBD else ROUGHNESS
    command = command_table(protocol, code)[name]
    async with recording.AsyncSQLiteWriter(path) as writer:
        recorder = recording.SessionRecorder(writer)
        bind_profile_observer(monkeypatch, recorder.on_profile_applied)
        async with diagnostic_session(
            protocol, code, initial_ids=(name,), waiter=ObservedClockWaiter()
        ) as session:

            def adjust(record):
                if record.sequence == 0:
                    session.owner.request_reconfiguration(
                        (PollingOverride(name, target_hz=20),)
                    )
                elif record.sequence == 2:
                    session.owner.request_stop()

            capture = ObservedCapture(
                session, adjust, rule=ThresholdRule(ROUGHNESS, "count", 8)
            )
            await asyncio.wait_for(
                recorder.run(session.owner, capture=capture), TIMEOUT
            )
            session.assert_finished((command,) * 3, count=3, revision=1)
            assert tuple(
                start for _, start, _ in session.writes[len(session.before) :]
            ) == (0, 50 * MS, 100 * MS)
            expected_terminal = session.owner.snapshot()
    with store_api.SQLiteReader(path) as reader:
        archive = reader.read_session(session.config.session_id)
        polls = tuple(reader.read_polls(session.config.session_id))
        revisions = tuple(reader.read_revisions(session.config.session_id))
        assert (
            archive.archive_status == "finalized"
            and archive.collector_state == expected_terminal.state
        )
        assert archive.protocol is protocol
        assert (archive.started_utc, archive.finished_utc) == (
            expected_terminal.started_at,
            expected_terminal.finished_at,
        )
        assert [(row.revision, row.effective_from_sequence) for row in revisions] == [
            (0, 0),
            (1, 1),
        ]
        assert (
            revisions[0].tasks[0].interval_ns == 100 * MS
            and revisions[1].tasks[0].interval_ns == 50 * MS
        )
        assert [poll.revision for poll in polls] == [0, 1, 1]
        assert [poll.record for poll in polls] == capture.records
        assert all(poll.quality is DataQuality.GOOD for poll in polls)
        assert all(isinstance(poll.record, TelemetrySample) for poll in polls)
        assert all(
            poll.record.value == (3500 if protocol is Protocol.OBD else 17)
            for poll in polls
        )
        assert all(poll.record.raw for poll in polls)
        events = tuple(reader.read_events(session.config.session_id))
        if protocol is Protocol.OBD:
            assert capture.snapshot().rule_status == "unavailable" and events == ()
        else:
            (event,) = events
            assert event.trigger == polls[0].record
            assert event.before == () and event.after == tuple(
                poll.record for poll in polls[1:]
            )
            assert event.close_reason == "window_filled"
