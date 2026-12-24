# SSM2 Client (Sprint 04.5)

Baseline: 388 tests, commit 73d75b3. Read-only; no new dependencies.

- CLIENT-001–005: use SsmTransport exclusively; decode EA or FF identity with the existing codec; cache immutable EcuIdentity until close.
- CLIENT-006: supports(byte_index, bit) uses RomRaider byte numbering, offset 8 (55 maps to capabilities[47]); bit 0 is LSB. Reject non-integers including bool, index below 8, or bit outside 0..7 with ValueError. Missing capability bytes and uninitialized/closed state raise SsmClientError, not False.
- CLIENT-007–011: read_address returns frozen SsmReading(address, value, raw), raw is the full SSM body, not wire bytes. Validate using existing codec. read_addresses accepts a nonempty sequence of integer addresses, validates all before I/O, preserves order and duplicates, returns tuple; one physical request per address. No partial result on failure. No automatic capability-to-address mapping.
- CLIENT-012–015: serialize initialization, whole batches, individual reads and close. Require initialization before reading. On active exchange error or cancellation, retire client and close transport, preserving primary exception with cleanup note. Waiting cancellation does not close active operation. Explicit close idempotent, no reuse. Invalid input does not close client. Exclusive transport ownership is caller contract.
- CLIENT-016–018: no writes, retries, fallback, dependencies or changes to previous tests.

RED tests cover identity, capability mapping, input validation, read bodies, lifecycle and serialization. Additional cancellation, cleanup, immutability and boundary tests are planned for final QA. Hardware support remains unverified.

## Final QA

17 additional cases cover immutable results, address and capability boundaries, malformed identity, active and waiting cancellation, batch snapshot and serialization, batches above 84 addresses, invalid batches, primary error preservation, explicit close failure, and CAN/K-Line TCP integration. The snapshot is taken after acquiring the client lock, before the first physical read; callers must not mutate queued inputs before that point. Transport ownership remains a caller contract. Hardware validation remains pending.
