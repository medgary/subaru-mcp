"""Step through a single session or request independent bounded views."""

import re
import sqlite3
from collections.abc import Generator, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Self
from weakref import WeakSet

from subaru_mcp.replay._stats import Statistics, summarize
from subaru_mcp.storage._records import (
    ArchivedPoll,
    ArchivedRevision,
    ArchivedSession,
    ArchiveStatus,
    decode_number,
    sqlite_int,
)
from subaru_mcp.storage._snapshot import ArchiveSnapshot
from subaru_mcp.telemetry.capture import CloseReason, DiagnosticEvent, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, TelemetryFailure


@dataclass(frozen=True)
class ReplayStep:
    archive_status: ArchiveStatus
    item: ArchivedRevision | ArchivedPoll | DiagnosticEvent | ArchivedSession


@dataclass(frozen=True)
class Page[T]:
    archive_status: ArchiveStatus
    items: tuple[T, ...]
    next_key: int | None


@dataclass(frozen=True)
class SampleView:
    sequence: int
    revision: int
    parameter_id: str
    timestamp_utc: datetime
    monotonic_ns: int
    latency_ns: int
    quality: DataQuality
    value: int | float | None
    unit: str | None
    failure_kind: FailureKind | None

    @classmethod
    def from_poll(cls, poll: ArchivedPoll) -> Self:
        record = poll.record
        return cls(
            record.sequence,
            poll.revision,
            record.parameter_id,
            record.timestamp_utc,
            record.monotonic_ns,
            record.latency_ns,
            poll.quality,
            record.value if isinstance(record, TelemetrySample) else None,
            record.unit if isinstance(record, TelemetrySample) else None,
            record.kind if isinstance(record, TelemetryFailure) else None,
        )


@dataclass(frozen=True)
class EventView:
    trigger_sequence: int
    rule: ThresholdRule
    close_reason: CloseReason
    requested_before: int
    requested_after: int
    before_count: int
    after_count: int
    first_sequence: int
    last_sequence: int

    @classmethod
    def from_row(cls, row: sqlite3.Row, session_end: int) -> Self:
        trigger = row["trigger_sequence"]
        before, after = row["n_before"], row["n_after"]
        first, last = trigger - before, trigger + after
        if (
            before > row["requested_before"]
            or after > row["requested_after"]
            or (after == row["requested_after"])
            != (row["close_reason"] == "window_filled")
            or (before and row["first_context"] != first)
            or (after and row["last_context"] != last)
            or last > session_end
            or (row["close_reason"] == "session_ended" and last != session_end)
        ):
            raise sqlite3.DatabaseError("Invalid archived event window")
        rule = ThresholdRule(
            row["parameter_id"],
            row["unit"],
            decode_number(row["threshold_integer"], row["threshold_real"]),
        )
        return cls(
            trigger,
            rule,
            row["close_reason"],
            row["requested_before"],
            row["requested_after"],
            before,
            after,
            first,
            last,
        )


def _validate_page(start: int, parameter_id: str | None, limit: int) -> None:
    sqlite_int(start, "page start")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Page size must be between 1 and 100")
    if parameter_id is not None and (
        not isinstance(parameter_id, str)
        or not re.fullmatch(r"[a-z][a-z0-9_]*", parameter_id)
    ):
        raise ValueError("Invalid parameter ID")


def _check_context(event: DiagnosticEvent) -> None:
    anchor = event.trigger.sequence
    for records, start in (
        (event.before, anchor - len(event.before)),
        (event.after, anchor + 1),
    ):
        if any(record.sequence != i for i, record in enumerate(records, start)):
            raise sqlite3.DatabaseError("Discontinuous archived event context")


