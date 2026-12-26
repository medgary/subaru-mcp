# Архитектура

```mermaid
flowchart TD
  MCP --> Service[Read-only diagnostic service]
  Service --> Collector[Telemetry collector / scheduler]
  Collector --> Registry
  Collector --> Store[SQLite]
  Collector --> Protocol[OBD-II / SSM client]
  Protocol --> Guard[Validated request policy]
  Guard --> ELM[ELM327 driver]
  ELM --> TCP[TCP transport]
  ELM --> Sim[Simulator]
  Store --> Replay
```

TCP не знает протокол; ELM управляет ASCII-обменом и состоянием; протокольный клиент валидирует семантику и ответы; guard проверяет разрешённые операции непосредственно перед отправкой. Сервис принимает ID параметров, не адреса или hex. Один worker владеет адаптером.

[Писатель SQLite v1](../specs/sqlite-persistence.md) выполняет одну операцию в выделенном потоке. Сборщик ждёт её результата перед следующим опросом. Параллельная отправка отклоняется. При ошибке записи сбор останавливается, а ранее подтверждённые данные остаются доступны.

Предлагаемые MCP tools: get_capabilities, get_status, configure_logging, start_logging, stop_logging, query_samples, get_events, get_stats. Не реализованы. configure_logging меняет только локальный профиль с ревизией и проверкой лимитов. [Replay](../specs/replay.md) читает снимок одной сессии из SQLite v1 и не подключается к ECU. Путь к файлу выбирается локально.
