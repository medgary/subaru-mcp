# Telemetry readiness (Sprint 05 input)

Status: proposed collector contract, based on the Sprint 04 interfaces. Simulator acceptance is not vehicle acceptance.

## Existing interfaces

- ObdClient.discover(): first supported PID bitmap only (01-20 hex). Do not infer support for PID 33 from this bitmap.
- ObdClient.read(pid): scalar value and normalized adapter response lines.
- SsmClient.initialize(): immutable identity and capability bytes; supports(index, bit) uses RomRaider index minus eight. Missing capability bytes are unknown, not false.
- SsmClient.read_addresses(): ordered sequential reads, one request per address; no partial batch return on failure. Raw data is the SSM response body, not the original TCP bytes.

## Proposed collector constraints

Use one exclusive diagnostic session per adapter. OBD discovery can precede SSM ownership transfer; do not interleave OBD with an owned SSM driver. Switching back requires explicit session teardown and new driver/session initialization. No automatic fallback or retries at the transport layer. Recovery must be explicit, bounded and observable at the collector layer.

Registry entries should carry source, address/PID, capability requirement, units, decoding rule and provenance. Distinguish unsupported, unknown, stale and failed readings from numeric zero. Roughness CE/CF/D8/D9 are candidate addresses pending real ECU identification and capability checks. No ECU writes or DTC clearing.

Timestamp each actual request and completion using a monotonic clock for duration and UTC for persisted wall time. Sequential values are not an atomic ECU snapshot. Prioritize cylinder-four roughness and contextual RPM/load where supported by the selected session; do not promise a sampling rate before hardware measurements. Do not silently substitute synthetic values for vehicle readings.

Keep collection independent of MCP requests. Bound buffers and queues, preserve errors and session identity, and expose configuration changes only to logging policy. Persist raw response representation with explicit provenance; exact TCP capture is not currently exposed by the reading APIs. Replay, scheduling, registry and persistence are Sprint 05/06 work, not implemented by this document.

## Acceptance limits

Simulator scenarios are synthetic. Real ELM327 endpoint, protocol support, timing, K-Line framing, ECU identity and parameter semantics remain unverified. Manual Windows CLI shutdown is pending. Existing cancellation and transport fault suites remain part of regression. No deliberate misfire under boost is required for hardware validation.
