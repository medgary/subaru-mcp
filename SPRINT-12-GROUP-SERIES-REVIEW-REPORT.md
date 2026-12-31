# Независимое ревью Sprint 12 · кадровая диагностика группового чтения и период 450 мс

**Первой строкой фиксируем расхождение вершины и задания:** ветка `arena/a31348d3-subaru-mcp` на момент ревью — `b356ca9f70094f12f60df3bfea121b60480da3a6`, совпадает с `origin/arena/a31348d3-subaru-mcp`. Задание называет базой `a4b66f4^`, но `a4b66f4^` = `b2a9c37` — это и есть коммит с кадровыми метками, то есть объявленная база **уже содержит весь код Sprint 12**; `git diff 'a4b66f4^' HEAD` — 7 документных файлов, `+257 / −15`, `git diff 'a4b66f4^' HEAD -- src/ tests/` пуст. Поэтому дельта проверена по двум срезам: объявленный `a4b66f4^..HEAD` (документы) и фактический Sprint 12 `53b24f9..HEAD` / `2a49c33..HEAD` (10 файлов кода и тестов, `+369 / −15`; вместе с `697fdbd` — 10 файлов, `+369 / −15` от `2a49c33`). Проверено также, что `b2a9c37`, `2469cc4`, `697fdbd` — предки вершины, а `2a49c33` и `a4b66f4^` — предки `HEAD` (`git merge-base --is-ancestor` → exit 0).

| Атрибут | Значение |
|---|---|
| Кандидат | `b356ca9f70094f12f60df3bfea121b60480da3a6`, ветка `arena/a31348d3-subaru-mcp` |
| Объявленная база | `a4b66f4^` = `b2a9c3752d6eb95acf47ac3b6e9efab7308bf95f` — предок `HEAD`; **включает правку timings** |
| Фактическая дельта Sprint 12 | `2a49c33..HEAD` по `src/ tests/`: 10 файлов, `+369 / −15`; полный диф `2a49c33..HEAD`: 26 файлов, `+1322 / −94` |
| Регрессионная точка | `d8932fe` (приёмка QA-03B для двух адресов, 22/22 в `test_qa03a_segmented.py`) → `b2a9c37` (timings: 21/22, падение) |
| Рабочие деревья | `/tmp/review-tip` (`b356ca9`), `/tmp/review-s12-base` (`2a49c33`), `/tmp/s12-mutation` (мутации, дерево возвращено в чистое), `/tmp/review-base` (`835813a`); `/tmp/w-d8932fe`, `/tmp/w-b2a9c37` — временные, удалены |
| Сессионная ветка | `arena/0ab69b67-subaru-mcp`, `HEAD=d7889ee`, не переключалась, `git diff` пуст |
| Время прогона | 31.12.2026, 17:00–18:00 UTC |
| Интерпретатор | Python **3.11.2** (`/usr/bin/python3`); `python3.12` и `python3.13` в среде отсутствуют |
| Инструменты | pytest **9.2.0**, pytest-asyncio, ruff **0.17.8**, mypy **2.5.0** (compiled), pip 23.x |
| Команды | `cd /tmp/review-tip && PYTHONPATH=src python3 -m pytest ...`; `python3 -m ruff ...`; `python3 -m mypy ...` |

Ревью только читает: код и документы в ветке не менялись, аппаратные прогоны не запускались (адаптер `192.168.0.10` не трогался), симулятор доказательством поведения на автомобиле не считался. В отчёте только хеши и длины, без VIN, ROM ID, SSM ID и сырых байтов идентичности.

## 1. Таблица R-01…R-17

