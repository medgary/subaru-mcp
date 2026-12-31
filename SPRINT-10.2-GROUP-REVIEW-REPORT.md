# Sprint 10.2 · Ревью группового симулятора

31.12.2026 · Агент Arena · кандидат `29315263` · Python 3.11.2 в среде автора ревью;
Gate владельца на 3.13.2 и 3.12.12 — в таблице ниже.
Проверено чтение всех пяти модулей, обоих тестовых файлов, контракта и матрицы §10.
Вмешательств в код нет: только чтение, прогоны и пробы в `/tmp`.
Решение о приёмке остаётся за владельцем.

**Граница независимости.** Реализацию писал не я, но исправления `84bb41f`
(коды причин, публичный `parse_can_response`) и контракт `29315263` — мои.
По этим двум коммитам это саморевью; по остальному — внешнее.

**Вердикт: технических открытых вопросов нет; объявление приёмки — за владельцем.**
Gate закрыт владельцем 31.12.2026 на Python 3.13.2 и 3.12.12: по 3859 passed.
Дефектов P1 нет. Единственный пункт P2 — шаг стартов — закрыт решением
владельца 31.12.2026: правило закреплено контрактом и тестом.

## Standards

### S1 · P2 · шаг стартов в 4–10 раз строже D-05, закрыт решением владельца

