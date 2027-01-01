*01.01.2027 · независимый ревьюер · кандидат `bd8fbf4`, база `133c29b` · первый круг.* Текст ниже не редактировался. Правки после него: `0f82be6` (ответ на P2-01/P2-02 и P3), `06ad022` (переигран лист прогона), `6c14df6` (ответ на второй круг). Судить о текущем дереве по коду и по [`SPRINT-13-REVIEW-2-TASK.md`](SPRINT-13-REVIEW-2-TASK.md), а не по этому отчёту.

# Sprint 13, фаза 1 · независимое ревью многобайтовых значений

**Вершина первой строкой.** Ветка `arena/29aa9d70-subaru-mcp` = `bd8fbf49adedb64bbd7eaeffae3c0773163beab7`; `git ls-remote origin refs/heads/arena/29aa9d70-subaru-mcp` вернул тот же SHA (`git rev-parse HEAD` в worktree совпадает). База `133c29b89e169c9ddf1a0b9b895530df8030d280` — предок `HEAD` (`git merge-base --is-ancestor 133c29b HEAD` → exit 0). В дельте `133c29b..bd8fbf4` четыре коммита: `03b42a4`, `e041473`, `378fcfd` и `bd8fbf4` (последний — только документы: удалён `SPRINT-13-PHASE-1-REVIEW.md`, добавлены `SPRINT-13-PHASE-1-SELF-CHECK.md` и `SPRINT-13-REVIEW-TASK.md`; `git diff --name-only 378fcfd bd8fbf4 -- src tests` **пуст**). Изменено 17 файлов, `+997 / −133`.

| Атрибут | Значение |
|---|---|
| Кандидат | `bd8fbf49adedb64bbd7eaeffae3c0773163beab7`, ветка `arena/29aa9d70-subaru-mcp`, совпадает с `origin` |
| База ревью | `133c29b`, предок `HEAD` |
| Изменено в дельте | 5 файлов кода (`hardware_qa02/catalog.py`, `hardware_qa03b/config.py`, `hardware_qa03b/runner.py`, `registry/model.py`, `registry/mapping.py`), 5 файлов тестов, 7 документов; `ssm/`, `mcp/`, `simulator/`, `hardware/`, `hardware_qa02/runner.py` — не тронуты |
| Worktree | `/tmp/review-s13-tip` (`bd8fbf4`), `/tmp/review-s13-base` (`133c29b`), `/tmp/s13-mutation` (`bd8fbf4`; после каждой мутации откат `git checkout --`, дерево чистое) |
| Сессионная ветка | `arena/0ab69b67-subaru-mcp` (`d7889ee`) не переключалась, ничего не коммитилось |
| Интерпретатор | Python 3.11.2 в `/tmp/review-venv` (pytest 9.2.0, pytest-asyncio, ruff 0.17.8, mypy, jsonschema, `mcp==1.30.0`, pydantic); `python3.12`/`python3.13` в среде отсутствуют. Проект требует `>=3.12` (`pyproject.toml:7`) |
| Время прогона | 31.12.2026 – 01.01.2027 |

Ревью только читает: ветка не переключалась, ничего не коммитилось, адаптер `192.168.0.10` не трогался, симулятор доказательством поведения на автомобиле не считался. **Это ревью, а не приёмка.** Самопроверка исполнителя (`SPRINT-13-PHASE-1-SELF-CHECK.md`) не использовалась как основание ни для одного вердикта: всё ниже проверено заново на `bd8fbf4` (и для сравнения — на `133c29b`).

## 1. Пункты R-01…R-14

