# Sprint 02 — ELM327 driver (RED)

Scope: adapter-local commands only, no ECU requests. The caller owns an already
connected transport. One driver per transport; serialize whole exchanges.

- Exact allowlist for this iteration: ATI, ATE0, ATL0, ATS0. Reject everything
  else before writing, including empty input and embedded control characters.
- Append CR; collect bytes until prompt (>), with a total exchange deadline
  and bounded response size (including prompt). Defaults: 2 s and 4096 bytes.
- Decode strict ASCII, split CR/LF, strip blank lines and exact command echo.
  Return remaining lines as a tuple. Preserve internal spaces.
- Recognize ?, NO DATA, STOPPED, UNABLE TO CONNECT as ElmResponseError.
- Empty payload, non-ASCII, or trailing non-whitespace after prompt are protocol
  errors. Close on protocol error, timeout, cancellation or transport failure;
  never retry automatically. TimeoutError is the total deadline exception.
- No automatic initialization or reset in this increment. Later tests must
  cover SEARCHING, cancellation, deadline across fragments, initialization,
  configuration validation and a real local TCP simulator before acceptance.

RED uses a scripted in-memory transport, not a physical adapter. No hardware
access is required. Existing TCP tests must remain green.

## Acceptance results

- Status: PASSED
- Platform: Windows
- Python: 3.13.2
- pytest: 9.2.0
- pytest-asyncio: 1.5.0
- Total tests: 54 passed
- TCP unit tests: 21 passed
- ELM unit tests: 17 passed
- ELM TCP integration tests: 16 passed
- Test execution time: 0.82 seconds
- Ruff: all checks passed
- mypy: no issues found in 7 source files

### Known limitations

- Physical ELM327 compatibility has not yet been verified.
- Only explicitly allowed AT commands are supported.
- No automatic command retries.
- No automatic reconnection.
- Initialization is performed through sequential command calls.
- The simulator is part of the integration test suite.
- OBD-II and SSM2 communication are not implemented yet.