class ReplaySession:
    """A read-only snapshot. Each iterator starts at revision zero."""

    def __init__(
        self, path: str | Path, session_id: str, *, allow_incomplete: bool = False
    ) -> None:
        if type(allow_incomplete) is not bool:
            raise TypeError("Expected an explicit boolean prefix flag")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("Invalid session ID")
        self._source = ArchiveSnapshot(
            path, session_id, allow_incomplete=allow_incomplete
        )
        self._passes: WeakSet[Generator[ReplayStep, None, None]] = WeakSet()

    def __enter__(self) -> Self:
        self._source.ensure_active()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        try:
            for stream in list(self._passes):
                stream.close()
        finally:
            self._source.close()

    @property
    def session(self) -> ArchivedSession:
        return self._source.session

    @property
    def poll_count(self) -> int:
        return self._source.last_sequence + 1

    def profile_summary(self) -> tuple[int, tuple[tuple[str, str], ...]]:
        return self._source.profile_summary()

    def steps(self) -> Iterator[ReplayStep]:
        self._source.ensure_active()
        stream = self._iterate()
        self._passes.add(stream)
        return stream

    def _iterate(self) -> Generator[ReplayStep, None, None]:
        self._source.ensure_active()
        session_id = self.session.session_id
        with (
            closing(self._source.read_revisions(session_id)) as revisions,
            closing(self._source.read_events(session_id)) as events,
            closing(self._source.read_polls(session_id)) as polls,
        ):
            for step in self._merge(revisions, events, polls):
                yield step
                self._source.ensure_active()

    def _merge(
        self,
        revisions: Iterator[ArchivedRevision],
        events: Iterator[DiagnosticEvent],
        polls: Iterator[ArchivedPoll],
    ) -> Iterator[ReplayStep]:
        status = self.session.archive_status
        revision = next(revisions, None)
        event = next(events, None)
        active = -1
        sequence = 0

        while True:
            while revision is not None and revision.effective_from_sequence == sequence:
                if revision.revision != active + 1:
                    raise sqlite3.DatabaseError("Discontinuous profile revisions")
                active = revision.revision
                yield ReplayStep(status, revision)
                revision = next(revisions, None)
            poll = next(polls, None)
            if poll is None:
                break
            if poll.revision != active or poll.record.sequence != sequence:
                raise sqlite3.DatabaseError("Poll does not match the active profile")
            yield ReplayStep(status, poll)
            if event is not None and event.close_reason == "window_filled":
                if len(event.after) != event.requested_after:
                    raise sqlite3.DatabaseError("Incomplete archived window")
                if event.trigger.sequence + len(event.after) == sequence:
                    _check_context(event)
                    yield ReplayStep(status, event)
                    event = next(events, None)
            sequence += 1

        if active < 0 or revision is not None:
            raise sqlite3.DatabaseError("Invalid profile boundary")
        if event is not None:
            if (
                event.close_reason != "session_ended"
                or len(event.after) >= event.requested_after
                or event.trigger.sequence + len(event.after) != sequence - 1
                or next(events, None) is not None
            ):
                raise sqlite3.DatabaseError("Invalid terminal window")
            _check_context(event)
            yield ReplayStep(status, event)
        yield ReplayStep(status, self.session)

    def query_samples(
        self,
        *,
        from_sequence: int = 0,
        parameter_id: str | None = None,
        limit: int = 50,
    ) -> Page[SampleView]:
        _validate_page(from_sequence, parameter_id, limit)
        polls = self._source.polls(from_sequence, 2**63 - 1, parameter_id, limit + 1)
        rows = tuple(SampleView.from_poll(poll) for poll in polls)
        key = rows[limit].sequence if len(rows) > limit else None
        return Page(self.session.archive_status, rows[:limit], key)

    def get_events(
        self,
        *,
        from_trigger_sequence: int = 0,
        parameter_id: str | None = None,
        limit: int = 50,
    ) -> Page[EventView]:
        _validate_page(from_trigger_sequence, parameter_id, limit)
        headers = self._source.event_headers(
            from_trigger_sequence, parameter_id, limit + 1
        )
        rows = tuple(
            EventView.from_row(row, self._source.last_sequence) for row in headers
        )
        key = rows[limit].trigger_sequence if len(rows) > limit else None
        return Page(self.session.archive_status, rows[:limit], key)

    def get_stats(self, from_sequence: int, to_sequence: int) -> Statistics:
        sqlite_int(from_sequence, "range start")
        sqlite_int(to_sequence, "range end")
        count = to_sequence - from_sequence + 1
        if not 1 <= count <= 10_000:
            raise ValueError("Expected a range of 1 to 10000 polls")
        polls = self._source.polls(from_sequence, to_sequence, None, count)
        return summarize(self.session.archive_status, polls)
