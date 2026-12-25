# Telemetry collector architecture

One single-use session owns one client and transport and one diagnostic protocol. Discover fresh capabilities before scheduling supported parameters. No automatic reconnect, fallback or ECU writes. Transport configuration stays outside SessionConfig.

The collector will coordinate existing scheduler, clock, diagnostic client and telemetry mapper. One request at a time; monotonic scheduling and timing, UTC completion timestamps for records. Apply polling overrides atomically between requests. Empty schedules wait for configuration or stop. No automatic rate changes.

Lifecycle states: CREATED, STARTING, RUNNING, STOPPING, STOPPED, FAILED. Terminal states are not reusable. Cleanup is attempted before terminal publication; preserve primary errors. Exact transitions, stop-before-start behavior, cancellation and ownership transfer are deferred to 05.6.2 and 05.6.5.

Record publication is separate from persistence, triggers and MCP. Backpressure and publication failures require explicit contracts in 05.6.7. No physical rate or latency guarantees. Hardware compatibility remains unverified.

05.6.1 implements only immutable configuration and snapshot values; later stages implement lifecycle, execution, loop, errors, runtime configuration, publication and acceptance.
