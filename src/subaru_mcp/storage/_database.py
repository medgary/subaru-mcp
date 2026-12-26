"""SQLite format v1 and explicit transaction boundaries."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_APPLICATION_ID = 0x53424D43  # SBMC
_VERSION = 1
_SCHEMA = (
    """CREATE TABLE sessions (
        session_id TEXT NOT NULL PRIMARY KEY,
        protocol TEXT NOT NULL CHECK (protocol IN ('obd', 'ssm')),
        archive_status TEXT NOT NULL DEFAULT 'open'
            CHECK (archive_status IN ('open', 'finalized', 'incomplete')),
        started_utc TEXT,
        finished_utc TEXT,
        collector_state TEXT CHECK (collector_state IN ('stopped', 'failed')),
        failure_reason TEXT,
        archive_error TEXT
    )""",
    """CREATE TABLE profile_revisions (
        session_id TEXT NOT NULL REFERENCES sessions(session_id),
        revision INTEGER NOT NULL CHECK (revision >= 0),
        effective_from_sequence INTEGER NOT NULL CHECK (effective_from_sequence >= 0),
        applied_monotonic_ns INTEGER,
        PRIMARY KEY (session_id, revision),
        CHECK ((revision = 0 AND effective_from_sequence = 0 AND applied_monotonic_ns IS NULL)
            OR (revision > 0 AND applied_monotonic_ns IS NOT NULL AND applied_monotonic_ns >= 0))
    )""",
    """CREATE TABLE profile_tasks (
        session_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        parameter_id TEXT NOT NULL,
        position INTEGER NOT NULL CHECK (position >= 0),
        interval_ns INTEGER NOT NULL CHECK (interval_ns > 0),
        priority TEXT NOT NULL,
        unit TEXT NOT NULL,
        address INTEGER NOT NULL,
        byte_length INTEGER NOT NULL,
        conversion TEXT NOT NULL,
        source TEXT NOT NULL,
        PRIMARY KEY (session_id, revision, parameter_id),
        UNIQUE (session_id, revision, position),
        FOREIGN KEY (session_id, revision) REFERENCES profile_revisions(session_id, revision)
    )""",
    """CREATE TABLE polls (
        session_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        revision INTEGER NOT NULL,
        parameter_id TEXT NOT NULL,
        finished_utc TEXT NOT NULL,
        monotonic_ns INTEGER NOT NULL CHECK (monotonic_ns >= 0),
        latency_ns INTEGER NOT NULL CHECK (latency_ns BETWEEN 0 AND monotonic_ns),
        quality TEXT NOT NULL CHECK (quality IN ('good', 'missing', 'invalid', 'error')),
        value_integer INTEGER,
        value_real REAL,
        unit TEXT,
        failure_kind TEXT,
        failure_reason TEXT,
        raw_kind TEXT NOT NULL,
        raw_blob BLOB,
        raw_text TEXT,
        PRIMARY KEY (session_id, sequence),
        FOREIGN KEY (session_id, revision, parameter_id)
            REFERENCES profile_tasks(session_id, revision, parameter_id),
        CHECK ((quality = 'good' AND unit IS NOT NULL AND failure_kind IS NULL
                AND failure_reason IS NULL AND (value_integer IS NULL) != (value_real IS NULL))
            OR (quality != 'good' AND unit IS NULL AND failure_kind IS NOT NULL
                AND failure_reason IS NOT NULL AND value_integer IS NULL AND value_real IS NULL)),
        CHECK ((raw_kind = 'none' AND raw_blob IS NULL AND raw_text IS NULL AND quality != 'good')
            OR (raw_kind = 'ssm_bytes' AND typeof(raw_blob) = 'blob' AND raw_text IS NULL)
            OR (raw_kind = 'obd_lines' AND raw_blob IS NULL AND typeof(raw_text) = 'text'))
    )""",
    """CREATE TABLE diagnostic_events (
        session_id TEXT NOT NULL,
        trigger_sequence INTEGER NOT NULL,
        parameter_id TEXT NOT NULL,
        unit TEXT NOT NULL,
        threshold_integer INTEGER,
        threshold_real REAL,
        requested_before INTEGER NOT NULL CHECK (requested_before >= 0),
        requested_after INTEGER NOT NULL CHECK (requested_after >= 0),
        close_reason TEXT NOT NULL CHECK (close_reason IN ('window_filled', 'session_ended')),
        PRIMARY KEY (session_id, trigger_sequence),
        FOREIGN KEY (session_id, trigger_sequence) REFERENCES polls(session_id, sequence),
        CHECK ((threshold_integer IS NULL) != (threshold_real IS NULL))
    )""",
    """CREATE TABLE event_records (
        session_id TEXT NOT NULL,
        trigger_sequence INTEGER NOT NULL,
        side TEXT NOT NULL CHECK (side IN ('before', 'after')),
        position INTEGER NOT NULL CHECK (position >= 0),
        record_sequence INTEGER NOT NULL,
        PRIMARY KEY (session_id, trigger_sequence, side, position),
        UNIQUE (session_id, trigger_sequence, record_sequence),
        FOREIGN KEY (session_id, trigger_sequence)
            REFERENCES diagnostic_events(session_id, trigger_sequence),
        FOREIGN KEY (session_id, record_sequence) REFERENCES polls(session_id, sequence),
        CHECK ((side = 'before' AND record_sequence < trigger_sequence)
            OR (side = 'after' AND record_sequence > trigger_sequence))
    )""",
)


@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[None]:
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException as error:
        if db.in_transaction:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error as rollback_error:
                error.add_note(f"SQLite rollback failed: {rollback_error}")
        raise


def _format_id(db: sqlite3.Connection) -> tuple[int, int]:
    return (
        int(db.execute("PRAGMA application_id").fetchone()[0]),
        int(db.execute("PRAGMA user_version").fetchone()[0]),
    )


def _verify_or_create(db: sqlite3.Connection, *, read_only: bool) -> None:
    identity = _format_id(db)
    if identity == (_APPLICATION_ID, _VERSION):
        return
    if read_only or identity != (0, 0):
        raise ValueError("Unsupported SQLite archive format")
    if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
        raise ValueError("SQLite file belongs to another application")
    with transaction(db):
        # A concurrent opener may have initialized the file before this lock.
        identity = _format_id(db)
        if identity == (_APPLICATION_ID, _VERSION):
            return
        if (
            identity != (0, 0)
            or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None
        ):
            raise ValueError("Unsupported SQLite archive format")
        for statement in _SCHEMA:
            db.execute(statement)
        db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
        db.execute(f"PRAGMA user_version={_VERSION}")


def open_database(
    path: Path, *, busy_timeout_ms: int, read_only: bool
) -> sqlite3.Connection:
    if type(busy_timeout_ms) is not int or not 0 <= busy_timeout_ms <= 2**31 - 1:
        raise ValueError("Invalid SQLite busy timeout")
    location = f"{path.as_uri()}?mode=ro" if read_only else str(path)
    db = sqlite3.connect(
        location, timeout=busy_timeout_ms / 1000, uri=read_only, autocommit=True
    )
    try:
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        db.execute("PRAGMA foreign_keys=ON")
        enabled = db.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or enabled[0] != 1:
            raise sqlite3.OperationalError("SQLite foreign keys are unavailable")
        _verify_or_create(db, read_only=read_only)
        if not read_only:
            mode = db.execute("PRAGMA journal_mode=DELETE").fetchone()
            if mode is None or mode[0] != "delete":
                raise sqlite3.OperationalError("SQLite rollback journal is unavailable")
            db.execute("PRAGMA synchronous=FULL")
    except BaseException:
        db.close()
        raise
    return db


def session_row(db: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row is None:
        raise KeyError(session_id)
    return row