| ID | Вердикт | Доказательство (команда / `файл:строка`) |
|---|---|---|
| R-01 | **FAIL (P1-01)** | На реальном `perf_counter` последовательность команд не изменилась: зонд `/tmp/s12-wire.py` (5 сценариев: 2 адреса ok, 4 адреса ok, 4 адреса `no_data` на последнем, отказ первого кадра, отказ `ATST 32`) на `2a49c33` и на `b356ca9` даёт **построчно одинаковые** `writes` и статусы (`diff` пуст). Но при **внедрённом часовом приборе** поведение изменилось: `mark()` (`src/subaru_mcp/ssm/segmented.py:131-135`) вызывает `self._clock()` на каждую метку, и `StepClock([0.0, 1.5])` (`tests/unit/test_qa03a_segmented.py:65-73`) расходуется метками до проверки окна (`segmented.py:199`). Зонд `/tmp/s12-r02-regression.py`: на `2a49c33` — `status=window_missed, frames_sent=1, clock_calls=2`, провод `…, '1008A80000000700', 'ATST 32', 'ATCAF1'`; на `b356ca9` — `status=rejected, frames_sent=2, clock_calls=12`, провод `…, '1008A80000000700', 'ATST FF', '2100080000000000', 'ATST 32', 'ATCAF1'`. Дополнительный вызов `_clock()` перед проверкой окна (`segmented.py:199`) сдвигает решение, меняя последовательность окон и кадров. Это же — причина падения штатного теста (см. R-17 и P1-01). |
| R-02 | **PASS** | `timings` только переносится и печатается: `SegmentedResult.timings` (`segmented.py:77`), `GroupReadResult.timings` (`can.py:75,178`), `runner.py:176-179`, `cli.py:82-90,140`. Ни один статус и ни одно решение об остановке от меток не зависят: `runner.py:267-274` смотрит только `not result.ok` / `not result.restored`. Зонд `/tmp/s12-r09.py`: `main` возвращает `0` на успехе и `1` на `no_data_last` одинаково с `--timings` и без него; `run()` структурно одинаков (различия только в `timings_requested` и самих метках); в выводе при отказе печатается одна строка `тайминги:` даже без флага, при успехе — 0 строк без флага и 2 с флагом. |
| R-03 | **PASS** (с оговоркой) | Зонд `/tmp/s12-r0304.py` (7 сценариев: 2 ok, 4 ok, 4 последний `no_data`, финальный `?`, первый `NO DATA`, отказ восстановления, короткий ответ): во всех `values == sorted(values)` → `True`, `all(v >= 0)` → `True`. Оговорка: метки и решение используют **один и тот же** внедрённый прибор, поэтому немонотонный прибор даст отрицательные дельты; это же корень P1-01. |
| R-04 | **PASS** | `~/s12-r0304.py`: при `no_answer` последняя метка обмена — `frame2_no_data`, `exchange_end` отсутствует; при `?` на финальном — `frame1_rejected`; при отказе первого кадра — `first_no_data`; `exchange_end` (`segmented.py:273`) стоит только на успешном пути и только когда ответ получен. Тест `test_the_answer_that_never_came_is_recorded_where_it_stopped` (`tests/unit/test_sprint12_diagnostics.py:147-156`) проверяет именно это. |
| R-05 | **PASS** | `segmented.py:149-160`: `restore_start` → `ATST 32` → `restore_timeout` → `ATCAF1` → `restore_caf1`, при отказе — `restore_failed`; порядок проверок не менялся, `restored = False` по-прежнему после ответа. `can.py:166-169` (`if result.restore_failed: await self._close()`) не тронут. Прогон `/tmp/s12-r0304.py` `restore-fail`: `status=ok restored=False`, последняя метка `restore_failed`, `restore_caf1` нет; тест `test_a_failed_restore_is_recorded_after_the_answer` (`test_sprint12_diagnostics.py:159-168`) зелёный. |
| R-06 | **PASS** | `runner.py:248,263-265`: `gap_ms = round(started_at_ms - previous_end, 1)`, у первого чтения `previous_end is None` → `None` (`:179`); `started_at_ms` снимается до `read_group`, `previous_end` — после возврата предыдущего чтения. Зонд на симуляторе (`tests/integration/test_qa03b_product_path.py`): `started_ms 205.0, exchange_end_ms 205.9, gap_ms None`; второе чтение `gap_ms 300.6` при `period_ms 300`. Тест `:63-65`: `second["gap_ms"] is not None`, `period_ms - 1 <= gap_ms`, `second["started_ms"] > first["started_ms"]`. |
| R-07 | **PASS** | Диф ключей отчёта `2a49c33` → `b356ca9`: `schema` `qa03b/v1` → `qa03b/v2` (`runner.py:25`); в корне добавлен `timings_requested`; в `samples` добавлены `timings`, `started_ms`, `exchange_end_ms`, `gap_ms`; старые ключи (17 в корне, 7 в сэмпле, 10 в `summary`) присутствуют без переименований и удалений (сверено печатью `sorted(keys)` на обоих деревьях). `summary` не изменён. |
| R-08 | **PASS** (прямая проверка сырого JSON — «нет свидетельства») | `segmented.py` кладёт только метки и числа; `runner.py:156-181` формирует `identity` из `hardware_qa03a/identity.py:24-33`: `declared_length, received_bytes, lines, buffer_full, padded, complete, sha256_16`; структурный тест `tests/integration/test_qa03b_product_path.py:164-177`. Зонд `/tmp/s12-sensitive.py` по тексту `QA-03B-RESULTS.md` §2b–§2c (2448 симв.): `sha256=False`, `105=False`, длинных hex нет, `VIN/ROM/SSM=False`. **Ограничение:** сырые JSON прогонов 9 и 10 (`qa03b-series.json`, `qa03b-series-2.json`) лежат вне репозитория и в `QA-03B-RESULTS.md:174-179` не перечислены, поэтому прямой redaction-проверки этих файлов нет — только по коду и по тексту отчёта. |
| R-09 | **PASS** | `cli.py:82-90`: печать меток, если `not timings` → выход, если `status == "ok" and not always` → выход; `always=bool(report.get("timings_requested"))` (`:140`), флаг не влияет на `run()` (`runner.py:86` пишет только `timings_requested`) и на код возврата (`cli.py:79`). Зонд `/tmp/s12-r09.py`: `exit 0` и `exit 1` одинаковы с флагом и без; при успехе без флага 0 строк `тайминги:`, с флагом 2; при отказе строка печатается всегда. `--timings` не отменяет `--accept-group-read`: `parse_arguments([...,"--timings"])` → `ConfigurationError: A group read must be acknowledged with --accept-group-read`; с `--accept-group-read` `timings=True`, без флага `False`; `render_help()` содержит `--timings` и `450 ms`, не содержит `400 ms`. |
| R-10 | **PASS** (с P3-02 по формулировкам) | `runner.py:27` `{2:300, 3:300, 4:450}`; `config.py:157-158` и `test_qa03b_config.py:106-113` согласованы; периоды 2 и 3 адресов не менялись (`git diff 2a49c33 HEAD` — только ключ `4`). `356,8 · 1,15 = 410,32 ≤ 450`, запас 39,7 мс. В `docs/specs/ssm2-group-read.md:136,142` и `SPRINT-11-GROUP-READ-SDD.md:104,113,124` худшим назван `370,3 мс` → `425,8`, запас 24 мс (5 %) — это другой, более ранний замер, и он тоже укладывается в 450. Оба числа согласуются с 450, но «худший за всё время» в `QA-03B-RESULTS.md:113` назван неверно (см. P2-01). Мутация возврата `4:400` валит `test_four_addresses_through_the_product_path` (1 failed). |
| R-11 | **PASS** | `git diff 2a49c33 HEAD -- src/subaru_mcp/ssm/policy.py src/subaru_mcp/ssm/group.py src/subaru_mcp/ssm/values.py src/subaru_mcp/mcp src/subaru_mcp/hardware/cli.py src/subaru_mcp/collector src/subaru_mcp/scheduler src/subaru_mcp/catalog` пуст. `SsmReadPolicy` по-прежнему однобайтовый, `SsmGroupReadPolicy` — единственный вход; `runner.py` не добавляет ни повторов, ни деградации. |
| R-12 | **PASS** | Мутации в `/tmp/s12-mutation` (дерево возвращено в чистое, `git status` пуст). На наборе из трёх файлов, где живут новые тесты (`test_sprint12_diagnostics.py`, `test_qa03b_config.py`, `test_qa03b_product_path.py`, 32 теста): снять `mark(f"window:{wanted}")` → `3 failed, 29 passed`; убрать `timings=result.timings` в `can.py` → `6 failed, 26 passed`; убрать блок `gap_ms` → `1 failed, 31 passed`. Заявленные 3 / 6 / 1 воспроизводятся **точно**. Если добавить `test_qa03b_cli_simulator.py` (34 теста) — 4 / 7 / 1: разница только в CLI-тесте, который тоже ловит обе первые мутации. |
| R-13 | **PASS** (с P3-04) | `test_sprint12_diagnostics.py:105-168` проверяет порядок (`labels.index(...) < labels.index(...)`), наличие и отсутствие меток, монотонность и неотрицательность — без привязки к конкретным числам. `test_the_window_of_each_continuation_is_visible` (`:135-144`) и `test_the_answer_that_never_came_is_recorded_where_it_stopped` (`:147-156`) проверяют смысл окна. Замечание P3-04: имя `test_marks_are_monotonic_and_start_at_zero` обещает старт от нуля, а проверяет только `>= 0`; первая метка `configured` реально приходит на ~100 мс (`QA-03B-RESULTS.md:87`). |
| R-14 | **PASS** | Мутация `permits` → `… or True` в `group.py` валит `test_a_refused_group_sends_nothing_at_all` (`FAILED tests/unit/test_sprint12_diagnostics.py::test_a_refused_group_sends_nothing_at_all`, плюс 7 падений в `test_sprint11_group.py`). Мутация обмена `TIMEOUT_FINAL`/`TIMEOUT_INTERMEDIATE` валит `test_the_window_of_each_continuation_is_visible` (1 failed, 33 passed). Оба теста не пустые. |
| R-15 | **FAIL (P2-01)** | Документы завышают доказанность и противоречат друг другу. `QA-03B-RESULTS.md:107` — «наиболее вероятная причина — ECU не успевал восстановиться», а `:116` — «Причина отказа серии установлена: недостаточная пауза…». `SPRINT-12-GROUP-SERIES-TASK.md:4` — «Причина отказа серии установлена и подтверждена двумя сериями», но `:25` — «Осталось: **причина отказа серии не установлена.**»; `ROADMAP.md:12` — «причина найдена», `:14` — «Причина отказа серии на четырёх адресах пока не установлена». `QA-03B-RESULTS.md:96` и `SPRINT-12-GROUP-SERIES-TASK.md:120` — «`frame1_no_data` приходит на 74–80 мс после отправки», что не совпадает с приведённой там же трассой (`320 − 239 = 81` мс) и с кодом. Наконец, `QA-03B-RESULTS.md:113` — «Худший замер на четырёх адресах за всё время — 356,8 мс», хотя в этом же файле `:20,47,49,52` зафиксирован `370,3 мс`. Формулировки «две серии по 10 чтений, 20 обменов, 0 отказов» (без «всегда работает») соблюдены — это плюс, но уровень доказанности причины и «худший замер» описаны неверно. |
| R-16 | **PASS** (с P2-02) | История видна: `QA-03B-ACCEPTANCE.md:75-83` одновременно показывает `[x] принято полностью`, соседний невыбранный пункт «принято для двух адресов; четыре — отдельная работа» и явное пояснение «Сначала было принято для двух адресов; после закрытия З-1 (D-21) и двух подтверждающих серий…». Следы первого этапа сохранены в `QA-03B-RESULTS.md` §3. Замечание P2-02: в шапке акта по-прежнему `вершина faec24a` (`:4`) и «D-17, Sprint 11» (`:3`), а §3 «Что установлено» пункты 4 и 5 (`:42-44`) всё ещё утверждают «Серия на четырёх адресах не держится» и «Задержка растёт по ходу сессии», что противоречит C5/C6 (`:28-29`) и §4 З-2 (`:55`). |
| R-17 | **FAIL · «нет свидетельства» по целевым версиям** | На 3.11.2: `ruff check .` → `All checks passed!`; `ruff format --check src tests docs tools` → `436 files already formatted`; `pip check` → `No broken requirements found.`; `git diff --check` (к `a4b66f4^` и к `2a49c33`) чист; `mypy src --platform win32` → `Success: no issues found in 126 source files`; `mypy src` на Linux → 1 ошибка `src/subaru_mcp/hardware/config.py:250: Module has no attribute "WinDLL"` (унаследовано, не дельта). Python 3.12/3.13 в среде нет, поэтому Gate на целевых версиях не подтверждён. **Полный `pytest` на вершине не чист и даёт новое детерминированное падение:** `PYTHONPATH=src python3 -m pytest -q -W error --continue-on-collection-errors` → `412 failed, 3354 passed, 47 errors in 53.61s` (`/tmp/s12-full.txt`) против `411 failed, 3344 passed, 47 errors` на `2a49c33` (`/tmp/s12-base2-full.txt`); списки `FAILED`/`ERROR` совпадают построчно, кроме одной строки: `FAILED tests/unit/test_qa03a_segmented.py::test_late_flow_control_keeps_the_second_frame_back`. Тест детерминирован (5 из 5 падений на вершине, 3 из 3 зелёных на `2a49c33`), от версии Python не зависит. Целевой набор Sprint 12 (34 теста, `-W error`) — `34 passed`; но собранный набор вырос 3788 → 3799 (+11 новых тестов), все 11 проходят, а одна ранее зелёная проверка сломана. |
| **Итого (17 пунктов)** | **14 PASS / 3 FAIL / 0 отдельно «нет свидетельства»** | FAIL: R-01 (P1-01), R-15 (P2-01), R-17 (P1-01 + отсутствие 3.12/3.13). Внутри R-08 и R-17 есть ограниченные «нет свидетельства»: сырые JSON прогонов 9/10 и целевые интерпретаторы. |

