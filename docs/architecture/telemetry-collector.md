# Telemetry collector architecture

One single-use session owns one client, transport and diagnostic protocol.
Discover capabilities for that session before scheduling supported parameters.
Transport configuration stays outside `SessionConfig`. The collector issues
read-only diagnostic requests one at a time. Scheduling and elapsed time
use a monotonic clock. Records carry UTC completion timestamps.

The collection loop commits the record's sequence and advances the task's
deadline before awaiting `on_record`. The same `TelemetryRecord` object
reaches the single async consumer, whether it is a `TelemetrySample` or a
`TelemetryFailure`. The loop waits for the callback and checks the failure
policy before selecting another request. A committed record gets one
publication attempt. Consumers own completion, cooperative cancellation
and any downstream delivery guarantees. The loop has no publication timeout.
[Publication contract](../specs/telemetry-record-publication.md).

Graceful stop lets the active read and callback finish. The session owner
attempts cleanup before publishing a terminal lifecycle state and preserves
the primary error. Changes to polling configuration apply at the next safe
boundary after publication and the continuation decision. Empty schedules
wait for configuration or stop. [Session ownership](../specs/session-ownership.md) ·
[Runtime configuration](runtime-configuration.md).

Sprint 05.6.7 verified continuation and graceful stop with the consumer
paused and a second task due on OBD-II CAN, SSM2 CAN and SSM2 K-Line over
loopback TCP. Hardware compatibility and achievable polling rates remain
unverified. [Final QA report](../../TELEMETRY-PUBLICATION-FINAL-REPORT.md) ·
[SSM2-01](../../ROADMAP.md#ssm2-01-independent-address-validation).
