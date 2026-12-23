# SSM2 K-Line transport (experimental)

Baseline b793183; read-only, one address per request. Implements SsmTransport.
Reference: docs/research/ssm2-elm327-compatibility.md. Hardware validation pending.

- KLINE-001–003: exclusive SsmElmSession, configure ATSP3, ATIB48, ATH1, ATBI, ATSH8010F0 in order; require OK for each, close on failure. 4800 baud is an experimental adapter capability.
- KLINE-004–006: use codec for BF initialization and A8 single-address read. ELM adds header/checksum; send length plus body (01BF or 05A800xxxxxx), not full frame. Dedicated typed driver methods only; no arbitrary raw API.
- KLINE-007–009: accept exactly one complete HEX response frame, compact or space-separated; decode_kline validates direction, length and checksum. Validate FF identity or E8 with one value via codec. ELM driver handles command echo and TCP fragmentation. Return complete SSM body including opcode.
- KLINE-010–013: reject invalid addresses before I/O, preserve existing allowlists, serialize operations, cache identity, require initialization before reads, close on exchange failure or active cancellation; waiting cancellation must not close active operation. Close idempotently; no reuse after close, no automatic retry or protocol switching.
- KLINE-014–015: scripted RED tests, TCP integration and concurrency QA before acceptance; preserve 298 baseline tests.

No claim that ELM clones support this configuration or expose complete response frames. If hardware strips checksum or rejects configuration, fail closed; do not silently weaken validation. No real ECU testing in this sprint.

## Refactor QA

34 additional tests cover concurrent reads and cached initialization, waiting and active cancellation, timeout during configuration/read, configuration failure at each step, bidirectional mode isolation, malformed or duplicate frames and EOF, command allowlist isolation, invalid driver addresses, and TCP echo/fragmentation. Existing production code and RED tests are unchanged. Session ownership remains a caller contract; close failures and physical adapter behavior remain unverified.
