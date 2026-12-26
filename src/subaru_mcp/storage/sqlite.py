"""Transactional SQLite writer for one connection and one calling thread."""

import sqlite3
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.registry.model import Protocol
from subaru_mcp.scheduler.model import PollingTask
from subaru_mcp.scheduler.selection import select_next
from subaru_mcp.storage._database import open_database, session_row, transaction
from subaru_mcp.storage._reader import SQLiteReader
from subaru_mcp.storage._records import (
    decode_poll,
    number_columns,
    optional_utc_text,
    raw_columns,
    sqlite_int,
    utc_text,
)
from subaru_mcp.telemetry.capture import CloseReason, DiagnosticEvent, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryFailure, TelemetryRecord, quality_of

__all__ = ["SQLiteReader", "SQLiteStore"]


class SQLiteStore:
    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 1000) -> None:
        self._db = open_database(
            Path(path).resolve(), busy_timeout_ms=busy_timeout_ms, read_only=False
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def start_session(
        self, config: SessionConfig, tasks: tuple[PollingTask, ...]
    ) -> None:
        with transaction(self._db):
            self._db.execute(
                "INSERT INTO sessions (session_id, protocol) VALUES (?, ?)",
                (config.session_id, config.protocol.value),
            )
            self._insert_revision(config.session_id, config.protocol, 0, 0, None, tasks)

    def append_revision(
        self,
        session_id: str,
        *,
        revision: int,
        effective_from_sequence: int,
        applied_monotonic_ns: int,
        tasks: tuple[PollingTask, ...],
    ) -> None:
        sqlite_int(revision, "revision", minimum=1)
        sqlite_int(effective_from_sequence, "effective sequence")
        sqlite_int(applied_monotonic_ns, "application time")
        with transaction(self._db):
            session = self._open_session(session_id)
            previous = self._last_revision(session_id)
            next_sequence, last_ns = self._poll_position(session_id)
            if revision != previous["revision"] + 1:
                raise ValueError("Profile revision must follow the archived revision")
            if effective_from_sequence != next_sequence:
                raise ValueError("Profile revision must begin at the next sequence")
            previous_ns = previous["applied_monotonic_ns"]
            if applied_monotonic_ns < max(last_ns, previous_ns or 0):
                raise ValueError("Profile application time moved backwards")
            self._insert_revision(
                session_id,
                Protocol(session["protocol"]),
                revision,
                effective_from_sequence,
                applied_monotonic_ns,
                tasks,
            )

    def append_poll(
        self,
        record: TelemetryRecord,
        *,
        revision: int,
        event: DiagnosticEvent | None = None,
        started_utc: datetime | None = None,
    ) -> None:
        if not isinstance(record, (TelemetrySample, TelemetryFailure)):
            raise ValueError("Invalid telemetry record")  # noqa: TRY004
        sqlite_int(record.sequence, "sequence")
        sqlite_int(record.monotonic_ns, "monotonic time")
        sqlite_int(record.latency_ns, "latency")
        sqlite_int(revision, "revision")
        with transaction(self._db):
            session = self._open_session(record.session_id)
            if Protocol(session["protocol"]) is not record.protocol:
                raise ValueError("Record protocol does not match the archived session")
            profile = self._last_revision(record.session_id)
            if revision != profile["revision"]:
                raise ValueError("Poll must refer to the current archived revision")
            applied_ns = profile["applied_monotonic_ns"]
            if (
                applied_ns is not None
                and record.monotonic_ns - record.latency_ns < applied_ns
            ):
                raise ValueError("Poll started before its profile was applied")
            next_sequence, last_ns = self._poll_position(record.session_id)
            if record.sequence != next_sequence or record.monotonic_ns < last_ns:
                raise ValueError("Poll sequence or monotonic time is out of order")
            self._insert_poll(record, revision)
            if event is not None:
                self._insert_event(
                    record.session_id,
                    record.protocol,
                    event,
                    "window_filled",
                    record.sequence,
                )
            start = self._known_start(session, started_utc)
            if start != session["started_utc"]:
                self._db.execute(
                    "UPDATE sessions SET started_utc = ? WHERE session_id = ?",
                    (start, record.session_id),
                )

    def finish_session(
        self,
        snapshot: SessionSnapshot,
        *,
        event: DiagnosticEvent | None = None,
        expected_revision: int | None = None,
    ) -> None:
        if snapshot.state not in (SessionState.STOPPED, SessionState.FAILED):
            raise ValueError("A terminal collector snapshot is required")
        with transaction(self._db):
            session = self._open_session(snapshot.session_id)
            self._check_snapshot_protocol(session, snapshot)
            if expected_revision is not None:
                archived = self._last_revision(snapshot.session_id)
                if archived["revision"] != expected_revision:
                    raise RuntimeError(
                        "Archived revision differs from the terminal profile revision"
                    )
            if event is not None:
                next_sequence, _ = self._poll_position(snapshot.session_id)
                self._insert_event(
                    snapshot.session_id,
                    snapshot.protocol,
                    event,
                    "session_ended",
                    next_sequence - 1,
                )
            self._db.execute(
                """UPDATE sessions SET archive_status = 'finalized', started_utc = ?,
                       finished_utc = ?, collector_state = ?, failure_reason = ?
                   WHERE session_id = ?""",
                (
                    self._known_start(session, snapshot.started_at),
                    optional_utc_text(snapshot.finished_at),
                    snapshot.state.value,
                    snapshot.failure_reason,
                    snapshot.session_id,
                ),
            )

    def mark_incomplete(
        self, session_id: str, *, snapshot: SessionSnapshot, reason: str
    ) -> None:
        if session_id != snapshot.session_id:
            raise ValueError("Snapshot belongs to another archived session")
        with transaction(self._db):
            session = self._open_session(session_id)
            self._check_snapshot_protocol(session, snapshot)
            collector_state = (
                snapshot.state.value
                if snapshot.state in (SessionState.STOPPED, SessionState.FAILED)
                else None
            )
            self._db.execute(
                """UPDATE sessions SET archive_status = 'incomplete', archive_error = ?,
                       started_utc = ?, finished_utc = ?, collector_state = ?, failure_reason = ?
                   WHERE session_id = ?""",
                (
                    reason,
                    self._known_start(session, snapshot.started_at),
                    optional_utc_text(snapshot.finished_at),
                    collector_state,
                    snapshot.failure_reason,
                    session_id,
                ),
            )

    def _open_session(self, session_id: str) -> sqlite3.Row:
        try:
            session = session_row(self._db, session_id)
        except KeyError as error:
            raise ValueError("Unknown archived session") from error
        if session["archive_status"] != "open":
            raise ValueError("Archived session is closed")
        return session

    @staticmethod
    def _known_start(session: sqlite3.Row, started_utc: datetime | None) -> str | None:
        previous: str | None = session["started_utc"]
        start = optional_utc_text(started_utc)
        if start is not None and previous is not None and start != previous:
            raise ValueError(
                "Collector start timestamp differs from the archived value"
            )
        return previous if start is None else start

    @staticmethod
    def _check_snapshot_protocol(
        session: sqlite3.Row, snapshot: SessionSnapshot
    ) -> None:
        if Protocol(session["protocol"]) is not snapshot.protocol:
            raise ValueError("Snapshot protocol does not match the archived session")

    def _poll_position(self, session_id: str) -> tuple[int, int]:
        last = self._db.execute(
            "SELECT sequence, monotonic_ns FROM polls WHERE session_id = ? ORDER BY sequence DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        if last is None:
            return 0, 0
        return int(last["sequence"]) + 1, int(last["monotonic_ns"])

    def _last_revision(self, session_id: str) -> sqlite3.Row:
        revision: sqlite3.Row | None = self._db.execute(
            "SELECT * FROM profile_revisions WHERE session_id = ? ORDER BY revision DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        if revision is None:
            raise ValueError("Archived session has no initial profile")
        return revision

    def _insert_revision(
        self,
        session_id: str,
        protocol: Protocol,
        revision: int,
        effective_from_sequence: int,
        applied_monotonic_ns: int | None,
        tasks: tuple[PollingTask, ...],
    ) -> None:
        select_next(tasks, now_ns=0)  # Reuse the collector's schedule validation.
        task_rows = []
        for position, task in enumerate(tasks):
            definition = task.parameter.definition
            if definition.protocol is not protocol:
                raise ValueError("Profile protocol does not match the archived session")
            task_rows.append(
                (
                    session_id,
                    revision,
                    definition.id,
                    position,
                    sqlite_int(task.interval_ns, "polling interval", minimum=1),
                    definition.priority.value,
                    definition.unit,
                    definition.address,
                    definition.byte_length,
                    definition.conversion,
                    definition.source,
                )
            )
        self._db.execute(
            """INSERT INTO profile_revisions
               (session_id, revision, effective_from_sequence, applied_monotonic_ns)
               VALUES (?, ?, ?, ?)""",
            (session_id, revision, effective_from_sequence, applied_monotonic_ns),
        )
        self._db.executemany(
            """INSERT INTO profile_tasks
               (session_id, revision, parameter_id, position, interval_ns, priority, unit,
                address, byte_length, conversion, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            task_rows,
        )

    def _insert_poll(self, record: TelemetryRecord, revision: int) -> None:
        if isinstance(record, TelemetrySample):
            integer, real = number_columns(record.value)
            unit, failure_kind, reason = record.unit, None, None
        else:
            integer, real = None, None
            unit, failure_kind, reason = None, record.kind.value, record.reason
        self._db.execute(
            """INSERT INTO polls
               (session_id, sequence, revision, parameter_id, finished_utc, monotonic_ns, latency_ns,
                quality, value_integer, value_real, unit, failure_kind, failure_reason,
                raw_kind, raw_blob, raw_text)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.session_id,
                record.sequence,
                revision,
                record.parameter_id,
                utc_text(record.timestamp_utc),
                record.monotonic_ns,
                record.latency_ns,
                quality_of(record).value,
                integer,
                real,
                unit,
                failure_kind,
                reason,
                *raw_columns(record.raw),
            ),
        )

    def _insert_event(
        self,
        session_id: str,
        protocol: Protocol,
        event: DiagnosticEvent,
        reason: CloseReason,
        closing_sequence: int,
    ) -> None:
        before = sqlite_int(event.requested_before, "before count")
        after = sqlite_int(event.requested_after, "after count")
        anchor, rule = event.trigger, event.rule
        if not isinstance(anchor, TelemetrySample) or not isinstance(
            rule, ThresholdRule
        ):
            raise ValueError("Invalid diagnostic event anchor or rule")  # noqa: TRY004
        if (
            event.close_reason != reason
            or len(event.before) > before
            or len(event.after) > after
            or (len(event.after) == after) != (reason == "window_filled")
            or anchor.sequence + len(event.after) != closing_sequence
            or anchor.parameter_id != rule.parameter_id
            or anchor.unit != rule.unit
            or anchor.value < rule.threshold
        ):
            raise ValueError("Diagnostic event does not match its saved window")
        self._verify_event_record(session_id, protocol, anchor, anchor.sequence)
        for position, record in enumerate(
            event.before, anchor.sequence - len(event.before)
        ):
            self._verify_event_record(session_id, protocol, record, position)
        for position, record in enumerate(event.after, anchor.sequence + 1):
            self._verify_event_record(session_id, protocol, record, position)
        self._db.execute(
            """INSERT INTO diagnostic_events
               (session_id, trigger_sequence, parameter_id, unit, threshold_integer,
                threshold_real, requested_before, requested_after, close_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id,
                anchor.sequence,
                rule.parameter_id,
                rule.unit,
                *number_columns(rule.threshold),
                before,
                after,
                reason,
            ),
        )
        self._db.executemany(
            """INSERT INTO event_records (session_id, trigger_sequence, side, position, record_sequence)
               VALUES (?, ?, ?, ?, ?)""",
            (
                (session_id, anchor.sequence, side, position, record.sequence)
                for side, records in (("before", event.before), ("after", event.after))
                for position, record in enumerate(records)
            ),
        )

    def _verify_event_record(
        self,
        session_id: str,
        protocol: Protocol,
        record: TelemetryRecord,
        sequence: int,
    ) -> None:
        if (
            record.session_id != session_id
            or record.protocol is not protocol
            or record.sequence != sequence
        ):
            raise ValueError("Out-of-order or foreign event record")
        row = self._db.execute(
            "SELECT * FROM polls WHERE session_id = ? AND sequence = ?",
            (session_id, sequence),
        ).fetchone()
        if row is None or decode_poll(row, protocol).record != record:
            raise ValueError("Event refers to an unarchived record")