## 2. Два вывода из §4 задания

### 2.1 Вердикт: **«не готов»**

Блокирующее — **P1-01**: правка кадровых меток изменила наблюдаемое поведение обмена при внедрённом часовом приборе и сломала существующий тест QA-03A.

### 2.2 Прослеживание обмена по коду (§3.1 задания)

Трасса прогона 9 из `QA-03B-RESULTS.md:87-89` сверена с местами меток в `src/subaru_mcp/ssm/segmented.py`; все метки стоят там, где их ставит код, и в том порядке:

| Метка | Значение из трассы | Где ставится в коде |
|---|---|---|
| `configured` | 103 | `segmented.py:141` — после `ATCAF0`/`ATSH7E0`/`ATCRA7E8` и `configure_can` (`:137-140`); ~100 мс на конфигурацию CAN сходятся |
| `first_answered` | 205 | `segmented.py:172` — сразу после `_send` первого кадра |
| `flow_control` | 205 | `segmented.py:190` — после разбора flow control |
| `window:ATST 0A` | 239 | `segmented.py:225` — после `_set_timeout(TIMEOUT_INTERMEDIATE)` для промежуточного кадра |
| `frame1_sent` | 239 | `segmented.py:226` — непосредственно перед `_send` |
| `frame1_no_data` | 320 | `segmented.py:248` — `ElmResponseError` на промежуточном кадре, `answer_outcome = "no_data"` |
| `window:ATST FF` | 353 | `segmented.py:225` — окно финального кадра |
| `frame2_sent` | 353 | `segmented.py:226` |
| `frame2_answered` | 438 | `segmented.py:230` — ответ получен |
| `exchange_end` | 438 | `segmented.py:273` — после цикла кадров, только на успешном пути |
| `restore_start` | 438 | `segmented.py:151` — в `finally` до `ATST 32` |
| `restore_timeout` | 471 | `segmented.py:153` — после `ATST 32` (~33 мс) |
| `restore_caf1` | 508 | `segmented.py:155` — после `ATCAF1`; `restore_start → restore_caf1` ≈ 70 мс, как в `QA-03B-RESULTS.md:97-98` |

