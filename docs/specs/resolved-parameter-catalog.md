# Resolved Parameter Catalog (Sprint 05.3.4)

Baseline: 4397403; 1187 passing tests. RED defines contracts, not implementation.

- CAT-001: Snapshot input iterable; expose immutable tuples and no public mutation API.
- CAT-002: Accept ResolvedParameter entries only; invalid entries raise ValueError.
- CAT-003: Duplicate definition IDs raise ValueError, even for identical entries.
- CAT-004: Preserve insertion order in all queries.
- CAT-005: get(id) returns the original entry; missing ID raises KeyError.
- CAT-006/007/008: Filter by status, protocol or priority respectively. Require enum members, not raw strings; invalid filters raise ValueError.
- CAT-009: supported() returns only SUPPORTED entries, in insertion order.
- CAT-010: resolve_registry delegates to resolve_ssm or resolve_obd according to each definition's protocol.
- CAT-011: Missing evidence produces UNKNOWN via the existing resolver.
- CAT-012: Evidence for one protocol does not affect the other. Validate registry and non-None evidence types even for empty registries; invalid types raise ValueError.
- CAT-013: Preserve original definition objects and resolver reasons.
- CAT-014: Independent snapshots; no cache or cross-session state.
- CAT-015: No network/file I/O, new dependencies or ECU operations.

Caller is responsible for evidence provenance and freshness. A mixed catalog is not proof that both protocols can be polled in one session. Advertised support is not proof of successful physical reads. Only supported entries are candidates for automatic polling; actual transport and decoding constraints remain separate.

## Final QA

The catalog exposes immutable tuples and retains the original frozen resolved
entries. Its private storage is not a public mutation interface. Distinct IDs
may refer to the same address. Filtering preserves insertion order and never
promotes UNKNOWN or UNSUPPORTED entries to automatic polling candidates.
Repeated resolution invokes the existing resolver again and retains its exact
result and reason. Evidence provenance remains the caller's responsibility.
Additional QA covers source replacement, duplicate IDs with different statuses,
aliases, empty filters, ordering, identity, and independent resolution calls.
