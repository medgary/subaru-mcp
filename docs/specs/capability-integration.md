# Capability integration acceptance (05.3.5)

Baseline: b347872 (1239 Windows passing tests). Acceptance tests exercise existing production APIs; no artificial RED failures are required.

| ID | Acceptance contract |
|---|---|
| CAP-INT-001/002 | Obtain SSM identity over real TCP simulator using CAN and K-Line. |
| CAP-INT-003 | Discover OBD evidence with 0100 and conditional 0120. |
| CAP-INT-004/005 | Parse synthetic RomRaider P70 XML, map it and combine with RPM and barometric pressure definitions. |
| CAP-INT-006/007 | Distinguish clear capability bits from absent identity or second bitmap. |
| CAP-INT-008 | Use fresh adapter, driver and TCP connection for each protocol; earlier snapshots remain unchanged. |
| CAP-INT-009 | At synthetic time 70 s, P0304 scenario yields roughness 17. |
| CAP-INT-010/012 | Read only supported entries of the active protocol; verify command log excludes unsupported/unknown reads. |
| CAP-INT-011 | Preserve original definition objects, priority and target frequency. |
| CAP-INT-013/014 | No production changes or dependencies; run complete regression on Windows. |

## Scope

Six mixed-catalog cases (three scenarios times two transports) and two partial-evidence cases. OBD payloads are explicit synthetic fixtures, not simultaneous samples of the SSM scenario. The caller combines evidence from separate sessions and is responsible for provenance and freshness. A supported bit is not a guarantee of successful reads or target frequency. No automatic polling implementation, protocol switching, ECU writes or hardware validation is introduced. Original RomRaider XML is not distributed.

## Acceptance

Run `python -m pytest tests/integration/test_capability_acceptance.py -q` (8 cases), then full regression (expected 1247 passing tests), Ruff, mypy and dependency checks. Additional session isolation and negative-evidence cases are reserved for final QA.

## Final QA

Seven additional cases: sequential positive, negative and missing second OBD
bitmap sessions on both protocols; absent continuation on both protocols;
SSM supported/unsupported/supported sessions on both protocols; no evidence.
Verify old snapshots, priorities, frequencies and actual command logs. Only
supported entries of the active protocol are read. Run both acceptance files
(15 cases total), then the full Windows regression (expected 1254 tests).