| ID | Вердикт | Доказательство |
|---|---|---|
| R-01 | **PASS** | Первоисточник скачан из `surtaeff/subaru-ssm-dashboard@94c2df3…` (`tools/romraider/logger_METRIC_EN_v370.xml.gz`, 153 884 байта gz); SHA-256 **распакованного** XML = `e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f` — совпадает с `_REFERENCE` в `src/subaru_mcp/hardware_qa02/catalog.py:23-27`. В XML: `<parameter id="P8" name="Engine Speed" ecubyteindex="8" ecubit="0" target="3">` → `<address length="2">0x00000E</address>`, `units="rpm" expr="x/4"`; `<parameter id="P12" name="Mass Airflow" ecubyteindex="9" ecubit="4" target="1">` → `<address length="2">0x000013</address>`, `units="g/s" expr="x/100"`. В каталоге `_WIDE_APPROVED` (`catalog.py:139-172`): `p8` — `0x00000E`, `byte_length=2` (`:158`), `Capability(8, 0)` (`:149`), `rpm`, `rpm_quarter` (`:150-151`); `p12` — `0x000013`, `byte_length=2` (`:170`), `Capability(9, 4)` (`:164`), `g/s`, `maf_gs` (`:165-166`). Формулы: `registry/mapping.py:58-59` `raw / 4`, `:60-61` `raw / 100`. Тесты `tests/unit/test_qa03b_catalog.py:36-54`. Оговорка про `target="3"` — P3-09 |
| R-02 | **PASS** | Программное сравнение `TRUSTED_DEFINITIONS` на `133c29b` и на `bd8fbf4` (id, адрес, ширина, конверсия, `capability.byte_index/bit`, единица, приоритет, `target_hz`, имя): **восемь записей идентичны** (`identical: True`). Новые записи лежат отдельно: `TRUSTED_DEFINITIONS`/`TRUSTED_BY_ID` строятся только из `_APPROVED` (`catalog.py:192-197`), `GROUP_DEFINITIONS = TRUSTED_DEFINITIONS + TRUSTED_WIDE_DEFINITIONS` (`:202-204`). Витрина каталога читает только `TRUSTED_BY_ID`: `catalog/model.py:418-419`; `demo()` отдаёт ровно восемь доверенных ключей (`p1–p4, p63, p64, p69, p70`), `p8`/`p12` среди них нет (проверено); `registry_for_ids(('p8',))` → `Unknown catalog ID` (`catalog.py:246-258`) — так и задумано. Тесты каталога 10 и QA-02 вместе с набором Sprint 11: **295 passed** |
| R-03 | **PASS** | `catalog.py:223-243`: подмена — `trusted is None or item != trusted` (`:236-238`), дубликат идентификатора — `:239-240`, перекрытие спанов — `_spans` (`:210-220`, вызов `:242`), где каждый адрес диапазона `range(address, address + byte_length)` принадлежит не более одной записи. Тесты: `test_qa03b_catalog.py:83-93` (подмена, дубликат), `:73-80` (перекрытие через `_spans`: `p8` + сосед по `0x00000F`), `test_hardware_qa02_catalog.py:172-183`. База (`git show 133c29b:…catalog.py`) отвергала дубликат идентификатора и совпадение первого адреса (`seen_addresses`); вершина заменила совпадение первого адреса на перекрытие полных спанов — это строже, а не слабее: дубликат адреса по-прежнему отвергается (как перекрытие). Мутации в `/tmp/s13-mutation`: снятие проверки внутри `_spans` → 1 failed (`test_a_span_may_not_share_a_byte_with_another_entry`); ослабление `item != trusted` → 2 failed; снятие проверки дубликата вместе с вызовом `_spans` → 2 failed. Оговорка о вызове `_spans(items)` — P3-08 |
| R-04 | **PASS** | `registry/model.py:96-98`: `widths = _SSM_CONVERSION_WIDTHS.get(self.conversion); if widths is not None and self.byte_length not in widths: raise ValueError("Conversion does not match the value width")`; таблица `:113-119`: `percent_u8/temperature_offset_40/signed_percent_u8 → (1,)`, `rpm_quarter/maf_gs → (2,)`; `identity` в таблице отсутствует намеренно (`:111-112`) и принимает любую ширину до предела SSM — проверено построением `ParameterDefinition(..., byte_length=16, conversion="identity")` → принято. Тесты `test_qa03b_catalog.py:130-163` (расширение однобайтовой и сужение двухбайтовой). Мутация «убрать проверку» → 2 failed. `convert_value` выбирает `convert_u8`/`convert_u16` по ширине (`catalog.py:261-268`) |
| R-05 | **PASS** | `registry/mapping.py:52-62`: `type(raw) is not int or not 0 <= raw <= 0xFFFF` → `RomRaiderMappingError("Expected an unsigned sixteen-bit value")`; затем только `rpm_quarter`/`maf_gs`, иначе `"Unsupported conversion"`. Проверено напрямую: `-1`, `0x10000`, `1.0`, `"3000"`, `True`, `None` — все отвергнуты; `convert_u16("percent_u8", 100)` — отвергнут; границы `0` и `65535` приняты (`0.0`, `16383.75`). Тесты `test_qa03b_catalog.py:119-127` (параметризация `[-1, 0x10000, 1.0, "3000", True]` и неизвестная конверсия) |
| R-06 | **PASS** | `hardware_qa03b/config.py`: единственный аргумент параметра — `--parameter` с `action="append"` (`:76`), regex `[a-z][a-z0-9]{0,15}` (`:32`), `MIN_PARAMETERS = 1`, `MAX_PARAMETERS = 4` (`:40-41`), формат `:43`, дубликат `:44`, реализация `_parameters` `:117-127`. Проверено: `--address 0x000007` → `exit 2`, «Invalid configuration: Invalid command line»; позиционные `p1 p2` → отказ; `--parameter 0x000007`, `P8` → «Expected parameter IDs such as p8»; `p8 p8` → «Expected distinct parameter IDs»; пять параметров → «Expected 1 to 4 parameter IDs»; `--address` отсутствует и в `render_help()` (`:139+`). Тесты `test_qa03b_config.py:33-117`, `test_qa03b_cli.py:11-51`. Мутация «расширить regex до hex» → 3 failed |
| R-07 | **PASS** | `runner.py:45-59` — `definitions_for` берёт только `GROUP_BY_ID.get(parameter_id)` (`:54`), иного источника адресов нет; `definitions_for(["p14"])` → `ProbeError` (в прогоне — `parameter_outside_catalog`); проводные адреса считает только `ssm/values.py:56-68` (`expand_addresses`), отказ при перекрытии и при размере вне 2…4; право на полный спан — `ssm/group.py:42-45` (`_whole_spans`) и `:71-90` (`resolve`), `:92-99` (`permits`); политика строится на точный кортеж адресов (`runner.py:61-69`). Проверено напрямую: грант `(0x0E, 0x0F)` → `True`; `(0x0F, 0x13)` (половина пары) → `False`; `(0x0E,)` → `False`. Мутация `_whole_spans → True` → 1 failed (`tests/unit/test_sprint11_group.py:320`); мутация `permits_group → True` (`ssm/transport.py:69`) → 2 failed (Sprint 11). `ssm/policy.py:26-30` (одиночный путь, только ширина 1) и `:32-43` (групповое покрытие, 1 и 2) не менялись (файл в дельте отсутствует) |
| R-08 | **PASS** | `ssm/values.py:97`: `value=int.from_bytes(chunk, "big")`. Мутация «порядок байт → little» в `/tmp/s13-mutation` → **4 failed**: `test_qa03b_catalog.py::test_the_value_is_read_high_byte_first`, `test_qa03b_product_path.py::test_two_byte_parameters_are_read_as_pairs`, `test_sprint11_values.py::test_assembly_is_most_significant_first`, `::test_two_wide_values_in_one_answer`. Сквозной прогон на симуляторе: байты `0x2E, 0xE0, 0x01, 0x3E` → `p8=12000` (3000 rpm после `x/4`), `p12=318` (3.18 g/s после `x/100`); обратный порядок дал бы `0xE02E`/`0x3E01` — тест это фиксирует (`test_qa03b_catalog.py:95-107`) |
| R-09 | **FAIL (P2-01)** | Поведение проверено и соответствует намерению: отказ наступает **до группового обмена** — в отчёте `samples: null`, `period_ms: null`, `addresses` перечислены, `status: error`, `error_code: parameter_not_supported` (прогон с `capabilities` без бита `8:0`: `rc=1`, ровно это; `runner.py:246-251`). Но требование «**до любого обмена**» и текст документов «до открытия драйвера… в эфир не уходит ничего» не выполняются: перед проверкой `runner.py:213` вызывает `_probe` (`:137-149`) → `_open_driver` (`:110-134`), и на провод уходят **девять команд** — `ATE0, ATL0, ATS0, ATSP6, ATCAF1, ATH0, ATSH7E0, ATCRA7E8, AA` (зафиксировано на симуляторе при отказе; `AA` — инициализация SSM, то есть обмен с блоком). Без чтения идентичности биты capability неизвестны, поэтому иначе и быть не может; неверны формулировки, а не код: `SPRINT-13-MULTIBYTE-TASK.md:229-230`, `ROADMAP.md:3` и `:5`, `QA-03C-CHECKLIST.md:77` и `:157`, `QA-03C-RUN-SHEET.md:63` и `:74`, комментарий `runner.py:246-247`, комментарий теста `test_qa03b_product_path.py:254`. Подробно — P2-01 |
| R-10 | **PASS** | Транспортное правило не ослаблено: `ssm/can.py:152-160` по-прежнему отказывает до первого байта обмена, если `permits_group` ложно, а `ssm/transport.py:65-69` отвечает через `_group_policy.permits`; при `group_policy is None` — `False`. Разрешающего списка нет: `grep -ni 'force\|allowlist\|allow_list\|whitelist\|bypass'` по `ssm/`, `hardware_qa03b/`, `registry/` пуст. `resolve_group_cover` (`ssm/policy.py:32-43`) и `resolve_ssm` не менялись (файлы в дельте отсутствуют). Новая проверка в `runner.py:248` — дополнительный, более ранний барьер, она ничего не разрешает, а только отказывает. Мутация «`permits_group` всегда True» → 2 failed |
| R-11 | **PASS** | `runner.py:27` `GROUP_PERIODS_MS = {2: 300, 3: 300, 4: 450}`, `:38-42` `period_for` отвергает размер не из словаря, `:251` период берётся от `len(wire_addresses)`. Прогоны на симуляторе: `p8` (2 адреса) → 300 мс; `p12` (2) → 300 мс; `p1,p2,p3` (3) → 300 мс; `p8,p12` (4) → 450 мс; `p1,p2` (2) → 300 мс. Размер вне 2…4: `--parameter p1` → `group_size_invalid`, `samples: null`; `--parameter p8 --parameter p12 --parameter p63 --parameter p64` (4 параметра, 6 адресов) → `group_size_invalid`, `samples: null`. Тесты `test_qa03b_catalog.py:62-65`, `test_qa03b_config.py:123-130`, `test_qa03b_product_path.py:71-136`. Мутация `4: 450 → 400` → 3 failed |
| R-12 | **PASS** | Отчёт `qa03b/v2` на симуляторе: ключи `identity` ровно `{buffer_full, complete, declared_length, lines, padded, received_bytes, sha256_16}`; в сыром JSON отсутствуют hex-значения `ssm_id`/`rom_id` (проверено поиском по файлу), нет `VIN`, нет `ABCDE`. Тест `test_qa03b_product_path.py:185-199`; CLI печатает только `sha256[:16]` (`hardware_qa03b/cli.py:95-108`), вывод проверен тестом `test_qa03b_cli_simulator.py:12-56`. Оговорка про `qa03c-identity.json` шага 0a — P3-11 |
| R-13 | **PASS** (с P3-01…P3-04) | Команды запускаются: `--output` относительный → `exit 2`, «Output path must be absolute» (подпроцесс, `PYTHONPATH=src`); существующий файл → `exit 2`, «Invalid local configuration»; `ssm-id` без `--probe-report` → `exit 2`, «Invalid local configuration»; `probe` + `ssm-id` по шагу 0a на симуляторе → `rc=0`/`rc=0`, в отчёте `ssm.capabilities` в hex. Ожидаемые строки листа прогона сверены с фактическим выводом (шаг A, 10 чтений): `параметр p8: адрес 0x00000E, ширина 2 байт` / `адреса обмена: 0x00000E, 0x00000F` / `период между чтениями: 300 мс` / `успешных чтений: 10 из 10, всего 0 отказов` / `период 300 мс: соблюдён, превышений 0` / `статус: ok` — совпадают; шаг B — также построчно. Строка отказа `parameter_not_supported` (`samples: null`, `addresses` есть) — подтверждена, но её хвост «в эфир не ушло ничего» неверен (P2-01). Неточности: P3-01…P3-04. **«Нет свидетельства»:** на 3.12/3.13 команды не запускались; на 3.11 `hardware/config.py:228,237` (`Path.is_junction`, 3.12+) падает, поэтому шаг 0a проверен с подменой `Path.is_junction` в процессе-обёртке (сам `hw`-CLI — не изменённый в спринте код) |
| R-14 | **PASS** | M-08 нигде не объявлен закрытым: `SPRINT-13-MULTIBYTE-TASK.md:100` (определение M-08), `:193` («аппаратной части (M-08) не касались»), `SPRINT-13-PHASE-1-SELF-CHECK.md:77` («**не закрыт**»), `ROADMAP.md:3` и `:5` («Аппаратный прогон — отдельным решением владельца»), `QA-03C-RUN-SHEET.md:7-13` («каждая команда… кроме шагов, которым нужен автомобиль»), `SPRINT-13-PHASE-1-SELF-CHECK.md:64` («Симулятор доказательством поведения на автомобиле не является»), `QA-03C-RUN-SHEET.md:139` («Пример из симулятора»). Ни один документ не называет замеры на машине полученными |

