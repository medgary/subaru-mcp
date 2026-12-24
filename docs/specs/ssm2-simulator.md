# SSM2 simulator — 04.6.1 Virtual ECU model

Baseline: db21ae1 (429 tests). RED: independent synchronous model, no I/O or dependencies.

- ECU-001–004: keyword-only constructor; immutable bytes SSM ID (3), ROM ID (5), capabilities (0–246 bytes, so identity body fits K-Line's 255-byte length).
- ECU-005–008: copy input mapping; exact integer addresses 0..0xFFFFFF and values 0..255 (bool rejected). Unknown addresses raise VirtualEcuError, including set_value; no implicit allocation. Local set_value only, never a diagnostic command.
- ECU-009–013: handle_request accepts bytes and exact boolean is_can; AA (CAN) or BF (K-Line) returns EA or FF followed by IDs and capabilities. A8 00 plus 1..84 three-byte big-endian addresses returns E8 followed by values in original order, including duplicates. Validate entire request before returning.
- ECU-014–016: malformed, unsupported, continuous, write, wrong-mode and unknown-address requests raise VirtualEcuError (ValueError subclass). No memory mutation through handle_request. Error-to-ELM response mapping belongs to 04.6.2.
- ECU-017–020: isolated instances, deterministic behavior, regression baseline unchanged, no dependencies. Reuse existing codec validation where applicable.

Out of scope: TCP, ELM framing, OBD-II, scenarios, time, fault injection, real hardware. Synthetic values are not a model of actual Subaru counter semantics.

## Final QA

Boundary coverage includes empty and maximum capabilities, binary identifiers,
empty memory, address/value extremes, mapping snapshots, rejected requests
without state mutation, repeat identification, and K-Line codec round trips
with up to 84 addresses. The model remains synchronous; callers must serialize
access if sharing an instance across threads. K-Line response framing in tests
is synthetic and does not establish hardware compatibility.
