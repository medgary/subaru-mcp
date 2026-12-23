# ECU protocol detection — Sprint 03

Explicit opt-in only. Default probe remains adapter-local. No ECU writes,
DTC clearing, arbitrary diagnostic requests or automatic retries.

## Detector contract

`detect_protocol(driver)` operates on an initialized, exclusively owned,
connected adapter. It sends exactly ATSP0, 0100, ATDP, ATDPN in that order.
ATSP0 must return OK. 0100 must contain a positive 4100 response with a
four-byte PID bitmap (spaces optional). Reject malformed or negative replies.
ATDP supplies the name; ATDPN supplies the code and optional A prefix.
Return name, code (string without prefix), automatic (boolean), family.
Codes 3–5 are K-Line, 6–9 CAN; other supported codes must not be mislabeled.
Reject code 0 (no selected protocol) and invalid codes. Adapter errors propagate;
stop on first failure. A valid OBD-II response does not prove SSM2 support.

## Subsequent GREEN / QA

Add a narrowly scoped opt-in driver allowlist; keep the existing default
allowlist unchanged. Add CLI --detect-protocol and a separate finite positive
protocol timeout (including transport read timeout). Store detector result in
existing ecu_protocol field; retain adapter results on failure and close the
transport. Test CLI opt-in/default, timeout, malformed responses, safety and
JSON reporting on loopback. Real hardware verification remains pending.

## CLI integration

Use `--detect-protocol` to opt in. `--protocol-timeout` defaults to 30 seconds
and must be finite and positive. It bounds the entire detection sequence
and extends the TCP I/O deadline during that phase only. Default adapter-only
behavior is unchanged. On detection failure, preserve adapter steps, leave
`ecu_protocol` null, return status error and close the connection. Multiple
positive PID replies are accepted; malformed replies are rejected.
