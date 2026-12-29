# SSM2 transport integration

Baseline: f5eeb83; 352 tests. Software only; hardware validation pending.

- INT-001/002: preserve SsmTransport contract and test both implementations.
- INT-003/004: create_ssm_transport(driver, protocol) consumes an existing detector result; no I/O, no automatic detection or fallback. Code 6 selects CAN; 3/4/5 select experimental K-Line. Reject missing/unsupported code or inconsistent family with ElmProtocolError. A candidate is not proof of SSM2 support.
- INT-005: a driver can have only one SsmElmSession; ownership begins at construction. Reject unrelated public exchanges while owned, before I/O. GREEN must preserve authorized session exchanges and existing standalone driver tests. Closed ownership is terminal; use a new driver and connection. This is API-level protection, not protection against direct access to the underlying wire.
- INT-006: preserve primary exchange/configuration exception or cancellation if cleanup also fails; mark session unusable. Explicit close failures must remain observable. No automatic retries.
- INT-007: CAF1 multiline first payload exactly six bytes, subsequent nonfinal payloads seven bytes, final payload one to seven bytes. Accept the exact remaining length or a final continuation filled to seven bytes exclusively with zeroes beyond the declared length. Preserve all declared bytes including trailing zeroes. Reject partial padding, nonzero padding, extra lines and invalid sequences. Single-line responses are unchanged. See [HW-06](ssm2-can.md#hw-06).
- INT-008/009: preserve read-only allowlists and lifecycle; no arbitrary commands, no protocol switching. Additional shared lifecycle and detector integration tests in REFACTOR.
- INT-010/011/012: preserve 352 baseline tests, no dependencies, read-only ECU.

RED introduces factory stub and failing tests for selection, ownership, cleanup and CAF1. No production behavior changes yet. Detector execution remains explicitly opt-in and must precede session creation.

## Final software QA

GREEN baseline: 374 tests. REFACTOR adds shared lifecycle, ownership,
active/waiting cancellation, explicit close failure, primary error notes,
and detector-to-factory TCP exchanges (14 tests). K-Line codes 4 and 5
select a candidate using the same experimental ATSP3 configuration as code 3;
this is not evidence that the ECU supports SSM2. No production files are
replaced by this patch, preserving local BLE001 annotations.
Hardware QA, capability/address validation and direct-wire isolation remain
outside the software acceptance scope.
