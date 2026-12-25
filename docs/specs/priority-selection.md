# Priority selection (05.5.2)

Baseline: 1585 passing tests. Pure synchronous selection, no I/O or clock access.

- SEL-001: select_next accepts an immutable tuple of PollingTask and an exact nonnegative integer now_ns. Validate every entry even when no task is due. Invalid inputs raise ValueError.
- SEL-002: Reject duplicate parameter IDs and mixed protocols, including future tasks. Reject multibyte SSM tasks even if constructed directly.
- SEL-003: Only tasks with next_due_ns <= now_ns are eligible. Return None if none are eligible, including empty schedules.
- SEL-004: Rank eligible tasks CRITICAL, HIGH, NORMAL, LOW, then ascending next_due_ns, then original tuple position. Return the original task object.
- SEL-005: No mutation, deadline advancement, reservation, I/O, or implicit clock reads. Repeated calls with identical inputs return the same task. Caller must advance deadlines separately (05.5.3).
- SEL-006: Strict priority may starve lower priorities under overload; fairness is deferred to 05.5.5. No throughput guarantees.

Validation is deliberately fail-closed for manually assembled schedules. RED uses an explicit NotImplementedError stub.
