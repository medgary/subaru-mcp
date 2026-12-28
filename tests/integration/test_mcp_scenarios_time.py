"""M22. Deterministic virtual step, telemetry clock isolation, and reset."""

import asyncio
from datetime import UTC, datetime

import pytest
from mcp_scenarios_helpers import (
    discovered,
    expected_value,
    make_profile,
    phase_index,
    service_for,
)
from test_recording_service import blocked, until

import subaru_mcp.collector.executor as executor_module
from subaru_mcp.registry.model import Priority
from subaru_mcp.scheduler.configuration import PollingOverride
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.storage.sqlite import SQLiteReader
from subaru_mcp.telemetry.capture import ThresholdRule
from subaru_mcp.telemetry.clock import ManualClock
from subaru_mcp.telemetry.model import TelemetrySample

pytestmark = pytest.mark.asyncio


def _observe_calls(monkeypatch):
    """Record real scenario advances and start_request calls in order."""
    events: list[tuple[str, int | float]] = []
    applied: int | float = 0
    original_advance = DiagnosticScenario.advance
    original_start = executor_module.start_request

    def observed_advance(scenario, seconds):
        nonlocal applied
        events.append(("advance", seconds))
        applied += seconds
        return original_advance(scenario, seconds)

    def observed_start(clock):
        events.append(("start", applied))
        return original_start(clock)

    monkeypatch.setattr(DiagnosticScenario, "advance", observed_advance)
    monkeypatch.setattr(executor_module, "start_request", observed_start)
    return events


@pytest.mark.parametrize(
    "step,last_sequence,duplicate_at",
    [(1, 101, 49), (2, 51, 24), (10, 11, 5)],
)
async def test_m22_1_step_boundaries_saturation_and_no_second_advance(
    step, last_sequence, duplicate_at
):
    profile = make_profile("ssm-can", scenario="p0304_hot_load", step=step)
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    async with discovered(profile, clock) as (_, executor, catalog):
        tasks = profile.schedule(catalog, clock.monotonic_ns())
        task = next(t for t in tasks if t.parameter.definition.id == "roughness_4")
        for sequence in range(last_sequence + 1):
            copies = 2 if sequence == duplicate_at else 1
            expected = expected_value("p0304_hot_load", step, sequence, "roughness_4")
            for _ in range(copies):
                outcome = await executor.execute_record(task, sequence=sequence)
                assert outcome.error is None
                assert isinstance(outcome.record, TelemetrySample)
                assert outcome.record.value == expected


@pytest.mark.parametrize(
    "step,sequences,expected_events",
    [
        (
            10,
            (0, 1, 1, 9, 10, 11, 101),
            [
                ("start", 0),
                ("advance", 10),
                ("start", 10),
                ("start", 10),
                ("advance", 80),
                ("start", 90),
                ("advance", 10),
                ("start", 100),
                ("start", 100),
                ("start", 100),
            ],
        ),
        (
            1,
            (0, 99, 100, 101),
            [
                ("start", 0),
                ("advance", 99),
                ("start", 99),
                ("advance", 1),
                ("start", 100),
                ("start", 100),
            ],
        ),
        (
            2,
            (0, 49, 50, 51),
            [
                ("start", 0),
                ("advance", 98),
                ("start", 98),
                ("advance", 2),
                ("start", 100),
                ("start", 100),
            ],
        ),
        (
            0,
            (0, 1, 1, 50, 100, 101),
            [
                ("start", 0),
                ("start", 0),
                ("start", 0),
                ("start", 0),
                ("start", 0),
                ("start", 0),
            ],
        ),
    ],
)
async def test_m22_1_observed_advance_and_start_order(
    monkeypatch, step, sequences, expected_events
):
    profile = make_profile("ssm-can", scenario="p0304_hot_load", step=step)
    clock = ManualClock(
        utc_start=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        monotonic_start_ns=987_654_321,
    )
    async with discovered(profile, clock) as (_, executor, catalog):
        tasks = profile.schedule(catalog, clock.monotonic_ns())
        task = next(t for t in tasks if t.parameter.definition.id == "roughness_4")
        events = _observe_calls(monkeypatch)
        for sequence in sequences:
            outcome = await executor.execute_record(task, sequence=sequence)
            record = outcome.record
            assert outcome.error is None
            assert isinstance(record, TelemetrySample)
            assert record.timestamp_utc == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
            assert record.monotonic_ns == 987_654_321
            assert record.latency_ns == 0
            assert record.value == expected_value(
                "p0304_hot_load", step, sequence, "roughness_4"
            )
        assert events == expected_events


