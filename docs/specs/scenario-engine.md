# Scenario Engine — 04.6.3.1

Pure synchronous model, no network, sleep, system clock or dependencies.

- SCN-001/002: VirtualClock starts at 0 seconds; advance accepts finite nonnegative int/float (not bool); invalid input or overflow raises ValueError without changing time.
- SCN-003/004/005: frozen EngineState, ScenarioEvent and ScenarioSnapshot; timeline is a nonempty tuple starting at zero, with strictly increasing finite nonnegative timestamps. Each event replaces the complete state; no interpolation. At a boundary the new state applies; after the last event it remains constant.
- SCN-006: validate the entire timeline in ScenarioEngine constructor, not in the data classes. RPM exact int 0..16383; coolant finite -40..215 C; load finite 0..100 percent; roughness tuple of four exact ints 0..255 in cylinder order. Reject bool for numeric fields. Invalid input raises ValueError. Snapshot elapsed is current clock time, not event time.
- SCN-007/008/009: reset resets the supplied clock to zero; caller dedicates one clock to each engine. Independent clocks isolate engines. Same timeline and clock progression reproduce snapshots.
- SCN-010/011/012: no background work, real-time dependency or external libraries.
- SCN-013: preserve existing tests and APIs.

The state is synthetic, not a verified Subaru ECU model. OBD/SSM encoding, named diagnostic scenarios, network faults and CLI integration are deferred. No physical ECU access.

## Final QA contract

An event whose state is not an EngineState raises TypeError; invalid field values raise ValueError. Validation occurs at engine construction. The clock uses floating-point seconds, not exact decimal arithmetic. A positive increment smaller than the representable resolution may leave time unchanged. Each engine must receive a dedicated clock; sharing a clock intentionally shares time and reset effects. Boundary, overflow recovery, immutable records, long replay and independent-clock behavior are covered by additional QA tests.