**Итого: 13 PASS, 1 FAIL (R-09 → P2-01), отдельно «нет свидетельства» по четырём пунктам вне песочницы (см. §4).**

## 2. Вердикт

**«Не готов к приёмке» — до правки документов; код, тесты и доказательная база фазы 1 вопросов не вызывают.**

- **P1 — нет.** Ни одного блокера приёмки в коде не найдено: все восемь работ фазы 1 (каталог, спаны, ширина/конверсия, `--parameter`, отказ по capability, период, отсутствие разрешающего списка, чистота отчёта) подтверждены чтением, прогоном и мутациями; ни одна из 12 содержательных мутаций не выжила (выжили только две эквивалентные, см. P3-08).
- **P2-01 (R-09):** требование «`parameter_not_supported` наступает до любого обмена» в буквальном виде не выполнено, и документы утверждают больше, чем делает код: перед отказом читается идентичность (девять команд, включая `AA`). Формулировки в четырёх документах и двух комментариях нужно привести к факту: «отказ до **группового** обмена; до него читается идентичность». Это правка текста, не кода.
- **P2-02 (документы):** шапка задания сама себе противоречит: `SPRINT-13-MULTIBYTE-TASK.md:3-4` — «Статус: задание, ждёт решений владельца (§7). Ничего не реализовано», тогда как §7c/§7e фиксируют решения владельца, §8 — «Фаза 1 закрыта в коде», а `ROADMAP.md:5` и `bd8fbf4` описывают сделанное. Тот же класс, что P2-04 третьего круга Sprint 12.
- **«Нет свидетельства» (нужно от владельца):** ворота на 3.13.2/3.12.12; прогон QA-03C на автомобиле; сырые JSON вне Git. В песочнице ревьюера это не воспроизводится — см. §4.