Порядок и смысл меток совпадают; `frame1_no_data` — это `ElmResponseError` (молчание промежуточного кадра), а не истечение 40 мс окна, что согласуется с текстом §2b. Разница `320 − 239 = 81` мс, а не «74–80 мс» (P2-01).

### 2.3 Мутации (R-12) и проверки R-14

| Мутация | Файл | Набор из 3 файлов (32) | Набор из 4 файлов (34) | Заявлено |
|---|---|---|---|---|
| снять `mark(f"window:{wanted}")` | `segmented.py:225` | 3 failed / 29 passed | 4 failed / 30 passed | 3 |
| убрать `timings=result.timings` | `can.py:178` | 6 failed / 26 passed | 7 failed / 27 passed | 6 |
| убрать блок `gap_ms` | `runner.py:263-264` | 1 failed / 31 passed | 1 failed / 33 passed | 1 |
| `permits` → всегда истинно (R-14) | `group.py` | `test_a_refused_group_sends_nothing_at_all` падает (+7 в `test_sprint11_group.py`) | — | обязан падать |
| обмен `TIMEOUT_FINAL` ↔ `TIMEOUT_INTERMEDIATE` (R-14) | `segmented.py:221` | `test_the_window_of_each_continuation_is_visible` падает (1/33) | — | обязан падать |
| `GROUP_PERIODS_MS[4]` → 400 | `runner.py:27` | `test_four_addresses_through_the_product_path` падает (1/27) | — | — |

