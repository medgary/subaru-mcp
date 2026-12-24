# Sprint 04.6.2 — Virtual ELM327 and TCP server

RED contract. Reuse VirtualEcu and existing factory TCP fixtures as reference vectors; do not modify production transports.

- VirtualElm(ecu, *, protocol="6", obd=None): protocol is "3" or "6"; OBD mapping holds Mode 01 PID payload bytes, copied on construction. PID 00 bitmap generated from configured PIDs 1–32. Missing PID returns NO DATA. Empty mapping still supports 0100.
- exchange(command: str) returns ASCII bytes including prompt. Defaults echo on, spaces on, linefeeds off. Echo uses prior state; response formatting uses updated state. ATI identifies ELM327 v1.5. ATE0/1, ATL0/1, ATS0/1 supported. CR terminates lines; LF optionally follows CR.
- ATSP0 selects automatic detection of configured protocol; ATDP reports protocol name and ATDPN reports A3/A6 after auto selection. Fixed ATSP3/6 must match configured protocol. Support only existing CAN and K-Line configuration command sequences. No arbitrary headers or writes.
- CAN AA and A8 reads delegate to VirtualEcu. CAF1 single-line or indexed multiline response (first six bytes, then seven, three-digit hexadecimal total length). K-Line requests include length byte; validate length and return complete response header 80 F0 10, length, body, checksum. Unknown addresses return NO DATA; malformed or forbidden commands return ?. No mutation through diagnostic commands.
- SimulatorServer(adapter, *, port=0) binds only 127.0.0.1; start(), close(), port property, immutable commands tuple. CR-delimited requests, fragmentation and multiple commands per TCP chunk. Log complete commands in order. One active client at a time; close active connection and listener on shutdown, idempotent close. Bound input length to 4096 bytes; reject non-ASCII and oversized requests by closing connection. No background scenario engine yet.
- No new dependencies. Synthetic behavior only, not hardware compatibility evidence. Existing 488 tests must remain unchanged.

## Final QA

Additional tests cover invalid protocol and OBD payloads, copied PID mappings,
formatting isolation, forbidden commands, long CAN identity with cyclic frame
indices, K-Line checksum, competing clients, active shutdown, oversized and
non-ASCII input, immutable command snapshots, OBD client and hardware probe.
Adapter settings persist across TCP connections. The command log is unbounded
and intended for local test sessions. Timing and fault injection are deferred.