## 3. Замечания

### P2 — исправить до прогона

**P2-01 · Отказ по capability описан как «до любого обмена / до открытия драйвера / в эфир ничего», а код сначала читает идентичность (R-09)**

Что делает код (проверено на симуляторе, `capabilities` без бита `8:0`): `runner.py:213` → `_probe` → `_open_driver` → на провод уходят `ATE0, ATL0, ATS0, ATSP6, ATCAF1, ATH0, ATSH7E0, ATCRA7E8, AA`; затем `runner.py:241` связывает политику, `:248` отказывает, `_fail(..., "parameter_not_supported")` выставляет `samples: null`, `period_ms: null`, `status: error`, оставляя `addresses` и `identity`. Групповой обмен не начинается — это верно и видно в отчёте.

Неверные места (утверждают «до любого обмена»/«ничего не ушло в эфир»):
- `SPRINT-13-MULTIBYTE-TASK.md:229-230` — «проверяет разрешение сам, до открытия драйвера… в эфир не уходит ничего»;
- `ROADMAP.md:3` — «отказ по capability (`parameter_not_supported`, `samples: null`, в эфир ничего)» и `ROADMAP.md:5` — «отклоняется кодом `parameter_not_supported` до открытия драйвера, в эфир не уходит ничего»;
- `QA-03C-CHECKLIST.md:77` — «отклоняется кодом `parameter_not_supported` до обмена, отчёт называет адреса, в эфир не уходит ничего»; `:157` — «в эфир ничего не уходит»;
- `QA-03C-RUN-SHEET.md:63` — «Команда либо откажет, ничего не отправив»; `:74` — «`samples: null` — в эфир не ушло ничего»;
- `src/subaru_mcp/hardware_qa03b/runner.py:246-247` («nothing is sent»), `tests/integration/test_qa03b_product_path.py:254` («and nothing was sent»).

