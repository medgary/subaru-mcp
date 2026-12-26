"""Sprint 05.9: compare the loopback session, reopened archive and CSV."""

import asyncio
import csv
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from fractions import Fraction
from math import ceil

import pytest
from test_capability_acceptance import PartialElm
from test_capability_acceptance import registry as capability_registry
from test_capability_acceptance_qa import NegativeElm
from test_collector_integration_final import (
    CORRECTED,
    MS,
    STAMP,
    TIMEOUT,
    ObservedClockWaiter,
    cancel_and_join,
    command_table,
    diagnostic_session,
)
from test_runtime_polling_configuration_final import PROTOCOLS
from test_scheduler_acceptance import definitions
from test_sqlite_persistence import CSV_HEADER
from test_sqlite_recording_tcp import ObservedCapture, WorkerGate, bind_profile_observer
from test_telemetry_record_publication_tcp import DISCOVERY_COMMANDS

from subaru_mcp.collector.model import SessionState
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterRegistry, Priority, Protocol
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.scheduler.overload import AgingPolicy
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.storage.recording import AsyncSQLiteWriter, SessionRecorder
from subaru_mcp.storage.sqlite import SQLiteReader, SQLiteStore
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import (
    DataQuality,
    FailureKind,
    TelemetryFailure,
    quality_of,
)

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def recording_session(path, monkeypatch, protocol, code, **options):
    async with AsyncSQLiteWriter(path) as writer:
        recorder = SessionRecorder(writer)
        with monkeypatch.context() as patch:
            bind_profile_observer(patch, recorder.on_profile_applied)
            async with diagnostic_session(
                protocol, code, waiter=ObservedClockWaiter(), **options
            ) as session:
                yield session, recorder, writer


def check_csv(path, polls):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        assert tuple(next(rows)) == CSV_HEADER
        for fields, poll in zip(rows, polls, strict=True):
            row = dict(zip(CSV_HEADER, fields, strict=True))
            record = poll.record
            assert row["session_id"] == record.session_id
            assert row["protocol"] == record.protocol.value
            assert row["archive_status"] == "finalized"
            assert int(row["sequence"]) == record.sequence
            assert int(row["revision"]) == poll.revision
            assert row["parameter_id"] == record.parameter_id
            assert (
                int(row["started_monotonic_ns"])
                == record.monotonic_ns - record.latency_ns
            )
            assert int(row["finished_monotonic_ns"]) == record.monotonic_ns
            assert int(row["latency_ns"]) == record.latency_ns
            assert datetime.fromisoformat(row["finished_utc"]) == record.timestamp_utc
            assert row["quality"] == poll.quality.value
            if isinstance(record, TelemetrySample):
                assert float(row["value"]) == record.value
                assert row["unit"] == record.unit
                assert row["failure_kind"] == row["failure_reason"] == ""
            else:
                assert row["value"] == row["unit"] == ""
                assert row["failure_kind"] == record.kind.value
                assert row["failure_reason"] == record.reason
            if record.raw is None:
                assert (row["raw_kind"], row["raw"]) == ("none", "")
            elif isinstance(record.raw, bytes):
                assert row["raw_kind"] == "ssm_bytes"
                assert bytes.fromhex(row["raw"]) == record.raw
            else:
                assert row["raw_kind"] == "obd_lines"
                assert tuple(json.loads(row["raw"])) == record.raw


def snapshot(reader, session_id):
    return (
        reader.read_session(session_id),
        tuple(reader.read_revisions(session_id)),
        tuple(reader.read_polls(session_id)),
        tuple(reader.read_events(session_id)),
    )


