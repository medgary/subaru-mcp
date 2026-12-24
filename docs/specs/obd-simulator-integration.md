# OBD-II simulator integration

- OBD-SIM-001: 0100 advertises configured scalar PIDs in 01–1F, MSB first.
- OBD-SIM-002: PID 20 continuation is set exactly when a configured scalar PID in 21–3F exists.
- OBD-SIM-003/004: 0120 returns 41 20 and a four-byte bitmap for the second group, MSB first.
- OBD-SIM-005: PID 33 remains a scalar read, independent of bitmap requests.
- OBD-SIM-006: 0120 returns NO DATA when no second-group scalar is configured.
- OBD-SIM-007: set_obd_payloads replaces the configuration; both bitmaps reflect it immediately.
- OBD-SIM-008: legacy discover returns only the first bitmap's advertised PIDs, including continuation when set.
- OBD-SIM-009/010: discover_evidence and resolve_obd work through localhost TCP in CAN and K-Line simulator modes.
- OBD-SIM-011: no third group or scalar reads of bitmap PIDs; no new driver commands.
- OBD-SIM-012/013: preserve existing SSM and scenario behavior, no dependencies.

Only existing registered scalar PIDs are accepted as configuration. Empty configuration is valid. Formatting follows existing echo, spaces and linefeed settings. A missing second response after advertised continuation is UNKNOWN; a received zero bitmap is negative evidence. These exceptional responses require a scripted peer or fault fixture, not an inconsistent normal simulator configuration. Evidence is session-local and assumes a single responder. Hardware compatibility is outside this acceptance.

## Final QA

Boundary coverage is restricted to registered scalar PIDs (04, 10, 11, 33);
bitmap service PIDs 00, 20 and 40 are rejected as configuration. Failed
replacement preserves the previous configuration. Independent adapters retain
independent snapshots. Scripted TCP peers distinguish missing second evidence
from an explicit zero bitmap in both simulator protocol modes. Rediscovery
observes configuration changes without caching; no 0140 request is issued.
The legacy isolation test must expect continuation when PID 33 is configured.
