# Collector session model (05.6.1)

Pure immutable value objects; no I/O, clock access, state transitions or dependencies.
SessionState is a StrEnum: created, starting, running, stopping, stopped, failed.
SessionConfig contains session_id, Protocol and AgingPolicy (default existing policy).
SessionSnapshot contains session_id, Protocol, SessionState, started_at, finished_at and failure_reason.
IDs are nonblank strings, preserved verbatim. Enum and policy instances are required; invalid inputs raise ValueError.
Timestamps must be aware datetime values with zero UTC offset, preserved verbatim.

| State | started_at | finished_at | failure_reason |
| --- | --- | --- | --- |
| CREATED | absent | absent | absent |
| STARTING | required | absent | absent |
| RUNNING | required | absent | absent |
| STOPPING | required | absent | absent |
| STOPPED | required | required | absent |
| FAILED | required | required | nonblank string |

Started means start attempt; finished means lifecycle completion after cleanup attempt. UTC may move backwards; do not compare timestamps for ordering. Stopping before start is deferred to lifecycle SDD; no terminal snapshot without a start attempt in this model. Failure reason is preserved verbatim. Frozen dataclass equality and hashing are expected. Session ID uniqueness and transition enforcement belong to lifecycle owner, not these values.
