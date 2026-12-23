# Параметры P0304

Источники: P logger.xml:391–437; D app/src/main/assets/romraider_ssm.json, params по ID; D SsmClient.kt:12–15,261–265; P src/ecu_capabilities.py:217–220.

| ID | Cylinder | Address | ecubyteindex | bit | width | conversion |
|---|---|---|---|---|---|---|
| P63 | 1 | 0000CE | 55 | 7 | 1 | x |
| P64 | 2 | 0000CF | 55 | 6 | 1 | x |
| P69 | 3 | 0000D8 | 55 | 5 | 1 | x |
| P70 | 4 | 0000D9 | 55 | 4 | 1 | x |

Единица misfire count. D JSON a=[address,1,-1], b=55, cb=bit. D supports вычисляет index=ecubyteindex-8, то есть 47 в capabilities (начинаются с body[9]); P capability map также использует 47. Не вычитать 9 из индекса XML. Для короткого ответа статус unknown, для присутствующего нулевого бита unsupported, для единицы supported по декларации ECU, ещё не проверено чтением. Не подменять отсутствие данных нулём. Не считать счётчик накопительным без проверки.

Сначала получить ROM ID и capabilities; разрешить только проверенные registry IDs. Расширенные ROM-specific адреса не выбирать по модели/году или похожему ROM. Приоритет P70, RPM, MAP, P63/P64/P69, затем load, ignition, trims, coolant, MAF. Адреса остальных параметров проверять отдельно в Sprint 05. При последовательных чтениях сохранять индивидуальные timestamps; не выдавать их за атомарный snapshot. Никаких выводов о причине P0304 только по roughness.
