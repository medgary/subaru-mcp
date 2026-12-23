# Первичный аудит исходников

Проверены локально предоставленные ZIP, а не живые Git-клоны. SHA из комментариев архивов:
- D: Subaru SSM Dashboard beta/0.91 — `94c2df3ca4b92e55a30b9350eed05eda368265d0`.
- P: pySSM2 main — `10c72c1d1493a2984052075a900a12da19f3e5ca`.

В таблице пути D относительно `app/src/main/java/kg/forester/sg/`, если не указано иначе; P относительно корня. Строки относятся только к этим снимкам.

| Источник | Наблюдение |
|---|---|
| D `service/EcuService.kt:480–518`, wifiSession | TCP через Wi-Fi, host из настроек, fallback порта 35000, connect timeout 2000 ms |
| D `ssm/Elm327.kt:19–85`, open/cmd/bytes | ASCII, CR, prompt, синхронизация, ошибки; см. elm327.md |
| D `ssm/Elm327.kt:89–163`, ElmCanTransport/ElmKLineTransport | Два транспорта; оба ограничены одним адресом в данной реализации |
| D `ssm/SsmClient.kt:249–290`, init/read/readChunk | Разные команды init CAN/K-Line, разбиение чтений, проверка ответа |
| D `ssm/RomRaider.kt:242–259`, available | Фильтрация по capability, ROM и зависимостям; есть fallback на похожий ROM, который мы не переносим |
| D `ssm/RomRaider.kt:43–60,70–147`, raw/RrExpr | Декодирование и собственный интерпретатор формул |
| D `ssm/EngineId.kt:41–104`, fromCar/fromRomId/detect | Идентификация двигателя по описанию и ROM; не доказательство физического двигателя |
| D `ssm/Obd2.kt:16–50,70–178`, ElmObd/Obd2 | OBD fallback, чтение PID и DTC; clearDtcs исключить |
| D `service/EcuService.kt:988–1007` | OBD polling loop, целевой интервал 200 ms в коде; не измеренная скорость нашего адаптера |
| P `src/PySSM2.py:7–38`, init/send_packet | Serial 4800, заголовок, checksum, удаление предполагаемого эха |
| P `src/PySSM2.py:72–115`, read methods | Блоки, список адресов, непрерывный режим |
| P `src/PySSM2.py:117–136`, write methods | Операции записи присутствуют и исключаются |
| P `src/PySSM2.py:138–193`, parse_ecu_init/ecu_init | ECU ID, capability, повтор init без конечного лимита |
| D `docs/knowledge/engine-ej.md:578–586,812,840` | Roughness как диагностический сигнал, риск катализатора при пропусках; не заводская спецификация конкретного WRX |
| D `tools/romraider/build_defs.py:3–6,125` | Источник базы — RomRaider logger definitions, указана GPL |
| P `README.md:60–62`; D и P `LICENSE:1–2` | GPL v3 в обоих снимках |

## Инвентаризация и границы
В D найдены docs/knowledge (engine-ej, factory-manuals, sensors-catalog, transmission-awd-electrical и другие), assets/romraider_ssm.json, tools/romraider, тесты EngineIdTest.kt, LinkCanTest.kt, AnalyzerTest.kt и другие в app/src/test/java/kg/forester/sg/. Содержимое тестов полностью не проверено. В P найдены src/logger.py, src/ecu_capabilities.py, logger.xml; отдельные тестовые файлы по имени *test* не обнаружены. Полный аудит планировщика, формул, таблиц и всех knowledge-документов не завершён. Никакие тесты источников не запускались.

Подтверждённое выше относится к исходникам, а не к реальной машине. Проверить локальные SHA, IP/порт, ECU/ROM, протокол, поддержку параметров и частоту. Не считать маркетинговую версию ELM доказательством поддержки AT-команд.
