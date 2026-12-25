# Collector readiness (Sprint 05.6)

The scheduler is a pure, immutable planning layer. The acceptance harness is not a production collector. The following is the proposed collector contract, to be specified and tested in Sprint 05.6.

## Session lifecycle

- One session owns one diagnostic client, transport and protocol. Discover capabilities on that session before building its schedule; do not reuse evidence across reconnects. No simultaneous mixed OBD/SSM polling or automatic protocol fallback.
- Build only supported tasks. Use one monotonic clock domain for scheduling and request timing. Empty schedules wait for configuration or stop, without busy spinning.
- Select one due task, start timing, await one read, finish timing, map the result and advance the selected deadline from its prior due time. Skip missed periods. Never issue concurrent reads on the same adapter.
- Assign monotonically increasing sequence numbers within a session to emitted records, including failures. UTC timestamps are completion timestamps; UTC correction does not change deadlines. Raw data is client evidence, not necessarily wire bytes.
- Apply configuration atomically between requests. Invalid changes leave the active schedule intact. Wake an idle collector on configuration or stop. No ECU writes or automatic frequency changes.

## Failures and cancellation

Classify known diagnostic exceptions at the collector boundary. Missing data is not zero; do not fabricate raw evidence. A recoverable framed failure may advance its deadline and continue if the session remains valid. A disconnected or invalidated session must stop polling and close resources; do not silently reconnect. Cancellation propagates and cleanup must preserve the primary error. Exact lifecycle states, cancellation/record publication ordering, and error taxonomy integration require Sprint 05.6 SDD.

## Output and limits

Publish immutable TelemetryRecord objects to a future consumer interface. Ring buffer, triggers and SQLite are separate later stages; define backpressure and publication failure behavior before implementing them. Aging is a selection policy, not a latency or throughput guarantee. Virtual durations and synthetic ECU values do not establish hardware performance. Hardware compatibility, real ECU identity, actual rates and mixed-protocol strategy remain open.

## Acceptance evidence

The scheduler acceptance tests exercise real clients over loopback TCP with manual clock durations. Extended tests cover disabling and enabling tasks, priority changes, rejected configuration, repeatability, overload and recovery, empty schedules, independent CAN/K-Line simulator sessions and timing consistency. They do not implement asynchronous collector lifecycle or actual hardware timing.