Дерево `/tmp/s12-mutation` после всех мутаций возвращено в чистое (`git status --short` пуст, `HEAD=b356ca9`).

## 3. Находки

### P1 (блокирует приёмку)

**P1-01 · Кадровые метки изменили поведение обмена и сломали существующий тест QA-03A**
- `src/subaru_mcp/ssm/segmented.py:131-135`: `started = self._clock()` и `mark()` вызывают внедрённый часовой прибор на **каждую** метку; `_exchange` по-прежнему читает `sent_at = self._clock()` (`:169`) и проверяет окно `self._clock() - sent_at > self._window` (`:199`). Метки стоят между этими вызовами, поэтому число обращений к прибору изменилось с 2 до 12 на сценарий, и при пошаговом приборе проверка окна получает уже другое значение.
- Следствие: `tests/unit/test_qa03a_segmented.py::test_late_flow_control_keeps_the_second_frame_back` (файл не менялся с `cb32540`) теперь детерминированно падает: ожидался `WINDOW_MISSED`, получен `REJECTED`, при этом на провод ушёл второй кадр и `ATST FF` (`status=rejected frames_sent=2`, `timings=[… 'window:ATST FF', 'frame1_sent', 'frame1_rejected' …]`). На `2a49c33` и `d8932fe` — `22 passed`; на `b2a9c37` и `b356ca9` — `21 passed, 1 failed` (5 из 5 повторов падения на вершине, 3 из 3 зелёных на базе). В полном прогоне это ровно та единственная лишняя строка `FAILED` (`/tmp/s12-failures.txt` против `/tmp/s12-base2-failures.txt`).
- Это и есть нарушение R-01 по существу («метки не меняют поведение обмена») и R-17: полный `pytest` на вершине не может быть чистым ни на 3.11, ни на 3.12/3.13 — дефект не зависит от интерпретатора. Внедрение меток внутри обмена сделано в `b2a9c37`, то есть внутри изменения Sprint 12, а не в базе; объявленная в задании база `a4b66f4^` совпадает с `b2a9c37` и потому этого дефекта уже содержит.
- Воспроизведение: `cd /tmp/review-tip && PYTHONPATH=src python3 -m pytest -q -p no:cacheprovider tests/unit/test_qa03a_segmented.py::test_late_flow_control_keeps_the_second_frame_back` → `1 failed`; `cd /tmp/review-s12-base && …` → `1 passed`. Зонд `/tmp/s12-r02-regression.py` показывает расхождение провода и счётчика вызовов.
- Направление исправления (ревью не правит): метки должны иметь **собственный** источник времени (например, отдельный монотонный прибор, не пересекающийся с внедрённым `clock` решения), либо решение об окне должно приниматься по значению, снятому до меток; число обращений к внедрённому прибору обязано остаться прежним. Тест QA-03A и его `StepClock` ослаблять нельзя.

