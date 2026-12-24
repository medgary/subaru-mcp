# Sprint 05.4.5 — Telemetry integration acceptance

Baseline: 21e0e36 (1521 Windows tests). Acceptance of existing implementation; no artificial RED failures.

- TEL-INT-001: CAN and K-Line SSM sessions resolve the synthetic P70 definition from XML and poll supported parameters only.
- TEL-INT-002: healthy and P0304 timelines preserve roughness values, including zero, raw evidence and GOOD quality.
- TEL-INT-003: unsupported P70 produces no read request; missing OBD evidence does not authorize polling.
- TEL-INT-004: independent OBD sessions discover RPM and map decoded values without reconversion.
- TEL-INT-005: request completion UTC, monotonic timestamp and latency are preserved. ManualClock advances are synthetic, not measured network latency.
- TEL-INT-006: injected timeout, disconnect and corruption propagate as diagnostic exceptions; the test caller explicitly maps them to failure kinds, with no fabricated raw evidence or retry.
- TEL-INT-007: all sessions close in cleanup. No ECU writes or hardware access.

Fault acceptance currently exercises OBD on the simulated CAN adapter. Further failure and timing coverage belongs to final QA. No production collector or automatic exception classifier is introduced. Mixed protocol polling is not implied. Hardware validation remains pending.

## Final QA

- TEL-INT-008: timeout, disconnect and corruption acceptance runs on both simulated adapter protocols.
- TEL-INT-009: zero RPM, NO DATA and recovered RPM form GOOD/MISSING/GOOD records in order, without automatic retries. The caller explicitly requests each reading.
- TEL-INT-010: UTC correction backwards does not change monotonic ordering or request latency. Raw evidence is preserved when available.

Each parametrized test creates its own adapter, TCP connection and clock. These tests do not establish hardware throughput or automatic recovery policy.
