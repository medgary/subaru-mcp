# OBD-II client — Sprint 04.1

Baseline: 2763cb3. RED introduces contracts only.

- OBD-001/002: fixed Mode 01 allowlist: 00, 04, 05, 06, 07, 0B, 0C, 0D, 0E, 0F, 10, 11, 33. No arbitrary commands, writes or DTC clearing. GREEN adds a separate driver entry point; existing allowlists remain unchanged.
- OBD-003: scalar formulas (A/B unsigned bytes): 04/11 A*100/255 percent; 05/0F A-40 Celsius; 06/07 (A-128)*100/128 percent; 0B/33 A kPa; 0C (256*A+B)/4 rpm; 0D A km/h; 0E A/2-64 degrees; 10 (256*A+B)/100 g/s.
- OBD-004/005: require one headerless positive response 41 PID with exact payload length and hexadecimal bytes, spaced or compact. Reject wrong PID, negative response, malformed or extra bytes with ElmProtocolError.
- OBD-006: discover reads PID 00, returns set of supported PIDs 01 through 20 (hex), MSB first. PID 20 indicates continuation. Later bitmap pages and automatic capability enforcement are deferred; PID 33 availability is not established by PID 00.
- OBD-007/008: propagate driver response errors, timeout and cancellation; no retries. Driver owns stream cleanup.
- OBD-009/010: no ECU writes; tests use simulated transport only.
- OBD-011: scalar reading retains normalized response lines, not exact wire bytes. Raw wire capture deferred to telemetry.
- OBD-012: reject multiple response lines, even identical, because headers are absent and responder identity is unknown. Header-aware routing deferred.

Client requires an initialized, connected, exclusively owned adapter with headers disabled. No implicit initialization or protocol search. Invalid scalar PID raises ElmCommandRejected before I/O; invalid decoder input raises ValueError. Discovery is explicit, not automatic. Hardware compatibility is unverified.

RED acceptance: 94 existing tests pass; 32 new tests fail with NotImplementedError. GREEN implements contracts without changing existing tests. QA adds real TCP loopback, timeout/cancellation and driver allowlist tests.

## QA

Loopback tests cover fragmented prompt, concurrent scalar requests, recovery after
NO DATA, exact wire allowlist and interface isolation, active cancellation and
response timeout with transport closure. Unit QA covers numeric boundaries,
immutable readings and registry, and empty/full first-page bitmaps.
No production API changes are needed for this QA patch. Physical ECU behavior,
header-aware routing and later bitmap pages remain unverified or deferred.
