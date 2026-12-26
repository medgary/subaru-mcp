# Runtime configuration architecture (05.6.6)

**Software QA complete.** The collector implements the
[RPC-01–RPC-09 contract](../specs/runtime-polling-configuration.md) with a
single pending batch. [Final acceptance](../specs/runtime-configuration-integration.md)
covers Windows and Linux on the TCP simulator. Physical adapter and ECU
compatibility remain unverified.

## Existing reuse points

- `collector/loop.py` — `TelemetryCollectionLoop` owns the immutable active
  task tuple, advances deadlines by selected-task identity, and commits sequence
  before publication. A separate stop flag stays set once requested. The
  reusable wake event interrupts a wait for either a change or a stop.
- `scheduler/configuration.py` — reuse `PollingOverride` and
  `reconfigure_schedule` for full atomic validation and transformation.
- `registry/resolved_catalog.py` — trusted fixed capabilities for the session;
  no replacement catalog can arrive through the runtime control API.
- `collector/owner.py` — owns lifecycle, stop and cleanup; delegates the
  configuration API and rejects requests outside active RUNNING state.
- `collector/waiter.py` — retain the injected waiter contract and existing
  interruptible production waiter. The loop alone clears the signal.

## Component and state boundaries

```text
Trusted composition root
  | supplies existing executor + resolved catalog
  v
DiagnosticSessionOwner (lifecycle + request admission)
  |
  | synchronous request_reconfiguration(overrides) -> None
  | configuration_snapshot() -> RuntimeConfigurationSnapshot
  v
TelemetryCollectionLoop
  | immutable active tasks + effective revision
  | one pending tuple (None = no request; () = valid no-op)
  | sticky stop latch + reusable wake event
  |
  | safe boundary (after read, commit, callback, failure policy)
  v
reconfigure_schedule(current tasks, trusted catalog, overrides,
                     protocol, monotonic application time)
  |
  v
Atomic publication of active tasks + revision; clear pending;
select_next_fair -> existing executor -> existing protocol clients
```

Construction with optional catalog validates the initial task tuple without
reading the clock or performing I/O; absent catalog keeps legacy behavior.
Admission and validation are synchronous and event-loop-local; reject requests
when inactive, stopped, unconfigured, or the slot is occupied. No locks across
awaits, no configuration worker, no FIFO, no Future or caller cancellation
protocol, no optimistic expected-revision field. Callbacks may submit requests
without awaiting application. A frozen snapshot exposes active tasks, effective
revision and whether one batch is pending; normal deadline advancement does not
change revision. Accepted requests are not guarantees of application.

## Safe boundary and exit

1. Check sticky stop first; discard pending on exit.
2. If a batch is pending, recompute using the latest committed task tuple and
   the same monotonic clock. Publish only a fully validated candidate. Increment
   revision exactly once on an effective task-tuple change, not on no-op.
3. Clear the reusable wake signal before selection in the same synchronous turn.
   If no task is due, await the existing waiter with current absolute deadline or
   None. A newly admitted batch signals that event, waking both kinds of wait.
4. Execute one selected read, advance the existing deadline, commit sequence,
   publish and apply existing continuation policy. Yield, then repeat.

Stop always wins at the boundary, and cancellation, fatal errors or unexpected
exceptions discard pending and close admission in finally. There is no rollback
of already completed reads or applied schedules. Owner cleanup remains exactly
as before. Existing one-shot, backpressure, fairness and diagnostic failure
semantics are preserved in both run methods.

## Verification

The 92 runtime configuration cases cover admission, scheduling, failure
handling and cleanup. The 31 final integration cases exercise real clients
over loopback TCP for OBD-II CAN, SSM2 CAN and SSM2 K-Line.

The scheduler checks parameter IDs against the trusted session catalog.
Sprint 06.1 checks the resulting SSM profile against the client's trusted
definitions before accepting a pending batch. The driver independently checks
the requested address and frame before transmission. The project owner accepted
[SSM2-01](../../ROADMAP.md#ssm2-01-independent-address-validation) after 06.1 Final QA.

## Explicit limits

One pending batch is the queue bound. Existing rate validation remains, but
not a guarantee of adapter throughput or aggregate bus capacity. Durable
revision history, external MCP API, request receipts, session factory, hardware
validation and mixed-protocol sessions remain out of scope. No raw commands,
ECU writes, retries, reconnection, new runtime dependencies or license changes.
