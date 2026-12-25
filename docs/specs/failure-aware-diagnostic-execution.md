# Failure-aware diagnostic execution

- Preserve execute() and its existing fail-fast contract. Add execute_record() returning DiagnosticOutcome(record, error).
- Frozen outcome accepts a TelemetrySample with no error or a TelemetryFailure with an Exception; reject other combinations with ValueError. Preserve object identity.
- Validate task and sequence before clock access or I/O. Perform exactly one read, measuring monotonic latency and UTC completion for success and diagnostic Exception alike.
- Catch Exception only around client read; classify with classify_failure and map_failure. Raw is None when no reading is available. Use str(error) if nonblank, otherwise the exception class name.
- Catch RomRaiderMappingError around map_reading only; retain reading.raw and completion timing. Other mapper errors propagate.
- Clock, validation and record construction errors are infrastructure errors. If failure handling itself raises Exception, re-raise the original diagnostic exception with the secondary exception as explicit cause. Cancellation and other BaseException propagate without creating records.
- No retry, reconnect, fallback, resource ownership or continuation decision. No changes to existing loop or clients.