### P2 (не блокирует код, но требует правки документов; R-15/R-16)

**P2-01 · Противоречия и завышенная доказанность в документах (R-15)**
- `QA-03B-RESULTS.md:107` «наиболее вероятная причина» против `:116` «Причина отказа серии установлена»; `SPRINT-12-GROUP-SERIES-TASK.md:4` «установлена и подтверждена» против `:25` «Осталось: причина отказа серии не установлена»; `ROADMAP.md:12` «причина найдена» против `:14` «пока не установлена»; `QA-03B-ACCEPTANCE.md:42-44` (пункты 4–5 §3 «не держится», «Задержка растёт») против `:28-29` (C5/C6 «выполнен») и `:55` (З-2 «закрыт»). `QA-03B-RESULTS.md` §3 «Что не подтверждено: серия на четырёх адресах» (`:120-152`) остаётся в тексте без пометки, что вывод заменён §2b.
- `QA-03B-RESULTS.md:113` «Худший замер на четырёх адресах за всё время — 356,8 мс» противоречит `:20,47,49,52` (`370,3 мс`), `docs/specs/ssm2-group-read.md:136` и `SPRINT-11-GROUP-READ-SDD.md:113`. Правило D-20 выполняется при обоих значениях (`410,3 ≤ 450` и `425,8 ≤ 450`), но «худший за всё время» назван неверно, а запас в тексте задания (39,7 мс) и в контракте (24 мс) посчитан по разным замерам.
- `QA-03B-RESULTS.md:96` и `SPRINT-12-GROUP-SERIES-TASK.md:120`: «74–80 мс после отправки» против трассы `320 − 239 = 81` мс (`QA-03B-RESULTS.md:87-88`).
- Доказанность причины: сопоставлены две пары прогонов (400 мс — отказы, 450 мс — проходы) при неизменном обмене; это сильное, но косвенное свидетельство («изменена одна переменная»), и формулировка «установлена» без «наиболее вероятна» завышает уровень. Достаточно привести все документы к одной формулировке.

**P2-02 · Акт приёмки не сведён внутри себя (R-16)**
- `QA-03B-ACCEPTANCE.md:3-4`: шапка всё ещё «D-17, Sprint 11», «вершина `faec24a`», хотя §2 и §7 описывают прогоны 9 и 10 на 450 мс (`a4b66f4`/`9f2eb9a`/`685c6f2`).
- §3 «Что установлено» пункты 4 и 5 (`:42-44`) не отражают принятое §2/§4/§7. История приёмки при этом сохранена явно (`:75-83`) — это требование R-16 выполнено.

