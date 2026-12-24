# Capability readiness for telemetry (05.3)

The registry stores immutable parameter definitions. `resolve_registry` combines
SSM identity and OBD capability evidence into a session-scoped snapshot. Missing
evidence is UNKNOWN; explicit clear bits are UNSUPPORTED. Only `supported()`
entries of the active protocol are candidates for automatic polling. Preserve
parameter ID, units, conversion, priority and target_hz. A target frequency is
not a measured throughput guarantee. Aliases may share an address.

## Integration boundary

The caller owns evidence provenance and freshness. Rebuild the catalog after
reconnection or ECU/session changes; do not reuse stale evidence implicitly.
SSM and OBD use separate driver sessions; a mixed catalog does not authorize
concurrent protocol use. The scheduler must filter by active protocol and status.
The collector must handle read failures even for advertised supported parameters.
No automatic retries, protocol switching, ECU writes or DTC clearing are added.

## Next stages

05.4 defines timestamped telemetry samples, including actual acquisition times,
raw response provenance and quality/error representation. 05.5 defines priority
scheduling and achievable rates; 05.6 owns collection and session lifecycle.
These are future contracts, not implemented features.

## Open validation

Real ELM327/ECU compatibility, throughput, capability indexing and RomRaider
licensing remain pending. Simulator values and identities are synthetic; the
acceptance suite does not establish physical vehicle compatibility. Headerless
OBD evidence assumes one responder; no multi-responder merging is supported.
Raw client responses are not complete wire captures. Prior local CLI regression
failures have not been reproduced on Windows; their cause remains unverified.