def check_archive(path, session, capture, expected_revisions):
    session_id = session.config.session_id
    target = path.with_name(f"{session_id}.csv")
    with SQLiteReader(path) as reader:
        saved = snapshot(reader, session_id)
        reader.export_csv(session_id, target)
    archive, profiles, polls, events = saved
    terminal = session.owner.snapshot()
    assert archive.session_id == session_id
    assert archive.archive_status == "finalized"
    assert archive.collector_state is terminal.state is SessionState.STOPPED
    assert archive.protocol is session.config.protocol
    assert (archive.started_utc, archive.finished_utc) == (
        terminal.started_at,
        terminal.finished_at,
    )
    assert [profile.revision for profile in profiles] == list(
        range(max(expected_revisions) + 1)
    )
    assert [poll.revision for poll in polls] == expected_revisions
    assert [poll.record for poll in polls] == capture.records
    for sequence, poll in enumerate(polls):
        assert (poll.record.session_id, poll.record.sequence) == (session_id, sequence)
        assert poll.quality is quality_of(poll.record)
    assert capture.snapshot().finished
    assert events == capture.snapshot().events
    check_csv(target, polls)
    return saved


def check_metrics(polls, ids):
    # Due times before selection, including the phase reset of A at 500 ms.
    due_ms = (0, 0, 0, 400, 550, 600, 600)
    periods_ms = (100, 200, 1000, 200, 50, 50, 200)
    end = polls[-1].record.monotonic_ns
    duration = Fraction(end - polls[0].started_monotonic_ns, 1_000_000_000)
    assert duration == Fraction(620, 1000)
    expected = (
        (Fraction(150, 31), 10, 150, 1, 10),
        (Fraction(150, 31), 10, 150, 1, 0),
        (Fraction(50, 31), 150, 150, 0, 170),
    )
    for name, (hz, p50, p95, missed, age) in zip(ids, expected, strict=True):
        records = [p.record for p in polls if p.record.parameter_id == name]
        samples = [r for r in records if isinstance(r, TelemetrySample)]
        assert len(records) / duration == len(samples) / duration == hz
        latencies = sorted(r.latency_ns for r in records)
        assert latencies[ceil(len(records) * 0.50) - 1] == p50 * MS
        assert latencies[ceil(len(records) * 0.95) - 1] == p95 * MS
        assert end - samples[-1].monotonic_ns == age * MS
        assert (
            sum(
                (r.monotonic_ns - due_ms[r.sequence] * MS)
                // (periods_ms[r.sequence] * MS)
                for r in records
            )
            == missed
        )