### P3 (не блокируют)

**P3-01 · `render_help()` разорвал предложение о VIN**
- `src/subaru_mcp/hardware_qa03b/config.py:162-168`: «The report names no VIN and no ROM identifier: identity is a length and a» → абзац про `--timings` → «truncated SHA-256 of the answer.» (`:162`, `:166`). Справка читается как два обрывка; текст следует переставить (`--timings` — после предложения об идентичности).

**P3-02 · Две разные формулировки худшего замера и запаса**
- `docs/specs/ssm2-group-read.md:136` / `SPRINT-11-GROUP-READ-SDD.md:113`: худший `370,3 мс`, запас 24 мс (5 %); `SPRINT-12-GROUP-SERIES-TASK.md:4,112-113` и `QA-03B-ACCEPTANCE.md:29`: худший `356,8 мс`, запас 39,7 мс (9 %). Оба верны для своего множества прогонов, но «худший за всё время» должен быть один — `370,3 мс` (прогон 7).

**P3-03 · Объявленная база и число коммитов в задании**
- `SPRINT-12-GROUP-SERIES-REVIEW-TASK.md:9,21`: «изменение из четырёх коммитов», «База сравнения — `a4b66f4^`». Фактически `a4b66f4^` = `b2a9c37` (коммит с метками), `a4b66f4..b356ca9` — пять документных коммитов, а весь код Sprint 12 лежит в `697fdbd`, `2469cc4`, `b2a9c37` (девять коммитов от `53b24f9`). База для повторного ревью — `53b24f9` (приёмка Sprint 11) или `d8932fe` (приёмка QA-03B).

**P3-04 · Имя теста обещает больше проверки**
- `tests/unit/test_sprint12_diagnostics.py:127-132`: `test_marks_are_monotonic_and_start_at_zero` проверяет `values == sorted(values)` и `>= 0`, но не то, что первая метка начинается с нуля (первая метка `configured` — около 100 мс на автомобиле). Либо переименовать, либо проверять `values[0]` отдельно.

**P3-05 · Изменение правила записи отчёта распространено на все QA-инструменты**
- `697fdbd` (в фактической дельте `53b24f9..HEAD`, но не в перечне §1 задания) изменил общий `_validate_output_path` (`src/subaru_mcp/hardware/config.py:303-311`): каталог `qa-evidence` внутри проекта теперь разрешён и для QA-02, QA-03A, QA-03B. Тесты добавлены только для QA-03B (`tests/unit/test_qa03b_config.py:76-96`); `QA-03A-CHECKLIST.md:116` и `docs/specs/hardware-qa02.md:46` всё ещё требуют «вне репозитория». Решение о расширении правила стоит зафиксировать явно в этих документах.

**P3-06 · Gate на целевых версиях и на полном наборе**
- `mypy src` (без платформы) на Linux даёт `src/subaru_mcp/hardware/config.py:250: Module has no attribute "WinDLL"`; с `--platform win32` — `126 файлов без замечаний`. Версии 3.12.12 и 3.13.2 в среде ревьюера отсутствуют; заявление `SPRINT-11-GATE.md` §4a о `4022 passed` относится к вершине до `b2a9c37` и на текущее дерево не переносится: набор вырос до 3799 (на 3.11, с 14 ошибками сбора) и содержит одно детерминированное падение (P1-01).

## 4. Отклонения, требующие решения владельца

1. **P1-01 (блокер):** исправить источник времени для меток, чтобы число обращений к внедрённому `clock` не менялось и `test_late_flow_control_keeps_the_second_frame_back` снова был зелёным; после правки повторить мутации (3/6/1) и полный прогон.
2. **P2-01/P2-02:** свести формулировки о доказанности причины, худшем замере (`370,3`) и «74–80 мс» (`81`) в `QA-03B-RESULTS.md`, `QA-03B-ACCEPTANCE.md`, `QA-03B-CHECKLIST.md`, `SPRINT-12-GROUP-SERIES-TASK.md`, `ROADMAP.md`; обновить шапку акта и §3 пункты 4–5.
3. **R-15/R-08:** прямой redaction-проверки сырых `qa03b-series.json` и `qa03b-series-2.json` у ревьюера нет — файлы вне репозитория; нужно либо приложить обезличенный фрагмент отчёта, либо ограничиться явным «нет свидетельства».
4. **R-17:** Gate на 3.12.12 и 3.13.2 после исправления P1-01 (полный `pytest`, `mypy`, `ruff`).
5. **P3-03:** исправить базу ревью в задании (сейчас `a4b66f4^` = `b2a9c37` уже содержит код).
6. **P3-05:** зафиксировать в документах QA-02/QA-03A, что `qa-evidence/` внутри проекта разрешён и для них.
7. **SDD §10.1** (место постоянного включателя группового чтения в продукте) по-прежнему открыт; настоящее ревью его не закрывает.

