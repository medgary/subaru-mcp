# Формат SSM2

Источники: P src/PySSM2.py (send_packet, calculate_checksum, read_single_address); D SsmClient.kt:148–205,250–290 (путь в reference-analysis).

K-Line frame: 80 | destination | source | body length (1 byte) | body | checksum. Checksum = сумма всех предыдущих байтов modulo 256. ECU request dst=10 src=F0; response dst=F0 src=10. Длина кадра = 5 + длина body. CAN использует body без этого обрамления; ISO-TP обслуживает транспорт.

| Операция | K-Line | CAN | Ответ |
|---|---|---|---|
| Идентификация | BF | AA | FF / EA соответственно |
| Одиночный read | A8 00 + адреса по 3 байта big-endian | то же | E8 + по байту на адрес |

Init body: opcode, 3 байта SSM ID, 5 байтов ROM ID, capability bytes. Минимум 9 байтов. Не включать checksum в capabilities (P parse_ecu_init берёт остаток полного кадра, что может включить checksum). D SsmClient.kt:261–265 разделяет поля после снятия обрамления.

Синтетические векторы (не захват автомобиля):
- BF request: `80 10 F0 01 BF 40`.
- A8 read D9: `80 10 F0 05 A8 00 00 00 D9 06`.
- E8 value 03: `80 F0 10 02 E8 03 6D`.
- CAN body request `A8 00 00 00 D9`, response `E8 03`.

Максимум 84 адреса по формату K-Line (2+3*n <=255), не обещание возможности адаптера. На ELM в первой версии один адрес за запрос. Эхо и фрагментация относятся к transport, не к codec. Ответ E8 не повторяет адрес: сопоставление по порядку и одному запросу в полёте; просроченный ответ нельзя надёжно отличить только по body.
