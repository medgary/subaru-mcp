# Fault Injection Engine


## Status

Sprint 04.6.3.3.1 — GREEN accepted, Final QA pending.

Windows GREEN QA:

- 649 tests passed.
- Ruff checks passed.
- Mypy: 27 source files, no issues.
- No broken requirements.

## Objective

Provide deterministic and reproducible network fault simulation
independently of the virtual ECU and diagnostic scenario.

## Requirements

| ID | Requirement |
|---|---|
| FLT-001 | Support configurable response delay. |
| FLT-002 | Support response fragmentation. |
| FLT-003 | Support connection disconnect. |
| FLT-004 | Support missing response. |
| FLT-005 | Support corrupted response. |
| FLT-006 | Support truncated response. |
| FLT-007 | Apply faults using one-based request indices. |
| FLT-008 | Reset must reproduce the original sequence. |
| FLT-009 | Engine instances must be independent. |
| FLT-010 | TCP resources must be released correctly. |
| FLT-011 | Reconnection must be explicit. |
| FLT-012 | Preserve read-only diagnostic restrictions. |
| FLT-013 | Preserve all existing 618 regression tests. |

## Fault model

Supported fault kinds:

- NORMAL
- DELAY
- FRAGMENTATION
- DISCONNECT
- NO_RESPONSE
- CORRUPTION
- TRUNCATION

Fault definitions are immutable.

Each scheduled request may have at most one fault.

Request indices start at 1.

Unscheduled requests return NORMAL.

Invalid schedules must raise ValueError.

## Validation

- Request index must be a positive integer.
- Boolean indices are invalid.
- Duplicate request indices are invalid.
- Delay must be finite and positive for DELAY.
- Fragment size must be a positive integer for FRAGMENTATION.
- Truncation size must be a positive integer for TRUNCATION.
- Unused fault parameters must retain their default values.

## Named profiles

### unstable_connection

| Request | Fault |
|---|---|
| 3 | DELAY, 0.1 seconds |
| 5 | NO_RESPONSE |
| 7 | CORRUPTION |
| 9 | DISCONNECT |

### slow_ecu

| Request | Fault |
|---|---|
| 1 | DELAY, 0.1 seconds |
| 2 | DELAY, 0.25 seconds |
| 3 | DELAY, 0.5 seconds |
| 4 | DELAY, 1.0 seconds |
| 5 | DELAY, 1.5 seconds |
| 6 | DELAY, 2.5 seconds |

Profiles do not repeat automatically.

Reset restores the request counter to zero.

## Architecture

DiagnosticScenario
    -> VirtualElm
    -> FaultInjectionEngine
    -> SimulatorServer
    -> Diagnostic Client

The fault engine produces fault decisions only.

It does not perform network operations, sleep,
modify ECU memory or execute diagnostic commands.

## Scope

## Status

Sprint 04.6.3.3.1 — Completed.

Windows Final QA:

- 673 tests passed in 5.51s.
- 618 existing regression tests preserved.
- 31 functional tests added.
- 24 additional QA tests added.
- Ruff format: 71 files unchanged.
- Ruff check: all checks passed.
- Mypy: 27 source files, no issues.
- No broken requirements.
- No new runtime dependencies.

TCP fault execution remains pending.

Sprint 04.6.3.3.2:

- TCP fault execution.
- Timeout and cancellation handling.
- Connection cleanup.
- Explicit reconnection.
- End-to-end integration tests.

## Acceptance criteria

- Existing 618 tests remain passing.
- New RED tests fail with NotImplementedError.
- No additional runtime dependencies.
- Ruff and Mypy checks pass.
- Read-only architecture remains unchanged.

## Limitations

Fault profiles are synthetic.

They do not represent measured timing or failure
characteristics of a physical ELM327 adapter.

Physical hardware validation remains pending.

## Implementation decisions

- Fault schedules use a dictionary indexed by request number.
- Schedule ordering does not affect execution.
- Unscheduled requests return an immutable NORMAL fault.
- Explicit NORMAL entries are permitted.
- Validation is performed during engine construction.
- Invalid schedule entries raise ValueError consistently.
- Local TRY004 suppressions preserve the validation contract.
- Boolean numeric parameters are rejected.
- Named profiles are immutable and finite.
- Reset changes only the engine request counter.
- No automatic profile repetition.
- No network I/O or real-time sleeping in the fault engine.

## Final QA coverage

- Immutable fault definitions.
- Immutable named profiles.
- Unsorted schedules.
- Large request indices.
- Consecutive faults.
- Reset and instance isolation.
- Deterministic profile replay.
- Numeric boundary validation.
- Invalid object and parameter types.

TCP fault execution remains deferred to Sprint 04.6.3.3.2.
