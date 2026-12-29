# Sprint 06.4 — локальный MCP stdio

## Установка и запуск

Ядро устанавливается командой `python -m pip install .` без MCP.
Для сервера установите `python -m pip install -e ".[mcp]"`. Для разработки
используйте `python -m pip install -e ".[dev]"`, включая тестовые зависимости.

Запускайте модуль из MCP-клиента, передав ему путь к Python и отдельные
аргументы командной строки. Примеры для PowerShell из корня проекта

```powershell
.\.venv\Scripts\python.exe -m subaru_mcp.mcp --archive logs/session.db --session session-1
.\.venv\Scripts\python.exe -m subaru_mcp.mcp --archive logs/simulator.db --simulator obd-can --allow read,control,configure
.\.venv\Scripts\python.exe -m subaru_mcp.mcp --archive logs/simulator.db --simulator obd-can --allow read,control,configure --diagnostic-metadata
```

Первая команда требует существующий доверенный файл и ID сессии.
Для анализа сохранённого префикса явно добавьте `--allow-incomplete`.
Во втором примере каталог logs должен существовать. Режимы симулятора
`obd-can`, `ssm-can`, `ssm-kline` используют встроенный профиль `local`.
Клиент не задаёт путь, транспорт, адрес, права или диагностическую команду.
Запуск процесса сам по себе не запускает сбор.

## Контракт

