# Dynamic polling configuration (05.5.4)

DPC-01..04: immutable PollingOverride specifies parameter ID and optional enabled,
frequency and priority. None means unchanged. IDs follow registry syntax; enabled
is an exact bool, frequency follows period_ns, priority is a Priority member.
DPC-05..07: reconfigure_schedule returns a new immutable snapshot atomically;
inputs and catalog remain unchanged even on failure.
DPC-08..10: validate the entire schedule and override tuple, including duplicates,
unknown IDs, unsupported/unknown capabilities, protocol mismatch and multibyte SSM.
Existing tasks must match catalog metadata except frequency and priority.
Invalid input raises ValueError. All overrides are validated, even disabled ones.
DPC-11..12: retain existing tasks and their order; append newly enabled tasks in
catalog order. Absent tasks remain absent unless explicitly enabled. Re-enabling
an absent task starts from catalog defaults plus supplied overrides. Frequency or
priority changes to an absent task require enabled=True; disabling an absent task
is idempotent. Reject disabled overrides combined with frequency or priority.
Unchanged tasks retain identity; priority-only changes preserve due time; actual
frequency changes set due to now + new interval; newly enabled tasks are due now.
DPC-13..15: pure computation, no clock, I/O, dependencies or ECU changes.
Caller applies snapshots between requests using one monotonic clock domain.
No throughput guarantee or starvation prevention in this stage.
