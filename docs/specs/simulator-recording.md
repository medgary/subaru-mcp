# Sprint 06.3 — управление записью на симуляторе

[RecordingService](../../src/subaru_mcp/recording/service.py) управляет одной
сессией встроенного симулятора в процессе. Этот Python API не открывает
MCP-сервер. Для обычного автономного чтения используйте [Replay](replay.md).

## Локальная настройка

Передайте путь к БД, доверенный реестр, локальный профиль и явно разрешённые
операции. По умолчанию прав нет. Профиль выбирает OBD-II CAN (код 6),
SSM2 CAN (6) или SSM2 K-Line (3). Используется сценарий `healthy`.
Сервер слушает только 127.0.0.1 на порту, который назначает ОС.
Для SSM2 проверяются синтетические идентификаторы SIM и VIRT1 и разрешения
[SSM2-01](ssm2-client.md#sprint-061--ssm2-01).

Пример предполагает локальный `ParameterRegistry` с поддерживаемым OBD
параметром `rpm`. Вызывающий код устанавливает событие `stop` для завершения.

```python
import asyncio
from pathlib import Path

from subaru_mcp.recording import RecordingService, SimulatorProfile
from subaru_mcp.registry.model import ParameterRegistry, Protocol


async def record(path: Path, registry: ParameterRegistry, stop: asyncio.Event) -> str:
    profile = SimulatorProfile("local", Protocol.OBD, "6", registry, ("rpm",))
    async with RecordingService(
        path, profile=profile, permissions=frozenset({"read", "control"})
    ) as service:
        sid = await service.start_logging("local")
        await stop.wait()
        await service.stop_logging(sid)
        return sid
```

## Вызовы и подтверждения

- `control` разрешает асинхронные `start_logging(profile_id)` и
  `stop_logging(session_id)`. Запуск резервирует место до первого ожидания,
  заново выполняет discovery и возвращает новый ID после фиксации ревизии 0
  и передачи управления владельцу. Повторный stop для последнего ID безопасен.
- `configure` разрешает синхронный вызов
  `configure_logging(session_id, expected_revision, overrides)`.
  Передайте кортеж из 1–32 [PollingOverride](runtime-polling-configuration.md).
  В результирующем профиле допустимы 0–32 задачи, 0,1–20 Гц на задачу
  и до 50 Гц суммарно. Те же пределы действуют при запуске.
  `accepted` подтверждает приём пакета. Один пакет ожидает применения
  на границе опросов. Эквивалентный профиль сохраняет номер ревизии.
- `read` разрешает `await get_status()`. Поля `pending`, `revision`,
  `committed_revision` и `committed_polls` показывают ожидание, текущую
  ревизию и подтверждённый SQLite прогресс. Для последней сессии после
  закрытия писателя при `finalized` доступны синхронные `query_samples`,
  `get_events` и `get_stats` с ID сессии и параметрами Replay.

При EOF вызывайте `await service.aclose()` либо завершайте контекст.
Остановка дожидается исхода текущего опроса и принятых операций записи.
Если запуск прерван до передачи ресурсов владельцу, сервис дожидается
закрытия подключений и сервера даже при отмене запроса. При двойном
отказе сохраняется первичная ошибка запуска. Сведения об ошибке очистки
добавляются к ней локально через `add_note`.
При ошибке проверяйте `state`, `error_type` и `archive_status` отдельно.
Потеря связи допускает завершённый архив с записью ошибки. При отказе
SQLite последняя подтверждённая часть может остаться в состоянии
`incomplete` или `open`. Для её анализа требуется явное локальное
разрешение Replay. Автоматического перезапуска нет.

## Диагностические метаданные (Sprint 08.1)

Оба метода проверяют право `read` внутри `RecordingService`. Чтение не запускает
сбор и не выполняет дополнительных запросов к симулятору или SQLite.

- `get_status_and_tasks()` возвращает статус и неизменяемый кортеж снимков
  `ActiveTaskSnapshot` в порядке ID. Вне `running` вместо кортежа возвращается
  `None`. В сервисе `interval_ns` целочисленный, в MCP он передаётся десятичной строкой.
- `get_extended_parameters()` возвращает признак готовности каталога и список
  кортежей `(id, unit, status, reason_code)`. До discovery используется
  `not_discovered`. Если у записи готового каталога нет структурированного кода,
  используется `reason_unavailable`. Свободный текст причины клиенту не передаётся.

`RecordingRun.status_and_config()` получает конфигурацию один раз. При
`pending=true` видны действующая ревизия и её задачи. Принятие заявки
ещё не означает её применения. После применения задачи меняются вместе с
`revision`, а `committed_revision` может отставать до фиксации в SQLite.
Отключение всех задач оставляет пустой кортеж и сохраняет каталог.
Повтор той же конфигурации не повышает ревизию.

[Интеграционные проверки A11–A15](../../tests/integration/test_recording_service.py)

Проверки охватывают [контракт и права M01–M04](../../tests/integration/test_mcp_metadata_01_04.py),
[причины M05–M07](../../tests/integration/test_mcp_metadata_05_07.py),
[резолверы](../../tests/unit/test_mcp_metadata_reason_code.py),
[снимок и границы схемы](../../tests/unit/test_mcp_metadata_snapshot_service.py),
[переходы M08–M13](../../tests/integration/test_mcp_metadata_08_13.py)
и [размер сообщений и Replay M14–M15](../../tests/integration/test_mcp_metadata_14_16.py).
M16 подтверждается полным Quality Gate.

## Видимость правила и первичного сбоя (Sprint 08.2)

`RecordingStatus` дополнен полями `rule_status` и `failure_category`
в конце со значениями по умолчанию `None`. `RecordingService.get_status()`
и `get_status_and_tasks()` возвращают их вместе с прежними полями; оба
метода по-прежнему проверяют право `read` внутри сервиса. Свободные
тексты, причины правила, история, активное окно, параметры определения,
пути и имена исключений не публикуются. В MCP эти поля доступны только
в расширенном ответе `get_status` при `--diagnostic-metadata`, а в Replay
отсутствуют.

`rule_status` — это результат разрешения правила в каталоге текущего
запуска: `disabled`, `unavailable` или `ready`. До создания
`DiagnosticCapture` он равен `None`, затем сохраняется один раз из
снимка capture до работы с писателем. В `idle` — `None`; в `starting`
зависит от готовности capture; в `running` обязателен; при штатном
завершении и после него сохраняется; при отказе до capture остаётся
`None`. Отключение задачи не меняет `ready`. Новый `RecordingRun` начинает
собственный цикл с `None`, а отклонённая команда до создания запуска
не меняет статус последнего запуска.

`failure_category` заполняется только для `failed` и равен категории
первичного исключения текущего запуска. Категория устанавливается по
месту возникновения именно этого объекта исключения, без анализа класса,
текста, `archive_status`, `_storage_error` или последней ошибки:

| Источник | Категория |
|---|---|
| `discover` до возврата каталога | `discovery` |
| Отказ во время сбора, включая потерю соединения при опросе | `collection` |
| Открытие писателя (`__aenter__`), `start_session`, `append_poll`, `append_revision`, `finish_session`, `mark_incomplete` | `storage` |
| Неустановленное происхождение: подготовка после discovery до capture, очистка владельца или закрытие писателя без установленной причины | `unknown` |

Исключение не заменяется и не оборачивается. Вторичные ошибки при
завершении только добавляют заметки к первичному исключению (`add_note`)
и не меняют его категорию. Потеря транспорта с последующим отказом
записи этого результата даёт `collection` даже при `incomplete` архиве;
первичный отказ записи с последующим отказом `mark_incomplete` даёт
`storage`. Ошибка одной попытки опроса, `busy`, отказ в правах, неверная
конфигурация и штатная отмена сами по себе категорию не назначают.
Отдельная ошибка закрытия без установленного источника — только `unknown`.

### Пустая страница событий через сервис (M18)

`get_events()` сервиса доступен только для последней закрытой записи
с `archive_status="finalized"`. Если запись ещё активна, `failed` без
`finalized` или архив `incomplete`, метод возвращает
`RuntimeError("archive_unavailable")` — это ошибка доступа, а не пустая
страница. Для финализированного архива пустая страница допустима:

1. `get_status()` (или `get_status_and_tasks()`) даёт `session_id`, `state`,
   `archive_status` и `rule_status` независимо. Не смешивайте два запуска
   и не считайте ошибку чтения пустой страницей.
2. При пустом результате с фильтром повторите
   `get_events(session_id, parameter_id=..., from_trigger_sequence=0, limit=50)`.
   Появившиеся записи означают, что исходная граница курсора исключала их.
3. При пустом результате от `0` с фильтром повторите
   `get_events(session_id, from_trigger_sequence=0, limit=1)` без фильтра.
   Появившееся событие означает отсутствие совпадений с фильтром.
4. При пустой базовой странице используйте `rule_status`: `disabled` и
   `unavailable` фиксируют отсутствие применимого правила, `ready`
   допускает только вывод «в доступном архиве нет сохранённых событий».
   Утверждение о непересечённом пороге требует полной контролируемой
   выборки с подходящими значениями, известным правилом и без пропусков.
   При `failed`, неполном покрытии или пустом расписании вывод
   ограничивается наблюдаемым; отсутствие событий не доказывает
   исправность автомобиля.

Примеры результатов: `failed` с `archive_status="finalized"` и
`failure_category="collection"` означает доступный завершённый префикс
неуспешной сессии; `failed` с `archive_status="incomplete"` и
`failure_category="storage"` не даёт читать архив ни через MCP, ни через
сервис. Ответ `stop_logging` со `state="failed"` — это состояние записи,
а не ошибка вызова; ошибка команды приходит как `isError` и категорию
не сообщает.

Проверки сервиса и MCP: [M17–M18](../../tests/integration/test_mcp_visibility_rule.py),
[M19](../../tests/integration/test_mcp_visibility_failures.py),
[M20](../../tests/integration/test_mcp_visibility_compat.py) и
[схемы](../../tests/unit/test_mcp_visibility_models.py).
