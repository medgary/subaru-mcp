# Sprint 04.4.2 — SSM2 CAN transport

Baseline e0e9912: 257 tests. Simulator only until hardware validation.

`SsmCanTransport(session: SsmElmSession)` implements `SsmTransport`.
The session and driver are exclusively owned by this transport. No new dependencies.

- CAN-001/002: configure CAN through the existing session before initialization.
- CAN-003/004: send AA, validate EA identity using the codec, return the complete body.
- CAN-005/006: after initialization, send A8 00 plus exactly one 24-bit address; validate E8 plus one byte, return the complete body. Reject invalid addresses locally without I/O.
- CAN-007/008: accept one unlabelled HEX line (spaces optional), or ELM CAF1 multi-line output with a three-digit hexadecimal total length and sequential numbered lines starting at 0. Validate length, order and HEX strictly; reject ambiguous unlabelled multiple replies. ISO-TP framing/flow control is delegated to the adapter. Other clone formats are not assumed supported.
- CAN-009: dedicated typed diagnostic methods in the driver; no public arbitrary packet sender, no writes, no continuous reads. Existing allowlists unchanged. Address/capability policy belongs to the future client; raw transport is not exposed to MCP.
- CAN-010/011/012: serialize whole operations; close on active timeout, cancellation, adapter errors or invalid ECU response; no automatic retry. Waiting cancellation must not disrupt an active operation. Close is idempotent; closed sessions cannot be reused. Invalid state fails before I/O. Repeated successful initialize returns cached identity.
- CAN-013/014: synthetic tests and TCP integration; preserve all baseline tests. RED covers basic exchange, malformed replies, invalid state and closure; concurrency, timeout, cancellation, fragmentation and driver allowlist isolation receive further QA before acceptance.

Wire examples: AA -> EA3132334142434445; A8000000D9 -> E803. These are synthetic, not vehicle measurements. The address is not verified for the actual ECU. See HW-06 below for the tested adapter format.

## REFACTOR QA

21 additional tests cover concurrent initialization and reads, waiting cancellation,
active cancellation and timeout during initialization and reading, EOF, malformed
CAF1 lengths and labels, hexadecimal label wraparound, allowlist isolation, invalid
addresses at the driver boundary, and fragmented TCP exchange with echo.
The existing GREEN implementation is unchanged. Linux regression: 298 passed.
Hardware compatibility, exclusive ownership enforcement and cleanup failures remain
open. The later [INT-007](ssm2-transport-integration.md) adds individual frame size checks.

## HW-06

The observed CAF1 length 069 hex declares 105 bytes. After the first six
bytes and fourteen seven-byte continuations, line F carries one payload
byte and six zero padding bytes. Only the declared byte belongs to the
identity, even when it is zero. The resulting identity has 96 capability
bytes. Regression tests use synthetic identifiers.

Accept an exact final continuation or a full seven-byte final continuation
with only zeroes beyond the declared length. Apply this exception only to
the last numbered continuation with one to six payload bytes remaining.
Keep strict HEX, sequence, frame count, total length and identity checks.
Reject malformed responses, close the session and never retry. The corrected
parser passed [HW-06 on the tested vehicle](../../HARDWARE-QA-01-RESULTS.md) with a 105-byte identity and 96 capability bytes. Address reads remain unverified.
