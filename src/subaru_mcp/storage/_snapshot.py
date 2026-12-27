"""One read-only transaction for the lifetime of a replay session."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from subaru_mcp.storage._reader import SQLiteReader
from subaru_mcp.storage._records import ArchivedPoll, decode_poll


class ArchiveSnapshot(SQLiteReader):
    def __init__(
        self, path: str | Path, session_id: str, *, allow_incomplete: bool
    ) -> None:
        super().__init__(path)
        try:
            self._db.execute("BEGIN")
            self.session = self.read_session(session_id)
            if self.session.archive_status != "finalized" and not allow_incomplete:
                raise ValueError("Incomplete archive requires explicit prefix access")
            self.last_sequence = self._check_sequence()
        except BaseException:
            self.close()
            raise

    def ensure_active(self) -> None:
        if not self._db.in_transaction:
            raise sqlite3.DatabaseError("Archive snapshot lost")

    def _check_sequence(self) -> int:
        # UTC can move backwards. Only the monotonic completion times are ordered.
        count, invalid = self._db.execute(
            """WITH ordered AS (
                   SELECT sequence, monotonic_ns,
                          row_number() OVER by_sequence - 1 AS expected,
                          lag(monotonic_ns) OVER by_sequence AS previous_ns
                   FROM polls WHERE session_id = ?
                   WINDOW by_sequence AS (ORDER BY sequence)
               )
               SELECT count(*), max(sequence != expected OR monotonic_ns < previous_ns)
               FROM ordered""",
            (self.session.session_id,),
        ).fetchone()
        if invalid:
            raise sqlite3.DatabaseError("Invalid archive sequence or monotonic time")
        return int(count) - 1

    def profile_summary(self) -> tuple[int, tuple[tuple[str, str], ...]]:
        self.ensure_active()
        key = (self.session.session_id,)
        revision = self._db.execute(
            "SELECT max(revision) FROM profile_revisions WHERE session_id=?", key
        ).fetchone()[0]
        if revision is None:
            raise sqlite3.DatabaseError("Missing initial revision")
        with closing(
            self._db.execute(
                """SELECT DISTINCT parameter_id, unit FROM profile_tasks
               WHERE session_id=? ORDER BY parameter_id, unit LIMIT 1025""",
                key,
            )
        ) as rows:
            parameters = tuple((row[0], row[1]) for row in rows)
        if len(parameters) > 1024:
            raise ValueError("limit_exceeded")
        return int(revision), parameters

    def polls(
        self, start: int, end: int, parameter_id: str | None, limit: int
    ) -> Iterator[ArchivedPoll]:
        self.ensure_active()
        with closing(
            self._db.execute(
                """SELECT * FROM polls WHERE session_id = ? AND sequence BETWEEN ? AND ?
               AND (? IS NULL OR parameter_id = ?) ORDER BY sequence LIMIT ?""",
                (
                    self.session.session_id,
                    start,
                    end,
                    parameter_id,
                    parameter_id,
                    limit,
                ),
            )
        ) as rows:
            for row in rows:
                yield decode_poll(row, self.session.protocol)

    def event_headers(
        self, start: int, parameter_id: str | None, limit: int
    ) -> tuple[sqlite3.Row, ...]:
        self.ensure_active()
        # Restrict the event keys before aggregating their context. A page
        # never materializes the underlying observations or their raw data.
        with closing(
            self._db.execute(
                """WITH page AS (
                   SELECT * FROM diagnostic_events
                   WHERE session_id = ? AND trigger_sequence >= ?
                     AND (? IS NULL OR parameter_id = ?)
                   ORDER BY trigger_sequence LIMIT ?
               )
               SELECT page.*, count(CASE WHEN side='before' THEN 1 END) AS n_before,
                      count(CASE WHEN side='after' THEN 1 END) AS n_after,
                      min(record_sequence) AS first_context, max(record_sequence) AS last_context
               FROM page LEFT JOIN event_records USING (session_id, trigger_sequence)
               GROUP BY page.trigger_sequence ORDER BY page.trigger_sequence""",
                (self.session.session_id, start, parameter_id, parameter_id, limit),
            )
        ) as rows:
            return tuple(rows)