async def test_m22_1_step_zero_keeps_scenario_frozen():
    profile = make_profile("ssm-can", scenario="p0304_hot_load", step=0)
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    async with discovered(profile, clock) as (_, executor, catalog):
        tasks = profile.schedule(catalog, clock.monotonic_ns())
        task = next(t for t in tasks if t.parameter.definition.id == "roughness_4")
        for sequence in (0, 1, 5, 10, 50, 100, 101):
            outcome = await executor.execute_record(task, sequence=sequence)
            assert outcome.error is None
            assert outcome.record.value == 0


async def test_m22_2_virtual_advance_does_not_change_telemetry_clock(monkeypatch):
    clock = ManualClock(
        utc_start=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        monotonic_start_ns=123_456_789,
    )
    profile = make_profile("ssm-can", scenario="p0304_hot_load", step=10)
    async with discovered(profile, clock) as (_, executor, catalog):
        tasks = profile.schedule(catalog, clock.monotonic_ns())
        task = next(t for t in tasks if t.parameter.definition.id == "roughness_4")
        events = _observe_calls(monkeypatch)
        for sequence in range(7):
            outcome = await executor.execute_record(task, sequence=sequence)
            record = outcome.record
            assert isinstance(record, TelemetrySample)
            assert record.timestamp_utc == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
            assert record.monotonic_ns == 123_456_789
            assert record.latency_ns == 0
            assert record.value == expected_value(
                "p0304_hot_load", 10, sequence, "roughness_4"
            )
        assert events == [
            ("start", 0),
            ("advance", 10),
            ("start", 10),
            ("advance", 10),
            ("start", 20),
            ("advance", 10),
            ("start", 30),
            ("advance", 10),
            ("start", 40),
            ("advance", 10),
            ("start", 50),
            ("advance", 10),
            ("start", 60),
        ]


async def test_m22_2_empty_schedule_and_status_reads_do_not_advance_time(
    tmp_path, monkeypatch
):
    path = tmp_path / "empty-schedule.db"
    async with service_for(path, "obd-can", scenario="healthy", step=10) as svc:
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 1)
        off = (
            PollingOverride("rpm", enabled=False),
            PollingOverride("load", enabled=False),
            PollingOverride("coolant", enabled=False),
        )
        admitted = svc.configure_logging(sid, 0, off)
        assert admitted.accepted and admitted.revision == 0
        await until(svc, lambda s: s.committed_revision == 1 and not s.pending)
        events = _observe_calls(monkeypatch)
        before_status = await svc.get_status()
        assert before_status.state == "running"
        assert svc.get_status_and_tasks()[1] == ()
        for _ in range(8):
            assert (await svc.get_status()).state == "running"
            discovered_flag, _ = svc.get_extended_parameters()
            assert discovered_flag
        await asyncio.sleep(0.03)
        assert (await svc.get_status()).committed_polls == before_status.committed_polls
        assert events == []

        on = (
            PollingOverride("rpm", enabled=True),
            PollingOverride("load", enabled=True),
            PollingOverride("coolant", enabled=True),
        )
        admitted = svc.configure_logging(sid, 1, on)
        assert admitted.accepted and admitted.revision == 1
        await until(
            svc,
            lambda s: (
                s.committed_revision == 2
                and not s.pending
                and s.committed_polls >= before_status.committed_polls + 2
            ),
        )
        await svc.stop_logging(sid)
        final = await svc.get_status()
        assert final.state == "stopped" and final.archive_status == "finalized"
        with SQLiteReader(path) as reader:
            polls = list(reader.read_polls(sid))
        assert len(polls) == final.committed_polls
        for expected_sequence, poll in enumerate(polls):
            record = poll.record
            assert isinstance(record, TelemetrySample)
            assert record.sequence == expected_sequence
            expected = expected_value(
                "healthy", 10, expected_sequence, record.parameter_id
            )
            assert record.value == pytest.approx(expected, rel=0, abs=1e-12)
        assert any(kind == "advance" for kind, _ in events)


