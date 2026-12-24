# RomRaider mapping specification (05.2.3)

MAP-001: explicit selection by original ID and conversion unit; missing or ambiguous selection is an error. Initial allowlist P1/P2/P3/P4/P63/P64/P69/P70. Lowercase stable registry IDs p1 etc.; source includes member, SHA-256 and original ID.
MAP-002: only one address element, length 1, no bit field, unsigned byte semantics, no replacements, no unsupported endian or target. Accept target 1 or absent in historical definitions for these verified candidates only. Capability required. No derived, multi-byte or ECU-specific mapping.
MAP-003: exact expression/unit catalog from conversion research; reject unknown combinations. Extend registry validation deliberately in RED/GREEN; existing identity and obd_pid behavior preserved. Arithmetic conversion accepts exact integer 0..255, rejects bool and out-of-range values. No arbitrary expression execution.
MAP-004: polling policy separate from source. P70 critical 10 Hz; P63/P64/P69 high 5 Hz; P1 high 5 Hz; P2 low 1 Hz; P3/P4 normal 2 Hz. These are proposed targets, not throughput guarantees.
MAP-005: immutable ParameterDefinition output, deterministic order, duplicate IDs rejected by registry. No implicit OBD fallback, ECU access or capability assertion. Capability resolution in 05.3.
MAP-006: test all 256 byte values for each conversion, boundary and invalid metadata, selection and provenance, unchanged registry regression. Integration 05.2.4 uses local original files optionally and synthetic fixtures in Git. Hardware QA deferred.

## Final QA

Malformed selection tuples and malformed address/conversion records are rejected
with RomRaiderMappingError. Source IDs must be nonempty strings. Empty selection
returns an empty registry; duplicate source IDs are rejected even if unselected.
All eight candidates mapped successfully from each of the four local reference
XML files (32 mappings). Capability metadata is preserved, not proof of ECU support.
Original XML is not distributed. Hardware and licensing checks remain pending.
