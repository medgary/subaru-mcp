# Diagnostic Reading Execution (05.6.3)

`DiagnosticReadingExecutor(config, clock, *, obd_client=None, ssm_client=None)`
requires a SessionConfig, a structural Clock with callable utc_now and
monotonic_ns, and exactly one client of the matching concrete client type
(subclasses allowed). Invalid dependencies raise ValueError. Construction
performs no I/O or clock reads.

`await execute(task, *, sequence)` returns a TelemetrySample. Validate the
PollingTask, SUPPORTED status, matching protocol, single-byte SSM length,
and exact nonnegative integer sequence before reading clocks or clients.
Invalid input raises ValueError. Deadline selection and sequence allocation
belong to the caller; execution does not check whether the task is due.

Call start_request, await exactly one client read (OBD read or SSM
read_address), call finish_request, then map_reading with the definition,
session ID and sequence. Preserve decoded values, units and raw evidence
through the existing mapper. Latency covers the client await; UTC is host
completion time. No additional conversion of OBD values.

Propagate client, clock, mapping and cancellation exceptions unchanged.
Do not call finish_request after a failed client await in this stage.
Failure timing and TelemetryFailure policy are deferred to 05.6.5.
No retries, fallback, initialization, closing, schedule mutation, publication,
or ECU writes. The caller owns client readiness, resource lifetime and
serialization; concurrent execute calls are outside this contract.
