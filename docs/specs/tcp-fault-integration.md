# TCP Fault Integration

Sprint 04.6.3.3.2 — GREEN accepted; Final QA pending

Baseline: af27fd7, 673 passing tests on Windows.

## Contract

SimulatorServer(adapter, *, port=0, faults=None) accepts an optional
FaultInjectionEngine. Without it, existing behavior is unchanged.
Each complete ASCII CR-terminated command accepted from the active client
is logged and consumes exactly one fault decision, including AT commands
and rejected diagnostic commands. Partial/non-ASCII commands and rejected
connections do not consume decisions. Adapter exchange runs once before
fault execution; faults affect the response, not ECU memory or permissions.
The counter persists across connections and server restarts; only explicit
engine reset rewinds it. Reset is intended for idle servers.

| Kind | Execution |
|---|---|
| NORMAL | Send unchanged response |
| DELAY | Await asyncio.sleep(delay), then send unchanged response |
| FRAGMENTATION | Write chunks of at most size bytes, drain each, yield between chunks |
| DISCONNECT | Close active connection without sending response |
| NO_RESPONSE | Send nothing, keep connection open |
| CORRUPTION | Replace first response byte with 0xFF, preserve remaining bytes and prompt |
| TRUNCATION | Send at most size leading bytes, always omit final prompt |

TCP may coalesce writes; packet boundaries are not guaranteed. Missing and
truncated responses require client timeout and explicit reconnection.
No automatic retries, reconnects or profile repetition. Loopback only.
Shutdown must close accepted connections and cancel pending delay tasks,
including accept/close races; repeated close is safe. No new dependencies.
No changes to ECU write restrictions. Synthetic faults, not hardware measurements.

## RED

New tests exercise the public constructor and wire behavior. Before GREEN,
the existing constructor rejects faults with TypeError. Existing tests must
remain passing. No production source changes in this patch.

## Final QA

Windows GREEN: 683 passed; Ruff, mypy and pip checks passed.
Additional integration tests cover driver timeout and disconnect cleanup,
corrupted responses, explicit reconnection, counter persistence on restart,
rejected driver commands, invalid input, competing clients and immediate
shutdown after connection. No production changes in this patch.
Reset remains an explicit engine operation intended for idle servers.
A delayed response can occupy the active client slot until the delay ends
or the server is stopped. Physical adapter behavior remains unverified.
