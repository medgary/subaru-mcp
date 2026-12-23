# SSM2 Transport — Sprint 04.4.1

Baseline: c205ca0, 226 tests. Source: docs/research/ssm2-elm327-compatibility.md.

This increment defines the interface and tests exclusive CAN adapter configuration only. No ECU payload is sent in this increment. CAN payload parsing and K-Line configuration are deferred to 04.4.2 and 04.4.3.

- TR-001: SsmTransport exposes initialize(), read_address(address), close(). Responses are SSM bodies (not ASCII or K-Line framing). One address per request. Implementations validate opcode and length; client applies address/capability policy.
- TR-002: SsmElmSession owns an already connected, initialized ElmDriver exclusively. No concurrent OBD, protocol detection or other driver use is permitted by the caller. GREEN must use a narrow internal configuration path, not a public arbitrary command API.
- TR-003: configure_can sends exactly ATSP6, ATCAF1, ATH0, ATSH7E0, ATCRA7E8, in order, requiring exactly OK for each. These settings are provisional and require hardware validation. No automatic fallback or retries.
- TR-004: On any configuration failure (including adapter errors, timeout or active cancellation), close the session and propagate the error. Unexpected acknowledgement is ElmProtocolError. No subsequent configuration commands after failure.
- TR-005: close is idempotent and does not send ECU commands. Closed sessions cannot be reused. Concurrent configuration and close lifecycle tests will be added in QA; caller must not share the underlying driver.
- TR-006: Existing command, protocol_command and obd_command allowlists remain unchanged. No raw public ECU write path. No hardware tests in this increment.

RED: configuration order, failure at each step, close and existing allowlist regression. GREEN: implement configuration and lifecycle; QA adds timeout, cancellation, repeat configuration and TCP simulator. Existing 226 tests must pass. Hardware validation pending.

QA: concurrent configuration is serialized; repeat configuration is a no-op. Close waits for active configuration. Cancellation while waiting does not close the active session; active cancellation and timeout invalidate it. Underlying transport close must be idempotent (driver and session may both close on failure). Exclusive driver ownership remains a caller contract. Cleanup failure handling and hardware validation remain open. TCP loopback verifies fragmented echoed acknowledgements.
