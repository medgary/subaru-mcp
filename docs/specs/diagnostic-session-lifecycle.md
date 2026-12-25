# Diagnostic Session Lifecycle (05.6.2)

`SessionLifecycle(config: SessionConfig, clock: Clock)` starts in CREATED without reading the clock. Invalid config raises ValueError. Clock is a structural dependency exposing callable utc_now and monotonic_ns; missing methods raise ValueError. No clock calls during construction.

| Method | Allowed source | Destination |
| --- | --- | --- |
| begin_start | CREATED | STARTING |
| mark_running | STARTING | RUNNING |
| begin_stop | STARTING, RUNNING | STOPPING |
| mark_stopped | STOPPING | STOPPED |
| fail(reason) | STARTING, RUNNING, STOPPING | FAILED |

All other transitions raise SessionLifecycleError (RuntimeError). State validation precedes reason validation and clock access. Failure reason must be a nonblank string, preserved verbatim; invalid reason raises ValueError. No restart, repeated stop or stop before start.

Each successful transition returns a new immutable SessionSnapshot. snapshot() returns the current snapshot without clock access. begin_start reads UTC once for started_at; mark_stopped and fail read UTC once for finished_at. Other transitions preserve timestamps without reading clocks. Backward UTC correction is permitted. Invalid clock values or exceptions propagate without changing the current snapshot. No monotonic reads are needed here.

The caller serializes access and performs cleanup before terminal transitions. This manager owns no transport, tasks or diagnostic I/O. No new dependencies.
