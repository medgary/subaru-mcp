# Sprint 01 — TCP Transport (RED)

Дополнение к F01 в SPEC.md. Статус: предложено к согласованию.

Контракт: явные host/port, timeout в секундах (положительный, по умолчанию 1). Один владелец, последовательные операции. connect открывает соединение, write передаёт байты без преобразований, read возвращает от 1 до max_bytes байтов, не собирает сообщения. EOF вызывает TransportDisconnected. close идемпотентен. После таймаута, ошибки ввода-вывода или отмены активной операции соединение закрывается; отмена распространяется вызывающему коду. Повторное подключение только явно. Таймауты ограничивают каждую операцию, не целый протокольный обмен. Никаких AT-команд или доступа к ECU в этой итерации.

Первые тесты: таймаут подключения, отказ соединения, операции без подключения, обмен байтами с ограничением размера чтения, EOF, повторное подключение, таймаут чтения и отмена. Дополнительные тесты фактической фрагментации на стороне отправителя, таймаута записи, закрытия активного соединения и проверки аргументов ещё нужны до завершения GREEN/QA. Тесты используют loopback или mock, не автомобиль.

RED: заглушки намеренно вызывают NotImplementedError. Ожидается 6 failed. Проверка в среде подготовки: pytest 9.0.2, 6 failed; Ruff и mypy недоступны в этой среде. Windows ещё не проверен.

## Acceptance results

- Status: PASSED
- Platform: Windows
- Python: 3.13.2
- pytest: 9.2.0
- pytest-asyncio: 1.5.0
- Tests: 21 passed
- Test execution time: 0.38 seconds
- Ruff: all checks passed
- mypy: no issues found

### Verified capabilities

- TCP connection and reconnection
- Binary data transmission
- Fragmented response handling
- Connection, read and write timeouts
- EOF and I/O error handling
- Cancellation and resource cleanup
- Endpoint and buffer size validation
- Idempotent connection lifecycle operations

### Known limitations

- Single connection owner.
- Sequential transport operations.
- No automatic reconnection.
- No ELM327 protocol handling.
- Physical adapter compatibility has not yet been verified.