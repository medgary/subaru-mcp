# Capability resolution — Sprint 05.3

Baseline: cafbc99; 929 passing Windows tests.

## 05.3.1 model acceptance

- CAP-001: CapabilityStatus is a StrEnum with exactly SUPPORTED, UNSUPPORTED,
  UNKNOWN and lowercase string values.
- CAP-002: ResolvedParameter is a frozen dataclass with definition
  (ParameterDefinition), status (CapabilityStatus), reason (str).
  Preserve the original definition, enum and reason without normalization.
- CAP-003: Reject invalid definition objects, non-enum statuses (including
  strings equal to enum values), and non-string or whitespace-only reasons
  with ValueError. Both SSM and OBD definitions are valid.
- CAP-004: Value equality and hashing follow frozen dataclass semantics.
  No mutation of registry metadata, network/file I/O or new dependencies.
- CAP-005: This model records evidence supplied by a caller; it does not
  establish support, authorize requests, or perform discovery.

## Subsequent stages (design direction, not implemented here)

- 05.3.2: SSM resolver maps RomRaider index 8 to capability offset 0.
  Present set/clear bits yield supported/unsupported; absent bytes yield unknown.
- 05.3.3: OBD resolver distinguishes observed bitmap pages from missing pages.
  PID 0x33 needs page 0x20 unless other reliable evidence establishes support
  or absence. Extend discovery only with explicitly allowlisted read requests.
- 05.3.4: Resolved catalog preserves registry order and exposes supported-only
  selection for automatic polling. Unknown is never silently treated as unsupported.
- 05.3.5: Integrate with CAN, K-Line and OBD simulators; evidence is session-specific.
  No automatic protocol switching or ECU writes. Hardware QA remains pending.

RED intentionally leaves validation unimplemented. GREEN must satisfy the
model tests without changing existing registry contracts.

## 05.3.1 final QA

- Nested registry definitions and capability metadata remain frozen under ordinary assignment.
- Independent resolutions may share a definition without changing each other or the registry.
- Status and reason participate in value equality; Unicode whitespace-only reasons are rejected.
- Standard dataclasses.asdict and JSON serialization produce detached snapshots for SSM and OBD.
  This is not a versioned serialization API or a guarantee of ECU support.
