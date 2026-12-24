# Telemetry Sample Model (05.4.1)

- TSM-001: frozen dataclass, value equality and hashable fields.
- TSM-002: session_id is a nonblank string, preserved verbatim.
- TSM-003: sequence is an exact nonnegative int (not bool), starting at zero permitted.
- TSM-004: parameter_id matches `[a-z][a-z0-9_]*` as in the registry.
- TSM-005: protocol is a member of the existing registry Protocol enum.
- TSM-006: timestamp_utc is an aware datetime with zero UTC offset; preserve supplied timestamp.
- TSM-007/008: monotonic_ns and latency_ns are exact nonnegative ints; latency_ns must not exceed monotonic_ns (same nonnegative clock domain).
- TSM-009: value is a finite int or float, excluding bool; no implicit conversion.
- TSM-010: unit is a nonblank string, preserved verbatim.
- TSM-011/012: raw is nonempty exact bytes for SSM or nonempty exact tuple of nonblank strings for OBD; preserve verbatim. No wire parsing or validation of payload semantics here.
- TSM-013: invalid inputs raise ValueError; no unit conversion or registry lookup.
- TSM-014/015: no I/O, clock access or new dependencies.

Timestamp represents client-side completion, not ECU acquisition time. Monotonic time is meaningful within the same clock domain; UTC may move backwards. Sequence allocation, cross-sample ordering, clock capture, failure representation and mapping are deferred. Raw is the diagnostic client's response, not a TCP wire dump. Successful samples only in this stage.

## Final QA boundaries

The model accepts named zero-offset timezones, equal latency and monotonic timestamps, and finite Python integers without float coercion (including integers outside the float range). Downstream storage and serialization must define their own representable numeric ranges. Raw response shape is checked, not payload semantics; multiple nonblank OBD lines are preserved. No cross-sample ordering or wall-clock monotonicity is enforced. Session labels and units are preserved verbatim. The model remains independent of clock capture and diagnostic I/O.
