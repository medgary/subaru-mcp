# Scheduler readiness — Sprint 05.4

Telemetry records, request timing, capability resolution and mapping are available independently of scheduling. The next sprint should implement a deterministic scheduling policy, not transport I/O.

## Proposed scheduler contract

- Build a polling plan from supported parameters in a resolved catalog; exclude UNKNOWN and UNSUPPORTED.
- Use monotonic integer nanoseconds for due times. UTC is record metadata only.
- Preserve priority and target frequency from the registry; target frequency is not achieved throughput.
- Define deterministic tie-breaking, missed-deadline behavior and starvation protection in the scheduler SDD before implementation.
- Do not accumulate an unbounded backlog or issue overlapping requests on one diagnostic session.
- Keep planned deadlines distinct from actual request start/completion and latency. Sequence assignment belongs to the collector.
- Keep session ownership, exception classification, reconnect policy, persistence and dynamic plan changes outside the initial pure scheduling model.

## Boundaries

OBD and SSM require independent sessions or explicit switching; a mixed catalog does not authorize simultaneous requests. Only single-byte SSM mappings are currently supported. Raw evidence is normalized diagnostic data, not a wire capture. ManualClock integration tests use synthetic elapsed times. Hardware protocol compatibility, actual throughput, and RomRaider definition licensing remain unverified. No ECU writes or deliberate misfire tests are required.
