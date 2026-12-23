# Sprint 04.3 — SSM2 Packet Codec (SPEC)

Pure Python, без I/O и новых зависимостей. Предлагаемый API (утвердить RED-тестами): encode_init(is_can: bool)->bytes; encode_read(addresses: Sequence[int])->bytes; encode_kline(body: bytes)->bytes; decode_kline(frame: bytes)->bytes (ECU response); decode_init(body: bytes, *, is_can: bool)->EcuIdentity; decode_read(body: bytes, *, count: int)->bytes. EcuIdentity immutable: ssm_id, rom_id, capabilities (bytes). Ошибки формата отдельным ValueError subclass. Codec не предоставляет отправку пакетов.

| ID | Acceptance |
|---|---|
| CODEC-001 | BF/AA init точно по режиму |
| CODEC-002 | A8 00, 24-bit big-endian, порядок и дубликаты сохранены |
| CODEC-003 | 1..84 адреса, int 0..FFFFFF, bool и не-int отклоняются |
| CODEC-004 | K-Line request 80 10 F0 len body checksum, только BF или корректный A8 00 |
| CODEC-005 | Response 80 F0 10, точная длина, непустой body, checksum modulo 256 |
| CODEC-006 | Reject truncated, trailing bytes, wrong direction, checksum, start byte |
| CODEC-007 | FF/EA по режиму, минимум 9 байтов, ID 3+5, capabilities остаток |
| CODEC-008 | E8 и ровно count байтов, count 1..84, reject negative/other opcode |
| CODEC-009 | Нет B0/B8/A0/continuous или произвольного request encoder |
| CODEC-010 | Все прежние 150 тестов проходят, Ruff/mypy clean |

RED: синтетические векторы из ssm2-packet-format.md, границы 1/84/85, адреса 0/FFFFFF/-1/1000000, bool, ошибки длины и checksum, неверные opcodes, пустые capabilities, неизменяемость identity. Transport tests отдельно: эхо, фрагментация, timeout, cancellation, ISO-TP formatting. Адресный allowlist и capability policy — client/registry, не доказательство безопасности одного codec. Никаких аппаратных тестов в 04.3.
