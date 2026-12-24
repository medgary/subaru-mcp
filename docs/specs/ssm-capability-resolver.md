# SSM Capability Resolver

Baseline: f4d184c. Pure resolution of existing ECU evidence; no I/O.

- SSM-CAP-001/002: `resolve_ssm(definition, identity)` accepts a validated SSM ParameterDefinition and EcuIdentity or None.
- SSM-CAP-003: RomRaider byte index maps to capabilities index by subtracting 8.
- SSM-CAP-004/005: a present set bit is SUPPORTED; a present clear bit is UNSUPPORTED.
- SSM-CAP-006/007: missing byte or missing identity is UNKNOWN, never UNSUPPORTED.
- SSM-CAP-008: wrong definition type, OBD definition, wrong identity type or non-bytes capabilities raise ValueError. Identity IDs are opaque and are not interpreted here.
- SSM-CAP-009/010: retain the original definition object and provide a nonblank reason distinguishing missing identity, missing byte, set and clear bits. Exact wording is not contractual.
- SSM-CAP-011/012: no mutation, network, ECU requests, dependencies or session changes. Caller must supply identity from the relevant session.

Capability evidence is not proof of successful physical reads. Existing SsmClient.supports() behavior must remain unchanged. Review shared bit extraction during GREEN; no transport changes in RED.

## Final QA

Exhaustive coverage checks 256 byte values for each of eight bit positions.
Boundary tests distinguish missing bytes from present zero bytes. Registry
resolution preserves definition identity and does not cache evidence across
sessions. CAN and K-Line client consistency tests preserve the existing
exception contract for unavailable bytes. Synthetic P0304 and unsupported
parameter scenarios verify stable capability evidence across time.

Keep the existing client and resolver independent: the small duplicated
index/mask calculation is intentional for now. No production changes are
required for this QA patch. Physical ECU compatibility remains unverified.
