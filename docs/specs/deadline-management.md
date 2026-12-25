# Deadline & Frequency Management (05.5.3)

Baseline: 0c04e7a. Pure synchronous functions in scheduler/deadline.py.

## Contract

- DFM-01: All times are exact nonnegative integers in monotonic nanoseconds; bool is invalid. No system clock access.
- DFM-02: `advance_deadline(task, *, completed_ns)` accepts a valid PollingTask with a supported single-byte SSM or scalar OBD definition. Completion must be at or after its current due time.
- DFM-03: Return a new PollingTask retaining the original parameter and interval. For due D, interval P and completion C, next due is `D + ((C - D) // P + 1) * P`.
- DFM-04: Skip every slot at or before completion, including an exact boundary. No catch-up queue. Integer arithmetic, constant number of arithmetic operations, no per-period loop.
- DFM-05: `next_wakeup_ns(tasks, *, now_ns)` accepts the same schedule contract as select_next: exact tuple, valid tasks, unique IDs, one protocol, no multibyte SSM. Validate all entries even if one is already due. Empty schedule returns None; otherwise return `max(now_ns, min(task.next_due_ns for task in tasks))`. This is an absolute timestamp, not a duration.
- DFM-06: Invalid input raises ValueError. No mutation, I/O, dependencies, sleeps, retries or automatic dispatch.

## Boundaries

Completion exactly on a slot skips that slot. Completion before due is invalid. Caller supplies completion after an attempted poll, including a failed attempt if continuing the session. This module does not classify failures, reserve tasks, replace tasks in the schedule, guarantee throughput, or prevent starvation. Clock-domain consistency is caller responsibility. Fixed-rate phase is retained across repeated advances; frequency changes are deferred to 05.5.4.
