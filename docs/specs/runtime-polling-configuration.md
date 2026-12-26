# Runtime Polling Configuration (05.6.6) — SDD

**Software QA complete.** Windows (Python 3.13.2) and Linux (Python 3.12.16)
each passed all 2286 tests. See [final acceptance](runtime-configuration-integration.md)
for the results and limits of simulator testing.

This contract connects the scheduler to the live collector. The scope covers
local polling settings only. It leaves ECU configuration and external MCP
access outside this stage. Requirements come from SPEC F05–F07 and F10,
AGENTS.md and ADR 0001–0003.

## Baseline before 05.6.6

The table describes `subaru-mcp` at `e09ff01` (2194 passing tests).
The [implemented architecture](../architecture/runtime-configuration.md)
describes the changes made in 05.6.6.

| Source (relative to project root) | Existing contract / gap |
|---|---|
| `src/subaru_mcp/scheduler/configuration.py` — `PollingOverride`, `reconfigure_schedule` | Atomic pure validation and transformation; reuse unchanged. |
| `src/subaru_mcp/scheduler/model.py` — `PollingTask`, `period_ns` | Immutable task, validated interval and due time. |
| `src/subaru_mcp/registry/resolved_catalog.py` — `ResolvedParameterCatalog` | Fixed resolved capability snapshot; use the same session evidence. |
| `src/subaru_mcp/collector/loop.py` — `_run_loop`, `_commit_record`, `request_stop` | Single sequential reader; task replacement by identity; current wake event doubles as sticky stop flag. Immediate mutation during an await could lose deadline updates. |
| `src/subaru_mcp/collector/waiter.py` — `CollectionWaiter`, `AsyncioCollectionWaiter` | Interruptible wait; waiter never clears event. |
| `src/subaru_mcp/collector/owner.py` — `DiagnosticSessionOwner` | Exclusive lifecycle and cleanup; no runtime configuration facade. |
| `src/subaru_mcp/collector/executor.py` — `DiagnosticReadingExecutor` | Executes typed reads; does not resolve capabilities itself. |

## Scope and public contract

RPC-01. Add optional keyword-only `catalog: ResolvedParameterCatalog | None = None` to `TelemetryCollectionLoop`. Existing callers without catalog remain valid and retain existing behavior. When provided, validate initial tasks against catalog using `reconfigure_schedule(tasks, catalog, (), protocol=config.protocol, now_ns=0)`; preserve the original schedule and do not read clock or perform I/O in constructor. The trusted composition root supplies the catalog from the same ECU evidence and read permissions as the executor. Never accept a replacement catalog from a runtime caller.

RPC-02. Add synchronous `request_reconfiguration(overrides: tuple[PollingOverride, ...]) -> None` and `configuration_snapshot() -> RuntimeConfigurationSnapshot` to loop and owner (owner delegates). The frozen snapshot exposes `revision: int`, `tasks: tuple[PollingTask, ...]` and `pending: bool`. Initial revision zero. `schedule()` remains the active schedule. Snapshot is observational; deadlines can change without revision change. No new fields in SessionConfig, SessionSnapshot or telemetry records.

RPC-03. Accept requests only while the loop is actively running, with a catalog and no stop requested. Owner additionally requires RUNNING and no owner stop. Reject unavailable state or occupied pending slot with RuntimeError; invalid override batch with ValueError. State check precedes validation. Single event loop, no thread-safety guarantee. No awaiting inside request or snapshot. Requests from callbacks are supported; acceptance does not mean application.

RPC-04. One bounded pending batch, no queue, no overwrite or merge. Validate entire batch synchronously against active tasks with the existing pure helper and `now_ns=0` (validation only, never publish this candidate). Reject invalid input without changing schedule, revision, pending state or wake event. Empty tuple is a valid no-op. No arbitrary addresses, raw commands, new protocol, registry changes or unsupported capabilities. Existing DPC-01..15 semantics apply, including duplicate rejection, metadata validation and disabled/absent rules.

RPC-05. Apply accepted batch only at the next safe boundary, before selection and after the preceding step has completed record/sample commit, callback delivery and continuation decision. Recompute from the latest committed tasks with the session monotonic clock at application, not submission. Publish atomically and clear pending. Increment revision exactly once if the resulting task tuple differs by value from active tuple; no-op does not increment. Preserve sequence and session identity. Frequency changes reset deadline to application time + new period; priority-only changes retain latest committed deadline; newly enabled tasks due at application time; removed tasks absent; unchanged task identity retained. Existing task ordering and catalog ordering for new tasks remain unchanged.

RPC-06. Separate sticky stop state from reusable wake event. Successful submission signals wake event; idle empty or future-deadline waits must return and reevaluate. At loop boundary check stop first, consume pending, clear wake event synchronously before selecting/waiting (no await between checking state and clearing). Waiter contract unchanged. Stop remains sticky, including before run. No busy loop or extra background task. A wake is not a stop.

RPC-07. Stop wins over pending changes at next boundary; discard pending on stop, cancellation, fatal outcome or unexpected exception. Always clear pending and mark runtime inactive in loop finally. No pending change after terminal exit. Stop during read or callback preserves existing graceful completion. Fatal diagnostic error remains primary even if update or stop requested in callback. No new read on cancellation; existing sequence/record commit semantics unchanged. No retry, reconnect, fallback, resource acquisition or cleanup by loop. Owner cleanup and lifecycle contracts unchanged.

