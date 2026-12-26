"""06.2: replay closed SQLite archives without a diagnostic connection."""

import sqlite3
from dataclasses import replace
from datetime import timedelta
from importlib import import_module

import pytest
from test_scheduler_acceptance import definitions
from test_sqlite_persistence import (
    SESSION,
    STAMP,
    connect,
    event_at,
    failure,
    profile,
    sample,
    terminal,
)

from subaru_mcp.collector.model import SessionConfig, SessionState
from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import Protocol
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.scheduler.model import build_schedule
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.quality import DataQuality, FailureKind

MS = 1_000_000
BIG = 2**53 + 1
CONFIG = SessionConfig(SESSION, Protocol.OBD)


def replay(path, session_id=SESSION, **kwargs):
    return import_module("subaru_mcp.replay").ReplaySession(path, session_id, **kwargs)


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "session #1.sqlite"
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, profile(Protocol.OBD))
        store.append_poll(sample(0, value=BIG), revision=0)
        store.append_poll(failure(1), revision=0)
        store.append_poll(sample(2), revision=0)
        store.finish_session(terminal())
    return path


def test_a06_offline_read_only(archive, monkeypatch):
    original = archive.read_bytes()
    opened = []
    real_connect = sqlite3.connect

    def audit(location, **kwargs):
        assert kwargs["uri"] and location.endswith("?mode=ro")
        opened.append(location)
        return real_connect(location, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Replay acquired a live resource")

    monkeypatch.setattr(sqlite3, "connect", audit)
    for target in (
        "subaru_mcp.transport.tcp.TcpTransport",
        "subaru_mcp.elm.driver.ElmDriver",
        "subaru_mcp.simulator.server.SimulatorServer",
        "subaru_mcp.storage.recording.AsyncSQLiteWriter",
        "subaru_mcp.storage.sqlite.SQLiteStore",
    ):
        monkeypatch.setattr(target + ".__init__", forbidden)
    with replay(archive) as source:
        assert len(list(source.steps())) == 5
        assert source.query_samples().items[0].value == BIG
        assert source.get_events().items == ()
        assert source.get_stats(0, 2).items["rpm"].attempts == 3
    assert len(opened) == 1
    assert archive.read_bytes() == original


@pytest.mark.parametrize("case", ["missing", "foreign", "unknown", "future"])
def test_a06_source_rejection(tmp_path, archive, case):
    path = tmp_path / "absent.sqlite" if case == "missing" else archive
    if case in ("foreign", "future"):
        with connect(path) as db:
            db.execute(
                "PRAGMA application_id=42"
                if case == "foreign"
                else "PRAGMA user_version=9"
            )
    original = path.read_bytes() if path.exists() else None
    expected = KeyError if case == "unknown" else (ValueError, sqlite3.Error)
    with (
        pytest.raises(expected),
        replay(path, "other" if case == "unknown" else SESSION),
    ):
        pytest.fail("Invalid source accepted")
    assert (path.read_bytes() if path.exists() else None) == original


def test_a06_paused_pass_stops_on_snapshot_loss(archive, monkeypatch):
    opened = []
    real_connect = sqlite3.connect

    def track(*args, **kwargs):
        opened.append(real_connect(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", track)
    with replay(archive) as source:
        stream = source.steps()
        next(stream)
        opened[0].execute("ROLLBACK")
        with pytest.raises(sqlite3.DatabaseError):
            next(stream)


def test_a06_fixed_snapshot_and_release(archive):
    with connect(archive) as db:
        db.execute("PRAGMA journal_mode=WAL")
        with replay(archive) as source:
            db.execute("UPDATE polls SET value_integer=7 WHERE sequence=0")
            assert source.query_samples().items[0].value == BIG
            assert list(source.steps())[1].item.record.value == BIG
            paused = source.steps()
            next(paused)
        assert next(paused, None) is None
        with pytest.raises((RuntimeError, sqlite3.Error)):
            source.query_samples()
        with replay(archive) as fresh:
            assert fresh.query_samples().items[0].value == 7


@pytest.mark.parametrize("protocol", list(Protocol))
def test_a07_two_passes_and_revision_boundaries(tmp_path, protocol):
    path = tmp_path / "trace.sqlite"
    tasks = profile(protocol)
    first = sample(0, protocol=protocol, value=BIG)
    second = replace(
        sample(1, protocol=protocol, value=1.5), timestamp_utc=STAMP - timedelta(days=1)
    )
    with SQLiteStore(path) as store:
        store.start_session(SessionConfig(SESSION, protocol), tasks)
        store.append_poll(first, revision=0)
        for revision, selected in ((1, ()), (2, tasks)):
            store.append_revision(
                SESSION,
                revision=revision,
                tasks=selected,
                effective_from_sequence=1,
                applied_monotonic_ns=1000,
            )
        store.append_poll(second, revision=2)
        store.append_revision(
            SESSION,
            revision=3,
            tasks=(),
            effective_from_sequence=2,
            applied_monotonic_ns=1100,
        )
        store.finish_session(terminal(protocol=protocol))
    with SQLiteReader(path) as reader:
        rev = list(reader.read_revisions(SESSION))
        polls = list(reader.read_polls(SESSION))
        expected = [
            rev[0],
            polls[0],
            rev[1],
            rev[2],
            polls[1],
            rev[3],
            reader.read_session(SESSION),
        ]
    with replay(path) as source:
        steps = list(source.steps())
        assert steps == list(source.steps())
        assert [step.item for step in steps] == expected
        assert [steps[i].item.record for i in (1, 4)] == [first, second]
        assert type(steps[1].item.record.value) is int
        assert type(steps[4].item.record.value) is float
        assert steps[5].item.tasks == ()


def test_a07_missing_is_not_zero(archive):
    with replay(archive) as source:
        rows = source.query_samples().items
        assert rows[1].quality is DataQuality.MISSING
        assert rows[1].failure_kind is FailureKind.NO_DATA and rows[1].value is None
        assert rows[2].quality is DataQuality.GOOD and rows[2].value == 0
        assert all(
            not hasattr(row, "raw") and not hasattr(row, "reason") for row in rows
        )


@pytest.fixture
def windows(tmp_path):
    path = tmp_path / "events.sqlite"
    first, missing, last = sample(0, value=10), failure(1), sample(2, value=12)
    full = event_at(first, after=(missing,), requested_after=1)
    partial = event_at(
        last, before=(missing,), requested_after=2, close_reason="session_ended"
    )
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, profile(Protocol.OBD))
        store.append_poll(first, revision=0)
        store.append_poll(missing, revision=0, event=full)
        store.append_poll(last, revision=0)
        store.append_revision(
            SESSION,
            revision=1,
            tasks=(),
            effective_from_sequence=3,
            applied_monotonic_ns=1200,
        )
        store.finish_session(
            replace(terminal(), state=SessionState.FAILED, failure_reason="synthetic"),
            event=partial,
        )
    return path, full, partial


def test_a08_reject_noncontiguous_event_context(windows):
    path, _, _ = windows
    with connect(path) as db:
        db.execute(
            "UPDATE event_records SET record_sequence=2 WHERE trigger_sequence=0"
        )
    with pytest.raises(sqlite3.DatabaseError), replay(path) as source:
        list(source.steps())


def test_a08_reject_premature_terminal_window(windows):
    path, _, _ = windows
    with connect(path) as db:
        db.execute(
            """UPDATE diagnostic_events SET close_reason='session_ended', requested_after=2
               WHERE trigger_sequence=0"""
        )
    with pytest.raises(sqlite3.DatabaseError), replay(path) as source:
        source.get_events(limit=1)


def test_a08_windows_at_closure_and_failed_collector(windows):
    path, full, partial = windows
    with replay(path) as source:
        steps = list(source.steps())
        assert len(steps) == 8
        assert steps[2].item.record == failure(1)
        assert steps[3].item == full
        assert steps[4].item.record == partial.trigger
        assert steps[5].item.revision == 1
        assert steps[6].item == partial
        assert steps[7].item.collector_state is SessionState.FAILED
        assert all(step.archive_status == "finalized" for step in steps)


@pytest.mark.parametrize("status", ["open", "incomplete"])
def test_a08_explicit_prefix_only(tmp_path, status):
    path = tmp_path / "prefix.sqlite"
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, profile(Protocol.OBD))
        store.append_poll(sample(0), revision=0)
        if status == "incomplete":
            store.mark_incomplete(SESSION, snapshot=terminal(), reason="synthetic")
    with pytest.raises(ValueError), replay(path):
        pytest.fail("Incomplete archive accepted by default")
    with replay(path, allow_incomplete=True) as source:
        answers = [
            *source.steps(),
            source.query_samples(),
            source.get_events(),
            source.get_stats(0, 0),
        ]
        assert all(answer.archive_status == status for answer in answers)
        assert answers[1].item.record == sample(0)


def test_a08_empty(tmp_path):
    path = tmp_path / "empty.sqlite"
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, ())
        store.finish_session(terminal())
    with replay(path) as source:
        initial, end = source.steps()
        assert (
            initial.item.tasks == ()
            and end.item.collector_state is SessionState.STOPPED
        )
        assert source.query_samples().items == source.get_events().items == ()
        assert source.get_stats(0, 0).items == {}


