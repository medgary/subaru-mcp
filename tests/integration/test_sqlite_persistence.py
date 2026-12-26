"""Sprint 05.8 file-backed acceptance. Temporary databases only."""

import csv
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest
from test_runtime_polling_configuration_tcp import registry

from subaru_mcp.collector.model import SessionConfig, SessionSnapshot, SessionState
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.telemetry.capture import DiagnosticEvent, ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import DataQuality, FailureKind, TelemetryFailure

STAMP = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC)
SESSION = "sqlite-session"
IDS = {Protocol.OBD: "rpm", Protocol.SSM: "roughness_4"}
UNITS = {Protocol.OBD: "rpm", Protocol.SSM: "count"}
RAW = {
    Protocol.OBD: ('410C0000, "quoted"', "unicode θ\nline two"),
    Protocol.SSM: b"\xe8\x00",
}
INT64_MAX = (1 << 63) - 1
CSV_HEADER = (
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
REJECTED = (ValueError, sqlite3.IntegrityError)


def sqlite_api():
    # Import at the point of use so the complete RED matrix is collected.
    return import_module("subaru_mcp.storage.sqlite")


def profile(protocol):
    catalog = ResolvedParameterCatalog(
        ResolvedParameter(definition, CapabilityStatus.SUPPORTED, "synthetic")
        for definition in registry(protocol).definitions()
    )
    return build_schedule(catalog, protocol=protocol, start_ns=0)


def sample(sequence, *, protocol=Protocol.OBD, session_id=SESSION, value=0):
    return TelemetrySample(
        session_id=session_id,
        sequence=sequence,
        parameter_id=IDS[protocol],
        protocol=protocol,
        timestamp_utc=STAMP + timedelta(microseconds=sequence),
        monotonic_ns=1_000 + sequence * 100,
        latency_ns=35,
        value=value,
        unit=UNITS[protocol],
        raw=RAW[protocol],
    )


def failure(sequence, *, protocol=Protocol.OBD, kind=FailureKind.NO_DATA, raw=None):
    return TelemetryFailure(
        session_id=SESSION,
        sequence=sequence,
        parameter_id=IDS[protocol],
        protocol=protocol,
        timestamp_utc=STAMP + timedelta(microseconds=sequence),
        monotonic_ns=1_000 + sequence * 100,
        latency_ns=35,
        kind=kind,
        reason='Нет данных, "канал"\nвторая строка',
        raw=raw,
    )


def terminal(*, protocol=Protocol.OBD, session_id=SESSION):
    return SessionSnapshot(
        session_id,
        protocol,
        SessionState.STOPPED,
        started_at=STAMP,
        finished_at=STAMP + timedelta(seconds=1),
    )


def event_at(
    trigger, *, before=(), after=(), requested_after=0, close_reason="window_filled"
):
    return DiagnosticEvent(
        rule=ThresholdRule(trigger.parameter_id, trigger.unit, 8),
        trigger=trigger,
        before=before,
        after=after,
        requested_before=1,
        requested_after=requested_after,
        close_reason=close_reason,
    )


def connect(path):
    return closing(sqlite3.connect(path, autocommit=True, timeout=0))


def test_a01_new_file_and_reopen_use_a_versioned_schema(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))

    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("PRAGMA application_id").fetchone()[0] != 0
        tables = {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        }
        assert {
            "sessions",
            "profile_revisions",
            "profile_tasks",
            "polls",
            "diagnostic_events",
            "event_records",
        } <= tables

    with api.SQLiteReader(path) as reader:
        assert reader.read_session(SESSION).archive_status == "open"
        (revision,) = reader.read_revisions(SESSION)
        assert (
            revision.revision,
            revision.effective_from_sequence,
            revision.applied_monotonic_ns,
        ) == (0, 0, None)
        assert tuple(task.parameter_id for task in revision.tasks) == ("rpm", "coolant")


@pytest.mark.parametrize(
    "foreign_version", [0, 99], ids=["foreign", "unsupported-version"]
)
def test_a01_rejects_foreign_or_future_format_without_changing_the_file(
    tmp_path, foreign_version
):
    api = sqlite_api()
    path = tmp_path / "existing.sqlite"
    if foreign_version:
        with api.SQLiteStore(path):
            pass
        with connect(path) as db:
            db.execute("PRAGMA user_version=99")
    else:
        with connect(path) as db:
            db.execute("CREATE TABLE foreign_data (value TEXT NOT NULL)")
            db.execute("INSERT INTO foreign_data VALUES (?)", ("preserve me",))
    original_bytes = path.read_bytes()

    for open_archive in (api.SQLiteStore, api.SQLiteReader):
        with pytest.raises((ValueError, sqlite3.DatabaseError)), open_archive(path):
            pytest.fail("Unsupported database opened")
        assert path.read_bytes() == original_bytes


