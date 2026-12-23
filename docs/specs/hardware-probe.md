# Sprint 03 — Hardware Probe

## Scope

Stage A: adapter-local CLI only. Explicit host, port, timeout and JSON output path.
Use existing TcpTransport and ElmDriver. No new dependencies. No vehicle needed for RED/GREEN.

## Contract

- `probe(transport, timeout=2.0)` connects, runs ATI, ATE0, ATL0, ATS0 in order, and closes in finally (including failed connect and cancellation).
- Stop on first failure; report status `error` and a diagnostic error string. Cancellation propagates.
- Success report: status `ok`, adapter identification, steps with command, parsed response and elapsed_ms (monotonic clock), ecu_protocol null. Failure report preserves completed steps.
- CLI validates host, port 1..65535 and finite positive timeout before network access. Exit 0 on success, 1 on operational failure, 2 on invalid arguments. JSON output uses UTF-8; do not silently overwrite an existing report.
- Only the existing four allowed commands; no raw endpoint, no ECU writes or DTC clearing.
- Stage B: separately specify and test read-only ECU protocol detection. ATI identifies adapter only, not ECU protocol. Do not claim ECU connectivity from Stage A.
- Raw byte capture is not implemented in Stage A; report contains parsed responses only.

## Acceptance

RED: five new tests fail with NotImplementedError; prior 54 pass.
GREEN: all tests pass. Add CLI output, cancellation, invalid timeout, and loopback tests before hardware QA.
Hardware QA remains pending until actual adapter and ECU are available. Vehicle stationary; no load testing.

## Report publication and CLI QA

Install the project with `python -m pip install -e .` before running the CLI
or subprocess tests. The output parent directory must already exist and
support hard links (e.g. NTFS). Reports are staged in a temporary directory
on the same filesystem, flushed and published with an exclusive hard link.
An existing destination is never replaced. Unsupported filesystems fail
closed; abrupt process termination may leave temporary staging files, but
not a partially published report. This is not a power-loss durability guarantee.

## Stage B — explicit ECU detection

`--detect-protocol` enables the read-only sequence described in ecu-protocol.md.
`--protocol-timeout` defaults to 30 seconds for the entire detection phase.
Without opt-in, only the four adapter-local commands are sent. The report's
`ecu_protocol` contains the detector result on success, otherwise null.
