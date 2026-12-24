# OBD Capability Evidence — Sprint 05.3.3.1

Baseline: 03fe2d1. This stage introduces a pure immutable evidence model in `subaru_mcp.obd.evidence`.

| ID | Requirement |
|---|---|
| OBD-EV-001 | Frozen `ObdCapabilityEvidence(first: bytes | None = None, second: bytes | None = None)`. |
| OBD-EV-002 | Each present bitmap is exactly four immutable bytes, excluding response mode and PID. Invalid values raise ValueError. |
| OBD-EV-003 | None means no evidence; four zero bytes are valid negative evidence, not missing evidence. |
| OBD-EV-004 | Second bitmap requires a present first bitmap with its least significant bit set (PID 0x20). Contradictions raise ValueError. |
| OBD-EV-005 | Preserve bytes, value equality and hashing; no I/O, dependencies or mutable state. |
| OBD-EV-006 | Evidence belongs to one discovery session and one responder. The caller must ensure provenance; the model cannot verify ECU identity. |

## Interpretation for later resolver

First bitmap covers PID 0x01–0x20; second covers 0x21–0x40. MSB corresponds to the first PID of each range. Missing first bitmap means UNKNOWN. A clear continuation bit in a valid first bitmap means the second range is UNSUPPORTED under the single-responder assumption. A set continuation bit with missing second bitmap means UNKNOWN for the second range. A present second bitmap supplies positive or negative evidence. PID 0x40 continuation is retained but no third bitmap is collected in this sprint.

## Scope

No changes to ObdClient.discover(), ElmDriver, VirtualElm or registry. No resolver or network calls yet. No arbitrary commands, ECU writes or automatic polling. Future discovery must not merge multiple responders or silently treat failed requests as zero bitmaps. Existing discover() compatibility is required in the next stage.

## Final QA

The additional acceptance suite checks all 256 final-byte values for two first-bitmap prefixes (512 combinations), strict rejection of bytes subclasses and memoryview, byte preservation, distinct missing and zero evidence, immutability, validated dataclass replacement, dictionary keys and independent evidence instances. No production changes are needed. The model retains the PID 0x40 continuation bit without requesting a third bitmap. Evidence equality is by value, not ECU identity; never use equality alone to establish responder or session provenance. Discovery must enforce that provenance separately, or explicitly document its single-responder assumption when headers are unavailable.