RPC-08. Both `run` and `run_records` use the same boundary mechanism. Legacy sample-only fail-fast behavior, failure-aware NO DATA policy, callback backpressure, fairness, one-shot semantics and executor identity must remain intact. Invalid run callbacks do not consume run. No new dependencies. No changes to transport, ECU commands, simulator protocol or public MCP interface.

RPC-09. Rate validation uses existing `period_ns` and registry constraints; no new arbitrary numeric limit is proposed. This does not certify hardware throughput or enforce an aggregate bus budget. Existing sequential scheduling and aging policy remain; no catch-up or parallel polling. Hardware-specific limits and persisted revision history remain deferred; SPEC F07/F08 are not claimed fully satisfied by this stage.

## Boundary algorithm

1. Enter one-shot run; mark runtime active. At each iteration, if stopped, exit.
2. If pending exists, compute candidate using current committed tasks and current monotonic time; publish candidate and revision together; clear pending. If computation fails unexpectedly, propagate without partial publication.
3. Clear wake event, select using current clock and existing fairness policy. If no task is due, await existing waiter; otherwise await existing step (read, commit, publish, continuation policy).
4. Yield as before, repeat. Finally discard pending and mark inactive. Owner retains responsibility for cleanup.

No await between boundary state checks, application, event clear and selection. An update arriving during a read or callback cannot replace the in-flight task. An update arriving during wait wakes the loop even when schedule is empty. A caller must inspect snapshot to distinguish pending from applied; discarded requests are not retried. No receipt/future or revision persistence in this iteration.

## Acceptance / RED test design

| ID | Test scenario | Expected result |
|---|---|---|
| A01 | Existing constructor without catalog; both run methods | Existing tests unchanged; configuration rejected, no regression |
| A02 | Catalog wrong type, stale metadata, protocol mismatch, unsupported task | ValueError before I/O; no clock read at construction |
| A03 | Unknown ID, duplicate, invalid tuple, unsupported/unknown, wrong protocol, multibyte SSM, invalid frequency/priority/disabled combination | Atomic rejection; active snapshot, pending and wake unchanged |
| A04 | Enable/disable/frequency/priority in one valid batch | DPC semantics, one revision, stable ordering and identity |
| A05 | Empty batch and equivalent override | No revision increment; no deadline reset |
| A06 | Request during gated in-flight read; advance manual clock before completion | Old task commits first; new deadline based on application time; no lost commit |
| A07 | Priority-only update during callback; callback held by event | Active schedule remains old until callback completes; latest due time retained |
| A08 | Empty schedule or distant deadline; submit valid enable/change | Wait interrupted, new task selected without stop or busy loop |
| A09 | Second submission while pending | RuntimeError; first batch unchanged; subsequent request accepted after application |
| A10 | Stop before run, during wait/read/callback, or with pending batch | Stop wins; no post-stop request; pending discarded |
| A11 | Cancel during read, wait or publication with pending batch | CancelledError propagates; no extra record/read; pending cleared |
| A12 | Recoverable OBD NO DATA vs fatal failure with pending update | Recoverable may apply at boundary; fatal preserves original error and discards batch |
| A13 | Callback exception, unexpected executor error, application clock error | Original existing propagation contract; no partial update |
| A14 | Owner CREATED/STARTING/STOPPING/STOPPED/FAILED and RUNNING | Only active RUNNING accepts; cleanup exactly once; no lifecycle mutation by config |
| A15 | Both run methods, repeated/concurrent run, invalid callback | One-shot and existing sequence/backpressure behavior preserved |
| A16 | OBD, SSM CAN, SSM K-Line loopback integration using real clients | Exact permitted read commands; disabled parameter not read after application; sequence continuous; no writes/retry/reconnect |
| A17 | Snapshot immutability and revision vs ordinary deadline advancement | Frozen snapshot; revision only on effective applied change |

Use ManualClock and event gates for deterministic concurrency; real AsyncioCollectionWaiter for wake regression with bounded test timeout. No wall-clock sleeps as correctness assertions. Integration extends existing error-handling and scheduler acceptance fixtures; hardware tests excluded. RED must fail for missing behavior rather than import/setup mistakes; existing baseline tests remain green. GREEN minimal implementation, REFACTOR extended edge cases, integration final QA.

## Accepted design decisions

- One pending batch with rejection of concurrent submission, rather than queue or last-write-wins.
- Apply after callback and failure policy, not merely after transport read; callback backpressure delays application.
- Active-only API, optional trusted catalog for backward compatibility; no pre-start updates.
- Revision counts effective changes only; no durable audit or acknowledgement token yet.
- Existing rate bounds retained; hardware/aggregate budget deferred, not silently invented.

These decisions supersede the earlier FIFO/Future proposal. The verified
contract covers runtime requests by parameter ID. Independent authorization
of the resulting SSM2 address before transmission was implemented and accepted in
[SSM2-01](../../ROADMAP.md#ssm2-01-independent-address-validation).
