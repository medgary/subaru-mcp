from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import (
    ManualClock,
    RequestTiming,
    SystemClock,
    finish_request,
    start_request,
)
from subaru_mcp.telemetry.model import TelemetrySample

START = datetime(2026, 1, 1, tzinfo=UTC)
INVALID_UTC = (
    START.replace(tzinfo=None),
    START.astimezone(timezone(timedelta(hours=1))),
    None,
    "UTC",
)
INVALID_NS = (-1, True, 1.5, "1", None)


def test_system_utc():
    before = datetime.now(UTC)
    observed = SystemClock().utc_now()
    after = datetime.now(UTC)
    assert observed.utcoffset() == timedelta(0)
    assert before <= observed <= after


def test_system_monotonic():
    clock = SystemClock()
    first = clock.monotonic_ns()
    assert type(first) is int and first >= 0
    assert clock.monotonic_ns() >= first


def test_initial():
    clock = ManualClock(utc_start=START, monotonic_start_ns=123)
    assert clock.utc_now() == START
    assert clock.monotonic_ns() == 123


@pytest.mark.parametrize("value", INVALID_UTC)
def test_invalid_initial_utc(value):
    with pytest.raises(ValueError):
        ManualClock(utc_start=value)


@pytest.mark.parametrize("value", INVALID_NS)
def test_invalid_initial_monotonic(value):
    with pytest.raises(ValueError):
        ManualClock(utc_start=START, monotonic_start_ns=value)


@pytest.mark.parametrize("delta", [0, 1, 999, 1000, 85_000_000, 10**12])
def test_advance(delta):
    clock = ManualClock(utc_start=START, monotonic_start_ns=17)
    clock.advance_ns(delta)
    assert clock.monotonic_ns() == 17 + delta
    assert clock.utc_now() == START + timedelta(microseconds=delta // 1000)


def test_fractional_remainder():
    clock = ManualClock(utc_start=START)
    for _ in range(10):
        clock.advance_ns(199)
    assert clock.monotonic_ns() == 1990
    assert clock.utc_now() == START + timedelta(microseconds=1)
    clock.advance_ns(10)
    assert clock.utc_now() == START + timedelta(microseconds=2)


@pytest.mark.parametrize("value", INVALID_NS)
def test_invalid_advance_atomic(value):
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    with pytest.raises(ValueError):
        clock.advance_ns(value)
    assert clock.monotonic_ns() == 999
    assert clock.utc_now() == START
    clock.advance_ns(1)
    assert clock.utc_now() == START + timedelta(microseconds=1)


def test_overflow_atomic():
    maximum = datetime.max.replace(tzinfo=UTC)
    clock = ManualClock(utc_start=maximum)
    clock.advance_ns(999)
    with pytest.raises(ValueError):
        clock.advance_ns(1)
    assert clock.monotonic_ns() == 999
    assert clock.utc_now() == maximum
    clock.advance_ns(0)
    assert clock.monotonic_ns() == 999


def test_set_utc():
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    earlier = START - timedelta(days=1)
    clock.set_utc(earlier)
    assert clock.monotonic_ns() == 999
    clock.advance_ns(1)
    assert clock.utc_now() == earlier
    assert clock.monotonic_ns() == 1000


@pytest.mark.parametrize("value", INVALID_UTC)
def test_invalid_set_utc_atomic(value):
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    with pytest.raises(ValueError):
        clock.set_utc(value)
    assert clock.utc_now() == START
    assert clock.monotonic_ns() == 999
    clock.advance_ns(1)
    assert clock.utc_now() == START + timedelta(microseconds=1)


def test_isolation():
    first = ManualClock(utc_start=START)
    second = ManualClock(utc_start=START)
    first.advance_ns(1000)
    assert second.monotonic_ns() == 0
    assert second.utc_now() == START


def test_timing_immutable():
    timing = RequestTiming(START, 10, 10)
    assert timing == RequestTiming(START, 10, 10)
    assert hash(timing) == hash(RequestTiming(START, 10, 10))
    with pytest.raises(FrozenInstanceError):
        timing.latency_ns = 0


@pytest.mark.parametrize("value", INVALID_UTC)
def test_timing_invalid_utc(value):
    with pytest.raises(ValueError):
        RequestTiming(value, 10, 0)


@pytest.mark.parametrize("value", INVALID_NS)
def test_timing_invalid_monotonic(value):
    with pytest.raises(ValueError):
        RequestTiming(START, value, 0)


@pytest.mark.parametrize("value", [*INVALID_NS, 11])
def test_timing_invalid_latency(value):
    with pytest.raises(ValueError):
        RequestTiming(START, 10, value)


class ScriptedClock:
    def __init__(self, monotonic=10, utc=START):
        self.monotonic = monotonic
        self.utc = utc
        self.calls = []

    def monotonic_ns(self):
        self.calls.append("monotonic")
        return self.monotonic

    def utc_now(self):
        self.calls.append("utc")
        return self.utc


def test_read_order():
    clock = ScriptedClock()
    started = start_request(clock)
    assert started == 10
    assert clock.calls == ["monotonic"]
    clock.monotonic = 20
    assert finish_request(clock, started) == RequestTiming(START, 20, 10)
    assert clock.calls == ["monotonic", "monotonic", "utc"]


@pytest.mark.parametrize("value", INVALID_NS)
def test_invalid_start_read(value):
    with pytest.raises(ValueError):
        start_request(ScriptedClock(monotonic=value))


@pytest.mark.parametrize("value", INVALID_NS)
def test_invalid_start_argument(value):
    clock = ScriptedClock()
    with pytest.raises(ValueError):
        finish_request(clock, value)
    assert clock.calls == []


@pytest.mark.parametrize("value", [*INVALID_NS, 9])
def test_invalid_finish_monotonic(value):
    with pytest.raises(ValueError):
        finish_request(ScriptedClock(monotonic=value), 10)


def test_invalid_finish_utc():
    with pytest.raises(ValueError):
        finish_request(ScriptedClock(utc=None), 10)


def test_sample_compatibility_and_utc_correction():
    clock = ManualClock(utc_start=START)
    started = start_request(clock)
    clock.advance_ns(85_000_000)
    clock.set_utc(START - timedelta(days=1))
    timing = finish_request(clock, started)
    sample = TelemetrySample(
        session_id="session-1",
        sequence=0,
        parameter_id="p70",
        protocol=Protocol.SSM,
        timestamp_utc=timing.timestamp_utc,
        monotonic_ns=timing.monotonic_ns,
        latency_ns=timing.latency_ns,
        value=17.0,
        unit="misfire count",
        raw=b"\xe8\x11",
    )
    assert sample.latency_ns == 85_000_000
    assert sample.timestamp_utc == START - timedelta(days=1)


def test_zero_duration():
    clock = ManualClock(utc_start=START)
    assert finish_request(clock, start_request(clock)) == RequestTiming(START, 0, 0)