def test_a01_foreign_keys_are_enforced_on_the_store_connection(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    with api.SQLiteStore(path):
        pass
    with connect(path) as db:
        db.execute("""
            CREATE TRIGGER test_orphan_revision AFTER INSERT ON sessions BEGIN
                INSERT INTO profile_revisions
                    (session_id, revision, effective_from_sequence, applied_monotonic_ns)
                VALUES ('absent-session', 0, 0, NULL);
            END
        """)
    with (
        api.SQLiteStore(path) as store,
        pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"),
    ):
        store.start_session(SessionConfig(SESSION, Protocol.OBD), ())
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM profile_revisions").fetchone() == (0,)


def test_a02_start_and_revision_zero_are_atomic_and_session_id_is_unique(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    config = SessionConfig(SESSION, Protocol.OBD)
    with api.SQLiteStore(path):
        pass
    with connect(path) as db:
        db.execute("""
            CREATE TRIGGER test_revision_error BEFORE INSERT ON profile_revisions BEGIN
                SELECT RAISE(ABORT, 'revision zero failed');
            END
        """)
    with (
        api.SQLiteStore(path) as store,
        pytest.raises(sqlite3.IntegrityError, match="revision zero failed"),
    ):
        store.start_session(config, profile(config.protocol))
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM profile_revisions").fetchone() == (0,)
        db.execute("DROP TRIGGER test_revision_error")
    with api.SQLiteStore(path) as store:
        store.start_session(config, ())
        with pytest.raises(REJECTED):
            store.start_session(config, profile(config.protocol))
        store.finish_session(terminal())
    with api.SQLiteReader(path) as reader:
        archive = reader.read_session(SESSION)
        (initial,) = reader.read_revisions(SESSION)
        assert initial.revision == 0 and initial.tasks == ()
        assert archive.archive_status == "finalized"
        assert archive.collector_state == SessionState.STOPPED
        assert (archive.started_utc, archive.finished_utc) == (
            terminal().started_at,
            terminal().finished_at,
        )
        assert tuple(reader.read_polls(SESSION)) == ()


@pytest.mark.parametrize("protocol", [Protocol.OBD, Protocol.SSM])
def test_a03_round_trips_samples_failures_timing_and_raw(tmp_path, protocol):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    records = (
        sample(0, protocol=protocol),
        failure(1, protocol=protocol),
        failure(2, protocol=protocol, kind=FailureKind.DECODE_ERROR, raw=RAW[protocol]),
        sample(3, protocol=protocol, value=1.25),
    )
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, protocol), profile(protocol))
        for record in records:
            store.append_poll(record, revision=0)
        store.finish_session(terminal(protocol=protocol))

    with api.SQLiteReader(path) as reader:
        polls = tuple(reader.read_polls(SESSION))
        assert reader.read_session(SESSION).protocol is protocol
        assert tuple(poll.record for poll in polls) == records
        assert tuple(poll.revision for poll in polls) == (0, 0, 0, 0)
        assert tuple(poll.started_monotonic_ns for poll in polls) == (
            965,
            1065,
            1165,
            1265,
        )
        assert tuple(poll.quality for poll in polls) == (
            DataQuality.GOOD,
            DataQuality.MISSING,
            DataQuality.INVALID,
            DataQuality.GOOD,
        )
        assert polls[0].record.value == 0
        assert (
            isinstance(polls[1].record, TelemetryFailure)
            and polls[1].record.raw is None
        )
        assert type(polls[2].record.raw) is type(RAW[protocol])


@pytest.mark.parametrize("field", ["value", "monotonic_ns"])
def test_a04_int64_limits_and_backward_utc_preserve_the_durable_prefix(tmp_path, field):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    first = sample(0, value=2**53 + 1)
    second = replace(
        sample(1), timestamp_utc=STAMP - timedelta(days=1), monotonic_ns=INT64_MAX
    )
    outside_range = replace(second, **{field: INT64_MAX + 1})
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(first, revision=0)
        with pytest.raises(ValueError):
            store.append_poll(outside_range, revision=0)
        store.append_poll(second, revision=0)

    with api.SQLiteReader(path) as reader:
        first_poll, second_poll = reader.read_polls(SESSION)
        assert first_poll.record == first and type(first_poll.record.value) is int
        assert second_poll.record == second
        assert second_poll.started_monotonic_ns == INT64_MAX - second.latency_ns


