# Telemetry quality and failure representation

Sprint 05.4.3. Baseline: 43b0f42, 1396 passing tests on Windows.

## Requirements

- DQ-001: frozen TelemetryFailure, equality and hashing for valid records.
- DQ-002/003: DataQuality and FailureKind are string enums with the values in quality.py.
- DQ-004/005/006/007: session ID, sequence, parameter ID and protocol follow TelemetrySample validation exactly.
- DQ-008/009/010: timing follows RequestTiming validation: aware zero-offset UTC, exact nonnegative integer nanoseconds, latency <= monotonic timestamp. Preserve supplied timestamp.
- DQ-011: kind must be a FailureKind member; reason must be a nonblank string, preserved verbatim.
- DQ-012: raw defaults to None (unavailable). If present, SSM requires nonempty exact bytes; OBD requires a nonempty exact tuple of nonblank strings. Preserve contents; no semantic decoding. Empty or wrong-protocol raw is rejected.
- DQ-013: quality_of returns GOOD for TelemetrySample, MISSING for NO_DATA, INVALID for PROTOCOL_ERROR, DECODE_ERROR and CONVERSION_ERROR, ERROR for all remaining failure kinds. Invalid record types raise ValueError.
- DQ-014/015: TelemetryRecord is the union of existing TelemetrySample and TelemetryFailure. Failure has no value or unit; never substitute zero or NaN.
- DQ-016/017: no I/O, dependencies or changes to existing public models. Invalid fields raise ValueError.

## Reuse and boundaries

Reuse RequestTiming for timing validation in GREEN. Match existing TelemetrySample metadata/raw rules without constructing a fictitious successful sample. Existing TransportTimeout, TransportDisconnected, TransportError, ElmProtocolError, ElmResponseError, SsmCodecError and SsmClientError were identified in the source snapshot; exception-to-kind mapping is deferred to 05.4.4. Cancellation is not a failure kind. Timeout and disconnect are ERROR, not NO_DATA. Raw is normalized diagnostic evidence, not guaranteed wire capture; malformed wire bytes may be unavailable. No stale-data policy, scheduler, persistence or cross-record ordering in this stage.

## Final QA

Preserve the ValueError validation contract with narrowly scoped TRY004 exceptions; no global lint suppression. Test fixtures use dictionary literals. Additional QA covers all frozen fields, evidence-independent classification for every failure kind, protocol changes, clock correction and verbatim metadata. No exception mapping or automatic retry is introduced.
