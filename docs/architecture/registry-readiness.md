# Registry readiness for Sprint 05.3

Baseline: 189c351; Windows integration acceptance: 920 passing tests.

The secure XML parser and explicit mapper produce immutable registry metadata
for eight single-byte SSM parameters. Four original local XML versions were
successfully imported after the mapping refactor. The synthetic TCP acceptance
covers CAN and K-Line; it does not establish physical ECU compatibility.

## Capability resolution boundary

The next sprint should distinguish supported, unsupported and unknown
capability states. Use the initialized ECU identity and the registry capability
byte index and bit; SSM capability index 8 corresponds to array offset 0.
A missing capability byte must not be interpreted as a negative support bit.
OBD support uses PID bitmaps, not SSM capability bytes. PID 33 requires a later
bitmap page. Do not silently switch protocols or read unsupported parameters.
The caller currently performs support checks; the registry itself grants no
permission to send requests. Mapper validates capability structure, not the
correctness of a capability bit supplied by arbitrary XML.

## Remaining boundaries

- Only explicit single-byte SSM selections and four arithmetic conversions.
- Provenance contains source label, exact input SHA-256 and original ID.
- Synthetic scenario timelines expose SSM roughness only; other SSM values
  are tested using a dedicated virtual ECU memory fixture.
- No production resolver, telemetry scheduler, timestamps or persistence yet.
- Real adapter protocol, ECU identity, throughput and definition licensing
  remain unverified. No original XML redistribution or ECU writes.