@pytest.mark.parametrize(
    ("record", "revision"),
    [
        pytest.param(sample(0), 0, id="duplicate"),
        pytest.param(sample(2), 0, id="gap"),
        pytest.param(sample(1, session_id="foreign"), 0, id="foreign-session"),
        pytest.param(sample(1, protocol=Protocol.SSM), 0, id="foreign-protocol"),
        pytest.param(sample(1), 1, id="unarchived-revision"),
        pytest.param(
            replace(sample(1), parameter_id="coolant", unit="C"),
            0,
            id="unarchived-task",
        ),
        pytest.param(
            replace(sample(1), monotonic_ns=999), 0, id="monotonic-regression"
        ),
    ],
)
def test_a07_rejected_polls_leave_the_next_sequence_and_other_sessions_intact(
    tmp_path, record, revision
):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    tasks = profile(Protocol.OBD)[:1]
    first, second = sample(0), sample(1, value=3500)
    unrelated = sample(0, session_id="unrelated", value=2000)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), tasks)
        store.start_session(SessionConfig("unrelated", Protocol.OBD), tasks)
        store.append_poll(first, revision=0)
        store.append_poll(unrelated, revision=0)
        with pytest.raises(REJECTED):
            store.append_poll(record, revision=revision)
        store.append_poll(second, revision=0)
    with api.SQLiteReader(path) as reader:
        assert tuple(poll.record for poll in reader.read_polls(SESSION)) == (
            first,
            second,
        )
        assert tuple(poll.record for poll in reader.read_polls("unrelated")) == (
            unrelated,
        )


def test_a07_poll_cannot_start_before_its_profile_applies(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    record = sample(0)
    start = record.monotonic_ns - record.latency_ns
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), ())
        store.append_revision(
            SESSION,
            revision=1,
            tasks=profile(Protocol.OBD),
            effective_from_sequence=0,
            applied_monotonic_ns=start,
        )
        with pytest.raises(ValueError):
            store.append_poll(
                replace(record, latency_ns=record.latency_ns + 1), revision=1
            )
        store.append_poll(record, revision=1)
    with api.SQLiteReader(path) as reader:
        (poll,) = reader.read_polls(SESSION)
        assert poll.record == record
        assert poll.started_monotonic_ns == start


def test_a07_rejects_duplicate_revision_and_event_keys_without_replacing_rows(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    tasks = profile(Protocol.OBD)
    anchor, second, third = sample(0, value=9), sample(1), sample(2)
    initial_event = event_at(anchor, after=(second,), requested_after=1)
    duplicate_event = event_at(anchor, after=(second, third), requested_after=2)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), tasks)
        revision_one = {
            "revision": 1,
            "tasks": (),
            "effective_from_sequence": 0,
            "applied_monotonic_ns": 10,
        }
        store.append_revision(SESSION, **revision_one)
        with pytest.raises(REJECTED):
            store.append_revision(SESSION, **revision_one)
        store.append_revision(
            SESSION,
            revision=2,
            tasks=tasks,
            effective_from_sequence=0,
            applied_monotonic_ns=11,
        )
        store.append_poll(anchor, revision=2)
        store.append_poll(second, revision=2, event=initial_event)
        with pytest.raises(REJECTED):
            store.append_poll(third, revision=2, event=duplicate_event)
        store.append_poll(third, revision=2)

    with api.SQLiteReader(path) as reader:
        assert tuple(item.revision for item in reader.read_revisions(SESSION)) == (
            0,
            1,
            2,
        )
        assert tuple(poll.record for poll in reader.read_polls(SESSION)) == (
            anchor,
            second,
            third,
        )
        assert tuple(reader.read_events(SESSION)) == (initial_event,)


