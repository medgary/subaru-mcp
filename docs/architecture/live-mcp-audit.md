# Live MCP: аудит текущего пути и разрывов (Sprint 09)

**Sprint 09 закрыт.** Аудит отражает исходную реализацию на указанной ниже базе,
автомобиль не использовался. В документе отдельно обозначены проверенные
факты текущего кода, исторические материалы и предложения.

**База проверки:** репозиторий `subaru-mcp`, ветка `master`, SHA
`9738a14223fda375d87e5d587899b09cc4d94808` (30.12.2026). Перед работой
отслеживаемое дерево и индекс были чисты; существующие невнесённые в индекс
документы владельца не изменялись. Номера строк обычных файлов относятся к
указанному SHA. Новые документы Sprint 09 являются рабочей копией и в SHA не
входят.

**Проектные документы Sprint 09:**

- [ADR-0004, утверждённые решения](../decisions/0004-live-mcp.md),
- [контракт Live MCP](../specs/live-mcp.md);
- [сценарии, негативные проверки и переход](../architecture/live-mcp-validation.md).

Документ является точкой входа в проект. Локальный отчёт исполнителя для
независимого ревью намеренно не входит в проектную навигацию.

### 1.1. Статусы источников: принятое, предложенное, историческое

В этой базе формальные статусы ADR не одинаковы и не переписываются Sprint 09:
[ADR-0001](../decisions/0001-architecture.md#L3) имеет статус «предложено,
ожидает утверждения», [ADR-0002](../decisions/0002-ssm2-transport.md#L3) —
«предлагаемое техническое решение», [ADR-0003](../decisions/0003-romraider-import.md#L3)
— «proposed». При этом [ROADMAP.md:56–62](../../ROADMAP.md#L56-L62) фиксирует
завершение и приёмку этапов 2–8, а [SPEC.md:20–25](../../SPEC.md#L20-L25) —
требования владельца F12–F17. Для этого проекта принятыми ограничениями
считаются проверенные и принятые результаты этапов, SPEC, AGENTS и
зафиксированные контракты QA/MCP; формальное повышение статуса старых ADR не
предполагается. Предложения Sprint 09 не становятся требованиями до
решения владельца.

[Аудит Sprint 07](diagnostic-capabilities-audit.md#L8-L14) построен на
историческом SHA `9d870029f2dee81d86b5ce89a8f2b222581e19bf`; его выводы и
номера строк используются только как исторический контекст и перепроверены
по текущему коду там, где на него есть ссылки. QA-01/QA-02 подтверждают
отдельные аппаратные операции, но не являются постоянным разрешением на Live.

## 1. Что именно проверено

Проверка выполнена только чтением локальных файлов и запуском локальных
команд, не открывающих сеть. Не запускались MCP с реальным адаптером,
`hardware`, `hardware_qa02`, probe, симулятор по сети и аппаратные CLI.
Полный Quality Gate в Sprint 09 не запускался. Утверждения о тестах ниже —
ссылки на существующие тесты и их назначение, а не заявление о новом запуске.

Источники фактического состояния:

- [SPEC.md](../../SPEC.md), строки 20–35: требования F12–F17 и прямое указание,
  что реального автомобиля в MCP пока нет;
- [ROADMAP.md](../../ROADMAP.md), раздел этапов: границы Sprint 09–14 и QA-03B;
- [mcp-stdio.md](../specs/mcp-stdio.md), строки 25–84 и 414–461: описанный и
  проверенный контракт MCP;
- [agent-context.md](agent-context.md), строки 9–68: последовательность stdio,
  EOF и отсутствие отмены;
- [simulator-recording.md](../specs/simulator-recording.md): семантика
  `RecordingService`;
- [replay.md](../specs/replay.md): чтение только выбранного архива;
- [HARDWARE-QA-01-RESULTS.md](../../HARDWARE-QA-01-RESULTS.md) и
  [HARDWARE-QA-02-RESULTS.md](../../HARDWARE-QA-02-RESULTS.md): измеренные
  аппаратные факты;
- [hardware-cli.md](../specs/hardware-cli.md) и
  [hardware-qa02.md](../specs/hardware-qa02.md): фактические контракты
  аппаратных CLI.

## 2. Фактический путь запроса

В проверенной версии существуют два независимых пути к диагностическим данным.

```text
python -m subaru_mcp.mcp
  └─ argparse выбирает ОДИН источник
       ├─ ReplaySession          только SQLite, mode=ro, права только read
       └─ RecordingService       loopback SimulatorServer 127.0.0.1
  └─ Application ── wire.serve ── stdin/stdout MCP

python -m subaru_mcp.hardware
  └─ подготовка одного hardware-qa/1 отчёта
  └─ TcpTransport → ElmDriver → OBD/SSM → JSON, без MCP и без архива

python -m subaru_mcp.hardware_qa02
  └─ одна из пяти фиксированных операций hardware-qa/2
  └─ TcpTransport → ElmDriver → SSM2 CAN → JSON, без MCP и без архива
```

Основания: [__main__.py](../../src/subaru_mcp/mcp/__main__.py#L99-L185) создаёт
только Replay или запись симулятора; [discover](../../src/subaru_mcp/recording/_simulator.py#L96-L139)
поднимает `SimulatorServer` и подключается к `127.0.0.1`; отдельные CLI
создают TCP-транспорт напрямую
([hardware/cli.py](../../src/subaru_mcp/hardware/cli.py#L87-L104),
[hardware_qa02/cli.py](../../src/subaru_mcp/hardware_qa02/cli.py#L87-L98)).
Автомобиль в MCP сейчас не подключён ни одним путём.

### 2.1. Режимы запуска и права

| Режим | Что создаёт сервер | Права | Источник данных | Особенности |
|---|---|---|---|---|
| Replay | `ReplaySession` | принудительно только `read` | явно выбранный файл и `session_id` | `mode=ro`; незавершённый архив только с локальным `--allow-incomplete`; диагностические метаданные принудительно выключены |
| Simulator OBD/SSM | `RecordingService` + встроенный `SimulatorProfile` | только перечисленные в локальном `--allow` | loopback-симулятор | без непустого `--allow` запуск отклоняется [парсером](../../src/subaru_mcp/mcp/__main__.py#L137-L139). Список инструментов [фильтруется по правам](../../src/subaru_mcp/mcp/application.py#L128-L130), без `read` `get_status` скрыт; без `control` запуск запрещён |

Локальные аргументы задают источник, путь архива, права и необязательные
сценарии ([__main__.py:103–185](../../src/subaru_mcp/mcp/__main__.py#L103-L185)).
MCP-клиент не передаёт путь, endpoint, адрес, права или сырую команду. Это
проверено отказом полей в
[test_a17_access](../../tests/integration/test_mcp_stdio.py#L193-L226) и
отсутствием TCP при отклонённых вызовах в
[test_a17_rejections_never_open_transport](../../tests/integration/test_mcp_stdio.py#L229-L274).

Права на инструменты заданы в
[`TOOLS`](../../src/subaru_mcp/mcp/models.py#L314-L363), а допустимость вызова
повторно проверяется в
[`Application.call`](../../src/subaru_mcp/mcp/application.py#L238-L245). Пять
инструментов требуют `read`, два — `control`, один — `configure`. `tools/list`
содержит только разрешённые правами инструменты
([application.py:128–130](../../src/subaru_mcp/mcp/application.py#L128-L130),
[wire.py:163–170](../../src/subaru_mcp/mcp/wire.py#L163-L170)). Неизвестное имя
инструмента — ошибка JSON-RPC `-32602`; известный, но запрещённый — результат
инструмента с `isError: true` и текстом `forbidden`.

### 2.2. Восемь фактических инструментов

Ниже — текущие строгие модели, а не примеры из обсуждений. Все модели запрещают
лишние поля и явный `null` в аргументах
([models.py:34–35](../../src/subaru_mcp/mcp/models.py#L34-L35),
[models.py:173–180](../../src/subaru_mcp/mcp/models.py#L173-L180)). Индексы,
ревизии и счётчики передаются десятичными строками; значение измерения —
объект `{"type":"integer","value":"..."}` или `{"type":"real","value":...}`.

| Инструмент | Право | Вход | Выход | Фактические ограничения |
|---|---|---|---|---|
| `get_capabilities` | `read` | `{}` | `mode` (`replay` или `simulator`), `discovered`, `operations`, `parameters`, `limits`, `archive_status` | Для Replay параметры имеют статус `historical`; для симулятора — `supported/unsupported/unknown`. Без `--diagnostic-metadata` причины не передаются |
| `get_status` | `read` | `{}` | `session_id`, `protocol`, `state`, `revision`, `pending`, `committed_revision`, `committed_polls`, `archive_status` | Состояния: `idle/starting/running/stopping/stopped/failed/open/incomplete`. Replay возвращает историческое состояние, а не новый сбор |
| `query_samples` | `read` | `session_id`, `from_sequence="0"`, необязательный `parameter_id`, `limit=50` | `SamplePage`: `archive_status`, `next_key`, `items` | `limit` 1–100; для `RecordingService` доступ только после `finalized`; сырые данные не возвращаются |
| `get_events` | `read` | `session_id`, `from_trigger_sequence="0"`, необязательный `parameter_id`, `limit=50` | `EventPage` | То же ограничение finalized; событий нет при отсутствии правила или срабатывания |
| `get_stats` | `read` | `session_id`, `from_sequence`, `to_sequence` | `archive_status`, `start_ns`, `end_ns`, массив метрик | Включительный диапазон 1–10000 (`to < from` и больший размер отклоняются; инвертированный диапазон приходит как `invalid_profile`); `age_ns` считается от конца диапазона; для finalized-записи |
| `start_logging` | `control` | только `profile_id` | новый `session_id`, `state` (`running/stopping/stopped/failed`) | Только симулятор; ждёт discovery и запуск; фиксированный профиль должен совпасть с `local`; конкурентный запуск — `busy` |
| `stop_logging` | `control` | `session_id` | `state` (`stopped/failed`), `archive_status` | Ждёт завершения текущего опроса, финализации и освобождения ресурсов; повтор с последним ID безопасен |
| `configure_logging` | `configure` | `session_id`, `expected_revision`, `overrides` 1–32 | `accepted`, `revision` | Требует `running`, точное совпадение ревизии и отсутствие другого pending-пакета; `accepted` подтверждает только приём, не применение |

Схемы: [models.py:43–106](../../src/subaru_mcp/mcp/models.py#L43-L106),
[models.py:165–312](../../src/subaru_mcp/mcp/models.py#L165-L312).
Привязка операций к правам и фактическая диспетчеризация —
[models.py:314–363](../../src/subaru_mcp/mcp/models.py#L314-L363) и
[application.py:238–341](../../src/subaru_mcp/mcp/application.py#L238-L341).

Фактическая семантика `start_logging` и `configure_logging` важна для Live:

1. `start_logging` вызывает `RecordingService.start_logging(profile_id)` и ждёт
   готовности запуска. До возврата `session_id` клиент не может остановить
   запуск или узнать промежуточное состояние через stdio
   ([application.py:254–259](../../src/subaru_mcp/mcp/application.py#L254-L259),
   [service.py:147–184](../../src/subaru_mcp/recording/service.py#L147-L184)).
2. `configure_logging` выполняет синхронную проверку всего пакета, но не меняет
   расписание сразу. `expected_revision` должен точно совпадать с текущей
   применённой ревизией; иначе — `revision_conflict`. Пока пакет ожидает
   границы опроса, повторный пакет получает `busy`
   ([service.py:186–217](../../src/subaru_mcp/recording/service.py#L186-L217)).
3. Пакет применяется только после завершения предыдущего опроса, записи и
   callback. Ревизия увеличивается только при фактическом изменении набора
   задач; эквивалентный пакет снимает `pending`, но не создаёт новую ревизию
   ([loop.py:162–199](../../src/subaru_mcp/collector/loop.py#L162-L199)).
4. `revision` в ответе `configure_logging` — это текущая база, а не обещание
   будущего номера. Нужно различать `revision`, `pending` и
   `committed_revision`: тест фиксирует состояния до и после границы
   [m09/m10](../../tests/integration/test_mcp_metadata_08_13.py#L68-L105), а
   тест конфликта и вложенных лимитов —
   [test_a17_live_tools_and_nested_limits](../../tests/integration/test_mcp_stdio.py#L277-L318).
5. `stop_logging` и `stop_monitoring` в будущем Live не могут слепо повторять
   эту блокирующую семантику: если остановка ждёт зависший ввод-вывод, stdio
   не прочитает следующие кадры. Это один из разрывов, а не свойство, которое
   следует копировать в Live без изменения контракта.

Текущий стандарт — MCP `2025-11-25`, один JSON-RPC 2.0 объект на строку,
предел 256 КиБ и строгий JSON без дублей и нечисловых констант
([wire.py:14–21,72–113](../../src/subaru_mcp/mcp/wire.py#L14-L21),
[mcp-stdio.md:25–38](../specs/mcp-stdio.md#L25-L38)). Текущие лимиты —
100 элементов страницы, 10 000 опросов статистики, 32 задачи, 32 override,
0,1–20 Гц на задачу и 50 Гц суммарно
([models.py:43–51](../../src/subaru_mcp/mcp/models.py#L43-L51),
[models.py:194–201](../../src/subaru_mcp/mcp/models.py#L194-L201)). Это
лимиты симулятора и Replay, а не разрешение на реальный автомобиль.

### 2.3. Диагностические метаданные, сценарии и виртуальное время

`--diagnostic-metadata` — локальный флаг симулятора. Он расширяет только
`get_status` полями `active_tasks`, `rule_status`, `failure_category` и
`get_capabilities` полем `reason_code`
([models.py:60–162](../../src/subaru_mcp/mcp/models.py#L60-L162),
[application.py:150–183,213–236](../../src/subaru_mcp/mcp/application.py#L150-L183)).
Снимок `revision`, `pending`, `active_tasks` берётся одним вызовом сервиса
([service.py:88–111](../../src/subaru_mcp/recording/service.py#L88-L111)). Для
Replay флаг принудительно выключен, а штатный режим не получает новых ключей
([application.py:114–127](../../src/subaru_mcp/mcp/application.py#L114-L127)).
Причина доступности (`reason_code`) — сведения о маске и состоянии, а не
диагноз датчика.

Сценарии `--scenario`, `--scenario-step` и `--trigger` существуют только у
симулятора. Без новых флагов поведение прежнее: `healthy`, шаг 0, правило
отсутствует. Встроенные профили:

- OBD: один профиль `local` с параметрами `rpm`, `load`, `coolant`;
- SSM: `roughness_1`…`roughness_4`;
- `unsupported_parameter` убирает четвёртый SSM-параметр из начального профиля;
- для OBD допустим только сценарий `healthy`, остальные отклоняются; SSM-сценарии
  имитируют наблюдения, не являющиеся DTC или нормативами
  ([__main__.py:30–91](../../src/subaru_mcp/mcp/__main__.py#L30-L91),
  [mcp-stdio.md:276–337](../specs/mcp-stdio.md#L276-L337)).

Виртуальное время симулятора привязано к номеру опроса и не меняет UTC,
монотонное время или статистику. Это нельзя переносить в Live как шкалу
реального времени
([mcp-stdio.md:383–405](../specs/mcp-stdio.md#L383-L405)).

### 2.4. Текущие ограничения stdio и отмены

`serve` читает и обрабатывает один кадр, дожидается ответа и только затем
читает следующий ([wire.py:218–228](../../src/subaru_mcp/mcp/wire.py#L218-L228)).
Текущий `Endpoint.process` обрабатывает из уведомлений только
`notifications/initialized`; `notifications/cancelled` не отменяет уже принятый
вызов ([wire.py:123–131](../../src/subaru_mcp/mcp/wire.py#L123-L131)).
Следствия подтверждены документом и реальным дочерним процессом:

- `get_status` не может увидеть `starting` во время удерживаемого
  `start_logging`;
- `stop_logging` не может прервать незавершённый старт;
- закрытие stdin не отменяет уже принятый вызов;
- EOF штатно завершает контекст источника, но не является командой остановки
  для агента
  ([agent-context.md:9–39](agent-context.md#L9-L39),
  [test_m26_1](../../tests/integration/test_mcp_final_08.py#L697-L700)).

Ошибка инструмента (`result.isError`) и состояние сессии — разные факты.
Причина первичного сбоя может быть доступна только через отдельный
`get_status`, если инструмент разрешён и включён в `tools/list`. Сервер не
перезапускает сбор, не повторяет опросы и не переключает протокол автоматически
([agent-context.md:41–58](agent-context.md#L41-L58)). Ручной новый запуск после
`failed` технически возможен только как новый явный вызов с новым
`session_id`; модель не должна делать его без решения владельца.

### 2.5. Replay и симулятор: что можно использовать повторно

Replay открывает SQLite только для чтения и проверяет порядок опросов,
непрерывность sequence и монотонного времени. Он не создаёт транспорт,
писатель или симулятор; для незавершённого префикса нужен явный
`allow_incomplete` ([replay/session.py:139–248](../../src/subaru_mcp/replay/session.py#L139-L248),
[storage/_snapshot.py:31–46](../../src/subaru_mcp/storage/_snapshot.py#L31-L46),
[test_replay.py:50–98](../../tests/integration/test_replay.py#L50-L98),
[test_replay.py:434–445](../../tests/integration/test_replay.py#L434-L445)).

Важная для Live граница: `RecordingService` открывает архив для чтения только
после завершения записи и статуса `finalized`
([service.py:250–255](../../src/subaru_mcp/recording/service.py#L250-L255)).
Во время активного мониторинга через MCP нельзя получить уже подтверждённые
строки текущей сессии. Это не свойство SQLite, а ограничение сервисного
контракта, которое придётся снять отдельным Live-путём, не меняя Replay.

Симулятор использует тот же `DiagnosticSessionOwner`,
`TelemetryCollectionLoop`, `DiagnosticCapture` и `SessionRecorder`, что и
перспективный Live. Именно эта часть пригодна для повторного использования.
При этом `RecordingService` привязан к `SimulatorProfile`, loopback-адресу и
синтетическим `SIM`/`VIRT1`; его профиль и права не являются Live-допуском
([_simulator.py:28–139](../../src/subaru_mcp/recording/_simulator.py#L28-L139)).

### 2.6. Аппаратные CLI и их фактическая область

`python -m subaru_mcp.hardware` выполняет ровно одну операцию `hardware-qa/1`:
`inventory`, `snapshot` или `ssm-id`. Он сам создаёт `TcpTransport`, читает
B.json, проверяет B.json/identity, формирует отчёт и публикует его; MCP и
SQLite-архив в этом пути не участвуют
([hardware/cli.py:87–104](../../src/subaru_mcp/hardware/cli.py#L87-L104),
[hardware-cli.md:19–56](../specs/hardware-cli.md#L19-L56)).
`python -m subaru_mcp.hardware_qa02` выполняет одну из пяти фиксированных
операций `hardware-qa/2`, использует закрытый каталог из восьми SSM-определений,
один `ElmDriver`, один `SsmClient` и абсолютный дедлайн 60 секунд
([hardware_qa02/cli.py:85–98](../../src/subaru_mcp/hardware_qa02/cli.py#L85-L98),
[hardware_qa02/profiles.py:46–62](../../src/subaru_mcp/hardware_qa02/profiles.py#L46-L62),
[hardware_qa02/catalog.py:43–157](../../src/subaru_mcp/hardware_qa02/catalog.py#L43-L157)).

Оба CLI проверяют адаптер, протокол/идентичность и право до первого чтения
параметра, сохраняют частичный результат и различают первичную ошибку и ошибку
очистки. QA-02 дополнительно проверяет identity и capability bits до первого
`A8` ([hardware_qa02/runner.py:88–133](../../src/subaru_mcp/hardware_qa02/runner.py#L88-L133),
[hardware-qa02.md:119–130](../specs/hardware-qa02.md#L119-L130)). Эти
инварианты нужно сохранить в Live, но их реализация в CLI не должна стать
вторым независимым диагностическим сервисом.

### 2.7. Подтверждённые аппаратные факты и их пределы

[HARDWARE-QA-02-RESULTS.md](../../HARDWARE-QA-02-RESULTS.md#L9-L25) фиксирует
следующее (частота в таблице — суммарная по всем ID):

| Серия | Успех | Длительность | p50 | p95 | Максимум | Суммарная частота |
|---|---:|---:|---:|---:|---:|---:|
| HW-10 повтор | 20/20 | 6,84 с | 131,64 мс | 207,14 мс | 212,84 мс | 3,87 Гц |
| HW-11 прогрев | 24/24 | 14,32 с | 108,17 мс | 181,43 мс | 2163,09 мс | 1,73 Гц |
| HW-11 прогретый | 24/24 | 12,72 с | 111,24 мс | 162,88 мс | 182,50 мс | 1,96 Гц |

Первый HW-10 завершился `partial/read/timeout` после 11 успехов: ошибка №12
(p69, третий цикл) — 5005,78 мс при лимите обмена 5 с; восемь чтений не
начаты. Это наблюдение показывает, что один таймаут может оборвать серию и
оставить часть запроса невыполненной; физическая причина не установлена.
Минимальные интервалы стартов в успешных сериях: 250,79 мс для 4 ID,
500,65/500,52 мс для 8 ID. В HW-11 зафиксированы три нулевых Roughness на
цилиндр, а также значения загрузки и топливных коррекций; RPM в HW-11 не
измерялись.

Дополнительные границы:

- `hardware-qa/2` проверил только короткие неподвижные серии SSM2 CAN;
  длительный мониторинг, K-Line, движение и нагрузка не проверялись;
- P52/P53 имеют конфликт преобразования (`x/32` против `x*32`); до его
  разрешения физический ток в мА недопустим;
- P48–P51 подтверждены только офлайн по флагам, но не измерены на автомобиле;
  AVCS не читался;
- для OBD отдельный снимок после прогрева дал 12/12 за 4,11 с, но он
  разновременный с SSM и не образует синхронную выборку
  ([HARDWARE-QA-02-RESULTS.md:27–44](../../HARDWARE-QA-02-RESULTS.md#L27-L44)).

## 3. Разрывы между текущим состоянием и F12–F17

Требования F12–F17 находятся в [SPEC.md:20–35](../../SPEC.md#L20-L35).

| ID | Что требуется | Что есть сейчас | Разрыв, который должен закрыть Sprint 10–14 |
|---|---|---|---|
| F12 | Локальный владелец задаёт профиль, режим, права, срок и бюджет; LLM не расширяет их; отказ до отправки не создаёт запросов | В MCP есть только права `read/control/configure` и профиль симулятора; локальный CLI имеет свои подтверждения, но не является MCP-допуском | Нет локального Live-профиля/мандата, привязанного к автомобилю, протоколу, операциям, сроку и бюджету; нет проверки отзыва и исчерпания перед каждым запросом |
| F13 | Поиск по ID/имени/группе, единицы, источник, статусы и причины; маска, формула, допуск и измерение раздельно | Каталог MCP перечисляет только параметры профиля, а `reason_code` доступен лишь в расширенном симуляторе; поиск по имени/группе отсутствует | Нет единого каталога, групп, версии, происхождения и устойчивого поиска; нет явных ортогональных статусов |
| F14 | Ограниченный снимок, полный preflight, повторная проверка перед каждой отправкой, сохранение успехов/ошибки/остатка | В MCP нет универсального снимка; CLI QA-02 имеет фиксированный план и не является MCP-инструментом | Нет `read_parameters`, плана снимка, операции с частичным результатом и повторной проверки допуска перед каждым запросом |
| F15 | Динамическая смена состава, приоритетов и частот с ревизией; сервер сам ограничивает длительность и объём | Есть `configure_logging` с ревизией и pending для симулятора; лимиты 32 задачи/20 Гц/50 Гц относятся к симулятору | Нет Live-владельца сессии, независимого дедлайна/бюджета, безопасных Live-лимитов и защиты от гонки snapshot с мониторингом |
| F16 | AVCS + Roughness, затем топливные коррекции без изменения кода/перезапуска MCP | Реальный автомобиль в MCP отсутствует; AVCS в каталогах проекта отсутствует; есть только отдельные CLI | Нет Live-пути, AVCS-определений, допуска кандидатов и сквозного сценария на общих инструментах |
| F17 | Локальное происхождение, версии реестра/профиля, качество, окно и исход остановки | SQLite v1 хранит сессию, ревизии, опросы и события; версии каталога/допуска и исход очистки не моделируются | Нет Live-архива с версиями каталога/допуска, причиной первичного сбоя и отдельным исходом очистки; MCP-выдача не различает stale без вычисления возраста |

Дополнительные системные разрывы:

1. **Модель состояний.** Текущие состояния записи (`idle/starting/running/...`)
   не описывают разрешение, TCP-соединение, идентификацию, готовность и
   снимок как отдельные шаги. Для Live нужна модель с явными переходами и
   отдельным исходом очистки.
2. **Доступность данных во время записи.** Текущий `RecordingService` отдаёт
   чтение только после `finalized`; для интерактивного исследования нужны
   подтверждённые страницы активной сессии и честная маркировка `open`.
3. **Отмена.** В текущем stdio нельзя получить отмену во время удерживаемого
   вызова. Синхронный путь не подходит для сетевого Live без изменения
   диспетчеризации.
4. **Единственный владелец.** Внутри процесса `SsmClient` и цикл имеют один
   транспорт, но между несколькими процессами MCP нет общего lease endpoint.
   Нужен локальный владелец соединения и межпроцессная защита от второго
   подключения к тому же адаптеру.
5. **Приватность.** Сырые кадры и идентификаторы не должны попадать в MCP;
   текущие CLI сохраняют rich-отчёт с идентичностью локально. Для Live нужна
   отдельная модель хранения и выдачи: только разрешённые поля, без endpoint,
   VIN, ROM, адресов и локальных путей.

## 4. Матрица повторного использования

Решения ниже — предложения Sprint 09. «Повторно» означает использование
существующего интерфейса; «обернуть» — новые проверки/контракт вокруг него;
«не использовать» — сознательный отказ от прямого переноса.

| Слой и существующий интерфейс | Подтверждение | Что отсутствует для Live | Решение |
|---|---|---|---|
| `TcpTransport` и его таймауты | [transport/tcp.py](../../src/subaru_mcp/transport/tcp.py), [test_tcp_transport.py](../../tests/unit/test_tcp_transport.py) | Нет привязки к grant, разрешённому endpoint и общему lease | Повторно использовать транспорт только через Live-владельца; endpoint берётся из локального профиля |
| `ElmDriver` | [elm/driver.py](../../src/subaru_mcp/elm/driver.py), [test_elm_driver.py](../../tests/unit/test_elm_driver.py) | Нет отмены между байтами, нет Live-проверки разрешения | Повторно использовать как единственного владельца запроса; не давать ему сетевой API наружу |
| `ObdClient` и `SsmClient` | [obd/client.py](../../src/subaru_mcp/obd/client.py), [ssm/client.py](../../src/subaru_mcp/ssm/client.py), [test_obd_client.py](../../tests/unit/test_obd_client.py), [test_ssm_read_permissions.py](../../tests/integration/test_ssm_read_permissions.py) | `require_definition` проверяет identity/policy, но не срочность grant и операцию | Обернуть in-process адаптером; оставить `require_definition` в сервисе. Под lock [ElmDriver](../../src/subaru_mcp/elm/driver.py#L151-L175) проверить команду, владельца, поток и поколение. Добавить проверку актуального допуска после ожиданий до [записи TCP](../../src/subaru_mcp/transport/tcp.py#L77-L84) для обоих протоколов |
| OBD capability evidence, resolver и PID | [obd_resolver.py](../../src/subaru_mcp/registry/obd_resolver.py), [obd/evidence.py](../../src/subaru_mcp/obd/evidence.py), [obd/pids.py](../../src/subaru_mcp/obd/pids.py), [test_obd_resolver.py](../../tests/unit/test_obd_resolver.py), [test_obd_capability_evidence.py](../../tests/unit/test_obd_capability_evidence.py), [test_obd_pids.py](../../tests/unit/test_obd_pids.py) | `ObdClient.read` проверяет только известность PID в `PID_LENGTHS`, но не бит поддержки; единой Live-политики «свежая карта + resolver перед каждой отправкой» нет | Live обязан получать свежую битовую карту, применять `resolve_obd` в preflight и перед отправкой; `unknown/unsupported` не читать |
| Аппаратный OBD-каталог | [hardware/obd.py](../../src/subaru_mcp/hardware/obd.py), [test_hardware_cli_obd.py](../../tests/unit/test_hardware_cli_obd.py) | Собственные `OBD_PARAMETERS`, allowlist и snapshot-проверки не являются общим реестром | Не переносить в Live; сохранить как часть контрольного CLI; Live использует единый реестр Sprint 10 и `resolve_obd` |
| SSM capability resolver и `SsmReadPolicy` | [ssm_resolver.py](../../src/subaru_mcp/registry/ssm_resolver.py), [ssm/policy.py](../../src/subaru_mcp/ssm/policy.py), [test_ssm_resolver.py](../../tests/unit/test_ssm_resolver.py), [test_ssm_read_permissions.py](../../tests/integration/test_ssm_read_permissions.py) | Нет общего каталога групп, версии, различения «определение/формула/допуск», нет допуска калибровочных кандидатов | Расширить контракт каталога в Sprint 10; существующие exact-match и capability checks сохранить |
| Создание SSM-транспорта и внедрение policy | [ssm/factory.py](../../src/subaru_mcp/ssm/factory.py), [hardware/ssm.py](../../src/subaru_mcp/hardware/ssm.py), [test_ssm_factory_tcp.py](../../tests/integration/test_ssm_factory_tcp.py), [test_ssm_read_permissions.py](../../tests/integration/test_ssm_read_permissions.py) | `policy` необязателен; аппаратная SSM-ветка вызывает только `initialize` и передаёт `policy=None`, поэтому `_permitted` пуст и любое чтение адреса запрещено (fail-closed) | Live всегда создаёт транспорт с явным `SsmReadPolicy` и сохраняет `SsmClient.require_definition`; `None` для чтения недопустим |
| `ParameterDefinition` / `ResolvedParameterCatalog` | [registry/model.py](../../src/subaru_mcp/registry/model.py), [resolved_catalog.py](../../src/subaru_mcp/registry/resolved_catalog.py), [test_resolved_catalog.py](../../tests/unit/test_resolved_catalog.py) | Нет групп, версии каталога, происхождения в wire-модели | Хранить как внутреннюю основу; не смешивать с моделью ответа MCP |
| Планировщик и коллектор | [scheduler/selection.py](../../src/subaru_mcp/scheduler/selection.py), [collector/loop.py](../../src/subaru_mcp/collector/loop.py), [collector/executor.py](../../src/subaru_mcp/collector/executor.py), [collector/failure.py](../../src/subaru_mcp/collector/failure.py), [test_priority_selection.py](../../tests/unit/test_priority_selection.py), [test_polling_schedule.py](../../tests/unit/test_polling_schedule.py), [test_collection_loop.py](../../tests/unit/test_collection_loop.py), [test_failure_aware_loop.py](../../tests/unit/test_failure_aware_loop.py) | Действующий `can_continue` продолжает OBD после `NO DATA` при `session_valid=True`; Live по умолчанию обязан остановиться (§6.4 и T-F07). Лимиты simulator 32/20/50; нет Live-бюджета, min start pacing и отмены операции | Повторно использовать fixed-rate/граничную семантику, но политику `NO_DATA` заменить явной Live-политикой остановки; без догоняющих запросов и без наследования автоматического продолжения |
| Конфигурация, deadline и overload планировщика | [configuration.py](../../src/subaru_mcp/scheduler/configuration.py), [deadline.py](../../src/subaru_mcp/scheduler/deadline.py), [overload.py](../../src/subaru_mcp/scheduler/overload.py), [test_polling_configuration.py](../../tests/unit/test_polling_configuration.py), [test_deadline_management.py](../../tests/unit/test_deadline_management.py), [test_overload.py](../../tests/unit/test_overload.py) | Нет Live-бюджета и min-start; patch-семантика override и отсутствие догоняющих слотов живут здесь, а не в перечисленных выше файлах | Задать Live-policy поверх алгоритмов; `advance_deadline` и merge overrides использовать явно, а не подменять только `loop.py` |
| `DiagnosticSessionOwner` | [collector/owner.py](../../src/subaru_mcp/collector/owner.py), [test_session_owner.py](../../tests/unit/test_session_owner.py) | Нет состояний admission/TCP/identify/snapshot вне цикла | Обернуть в Live-супервизор; one-shot и очистку с первичной ошибкой сохранить |
| `SessionRecorder` и SQLite v1 | [storage/recording.py](../../src/subaru_mcp/storage/recording.py), [storage/_database.py](../../src/subaru_mcp/storage/_database.py), [test_sqlite_persistence.py](../../tests/integration/test_sqlite_persistence.py), [test_sqlite_recording_tcp.py](../../tests/integration/test_sqlite_recording_tcp.py) | Нет Live-происхождения, версии каталога/мандата, snapshot-части и исхода очистки | Не менять v1; для Live предложить отдельный формат/таблицы с обратно совместимым чтением v1 |
| `TelemetrySample`, `TelemetryFailure`, `DiagnosticCapture` | [telemetry/model.py](../../src/subaru_mcp/telemetry/model.py), [quality.py](../../src/subaru_mcp/telemetry/quality.py), [test_telemetry_quality.py](../../tests/unit/test_telemetry_quality.py), [test_diagnostic_capture.py](../../tests/unit/test_diagnostic_capture.py) | Нет freshness в выборке; смысл «0» и «нет данных» уже различаются | Использовать как значения/качество; freshness вычислять отдельно в Live-статусе и не менять сохранённое наблюдение |
| `ReplaySession` | [replay/session.py](../../src/subaru_mcp/replay/session.py), [test_replay.py](../../tests/integration/test_replay.py) | Не читает активный писатель; `allow_incomplete` только локальный флаг | Оставить без изменений для Replay; Live-запросы реализовать отдельным сервисом чтения подтверждённых записей |
| `mcp.Application`, `wire.py`, модели инструментов | [application.py](../../src/subaru_mcp/mcp/application.py), [wire.py](../../src/subaru_mcp/mcp/wire.py), [models.py](../../src/subaru_mcp/mcp/models.py), [test_mcp_stdio.py](../../tests/integration/test_mcp_stdio.py), [test_mcp_visibility_models.py](../../tests/unit/test_mcp_visibility_models.py) | Нет Live-состояний, Live-прав и новых инструментов | Сохранить восемь инструментов и их тесты; добавить версионируемый Live-контракт и отдельный диспетчер |
| `RecordingService` и симулятор | [recording/service.py](../../src/subaru_mcp/recording/service.py), [_simulator.py](../../src/subaru_mcp/recording/_simulator.py), [test_recording_service.py](../../tests/integration/test_recording_service.py) | Профиль только симулятора, нет реального драйвера и внешнего допуска | Не расширять его полномочия; сохранить как регрессионный источник |
| `hardware` CLI (`hardware-qa/1`) | [hardware/cli.py](../../src/subaru_mcp/hardware/cli.py), [test_hardware_cli_tcp_obd.py](../../tests/integration/test_hardware_cli_tcp_obd.py) и [test_hardware_cli_tcp_ssm.py](../../tests/integration/test_hardware_cli_tcp_ssm.py) | Нет MCP-пути и общего каталога | Сохранить как контрольный и полевой CLI; не обходить его проверки копированием в MCP |
| `hardware_qa02` CLI (`hardware-qa/2`) | [hardware_qa02/runner.py](../../src/subaru_mcp/hardware_qa02/runner.py), [test_hardware_qa02_cli.py](../../tests/integration/test_hardware_qa02_cli.py) | Фиксированные восемь ID, нет групп и динамического профиля | Сохранить как аппаратный контрольный путь; Live должен повторно использовать нижние слои, а не его конкретный план |
| Локальный аппаратный preflight: endpoint, пути, строгий `B.json` | [hardware/config.py](../../src/subaru_mcp/hardware/config.py), [hardware_qa02/config.py](../../src/subaru_mcp/hardware_qa02/config.py), [test_hardware_cli_config.py](../../tests/unit/test_hardware_cli_config.py), [test_hardware_qa02_config.py](../../tests/unit/test_hardware_qa02_config.py) | QA-02 уже импортирует приватные `_parse_host`, `_parse_probe_report`, `_validate_local_path`; для Live не решено, выносить ли чистые проверки в общий API. `B.json` — свидетельство probe, не grant | Чистые проверки canonical endpoint/путей можно вынести и переиспользовать после ревью; сервер Live всё равно строго разбирает собственный store. `B.json` не даёт прав, а публикацию отчётов Live не наследует |
| `RecordingRun.collect/status_and_config` | [реализация](../../src/subaru_mcp/recording/_run.py#L63-L120), [тест](../../tests/unit/test_mcp_metadata_snapshot_service.py#L114) | Зависит от SimulatorProfile. Нет времени допуска и lease | Сохранить наблюдаемость одной записи, создать отдельный LiveSupervisor |
| `SessionLifecycle` | [переходы](../../src/subaru_mcp/collector/lifecycle.py#L13-L63), [тест](../../tests/unit/test_session_lifecycle.py) | Нет фаз идентификации, снимка, grant и очистки | Оставить автомат записи внутри захвата. Строить внешний автомат Live отдельно |
| `Clock`, `ManualClock` | [источники времени](../../src/subaru_mcp/telemetry/clock.py#L19-L33), [тест](../../tests/unit/test_collection_loop.py) | Нужен независимый сдвиг UTC относительно дедлайна | Использовать Clock, расширить тестовый дубль для гонок таймера |
| `SQLiteReader` и архивные модели | [reader](../../src/subaru_mcp/storage/_reader.py#L51), [записи](../../src/subaru_mcp/storage/_records.py#L29-L67), [тест](../../tests/integration/test_replay.py) | В v1 нет связанного результата снимка v2 и истории допуска | Сохранить v1, выделить версионное чтение v2 с выбором сессии владельцем |

### 4.1. Дублирование CLI и риск обхода проверок

Сейчас проверки разбросаны по двум CLI и сервису записи:

- `hardware/cli.py` и `hardware_qa02/cli.py` создают `TcpTransport`, а затем
  вызывают свои `run_operation`
  ([hardware/cli.py:94–104](../../src/subaru_mcp/hardware/cli.py#L94-L104),
  [hardware_qa02/cli.py:87–98](../../src/subaru_mcp/hardware_qa02/cli.py#L87-L98),
  [hardware/runner.py:409–477](../../src/subaru_mcp/hardware/runner.py#L409-L477),
  [hardware_qa02/runner.py:613–672](../../src/subaru_mcp/hardware_qa02/runner.py#L613-L672));
- обе реализации инициализируют адаптер (`ATI`, `ATE0`, `ATL0`, `ATS0`) и
  по-разному проверяют протокол/идентичность
  ([hardware/runner.py:216–288](../../src/subaru_mcp/hardware/runner.py#L216-L288),
  [hardware_qa02/runner.py:136–171](../../src/subaru_mcp/hardware_qa02/runner.py#L136-L171));
- QA-02 проверяет точный каталог и policy до первого чтения, а `hardware`
  использует свой разбор B.json и OBD/SSM-ветки;
- `RecordingService` имеет собственный discovery через loopback и собственные
  права ([recording/_simulator.py:96–139](../../src/subaru_mcp/recording/_simulator.py#L96-L139),
  [recording/service.py:75–77](../../src/subaru_mcp/recording/service.py#L75-L77));
- `hardware/obd.py` хранит собственный `OBD_PARAMETERS` и отдельные
  snapshot-проверки
  ([hardware/obd.py:66–121](../../src/subaru_mcp/hardware/obd.py#L66-L121),
  [hardware/obd.py:308–314](../../src/subaru_mcp/hardware/obd.py#L308-L314));
  это ещё один OBD-каталог рядом с `obd/pids.py` и будущим Sprint 10.

Если Live-адаптер скопирует хотя бы одну из этих последовательностей, появятся
несколько независимых мест, где можно разойтись в проверке endpoint, identity,
capability, адреса или перечня операций. Риск особенно высок для:

1. **Обхода допуска.** MCP-инструмент проверит право на уровне приложения, а
   затем вызовет нижний клиент с произвольным адресом/параметром. Нужны две
   проверки: до плана и непосредственно перед отправкой, причём вторая должна
   выполняться в том же владельце транспорта, что и отправка.
2. **Старых масок после смены ECU.** Успешная маска одного запуска не является
   разрешением для следующего. Новый Live-сеанс обязан заново получить
   identity/capabilities и построить новый план; переиспользование маски из
   архива или прошлого `session_id` запрещается.
3. **Смешения протоколов.** OBD и SSM имеют разные драйверы, инициализацию и
   framing. Один физический адаптер и один владелец не должны одновременно
   обслуживать OBD и SSM; смена протокола — только через завершение сессии и
   новый допуск.
4. **Ложной совместимости.** Нельзя переносить разрешения симулятора
   (`roughness_1…4`, `rpm`, `load`, `coolant`, лимиты 32/20/50) на реальный
   автомобиль. Это разные профили с разными доказательствами.

Предпочтительное направление — вынести общий безопасный нижний контур
(соединение, identity, проверка адреса, единственный in-flight, классификация
ошибок, очистка) в переиспользуемые компоненты и оставить оба CLI как
контрольные оболочки с прежними контрактами. В Sprint 09 это только проект;
код не изменялся.

## 5. Что подтверждает необходимость отдельного Live-адаптера

Текущий `Application` зависит от конкретных классов `ReplaySession` и
`RecordingService`; его ветвление проверяет `isinstance`, а не общий интерфейс
источника ([application.py:105–130,247–341](../../src/subaru_mcp/mcp/application.py#L105-L130)).
`RecordingService` жёстко связан с `SimulatorProfile` и loopback-discovery
([recording/_run.py:63–160](../../src/subaru_mcp/recording/_run.py#L63-L160)).
Поэтому простого добавления флага `--live` недостаточно: нужны как минимум

1. отдельный владелец Live-допуска и состояния;
2. адаптер реального автомобиля без копирования CLI-политик;
3. версионируемая поверхность инструментов, сохраняющая восемь текущих;
4. модель асинхронной операции и отмены, не ломающая последовательный
   Replay/Simulator;
5. формат хранения происхождения и неполных результатов.

Сравнение вариантов и выбранная граница приведены в
[ADR-0004](../decisions/0004-live-mcp.md). Нормативный проект —
в [контракте Live MCP](../specs/live-mcp.md). Будущие сценарии, негативные
проверки и порядок миграции — в
[плане проверки](../architecture/live-mcp-validation.md).
