# OBD-II capability resolver

Baseline: a8d9ecf. Pure read-only resolution; no I/O or dependencies.

- OBD-RES-001/002: accept validated OBD scalar ParameterDefinition and ObdCapabilityEvidence or None; reject other arguments with ValueError.
- OBD-RES-003: absent evidence or first bitmap yields UNKNOWN.
- OBD-RES-004: first bitmap covers hexadecimal PID 01–20, MSB first.
- OBD-RES-005: clear continuation (first[3] & 1 == 0) implies UNSUPPORTED for second-range PIDs under the single-responder assumption.
- OBD-RES-006: set continuation with missing second bitmap yields UNKNOWN for second-range PIDs.
- OBD-RES-007: second bitmap covers hexadecimal PID 21–40, MSB first. PID 33 uses byte 2, mask 0x20.
- OBD-RES-008/009: preserve the original definition object and provide a nonblank reason explaining the evidence.
- OBD-RES-010/012: no mutation, caching, or changes to existing models. Only registry-approved scalar PIDs are in scope; bitmap selectors are not scalar parameters.
- OBD-RES-011: no diagnostic requests. SUPPORTED means advertised support, not successful reading. Evidence provenance and exclusive session ownership remain caller responsibilities. No discovery beyond 0120.

## Final QA acceptance

- Exercise each of the 32 one-hot bits independently for each of the 12 registered scalar PIDs (384 cases), using independent expected byte/mask vectors.
- Verify first/second bitmap independence and continuation isolation; the second bitmap continuation bit does not expand the resolver scope.
- Resolve a complete registry in insertion order, preserving original definition objects.
- Verify session isolation, distinct diagnostic reasons, deterministic results and immutable output.
- Keep existing RED/GREEN tests, including wrong-protocol rejection. No production refactor is required by these checks.
- Hardware provenance, successful physical reads and simulator extended discovery remain outside this acceptance.