def test_a07_rejects_an_event_with_an_unrecorded_anchor(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    first = sample(0)
    missing_anchor = sample(1, value=9)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(first, revision=0)
        with pytest.raises(REJECTED):
            store.finish_session(
                terminal(),
                event=event_at(
                    missing_anchor, requested_after=2, close_reason="session_ended"
                ),
            )
    with api.SQLiteReader(path) as reader:
        assert tuple(poll.record for poll in reader.read_polls(SESSION)) == (first,)
        assert tuple(reader.read_events(SESSION)) == ()
        assert reader.read_session(SESSION).archive_status == "open"


def test_a07_rejects_foreign_context_even_when_the_sequence_exists_locally(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    first, anchor = sample(0), sample(1, value=9)
    other_session = sample(0, session_id="foreign")
    event = event_at(anchor, before=(other_session,))
    with api.SQLiteStore(path) as store:
        tasks = profile(Protocol.OBD)
        store.start_session(SessionConfig(SESSION, Protocol.OBD), tasks)
        store.start_session(SessionConfig("foreign", Protocol.OBD), tasks)
        store.append_poll(first, revision=0)
        store.append_poll(other_session, revision=0)
        with pytest.raises(REJECTED):
            store.append_poll(anchor, revision=0, event=event)
        store.append_poll(anchor, revision=0, event=event_at(anchor, before=(first,)))
    with api.SQLiteReader(path) as reader:
        (archived,) = reader.read_events(SESSION)
        assert archived.before == (first,) and archived.trigger == anchor
        assert tuple(reader.read_events("foreign")) == ()


@pytest.mark.parametrize(
    "during_finish", [False, True], ids=["poll-and-event", "finish-and-event"]
)
def test_a09_rolls_back_an_event_and_its_enclosing_poll_or_finalization(
    tmp_path, during_finish
):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    first, anchor, after = sample(0), sample(1, value=9), failure(2)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(first, revision=0)
        store.append_poll(anchor, revision=0)
    with connect(path) as db:
        db.execute("""
            CREATE TRIGGER test_event_link_error BEFORE INSERT ON event_records BEGIN
                SELECT RAISE(ABORT, 'event link failed');
            END
        """)

    with (
        api.SQLiteStore(path) as store,
        pytest.raises(sqlite3.IntegrityError, match="event link failed"),
    ):
        if during_finish:
            store.finish_session(
                terminal(),
                event=event_at(
                    anchor,
                    before=(first,),
                    requested_after=1,
                    close_reason="session_ended",
                ),
            )
        else:
            store.append_poll(
                after,
                revision=0,
                event=event_at(
                    anchor, before=(first,), after=(after,), requested_after=1
                ),
            )

    with api.SQLiteReader(path) as reader:
        assert tuple(poll.record for poll in reader.read_polls(SESSION)) == (
            first,
            anchor,
        )
        assert tuple(reader.read_events(SESSION)) == ()
        assert reader.read_session(SESSION).archive_status == "open"
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM event_records").fetchone() == (0,)


def test_a12_unfinalized_file_retains_readable_prefix_after_reopen(tmp_path):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    first = sample(0)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(first, revision=0)
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig("next", Protocol.OBD), ())
        store.finish_session(terminal(session_id="next"))
    with api.SQLiteReader(path) as reader:
        interrupted = reader.read_session(SESSION)
        complete = reader.read_session("next")
        assert interrupted.archive_status == "open" and interrupted.finished_utc is None
        assert complete.archive_status == "finalized"
        assert tuple(poll.record for poll in reader.read_polls(SESSION)) == (first,)
        assert tuple(reader.read_polls("next")) == ()


def seed_csv_archive(api, path, protocol):
    with api.SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, protocol), profile(protocol))
        store.append_poll(sample(0, protocol=protocol), revision=0)
        store.append_poll(failure(1, protocol=protocol), revision=0)
        store.finish_session(terminal(protocol=protocol))
        store.start_session(SessionConfig("empty", protocol), ())
        store.finish_session(terminal(protocol=protocol, session_id="empty"))