Почему P2, а не P3: лист прогона — инструкция оператору на машине; обещание «ничего не отправив» неверно описывает то, что он увидит (обмен инициализации состоится), и противоречит требованию R-09 в его буквальной формулировке. Правка — текст: «отказ до группового обмена; до него читается идентичность (инициализация SSM)». В отчёт фазы 1 можно добавить поле вроде `group_exchange_attempted: false` — на усмотрение владельца.

**P2-02 · Шапка задания говорит «ничего не реализовано»**

`SPRINT-13-MULTIBYTE-TASK.md:3` — «**Статус: задание, ждёт решений владельца (§7). Ничего не реализовано.**»; `:4` — «Номер «13» — предложение». Противоречит тому же документу: §7c/§7e — решения владельца 31.12.2026 («Решено: вариант A», отказ по умолчанию, формула `x/100`), §8 — «Фаза 1 закрыта в коде» с таблицей определений, `:254` — «Что осталось: независимое ревью… Gate… M-08». Читатель, открывший документ с первой строки, получает неверную картину. Правка — обновить статус (решения приняты, фаза 1 в коде, ждёт ревью/приёмки, M-08 не закрыт).

### P3 — можно после прогона

**P3-01 · Имя поля B.json в листе прогона неверно (R-13)**
`QA-03C-RUN-SHEET.md:56` — «`protocol: null` в B.json». В отчёте `probe` такого поля нет: ключи `['adapter', 'ecu_protocol', 'host', 'port', 'status', 'steps']` (`src/subaru_mcp/probe.py:32,63`), и при `probe` без `--detect-protocol` там `ecu_protocol: null` (проверено). Дальше всё верно: `ssm-id` с таким B.json отвечает `exit 2`, «Invalid local configuration.» (проверено).

**P3-02 · «Статусом `SUPPORTED`» в чек-листе не наблюдается (R-13)**
`QA-03C-CHECKLIST.md:66` — «Ожидается: для `P8` — `8:0` и для `P12` — `9:4` со статусом `SUPPORTED`». Команда `python -m subaru_mcp.hardware ssm-id` не печатает ничего (`stdout` пуст, проверено) и статуса capability в отчёт не пишет; `SUPPORTED` существует только внутри кода (`registry/ssm_resolver.py`). Оператор фактически считает биты вручную по §2a:63-64 — это и стоит написать, убрав «со статусом `SUPPORTED`».