[__init__.py, строка 164](src/subaru_mcp/simulator/group/__init__.py#L164) задаёт
`period = max(500 * n, ceil(1000 / hz))`, где `n` — число байтовых адресов.
D-05 в [§8.2 спецификации Live](docs/specs/live-mcp.md#L1536-L1545) требует
минимальный интервал 250 мс для 1–4 ID и 500 мс для 5–8 ID. Замеры:

| Набор | `hz` | Адресов | Фактический шаг | Предел D-05 | Отношение |
|---|---|---:|---:|---:|---:|
| `CD` | 1,0 | 2 | 1000 мс | 250 мс | 4× |
| `A` | 1,0 | 2 | 1000 мс | 250 мс | 4× |
| `A`,`Z` | 1,0 | 3 | 1500 мс | 250 мс | 6× |
| `CDEFGH` | 0,2 | 6 | 5000 мс | 500 мс | 10× |
| `ABCDEFGH` | 0,2 | 10 | 5000 мс | 500 мс | 10× |
| `ABCDEFGH` | 0,1 | 10 | 10 000 мс | 500 мс | 20× |

Ужесточение безопасно, но означает, что симулятор не воспроизводит штатный
шаг 250 мс, разрешённый v1 для 1–4 ID, и не может служить эталоном расписания
для будущего реального пути. Слагаемое `500 * n` берёт число адресов, тогда
как D-05 говорит о числе ID, и в контракте не объяснено. T-GR-48 проверяет
только шаг 1000 мс при `hz=1`.

**Решение 31.12.2026 — вариант 1: закрепить ужесточение.** В контракт добавлен
раздел «Расписание стартов» с формулой, таблицей замеров и оговоркой, что
каденция 250 мс проверяется только на реальном пути в условиях QA-03A.
Правило держат семь новых тестов `test_group102_contract.py`:
шесть параметрических на формулу и один на недостижимость 250 мс.
Замеры владельца совпали с моими: 1000 и 5000 мс.

### S2 · P3 · ответная граница T-GR-05 не проверена

[test_codec_only_05](tests/unit/test_group102.py#L90-L93) утверждает длину
запроса 254 байта и отказ на 85 адресах. Матрица ждёт также ответ 85 байт.
Декодирование 84 адресов не покрыто ни одним тестом 10.2.

### S3 · P3 · у T-GR-29 нет отрицательной разности

[test_derived_29_30](tests/unit/test_group102.py#L307) проверяет `2` и `2`.
Матрица называет «неверный знак» риском. Проба: MAP 90 − BARO 100 = `-10`;
правый AVCS 5 − левый 9 = `-4`. Код верен, но тест знак не защищает.

### S4 · P3 · верхние границы поколений не проверяются

`validate` ограничивает `remaining ≤ 240`, `deadline_ms ≤ 60 000`,
`io_ms ≤ 5000`, `profile_revision ≤ 33`, `hz ≤ 1`. Для `generation` и
`grant_revision` есть только нижняя граница: `10**9` проходит проверку.
Для симулятора безопасно, но контракт таких значений не описывает.

### S5 · P3 · `successful_values` при сбое записи

Проба с `fault="disk"`: счётчики `(1, 2, 2, 2)` при `error="storage"` и пустом
архиве. Значения декодированы, но не записаны. Матрица T-GR-41 требует «ID не
подтверждены на диске», и это выполнено; неясно лишь, что означает четвёртый
счётчик. Уточнить формулировку в контракте, поведение не менять.

### S6 · P3 · `remaining` читает счётчики без блокировки

[__init__.py, строка 44](src/subaru_mcp/simulator/group/__init__.py#L44):
`self._grant.remaining - self.counters[1]`. `send` пишет `counters` под
блокировкой, свойство читает без неё. В синхронном симуляторе гонка не
проявляется, но свойство публичное и вызывается из другого потока в
[test_in_flight_27_51](tests/unit/test_group102_session.py#L18).

### S7 · P3 · неожиданное исключение обмена не описано контрактом

Проба: исключение `RuntimeError` внутри `exchange` пробрасывается наружу,
`GroupResult` не возвращается, сессия закрыта причиной `interrupted`, архив
недоступен, счётчики `(1, 2, 2, 0)`. Поведение разумное, но контракт
описывает только штатные отказы: `protocol`, `timeout`, `eof`, `storage`.

## Gate

Выполнено в этой среде. Пакет не установлен в venv (`import subaru_mcp`
падает), тесты работают через `pythonpath = ["src"]`; поэтому импорт и пробы
запускались с `PYTHONPATH=src`.

| Проверка | Команда | Результат |
|---|---|---|
| Групповые тесты | `pytest -q test_group102*.py` | **121 passed**; с тестом расписания — **128 passed** |
| Ruff | `ruff check src tests tools` | All checks passed |
| Формат | `ruff format --check src tests` | 309 files already formatted |
| mypy | `mypy src --platform win32` | Success, 111 файлов |
| Зависимости | `pip check` | No broken requirements |
| Полный прогон (3.11) | `pytest -q --continue-on-collection-errors` | `412 failed, 3180 passed, 47 errors` за 44,5 с |
| Gate владельца, 3.13.2 | `.venv\Scripts\python.exe` | 121 групповых, 184 регрессии, полный **3859 passed** за 267 с |
| Gate владельца, 3.12.12 | `.venv\qa064\sdk\Scripts\python.exe` | полный **3859 passed** за 390 с |

Целевые интерпретаторы: `.venv` — Python 3.13.2, `.venv\qa064\sdk` и
`.venv\qa064\core` — Python 3.12.12 (Anaconda). В launcher `py -0p` их нет,
обе версии живут только в venv.

Базовая линия до 10.2 — `412 failed, 3059 passed, 47 errors`; разница ровно
+121. Все 412 падений и 47 ошибок относятся к Python 3.11
(`sqlite3.connect(autocommit=...)`, PEP 695). Без
`--continue-on-collection-errors` прогон прерывается на 14 ошибках сбора —
это артефакт версии, не регрессия.

Gate на обеих целевых версиях выполнен владельцем 31.12.2026: `pip check` чист,
ruff и `ruff format --check` чисты, `mypy src` — 111 файлов на 3.13.2.
Заявление отчёта исполнителя «3851 passed» подтверждено сходимостью:
3851 + 8 новых контрактных тестов `84bb41f` = **3859**. После семи тестов
расписания в `9c2413e` арифметика даёт 3866; это расчёт, а не новый замер —
групповые 128 passed измерены, полный прогон перемеряется при следующем Gate.

## Чек-лист задания

| ID | Вердикт | Основание |
|---|---|---|
| R-01 | PASS | `git grep` по `src` не находит импортов пакета вне его самого |
| R-02 | PASS | `test_foreign_plan`, `test_replay_and_race_19`, проба: второй `prepare` делает первый план `stale` |
| R-03 | PASS | 14 отказов до отправки в `test_denied_*`; пробы причин `invalid context`, `range`, `limit`; счётчики и архив не меняются |
| R-04 | PASS | `retry`/`fallback` в пакете нет; после отказа повторный `send` получает `Denied` |
| R-05 | PASS с уточнением | `Value` содержит только `key/value/quality/unit`; адреса и позиции остаются в `result.plan`, что контракт допускает. Формулировка задания была строже контракта |
| R-06 | PASS | `test_one_exact_exchange[ZA]` даёт `(3, 258)`; `test_swap_35` — 513 при перестановке, перестановка не заявляется обнаруженной |
| R-07 | PASS | `budget`/`size`/`overlap`/`single address`/`unknown` достижимы и различимы (`test_group102_contract.py`) |
| R-08 | PASS | `parse_can_response` публична; `_parse_response` остался только в `ssm/kline.py` |
| R-09 | PASS | 128 passed, счётчики успешных случаев прежние |
| R-10 | PASS, отклонение снято | D-22 входит в матрицу (T-GR-29, T-GR-30), значит и в §8 п.6. `difference()` — не расширение объёма |
| R-11 | PASS | Шаг стартов закреплён разделом контракта и тестом — см. S1 |
| R-12 | PASS | Границы точные: 240/241, 60 000/60 001, 5000/5001, 0,1/0,099, 1,0/1,01, ревизия 33/34; `cap=99` не расширяет предел N=10 |
| R-13 | PASS | `46b1271` аддитивен (136 файлов, +5648); `84bb41f` в производственном коде меняет только `ssm/can.py` |
| R-14 | PASS | Обе редакции 1 помечены черновиками и ссылаются на `-2`; самоссылка исправлена |
| R-15 | PASS | Все 23 ссылки с диапазонами строк разрешаются в существующие файлы; две сместившиеся исправлены в `29315263` |
| R-16 | PASS | `README.md:113` и строка 10.2 в `ROADMAP.md`: готово к ревью, 128 тестов, приёмка не объявлена |
| R-17 | PASS с оговорками | 48 сценариев подтверждены прямо, 1 косвенно, 2 частично — таблица ниже |
| R-18 | PASS | Gate владельца: 3859 passed на 3.13.2 и 3.12.12; 3851 + 8 контрактных = 3859 |
| R-19 | PASS | `git ls-files` не содержит `pytest-of*` и `.gigacode`; `git check-ignore` подтверждает правила 47 и 49 |

## Матрица T-GR

`G` — [test_group102.py](tests/unit/test_group102.py), `S` — [test_group102_session.py](tests/unit/test_group102_session.py).

| T-GR | Свидетельство | Вердикт |
|---|---|---|
| 01 | `test_ssm_client.py` (путь A) + R-01: группа не подключена | косвенно |
| 02 | `G[CD]` | PASS |
| 03 | `G[CDEF]` | PASS |
| 04 | `G[CDEFGHI]`, 7 ID в двух кадрах CAF1 | PASS |
| 05 | `G test_codec_only_05` — только запрос 254 | частично (S2) |
| 06 | `G[A]` | PASS |
| 07 | `G[AB]` | PASS |
| 08 | `G[ABCDEFGH]`, счётчики `(1, 10, 8, 8)` | PASS |
| 09 | `G test_denied[("A","A")]` | PASS |
| 10 | `G test_denied[("C","alias")]` | PASS |
| 11 | `G[("A","unknown"),("A","ambiguous")]`, `S[ambiguous]` | PASS |
| 12 | `G[("P52","P53")]`, `S[P52,P53]` | PASS |
| 13 | `G[("P48","P49")]`, `S test_scoped_candidate_13` | PASS |
| 14 | `G[("A","rom")]`, `S[rom]` | PASS |
| 15 | `G[("A","obd")]`, `S[obd]` | PASS |
| 16 | `G test_second_gate[...]`: `revoked`, `stopped` | PASS |
| 17 | `G test_second_gate`: `identity`, `catalog_version` | PASS |
| 18 | `G test_second_gate`: `profile_revision`, `grant_revision`, `generation`, `session`, `owner` | PASS |
| 19 | `G test_replay_and_race_19` (2 потока — ровно один обмен), `S test_two_fresh_requests_no_cached_grant` | PASS |
| 20 | `G test_terminal_errors[opcode]` | PASS |
| 21 | `G[short, long, extra_line]` | PASS |
| 22 | `G[timeout, no_data, eof]` | PASS |
| 23 | `G test_budget_23_25_26[remaining=5]`, `S test_budget_does_not_reset_23` | PASS |
| 24 | `G test_denied[tuple("ABCDEFGHI")]` | PASS |
| 25 | `G test_budget_23_25_26[hz=1.0]`, `[remaining=241]` | PASS |
| 26 | `G test_budget_23_25_26[queue_free=False]`, `G test_writer_changed_between_gates` | PASS |
| 27 | `G test_deadline_27_51`, `S test_in_flight_27_51[5000, 5001]` | PASS |
| 28 | `G test_archive_28_31_38_47_50`, `S test_multiple_packets_28_38_47` | PASS |
| 29 | `G test_derived_29_30` — только положительные разности | частично (S3) |
| 30 | `S test_derived_provenance_30`, ветви `None` в `G` | PASS |
| 31 | `S test_failed_tail_31_41_47`, `G test_archive` | PASS |
| 32 | `G test_no_stream_32` | PASS |
| 33 | `G test_transport_33_45_46[max=1]` | PASS |
| 34 | `G test_conversion_34` | PASS |
| 35 | `G test_swap_35` | PASS |
| 36 | `G test_expired_before_send_36`, `S test_expiry_stays_terminal_36` | PASS |
| 37 | `G test_plan_substitution_37`, `S test_second_gate_tamper_37` | PASS |
| 38 | `G test_archive`, `S test_multiple_packets_28_38_47` | PASS |
| 39 | `G test_terminal_errors[negative]` | PASS |
| 40 | `G test_denied[(), ("C",)]`, `G test_group_of_eleven_addresses` | PASS |
| 41 | `G test_writer_41`, `S test_failed_tail_31_41_47` | PASS |
| 42 | `G[CDEFGH]` — 6 ID, тело 7 байт, один пакет | PASS |
| 43 | `G test_padded_43` | PASS |
| 44 | `G[padding, partial_pad, extra_line]` | PASS |
| 45 | `G test_transport_33_45_46[max=2, CDEF]` | PASS |
| 46 | `G test_transport_33_45_46[multi_rx=False]` | PASS |
| 47 | `G test_archive`, `S test_multiple_packets_28_38_47`, `S test_failed_tail` | PASS |
| 48 | `G test_missed_48`, `S test_gaps_48`, `S test_exact_slot_48` | PASS |
| 49 | `G[ZA]` → `(3, 258)`, `G test_swap_35` → 513 | PASS |
| 50 | `G test_archive` (тот же ключ, другой результат), `S test_conflicting_redelivery_closes_session` | PASS |
| 51 | `G test_deadline_27_51[5001]`, `S test_in_flight_27_51[5001]` | PASS |

## Поправки к заданию

1. **R-10 снят.** Моё прежнее утверждение «`difference()` выходит за §8» неверно:
   D-22 входит в матрицу как T-GR-29 и T-GR-30, а §8 п.6 требует TDD для всех
   сценариев. Расширением объёма реализация не является.
2. **R-05 переформулировать.** Контракт не запрещает адреса в `GroupResult.plan`;
   скрытыми должны быть только raw и транспортные детали. Проверять следует
   состав `Value`.
3. **Остановка во время обмена — не дефект.** T-GR-27 прямо ждёт «все ID
   валидного пакета учтены … записан результат, закрытие по первой причине».
   `S test_in_flight_27_51` этому соответствует.
4. **В Gate на 3.11 нужен `--continue-on-collection-errors`.** Без него прогон
   прерывается на 14 ошибках сбора из-за отсутствия 3.12.

## Что остаётся владельцу

1. Объявить приёмку 10.2 или назвать недостающее. Технических блокеров нет:
   Gate на обеих версиях зелёный, замечаний P1 нет, P2 закрыт решением.
2. Приёмка 10.2 и любое решение по QA-03A этим отчётом не выдаются.
   Подключение к автомобилю остаётся отдельным решением по §9 границ.

## Свидетельства

Версии: Python 3.11.2, ruff и mypy из `.venv`. Время полного прогона 44,47 с.

| Файл | SHA-256 (16) |
|---|---|
| `simulator/group/__init__.py` | `88efa84ff6a7f6f3` |
| `simulator/group/plan.py` | `27a3ed7c0fa94e9d` |
| `simulator/group/exchange.py` | `1b220c16fd21dc80` |
| `simulator/group/archive.py` | `a58be01f043448d9` |
| `simulator/group/model.py` | `166d06e2ef36108a` |
| `ssm/can.py` | `4d1f160ac21d473b` |
| `docs/specs/ssm2-group-simulator.md` | `4e80355b3fd65a51` |
| `tests/unit/test_group102.py` | `8705da9425eac2a0` |
| `tests/unit/test_group102_session.py` | `0bfa5fce4cc324de` |
| `tests/unit/test_group102_contract.py` | `c2773b0ee6ebf7bb` |
