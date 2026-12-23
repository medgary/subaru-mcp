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

TCP не знает протокол; ELM управляет ASCII-обменом и состоянием; протокольный клиент валидирует семантику и ответы; guard проверяет разрешённые операции непосредственно перед отправкой. Сервис принимает ID параметров, не адреса или hex. Один worker владеет адаптером. SQLite writer не блокирует транспорт бесконечно; при переполнении фиксируется потеря и сбор останавливается по политике.

Предлагаемые MCP tools: get_capabilities, get_status, configure_logging, start_logging, stop_logging, query_samples, get_events, get_stats. Не реализованы. configure_logging меняет только локальный профиль с ревизией и проверкой лимитов. Replay не подключается к ECU. Схемы и численные пределы согласуются после probe.
