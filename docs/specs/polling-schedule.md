# Polling schedule model (05.5.1)

Baseline: ce69ce7. Pure synchronous model; no I/O, clock access or dependencies.

- SCH-001: period_ns accepts exact int/float, finite positive frequency at most 1 GHz. Return ceiling of 1e9 / frequency using exact integer ratio arithmetic, avoiding early polling. Reject invalid inputs with ValueError.
- SCH-002: PollingTask is frozen, holds original ResolvedParameter with SUPPORTED status, exact positive integer interval matching period_ns(definition.target_hz), exact nonnegative integer next_due_ns. Reject invalid inputs with ValueError.
- SCH-003: build_schedule accepts a ResolvedParameterCatalog, explicit Protocol enum and exact nonnegative integer start_ns. Validate even empty catalogs. Return immutable tuple in catalog order, only supported entries of selected protocol. First due time equals start_ns for every task. No duplicate IDs (catalog invariant).
- SCH-004: Reject selected supported multibyte SSM definitions with ValueError rather than silently schedule an unreadable parameter. Unsupported/unknown entries are excluded first.
- SCH-005: No sorting by priority, deadline advancement, dynamic configuration, backlog, or transport ownership here. Priority remains in definition. One protocol per schedule; target rate is not guaranteed throughput. Caller supplies monotonic time and fresh session evidence.

RED tests specify behavior before implementation. Frequency ceiling and immediate first due are explicit design choices; overload policy is deferred.

Final QA: exact rational ceiling for fractional and subnormal frequencies, large monotonic timestamps, repeatable snapshots, excluded multibyte entries, and atomic catalog preservation. Direct PollingTask construction validates metadata; build_schedule additionally enforces single-byte SSM eligibility. No production changes.
