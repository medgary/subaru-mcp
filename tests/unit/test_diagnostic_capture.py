"""Sprint 05.7 acceptance A01–A09 through the capture interface."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib import import_module
from sys import maxsize

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.resolved_catalog import ResolvedParameterCatalog
from subaru_mcp.telemetry.model import TelemetrySample
from subaru_mcp.telemetry.quality import (
    DataQuality,
    FailureKind,
    TelemetryFailure,
    quality_of,
)

SESSION = "capture-unit"
STAMP = datetime(2026, 1, 1, tzinfo=UTC)
ROUGHNESS = ParameterDefinition(
    id="roughness_4",
    name="Roughness 4",
    description="",
    protocol=Protocol.SSM,
    address=0xD9,
    byte_length=1,
    unit="count",
    conversion="identity",
    capability=Capability(55, 4),
    priority=Priority.CRITICAL,
    target_hz=10,
    source="synthetic",
)
RULE = {"parameter_id": ROUGHNESS.id, "unit": ROUGHNESS.unit, "threshold": 8}


def catalog_for(
    definition: ParameterDefinition = ROUGHNESS,
    status: CapabilityStatus = CapabilityStatus.SUPPORTED,
) -> ResolvedParameterCatalog:
    return ResolvedParameterCatalog((ResolvedParameter(definition, status, "fixture"),))


def make_capture(
    *,
    session_id: str = SESSION,
    catalog: ResolvedParameterCatalog | None = None,
    rule_config: dict[str, object] | None = None,
    **limit_overrides,
):
    # Import at the point of use so pytest still collects the RED matrix.
    capture = import_module("subaru_mcp.telemetry.capture")
    limits = {
        "history_capacity": 3,
        "event_capacity": 3,
        "before_count": 0,
        "after_count": 0,
    }
    limits.update(limit_overrides)
    return capture.DiagnosticCapture(
        session_id=session_id,
        protocol=Protocol.SSM,
        catalog=catalog_for() if catalog is None else catalog,
        limits=capture.CaptureLimits(**limits),
        rule=None if rule_config is None else capture.ThresholdRule(**rule_config),
    )


def sample(
    sequence: int,
    value: int = 8,
    *,
    parameter_id: str = ROUGHNESS.id,
    unit: str = ROUGHNESS.unit,
) -> TelemetrySample:
    return TelemetrySample(
        session_id=SESSION,
        sequence=sequence,
        parameter_id=parameter_id,
        protocol=Protocol.SSM,
        timestamp_utc=STAMP + timedelta(milliseconds=sequence),
        monotonic_ns=(sequence + 1) * 1_000_000,
        latency_ns=100,
        value=value,
        unit=unit,
        raw=bytes((0xE8, value)),
    )


def failure(
    sequence: int,
    kind: FailureKind = FailureKind.NO_DATA,
    *,
    raw: bytes | None = None,
) -> TelemetryFailure:
    return TelemetryFailure(
        session_id=SESSION,
        sequence=sequence,
        parameter_id=ROUGHNESS.id,
        protocol=Protocol.SSM,
        timestamp_utc=STAMP + timedelta(milliseconds=sequence),
        monotonic_ns=(sequence + 1) * 1_000_000,
        latency_ns=100,
        kind=kind,
        reason="synthetic failure",
        raw=raw,
    )


def test_a01_accepts_minimal_capacities_and_finite_threshold():
    capture = make_capture(history_capacity=1, event_capacity=1, rule_config=RULE)
    snapshot = capture.snapshot()
    assert snapshot.history == snapshot.events == ()
    assert snapshot.rule_status == "ready"
    assert snapshot.evicted_events == 0
    assert not snapshot.finished


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("history_capacity", 0, id="zero-history"),
        pytest.param("event_capacity", 0, id="zero-events"),
        pytest.param("before_count", -1, id="negative-before"),
        pytest.param("after_count", -1, id="negative-after"),
        pytest.param("before_count", 4, id="before-exceeds-history"),
        pytest.param("history_capacity", True, id="bool-history"),
        pytest.param("event_capacity", True, id="bool-events"),
        pytest.param("before_count", False, id="bool-before"),
        pytest.param("after_count", False, id="bool-after"),
        pytest.param("after_count", 1.0, id="float-count"),
        pytest.param("history_capacity", maxsize + 1, id="oversized-history"),
        pytest.param("event_capacity", maxsize + 1, id="oversized-events"),
        pytest.param("after_count", maxsize + 1, id="oversized-after"),
    ],
)
def test_a01_rejects_invalid_limits(name, value):
    with pytest.raises(ValueError):
        make_capture(rule_config=RULE, **{name: value})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("parameter_id", "P70", id="invalid-id"),
        pytest.param("parameter_id", 70, id="non-string-id"),
        pytest.param("unit", " ", id="blank-unit"),
        pytest.param("unit", None, id="non-string-unit"),
        pytest.param("threshold", True, id="bool-threshold"),
        pytest.param("threshold", "8", id="non-numeric-threshold"),
        pytest.param("threshold", float("nan"), id="nan"),
        pytest.param("threshold", float("inf"), id="infinite"),
    ],
)
def test_a01_rejects_invalid_rule(name, value):
    with pytest.raises(ValueError):
        make_capture(rule_config=RULE | {name: value})


@pytest.mark.asyncio
async def test_a02_evicts_oldest_record_and_keeps_original_samples_and_failures():
    capture = make_capture(history_capacity=2)
    first = sample(0, 0)
    invalid = failure(1, FailureKind.DECODE_ERROR, raw=b"\xe8")
    third = sample(2, 17)
    assert await capture.on_record(first) is None
    await capture.on_record(invalid)
    before_eviction = capture.snapshot()
    await capture.on_record(third)

    snapshot = capture.snapshot()
    assert before_eviction.history[0] is first
    assert before_eviction.history[1] is invalid
    assert snapshot.history == (invalid, third)
    assert snapshot.history[0] is invalid and snapshot.history[1] is third
    assert snapshot.history[0].raw == b"\xe8"
    assert quality_of(snapshot.history[0]) is DataQuality.INVALID
    assert snapshot.history[1].raw == b"\xe8\x11"
    assert snapshot.rule_status == "disabled" and snapshot.events == ()
    with pytest.raises(AttributeError):
        snapshot.history = ()


@pytest.mark.asyncio
async def test_a03_requires_sequence_zero_before_any_state_changes():
    capture = make_capture(rule_config=RULE)
    empty = capture.snapshot()
    with pytest.raises(ValueError):
        await capture.on_record(sample(1))
    assert capture.snapshot() == empty
    first = sample(0)
    await capture.on_record(first)
    assert capture.snapshot().events[0].trigger is first


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid",
    [
        pytest.param(sample(1), id="repeat"),
        pytest.param(sample(0), id="backwards-sequence"),
        pytest.param(sample(3), id="sequence-gap"),
        pytest.param(replace(sample(2), monotonic_ns=1_000_000), id="backwards-clock"),
        pytest.param(replace(sample(2), session_id="foreign"), id="foreign-session"),
        pytest.param(
            replace(sample(2), protocol=Protocol.OBD, raw=("410C0000",)),
            id="foreign-protocol",
        ),
        pytest.param(object(), id="invalid-record-type"),
    ],
)
async def test_a03_rejects_invalid_input_without_consuming_the_next_sequence(invalid):
    capture = make_capture(rule_config=RULE, before_count=1, after_count=1)
    first, trigger = sample(0, 0), sample(1, 8)
    await capture.on_record(first)
    await capture.on_record(trigger)
    original = capture.snapshot()
    assert original.events == ()

    with pytest.raises(ValueError):
        await capture.on_record(invalid)
    assert capture.snapshot() == original

    next_record = replace(
        sample(2),
        monotonic_ns=trigger.monotonic_ns,
        timestamp_utc=STAMP - timedelta(days=1),
    )
    await capture.on_record(next_record)
    (event,) = capture.snapshot().events
    assert event.before == (first,) and event.trigger is trigger
    assert event.after == (next_record,) and event.after[0] is next_record


@pytest.mark.asyncio
async def test_a03_new_session_starts_with_independent_history_and_rule_state():
    first_capture = make_capture(rule_config=RULE)
    second_capture = make_capture(session_id="second", rule_config=RULE)
    first = sample(0)
    second = replace(sample(0), session_id="second")
    await first_capture.on_record(first)
    assert second_capture.snapshot().history == second_capture.snapshot().events == ()
    await second_capture.on_record(second)

    assert first_capture.snapshot().history == (first,)
    assert second_capture.snapshot().history == (second,)
    assert first_capture.snapshot().events[0].trigger is first
    assert second_capture.snapshot().events[0].trigger is second


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "catalog",
    [
        pytest.param(catalog_for(status=CapabilityStatus.UNKNOWN), id="unknown"),
        pytest.param(
            catalog_for(status=CapabilityStatus.UNSUPPORTED), id="unsupported"
        ),
        pytest.param(ResolvedParameterCatalog(), id="absent"),
        pytest.param(
            catalog_for(
                replace(
                    ROUGHNESS,
                    protocol=Protocol.OBD,
                    address=0x0C,
                    byte_length=2,
                    conversion="obd_pid",
                    capability=None,
                )
            ),
            id="different-protocol",
        ),
        pytest.param(catalog_for(replace(ROUGHNESS, unit="rpm")), id="different-unit"),
    ],
)
async def test_a04_unavailable_rule_keeps_history_and_reports_reason(catalog):
    capture = make_capture(catalog=catalog, rule_config=RULE)
    record = sample(0, 17)
    await capture.on_record(record)
    snapshot = capture.snapshot()
    assert snapshot.rule_status == "unavailable"
    assert snapshot.unavailable_reason.strip()
    assert snapshot.history == (record,) and snapshot.history[0] is record
    assert snapshot.events == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ignored",
    [
        pytest.param(failure(0), id="no-data"),
        pytest.param(failure(0, FailureKind.DECODE_ERROR), id="invalid"),
        pytest.param(failure(0, FailureKind.TIMEOUT), id="error"),
        pytest.param(sample(0, 0, parameter_id="roughness_3"), id="other-id-low"),
        pytest.param(sample(0, 17, parameter_id="roughness_3"), id="other-id-high"),
        pytest.param(sample(0, 0, unit="rpm"), id="other-unit-low"),
        pytest.param(sample(0, 17, unit="rpm"), id="other-unit-high"),
    ],
)
async def test_a05_only_a_valid_below_threshold_sample_rearms_the_rule(ignored):
    capture = make_capture(rule_config=RULE)
    await capture.on_record(ignored)
    assert capture.snapshot().events == ()

    first_trigger = sample(1, 8)
    await capture.on_record(first_trigger)
    await capture.on_record(sample(2, 17))
    await capture.on_record(replace(ignored, sequence=3, monotonic_ns=4_000_000))
    await capture.on_record(sample(4, 17))
    (first_event,) = capture.snapshot().events
    assert first_event.trigger is first_trigger

    await capture.on_record(sample(5, 0))
    second_trigger = sample(6, 8)
    await capture.on_record(second_trigger)
    first_event, second_event = capture.snapshot().events
    assert first_event.trigger is first_trigger
    assert second_event.trigger is second_trigger


@pytest.mark.asyncio
async def test_a06_event_keeps_exact_context_and_anchor_as_the_ring_wraps():
    capture = make_capture(rule_config=RULE, before_count=2, after_count=2)
    first, second = sample(0, 0, parameter_id="roughness_3"), failure(1)
    trigger = sample(2, 8)
    fourth, fifth = failure(3, FailureKind.TIMEOUT), sample(4, 17)
    for record in (first, second, trigger, fourth):
        await capture.on_record(record)
        assert capture.snapshot().events == ()
    await capture.on_record(fifth)
    snapshot = capture.snapshot()
    (event,) = snapshot.events

    assert snapshot.history == (trigger, fourth, fifth)
    assert event.before == (first, second) and event.after == (fourth, fifth)
    assert event.before[0] is first and event.before[1] is second
    assert event.trigger is trigger
    assert event.after[0] is fourth and event.after[1] is fifth
    assert (event.rule.parameter_id, event.rule.unit, event.rule.threshold) == (
        ROUGHNESS.id,
        ROUGHNESS.unit,
        8,
    )
    assert (event.requested_before, event.requested_after) == (2, 2)
    assert event.close_reason == "window_filled"
    with pytest.raises(AttributeError):
        event.before = ()


@pytest.mark.asyncio
async def test_a06_zero_after_publishes_immediately_with_incomplete_before():
    capture = make_capture(rule_config=RULE, before_count=2, after_count=0)
    trigger = sample(0, 17)
    await capture.on_record(trigger)
    (event,) = capture.snapshot().events
    assert event.trigger is trigger
    assert event.before == event.after == ()
    assert (event.requested_before, event.requested_after) == (2, 0)
    assert event.close_reason == "window_filled"


@pytest.mark.asyncio
async def test_a07_crossing_on_last_after_record_does_not_open_another_capture():
    capture = make_capture(rule_config=RULE, before_count=1, after_count=2)
    records = tuple(
        sample(index, value) for index, value in enumerate((8, 0, 8, 17, 0, 8, 17, 17))
    )
    for record in records[:4]:
        await capture.on_record(record)
    (first,) = capture.snapshot().events
    assert first.trigger is records[0] and first.after == records[1:3]

    for record in records[4:]:
        await capture.on_record(record)
    first, second = capture.snapshot().events
    assert first.trigger is records[0] and first.after == records[1:3]
    assert second.trigger is records[5] and second.before == (records[4],)
    assert second.after == records[6:8]


@pytest.mark.asyncio
async def test_a08_finish_closes_one_partial_event_and_rejects_later_input():
    capture = make_capture(rule_config=RULE, before_count=1, after_count=2)
    trigger, after = sample(0, 8), failure(1)
    await capture.on_record(trigger)
    await capture.on_record(after)
    assert capture.snapshot().events == ()

    assert capture.finish() is None
    finished = capture.snapshot()
    (event,) = finished.events
    assert finished.finished and finished.history == (trigger, after)
    assert event.before == () and event.trigger is trigger
    assert event.after == (after,) and event.after[0] is after
    assert (event.requested_before, event.requested_after) == (1, 2)
    assert event.close_reason == "session_ended"
    capture.finish()
    with pytest.raises(RuntimeError):
        await capture.on_record(sample(2))
    assert capture.snapshot() == finished


@pytest.mark.asyncio
@pytest.mark.parametrize("record_count", [0, 1], ids=["empty", "already-closed"])
async def test_a08_finish_does_not_add_an_event_when_no_capture_is_pending(
    record_count,
):
    capture = make_capture(rule_config=RULE, after_count=0)
    if record_count:
        await capture.on_record(sample(0))
    before = capture.snapshot()
    assert len(before.events) == record_count

    capture.finish()
    finished = capture.snapshot()
    assert finished.finished and finished.events == before.events
    capture.finish()
    assert capture.snapshot() == finished


@pytest.mark.asyncio
async def test_a09_bounds_retained_events_and_history_and_counts_each_eviction():
    capture = make_capture(
        rule_config=RULE,
        history_capacity=3,
        event_capacity=1,
        before_count=2,
        after_count=1,
    )
    await capture.on_record(sample(0, 8))
    await capture.on_record(sample(1, 0))
    first_snapshot = capture.snapshot()
    assert first_snapshot.evicted_events == 0

    for sequence in range(2, 128):
        await capture.on_record(sample(sequence, 8 if sequence % 2 == 0 else 0))
        snapshot = capture.snapshot()
        assert len(snapshot.history) <= 3
        assert len(snapshot.events) == 1
        assert snapshot.evicted_events == (sequence - 1) // 2

    assert tuple(record.sequence for record in snapshot.history) == (125, 126, 127)
    (event,) = snapshot.events
    assert event.trigger.sequence == 126
    assert tuple(record.sequence for record in event.before) == (124, 125)
    assert tuple(record.sequence for record in event.after) == (127,)
    assert snapshot.evicted_events == 63
    assert tuple(record.sequence for record in first_snapshot.history) == (0, 1)
    assert first_snapshot.events[0].trigger.sequence == 0
    assert first_snapshot.evicted_events == 0