**P3-03 · Блок §3 чек-листа зависит от переменной `$ev` из §2a (R-13)**
`QA-03C-CHECKLIST.md:86-92` заново определяет только `$p`, а `--output (Join-Path $ev 'qa03c-wide-1.json')` использует `$ev` из блока §2a (`:50-51`). В новом окне PowerShell `$ev` не определён: `Join-Path` соберёт относительный путь, и команда отвергнется «Output path must be absolute», `exit 2`. В листе прогона (`QA-03C-RUN-SHEET.md:17-23`) `$p`, `$ev`, `$IP`, `$PORT` задаются один раз в шаге 0 — там проблемы нет. Достаточно повторить две строки `$p`/`$ev` в §3–§5 чек-листа.

**P3-04 · Фаза C описана по-разному в чек-листе и в листе прогона**
`QA-03C-CHECKLIST.md:130-132` — «записать 10 чтений **того же параметра** (`qa-evidence\qa03c-idle.json`)» (то есть `p8`, 2 адреса, 300 мс), а `QA-03C-RUN-SHEET.md:125-129` для того же файла даёт `--parameter p8 --parameter p12` (4 адреса, 450 мс). Надо выбрать одно: файл один и тот же, замеры разные.

**P3-05 · Три команды QA-03B с `--address` по-прежнему не запускаются**
`QA-03B-CHECKLIST.md:44,73,104`. Проверено: `--address 0x000007 ...` → `exit 2`, «Invalid configuration: Invalid command line». Датированное примечание сверху (`:3-8`) есть, но у самих команд пометки нет; предложение — сноска у каждой команды со ссылкой на `QA-03C-CHECKLIST.md`. Акт при этом переписывать не нужно: это запись прошедшего прогона.

**P3-06 · Число файлов mypy в самопроверке**
`SPRINT-13-PHASE-1-SELF-CHECK.md:20` — «чисто, 127 файлов». Фактически `mypy src --platform win32` → `Success: no issues found in 126 source files` (как и в отчёте круга 4 Sprint 12).

