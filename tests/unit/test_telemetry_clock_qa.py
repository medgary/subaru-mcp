"""Boundary and contract checks for telemetry clocks."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest
from test_telemetry_clock import START, ScriptedClock

from subaru_mcp.registry.model import Protocol
from subaru_mcp.telemetry.clock import (
    ManualClock,
    RequestTiming,
    finish_request,
    start_request,
)
from subaru_mcp.telemetry.model import TelemetrySample


def test_many_fractional_advances():
    clock = ManualClock(utc_start=START)
    for _ in range(1001):
        clock.advance_ns(999)
    assert clock.monotonic_ns() == 999999
    assert clock.utc_now() == START + timedelta(microseconds=999)
    clock.advance_ns(1)
    assert clock.utc_now() == START + timedelta(milliseconds=1)


def test_large_integer_precision():
    clock = ManualClock(utc_start=START, monotonic_start_ns=10**30)
    delta = 2**53 + 1
    clock.advance_ns(delta)
    assert clock.monotonic_ns() == 10**30 + delta
    assert clock.utc_now() == START + timedelta(microseconds=delta // 1000)


def test_huge_overflow_preserves_remainder():
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    with pytest.raises(ValueError):
        clock.advance_ns(10**100)
    assert clock.monotonic_ns() == 999
    assert clock.utc_now() == START
    clock.advance_ns(1)
    assert clock.utc_now() == START + timedelta(microseconds=1)


def test_invalid_updates_preserve_remainder():
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    with pytest.raises(ValueError):
        clock.advance_ns(-1)
    with pytest.raises(ValueError):
        clock.set_utc(START.replace(tzinfo=None))
    clock.advance_ns(1)
    assert clock.monotonic_ns() == 1000
    assert clock.utc_now() == START + timedelta(microseconds=1)


def test_set_utc_discards_fraction():
    clock = ManualClock(utc_start=START)
    clock.advance_ns(999)
    clock.set_utc(START)
    clock.advance_ns(1)
    assert clock.utc_now() == START
    assert clock.monotonic_ns() == 1000
    clock.advance_ns(999)
    assert clock.utc_now() == START + timedelta(microseconds=1)


def test_year_boundary():
    clock = ManualClock(utc_start=START - timedelta(microseconds=1))
    clock.advance_ns(1000)
    assert clock.utc_now() == START


def test_named_utc_and_backward_correction():
    named = START.astimezone(timezone(timedelta(0), "test UTC"))
    clock = ManualClock(utc_start=named, monotonic_start_ns=100)
    assert clock.utc_now().tzinfo is UTC
    clock.set_utc(named - timedelta(days=1))
    assert clock.utc_now().tzinfo is UTC
    assert clock.monotonic_ns() == 100


def test_all_timing_fields_frozen():
    timing = RequestTiming(START, 10, 5)
    for field in ("timestamp_utc", "monotonic_ns", "latency_ns"):
        with pytest.raises(FrozenInstanceError):
            setattr(timing, field, None)
    assert hash(timing) == hash(RequestTiming(START, 10, 5))


def test_finish_reads_each_clock_once():
    clock = ScriptedClock(monotonic=100)
    assert finish_request(clock, 99) == RequestTiming(START, 100, 1)
    assert clock.calls == ["monotonic", "utc"]


def test_backward_finish_does_not_read_utc():
    clock = ScriptedClock(monotonic=9)
    with pytest.raises(ValueError):
        finish_request(clock, 10)
    assert clock.calls == ["monotonic"]


def test_sequential_requests_exclude_idle_time():
    clock = ManualClock(utc_start=START)
    first = start_request(clock)
    clock.advance_ns(10)
    first_timing = finish_request(clock, first)
    clock.advance_ns(100)
    second = start_request(clock)
    clock.advance_ns(20)
    second_timing = finish_request(clock, second)
    assert first_timing == RequestTiming(START, 10, 10)
    assert second_timing == RequestTiming(START, 130, 20)


def test_obd_sample_preserves_timing():
    clock = ManualClock(utc_start=datetime(2026, 1, 1, tzinfo=UTC))
    started = start_request(clock)
    clock.advance_ns(1234567)
    timing = finish_request(clock, started)
    sample = TelemetrySample(
        session_id="qa",
        sequence=0,
        parameter_id="rpm",
        protocol=Protocol.OBD,
        timestamp_utc=timing.timestamp_utc,
        monotonic_ns=timing.monotonic_ns,
        latency_ns=timing.latency_ns,
        value=800.0,
        unit="rpm",
        raw=("410C0C80",),
    )
    assert sample.timestamp_utc == START + timedelta(microseconds=1234)
    assert sample.monotonic_ns == sample.latency_ns == 1234567
