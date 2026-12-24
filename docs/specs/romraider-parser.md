# RomRaider parser specification (05.2.2)

RR-001: parse_romraider(xml: bytes, *, source: str) -> tuple[RomRaiderParameter, ...]. Nonblank source; bytes only; UTF-8 with optional BOM; reject other encodings and malformed XML with RomRaiderParseError(ValueError).
RR-002: maximum 16 MiB input, depth 64, 500,000 elements. No decompression inside parser; callers must bound decompression. No file or network access.
RR-003: root logger, exactly one protocols/protocol with id SSM; select direct parameters/parameter only. Reject duplicate IDs, missing required fields, malformed addresses or capability. Exclude derived depends-only entries explicitly; reject mixed depends/address entries. Ignore unrelated sections without interpreting them.
RR-004: accept no DTD, logger SYSTEM logger.dtd with optional empty subset, or internal logger DTD with element/attribute declarations. Never load external DTD; disable parameter entity parsing; reject entity declarations, external entity references, other DOCTYPE identifiers and XInclude. Use explicit attributes only, not DTD defaults. Test malicious entity and encoding cases.
RR-005: frozen records, tuple order follows document. Preserve original ID, name, description, optional target, capability, address elements (address and length, optional bit), conversions (unit, expression, optional storage type/endian, replacement presence), source and SHA-256 of exact input. Address is 24-bit hex, length positive and range fits; capability index 8..253 and bit 0..7. Unknown semantics must be retained or rejected, never silently normalized.
RR-006: conversion expressions are data only. No evaluation or registry construction. No ECU I/O. Invalid selected direct definition fails whole parse; no partial success.

Proposed records: RomRaiderAddress(address, length, bit); RomRaiderConversion(units, expression, storage_type, endian, has_replacements); RomRaiderParameter(id, name, description, addresses, capability, conversions, target, source, sha256). Use immutable tuples and optional fields. Exact API and validation tests precede GREEN.

Acceptance: synthetic fixtures for all allowed DTD forms, UTF-8/BOM, multi-address/length metadata, malformed input, duplicate IDs, limits, derived exclusion, malicious entities, no external access. Optional local acceptance against all four files; original XML not committed. Preserve 810 baseline tests.

## Final QA (local reference archive)

The GREEN parser was retained unchanged. All four local reference files parsed successfully: pySSM2 91 direct definitions, TDD Stable 230, v290 235, v370 235. P63/P64/P69/P70 addresses, capability indices/bits and first conversion expression were checked in each. Original XML is not distributed in this patch. Synthetic QA adds protocol isolation, derived exclusion, mixed dependency rejection, explicit-only attributes, external DTD isolation, forbidden declarations, inclusive resource boundaries, provenance and conversion variants. Local parser suite: 48 passed. Full Windows regression expected: 858 tests; Ruff and mypy remain to be verified on Windows. This is not a comprehensive XML security audit; mapping and hardware validation remain out of scope.
