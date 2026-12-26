# SSM2 Client (Sprint 04.5)

## Sprint 06.1 — SSM2-01

The trusted composition root supplies `SsmReadPolicy(registry, ssm_id, rom_id)` as the keyword argument `policy` to `create_ssm_transport` or `SsmElmSession`. The IDs are exact byte strings of lengths 3 and 5. Select the registry and expected IDs before opening the session. A missing policy or identity mismatch grants no reads. Identification and capability discovery remain available.

After initialization, only unique single-byte SSM addresses with confirmed capability bits are eligible. The collector checks the parameter definition when admitting a profile and before execution. Only priority and target frequency may vary. The client checks the entire batch before its first read. Invalid input and denied addresses leave the wire idle.

The ELM driver derives exact CAN or K-Line frames from the eligible addresses. Under its exchange lock it verifies owner, stream, TCP generation and the frame for the requested address. Initialization accepts only the transport's fixed identification command. Closing or retiring the session invalidates grants. A local command refusal before transmission produces no telemetry record. After a fatal exchange the terminal callback can still validate a pending profile against the saved definitions. The collector discards that batch on exit.

The [loopback tests](../../tests/integration/test_ssm_read_permissions.py) use synthetic ECU identities. A reconnect requires fresh initialization and a new session. [Acceptance status](../../ROADMAP.md#ssm2-01-independent-address-validation).

## Original Sprint 04.5 contract

Baseline: 388 tests, commit 73d75b3. Read-only; no new dependencies.

- CLIENT-001–005: use SsmTransport exclusively; decode EA or FF identity with the existing codec; cache immutable EcuIdentity until close.
- CLIENT-006: supports(byte_index, bit) uses RomRaider byte numbering, offset 8 (55 maps to capabilities[47]); bit 0 is LSB. Reject non-integers including bool, index below 8, or bit outside 0..7 with ValueError. Missing capability bytes and uninitialized/closed state raise SsmClientError, not False.
- CLIENT-007–011: read_address returns frozen SsmReading(address, value, raw), raw is the full SSM body, not wire bytes. Validate using existing codec. read_addresses accepts a nonempty sequence of integer addresses, validates all before I/O, preserves order and duplicates, returns tuple; one physical request per address. No partial result on failure. No automatic capability-to-address mapping.
- CLIENT-012–015: serialize initialization, whole batches, individual reads and close. Require initialization before reading. On active exchange error or cancellation, retire client and close transport, preserving primary exception with cleanup note. Waiting cancellation does not close active operation. Explicit close idempotent, no reuse. Invalid input does not close client. Exclusive transport ownership is caller contract.
- CLIENT-016–018: no writes, retries, fallback, dependencies or changes to previous tests.

RED tests cover identity, capability mapping, input validation, read bodies, lifecycle and serialization. Additional cancellation, cleanup, immutability and boundary tests are planned for final QA. Hardware support remains unverified.

## Final QA

17 additional cases cover immutable results, address and capability boundaries, malformed identity, active and waiting cancellation, batch snapshot and serialization, batches above 84 addresses, invalid batches, primary error preservation, explicit close failure, and CAN/K-Line TCP integration. The snapshot is taken after acquiring the client lock, before the first physical read; callers must not mutate queued inputs before that point. Transport ownership remains a caller contract. Hardware validation remains pending.
