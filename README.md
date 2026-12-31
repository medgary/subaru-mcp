# Subaru MCP Diagnostics

Версия документации 0.1-draft · 27.12.2026 · Private (личное использование).

Цель проекта — дать LLM инструменты для сбора и анализа диагностических данных Subaru Impreza WRX 2008 через Wi-Fi ELM327. Первый практический сценарий — исследование P0304. Какой двигатель установлен на автомобиле, EJ205 или EJ255, пока не подтверждено. Проект не управляет автомобилем и не заменяет механическую диагностику.

## Состояние проекта

**Sprint 08.4 — Integration & Final QA принят. Sprint 08 закрыт решением владельца.**
Проверки
[test_mcp_final_08.py](tests/integration/test_mcp_final_08.py) охватывают три
режима и частичное окно M25, последовательный порядок stdio, EOF и доступность
`get_status` при разных правах и режиме метаданных M26, а также ограниченный
обход страниц M27. Контракт и границы будущего агента — в
[контракте MCP](docs/specs/mcp-stdio.md) и
[документе контекста](docs/architecture/agent-context.md). Новых операций MCP
нет. Приёмка охватывает локальный симулятор и Replay. Аппаратные испытания
требуют отдельного согласования.

**Sprint 08.3 — Simulator Scenarios принят.** При локальном запуске MCP с `--simulator` оператор может выбрать сценарий через `--scenario`, задать шаг виртуального времени на опрос через `--scenario-step` и настроить одно пороговое правило через `--trigger`. Без новых флагов сохраняется `healthy` с шагом 0. Инструменты и схемы MCP прежние. Replay отклоняет новые флаги. Подробнее в [контракте MCP](docs/specs/mcp-stdio.md) и [описании записи](docs/specs/simulator-recording.md).

**Sprint 08.2 — Trigger & Failure Visibility принят.** В режиме `--diagnostic-metadata` ответ `get_status` локального симулятора содержит два новых обязательных поля. `rule_status` показывает состояние правила, а `failure_category` — категорию первичного сбоя. Оба поля допускают `null`. Строгим клиентам расширенного режима 08.1 нужно обновить выходную схему `get_status` через `tools/list`. Обычный режим и Replay сохраняют прежние схемы. Подробнее о [контракте MCP](docs/specs/mcp-stdio.md) и [проверке пустой страницы событий](docs/specs/simulator-recording.md).

**Sprint 08.1 — MCP Diagnostic Metadata.** Этап принят. [Режим `--diagnostic-metadata`](docs/specs/mcp-stdio.md) добавляет `reason_code` и `active_tasks` для [локального симулятора](docs/specs/simulator-recording.md). Обычный режим и Replay сохраняют прежний контракт.

**Sprint 07 — Diagnostic Capabilities Audit & Architecture Review принят.** [Аудит возможностей](docs/architecture/diagnostic-capabilities-audit.md) показывает, какие данные доступны LLM через MCP. Сейчас можно читать архив одной сессии и управлять записью на локальном симуляторе. [Обзор архитектуры агента](docs/architecture/diagnostic-agent-review.md) описывает, как установить конфигурацию автомобиля, подобрать нормативы и проверить показания до диагностических выводов. Работа с реальным ECU через MCP остаётся отдельной задачей.

**Sprint 06.5 принят и закоммичен (`77e95dd`).** [Сквозной тест](tests/integration/test_sprint_06_integration_final.py) для OBD-II CAN, SSM2 CAN и SSM2 K-Line выполняет start → configure → stop через stdio, затем новый процесс Replay сверяет ревизии, измерения, окна и статистику с SQLite. Синтетический архив проверяет непустые ошибки двух видов и окна. На момент приёмки на Windows прошли 2588 тестов полного прогона на Python 3.13.2 и на Python 3.12.12.

**Sprint 06.5.1 принят, дефект D-06.5-1 закрыт.** В Windows на Python 3.12.12 прежние часы с шагом 15,625 мс могли записывать нулевую задержку коротких опросов. Теперь `SystemClock` читает `time.perf_counter_ns()`. По [CLK-002](docs/specs/telemetry-clock.md) разрешение источника должно быть не хуже 1 мс. На проверенной системе с Python 3.12.12 и 3.13.2 оно составило 100 нс. Это не гарантирует точность измерений или частоту опроса. На каждой версии прошёл 2591 тест, включая три новых [контрактных теста](tests/unit/test_system_clock_resolution.py). Ранее записанные значения не пересчитываются.

**Sprint 06.4 принят.** [MCP stdio](docs/specs/mcp-stdio.md) предоставляет пять инструментов для чтения архива. При явном локальном выборе симулятора и всех прав доступны восемь инструментов.

