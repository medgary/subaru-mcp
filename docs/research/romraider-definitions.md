# RomRaider definition research

Baseline: d9be60c; 810 tests reported passing on Windows. Sources inspected directly in the local reference ZIP; hashes cover decompressed XML bytes.

| Archive member | Bytes | Standard SSM parameters | Derived (no address) | SHA-256 |
|---|---:|---:|---:|---|
| `pySSM2/logger.xml` | 2121885 | 95 | 4 | `e99faa3e08670d6041545fc39c4b2e53bd3fff0e07dcbc4c8060665d0b15c8b4` |
| `subaru-ssm-dashboard/tools/romraider/logger_METRIC_EN_TDD_Stable.xml.gz` | 2257550 | 238 | 8 | `70d1492839ff2c0645e50ebe56329cb32f6f1049f5ac7148512cdcd68496f1e4` |
| `subaru-ssm-dashboard/tools/romraider/logger_METRIC_EN_v290_TDD_Alpha.xml.gz` | 1551547 | 245 | 10 | `ab2a47447d10be195c70421ccd7bff72098d71bc4d17fe9ab917198c031083cc` |
| `subaru-ssm-dashboard/tools/romraider/logger_METRIC_EN_v370.xml.gz` | 2288834 | 245 | 10 | `e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f` |

All four sources agree on the following candidates:

| ID | Address | Capability byte:bit | Unit | Expression |
|---|---|---|---|---|
| P63 | 0xCE | 55:7 | misfire count | x |
| P64 | 0xCF | 55:6 | misfire count | x |
| P69 | 0xD8 | 55:5 | misfire count | x |
| P70 | 0xD9 | 55:4 | misfire count | x |

Use v370 (2021-11-16) as primary local reference, not a claim of latest upstream. Its 245 standard parameters include 10 derived entries, 234 with one address element and one with two. There are 22 address elements with a length attribute. P8 uses address 0x00000E length 2; P148 uses two noncontiguous addresses and signed int16 storage. Do not flatten these into single-byte identity reads. Target is also significant: P70 target 1, P8 target 3, P148 target 2. Extended ECU-specific definitions, switches and DTCs are outside scope.

Correction to preliminary discussion: v370 contains an internal DTD with element and attribute declarations. The other three use an external logger.dtd declaration (two have an empty internal subset). This matters for parser security.

No physical ECU compatibility or sampling throughput established.
