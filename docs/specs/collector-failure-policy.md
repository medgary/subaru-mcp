# Collector failure classification and policy

Sprint 05.6.5.1. Pure synchronous functions in `collector/failure.py`.

`classify_failure(error: Exception) -> FailureKind` classifies the outer exception by type, including subclasses. TransportTimeout and built-in TimeoutError map to TIMEOUT; TransportDisconnected to DISCONNECTED; other TransportError to TRANSPORT_ERROR. ElmResponseError with exact message `NO DATA` maps to NO_DATA; all other ElmError and SsmClientError map to PROTOCOL_ERROR. SsmCodecError maps to DECODE_ERROR; RomRaiderMappingError maps to CONVERSION_ERROR. Other Exception instances map to UNKNOWN_ERROR. No cause-chain traversal or generic message matching. Invalid inputs, including cancellation and other BaseException instances outside Exception, raise ValueError; callers must propagate cancellation without invoking this classifier.

`can_continue(kind: FailureKind, *, protocol: Protocol, session_valid: bool) -> bool` returns true only for NO_DATA with OBD and explicitly valid session. All inputs are validated (enum members and exact bool), invalid inputs raise ValueError. The caller must establish session validity; this function does not inspect the transport. SSM read failures close the session even for NO DATA. The ELM driver preserves a framed adapter error, but OBD NO DATA alone does not establish session validity.

No I/O, retries, reconnect, fallback, exception mutation, lifecycle transitions, or new dependencies. Generic ValueError cannot reliably distinguish decode, conversion and programming errors; phase-aware handling is deferred to 05.6.5.2. Existing execution and loop APIs are unchanged.