**Sprint 06.3 принят.** [Сервис записи на симуляторе](docs/specs/simulator-recording.md) запускает одну локальную сессию, применяет изменения профиля между опросами и показывает подтверждённый прогресс SQLite.

**Sprint 06.2 принят.** [Replay](docs/specs/replay.md) воспроизводит одну сессию из локального архива SQLite v1 и позволяет постранично читать результаты и окна событий.

**Sprint 06.1 принят, SSM2-01 закрыта.** На Windows прошли 2500 тестов, включая 58 проверок A01–A05 на CAN и K-Line. Для чтения укажите доверенный реестр и точные SSM ID и ROM ID через `SsmReadPolicy` при создании транспорта. Без политики доступны инициализация и идентификация. [Контракт разрешений](docs/specs/ssm2-client.md#sprint-061--ssm2-01).

В Sprint 05.9 восемь сценариев проверили путь от определения возможностей до повторного открытия SQLite и экспорта CSV для OBD-II CAN, SSM2 CAN и SSM2 K-Line. [Интеграционные тесты](tests/integration/test_sprint_05_integration_final.py).

В тестах перегрузки время задаёт ManualClock. За 620 мс виртуального времени сборщик выполнил семь опросов трёх параметров. Два пропущенных периода расписания не привели к разрывам последовательности записей. [Условия измерения](ROADMAP.md#sprint-059--integration--final-qa).

Сборщик может сохранять сессии, применённые профили, результаты опросов и диагностические окна в локальную базу. Для выгрузки одной сессии в CSV нужен её идентификатор. [Подключение записи, чтение и экспорт](docs/specs/sqlite-persistence.md).

Совместимость с физическим ELM327 и ЭБУ автомобиля пока не подтверждена. Сквозные проверки 06.5 используют только встроенный симулятор на loopback и синтетические архивы. Аппаратные испытания требуют отдельного согласования.

## Установка документации

Распакуйте архив в `C:\Users\Admin\PycharmProjects\subaru-mcp`, сохранив существующие `.venv` и `references`. Если файлы уже существуют, сравните их перед заменой. В PowerShell:

```powershell
 git status --short
 git -C references/pySSM2 rev-parse HEAD
 git -C references/subaru-ssm-dashboard rev-parse HEAD
 git check-ignore references/ .venv/ logs/
```

Если корневой Git не создан, выполните `git init` в корне и повторите проверку. Не добавляйте вложенные репозитории в индекс. Коммит только после согласования.

Начните с [требований](SPEC.md), [дорожной карты](ROADMAP.md) и [анализа референсных реализаций](docs/research/reference-analysis.md). Для программной проверки используется локальный TCP-симулятор. Лицензия нового кода не выбрана. При частном использовании сохраняются условия лицензий источников.

## Hardware Probe

### Development installation

```powershell
python -m pip install -e ".[dev]"
```

### Adapter-only diagnostics

```powershell
python -m subaru_mcp.probe --host 192.168.0.10 --port 35000 --output adapter.json
```

### ECU protocol detection

```powershell
python -m subaru_mcp.probe --host 192.168.0.10 --port 35000 --detect-protocol --protocol-timeout 30 --output ecu.json
```

ECU communication is disabled by default and requires explicit opt-in.

The IP address and TCP port are examples and must be verified for the actual adapter.

Diagnostics must initially be performed with the vehicle stationary.

Existing JSON reports are never overwritten.

The field check covered OBD-II and SSM2 CAN identification on one vehicle and adapter.

### Hardware QA-01 · HW-01–HW-06 и HW-END пройдены

Владелец принял read-only CLI `python -m subaru_mcp.hardware` с операциями
`inventory`, `snapshot` и `ssm-id`. Он использует только существующие
транспорт, ELM-драйвер, OBD- и SSM2-клиенты, строго проверяет локальный
B.json и публикует отчёт `hardware-qa/1` без перезаписи. На неподвижном автомобиле
прочитаны 12 PID и подтверждена идентификация SSM2 CAN после исправления CAF1.
[Итоги испытаний](HARDWARE-QA-01-RESULTS.md) · [Контракт](docs/specs/hardware-cli.md).
Чтения SSM2 по адресам не выполнялись. K-Line остаётся экспериментальным.

### Hardware QA-02 CLI · принят владельцем 29.12.2026

Принята ревизия `e5463af`. CLI `python -m subaru_mcp.hardware_qa02` предназначен для
испытаний HW-07–HW-11. Он использует только восемь проверенных однобайтных
определений SSM2 в пяти фиксированных профилях и публикует отчёт
`hardware-qa/2` без перезаписи. [HW-07–HW-11 и итоговый HW-END прошли](HARDWARE-QA-02-RESULTS.md).
Новые испытания требуют допуска владельца. [Ревью и приёмка](HARDWARE-QA-02-REVIEW.md) · [Контракт](docs/specs/hardware-qa02.md) · [План](HARDWARE-QA-02-PLAN.md) · [Чек-лист PowerShell](HARDWARE-QA-02-CHECKLIST.md).

Sprint 09 закрыт. [Архитектура Live MCP](docs/decisions/0004-live-mcp.md) принята владельцем. Действующий MCP работает с архивом и симулятором. Для [Sprint 10](SPRINT-10-CATALOG-TASK.md) подготовлен [офлайн-каталог Subaru с примерами PowerShell](docs/specs/subaru-catalog.md). Он позволяет искать параметры на русском и английском и проверять условия допуска без подключения к автомобилю.

[Дорожная телеметрия и групповые чтения](docs/decisions/0005-drive-recorder.md) утверждены как направление разработки. [Исследование Sprint 10.1](docs/research/ssm2-group-read-2.md) принято владельцем 31.12.2026. [Sprint 10.2](docs/architecture/ssm2-group-validation-2.md) проверяет однократное чтение группы только на симуляторе. Реализация — [модуль `simulator/group`](src/subaru_mcp/simulator/group/__init__.py) и [контракт симулятора](docs/specs/ssm2-group-simulator.md), 128 тестов; принят владельцем 31.12.2026. Ревью по 19 пунктам проведено: [отчёт](SPRINT-10.2-GROUP-REVIEW-REPORT.md), Gate на Python 3.13.2 и 3.12.12 — по 3859 passed. Шаг стартов симулятора строже D-05: закреплён контрактом и тестом по решению владельца. Длительная запись и групповые чтения на автомобиле пока не допущены.

### QA-03A CLI · ручная сегментация · 31.12.2026

На автомобиле подтверждён групповой обмен N=2: ECU принял первый кадр, выдал
flow control и вернул два значения ([результаты](QA-03A-RESULTS.md)). Адаптер
не отправляет тело длиннее семи байт в `ATCAF1`, поэтому групповой запрос идёт
только вручную: `ATCAF0`, первый кадр, FC, продолжения. Это оформлено отдельной
командой `python -m subaru_mcp.hardware_qa03a`, 2–4 однобайтовых адреса, один
обмен, без повторов. Идентичность блока — только справка: на этом адаптере она
может прийти усечённой (`BUFFER FULL`), CLI сообщает принятые байты из
объявленных и не останавливает чтение. [SDD](QA-03A-SDD.md) · [План](QA-03A-PLAN.md).
На автомобиле подтверждены группы из двух, трёх и четырёх значений
(задержки 111, 195 и 324 мс). Существующие клиенты, MCP и симулятор не
изменены, автономного группового чтения в них нет. Повторяемость проверена девятью прогонами по
[чек-листу](QA-03A-CHECKLIST.md): значения стабильны, идентичность неизменна.
[Акт приёмки](QA-03A-ACCEPTANCE.md) подготовлен и ждёт подписи владельца.

```powershell
python -m subaru_mcp.hardware_qa03a --help
```

Проверка справки без подключения к адаптеру

```powershell
python -m subaru_mcp.hardware_qa02 --help
```

### Quality checks

```powershell
python -m pytest -q
python -m ruff check src tests
python -m mypy src
python -m pip check
```

### OBD-II Client

- Асинхронное чтение диагностических параметров Mode 01.
- Поддержка 12 физических параметров двигателя.
- Определение поддерживаемых PID через `0100`.
- Декодирование значений в физические величины.
- Сохранение нормализованных ответов ECU.
- Строгий список разрешённых команд.
- Проверка формата, длины и соответствия ответов запросам.
- Интеграционное тестирование через TCP-симулятор.
- Запись в ECU и очистка DTC запрещены.

Программная реализация проверена на Linux и Windows. Физическая совместимость с автомобилем пока не подтверждена.

### SSM2 Packet Codec

Pure Python, transport-independent, read-only SSM2 codec.

Supported features:
- CAN and K-Line initialization
- 24-bit address encoding
- Single and multiple address read requests
- K-Line framing and checksum validation
- ECU identification and capability extraction
- Strict response validation

Write commands and continuous read commands
are not supported.

Hardware compatibility is not yet verified.

### SSM2 Transport Interface

Common asynchronous interface for future CAN
and K-Line SSM2 transports.

Implemented features:
- Dedicated ELM327 configuration allowlist
- CAN adapter configuration
- Session lifecycle management
- Serialized configuration operations
- Timeout and cancellation handling
- Idempotent session close
- TCP simulator integration

Existing ELM327 and OBD-II command restrictions
remain unchanged.

SSM2 ECU packet exchange and hardware validation
are pending.
### SSM2 CAN Transport

Asynchronous read-only SSM2 communication
over CAN using ELM327.

Implemented features:
- ECU initialization and identification
- Single 24-bit address reads
- Single-line and multiline CAF1 response parsing
- SSM2 packet validation
- ECU identity caching
- Serialized diagnostic operations
- Timeout and cancellation handling
- Safe session lifecycle management
- Dedicated read-only diagnostic methods
- TCP simulator integration

CAN communication has been validated using
simulated ELM327 and ECU responses.

Physical hardware compatibility and ECU-specific
parameter availability remain unverified.

### SSM2 K-Line Transport

Asynchronous read-only SSM2 communication
over K-Line using ELM327.

Implemented features:
- ELM327 configuration for 4800 baud
- ECU initialization and identification
- Single 24-bit address reads
- SSM2 packet codec integration
- Frame header, length and checksum validation
- ECU identity caching
- Serialized diagnostic operations
- Timeout and cancellation handling
- Dedicated read-only diagnostic methods
- CAN and K-Line session isolation
- Safe session lifecycle management
- TCP simulator integration

K-Line communication has been validated using
simulated ELM327 and ECU responses.

Physical adapter compatibility remains unverified.
K-Line support is currently experimental.

### SSM2 Transport Integration

- Unified CAN and K-Line transport interface.
- Protocol-based SSM2 transport factory.
- Exclusive ElmDriver session ownership.
- Isolation of OBD-II and SSM2 operations.
- Strict read-only command allowlists.
- Primary exception preservation during cleanup.
- Closed driver reuse prevention.
- Individual CAF1 frame length validation.
- End-to-end protocol detection and SSM2 TCP simulator tests.
- No automatic protocol fallback.
- No additional dependencies.

Software QA: 388 tests passed.
Hardware validation: pending.
K-Line support remains experimental.

### SSM2 Client

- Unified protocol-independent SSM2 client.
- ECU identification and identity caching.
- SSM ID, ROM ID and capability discovery.
- RomRaider-compatible capability bit indexing.
- Distinction between unsupported and unknown capabilities.
- Single-address and sequential multi-address reading.
- Address validation before I/O.
- Immutable reading and identity models.
- Raw SSM2 response body preservation.
- Concurrent operation serialization.
- Cancellation and cleanup error handling.
- Safe client lifecycle management.
- End-to-end CAN and K-Line TCP simulator tests.
- Strict read-only operation.
- No additional dependencies.

Software QA: 429 tests passed.
Hardware validation: pending.

### Virtual ECU Simulator

- Deterministic virtual ECU model.
- Configurable SSM ID, ROM ID and capability bitmap.
- Isolated virtual address memory.
- CAN and K-Line SSM2 initialization.
- Single-address and multi-address SSM2 reads.
- Strict request and configuration validation.
- Local virtual memory mutation for diagnostic scenarios.
- Rejection of unsupported and write requests.
- 59 dedicated unit and QA tests.
- No additional dependencies.

### Virtual ELM327 Adapter & TCP Server

- Stateful virtual ELM327 adapter.
- AT command emulation.
- Echo, spaces and linefeed configuration.
- Automatic protocol detection emulation.
- OBD-II Mode 01 and supported PID discovery.
- SSM2 CAN and K-Line communication.
- CAN multiline CAF1 response formatting.
- K-Line response framing and checksum.
- Asynchronous localhost TCP server.
- Dynamic port allocation.
- Fragmented TCP request handling.
- Single active client.
- Immutable command log snapshots.
- Rejection of unsupported and write commands.
- End-to-end integration with existing diagnostic clients.
- 41 dedicated functional and QA tests.
- No additional dependencies.


### Diagnostic Scenario Engine

The simulator includes a deterministic scenario engine with manually controlled virtual time.

Features:

- VirtualClock with manual time advancement and reset.
- Immutable engine states, scenario events and snapshots.
- Validated scenario timelines.
- Discrete state transitions without interpolation.
- Engine RPM, coolant temperature, calculated load and cylinder roughness.
- Deterministic scenario replay.
- Independent scenario instances using separate virtual clocks.
- Binary search for efficient timeline lookup.
- No dependency on system time or background tasks.

The scenario engine is covered by 46 dedicated functional and QA tests.

Engine states are synthetic. Integration with Virtual ECU and Virtual ELM327 is planned for subsequent development stages.


#### Sprint 04.6.3.1 — Scenario Model & Virtual Clock

Status: Completed

Delivered:

- Deterministic VirtualClock.
- Immutable EngineState, ScenarioEvent and ScenarioSnapshot.
- ScenarioEngine with validated timelines.
- Efficient state lookup using binary search.
- Deterministic reset and replay.
- Input validation and overflow protection.
- Scenario engine specification.

Quality assurance:

- 26 functional tests.
- 20 additional QA tests.
- 575 total tests passed.
- Ruff format and lint checks passed.
- Mypy: 25 source files, no issues.
- Dependency integrity check passed.
- No new dependencies.

Known limitations:

- Virtual time uses floating-point representation.
- State transitions are discrete, without interpolation.
- Independent scenarios require separate VirtualClock instances.
- Engine states and cylinder roughness values are synthetic.
- Virtual ECU and Virtual ELM327 integration is pending.
- Hardware validation remains deferred.

### Sprint 04.6.3.2 — Diagnostic Scenarios

**Status:** Completed

**Deliverables:**
- Five deterministic diagnostic scenarios.
- Synchronized Virtual ECU and Virtual ELM327 data.
- OBD-II payload encoding and SSM2 capability simulation.
- Deterministic reset and instance isolation.
- CAN and K-Line end-to-end integration tests.

**Final QA:**
- Functional tests added: 19
- Additional QA tests: 24
- Total new tests: 43
- Total regression suite: 618 passed
- Windows pytest execution time: 6.57s
- Ruff: passed
- Mypy: passed (26 source files)
- Dependency check: passed
- Git diff check: passed

**Remaining limitations:**
- Physical hardware validation pending.
- Diagnostic scenarios use synthetic engine data.
- Network fault injection and response delays deferred to Sprint 04.6.3.3.


### Fault Injection Engine

- Deterministic request-indexed fault scheduling.
- Seven fault kinds.
- Immutable fault definitions and schedules.
- Built-in profiles:
  - unstable_connection
  - slow_ecu
- Reset and independent engine instances.
- Strict parameter validation.
- No automatic profile repetition.
- No additional runtime dependencies.

TCP fault execution is planned for Sprint 04.6.3.3.2.

### TCP Fault Injection

- Deterministic fault scheduling.
- Response delays and fragmentation.
- Simulated connection loss.
- Missing, corrupted and truncated responses.
- Fault counter persistence across connections.
- Explicit reconnection.
- Async server shutdown and resource cleanup.
- End-to-end ElmDriver fault handling.
- Backward compatibility without fault injection.
- Read-only diagnostic safety.

### Quality Assurance

- 695 passing tests.
- 27 source modules checked by Mypy.
- Ruff formatting and linting passed.
- No broken dependencies.


### SSM2 Simulator

Standalone deterministic Subaru ECU and ELM327 simulator.

Features:

- Virtual ECU with configurable identity, capabilities and memory.
- Virtual ELM327 adapter with asynchronous TCP server.
- Read-only OBD-II and SSM2 CAN / K-Line support.
- Deterministic diagnostic scenarios and virtual clock.
- Configurable network fault injection.
- Standalone CLI with automatic virtual time progression.
- Loopback-only TCP binding.
- Graceful shutdown and resource cleanup.

#### Usage

```powershell
python -m subaru_mcp.simulator --help
python -m subaru_mcp.simulator --list-scenarios
python -m subaru_mcp.simulator --list-fault-profiles
```

Start a simulated P0304 diagnostic scenario:

```powershell
python -m subaru_mcp.simulator --scenario p0304_hot_load --protocol 6 --port 35000
```

Freeze virtual time:

```powershell
python -m subaru_mcp.simulator --scenario p0304_hot_load --time-scale 0
```

Enable network fault injection:

```powershell
python -m subaru_mcp.simulator --fault-profile unstable_connection
```

#### Quality assurance

- 718 automated tests passed.
- Ruff and Mypy checks passed.
- No new external dependencies.
- Physical ELM327 and vehicle validation pending.

Diagnostic scenarios are synthetic and do not represent verified Subaru ECU behavior.

### Parameter Registry

- Immutable parameter definitions and read-only registry.
- Unified OBD-II and SSM2 parameter metadata.
- Strict address, byte length, protocol and capability validation.
- Reuse of existing OBD-II PID definitions.
- Parameter priorities and target polling frequencies.
- Explicit parameter source and provenance.
- Safe conversion identifiers without arbitrary expression execution.
- Deterministic lookup, filtering and alias support.
- Independent of diagnostic transport and ECU connections.

Validation: 80 dedicated registry tests, 810 total automated tests passing.

RomRaider definition import, ECU capability resolution and telemetry collection are planned for subsequent stages.

### RomRaider Parameter Definitions

- Secure XML parser with resource limits.
- Immutable parameter registry.
- Explicit parameter and unit selection.
- Eight supported SSM diagnostic parameters.
- Four safe arithmetic conversions.
- Source provenance and SHA-256 tracking.
- End-to-end CAN and K-Line simulator integration.
- Compatibility with four researched RomRaider XML versions.

Validation: 929 passing tests, Ruff and Mypy clean.


### Capability Discovery & Parameter Resolution

- Immutable capability resolution model.
- SUPPORTED, UNSUPPORTED and UNKNOWN parameter states.
- SSM capability resolution using ECU identity.
- Extended OBD-II PID discovery (0100 / 0120).
- Immutable OBD-II capability evidence.
- OBD-II capability resolution, including PID 0x33.
- Immutable resolved parameter catalog.
- Filtering by protocol, capability status and priority.
- Session-scoped capability snapshots.
- Supported parameter selection for future telemetry polling.
- End-to-end CAN and K-Line simulator integration.
- Independent SSM and OBD-II diagnostic sessions.
- Read-only ECU communication.

### Quality Assurance

- 1254 passing automated tests.
- Ruff formatting and lint checks passed.
- Mypy strict checks passed for 38 source files.
- No broken dependencies.
- Hardware validation pending.

### Telemetry Sample Model

- Immutable and hashable telemetry samples.
- Session ID and sequence number.
- Parameter Registry compatibility.
- SSM and OBD-II protocol identification.
- Timezone-aware UTC timestamps.
- Monotonic timestamps and request latency in nanoseconds.
- Validated finite numeric values and measurement units.
- Protocol-specific immutable raw responses.
- No additional runtime dependencies.
- 63 telemetry model tests.

### Clock Abstraction & Timestamping

- Structural Clock protocol.
- SystemClock with UTC and monotonic timestamps.
- Deterministic ManualClock with integer nanosecond arithmetic.
- Sub-microsecond remainder preservation.
- Independent UTC correction.
- Atomic state updates on invalid operations and overflow.
- Immutable RequestTiming model.
- Request latency measurement using monotonic time.
- TelemetrySample compatibility.
- 79 dedicated clock tests.
- No additional dependencies.

The clock implementation passed the 1396-test regression at Sprint 05.4.2.


- Immutable telemetry failure model.
- Data quality classification: GOOD, MISSING, INVALID, ERROR.
- Eight diagnostic failure categories.
- Unified telemetry record type.
- Optional raw evidence preservation for failed readings.
- 1470 automated tests passing.

- Unified diagnostic reading to telemetry sample mapping.
- OBD-II and SSM2 reading validation.
- Safe SSM2 parameter conversion.
- Diagnostic failure to telemetry failure mapping.
- Timestamp, latency, unit and raw evidence preservation.
- 1521 automated tests passing.


### Telemetry Sample Model & Timestamping

- Immutable telemetry samples and failure records.
- System and deterministic manual clocks.
- UTC timestamps and monotonic request timing.
- Data quality classification and failure representation.
- Unified OBD-II and SSM2 telemetry mapping.
- Safe parameter conversion and raw evidence preservation.
- End-to-end CAN and K-Line telemetry integration.
- Diagnostic fault injection integration.
- Priority polling scheduler architecture readiness.
- 1537 automated tests passing.


### Priority Polling Scheduler

- Immutable polling task model.
- Deterministic polling schedule construction.
- Capability-aware parameter selection.
- Protocol-specific polling schedules.
- Exact frequency-to-interval conversion.
- Nanosecond-based monotonic scheduling.
- Strict polling configuration validation.
- 1585 automated tests passing.

### Priority Scheduling Algorithm

- Deterministic priority-based polling task selection.
- Strict CRITICAL, HIGH, NORMAL and LOW priority ordering.
- Earliest-due selection within the same priority.
- Stable tie-breaking using original schedule order.
- Complete schedule validation.
- Immutable, side-effect-free selection.
- O(n) selection complexity.
- Independent SSM2 and OBD-II schedules.
- 43 dedicated unit and extended QA tests.


- Deterministic deadline and frequency management.
- Fixed-rate polling with phase preservation.
- Missed-period skipping without catch-up requests.
- Drift-free integer nanosecond scheduling.
- Next wakeup calculation with strict schedule validation.

- Dynamic Polling Configuration
  - Immutable polling overrides
  - Dynamic parameter enable/disable
  - Runtime frequency and priority adjustment
  - Atomic configuration updates
  - Capability and protocol validation
  - Deadline preservation and recalculation
  - Immutable catalog and schedule snapshots

- Overload & Starvation Prevention
  - Priority + Aging scheduling
  - Immutable and configurable aging policy
  - Deterministic fair task selection
  - Starvation prevention under sustained overload
  - Strict Priority fallback
  - Fixed Rate and Skip Missed Periods compatibility
  - Dynamic polling configuration compatibility
  - Long-running virtual overload testing

- Priority Polling Scheduler
  - Immutable polling schedule model
  - Capability-aware parameter selection
  - Deterministic priority scheduling
  - Fixed Rate and Skip Missed Periods
  - Dynamic polling configuration
  - Priority + Aging overload management
  - Starvation prevention under simulated overload
  - SSM2 and OBD-II integration acceptance
  - Telemetry mapping integration
  - Collector readiness architecture

- Telemetry Collector (in progress)
  - Collector architecture and session model
  - Immutable SessionConfig
  - Immutable SessionSnapshot
  - Session lifecycle state definitions
  - Session metadata validation
  - UTC timestamp validation
  - Failure reason representation
  - Independent default aging policies

### Diagnostic Session Lifecycle

- Deterministic diagnostic session state machine.
- Six lifecycle states and eight allowed transitions.
- Immutable session snapshots and historical state isolation.
- Strict transition and dependency validation.
- UTC lifecycle timestamp management.
- Atomic state transitions on clock and validation failures.
- Terminal state protection.
- ManualClock integration.
- 66 dedicated lifecycle tests.

### Diagnostic Reading Execution

- Unified diagnostic reading executor for OBD-II and SSM2.
- Strict session, protocol, task and sequence validation.
- Single diagnostic read per execution.
- Monotonic request latency measurement.
- UTC completion timestamps.
- Integration with existing telemetry mapping.
- Support for all four approved SSM conversions.
- Raw diagnostic data and metadata preservation.
- Exception and asynchronous cancellation propagation.
- No automatic retries or protocol switching.
- Independent client resource ownership.
- 47 dedicated diagnostic executor tests.


### Async Telemetry Collection Loop

- Sequential asynchronous diagnostic polling.
- Priority-based scheduling with aging support.
- Monotonic deadline management without catch-up bursts.
- Deterministic sequence numbering.
- Interruptible waiting and graceful stop.
- Cancellation and exception propagation.
- Async callback delivery with backpressure.
- One-shot collection loop execution.
- Deterministic testing with injectable clock and waiter.

### Sprint 05.6.4 QA

- Full regression: 2015 tests passed.
- Ruff: All checks passed.
- Mypy: 55 source files, no issues.
- Runtime dependencies: 0.
- Hardware validation: Pending.


### Failure Classification & Policy

- Diagnostic exception classification.
- Reuse of existing exception hierarchy.
- Strict NO DATA recognition.
- Protocol-aware continuation policy.
- Conservative failure handling.
- Explicit session validity requirement.
- Cancellation excluded from diagnostic failures.
- Exception integrity preservation.
- Deterministic, side-effect-free classification.

### Sprint 05.6.5.1 QA

- Full regression: 2089 tests passed.
- Ruff: All checks passed.
- Mypy: 56 source files, no issues.
- Runtime dependencies: 0.
- Hardware validation: Pending.


### Failure-Aware Diagnostic Execution

- Immutable diagnostic outcomes containing telemetry records and original exceptions.
- Failure-aware execution through `DiagnosticReadingExecutor.execute_record()`.
- Diagnostic exception classification and failure record generation.
- Monotonic request latency and UTC completion timestamps for successful and failed requests.
- Preservation of available raw diagnostic evidence.
- Primary exception preservation during secondary failures.
- Cancellation propagation without synthetic telemetry records.
- Backward compatibility with `DiagnosticReadingExecutor.execute()`.
- No automatic retries, reconnection, protocol fallback, or ECU writes.

**Validation:** 49 targeted tests, 47 backward compatibility tests, and 2138 full regression tests passed.

### Failure-Aware Collection Loop

- Failure-aware telemetry collection through `TelemetryCollectionLoop.run_records()`.
- Unified publication of successful and failed telemetry records.
- Shared sequence and deadline management.
- Integration with diagnostic failure classification and continuation policy.
- Explicit session validity provider for recoverable OBD-II NO DATA responses.
- Fatal failure publication before collection termination.
- Primary exception preservation during secondary failures.
- Active request and publication cancellation handling.
- Graceful stop and shared one-shot execution state.
- Shared scheduling logic with backward-compatible `run()`.
- No automatic retries, reconnection, protocol fallback, or ECU writes.

**Validation:** 22 targeted tests, 32 backward compatibility tests, and 2160 full regression tests passed.


### Diagnostic Session Ownership & Cancellation

- Unified diagnostic session management through `DiagnosticSessionOwner`.
- Integration with `SessionLifecycle` and the failure-aware collection loop.
- Explicit diagnostic resource initialization and cleanup callbacks.
- Graceful stop and stop-before-run handling.
- Shielded asynchronous resource cleanup.
- Repeated external cancellation handling.
- Primary exception preservation during secondary failures.
- One-shot session execution and concurrent run protection.
- Session configuration and clock consistency validation.
- Terminal lifecycle transitions after resource cleanup attempts.
- Backward compatibility with existing collection APIs.
- No automatic retries, reconnection, protocol fallback, or ECU writes.

**Validation:** 16 session owner tests, 22 failure-aware collection tests, 32 backward compatibility tests, and 2176 full regression tests passed.

**Known limitations:** Cleanup has no enforced timeout. Clock failures may prevent terminal lifecycle transitions. End-to-end resource ownership integration and physical hardware validation remain pending.


### Error Handling & Cancellation Integration

- End-to-end integration of diagnostic session ownership, failure-aware telemetry collection, diagnostic clients, ELM327 driver, and TCP transport.
- OBD-II, SSM2 CAN, and SSM2 K-Line integration through the TCP simulator.
- Recoverable OBD-II NO DATA handling when session validity is confirmed.
- Fatal diagnostic failure classification and failure record publication.
- TCP disconnect, timeout, corrupted, truncated, and fragmented response handling.
- Initialization and publication failure handling.
- Graceful stop and external cancellation handling.
- Shielded diagnostic resource cleanup.
- Primary exception preservation during secondary failures.
- Concurrent and repeated simulator shutdown validation.
- Simulator TCP cleanup cancellation defect EH-001 fixed.
- No automatic retries, reconnection, protocol fallback, or ECU writes.

**Validation:** 18 end-to-end integration tests, 8 simulator server tests, 22 simulator fault injection tests, 16 session owner tests, and 2194 full regression tests passed.

**Known limitations:** Cleanup has no enforced timeout. Complete background task leak freedom has not been formally established. Capability discovery remains outside session ownership initialization. Physical vehicle and ELM327 hardware validation remain pending.

### Runtime Polling Configuration

- Optional trusted resolved catalog for the existing telemetry collection loop.
- Synchronous, active-session configuration requests and immutable snapshots
  through `TelemetryCollectionLoop` and `DiagnosticSessionOwner`.
- Atomic enable/disable, frequency and priority changes using the existing
  scheduler configuration function; one bounded pending batch.
- Application only at a safe boundary after read, record delivery and failure
  policy; no-op requests do not increment the configuration revision.
- Monotonic deadline handling, interruptible empty-schedule waiting, retained
  fairness and continuous record sequence across configuration changes.
- Stop, fatal failure and cancellation discard uncommitted changes; resource
  cleanup and legacy collection APIs retain their existing contracts.
- Real diagnostic clients verified over the TCP simulator for OBD-II CAN,
  SSM2 CAN and SSM2 K-Line, including fault injection after a committed update.
- No new dependencies, automatic retries, reconnection, protocol fallback,
  arbitrary diagnostic commands or ECU writes.

**Sprint 05.6.6 passed final software QA on both platforms.** The 92
runtime configuration cases comprise 40 initial cases, 21 extended QA cases
and 31 final TCP integration cases. All are included in each full regression.

| Platform | Python | Full regression |
|---|---|---|
| Windows | 3.13.2 | 2286 passed in 24.99s |
| Linux | 3.12.16 | 2286 passed in 13.52s |

Ruff formatting and lint checks, strict mypy and `pip check` passed on both
platforms. Windows also passed `git diff --check`. See the
[final QA results](docs/specs/runtime-configuration-integration.md#final-qa-results).

**Known limitations:** Requests are single-event-loop only. The caller must
supply the catalog resolved from trusted session capability evidence. Admission
is not an application acknowledgement; configuration revisions are in-memory
only. No aggregate hardware rate budget, production session factory, external
MCP configuration API or durable revision history is introduced by this
stage. Existing cleanup timeout limitations remain. Physical vehicle and
ELM327 hardware validation are deferred until software development is complete.

### Telemetry Record Publication

`run_records()` and `DiagnosticSessionOwner.run()` await a single typed
consumer for both `TelemetrySample` and `TelemetryFailure`. Records reach
the callback in sequence order. The next diagnostic request waits for the
callback to return. Each committed record gets one publication attempt.
Delivery guarantees are outside this contract.

The existing callback and production code satisfy the publication contract.
Final QA on Windows with Python 3.13.2 passed all 2300 tests, including
eight publication unit cases and six TCP acceptance cases. The TCP cases
cover continuation and graceful stop with publication paused on OBD-II CAN,
SSM2 CAN and SSM2 K-Line. Hardware compatibility remains unverified.
[Publication contract](docs/specs/telemetry-record-publication.md) ·
[TCP acceptance tests](tests/integration/test_telemetry_record_publication_tcp.py).
