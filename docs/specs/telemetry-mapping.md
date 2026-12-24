# Telemetry mapping (05.4.4)

- MAP-001: Pure synchronous functions; no clock access, I/O, retries or dependencies.
- MAP-002: Preserve session, sequence, definition ID, protocol, unit and request timing.
- MAP-003: OBD values are already decoded; preserve value and normalized raw tuple.
- MAP-004: SSM supports one-byte definitions only; apply registry convert_u8 exactly once and preserve raw body.
- MAP-005: Reject mismatched protocol, PID/address, invalid input types, invalid SSM byte and unsupported length with ValueError. Do not silently manufacture a failure record from programming errors.
- MAP-006: Explicit map_failure accepts caller-classified FailureKind and reason, optional raw evidence, and preserves metadata. Model validation applies to both functions.
- MAP-007: No capability discovery or exception classification here; caller must select supported parameters and classify diagnostic exceptions. Cancellation is not converted into a record.
- MAP-008: Raw evidence is normalized client output, not full wire capture. No re-decoding of raw data; caller supplies genuine client readings and matching timing.
- MAP-009: QA covers nonfinite/boolean OBD values, invalid SSM raw evidence, invalid context, exact raw preservation without re-decoding, unit propagation, and failure records for multibyte definitions (no successful multibyte mapping).
