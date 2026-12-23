# Sprint 04.2 — исследование SSM2

Baseline: 5deb947, 150 тестов по отчёту Windows. Этот пакет меняет только документацию. Источники: предоставленный subaru-mcp-references.zip, далее P = pySSM2, D = subaru-ssm-dashboard. Ранее сообщённые SHA: P 10c72c1d1493a2984052075a900a12da19f3e5ca, D 94c2df3ca4b92e55a30b9350eed05eda368265d0; архив без Git metadata, SHA коммитов независимо не подтверждены.

## Наблюдения и решения

- P src/PySSM2.py: calculate_checksum, send_packet, read_single_address, ecu_init: последовательный порт 4800, заголовок 80/dst/src/len, сумма modulo 256. Эхо удаляется по длине без проверки; receive_packet обращается к индексам до проверки пустого ответа; init повторяется без общего дедлайна. Адаптировать алгоритм, не переносить I/O.
- D app/src/main/java/kg/forester/sg/ssm/SsmClient.kt:82–205: потоковый K-Line parser проверяет checksum; 250–290: разные init CAN/K-Line, одинаковый A8, разбиение по maxReadAddrs. Ответ чтения допускает лишние байты; у нас точная длина.
- D .../ssm/Elm327.kt:89–160: CAN через форматирование ELM, K-Line экспериментальный. CAN parser не проверяет последовательность всех сегментов; K-Line parser не проверяет checksum. Не переносить эти упрощения.
- P src/PySSM2.py содержит B0/B8, D SsmClient.kt содержит B8 и непрерывный опрос. Эти операции исключены. A0 чтение блоков также отложено согласно SPEC.
- P logger.xml и D app/src/main/assets/romraider_ssm.json согласуются по четырём Roughness. Это общие определения, не независимое подтверждение на машине.

## Критерии завершения исследования

Формат, источники, ограничения ELM, capability indexing и контракт codec описаны в соседних документах. Физический ECU, реальные ответы адаптера, частота опроса и точная лицензия upstream определений остаются открытыми. Следующий шаг — RED codec, без сети и без изменения ElmDriver.