@pytest.mark.parametrize("protocol", [Protocol.OBD, Protocol.SSM])
def test_a13_csv_preserves_stable_columns_null_zero_timing_quality_and_raw(
    tmp_path, protocol
):
    api = sqlite_api()
    path, destination = tmp_path / "telemetry.sqlite", tmp_path / "session.csv"
    seed_csv_archive(api, path, protocol)
    with api.SQLiteReader(path) as reader:
        reader.export_csv(SESSION, destination)
        reader.export_csv("empty", tmp_path / "empty.csv")
        with pytest.raises(KeyError):
            reader.export_csv("absent", tmp_path / "absent.csv")

    with destination.open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream)
        assert tuple(rows.fieldnames or ()) == CSV_HEADER
        first, second = rows
    assert (first["sequence"], second["sequence"]) == ("0", "1")
    assert (
        first["archive_status"] == "finalized" and first["protocol"] == protocol.value
    )
    assert (
        first["started_monotonic_ns"],
        first["finished_monotonic_ns"],
        first["latency_ns"],
    ) == ("965", "1000", "35")
    assert datetime.fromisoformat(first["finished_utc"]) == STAMP
    assert float(first["value"]) == 0 and first["quality"] == "good"
    assert second["quality"] == "missing" and second["failure_kind"] == "no_data"
    assert second["failure_reason"] == failure(1, protocol=protocol).reason
    assert (second["value"], second["unit"], second["raw_kind"], second["raw"]) == (
        "",
        "",
        "none",
        "",
    )
    if protocol is Protocol.OBD:
        assert first["raw_kind"] == "obd_lines"
        assert tuple(json.loads(first["raw"])) == RAW[protocol]
    else:
        assert (
            first["raw_kind"] == "ssm_bytes"
            and bytes.fromhex(first["raw"]) == RAW[protocol]
        )
    with (tmp_path / "empty.csv").open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == [list(CSV_HEADER)]
    assert not (tmp_path / "absent.csv").exists()


@pytest.mark.parametrize("failure_step", ["write", "publish"])
def test_a13_existing_csv_requires_overwrite_and_failure_keeps_it(
    tmp_path, monkeypatch, failure_step
):
    api = sqlite_api()
    path, destination = tmp_path / "telemetry.sqlite", tmp_path / "session.csv"
    seed_csv_archive(api, path, Protocol.OBD)
    old_bytes = b"existing export\n"
    destination.write_bytes(old_bytes)
    initial_paths = set(tmp_path.iterdir())
    with api.SQLiteReader(path) as reader:
        with pytest.raises(FileExistsError):
            reader.export_csv(SESSION, destination)
        assert destination.read_bytes() == old_bytes

        def fail_publish(src, dst):
            assert os.path.samefile(dst, destination)
            assert src != dst
            raise OSError("publication failed")

        real_writer = csv.writer

        class FailAfterHeader:
            def __init__(self, stream, *args, **kwargs):
                self.writer = real_writer(stream, *args, **kwargs)
                self.wrote_header = False

            def writerow(self, row):
                if self.wrote_header:
                    raise OSError("CSV write failed")
                self.writer.writerow(row)
                self.wrote_header = True

            def writerows(self, rows):
                for row in rows:
                    self.writerow(row)

        with monkeypatch.context() as patch:
            if failure_step == "publish":
                patch.setattr(os, "replace", fail_publish)
            else:
                patch.setattr(csv, "writer", FailAfterHeader)
            with pytest.raises(OSError, match="publication failed|CSV write failed"):
                reader.export_csv(SESSION, destination, overwrite=True)
        assert destination.read_bytes() == old_bytes
        assert set(tmp_path.iterdir()) == initial_paths
        reader.export_csv(SESSION, destination, overwrite=True)
    assert destination.read_bytes() != old_bytes


def test_a13_destination_created_during_export_is_never_replaced(tmp_path, monkeypatch):
    api = sqlite_api()
    path, destination = tmp_path / "telemetry.sqlite", tmp_path / "session.csv"
    seed_csv_archive(api, path, Protocol.OBD)
    real_link = os.link

    def create_concurrent_destination(src, dst):
        assert not destination.exists()
        destination.write_bytes(b"another export\n")
        return real_link(src, dst)

    with api.SQLiteReader(path) as reader:
        monkeypatch.setattr(os, "link", create_concurrent_destination)
        with pytest.raises(FileExistsError):
            reader.export_csv(SESSION, destination)
    assert destination.read_bytes() == b"another export\n"
    assert set(tmp_path.iterdir()) == {path, destination}


@pytest.mark.parametrize("alias", [False, True], ids=["database", "hard-link"])
def test_a13_export_rejects_database_and_its_alias_even_with_overwrite(tmp_path, alias):
    api = sqlite_api()
    path = tmp_path / "telemetry.sqlite"
    seed_csv_archive(api, path, Protocol.OBD)
    destination = tmp_path / "alias.csv" if alias else path
    if alias:
        os.link(path, destination)
    original = path.read_bytes()
    with api.SQLiteReader(path) as reader, pytest.raises(ValueError):
        reader.export_csv(SESSION, destination, overwrite=True)
    assert path.read_bytes() == original
