"""Read-only archive queries and atomic publication of session CSV files."""

import csv
import os
import tempfile
from collections.abc import Generator
from contextlib import closing
from pathlib import Path
from types import TracebackType
from typing import Self

from subaru_mcp.collector.model import SessionState
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.storage._database import open_database, session_row
from subaru_mcp.storage._records import (
    ArchivedPoll,
    ArchivedProfileTask,
    ArchivedRevision,
    ArchivedSession,
    decode_number,
    decode_poll,
    decode_utc,
    raw_columns,
    utc_text,
)
from subaru_mcp.telemetry.capture import DiagnosticEvent, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import TelemetryRecord

_CSV_HEADER = (
    "session_id",
    "protocol",
    "archive_status",
    "sequence",
    "revision",
    "parameter_id",
    "started_monotonic_ns",
    "finished_monotonic_ns",
    "latency_ns",
    "finished_utc",
    "quality",
    "value",
    "unit",
    "failure_kind",
    "failure_reason",
    "raw_kind",
    "raw",
)


class SQLiteReader:
    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 1000) -> None:
        self._path = Path(path).resolve()
        self._db = open_database(
            self._path, busy_timeout_ms=busy_timeout_ms, read_only=True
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

    def read_session(self, session_id: str) -> ArchivedSession:
        row = session_row(self._db, session_id)
        state = row["collector_state"]
        return ArchivedSession(
            session_id,
            Protocol(row["protocol"]),
            row["archive_status"],
            decode_utc(row["started_utc"]),
            decode_utc(row["finished_utc"]),
            SessionState(state) if state is not None else None,
            row["failure_reason"],
            row["archive_error"],
        )

    def read_revisions(
        self, session_id: str
    ) -> Generator[ArchivedRevision, None, None]:
        session_row(self._db, session_id)
        with closing(
            self._db.execute(
                "SELECT * FROM profile_revisions WHERE session_id = ? ORDER BY revision",
                (session_id,),
            )
        ) as revisions:
            for row in revisions:
                with closing(
                    self._db.execute(
                        """SELECT * FROM profile_tasks
                       WHERE session_id = ? AND revision = ? ORDER BY position""",
                        (session_id, row["revision"]),
                    )
                ) as tasks:
                    profile = tuple(
                        ArchivedProfileTask(
                            task["parameter_id"],
                            task["interval_ns"],
                            Priority(task["priority"]),
                            task["unit"],
                            task["address"],
                            task["byte_length"],
                            task["conversion"],
                            task["source"],
                        )
                        for task in tasks
                    )
                yield ArchivedRevision(
                    row["revision"],
                    row["effective_from_sequence"],
                    row["applied_monotonic_ns"],
                    profile,
                )

    def read_polls(self, session_id: str) -> Generator[ArchivedPoll, None, None]:
        protocol = self.read_session(session_id).protocol
        with closing(
            self._db.execute(
                "SELECT * FROM polls WHERE session_id = ? ORDER BY sequence",
                (session_id,),
            )
        ) as polls:
            for row in polls:
                yield decode_poll(row, protocol)

    def read_events(self, session_id: str) -> Generator[DiagnosticEvent, None, None]:
        protocol = self.read_session(session_id).protocol
        with closing(
            self._db.execute(
                "SELECT * FROM diagnostic_events WHERE session_id = ? ORDER BY trigger_sequence",
                (session_id,),
            )
        ) as events:
            for row in events:
                sequence = row["trigger_sequence"]
                anchor_row = self._db.execute(
                    "SELECT * FROM polls WHERE session_id = ? AND sequence = ?",
                    (session_id, sequence),
                ).fetchone()
                if anchor_row is None:
                    raise ValueError("Archived event has no trigger poll")
                trigger = decode_poll(anchor_row, protocol).record
                if not isinstance(trigger, TelemetrySample):
                    raise ValueError("Archived event trigger is not a measurement")  # noqa: TRY004
                rule = ThresholdRule(
                    row["parameter_id"],
                    row["unit"],
                    decode_number(row["threshold_integer"], row["threshold_real"]),
                )
                before, after = self._event_context(session_id, sequence, protocol)
                yield DiagnosticEvent(
                    rule,
                    trigger,
                    before,
                    after,
                    row["requested_before"],
                    row["requested_after"],
                    row["close_reason"],
                )

    def _event_context(
        self, session_id: str, sequence: int, protocol: Protocol
    ) -> tuple[tuple[TelemetryRecord, ...], tuple[TelemetryRecord, ...]]:
        records: dict[str, list[TelemetryRecord]] = {"before": [], "after": []}
        with closing(
            self._db.execute(
                """SELECT polls.*, event_records.side FROM event_records JOIN polls
                 ON polls.session_id = event_records.session_id
                AND polls.sequence = event_records.record_sequence
               WHERE event_records.session_id = ? AND trigger_sequence = ?
               ORDER BY event_records.side, event_records.position""",
                (session_id, sequence),
            )
        ) as context:
            for row in context:
                records[row["side"]].append(decode_poll(row, protocol).record)
        return tuple(records["before"]), tuple(records["after"])

    def export_csv(
        self, session_id: str, destination: str | Path, *, overwrite: bool = False
    ) -> None:
        archive = self.read_session(session_id)
        target = Path(destination)
        self._check_csv_path(target)
        if not overwrite and (target.exists() or target.is_symlink()):
            raise FileExistsError(f"CSV already exists: {target}")
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            staged = Path(directory) / "session.csv"
            with staged.open("x", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(_CSV_HEADER)
                with closing(self.read_polls(session_id)) as polls:
                    for poll in polls:
                        writer.writerow(_csv_row(archive, poll))
                stream.flush()
                os.fsync(stream.fileno())
            self._check_csv_path(target)
            if overwrite:
                os.replace(staged, target)
            else:
                # The link publishes the complete file without replacing an existing path.
                os.link(staged, target)

    def _check_csv_path(self, target: Path) -> None:
        resolved = target.resolve()
        protected = (
            self._path,
            *(Path(f"{self._path}{suffix}") for suffix in ("-journal", "-wal", "-shm")),
        )
        for path in protected:
            if resolved == path.resolve() or (
                target.exists() and path.exists() and target.samefile(path)
            ):
                raise ValueError("CSV destination aliases the SQLite archive")


def _csv_row(archive: ArchivedSession, poll: ArchivedPoll) -> tuple[object, ...]:
    record = poll.record
    if isinstance(record, TelemetrySample):
        value, unit, failure_kind, failure_reason = (
            record.value,
            record.unit,
            None,
            None,
        )
    else:
        value, unit, failure_kind, failure_reason = (
            None,
            None,
            record.kind.value,
            record.reason,
        )
    raw_kind, blob, text = raw_columns(record.raw)
    return (
        record.session_id,
        record.protocol.value,
        archive.archive_status,
        record.sequence,
        poll.revision,
        record.parameter_id,
        poll.started_monotonic_ns,
        record.monotonic_ns,
        record.latency_ns,
        utc_text(record.timestamp_utc),
        poll.quality.value,
        value,
        unit,
        failure_kind,
        failure_reason,
        raw_kind,
        blob.hex() if blob is not None else text,
    )
