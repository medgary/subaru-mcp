"""One awaited SQLite writer and the diagnostic publication consumer."""

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Self

from subaru_mcp.collector.model import (
    AppliedPollingRevision,
    SessionConfig,
    SessionSnapshot,
    SessionState,
)
from subaru_mcp.collector.owner import DiagnosticSessionOwner
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.storage._records import ArchiveStatus
from subaru_mcp.storage.sqlite import SQLiteStore
from subaru_mcp.telemetry.capture import DiagnosticCapture, DiagnosticEvent
from subaru_mcp.telemetry.quality import TelemetryRecord

_OnCommit = Callable[[], None]
_TERMINAL_STATES = (SessionState.STOPPED, SessionState.FAILED)


async def _settle(
    future: asyncio.Future[None], *, on_commit: _OnCommit | None = None
) -> None:
    """Drain admitted work even if its awaiter is cancelled repeatedly."""
    cancellation: asyncio.CancelledError | None = None
    while not future.done():
        try:
            await asyncio.wait((future,))
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
    try:
        future.result()
    except BaseException as error:
        if cancellation is not None and error is not cancellation:
            cancellation.add_note(f"Admitted archive operation failed: {error!r}")
            raise cancellation from error
        raise
    if on_commit is not None:
        on_commit()
    if cancellation is not None:
        raise cancellation


