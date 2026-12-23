# Дорожная карта

| Этап | Результат | Условие перехода |
|---|---|---|
| 0 | Документы и первичный аудит | Пользователь согласовал SPEC и ADR; SHA сверены |
| 1 | Python skeleton + TCP | pytest: connect, fragmented read, EOF, timeout, cancellation, close |
| 2 | ELM driver + simulator | Тесты prompt, echo, error, malformed, oversize, timeout, serialization, forbidden commands |
| 3 | Hardware probe | Подтверждены IP/порт, адаптер и протокол на неподвижной машине |
| 4 | OBD-II и SSM | Тесты идентификации, capability, декодирования, отказа запрещённых операций; реальные ответы сохранены |
| 5 | Registry и telemetry | Измерена частота, проверены timestamps, scheduler, bounded queue, triggers, SQLite |
| 6 | MCP + replay | Тесты схем, разрешений, смены профиля и отсутствия raw endpoint |
| 7 | P0304 | Отчёт с наблюдениями, неопределённостью и планом механической проверки |

Следующий минимальный этап — только TCP transport и тестовый TCP-сервер. Не устанавливать MCP/SQLite-библиотеки заранее. Предварительные инструменты: pytest, pytest-asyncio, Ruff; версии и необходимость mypy согласовать при создании pyproject.toml.
