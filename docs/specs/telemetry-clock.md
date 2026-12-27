# Telemetry clock (Sprint 05.4.2)

- CLK-001: Clock is a structural protocol exposing utc_now and monotonic_ns.
- CLK-002: SystemClock uses datetime.now(UTC) for UTC timestamps and time.perf_counter_ns() for monotonic integer nanoseconds. On supported targets the performance counter must be monotonic and its reported resolution must be positive and at most 0.001 seconds. Changed in Sprint 06.5.1 for D-06.5-1; before, the source was time.monotonic_ns().
- CLK-003: UTC values must be datetime with zero UTC offset; naive and nonzero offsets are invalid.
- CLK-004: Monotonic values are exact nonnegative integers (not bool).
- CLK-005: ManualClock starts at supplied UTC and monotonic values, independently.
- CLK-006: Invalid initial values raise ValueError.
- CLK-007: advance_ns accepts exact nonnegative integers, advances both scales, and retains submicrosecond remainder. UTC truncates to whole microseconds, never rounds.
- CLK-008: No monotonic reset or backward advance.
- CLK-009: set_utc changes only UTC and resets its fractional remainder; backward UTC is allowed.
- CLK-010: Invalid advances, UTC overflow (ValueError), and invalid UTC updates leave all state unchanged.
- CLK-011: Instances are independent.
- CLK-012: RequestTiming is frozen and validates UTC, monotonic_ns and latency_ns; latency is nonnegative and at most monotonic_ns.
- CLK-013: start_request reads monotonic once; finish_request reads monotonic then UTC once each, computes exact difference.
- CLK-014: Invalid start/end values or backward monotonic raise ValueError. Invalid start is rejected before reading clock.
- CLK-015: RequestTiming fields can be passed directly to TelemetrySample. Caller must use the same clock scale for start and finish.
- CLK-016: Tests use manual or scripted clocks, no sleep. UTC and monotonic reads are not atomic; UTC is host observation time, not ECU measurement time.
- CLK-017: No new dependencies, no transport or simulator changes. Existing simulator VirtualClock uses float seconds and reset, so is not reused as a telemetry clock.

## Final QA contracts

- ManualClock normalizes zero-offset timestamps to datetime.UTC; RequestTiming validates but preserves the supplied UTC datetime.
- Invalid updates preserve the fractional remainder as well as both visible time scales. Explicit UTC correction discards the remainder.
- Integer monotonic values are not bounded by a database storage range. Persistence must define its own limits.
- Invalid or backward finish monotonic values are rejected before reading UTC. Idle time between separately timed requests is excluded.
- ManualClock is intended for single-owner deterministic use, not concurrent thread-safe access. Host timestamps are sequential observations, not an atomic clock pair or ECU timestamps.
- Additional QA covers large integer precision, calendar rollover, overflow, remainder handling, immutability, read ordering and OBD sample compatibility.
- SystemClock source check (Sprint 06.5.1): time.get_clock_info("perf_counter") must report monotonic True and 0 < resolution <= 0.001 seconds; exactly 0.001 is allowed. A contract test verifies this on each supported target. The reported resolution does not guarantee absolute accuracy, operating-system latency or polling rate.
- The source is read directly in every call: no version switch, fallback, per-call source check or new startup failure mode. On Windows with Python 3.12 time.monotonic_ns() is GetTickCount64 with 15.625 ms steps, which recorded short requests as zero latency.
- Start and finish of a request are read on this one scale and their difference is exact in integer nanoseconds. The counter epoch is not portable time. Absolute readings of different sources or of different runs are never compared; waits receive durations only.
- A zero latency from two identical readings is allowed. No minimum latency, rounding, artificial tick increment or comparison with UTC is introduced, and no request is required to last at least one millisecond.
- Monotonic values archived before the change are not recalculated.
