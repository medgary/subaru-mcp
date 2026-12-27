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

[MCP stdio](../specs/mcp-stdio.md) передаёт типизированные вызовы выбранному локально источнику. [Replay](../specs/replay.md) читает снимок одной сессии из SQLite v1. [Сервис записи](../specs/simulator-recording.md) подключается только к встроенному симулятору. Путь к файлу, режим и права задаются при запуске процесса. Операция configure_logging меняет только локальный профиль с проверкой ревизии и лимитов.