def test_a09_independent_filtered_pages(tmp_path):
    path = tmp_path / "shared.sqlite"
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, profile(Protocol.OBD))
        for index in range(101):
            record = sample(index, value=BIG + index)
            if index % 2:
                record = replace(record, parameter_id="coolant", unit="C")
            store.append_poll(record, revision=0)
        store.finish_session(terminal())
        store.start_session(SessionConfig("other", Protocol.OBD), profile(Protocol.OBD))
        store.append_poll(sample(0, session_id="other"), revision=0)
        store.finish_session(terminal(session_id="other"))
    with replay(path) as left, replay(path, "other") as right:
        page = left.query_samples(limit=100)
        assert len(page.items) == 100 and page.next_key == 100
        assert left.query_samples().next_key == 50
        assert page.items[0].value == BIG
        assert right.query_samples().next_key is None
        assert right.query_samples().items[0].value == 0
        assert page == left.query_samples(limit=100)
        tail = left.query_samples(from_sequence=page.next_key)
        assert [row.sequence for row in tail.items] == [100] and tail.next_key is None
        filtered = left.query_samples(from_sequence=1, parameter_id="rpm", limit=1)
        assert filtered.items[0].sequence == 2 and filtered.next_key == 4
        assert left.query_samples(from_sequence=101).items == ()