@pytest.mark.parametrize("protocol,code", PROTOCOLS)
async def test_t1_overload_to_archive(tmp_path, monkeypatch, protocol, code):
    path = tmp_path / "trace.sqlite"
    ids = ("rpm", "load", "coolant") if protocol is Protocol.OBD else ("c4", "c3", "c2")
    a, b, c = ids
    priorities = (Priority.CRITICAL, Priority.HIGH, Priority.LOW)
    original = definitions()
    registry = ParameterRegistry(
        replace(original.get(name), priority=priority, target_hz=hz)
        for name, priority, hz in zip(ids, priorities, (10, 5, 1), strict=True)
    )
    order = (a, b, c, b, a, a, b)
    commands = command_table(protocol, code)
    expected = tuple(commands[name] for name in order)
    starts = (0, 150, 300, 500, 550, 600, 610)
    ends = (150, 300, 450, 510, 560, 610, 620)
    durations = iter((150, 150, 150, 10, 10, 10, 10))
    deadlines = []
    gate = WorkerGate()
    append = SQLiteStore.append_poll

    def hold_third(store, record, **kwargs):
        if record.sequence == 2:
            gate.hold()
        return append(store, record, **kwargs)

    monkeypatch.setattr(SQLiteStore, "append_poll", hold_third)
    async with recording_session(
        path,
        monkeypatch,
        protocol,
        code,
        registry=registry,
        aging_policy=AgingPolicy(low_ns=250 * MS),
    ) as (session, recorder, writer):
        exchange = session.adapter.exchange

        def timed_exchange(command):
            response = exchange(command)
            if command in commands.values():
                session.clock.advance_ns(next(durations) * MS)
            return response

        def observe(record):
            current = session.owner.configuration_snapshot()
            assert current.revision == int(record.sequence >= 3)
            task = next(
                t
                for t in current.tasks
                if t.parameter.definition.id == record.parameter_id
            )
            deadlines.append(task.next_due_ns)
            if record.sequence == 6:
                session.owner.request_stop()

        monkeypatch.setattr(session.adapter, "exchange", timed_exchange)
        capture = ObservedCapture(session, observe)
        running = asyncio.create_task(recorder.run(session.owner, capture=capture))
        try:
            await asyncio.wait_for(gate.entered.wait(), TIMEOUT)
            session.assert_history(expected[:3])
            session.owner.request_reconfiguration(
                (
                    PollingOverride(a, target_hz=20),
                    PollingOverride(b, priority=Priority.CRITICAL),
                )
            )
            session.clock.advance_ns(50 * MS)
            session.clock.set_utc(CORRECTED)
            pending = session.owner.configuration_snapshot()
            assert pending.pending and pending.revision == 0
            with pytest.raises(RuntimeError, match="pending"):
                session.owner.request_reconfiguration(
                    (PollingOverride(c, enabled=False),)
                )
            with pytest.raises(RuntimeError, match="busy"):
                await writer.append_poll(capture.records[-1], revision=0)
            assert session.owner.configuration_snapshot() == pending
            session.assert_history(expected[:3])
            gate.release.set()
            await asyncio.wait_for(asyncio.shield(running), TIMEOUT)
        finally:
            gate.release.set()
            await cancel_and_join(running)
        session.assert_finished(expected, count=7, revision=1)
        assert [start for _, start, _ in session.writes[len(session.before) :]] == [
            t * MS for t in starts
        ]
        assert deadlines == [t * MS for t in (200, 400, 1000, 600, 600, 650, 800)]

    _, profiles, polls, _ = check_archive(path, session, capture, [0, 0, 0, 1, 1, 1, 1])
    assert [(p.effective_from_sequence, p.applied_monotonic_ns) for p in profiles] == [
        (0, None),
        (3, 500 * MS),
    ]
    for profile in profiles:
        assert tuple(t.parameter_id for t in profile.tasks) == ids
        assert tuple(t.interval_ns for t in profile.tasks) == (
            (50 if profile.revision else 100) * MS,
            200 * MS,
            1000 * MS,
        )
        assert tuple(t.priority for t in profile.tasks) == (
            Priority.CRITICAL,
            Priority.CRITICAL if profile.revision else Priority.HIGH,
            Priority.LOW,
        )
    for poll, name, start, end in zip(polls, order, starts, ends, strict=True):
        assert poll.record.parameter_id == name
        assert poll.started_monotonic_ns == start * MS
        assert poll.record.monotonic_ns == end * MS
        assert poll.quality is DataQuality.GOOD
        utc = (
            STAMP + timedelta(milliseconds=end)
            if end < 500
            else CORRECTED + timedelta(milliseconds=end - 500)
        )
        assert poll.record.timestamp_utc == utc
    check_metrics(polls, ids)


async def test_t2_window_across_revision(tmp_path, monkeypatch):
    path = tmp_path / "window.sqlite"
    async with recording_session(
        path, monkeypatch, Protocol.OBD, "6", initial_ids=("rpm",)
    ) as (session, recorder, _):
        replies = iter((b"410C0000\r>", b"410C36B0\r>", b"NO DATA\r>", b"410C0000\r>"))
        exchange = session.adapter.exchange

        def respond(command):
            return next(replies) if command == "010C" else exchange(command)

        def adjust(record):
            if record.sequence == 1:
                session.owner.request_reconfiguration(
                    (PollingOverride("rpm", target_hz=20),)
                )
            elif record.sequence == 3:
                session.owner.request_stop()

        monkeypatch.setattr(session.adapter, "exchange", respond)
        capture = ObservedCapture(
            session, adjust, rule=ThresholdRule("rpm", "rpm", 3000)
        )
        await asyncio.wait_for(recorder.run(session.owner, capture=capture), TIMEOUT)
        session.assert_finished(("010C",) * 4, count=4, revision=1)
    _, profiles, polls, events = check_archive(path, session, capture, [0, 0, 1, 1])
    assert profiles[1].effective_from_sequence == 2
    assert [p.tasks[0].interval_ns for p in profiles] == [100 * MS, 50 * MS]
    assert [p.started_monotonic_ns for p in polls] == [0, 100 * MS, 150 * MS, 200 * MS]
    before, trigger, missing, zero = (p.record for p in polls)
    assert (before.value, trigger.value, zero.value) == (0, 3500, 0)
    assert isinstance(missing, TelemetryFailure) and missing.kind is FailureKind.NO_DATA
    assert (
        polls[2].quality is DataQuality.MISSING and polls[3].quality is DataQuality.GOOD
    )
    (event,) = events
    assert event.close_reason == "window_filled"
    assert event.before == (before,) and event.trigger == trigger
    assert event.after == (missing, zero)