Поддерживается [MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle).
Проверенная версия [Python SDK](https://pypi.org/project/mcp/1.30.0/) — 1.30.0
(MIT). SDK используется для моделей и клиентской проверки. Чтение кадров
и последовательная диспетчеризация реализованы в [wire.py](../../src/subaru_mcp/mcp/wire.py)
для ограничения байтов до декодирования. На stdin и stdout передаётся
по одному объекту JSON-RPC 2.0 в UTF-8 на строку. Версия должна совпадать.
После initialize обязательно уведомление notifications/initialized.
Если передано поле `params._meta`, оно должно быть объектом.
Поле `progressToken` принимает строку или целое число. При ошибке
в этих метаданных уведомление не завершает инициализацию, а запрос
отклоняется до вызова инструмента.
Закрытие stdin завершает контекст источника.

| Право | Инструменты | Действие |
|---|---|---|
| read | get_capabilities, get_status | Параметры, лимиты, состояние и подтверждённый прогресс |
| read | query_samples, get_events, get_stats | [Страницы и статистика](replay.md) выбранной сессии |
| control | start_logging, stop_logging | Запуск профиля local и остановка по полученному session_id |
| configure | configure_logging | Приём пакета с expected_revision согласно [правилам записи](simulator-recording.md) |

В Replay открыто только чтение. В режиме симулятора перечислите разрешённые
права через запятую. Для OBD доступны rpm, load и coolant, для SSM —
roughness_1…roughness_4. До discovery актуальная поддержка неизвестна.
После остановки чтение результатов доступно для finalized. Повторный запуск
использует новый ID. До подтверждения изменения профиля сверяйте pending,
revision и committed_revision.

[Схемы](../../src/subaru_mcp/mcp/models.py) доступны через tools/list.
Индексы, номера ревизий, счётчики и наносекунды передаются десятичными
строками. Для целого измерения возвращается объект
`{"type":"integer","value":"9007199254740993"}`. Дробное измерение имеет
тип real и числовое значение. UTC передаётся с нулевым смещением.
Пример аргументов configure_logging

```json
{"session_id":"session-1","expected_revision":"0","overrides":[{"parameter_id":"rpm","target_hz":12}]}
```

Подставьте ID, полученный при запуске. Необязательные аргументы пропускайте.
Неизвестные поля, явный null, нечисловые частоты и неограниченные числа
отклоняются. Ошибки протокола возвращаются в error, ошибки исполнения
инструмента — с isError. Успешный результат доступен как structuredContent
и JSON в текстовом блоке. Не публикуются raw, текст исключений и причины
сбоев из архива. Для неизвестных единиц измерения возвращается null.
Для запросов Replay берите `session_id` из `get_status`. Идентификаторы
формата UUID4, созданные сервисом записи, сохраняются. Вместо произвольной
метки старого архива клиент получает новый UUID4 на время работы процесса.
Исходный ID по-прежнему принимается в запросах, если соответствует схеме.
Используйте обезличенные ID параметров, они видны клиенту.

Предел кадра — 256 КиБ без разделителя строк. Для страниц длиной 1–100
записей учитывается размер всего ответа, включая текстовую копию.
При сокращении next_key указывает на первую невключённую запись.
При невозможности вернуть элемент используется limit_exceeded. Статистика
охватывает до 10 000 опросов. Сводка профиля ограничена 1024 уникальными
парами ID и единицы измерения.

[Интеграционные тесты A16–A19](../../tests/integration/test_mcp_stdio.py)

## Диагностические метаданные (Sprint 08.1)

Локальный флаг `--diagnostic-metadata` включает расширенные ответы
`get_capabilities` и `get_status` только для симулятора. Без флага прежние
контракты сохраняются полностью. Replay с флагом завершается с кодом 2.

### Пример запроса и ответа (обычный режим)

Запрос:
```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_capabilities","arguments":{}}}
```

Ответ (до discovery, симулятор obd-can):
```json
{"jsonrpc":"2.0","id":1,"result":{"isError":false,"content":[{"type":"text","text":"{\"mode\":\"simulator\",\"discovered\":false,\"operations\":[\"get_capabilities\",\"get_status\",\"query_samples\",\"get_events\",\"get_stats\",\"start_logging\",\"stop_logging\",\"configure_logging\"],\"parameters\":[{\"parameter_id\":\"rpm\",\"unit\":\"rpm\",\"status\":\"unknown\"},{\"parameter_id\":\"load\",\"unit\":\"%\",\"status\":\"unknown\"},{\"parameter_id\":\"coolant\",\"unit\":\"C\",\"status\":\"unknown\"}],\"limits\":{\"page\":100,\"stats\":10000,\"profile\":32,\"overrides\":32,\"min_hz\":0.1,\"max_hz\":20,\"total_hz\":50,\"message_bytes\":262144},\"archive_status\":null}"}],"structuredContent":{"mode":"simulator","discovered":false,"operations":["get_capabilities","get_status","query_samples","get_events","get_stats","start_logging","stop_logging","configure_logging"],"parameters":[{"parameter_id":"rpm","unit":"rpm","status":"unknown"},{"parameter_id":"load","unit":"%","status":"unknown"},{"parameter_id":"coolant","unit":"C","status":"unknown"}],"limits":{"page":100,"stats":10000,"profile":32,"overrides":32,"min_hz":0.1,"max_hz":20,"total_hz":50,"message_bytes":262144},"archive_status":null}}}
```

### Пример запроса и ответа (расширенный режим)

Запрос:
```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_capabilities","arguments":{}}}
```

Ответ (до discovery, симулятор obd-can):
```json
{"jsonrpc":"2.0","id":1,"result":{"isError":false,"content":[{"type":"text","text":"{\"mode\":\"simulator\",\"discovered\":false,\"operations\":[\"get_capabilities\",\"get_status\",\"query_samples\",\"get_events\",\"get_stats\",\"start_logging\",\"stop_logging\",\"configure_logging\"],\"parameters\":[{\"parameter_id\":\"rpm\",\"unit\":\"rpm\",\"status\":\"unknown\",\"reason_code\":\"not_discovered\"},{\"parameter_id\":\"load\",\"unit\":\"%\",\"status\":\"unknown\",\"reason_code\":\"not_discovered\"},{\"parameter_id\":\"coolant\",\"unit\":\"C\",\"status\":\"unknown\",\"reason_code\":\"not_discovered\"}],\"limits\":{\"page\":100,\"stats\":10000,\"profile\":32,\"overrides\":32,\"min_hz\":0.1,\"max_hz\":20,\"total_hz\":50,\"message_bytes\":262144},\"archive_status\":null}"}],"structuredContent":{"mode":"simulator","discovered":false,"operations":["get_capabilities","get_status","query_samples","get_events","get_stats","start_logging","stop_logging","configure_logging"],"parameters":[{"parameter_id":"rpm","unit":"rpm","status":"unknown","reason_code":"not_discovered"},{"parameter_id":"load","unit":"%","status":"unknown","reason_code":"not_discovered"},{"parameter_id":"coolant","unit":"C","status":"unknown","reason_code":"not_discovered"}],"limits":{"page":100,"stats":10000,"profile":32,"overrides":32,"min_hz":0.1,"max_hz":20,"total_hz":50,"message_bytes":262144},"archive_status":null}}}
```

Фрагмент `structuredContent` для `get_status` в состоянии `running`
```json
{"active_tasks":[{"parameter_id":"coolant","target_hz":1,"interval_ns":"1000000000","priority":"low"},{"parameter_id":"load","target_hz":5,"interval_ns":"200000000","priority":"high"},{"parameter_id":"rpm","target_hz":10,"interval_ns":"100000000","priority":"critical"}]}
```
В `idle`, `starting`, `stopping`, `stopped`, `failed` — `active_tasks: null`.

В расширенном режиме каждый элемент `parameters` содержит обязательное
`reason_code` из закрытого списка: `not_discovered`, `bit_set`, `bit_clear`,
`continuation_clear`, `first_bitmap_unavailable`, `second_bitmap_unavailable`,
`identity_unavailable`, `capability_byte_unavailable`, `reason_unavailable`.

`get_status` в состоянии `running` возвращает `active_tasks` — массив до 32
задач, отсортированный по `parameter_id`. Каждая задача содержит ровно
`parameter_id`, `target_hz`, `interval_ns`, `priority`. В остальных состояниях
`active_tasks` равен `null`. Пустой применённый набор даёт `[]`.
Поле обязательно. Схема отклоняет нулевой период, более 32 задач, `null` при `running` и массив вне `running`.
При цели 3 Гц период округляется вверх до `"333333334"` нс. Измеренную частоту после записи даёт `get_stats`.
Код причины объясняет доступность параметра. По нему нельзя судить об исправности датчика.

Расширенные схемы используют отдельные модели `ExtendedParameter`,
`ExtendedCapabilities` и `ExtendedStatus`. Глобальный каталог `TOOLS` не
изменяется. Выбор схемы для `tools/list` и `tools/call` выполняется на уровне
экземпляра `Application`. Для `ReplaySession` флаг принудительно выключен —
расширенные схемы недоступны.

Снимок `revision`, `pending` и `active_tasks` берётся из одного вызова
`RecordingService.get_status_and_tasks()` — одно чтение состояния и один
снимок конфигурации. Пока заявка ожидает применения, видны прежние задачи.
[Сервис записи](simulator-recording.md) описывает подтверждение ревизии в SQLite.

Проверки охватывают [контракт и права M01–M04](../../tests/integration/test_mcp_metadata_01_04.py),
[причины M05–M07](../../tests/integration/test_mcp_metadata_05_07.py),
[резолверы](../../tests/unit/test_mcp_metadata_reason_code.py),
[снимок и границы схемы](../../tests/unit/test_mcp_metadata_snapshot_service.py),
[переходы M08–M13](../../tests/integration/test_mcp_metadata_08_13.py)
и [размер сообщений и Replay M14–M15](../../tests/integration/test_mcp_metadata_14_16.py).
M16 подтверждается полным Quality Gate.

## Видимость правила и первичного сбоя (Sprint 08.2)

Расширенный режим `--diagnostic-metadata` дополняет **только** ответ
`get_status` двумя обязательными ключами, каждый из которых допускает
`null`:

| Ключ | Значения | Когда заполнен |
|---|---|---|
| `rule_status` | `null`, `disabled`, `unavailable`, `ready` | `null` до создания `DiagnosticCapture` в текущем запуске; затем значение, определённое при его создании, включая `stopping` и терминальное состояние |
| `failure_category` | `null`, `discovery`, `collection`, `storage`, `unknown` | Ненулевой код только при `state="failed"`; во всех остальных состояниях строго `null` |

Обычный режим, Replay, входные схемы, права, список инструментов,
`get_capabilities`, `get_events` и ответы команд не меняются. Без флага
новых ключей нет. Replay не восстанавливает эти поля задним числом.

`disabled` означает отсутствие правила, `unavailable` — правило задано,
но неприменимо к каталогу записи, `ready` — правило разрешено по каталогу.
В `idle` поле равно `null`. В `starting` оно зависит от того, создан ли
capture: до создания `null`, после — фактический код. В `running` код
обязателен; штатное завершение после запуска его сохраняет. Отключение
задачи не меняет `ready`. Новый явный запуск начинает собственный цикл
с `null`; отклонённая команда до создания нового запуска не затирает
статус предыдущего.

`failure_category` привязана к первичному исключению текущего запуска,
а не к его классу, тексту, числу потерянных записей или `archive_status`:

| Проверенный источник первичной ошибки | Код |
|---|---|
| Вызов `discover` до возврата каталога | `discovery` |
| Подтверждённый отказ во время сбора, включая потерю соединения при опросе | `collection` |
| Открытие писателя, старт архива, запись ревизии или опроса, завершение архива при первичном отказе писателя | `storage` |
| Происхождение не установлено: ошибка подготовки после discovery до создания capture, неатрибутированная очистка, изолированная ошибка закрытия | `unknown` |

Вторичная ошибка при завершении не меняет первичную категорию и
добавляется к первичному исключению через `add_note`. Если обрыв опроса
сопровождался отказом записи результата, категория — `collection`, даже
если архив остался `incomplete`. Если первична ошибка записи, категория —
`storage`, даже когда не удалось выполнить `mark_incomplete`. Ошибка
одной попытки опроса без перехода в `failed`, отказ в правах, `busy`,
неверная конфигурация и штатная отмена сами по себе кода не дают.

Примеры полных объектов расширенного `get_status` (остальные поля
соответствуют контракту 08.1):

```json
{"session_id":null,"protocol":null,"state":"idle","revision":null,"pending":false,"committed_revision":null,"committed_polls":"0","archive_status":null,"active_tasks":null,"rule_status":null,"failure_category":null}
```

```json
{"session_id":"d6b943e740834c30962db6c093c7a098","protocol":"obd","state":"running","revision":"0","pending":false,"committed_revision":"0","committed_polls":"1","archive_status":"open","active_tasks":[{"parameter_id":"rpm","target_hz":10.0,"interval_ns":"100000000","priority":"critical"}],"rule_status":"ready","failure_category":null}
```

```json
{"session_id":"d6b943e740834c30962db6c093c7a098","protocol":"obd","state":"failed","revision":"0","pending":false,"committed_revision":"0","committed_polls":"1","archive_status":"finalized","active_tasks":null,"rule_status":"ready","failure_category":"collection"}
```

```json
{"session_id":"d6b943e740834c30962db6c093c7a098","protocol":"obd","state":"failed","revision":"0","pending":false,"committed_revision":"0","committed_polls":"1","archive_status":"incomplete","active_tasks":null,"rule_status":"ready","failure_category":"storage"}
```

```json
{"session_id":"d6b943e740834c30962db6c093c7a098","protocol":"obd","state":"failed","revision":null,"pending":false,"committed_revision":null,"committed_polls":"0","archive_status":null,"active_tasks":null,"rule_status":null,"failure_category":"discovery"}
```

`failed` с `archive_status="finalized"` означает, что диагностический
сбой превратил сессию в `failed`, но завершённый префикс архива доступен
для чтения. `failed` с `archive_status="incomplete"` не даёт читать архив
через `get_events`: возвращается ошибка `archive_unavailable`, а не пустая
страница. Ответ `stop_logging` с `state="failed"` и `archive_status="incomplete"`
— это результат операции, а не ошибка протокола: состояние записи и
ошибка команды различаются через `get_status` и `stop_logging` отдельно.
Ошибка неверного ввода (`isError`, например `invalid_profile`) не
сообщает категорию сбоя.

### Пустая страница событий (M18)

Пустота страницы `get_events` сама по себе не различает фильтр, границу
курсора, отсутствие правила и отсутствие срабатывания. Фактические
запросы для последовательной проверки:

1. Вызовите `get_status` и сверьте `session_id` с последним статусом;
   прочитайте `rule_status`, `state` и `archive_status` независимо. Для
   активной записи или незавершённого архива `get_events` возвращает
   `archive_unavailable` — это ошибка доступа, а не пустая страница.
   Не смешивайте данные двух сессий; ошибка чтения не равна пустой
   странице.
2. Для финализированной закрытой записи сохраните исходный фильтр и
   курсор. Если страница пуста, повторите запрос с тем же фильтром от
   `"0"`:

   ```json
   {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_events","arguments":{"session_id":"d6b943e740834c30962db6c093c7a098","parameter_id":"rpm","from_trigger_sequence":"0","limit":50}}}
   ```

   Если записи появились, исходная граница `from_trigger_sequence`
   исключала их.
3. Если пуст и результат от `"0"` с фильтром, повторите без фильтра,
   `limit=1`, от `"0"`:

   ```json
   {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"get_events","arguments":{"session_id":"d6b943e740834c30962db6c093c7a098","from_trigger_sequence":"0","limit":1}}}
   ```

   Появившееся событие доказывает отсутствие совпадений с фильтром.
   Проверяйте каждый фактор отдельно; при их сочетании сообщайте только
   доказанное.
4. Если пуста и базовая страница, используйте `rule_status`. При
   `disabled` или `unavailable` зафиксируйте отсутствие применимого
   правила. При `ready` допустим вывод «в доступном архиве нет
   сохранённых событий». Утверждение «порог не пересечён» требует полной
   контролируемой выборки с подходящими значениями, известным правилом и
   без пропусков; при `failed`, неполном покрытии или пустом расписании
   вывод ограничивается наблюдаемым. Запись `failed` или `incomplete`
   ничего не обещает о полноте сбора.

Проверки охватывают
[состояние правила M17.1–M17.3 и M18.1–M18.3](../../tests/integration/test_mcp_visibility_rule.py),
[категории сбоя M19.1–M19.4](../../tests/integration/test_mcp_visibility_failures.py),
[схемы M20.2](../../tests/unit/test_mcp_visibility_models.py)
и [совместимость, stdio и приватность M20.1, M20.3](../../tests/integration/test_mcp_visibility_compat.py).

## Сценарии, виртуальный шаг и одно правило (Sprint 08.3, принят)

Новые возможности доступны только локальному запуску
`python -m subaru_mcp.mcp --simulator ...`. Инструменты, входные и выходные
схемы MCP, права и формат архива SQLite не менялись. Без новых аргументов
все три режима сохраняют прежнее поведение: `healthy` с шагом 0. Например:

```powershell
.\.venv\Scripts\python.exe -m subaru_mcp.mcp --archive logs/simulator.db --simulator obd-can --allow read,control,configure
```

Оператор может добавить три необязательных аргумента; каждый допускается не
более одного раза:

| Аргумент | Значение | Если не задан |
|---|---|---|
| `--scenario NAME` | одно из имён таблицы ниже | `healthy`, шаг 0 |
| `--scenario-step N` | целое 0…10 — виртуальных секунд на один опрос; требуется явный `--scenario` | 1 при явном `--scenario`, иначе 0 |
| `--trigger ID UNIT THRESHOLD` | одна разрешённая тройка правила | правило отсутствует (`disabled`) |

Запись со знаком равенства (`--scenario=NAME`, `--scenario-step=N`,
`--trigger=ID UNIT THRESHOLD`) подчиняется тем же ограничениям и разбирается
как та же опция. Само по себе имя `--scenario` не сокращается и
чувствительно к регистру. `--scenario-step` без явного `--scenario`
отклоняется, в том числе со значением 0. `--trigger` не требует
`--scenario` и совместим с явным `--scenario-step`. Флаги не зависят от
`--diagnostic-metadata` и не выдают дополнительных прав. Запуск процесса
не начинает сбор.

Пример с явными сценарием, шагом и правилом:

```powershell
.\.venv\Scripts\python.exe -m subaru_mcp.mcp --archive logs/simulator.db --simulator ssm-can --allow read,control,configure --diagnostic-metadata --scenario multiple_cylinder_misfire --scenario-step 2 --trigger roughness_1 count 8
```

Отсутствие новых аргументов означает `healthy`, шаг 0 и отсутствующее
правило (`disabled`). Явный `--scenario healthy` без `--scenario-step`
выбирает шаг 1, а явный `--trigger rpm rpm 0` не является значением по
умолчанию: он включает правило с порогом 0 для OBD. В Replay любой новый
аргумент отклоняется до открытия архива, включая явно переданные `healthy`,
`0` и такое правило. Ошибка локальной конфигурации даёт код 2, пустой stdout
и только `Invalid local configuration.` в stderr, без пользовательских данных,
создания файла и запуска сервера. `--help` сохраняется.

### Разрешённые сценарии

| Сценарий | obd-can | ssm-can, ssm-kline | Синтетическое наблюдение |
|---|---|---|---|
| `healthy` | да | да | OBD RPM, температура и нагрузка меняются по таблице; SSM Roughness №1–4 равны нулю |
| `p0304_hot_load` | нет | да | растёт только №4: 2 при 50 с, 8 при 60 с, 21 при 80 с |
| `intermittent_misfire` | нет | да | у №4 всплески 2/0/4/0 при 20/30/50/60 с |
| `multiple_cylinder_misfire` | нет | да | при 60 с №1 и №4 равны 8, №2 и №3 равны нулю |
| `unsupported_parameter` | нет | да | №4 отсутствует и не поддерживается, №1–3 доступны с валидными нулями |

Встроенный OBD-профиль имеет только `healthy`: все пять сценариев — один
синтетический OBD-профиль без Roughness и DTC. Имена сценариев не являются
кодами неисправностей или нормативами. Для SSM `unsupported_parameter`
каталог сохраняет четыре определения; статус `unsupported`/`bit_clear`
получается из ответа ECU. Начальное расписание содержит только №1–3, №4 нет
в задачах, ревизиях и опросах, адрес `0xD9` не читается, а повторное включение
№4 через `configure_logging` возвращает `invalid_profile`.

### Разрешённое правило

Проверяются точное имя ID и единица из определения реестра выбранного
профиля. Порог — целое число в диапазоне кодирования, включительно; дроби,
экспоненты, NaN, бесконечность, пробелы, знак `+` и суффиксы отклоняются как
ошибка оператора. Верная единица при снятом бите поддержки допустима: такое
правило после discovery получит `unavailable`, а не ошибку CLI.

| Профиль | ID | UNIT | THRESHOLD включительно |
|---|---|---|---|
| obd-can | `rpm` | `rpm` | 0…16383 |
| obd-can | `coolant` | `C` | −40…215 |
| obd-can | `load` | `%` | 0…100 |
| оба SSM | `roughness_1`…`roughness_4` | `count` | 0…255 |

Правило проходит существующий `DiagnosticCapture`: оно изначально взведено,
первое подходящее значение `>= threshold` открывает окно, повторное
взведение требует значения строго ниже порога. Порог 0 может сработать на
валидном нуле. Окно охватывает общий поток опросов, включая другие ID;
вложенное окно не открывается. Лимиты остаются 64 записи истории, 16
событий, 8 записей до и 8 после; закрытие — `window_filled` или
`session_ended`. `rule_status` переходит из `null` до capture в `disabled`,
`unavailable` или `ready`; Replay его не восстанавливает и не добавляет поля
`rule_status`/`failure_category` в обычный ответ.

**Успешный пример.** Для `multiple_cylinder_misfire` с шагом 2 и правилом
`roughness_1 count 8` после discovery расширенный `get_status` показывает
`rule_status="ready"` и четыре активные задачи, а `get_capabilities` — четыре
`supported`/`bit_set`. Когда значение Roughness цилиндра №1 достигает порога
8, создаётся событие с порогом 8; восемь последующих записей закрывают его
как `window_filled`. Номер опроса, на котором это произошло, определяется
общей последовательностью опросов; его `trigger_sequence` берётся из архива,
а не предполагается равным 30. После остановки
`get_events` и `query_samples` постранично совпадают с `SQLiteReader` и с
обычным Replay в новом процессе; в Replay новых полей статуса нет. Второй
контроль для №4: `p0304_hot_load`, `ssm-kline`, шаг 2, правило
`roughness_4 count 8`.

**Недоступный пример.** Команда с
`--scenario unsupported_parameter --scenario-step 1 --trigger roughness_4 count 8`
успешно запускается, но после discovery даёт `rule_status="unavailable"`:
№4 имеет статус `unsupported` с причиной `bit_clear`. Это не ошибка CLI и не
пустое событие `disabled`. `get_events` не содержит событий, а опросы №1–3
остаются валидными нулевыми измерениями.

### Виртуальное время и границы интерпретации

Для опроса с номером `s` общая последовательность сессии видит состояние
при `t = min(100, s × N)` виртуальных секунд. Перед первым опросом `t = 0`;
при `N = 0` сценарий заморожен; значения после 100 с сохраняют последнее
состояние. Следующий допустимый опрос один раз продвигает общий сценарий на
разницу с уже применённым временем. Неудачная опубликованная попытка также
занимает свой `sequence`. Discovery, ожидание, пустое расписание, чтение
статуса, отклонённая заявка и смена ревизии шкалу не двигают; смена ревизии
не сбрасывает шаг. Новый запуск создаёт новый сценарий с `t = 0`.
Виртуальное продвижение не меняет `SystemClock`, UTC, `monotonic_ns`,
`latency_ns`, дедлайны и статистику.

Это не `--time-scale` отдельного сервера `python -m subaru_mcp.simulator`:
там цикл настенных 0,1 с умножает прошедшее реальное время на множитель.
Встроенный MCP-шаг привязан к номеру опроса и не ждёт реальных секунд.
При смене частоты опроса меняется скорость прохождения сценария по настенным
часам, поэтому редкий канал может пропустить короткую фазу. Сравнивайте
сохранённые значения по `sequence` и известному шагу, не объявляйте разные
измерения одновременными. Сценарий и шаг не добавляются в SQLite-схему:
оператор документирует их в журнале эксперимента. Всё это только локальные
синтетические данные; они не подтверждают поведение реального автомобиля и
не создают DTC.

Проверки: [CLI, права и совместимость M21](../../tests/integration/test_mcp_scenarios_cli.py),
[шкала M22](../../tests/integration/test_mcp_scenarios_time.py),
[правило, окно и Replay M23](../../tests/integration/test_mcp_scenarios_trigger.py),
[поддержка и цилиндры M24](../../tests/integration/test_mcp_scenarios_support.py),
[границы правила M23](../../tests/integration/test_mcp_scenarios_rules.py) и
[Python API профиля](../../tests/unit/test_mcp_scenarios_profile.py).

## Финальная интеграция и границы агента (Sprint 08.4)

Новых операций, полей, аргументов или изменений архива этап не добавляет.
[Финальные приёмочные проверки](../../tests/integration/test_mcp_final_08.py)
проверяют уже принятый контракт:

- **M25:** каждый из трёх режимов проходит сценарий/шаг/правило через
  `--diagnostic-metadata`, меняет частоту параметра до 20 Гц, останавливается
  и сверяется в новом процессе обычного Replay со статусом, каталогом,
  страницами измерений/событий, статистикой и `SQLiteReader`. Для полных окон
  ожидаемые события независимо рассчитываются по исходным опросам (8/8,
  `window_filled`) и сверяются с SQLite и Replay. Отдельный маршрут
  `ssm-can`/`multiple_cylinder_misfire`/шаг 2/`roughness_1 count 8` создаёт
  частичное окно с удерживаемой публикацией, штатной остановкой и
  `session_ended`; новый Replay сверяет сохранённый префикс, границы
  `before`/`after`, страницы и отсутствие дорисованного хвоста.
- **M26:** реальный stdio-процесс удерживает `start_logging`, получает
  следующий `get_status` только после его ответа, а закрытие stdin не отменяет
  уже принятый вызов. Уведомление `notifications/cancelled` не снимает
  удерживаемый старт; ответы приходят в порядке запросов; после штатного EOF
  синтетический архив имеет `stopped`/`finalized`, процесс завершается с
  кодом 0 и пустым stderr. Явная остановка — `stop_logging(session_id)` с
  подтверждением; EOF не является командой отмены, а аварийное завершение не
  гарантирует финализацию. Для отказа запуска: при `control` и
  `--diagnostic-metadata` инструмента `get_status` нет и прямой вызов
  отклоняется; при `read,control` без флага статус `failed` не содержит ключа
  `failure_category`; с флагом он равен `storage` в этом опыте; в нормальном
  запуске с флагом `failure_category=null`. Значение `failure_category="unknown"`
  означает, что сервер сообщил о сбое, происхождение которого не установлено.
  Если ключ отсутствует, сведений о категории нет. Ошибка вызова, состояние
  сессии, отсутствие поля, `null` и полученная категория различаются. Replay не
  восстанавливает категорию. Новый запуск допустим только после явного
  решения оператора; автоматических повторов, переподключений и смены
  протокола нет. Подробности — в
  [документе для будущего агента](../architecture/agent-context.md).
- **M27:** для фиксированного синтетического архива измерены четыре вызова
  (`get_status` и три страницы `query_samples` с лимитом 5 записей): 680 байт
  запросов, 7352 байта ответов, 8032 байта всего. Это размеры JSON-RPC-кадров
  без завершающего LF; `initialize`, `tools/list`, системный контекст и
  токенизация не входят. Обход ограничен тремя страницами: пары
  `0→5`, `5→10`, `10→null` и длины 5/5/2 проверяются сразу после ответа;
  повтор ключа, ранний `null` и ненулевой последний ключ отвергаются до
  следующего запроса. Число токенов не оценивается. Воспроизводимая команда и
  таблица — в [agent-context.md](../architecture/agent-context.md).

Границы интерпретации: симулятор и Replay остаются синтетическими и
историческими соответственно; проверка не подтверждает поведение реального
автомобиля и не проверяет поведение конкретной LLM. Итоговая матрица M01–M28 и
оставшиеся пробелы — в локальном отчёте Sprint 08.4; независимое ревью Codex и
решение владельца о закрытии Sprint 08 остаются отдельными шагами.