async def test_m22_3_live_obd_values_follow_archive_sequence_across_revision(tmp_path):
    path = tmp_path / "live-obd.db"
    async with service_for(path, "obd-can", scenario="healthy", step=1) as svc:
        sid = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 4)
        admitted = svc.configure_logging(
            sid, 0, (PollingOverride("rpm", priority=Priority.NORMAL),)
        )
        assert admitted.accepted and admitted.revision == 0
        await until(
            svc,
            lambda s: (
                s.committed_revision == 1 and not s.pending and s.committed_polls >= 24
            ),
        )
        await svc.stop_logging(sid)
        final = await svc.get_status()
        assert final.state == "stopped" and final.archive_status == "finalized"
        with SQLiteReader(path) as reader:
            session = reader.read_session(sid)
            revisions = list(reader.read_revisions(sid))
            polls = list(reader.read_polls(sid))
        assert session.archive_status == "finalized"
        assert len(polls) == final.committed_polls
        assert [revision.revision for revision in revisions] == [0, 1]
        boundary = revisions[1].effective_from_sequence
        assert 0 < boundary < len(polls)
        assert [poll.revision for poll in polls] == [0] * boundary + [1] * (
            len(polls) - boundary
        )
        rpm_values = set()
        for expected_sequence, poll in enumerate(polls):
            record = poll.record
            assert isinstance(record, TelemetrySample)
            assert record.sequence == expected_sequence
            expected = expected_value(
                "healthy", 1, expected_sequence, record.parameter_id
            )
            assert record.value == pytest.approx(expected, rel=0, abs=1e-12)
            if record.parameter_id == "rpm":
                rpm_values.add(record.value)
        assert len(rpm_values) > 1
        assert len({record.parameter_id for record in (p.record for p in polls)}) == 3


async def test_m22_3_revision_barriers_keep_scale_until_boundary(tmp_path, monkeypatch):
    path = tmp_path / "revision-barriers.db"
    async with service_for(path, "obd-can", scenario="healthy", step=10) as svc:
        async with (
            blocked(monkeypatch, "append_poll") as (poll_gate, _),
            blocked(monkeypatch, "append_revision") as (revision_gate, _),
        ):
            started = asyncio.create_task(svc.start_logging("local"))
            sid = None
            try:
                await asyncio.wait_for(poll_gate.entered.wait(), 10)
                sid = await asyncio.wait_for(started, 10)
                events = _observe_calls(monkeypatch)
                admitted = svc.configure_logging(
                    sid, 0, (PollingOverride("rpm", priority=Priority.NORMAL),)
                )
                assert admitted.accepted and admitted.revision == 0
                pending = await svc.get_status()
                assert (
                    pending.pending,
                    pending.revision,
                    pending.committed_revision,
                ) == (True, 0, 0)
                _, old_tasks = svc.get_status_and_tasks()
                assert old_tasks is not None
                assert [
                    (task.parameter_id, task.priority.value) for task in old_tasks
                ] == [("coolant", "low"), ("load", "high"), ("rpm", "critical")]
                assert events == []

                poll_gate.release.set()
                await asyncio.wait_for(revision_gate.entered.wait(), 10)
                applied = await svc.get_status()
                assert (
                    applied.pending,
                    applied.revision,
                    applied.committed_revision,
                ) == (False, 1, 0)
                _, new_tasks = svc.get_status_and_tasks()
                assert new_tasks is not None
                assert [
                    (task.parameter_id, task.priority.value) for task in new_tasks
                ] == [("coolant", "low"), ("load", "high"), ("rpm", "normal")]
                assert events == []
                repeated = await svc.get_status()
                assert (
                    repeated.pending,
                    repeated.revision,
                    repeated.committed_revision,
                ) == (False, 1, 0)
                assert events == []

                revision_gate.release.set()
                await until(
                    svc,
                    lambda s: (
                        s.committed_revision == 1
                        and not s.pending
                        and s.committed_polls >= 12
                    ),
                )
                await svc.stop_logging(sid)
            finally:
                poll_gate.release.set()
                revision_gate.release.set()
                await asyncio.gather(started, return_exceptions=True)

        advances = [seconds for kind, seconds in events if kind == "advance"]
        starts = [applied for kind, applied in events if kind == "start"]
        assert len(advances) == 10
        assert advances == [10] * 10
        assert sum(advances) == 100
        assert starts and starts[-1] == 100
        final = await svc.get_status()
        assert final.state == "stopped" and final.archive_status == "finalized"
        with SQLiteReader(path) as reader:
            session = reader.read_session(sid)
            revisions = list(reader.read_revisions(sid))
            polls = list(reader.read_polls(sid))
        assert session.archive_status == "finalized"
        assert len(polls) == final.committed_polls
        assert [revision.revision for revision in revisions] == [0, 1]
        boundary = revisions[1].effective_from_sequence
        assert 0 < boundary < len(polls)
        assert [poll.revision for poll in polls] == [0] * boundary + [1] * (
            len(polls) - boundary
        )
        for expected_sequence, poll in enumerate(polls):
            record = poll.record
            assert isinstance(record, TelemetrySample)
            assert record.sequence == expected_sequence
            assert record.session_id == sid
            expected = expected_value(
                "healthy", 10, expected_sequence, record.parameter_id
            )
            assert record.value == pytest.approx(expected, rel=0, abs=1e-12)


