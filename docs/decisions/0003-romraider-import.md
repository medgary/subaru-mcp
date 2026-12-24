# ADR 0003: Explicit RomRaider import

Status: proposed for acceptance in Sprint 05.2.1.

Separate safe XML extraction from explicit mapping and runtime capability resolution. v370 is the primary local reference; historical files are compatibility checks. Keep raw formulas inert and use a finite conversion catalog. No network, ECU access, automatic import, fallback or writes. Preserve source hash and ID. Parser retains address length, target, storage metadata and replacement presence; mapper rejects unsupported semantics rather than guessing. Derived entries are excluded explicitly. First release maps only the eight named single-byte candidates; multi-byte and ECU-specific parameters deferred.

Security decision: use standard-library Expat event handlers (not unrestricted ElementTree parsing). Allow known logger DTD forms without external resolution; reject entity declarations and external entity references, disable parameter entity parsing, reject unknown external identifiers. Internal element/attribute declarations in v370 are needed for compatibility but must not supply implicit metadata: use specified attributes only. No XInclude processing. Limit decompressed input to 16 MiB, depth 64, and element count 500,000; verify these limits against local files before accepting parser. No dependency added at this stage.
