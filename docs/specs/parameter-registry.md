# Parameter Registry Model (Sprint 05.1)

Baseline: 0761258; 730 passing tests on Windows. This stage defines metadata only.

## Contract

- REG-001: frozen ParameterDefinition and Capability metadata; Protocol and Priority enums.
- REG-002: IDs match `[a-z][a-z0-9_]*`; name, unit and source are nonblank strings; description is a string (may be empty).
- REG-003: exact enum members; address and byte_length are exact integers, not bool. SSM addresses 0..0xFFFFFF, length 1..84, contiguous range must fit 24 bits. This is metadata, not permission to issue multi-byte reads.
- REG-004: OBD entries use existing scalar PID_LENGTHS (exclude PID 00); exact payload length; conversion `obd_pid`; capability must be None (support discovered by PID bitmap later). PID 33 support remains unknown with current discovery.
- REG-005: SSM conversion `identity` only in this stage; capability required, RomRaider byte index 8..253 inclusive (246 capability bytes), bit 0..7, exact integers. Capability is a passive value object; validation occurs in ParameterDefinition. No claim of actual ECU support.
- REG-006: target_hz finite positive int or float, not bool. Priority is metadata, not a scheduler guarantee.
- REG-007: invalid definitions raise ValueError. No expression execution, eval, network, file I/O or dependencies.
- REG-008: registry snapshots an iterable of validated definitions, rejects duplicate IDs and invalid entries with ValueError; preserves insertion order; immutable tuple results; get returns the original definition or raises KeyError. Aliases with different IDs may share addresses. for_protocol requires an enum member, otherwise ValueError.
- REG-009: no built-in definitions, importer, decoding execution, capability resolution, or collector in this stage. Future stages may extend conversion vocabulary with explicit validation. Existing diagnostic safety boundaries remain unchanged.

Roughness metadata in tests is a candidate based on reference analysis, not a verified vehicle definition. Desired rates are not hardware guarantees.

## Final QA additions

Boundary tests cover contiguous SSM ranges, capability indices and bits, every
scalar PID in PID_LENGTHS, finite frequencies and overflow, invalid metadata,
frozen capability objects, iterable snapshots, duplicate IDs and invalid entries.
The registry accepts metadata only: even a valid frequency or multi-byte range
is not a guarantee of scheduling feasibility or ECU support. PID 33 remains
unresolved by first-page discovery. ValueError is retained for invalid enum
metadata as required by REG-007 (local Ruff TRY004 suppression).

## Sprint 05.2.3 extension

REG-005 now also permits `percent_u8`, `temperature_offset_40` and
`signed_percent_u8` for byte_length 1 only. Existing identity and OBD behavior
is unchanged. Arithmetic execution is isolated in mapping.convert_u8.
