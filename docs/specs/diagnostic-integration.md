# Sprint 04.7: Diagnostic subsystem acceptance

Baseline: cb78ad6, 718 Windows tests. This is a test-only acceptance stage:
existing behavior must pass without introducing artificial failures.

- INT-001: Probe with and without explicit protocol detection against both simulated protocols. Default probe sends adapter-local commands only.
- INT-002: OBD discovery and RPM, coolant, load at every timeline point.
- INT-003/004: Detect protocol, transfer exclusive driver ownership to SSM CAN/K-Line, initialize and read all four roughness addresses at every timeline point.
- INT-005/006/007: Verify synthetic identity, capability bits, ordered readings and raw SSM bodies, P0304 timeline and reset.
- INT-008: Unsupported capability and missing address handling remain covered by existing scenario tests.
- INT-009/010/011: Existing fault, allowlist, ownership and cleanup suites remain mandatory. No retries, writes or automatic fallback added.
- INT-012: OBD and SSM readings remain separate sessions for collection; no simultaneous use of an owned driver. Samples are not atomic across sessions. Telemetry scheduling, timestamps and registry are deferred to Sprint 05.

All endpoints are loopback with ephemeral ports. Virtual time is advanced manually; no vehicle or wall-clock timing assumptions. Tests verify synthetic data only. Physical ELM327 validation and manual Windows CLI shutdown remain pending.

## Final acceptance additions

- INT-008: On both simulated protocols, select roughness addresses using capability bits before issuing reads. The missing cylinder-four address is never requested. This is caller policy, not automatic SsmClient gating.
- INT-009: Inject a disconnect on the first SSM read after detection and initialization. Verify closed transport, no implicit retry, retired client and explicit recovery using a new driver and client.
- INT-010/011: Reject Mode 04 and arbitrary write commands before wire I/O; reject OBD access during exclusive SSM ownership. Verify idempotent close and rejection of reads after closure. Existing cancellation suites remain mandatory.
- INT-012: See architecture/telemetry-readiness.md for the next-stage contract. No production changes in this acceptance patch.

Final Windows target: 730 tests (724 + 6). Hardware acceptance remains separate.