## 5. SHA-256 проверенных файлов

Формат: `sha256  байт  путь` (дерево `/tmp/review-tip`, `b356ca9`). Идентификаторы не публикуются.

```text
a21ab69fa89ea7a997a282d2f418f62255ea413bc85a8cc21949d21e70a035a3  7440  QA-03B-ACCEPTANCE.md
863ff7229f8c11483d831c8a68104cb396e0ba48947a32e1ecb221b9153fd8c0  13039  QA-03B-CHECKLIST.md
ac88036fceddc393c6e69eafe7e3b6d4b72df9a20c716ba52551754a2982596d  13292  QA-03B-RESULTS.md
a72fb4b26591cc0dc41fb0032b0a570c36bf360746fb8bb91441b5aaa6078883  52444  ROADMAP.md
07e56390f4b5a2d11e4add750a303ae60bca60343ee1159f75d4f750b4bf7930  14568  SPRINT-12-GROUP-SERIES-TASK.md
a75428c81278f09c931ffc6f48a9f8cc9d969d8d980dd1b3709e78cc38f84756  7483  SPRINT-12-GROUP-SERIES-REVIEW-TASK.md
7a9c66349d641227b5664262b8609537ab2107901cdcd923eec239a7e017f4fe  2688  SPRINT-12-GROUP-SERIES-REVIEW-START.md
50edd9b93f67c820b163ad6db33784a142674ccbab52b3cc8ec3125dc22c9671  9625  SPRINT-11-GATE.md
7101ea836f17733a9e209d878aa2b3049c5c61831b7a0d01e5b7beb0ce034a9b  9872  docs/specs/ssm2-group-read.md
d28907a0665b18d4c5195f22ac0172dda6a1cf18899425d8e048ffce1797f6ec  11723  SPRINT-11-GROUP-READ-SDD.md
91029dcfb2bc2970176a965935b71eaef53d76f96cd8dda5ebd481ace3f89ff2  19471  src/subaru_mcp/hardware/config.py
e9619755094db5f2a1f5a53709b69a3f2ed85d0e0598caa02fa948b00afc5287  6596  src/subaru_mcp/hardware_qa03b/cli.py
2daaf927305a0638c938e6cf2eddffa35760d6e11fbfd2e77944bc4ad6bdbc6a  6152  src/subaru_mcp/hardware_qa03b/config.py
dbbb4bd9e25025e32815957cfa448c9598e48bf4fd86cf73c8765fb42c8bc454  11505  src/subaru_mcp/hardware_qa03b/runner.py
e5a9ee93aa05d1681642707ea98b96b6c9ba23835565f2205e1e1f66c39e3b8a  7028  src/subaru_mcp/ssm/can.py
5844a240f62e7f67110277e2a0912d8863ce43b9a7102c0626441fc8b1d5de20  13329  src/subaru_mcp/ssm/segmented.py
6c1bca6e82bccb1330f6b5b0d40983bb714bc84f9131462ab7bb2acca0a45928  2626  tests/integration/test_qa03b_cli_simulator.py
e75804c2988f2620f887ce887d713392bc08eed0e4053e999f33da7e00b11f3c  6204  tests/integration/test_qa03b_product_path.py
60771544a4518e1b7f3de30f0efa448584f62041d504ca04cafd393b2d6ee331  3766  tests/unit/test_qa03b_config.py
10d73fc1cac0727376969172971218a2eb863b68ee528e040d468ba3f9283ce2  6291  tests/unit/test_sprint12_diagnostics.py
291f56a988fa881ee771e63db353f9c8a01cc2dcdecb960a5d704dda0bcd8b33  14107  tests/unit/test_qa03a_segmented.py  (не менялся с cb32540)
```

Для сравнения: `src/subaru_mcp/ssm/segmented.py` на `2a49c33` (до Sprint 12) — `bce528b07ccc18c1b2632ff18d75da4bb05ce082b02755dd48a495d591bd4136`, 11872 байта.