async def test_m22_4_same_process_restart_resets_instance_and_releases_slot(tmp_path):
    path = tmp_path / "restart.db"
    rule = ThresholdRule("roughness_1", "count", 8)
    async with service_for(
        path, "ssm-can", scenario="multiple_cylinder_misfire", step=2, rule=rule
    ) as svc:
        first = await svc.start_logging("local")
        await until(svc, lambda s: s.committed_polls >= 5)
        await svc.stop_logging(first)
        stopped = await svc.get_status()
        assert stopped.state == "stopped"
        assert stopped.session_id == first
        frozen = stopped.committed_polls
        await asyncio.sleep(0.03)
        after = await svc.get_status()
        assert after.committed_polls == frozen
        assert after.state == "stopped"

        second = await svc.start_logging("local")
        assert second != first
        await until(
            svc,
            lambda s: (
                s.session_id == second
                and s.state == "running"
                and s.committed_polls >= 3
            ),
        )
        fresh = await svc.get_status()
        assert fresh.revision == 0 and fresh.committed_revision == 0
        assert fresh.rule_status == "ready"
        assert fresh.failure_category is None
        await svc.stop_logging(second)
        with SQLiteReader(path) as reader:
            first_polls = list(reader.read_polls(first))
            second_polls = list(reader.read_polls(second))
            second_events = list(reader.read_events(second))
        assert first_polls and second_polls
        assert second_polls[0].record.sequence == 0
        assert not second_events
        for poll in second_polls:
            assert isinstance(poll.record, TelemetrySample)
            assert poll.record.value == expected_value(
                "multiple_cylinder_misfire",
                2,
                poll.record.sequence,
                poll.record.parameter_id,
            )
        assert phase_index(second_polls[-1].record.sequence, 2) < 6


async def test_m22_4_failed_scenario_run_releases_slot_without_autoretry(
    tmp_path, monkeypatch
):
    path = tmp_path / "failed-scenario.db"
    original = DiagnosticScenario.advance
    calls = 0

    def fail_second_advance(scenario, seconds):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("scenario advance failed")
        return original(scenario, seconds)

    async with service_for(path, "obd-can", scenario="healthy", step=10) as svc:
        with monkeypatch.context() as patch:
            patch.setattr(DiagnosticScenario, "advance", fail_second_advance)
            sid = await svc.start_logging("local")
            failed = await until(svc, lambda s: s.state == "failed")
            assert failed.session_id == sid
            assert failed.failure_category == "collection"
            assert failed.rule_status == "disabled"
            frozen = failed.committed_polls
            observed_calls = calls
            await asyncio.sleep(0.03)
            after = await svc.get_status()
            assert after.state == "failed"
            assert after.committed_polls == frozen
            assert calls == observed_calls
        fresh_sid = await svc.start_logging("local")
        assert fresh_sid != sid
        await until(
            svc,
            lambda s: (
                s.session_id == fresh_sid
                and s.state == "running"
                and s.committed_polls >= 1
            ),
        )
        await svc.stop_logging(fresh_sid)
        assert (await svc.get_status()).state == "stopped"
