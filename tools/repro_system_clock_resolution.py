"""Reproduction for finding D-06.5-1 (Sprint 06.5). Not part of the regression.

On Windows, time.monotonic_ns() is GetTickCount64 with 15.625 ms steps in
Python 3.12 and QueryPerformanceCounter from 3.13. SPEC names Windows and
Python 3.12.12 as the target and asks for measured latency percentiles, while
CLK-002 prescribes time.monotonic_ns. The implementation follows the spec, so
the fix is a requirement change for the owner to agree on: move SystemClock to
a finer source, such as time.perf_counter_ns (already used by probe.py).

The name does not match python_files on purpose. Until that decision is taken
the 06.5 review asked to keep this out of the default regression; run it by
path. The 1 ms threshold below is a proposal to be confirmed with the fix.
"""

import time

from subaru_mcp.telemetry.clock import SystemClock, finish_request, start_request

SHORT_REQUEST_NS = 5_000_000
PROPOSED_RESOLUTION_NS = 1_000_000
WAIT_LIMIT_NS = 1_000_000_000
TRIALS = 5


def _wait_until(condition):
    """Busy-wait with an upper bound: never sleeps and never waits forever."""
    limit = time.perf_counter_ns() + WAIT_LIMIT_NS
    while not condition():
        if time.perf_counter_ns() > limit:
            raise AssertionError("condition not met within the wait limit")


def test_system_clock_times_a_short_request():
    clock = SystemClock()
    latencies = []
    for _ in range(TRIALS):
        # Begin right after a change of the clock under test, so a clock with
        # 15.625 ms steps cannot advance during the short request below.
        first = clock.monotonic_ns()
        _wait_until(lambda first=first: clock.monotonic_ns() != first)
        started = start_request(clock)
        until = time.perf_counter_ns() + SHORT_REQUEST_NS
        _wait_until(lambda until=until: time.perf_counter_ns() >= until)
        latencies.append(finish_request(clock, started).latency_ns)
    # The shortest trial rules out a descheduled thread; a coarse clock stays 0.
    assert min(latencies) >= PROPOSED_RESOLUTION_NS, latencies