@pytest.mark.parametrize(
    "protocol,code,status",
    [
        pytest.param(
            Protocol.OBD, "6", CapabilityStatus.UNSUPPORTED, id="obd-negative"
        ),
        pytest.param(Protocol.OBD, "6", CapabilityStatus.UNKNOWN, id="obd-partial"),
        pytest.param(Protocol.SSM, "6", CapabilityStatus.UNSUPPORTED, id="ssm-can"),
        pytest.param(Protocol.SSM, "3", CapabilityStatus.UNSUPPORTED, id="ssm-kline"),
    ],
)
async def test_t3_fresh_capabilities_shared_archive(
    tmp_path, monkeypatch, protocol, code, status
):
    path = tmp_path / "sessions.sqlite"
    commands = command_table(protocol, code)
    if protocol is Protocol.OBD:
        registry = capability_registry()
        target, available = "baro", "rpm"
        payloads = {12: b"\x0c\x80", 51: b"\x64"}
        second_type = (
            NegativeElm if status is CapabilityStatus.UNSUPPORTED else PartialElm
        )
        adapters = [
            cls(DiagnosticScenario("healthy").ecu, protocol=code, obd=payloads)
            for cls in (VirtualElm, second_type)
        ]
        discovery = (*DISCOVERY_COMMANDS[protocol, code], "0120")
    else:
        registry = definitions()
        target, available = "c4", "c3"
        adapters = [None, None]
        discovery = None

    async with recording_session(
        path,
        monkeypatch,
        protocol,
        code,
        registry=registry,
        adapter=adapters[0],
        initial_ids=(target,),
        session_id="first",
        scenario_name="healthy",
        discovery=discovery,
    ) as (first, recorder, _):
        assert first.catalog.get(target).status is CapabilityStatus.SUPPORTED

        def change_priority(record):
            if record.sequence == 0:
                first.owner.request_reconfiguration(
                    (PollingOverride(target, priority=Priority.LOW),)
                )
            else:
                first.owner.request_stop()

        capture = ObservedCapture(first, change_priority)
        await asyncio.wait_for(recorder.run(first.owner, capture=capture), TIMEOUT)
        first.assert_finished((commands[target],) * 2, count=2, revision=1)
    saved = check_archive(path, first, capture, [0, 1])
    assert all(
        p.record.parameter_id == target and p.quality is DataQuality.GOOD
        for p in saved[2]
    )

    async with recording_session(
        path,
        monkeypatch,
        protocol,
        code,
        registry=registry,
        adapter=adapters[1],
        initial_ids=(available,),
        session_id="second",
        scenario_name="unsupported_parameter",
        discovery=discovery,
    ) as (second, recorder, _):
        assert second.catalog.get(target).status is status
        assert second.catalog.get(available).status is CapabilityStatus.SUPPORTED

        def reject_batch(record):
            assert record.sequence == 0 and record.parameter_id == available
            original = second.owner.configuration_snapshot()
            with pytest.raises(ValueError):
                second.owner.request_reconfiguration(
                    (
                        PollingOverride(available, enabled=False),
                        PollingOverride(target, enabled=True),
                    )
                )
            assert second.owner.configuration_snapshot() == original
            second.owner.request_stop()

        capture = ObservedCapture(second, reject_batch)
        await asyncio.wait_for(recorder.run(second.owner, capture=capture), TIMEOUT)
        second.assert_finished((commands[available],), count=1, revision=0)
    _, profiles, polls, _ = check_archive(path, second, capture, [0])
    assert [task.parameter_id for task in profiles[0].tasks] == [available]
    assert polls[0].quality is DataQuality.GOOD
    with SQLiteReader(path) as reader:
        assert snapshot(reader, "first") == saved
