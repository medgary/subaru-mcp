# RomRaider integration acceptance (05.2.4)

Baseline: 189c351, 912 passing tests. Acceptance tests may pass immediately;
no artificial RED failure or production change is required.

RI-001: synthetic XML -> parser -> explicit mapper -> immutable registry;
verify ordered IDs, source, SHA-256 and original ID.
RI-002: all eight selected parameters through real loopback TCP, VirtualElm,
VirtualEcu and SsmClient on CAN and K-Line; assert capability metadata,
raw response and independently specified physical values.
RI-003: existing healthy, p0304_hot_load and unsupported_parameter timelines
on both transports; caller checks capability before each read and skips
unsupported addresses. Exact command transcript permits only configuration,
initialization and selected reads. No ECU write or DTC clear.
RI-004: use a dedicated synthetic eight-address ECU fixture, not changes to
production scenarios. Existing scenarios expose SSM roughness only; do not
claim SSM load/coolant/trim timeline coverage from OBD data.
RI-005: repeat local original XML acceptance after mapping refactor separately;
no original XML distributed or required by default tests. Hardware QA and
licensing remain pending. Capability resolver belongs to 05.3.

Acceptance: 8 new integration cases, 920 expected total on Windows, Ruff,
Mypy, pip check and git diff check clean. Further QA follows before commit.

## Final QA

RI-006: verify exact-byte provenance (including BOM), deterministic mapping,
rejection of unapproved expressions and entity declarations, and endpoints
of all four byte conversions. Nine additional synthetic tests.
RI-007: local acceptance of the four original XML files after mapping
refactor: 91/230/235/235 parsed direct definitions respectively; all eight
selected IDs, addresses and capability pairs matched in each source (32/32).
Original files are not included in the patch or default tests.

Expected Windows total: 929 tests. Hardware and licensing remain pending.