**P3-07 · В таблице коммитов задания три коммита, в вершине — четыре**
`SPRINT-13-REVIEW-TASK.md:10-14`: `03b42a4`, `e041473`, `378fcfd`. Есть ещё `bd8fbf4` («docs: separate the author's self-check from the review»): удалён `SPRINT-13-PHASE-1-REVIEW.md`, добавлены `SPRINT-13-PHASE-1-SELF-CHECK.md` и `SPRINT-13-REVIEW-TASK.md`; `src/` и `tests/` не тронуты (`git diff --name-only 378fcfd bd8fbf4 -- src tests` пуст). Задание оговаривает, что SHA в нём не фиксируется, поэтому это не ошибка, а пояснение к составу дельты.

**P3-08 · Вызов `_spans(items)` в `validate_definition_set` не покрыт тестом (R-03)**
Мутация «убрать строку `_spans(items)` из `validate_definition_set`» (`catalog.py:242`) выживает: `120 passed` на всех целевых файлах. Причина: до перекрытия дело не доходит — любая подмена отвергается на `:236-238` (`item != trusted`), дубликат — на `:239-240`, а перекрывающихся доверенных записей не существует. Мутация «убрать проверку дубликата» (`:239-240`) выживает по той же причине — дубликат ловится перекрытием в `_spans`. Вместе (`_spans` + дубликат убраны) падают 2 теста: `test_a_duplicate_entry_is_refused` и `test_hardware_qa02_catalog.py::test_definition_set_rejects_substitution_and_duplicate_address`. Само правило перекрытия тестом закрыто, но только на уровне `_spans`: `test_qa03b_catalog.py:77-80` вызывает `_spans` напрямую, и мутация тела `_spans` → 1 failed. Вывод: `validate_definition_set` не ослаблен, но заявление исполнителя «снята проверка перекрытия спанов — поймана» верно для тела `_spans`, а не для вызова в `validate_definition_set`; полезно либо добавить комментарий, что эта строка — второй барьер, либо оставить как есть, зная, что она эквивалентна по поведению.

**P3-09 · Происхождение широких записей — строка, а не проверяемая связь (M-01)**
`_WIDE_APPROVED` (`catalog.py:139-172`) не проходит через `registry/mapping.py` и не сверяется с XML никаким кодом или тестом: `source` каждой записи — `"<репозиторий> <коммит> tools/romraider/logger_METRIC_EN_v370.xml.gz sha256=e5fa42e3… id=P8"` (`catalog.py:23-27,188`), сам файл в репозиторий не входит, тесты (`test_qa03b_catalog.py:36-54`) сравнивают с захардкоженными значениями. Совпадение с источником проверено мной вручную по скачанному XML (R-01) — это и есть доказательство. Дополнительно: в XML у `P8` стоит `target="3"`, у `P12` — `target="1"`, а `mapping._map_one` принимает только `target in (None, "1")` (`mapping.py:69`); рукописная запись `_Approved` поля `target` не имеет вовсе, так что разница нигде не зафиксирована. На приёмку не влияет; стоит либо оговорить в комментарии, либо добавить `target` в запись.

**P3-10 · Невалидный по каталогу запрос узнаётся только после чтения идентичности**
`--parameter p14` (нет в каталоге) и `--parameter p1` (один проводной адрес → `group_size_invalid`) проходят `parse_arguments` и сначала читают идентичность, и лишь затем отказывают (`runner.py:213-224`; проверено: `p1` → `identity` получена, `samples: null`, `group_size_invalid`). `GROUP_BY_ID` статичен, так что оба условия известны до открытия драйвера — это лишний обмен с блоком на машине. `MAX_PARAMETERS = 4` считает параметры, а не адреса (`config.py:37-41`): `p8, p12, p63, p64` (4 параметра, 6 адресов) принимается конфигом и отвергается уже после идентичности. По замыслу так и записано в комментарии `:37-39`, но в чек-листе (`QA-03C-CHECKLIST.md:20-21`) сказано «2–4 проводных адреса» — при работе с широкими параметрами оператор может ожидать, что 4 параметра допустимы.

**P3-11 · `qa03c-identity.json` шага 0a несёт сырые `ssm_id`/`rom_id`**
Лист прогона (`QA-03C-RUN-SHEET.md:40-54`) читает биты из `ssm.capabilities`, а `ssm-id` пишет в свой JSON ещё и `ssm_id`, `rom_id`, `capabilities` в hex (`src/subaru_mcp/hardware/ssm.py:108-110`; проверено на симуляторе). Локально в `qa-evidence\` это не нарушает R-12 (отчёт QA-03C чист, §7 листа перечисляет, что присылать), но фраза `QA-03C-CHECKLIST.md:176-177` «сырые байты идентичности в отчёт и переписку не попадают» легко читается как разрешение прислать этот файл целиком — стоит явно приписать «`qa03c-identity.json` не пересылать; в переписку — только вывод шага 0b».

## 4. «Нет свидетельства»

| Что | Где записано | Статус ревьюера |
|---|---|---|
| Ворота на целевых версиях 3.13.2 и 3.12.12 (`python -m pytest -q` чист) | `QA-03C-CHECKLIST.md:29-30`, `SPRINT-13-PHASE-1-SELF-CHECK.md:101` | **нет свидетельства** — в песочнице только Python 3.11.2, проект требует `>=3.12` (`pyproject.toml:7`), логи вне Git |
| Прогон QA-03C на автомобиле (M-08), правдоподобие и порядок байт на блоке | `SPRINT-13-MULTIBYTE-TASK.md:100`, `QA-03C-CHECKLIST.md`, `QA-03C-RUN-SHEET.md` | **нет свидетельства** и вне объёма ревью: прогона не было, адаптер `192.168.0.10` не трогался |
| Запуск команд шага 0a (`probe`, `ssm-id`) на 3.12+ | `QA-03C-RUN-SHEET.md:35-44` | **нет свидетельства**; на 3.11 эти команды требуют шима (`hardware/config.py:228,237` использует `Path.is_junction`, появившийся в 3.12) — код в спринте не менялся, на 3.12+ шима не нужно, но подтвердить это в песочнице нельзя |
| Сырые отчёты `qa03c-*.json` | `QA-03C-RUN-SHEET.md:150-162` | **нет свидетельства** — файлов нет, они вне Git |

## 5. Ворота, тесты и мутации (Python 3.11.2, песочница; не приёмка)

| Проверка | Результат |
|---|---|
| `ruff check .` | `All checks passed!` |
| `ruff format --check src tests docs tools` | `438 files already formatted` |
| `mypy src --platform win32` | `Success: no issues found in 126 source files` |
| `pip check` | `No broken requirements found.` |
| `git diff --check 133c29b HEAD` | чисто |
| Целевые 5 файлов QA-03B | **62 passed** (собрано 23 в `test_qa03b_catalog.py` + 39 в остальных четырёх) |
| Расширенный набор (`test_catalog10_*`, `test_hardware_qa02_catalog`, `test_sprint11_values`, `test_sprint11_group`, `test_qa03a_segmented`) | **295 passed** |
| Полный прогон (`--continue-on-collection-errors`) | вершина `411 failed, 3385 passed, 47 errors`; база `133c29b` — `411 failed, 3356 passed, 47 errors`; отсортированные списки `FAILED`/`ERROR` (458 строк) **совпадают, `diff` пуст** (`/tmp/s13-fail-tip.txt` vs `/tmp/s13-fail-base.txt`); разница — +29 новых passing-тестов. Без `--continue-on-collection-errors` прогон прерывается на сборе (`14 errors during collection`, `src/subaru_mcp/replay/session.py:36` — PEP 695, файл не менялся и одинаков в базе и вершине) |

Мутации (`/tmp/s13-mutation`, `bd8fbf4`, после каждой — `git checkout --`, дерево чистое):

| # | Мутация | Результат |
|---|---|---|
| M1 | `values.py:97` `"big"` → `"little"` | 4 failed |
| M2 | убрана проверка перекрытия в теле `_spans` | 1 failed |
| M3 | убран вызов `_spans(items)` в `validate_definition_set` | **выжила** (120 passed) — эквивалентна, P3-08 |
| M4 | убрана проверка ширины конверсии (`model.py:96-98`) | 2 failed |
| M5 | отключена проверка `policy.permits` в `runner.py:248` | 1 failed |
| M6 | regex `--parameter` расширен до hex-строки | 3 failed |
| M7 | широкие записи убраны из `GROUP_DEFINITIONS` | 12 failed |
| M8 | `rpm_quarter` умножает на 4 | 1 failed |
| M9 | ослаблена проверка подмены (`item != trusted` убрана) | 2 failed |
| M10 | `_whole_spans` → `True` | 1 failed |
| M11 | `byte_length=1` жёстко в `_definition` | ошибка сбора: `Conversion does not match the value width` (6 errors, 41 passed) |
| M12 | период для 4 адресов `450 → 400` | 3 failed |
| M13 | убрана проверка дубликата идентификатора (`:239-240`) | **выжила** (120 passed) — дубликат ловится `_spans`, P3-08 |
| M13′ | M3 + M13 вместе | 2 failed |
| M14 | `permits_group` → `True` (`ssm/transport.py:69`) | 2 failed |

## 6. Что проверено заново (без опоры на самопроверку)

- Первоисточник XML скачан и сверен с `_WIDE_APPROVED` по адресу, ширине, битам, единице и формуле; SHA-256 распакованного файла совпал с закреплённым в `catalog.py:26`.
- Восемь записей QA-02 сравнены с базой `133c29b` программно; витрина каталога пересчитана (`demo()` → ровно 8 доверенных ключей).
- Все 14 пунктов R-01…R-14 пройдены по коду и тестам; 12 содержательных мутаций выполнены заново, две выжившие разобраны (P3-08).
- Сквозные прогоны через настоящую точку входа `hardware_qa03b.main` на симуляторе: `p8`, `p12`, `p8+p12`, `p1+p2`, `p1+p2+p3`, `p1+p2+p3+p4`, `p8+p1` (смешанная ширина), `p12+p8` (обратный порядок), `p8` без бита `8:0`, `p8+p12` без бита `8:0`, `p1` (один адрес), `p8,p12,p63,p64` (шесть адресов); фиксировались вывод CLI, JSON-отчёт и фактическая последовательность команд на проводе.
- Проверены отказы CLI подпроцессом (относительный `--output`, существующий файл, `--address`, `0x00000E`, `P8`, дубль, пять параметров, отсутствие `--accept-group-read`, `ssm-id` без `--probe-report`) — все `exit 2`.
- Проверены `convert_u16` на границах и на `bool`/`float`/строке/`None`; `ParameterDefinition` с `identity` и шириной 16; половина пары как грант (`permits` → `False`).
- Число файлов mypy, число тестов в целевом файле, состав дельты `378fcfd..bd8fbf4` — пересчитаны.

## 7. Что остаётся владельцу (вне вердикта)

1. Исправить P2-01 (формулировки про «любой обмен»/«в эфир ничего») и P2-02 (шапка задания).
2. Ворота на 3.13.2/3.12.12 на своей машине — в песочнице для них «нет свидетельства».
3. Решение об аппаратном прогоне по `QA-03C-CHECKLIST.md` (M-08) — отдельным решением; до него M-08 не закрыт.
4. Открытые вопросы, вынесенные исполнителем и не входящие в предмет ревью: `parameter_not_supported` не различает «бит снят» и «байта capability нет»; `priority`/`target_hz` широких записей выведены из периода; применять ли конверсию в отчёте (R-6 самопроверки); SDD §10 п. 1; слияние в `master`.