def test_a09_event_summary_and_cursor(windows):
    path, full, partial = windows
    with replay(path) as source:
        first = source.get_events(limit=1, parameter_id="rpm")
        assert first == source.get_events(limit=1, parameter_id="rpm")
        assert first.next_key == 2
        (event,) = first.items
        assert event.trigger_sequence == 0 and event.rule == full.rule
        assert (
            event.before_count,
            event.after_count,
            event.first_sequence,
            event.last_sequence,
        ) == (0, 1, 0, 1)
        tail = source.get_events(from_trigger_sequence=first.next_key, limit=100)
        assert tail.next_key is None
        (last,) = tail.items
        assert last.close_reason == partial.close_reason
        assert (
            last.before_count,
            last.after_count,
            last.first_sequence,
            last.last_sequence,
        ) == (1, 0, 1, 2)
        assert source.get_events(parameter_id="coolant").items == ()


@pytest.mark.parametrize("limit", [0, 101, True, 1.5])
def test_a09_bounds(archive, limit):
    with replay(archive) as source:
        for query in (source.query_samples, source.get_events):
            with pytest.raises(ValueError):
                query(limit=limit)


def test_a10_trace_05_9(tmp_path):
    path = tmp_path / "trace.sqlite"
    catalog = ResolvedParameterCatalog(
        ResolvedParameter(d, CapabilityStatus.SUPPORTED, "fixture")
        for d in definitions().for_protocol(Protocol.OBD)
    )
    tasks = build_schedule(catalog, protocol=Protocol.OBD, start_ns=0)
    units = {t.parameter.definition.id: t.parameter.definition.unit for t in tasks}
    with SQLiteStore(path) as store:
        store.start_session(CONFIG, tasks)
        for index, (name, start, end) in enumerate(
            (
                ("rpm", 0, 150),
                ("load", 150, 300),
                ("coolant", 300, 450),
                ("load", 500, 510),
                ("rpm", 550, 560),
                ("rpm", 600, 610),
                ("load", 610, 620),
            )
        ):
            record = replace(
                sample(index),
                parameter_id=name,
                unit=units[name],
                monotonic_ns=end * MS,
                latency_ns=(end - start) * MS,
            )
            store.append_poll(record, revision=0)
        store.finish_session(terminal())
    with replay(path) as source:
        stats = source.get_stats(0, 6)
        assert (stats.start_ns, stats.end_ns) == (0, 620 * MS)
        for name, count, median, age in (
            ("rpm", 3, 10, 10),
            ("load", 3, 10, 0),
            ("coolant", 1, 150, 170),
        ):
            row = stats.items[name]
            assert row.attempts == row.successes == count
            assert row.attempt_hz == row.success_hz == pytest.approx(count / 0.620)
            assert (row.p50_ns, row.p95_ns, row.age_ns) == (
                median * MS,
                150 * MS,
                age * MS,
            )


def test_a10_failures_empty_and_single(archive):
    with replay(archive) as source:
        assert source.get_stats(3, 5).items == {}
        assert source.get_stats(0, 9999).items["rpm"].attempts == 3
        single = source.get_stats(1, 1).items["rpm"]
        assert single.failures == {FailureKind.NO_DATA: 1}
        assert single.age_ns is None and single.success_hz == 0
        assert single.p50_ns == single.p95_ns == 35
        mixed = source.get_stats(0, 1).items["rpm"]
        assert (mixed.attempts, mixed.successes, mixed.age_ns) == (2, 1, 100)
        assert mixed.attempt_hz == 2 * mixed.success_hz


def test_a10_zero_duration(archive):
    with connect(archive) as db:
        db.execute("UPDATE polls SET latency_ns=0 WHERE sequence=0")
    with replay(archive) as source:
        row = source.get_stats(0, 0).items["rpm"]
        assert row.success_hz is row.attempt_hz is None
        assert row.age_ns == 0


@pytest.mark.parametrize(
    "start,end", [(-1, 0), (1, 0), (0, 10000), (False, 2), (0, 2**63)]
)
def test_a10_invalid_range(archive, start, end):
    with replay(archive) as source, pytest.raises(ValueError):
        source.get_stats(start, end)


def test_a10_reject_backwards_monotonic_time(archive):
    with connect(archive) as db:
        db.execute("UPDATE polls SET monotonic_ns=900 WHERE sequence=1")
    with pytest.raises(sqlite3.DatabaseError), replay(archive) as source:
        source.get_stats(0, 1)


def test_a10_gap_is_corruption(archive):
    with connect(archive) as db:
        db.execute("DELETE FROM polls WHERE sequence=1")
    with pytest.raises(sqlite3.DatabaseError), replay(archive) as source:
        source.get_stats(0, 2)
