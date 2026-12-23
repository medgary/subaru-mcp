# ADR 0002 — SSM2 transport

Статус: предлагаемое техническое решение для 04.3–04.4; политика reuse согласована пользователем.

Разделить pure body codec, K-Line frame codec, ELM CAN/K-Line transports, SSM client, registry. Начать с ECU 0x10, init и A8 single-shot; TCU, A0, continuous, write исключены. Codec валидирует формат, client и transport обеспечивают allowlist адресов из registry. Один владелец адаптера, один запрос в полёте, bounded timeout, закрытие при рассинхронизации, без автоматического retry. CAN и K-Line имеют разные init и framing; единый raw transport API наружу не предоставлять. ELM maxReadAddrs=1 до аппаратной проверки. Альтернативы: общий frame для CAN/K-Line отвергнут; копирование reference целиком отвергнуто из-за различий I/O и safety, но адаптация алгоритмов разрешена. Выбор физического транспорта после hardware QA.
