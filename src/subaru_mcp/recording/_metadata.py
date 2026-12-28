"""Attribute a primary failure to the operation that raised it."""

from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal, Self

from subaru_mcp.collector.executor import DiagnosticReadingExecutor
from subaru_mcp.collector.model import (
    AppliedPollingRevision,
    SessionConfig,
    SessionSnapshot,
)
from subaru_mcp.collector.outcome import DiagnosticOutcome
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.storage.recording import AsyncSQLiteWriter
from subaru_mcp.telemetry.capture import DiagnosticEvent
from subaru_mcp.telemetry.clock import Clock
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryRecord

FailureCategory = Literal["discovery", "collection", "storage", "unknown"]
_RECENT_MARKS = 16


class FailureOrigins:
    """Remember an exception's source without replacing or wrapping it.

    Only the exact exception object observed at a boundary is attributed.
    Secondary exceptions and identical copies raised at another boundary stay
    independent, so classification never relies on a class name or message.
    The bounded history retains only the most recent marks; it is enough for
    the primary error and every secondary failure of one run, and a long
    sequence of retried poll failures cannot grow it without bound.
    """

    def __init__(self) -> None:
        self._marks: deque[tuple[BaseException, FailureCategory]] = deque(
            maxlen=_RECENT_MARKS
        )

    def mark(self, error: BaseException, category: FailureCategory) -> None:
        if not isinstance(error, Exception):
            return
        for previous, _ in self._marks:
            if previous is error:
                return
        self._marks.append((error, category))

    def category_of(self, error: BaseException) -> FailureCategory:
        for previous, category in reversed(self._marks):
            if previous is error:
                return category
        return "unknown"


class FailureTrackingExecutor(DiagnosticReadingExecutor):
    """Delegate to the real executor and attribute collection failures.

    The wrapped executor has already passed the base-class validation, so the
    proxy only forwards the operations used by the collection loop.
    """

    def __init__(
        self, inner: DiagnosticReadingExecutor, origins: FailureOrigins
    ) -> None:
        self._inner = inner
        self._origins = origins

    @property
    def config(self) -> SessionConfig:
        return self._inner.config

    @property
    def clock(self) -> Clock:
        return self._inner.clock

    def validate_profile(self, tasks: tuple[PollingTask, ...]) -> None:
        self._inner.validate_profile(tasks)

    async def execute(self, task: PollingTask, *, sequence: int) -> TelemetrySample:
        try:
            return await self._inner.execute(task, sequence=sequence)
        except BaseException as error:
            self._origins.mark(error, "collection")
            raise

    async def execute_record(
        self, task: PollingTask, *, sequence: int
    ) -> DiagnosticOutcome:
        try:
            outcome = await self._inner.execute_record(task, sequence=sequence)
        except BaseException as error:
            self._origins.mark(error, "collection")
            raise
        if outcome.error is not None:
            self._origins.mark(outcome.error, "collection")
        return outcome


class FailureTrackingWriter(AsyncSQLiteWriter):
    """Mark exceptions raised by a writer operation as storage failures."""

    def __init__(self, path: str | Path, origins: FailureOrigins) -> None:
        super().__init__(path)
        self._origins = origins

    def _mark(self, error: BaseException) -> None:
        self._origins.mark(error, "storage")

    async def __aenter__(self) -> Self:
        try:
            return await super().__aenter__()
        except BaseException as error:
            self._mark(error)
            raise

    async def start_session(
        self,
        config: SessionConfig,
        tasks: tuple[PollingTask, ...],
        *,
        on_commit: Callable[[], None] | None = None,
    ) -> None:
        try:
            await super().start_session(config, tasks, on_commit=on_commit)
        except BaseException as error:
            self._mark(error)
            raise

    async def append_revision(
        self,
        revision: AppliedPollingRevision,
        *,
        on_commit: Callable[[], None] | None = None,
    ) -> None:
        try:
            await super().append_revision(revision, on_commit=on_commit)
        except BaseException as error:
            self._mark(error)
            raise

    async def append_poll(
        self,
        record: TelemetryRecord,
        *,
        revision: int,
        event: DiagnosticEvent | None = None,
        started_utc: datetime | None = None,
        on_commit: Callable[[], None] | None = None,
    ) -> None:
        try:
            await super().append_poll(
                record,
                revision=revision,
                event=event,
                started_utc=started_utc,
                on_commit=on_commit,
            )
        except BaseException as error:
            self._mark(error)
            raise

    async def finish_session(
        self,
        snapshot: SessionSnapshot,
        *,
        event: DiagnosticEvent | None = None,
        expected_revision: int | None = None,
    ) -> None:
        try:
            await super().finish_session(
                snapshot, event=event, expected_revision=expected_revision
            )
        except BaseException as error:
            self._mark(error)
            raise

    async def mark_incomplete(self, snapshot: SessionSnapshot, *, reason: str) -> None:
        try:
            await super().mark_incomplete(snapshot, reason=reason)
        except BaseException as error:
            self._mark(error)
            raise
