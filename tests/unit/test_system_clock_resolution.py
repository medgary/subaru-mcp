"""SystemClock source contract (Sprint 06.5.1, D-06.5-1; CLK-002).

SystemClock must read time.perf_counter_ns(). On Windows with Python 3.12 the
former source time.monotonic_ns() is GetTickCount64 with 15.625 ms steps, which
recorded short requests as zero latency. These tests script the source or read
its metadata; none of them waits on wall time.
"""

import time
from datetime import datetime, timedelta

import pytest

from subaru_mcp.telemetry import clock as clock_module
from subaru_mcp.telemetry.clock import (
    RequestTiming,
    SystemClock,
    finish_request,
    start_request,
)

# 2**53 + 1 is not representable as a float: a lossless path must return it as is.
ABOVE_FLOAT_EXACT = 9007199254740993
MAX_RESOLUTION_S = 0.001


class ScriptedTime:
    """Stands in for the module-level name `time` inside a single test."""

    def __init__(self, readings):
        self.readings = iter(readings)
        self.calls = []

    def perf_counter_ns(self):
        self.calls.append("perf_counter_ns")
        return next(self.readings)

    def monotonic_ns(self):
        self.calls.append("monotonic_ns")
        pytest.fail("SystemClock read time.monotonic_ns() instead of perf_counter_ns")


@pytest.fixture
def script_time(monkeypatch):
    """Replace only the name `time` of the telemetry clock module."""

    def install(*readings):
        fake = ScriptedTime(readings)
        monkeypatch.setattr(clock_module, "time", fake)
        return fake

    return install


def test_s1_system_clock_reads_perf_counter_once(script_time):
    fake = script_time(ABOVE_FLOAT_EXACT)
    clock = SystemClock()
    value = clock.monotonic_ns()
    assert value == ABOVE_FLOAT_EXACT
    assert type(value) is int
    assert fake.calls == ["perf_counter_ns"]
    # UTC timestamps keep their own source and read no counter.
    observed = clock.utc_now()
    assert isinstance(observed, datetime) and observed.utcoffset() == timedelta(0)
    assert fake.calls == ["perf_counter_ns"]


def test_s2_perf_counter_source_metadata():
    info = time.get_clock_info("perf_counter")
    nanoseconds = info.resolution * 1_000_000_000
    print(
        "perf_counter:",
        f"implementation={info.implementation!r} monotonic={info.monotonic}",
        f"adjustable={info.adjustable} resolution={info.resolution} s",
        f"= {nanoseconds:.0f} ns",
    )
    # The metadata describes the source; S1 proves that SystemClock uses it.
    assert info.monotonic is True
    assert 0 < info.resolution <= MAX_RESOLUTION_S


def test_s3_scripted_readings_through_system_clock(script_time):
    base = ABOVE_FLOAT_EXACT
    fake = script_time(base, base, base, base + 7, base, base - 1)
    clock = SystemClock()
    # Two identical readings are a valid measurement with zero latency.
    assert finish_request(clock, start_request(clock)).latency_ns == 0
    # The difference stays exact where a float would already have rounded.
    timing = finish_request(clock, start_request(clock))
    assert timing == RequestTiming(timing.timestamp_utc, base + 7, 7)
    # A backward reading is rejected after the monotonic read, before UTC.
    with pytest.raises(ValueError, match="backwards"):
        finish_request(clock, start_request(clock))
    assert fake.calls == ["perf_counter_ns"] * 6
