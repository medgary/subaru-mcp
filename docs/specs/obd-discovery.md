# Extended PID Discovery (05.3.3.2)

Baseline: aaae545. Add `ObdClient.discover_evidence() -> ObdCapabilityEvidence`.

- OBD-DISC-001: Preserve legacy discover() and scalar read() behavior.
- OBD-DISC-002/003: Allow exactly 0120 in addition to existing OBD commands; do not expose PID 20 as a scalar.
- OBD-DISC-004: Request 0100 first, then 0120 only if the least significant bit of the first bitmap is set. Never request 0140.
- OBD-DISC-005/006: Require one response line, positive mode 41, matching PID and exactly four payload bytes; reject malformed or multiple lines.
- OBD-DISC-007: Preserve original bitmap bytes in immutable evidence.
- OBD-DISC-008: A framed NO DATA response yields missing evidence for that group; preserve a valid first bitmap when the second returns NO DATA. Other adapter errors, malformed replies, disconnect, timeout and cancellation propagate. No retries.
- OBD-DISC-009/010: No writes to ECU, new dependencies or automatic fallback.
- OBD-DISC-011/012: Preserve driver ownership and error handling. Caller must exclusively own the diagnostic session during discovery. With headers disabled, single-line replies do not establish physical responder identity; evidence is provisional until responder binding is verified. Mixed error/data lines must not be interpreted as clean NO DATA (review driver framing during GREEN).

RED adds only the new client stub and tests; driver allowlist changes are deferred to GREEN. Simulator integration is deferred to 05.3.3.4.

## Final QA

- Mixed data and NO DATA in either order and either bitmap group are protocol errors and close the transport.
- Active cancellation in either group propagates and closes the transport. No partial evidence is returned on cancellation.
- Each discovery starts with a fresh 0100; no cached evidence or third bitmap request. Legacy discover still raises on NO DATA.
- TCP acceptance checks fragmented replies and command-level serialization. The two-command discovery is not an atomic transaction: the caller must prevent competing session operations. Physical responder binding remains unverified.
- The legacy integration allowlist test now rejects 0140 instead of 0120; preserve that manual change. Simulator integration remains deferred.