class AsyncSQLiteWriter:
    """Run SQLite operations on their owning thread without an admission queue."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 1000) -> None:
        self._path = path
        self._busy_timeout_ms = busy_timeout_ms
        self._executor: ThreadPoolExecutor | None = None
        self._store: SQLiteStore | None = None
        self._idle = asyncio.Event()
        self._idle.set()
        self._used = False
        self._closing = False

    async def __aenter__(self) -> Self:
        if self._used:
            raise RuntimeError("SQLite writer is one-shot")
        self._used = True
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="subaru-sqlite"
        )
        try:

            def open_store() -> None:
                self._store = SQLiteStore(
                    self._path, busy_timeout_ms=self._busy_timeout_ms
                )

            await self._submit(open_store)
        except BaseException as error:
            await self._dispose(error)
            raise
        return self

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        await self._dispose(exc)

    async def start_session(
        self,
        config: SessionConfig,
        tasks: tuple[PollingTask, ...],
        *,
        on_commit: _OnCommit | None = None,
    ) -> None:
        await self._submit(
            partial(self._require_store().start_session, config, tasks),
            on_commit=on_commit,
        )

    async def append_revision(
        self, revision: AppliedPollingRevision, *, on_commit: _OnCommit | None = None
    ) -> None:
        await self._submit(
            partial(
                self._require_store().append_revision,
                revision.session_id,
                revision=revision.revision,
                effective_from_sequence=revision.effective_from_sequence,
                applied_monotonic_ns=revision.applied_monotonic_ns,
                tasks=revision.tasks,
            ),
            on_commit=on_commit,
        )

    async def append_poll(
        self,
        record: TelemetryRecord,
        *,
        revision: int,
        event: DiagnosticEvent | None = None,
        started_utc: datetime | None = None,
        on_commit: _OnCommit | None = None,
    ) -> None:
        await self._submit(
            partial(
                self._require_store().append_poll,
                record,
                revision=revision,
                event=event,
                started_utc=started_utc,
            ),
            on_commit=on_commit,
        )

    async def finish_session(
        self,
        snapshot: SessionSnapshot,
        *,
        event: DiagnosticEvent | None = None,
        expected_revision: int | None = None,
    ) -> None:
        await self._submit(
            partial(
                self._require_store().finish_session,
                snapshot,
                event=event,
                expected_revision=expected_revision,
            )
        )

    async def mark_incomplete(self, snapshot: SessionSnapshot, *, reason: str) -> None:
        await self._submit(
            partial(
                self._require_store().mark_incomplete,
                snapshot.session_id,
                snapshot=snapshot,
                reason=reason,
            )
        )

    def _require_store(self) -> SQLiteStore:
        if self._store is None or self._closing:
            raise RuntimeError("SQLite writer is closed")
        return self._store

    async def _submit(
        self,
        operation: Callable[[], None],
        *,
        on_commit: _OnCommit | None = None,
        during_close: bool = False,
    ) -> None:
        executor = self._executor
        if executor is None or (self._closing and not during_close):
            raise RuntimeError("SQLite writer is closed")
        if not self._idle.is_set():
            raise RuntimeError("SQLite writer is busy")
        self._idle.clear()
        try:
            future = asyncio.get_running_loop().run_in_executor(executor, operation)
            await _settle(future, on_commit=on_commit)
        finally:
            self._idle.set()

    async def _dispose(self, primary: BaseException | None) -> None:
        executor = self._executor
        if executor is None:
            return
        self._closing = True

        async def close_store() -> None:
            await self._idle.wait()
            if self._store is not None:
                await self._submit(self._store.close, during_close=True)

        try:
            await _settle(asyncio.create_task(close_store()))
        except BaseException as error:
            if primary is None:
                raise
            if primary is not error:
                primary.add_note(f"SQLite writer close failed: {error!r}")
        finally:
            executor.shutdown(wait=True)
            self._store = None
            self._executor = None


class SessionRecorder:
    """Persist one owner's publications and optionally its trigger windows."""

    def __init__(self, writer: AsyncSQLiteWriter) -> None:
        self._writer = writer
        self._owner: DiagnosticSessionOwner | None = None
        self._archive_started = False
        self._last_event: int | None = None
        self._storage_error: BaseException | None = None
        self.archive_status: ArchiveStatus | None = None
        self.committed_revision: int | None = None
        self.committed_polls = 0

    async def run(
        self, owner: DiagnosticSessionOwner, *, capture: DiagnosticCapture | None = None
    ) -> None:
        initial = owner.snapshot()
        if self._owner is not None or initial.state is not SessionState.CREATED:
            raise RuntimeError("Recorder requires a new session and no active run")
        self._owner = owner
        self._archive_started = False
        self._last_event = None
        self._storage_error = None
        self.archive_status = None
        self.committed_revision = None
        self.committed_polls = 0

        def confirm_start() -> None:
            self._archive_started = True
            self.archive_status = "open"
            self.committed_revision = 0

        async def consume(record: TelemetryRecord) -> None:
            try:
                if capture is not None:
                    await capture.on_record(record)
                event = self._unwritten_event(capture)
                revision = owner.configuration_snapshot().revision
                started_utc = owner.snapshot().started_at
            except BaseException as error:
                self._storage_error = error
                raise
            await self._persist(
                lambda confirm: self._writer.append_poll(
                    record,
                    revision=revision,
                    event=event,
                    started_utc=started_utc,
                    on_commit=confirm,
                ),
                event=event,
            )

        primary: BaseException | None = None
        try:
            await self._writer.start_session(
                SessionConfig(initial.session_id, initial.protocol),
                owner.configuration_snapshot().tasks,
                on_commit=confirm_start,
            )
            await owner.run(consume)
        except BaseException as error:  # noqa: BLE001
            primary = error

        try:
            if self._archive_started:
                await _settle(asyncio.create_task(self._finish(owner, capture)))
        except BaseException as error:
            if primary is None:
                raise
            if primary is not error:
                primary.add_note(f"Archive finalization failed: {error!r}")
        finally:
            self._owner = None
        if primary is not None:
            raise primary

    async def on_profile_applied(self, revision: AppliedPollingRevision) -> None:
        if (
            self._owner is None
            or self._owner.snapshot().session_id != revision.session_id
        ):
            raise RuntimeError("Profile observer has no matching session")
        await self._persist(
            lambda confirm: self._writer.append_revision(revision, on_commit=confirm),
            revision=revision.revision,
        )

    async def _persist(
        self,
        operation: Callable[[_OnCommit], Awaitable[None]],
        *,
        event: DiagnosticEvent | None = None,
        revision: int | None = None,
    ) -> None:
        committed = False

        def confirm() -> None:
            nonlocal committed
            committed = True
            if revision is None:
                self.committed_polls += 1
            else:
                self.committed_revision = revision
            if event is not None:
                self._last_event = event.trigger.sequence

        try:
            await operation(confirm)
        except BaseException as error:
            if not committed:
                self._storage_error = error
            raise

    def _unwritten_event(
        self, capture: DiagnosticCapture | None
    ) -> DiagnosticEvent | None:
        if capture is None:
            return None
        event = capture.latest_event()
        if event is not None and event.trigger.sequence != self._last_event:
            return event
        return None

    async def _finish(
        self, owner: DiagnosticSessionOwner, capture: DiagnosticCapture | None
    ) -> None:
        snapshot = owner.snapshot()
        try:
            if capture is not None:
                capture.finish()
            if self._storage_error is None and snapshot.state in _TERMINAL_STATES:
                await self._writer.finish_session(
                    snapshot,
                    event=self._unwritten_event(capture),
                    expected_revision=owner.configuration_snapshot().revision,
                )
                self.archive_status = "finalized"
                return
        except Exception as error:
            try:
                await self._writer.mark_incomplete(
                    snapshot, reason=str(error) or type(error).__name__
                )
                self.archive_status = "incomplete"
            except Exception as secondary:  # noqa: BLE001
                error.add_note(f"Could not mark archive incomplete: {secondary!r}")
            raise
        reason = (
            (str(self._storage_error) or type(self._storage_error).__name__)
            if self._storage_error is not None
            else "Collector terminal snapshot is unavailable"
        )
        await self._writer.mark_incomplete(snapshot, reason=reason)
        self.archive_status = "incomplete"
