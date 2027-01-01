# Дорожная карта

**01.01.2027 · Модуль параметра закрыт в коде: читаем только моторный блок.** Владелец уточнил, что коробка механическая: блока управления АКПП в машине нет, значит 52 параметра с `target="2"` — не «нет права по capability», а «нечего читать», и в каталоге их быть не должно. До этой правки правило про `target` было размазано и противоречиво: `_map_one` знал `None`/`"1"` (и отверг бы `P8` с `target="3"`, то есть обороты), `catalog/model._validate` разрешал 1 и 3, а `catalog/policy.evaluate` блокировал всё, что не 1 — то есть общие параметры выпали бы молча. Теперь правило одно: `registry/model.ENGINE_TARGETS = {1, 3}` плюс `module_of()` для текста ошибки, и три точки принуждения — сборка реестра, публикация каталога, политика. Записи, написанные до появления поля, остаются с `None`. Три мутации по одной на точку — каждая валит свой именованный тест; `target="2"` отвергается с названием модуля в сообщении. Итог для Sprint 14: из 235 параметров с адресом генерируются **183** (1 и 3), а 52 параметра АКПП отсутствуют по D-30 — [ADR-0006](docs/decisions/0006-catalog-source.md) · [задание Sprint 14](SPRINT-14-CATALOG-TASK.md) K-10 · [сверка §7](docs/research/ssm2-multibyte-cross-check.md).

**01.01.2027 · `P148` и `target`: разобрано по первоисточникам, наши документы исправлены.** Вопрос «что это за датчик» закрыт фактами, а не догадкой. `P148` — Steering Angle Sensor: **16-битное знаковое** значение в градусах, старший байт `0x00008D`, младший `0x00015A`, то есть байты **несмежные**. Так это и читает RomRaider: DTD разрешает `address+`, а `EcuAddressImpl.buildAddresses` при числе адресов больше `length` берёт каждый адрес буквально. На форуме RomRaider владелец 2008 STI замерил линейный ход +471…−471° от упора до упора, а разработчик подтвердил, что угол руля — несмежный и знаковый. Второе открытие: `target` в файле — это **модуль**, а не система единиц: 1 — моторный блок, 2 — АКПП, 3 — оба (так его читает дашборд: `if (tcu) t == 2 else t == 1 || t == 3`), и транспорты файла это подтверждают (`0x7E0`/`0x7E8` против `0x7E1`/`0x7E9`). Раскладка по 235 параметрам с адресом: 175 / 52 / 8. Отсюда три правки: «два возможных адреса» заменено на «16-битное значение из несмежных байтов»; в каталог Sprint 14 идёт только моторный блок — **183** параметра, 52 параметра АКПП не генерируются (новый критерий K-10); правило `target` — принимать 1 и 3, потому что у `P8` стоит `target="3"`, а `_map_one` сегодня знает только `None`/`"1"`. Заодно выяснилось, что дашборд в своём генераторе берёт **первый** адрес и теряет `0x15A` молча, а `pySSM2` угла руля не содержит вовсе. [Сверка §7](docs/research/ssm2-multibyte-cross-check.md) · [ADR-0006](docs/decisions/0006-catalog-source.md) · [задание Sprint 14](SPRINT-14-CATALOG-TASK.md).

**01.01.2027 · Круг 2 ревью: 10 PASS, 0 FAIL, одиннадцать P3 — все закрыты.** Отчёт лежит в репозитории ([`SPRINT-13-REVIEW-2-REPORT.md`](SPRINT-13-REVIEW-2-REPORT.md), кандидат `e64ceda`, база `bd8fbf4`) с пометкой о происхождении. Ревьюер проверил главное сам, а не по документам: зонд на проводе дал ровно девять команд до отказа и ни одного кадра `0xA8`; лист прогона прогнан через настоящую точку входа — вывод совпал построчно; числа каталога пересчитаны на закреплённом XML; эквивалентность десятой мутации перепроверена своими мутациями. Из одиннадцати P3 восемь закрыты раньше (`6c14df6`): две унаследованные строки «в эфир ничего»/«до любого обмена», «0b требует 3.12+», фаза C, сниппет с `bytes(caps)`, счёт ширины (`212 × 1` одним адресом, `22 × 2`, `P148` с двумя адресами), заголовок `K-01…K-09`, размеры `.gz` и распакованного XML, дубль `SSM2-01`. Этим коммитом: убрана устаревшая привязка листа к `378fcfd` (SHA больше не называется — лист правился трижды), в чек-листе назван поле `capabilities_length`, и добавлен `test_the_span_scan_inside_the_validator_is_alive`: он подменяет `GROUP_BY_ID` парой с перекрытием, поэтому снятие `_spans(items)` теперь ловится — **десятая мутация убита, 10 из 10**. За владельцем остаётся: подтвердить конвенцию `P148` (исключение из генерации — предложение исполнителя), Gate на 3.13.2/3.12.12, отдельное «поехали» на QA-03C и ветка для Sprint 14. [Отчёт круга 1](SPRINT-13-REVIEW-REPORT.md) · [задание круга 2](SPRINT-13-REVIEW-2-TASK.md).

**01.01.2027 · Отчёт круга 1 положен в репозиторий; закрыты его P3.** Прежнее утверждение, что отчёта первого круга нет нигде, кроме переписки, больше не действует: `SPRINT-13-REVIEW-REPORT.md` лежит в репозитории (кандидат `bd8fbf4`, база `133c29b`, 13 PASS, 1 FAIL R-09) с пометкой, что это первый круг и судить по нему о текущем дереве нельзя. По его P3: закрыты `ecu_protocol`, снятый `SUPPORTED`, `$ev` до первой команды, фаза C, пометки у исторических команд `--address`, 126 файлов mypy, `_spans` (инвариант проверяется при импорте). Осталось три, и они исправлены этим коммитом: в таблицу коммитов задания добавлен `bd8fbf4`; `qa03c-identity.json` теперь явно помечен «целиком не пересылать» в чек-листе и листе; `target` из RomRaider (`P8` — `"3"`, `P12` — `"1"` при том, что `_map_one` принимает только `None`/`"1"`) записан в задание Sprint 14 как обязательное правило генератора. Четвёртая находка — P3-10: невалидный по каталогу запрос узнаётся только после чтения идентичности — ушла в техдолг как `QA-04`, потому что это уже правка кода с тестом, а не текст. [Отчёт круга 1](SPRINT-13-REVIEW-REPORT.md) · [задание круга 2](SPRINT-13-REVIEW-2-TASK.md).

**01.01.2027 · Круг 2 ревью Sprint 13: 10 PASS, 0 FAIL, одиннадцать P3 — исправлено.** Независимый ревьюер подтвердил закрытие R-09 зондом: до отказа уходит ровно девять команд, `0xA8` не отправляется. Лист прогона QA-03C признан готовым к выезду — семь команд прогнаны через настоящую точку входа, вывод совпал с блоками «Ожидается». P1 и P2 нет; одиннадцать P3 исправлены: две унаследованные строки со старой формулировкой («в эфир ничего» в `ROADMAP.md` и «до любого обмена» в самопроверке), дубль заголовка `SSM2-01` в дорожной карте, размер файла в ADR-0006 (`.gz` 153 884 против 2 288 834 распакованного), заголовок §5 задания Sprint 14 (`K-01…K-09`), ложное «0b требует 3.12+» (0b работает и на 3.11), расхождение фазы C по числу параметров, сниппет с `bytes(caps)` вместо `bytearray`. Главная находка — счёт ширины: в файле **212 × 1 байт одним адресом, 22 × 2 байта и один `P148` с двумя возможными адресами** (`0x00008D`, `0x00015A`), а не «23 × 2»; пересчитано заново по закреплённому XML. `P148` исключается из генерации с причиной — модель альтернативных адресов отдельным решением. Заново проверено и обратное утверждение: 388 из 388 конверсий аффинные, если лексика принимает число с ведущей точкой. Sprint 14 — в отдельной ветке, не в этом дереве. [Задание круга 2](SPRINT-13-REVIEW-2-TASK.md) · [ADR-0006](docs/decisions/0006-catalog-source.md) · [задание Sprint 14](SPRINT-14-CATALOG-TASK.md).

**01.01.2027 · SLCAN: `python-can` годится, и это проверено нашими кадрами по TCP.** Разобрана документация `python-can` 4.7.0 по SLCAN ([исследование](docs/research/slcan-transport.md)): бэкенд говорит на LAWICEL ASCII, открывает канал не только на COM, но и по `socket://host:port`, скорость задаётся `S6` = 500 кбит/с, кадры — `t<id><dlc><data>`, ISO-TP он не делает вовсе. Отсюда главное: успешный путь транспорта проверяется **до покупки адаптера** — по TCP к своему эмулятору. Проверено на месте: эмулятор LAWICEL на 40 строк, клиент через `slcan` и наши настоящие кадры `1008A8000000D900` / `2100D80000000000` — ушли без переупаковки, ответ `03E8003000000000` вернулся теми же байтами. Спринт «транспорты» получает черновик критериев T-01…T-11; три решения за владельцем: `python-can` против своего LAWICEL, прошивка CANable (slcan, а не candleLight) и порядок относительно Sprint 14. Работа не начата, дерево не тронуто. [Исследование](docs/research/slcan-transport.md) · [сверка, где спринт предложен](docs/research/ssm2-multibyte-cross-check.md) §6.

**01.01.2027 · Лист прогона QA-03C перепроверен на текущей вершине; идём на ELM327 Wi-Fi.** Владелец подтвердил: сейчас в руках ELM327 Wi-Fi v1.5 — тот же адаптер, что в QA-03A и QA-03B, поэтому шаг 0b, A и B листа переиграны на нём же через настоящую точку входа. SLCAN ещё не куплен и на этот прогон не влияет: путь группы идёт через `ATCAF0` с ручной сегментацией, а не через батчинг адаптера. Перепроверка нашла две неточности в собственных ожиданиях: отчёт печатает **сырое** собранное значение (`p8=48000`, а не `12000`), и успешный путь не воспроизводится на стоковом симуляторе, потому что байты capability `0` и `1` у него нулевые — виден только отказ; лист и самопроверка исправлены, добавлено, как выставить биты `8:0` и `9:4` в виртуальном блоке. Шаг 0a на этой машине не запускается: `hardware/config.py` требует Python 3.12+ (`Path.is_junction`). Прогон на автомобиле по-прежнему ждёт двух вещей: повторного независимого ревью после правок и отдельного «поехали» владельца. [Лист прогона](QA-03C-RUN-SHEET.md) · [чек-лист](QA-03C-CHECKLIST.md) · [самопроверка](SPRINT-13-PHASE-1-SELF-CHECK.md).

**01.01.2027 · Sprint 13, ответ на независимое ревью: один FAIL и правки по замечаниям.** Ревью фазы 1 дало 13 PASS, 1 FAIL и замечания P2/P3; P1 нет. FAIL — про формулировки: семь документов обещали, что при отказе по capability «в эфир не уходит ничего», тогда как до проверки бита уже прочитана идентичность и ушли девять команд конфигурации (`ATE0`, `ATL0`, `ATS0`, `ATSP6`, `ATCAF1`, `ATH0`, `ATSH7E0`, `ATCRA7E8`, `AA`); не отправляется ровно запрос группы `0xA8`. Формулировки исправлены во всех местах, включая комментарий в коде и ожидания интеграционного теста. По P2: статус задания переписан по факту, а не «ничего не реализовано»; чек-лист QA-03C получил блок подготовки с `$p` и `$ev` до первой команды и требование Python 3.12+. По P3: снят несуществующий статус `SUPPORTED` у отчёта `ssm-id` и добавлено предупреждение о сырых `ssm_id`/`rom_id` в `qa-evidence\`; `protocol: null` заменён на настоящее имя поля `ecu_protocol`; шаг C описан тремя шагами; 127 файлов mypy исправлено на 126; три исторические команды `--address` в QA-03B помечены как запись прошедшего прогона; прогон мутаций расширен до десяти — девять ловятся, десятая (`_spans(items)` внутри `validate_definition_set`) эквивалентна по существу, потому что утверждённый набор — константа, и её инвариант теперь проверяется при импорте. Реализация Sprint 14 намеренно не начата: правка каталога смешала бы два предмета в одном дереве. [Задание](SPRINT-13-MULTIBYTE-TASK.md) · [самопроверка](SPRINT-13-PHASE-1-SELF-CHECK.md) · [задание на повторное ревью](SPRINT-13-REVIEW-2-TASK.md) · [решения по каталогу](docs/decisions/0006-catalog-source.md).

**01.01.2027 · Каталог SSM берём из закреплённого файла RomRaider — решения D-27–D-29.** Владелец пересмотрел пункт об утверждении параметров по одному: мандат даёт источник, закреплённый `sha256=e5fa42e3…c68f`, а контролировать надо преобразование источника в код. Посчитан блок SSM: 245 параметров, из них 235 с адресом и битом capability (212 × 1 байт одним адресом, 22 × 2 байта, один — 16-битный из двух несмежных байтов); из них 183 принадлежат моторному блоку, 52 — только блоку АКПП, 10 вычисляемых, 172 switch-флага и 204 расширенных `ecuparam`; все читаемые конверсии аффинные (`a·x+b`), восемь записей QA-02 — точное подмножество. Решения: каталог генерируется (D-27), расширенные `ecuparam` отложены до сверки с ROM ID и аппаратного свидетельства (D-28), сгенерированная таблица коммитится в публичный репозиторий с атрибуцией (D-29). Право чтения не расширяется: capability отказ по умолчанию, группа 2–4 адреса. [ADR-0006](docs/decisions/0006-catalog-source.md) · [задание Sprint 14](SPRINT-14-CATALOG-TASK.md).

**01.01.2027 · Sprint 13, самопроверка исполнителя и лист прогона.** Независимое ревью фазы 1 ещё не проводилось, и этот документ его не заменяет: код проверял тот, кто его писал. Самопроверка нашла два существенных дефекта: отказ связывания политики возвращал код «адрес вне каталога», хотя каталог эти записи уже принял (теперь `policy_unavailable`, с тестом на инъекцию сбоя), и две команды чек-листа QA-03C не запускались вообще — продуктовая команда требует абсолютный путь к отчёту и не перезаписывает существующий файл, а `ssm-id` требует B.json от `probe`, которого в чек-листе не было. Обе команды переписаны и проверены запуском через настоящую точку входа на симуляторе: успешный путь (4 адреса, 450 мс) и отказ по capability (`parameter_not_supported`, `samples: null`, групповой запрос `0xA8` не отправлялся). Команды по шагам, ожидаемые строки отчёта, арифметика `rpm = value/4`, `g/s = value/100` и состав того, что присылать назад, — в листе прогона. [Самопроверка](SPRINT-13-PHASE-1-SELF-CHECK.md) · [задание на независимое ревью](SPRINT-13-REVIEW-TASK.md) · [лист прогона](QA-03C-RUN-SHEET.md). Аппаратный прогон — отдельным решением владельца.

**31.12.2026 · Sprint 13, фаза 1: многобайтовые параметры в каталоге и CLI.** Каталог получил два утверждённых двухбайтовых определения — `p8` Engine Speed (`0x00000E..0x00000F`, `x/4`, бит 8:0) и `p12` Mass Airflow (`0x000013..0x000014`, `x/100`, бит 9:4) — отдельным закрытым набором, чтобы восемь записей QA-02 остались нетронутыми. Модель связала конверсию с шириной: однобайтовые формулы не могут расшириться, двухбайтовые — сузиться; `convert_u16` собирает значение старшим байтом вперёд. Продуктовая команда вместо `--address` принимает `--parameter <id>`, проводные адреса считает каталог, период выбирается по их числу (2 → 300 мс, 4 → 450 мс). Отказ по capability стал явным: параметр без своего бита отклоняется кодом `parameter_not_supported` до группового обмена — идентичность к этому моменту уже прочитана (девять команд), а запрос группы `0xA8` не отправляется. Восемь мутаций (ширина, перекрытие спанов, формула rpm, порядок байт, подмена каталога, маршрутизация, снятый отказ) пойманы тестами. [Задание](SPRINT-13-MULTIBYTE-TASK.md) §8 · [чек-лист QA-03C](QA-03C-CHECKLIST.md). Аппаратный прогон — отдельным решением владельца.

**31.12.2026 · Сверка многобайтовых значений с чужими реализациями.** Изучены `Mackamuir/pySSM2` и `Jam1313/subaru-ssm-dashboard`: дашборд прикладывает тот же файл RomRaider-определений (хеш распакованного XML совпадает с закреплённым), оба читают обороты как `0x00000E`/`0x00000F` и расход как `0x000013`/`0x000014`, собирают значение старшим байтом вперёд и проверяют те же биты capability. Формула расхода закрыта документацией RomRaider (`x/100`); вариант дашборда `x*250/65535` — его собственная нормировка. Выяснилось, что непрерывного режима на CAN нет, а число адресов за обмен задаёт адаптер: у ELM327 в `ATCAF1` это 1, у OpenPort2/SLCAN — до 64. Отсюда предложение отдельного спринта «транспорты» (SLCAN, затем OpenPort 2.0) как предпосылки логов в движении. [Исследование](docs/research/ssm2-multibyte-cross-check.md) · [задание](SPRINT-13-MULTIBYTE-TASK.md) §7c–7d.

**31.12.2026 · P2: подготовлены задание и чек-лист многобайтовых значений.** D-19 проверен только на симуляторе, каталог QA-02 однобайтовый, поэтому на автомобиле многобайтовое значение проверить нечем. Разобраны три пробела: в каталоге нет двухбайтовых определений (`_definition` жёстко ставит `byte_length=1`), продуктовая команда сопоставляет адрес с записью один к одному и отвергает второй байт пары, аппаратного свидетельства нет вовсе. Предложены два варианта маршрутизации (`--parameter` против адресов со спанами) и критерии M-01…M-08. [Задание](SPRINT-13-MULTIBYTE-TASK.md) · [чек-лист QA-03C](QA-03C-CHECKLIST.md). Ждём решений владельца: какие двухбайтовые параметры и из какого источника, вариант CLI, номер спринта.

**Sprint 09 закрыт 30.12.2026.** Независимое ревью и исправления завершены. Покрыты L09-01–L09-20. Владелец утвердил [ADR-0004, D-01–D-11](docs/decisions/0004-live-mcp.md). [Аудит](docs/architecture/live-mcp-audit.md) · [Контракт](docs/specs/live-mcp.md) · [Сценарии](docs/architecture/live-mcp-validation.md).

**Sprint 10 принят владельцем и закрыт 30.12.2026.** [Каталог Subaru](docs/specs/subaru-catalog.md) · [SDD](SPRINT-10-CATALOG-SDD.md) · [Итоговое независимое ревью](SPRINT-10-CATALOG-CODEX-FINAL-REVIEW.md). Оценка после исправлений 96,25/100, C10-01–C10-23 подтверждены. По 3738 passed на Python 3.13.2 и 3.12.12. [Первичная проверка](SPRINT-10-CATALOG-PRIMARY-REVIEW.md) относится к периоду до реализации. Приёмка касается офлайн-каталога. Допуски ECU не расширены.

**30.12.2026 · [D-12–D-26 утверждены](docs/decisions/0005-drive-recorder.md).** 31.12.2026 владелец принял [исследование 10.1](docs/research/ssm2-group-read-2.md) после повторного независимого ревью. Подтверждены G01–G20, открытых P1/P2/P3 нет. [Sprint 10.2 на симуляторе](docs/architecture/ssm2-group-validation-2.md) принят владельцем 31.12.2026: Gate на 3.13.2 и 3.12.12 — по 3859 passed, ревью по 19 пунктам проведено [отчётом](SPRINT-10.2-GROUP-REVIEW-REPORT.md), вопрос шага стартов против D-05 закрыт решением владельца — правило закреплено контрактом и тестом. Старое обозначение QA-03 для проверки Live далее уточнено как QA-03B.

**31.12.2026 · Sprint 10.2 принят владельцем.** [Границы](docs/architecture/ssm2-group-validation-2.md) · [Контракт](docs/specs/ssm2-group-simulator.md) · [Ревью по 19 пунктам](SPRINT-10.2-GROUP-REVIEW-REPORT.md). Реализация `simulator/group`: 128 тестов, Gate по 3859 passed на Python 3.13.2 и 3.12.12, ruff, формат, mypy и pip check чисты. Шаг стартов `max(500·N, 1000/hz)` осознанно строже D-05 и закреплён разделом контракта и тестом. Приняты как известные замечания P3 без блокеров: непроверенная ответная граница 84/85 адресов, отсутствие отрицательной разности у T-GR-29, отсутствие верхних границ `generation` и `grant_revision`. Реальный путь, QA-03A, Live и запись поездки не разрешены.

**31.12.2026 · Первый аппаратный обмен группы.** На Impreza WRX 2008 с адаптером ELM327 Wi-Fi v1.5 подтверждены идентификация 105 байт, одиночное чтение адреса и групповой ответ на два адреса; адаптер пропустил запрос только в `ATCAF0` с ручной сегментацией. [План](QA-03A-PLAN.md) · [Результаты](QA-03A-RESULTS.md). Ручная сегментация реализована отдельной командой `python -m subaru_mcp.hardware_qa03a` для 2–4 адресов ([SDD](QA-03A-SDD.md), 58 тестов); на автомобиле подтверждены группы из двух, трёх и четырёх значений, повторяемость проверена девятью прогонами (задержки 211–338 мс), порядок значений и идентичность стабильны; [чек-лист](QA-03A-CHECKLIST.md) выполнен, [акт приёмки](QA-03A-ACCEPTANCE.md) подписан владельцем 31.12.2026 — принято без замечаний; остальные клиенты, MCP и симулятор по-прежнему без группового пути. HW-END и приёмка QA-03A не проводились.
**31.12.2026 · Sprint 12: ревью первым кругом, блокер исправлен.** Независимое ревью на `b356ca9` дало 14 PASS и 3 FAIL, вердикт «не готов»: кадровые метки дёргали внедрённый прибор решения, и пошаговый `StepClock` в `test_qa03a_segmented.py` ломался. Метки переведены на отдельный прибор, добавлен тест на инвариант, полный прогон вернулся к паритету с базой `d8932fe`; формулировки причины, двух худших замеров и шапки акта приведены к одному виду. Ворота после исправлений — **4034 passed** на 3.13.2 и на 3.12.12, `exit 0`; проверка редакции отчётов — в `identity` только длина, число байт и `sha256[:16]`. Ревью прошло четыре круга и завершилось вердиктом **«к приёмке готов»** (четвёртый круг на `acf5580`: P1/P2/P3 нет, R-01…R-17 PASS): [отчёт круга 1](SPRINT-12-GROUP-SERIES-REVIEW-REPORT.md) · [отчёт круга 4](SPRINT-12-GROUP-SERIES-REVIEW-REPORT-4.md) · [итог](SPRINT-12-GROUP-SERIES-TASK.md) §5b. Решение владельца 31.12.2026: **принято, замечаний нет** ([акт](SPRINT-12-ACCEPTANCE.md)).

**31.12.2026 · Серия на четырёх адресах работает, причина найдена.** Кадровая диагностика показала, что обмен не менялся (323–357 мс), а различие между падением и успехом — только пауза. После D-21 (450 мс) две серии по 10 чтений прошли полностью: 20 обменов, 0 отказов, период соблюдён. [Результаты](QA-03B-RESULTS.md) §2b · [акт QA-03B](QA-03B-ACCEPTANCE.md) дополнен до «принято полностью» · [итог Sprint 12](SPRINT-12-GROUP-SERIES-TASK.md) §5a; ревью пройдено и спринт принят — см. записи выше.

**31.12.2026 · Sprint 12, фаза 1: кадровая диагностика.** Отчёт QA-03B (схема `qa03b/v2`) и вывод несут метки каждого кадра, окно, в котором остановился обмен, и паузу перед чтением; флаг `--timings` печатает их для всех чтений. На момент записи причина отказа серии на четырёх адресах ещё не была установлена — [задание](SPRINT-12-GROUP-SERIES-TASK.md) §6a; причина найдена той же работой (см. выше).

**31.12.2026 · QA-03B: два адреса приняты, четыре — отдельная работа.** Продуктовый путь на автомобиле работает: серия из 20 чтений на двух адресах прошла полностью, период 300 мс держится ([акт](QA-03B-ACCEPTANCE.md), [результаты](QA-03B-RESULTS.md)). На четырёх адресах одиночные обмены проходят, серия разваливается на втором-третьем чтении; период поднят до 450 мс решением D-21, сама серия — [отдельное задание](SPRINT-12-GROUP-SERIES-TASK.md). Решение владельца 31.12.2026: принято для двух адресов, четыре — отдельная работа.

**31.12.2026 · Sprint 11 принят.** Решение владельца — принято без замечаний, подпись в акте за ним: [акт приёмки](SPRINT-11-ACCEPTANCE.md). Ворота C11-14 пройдены владельцем: 4022 passed на 3.13.2 и на 3.12.12, `ruff`, `mypy`, `pip check` чисты ([протокол](SPRINT-11-GATE.md)). Второе независимое ревью — 19 PASS, 0 FAIL. Решение владельца 31.12.2026 — принято без замечаний; подпись в акте остаётся за владельцем. Отдельно и после: аппаратный [QA-03B](QA-03B-ACCEPTANCE.md), многобайтовые значения на автомобиле и вопрос SDD §10.1.

**31.12.2026 · Sprint 11 в работе** (промежуточное состояние, см. выше). ** Правый путь, транспорт и симулятор готовы: [контракт группового чтения](docs/specs/ssm2-group-read.md), [чек-лист QA-03B](QA-03B-CHECKLIST.md) и команда `python -m subaru_mcp.hardware_qa03b`. Многобайтовые значения собираются из соседних адресов (D-19, проверено на симуляторе). Остаток: [Gate на 3.12 и 3.13](SPRINT-11-GATE.md) на машине владельца и [независимое ревью](SPRINT-11-GROUP-REVIEW-START.md) — [задание](SPRINT-11-GROUP-REVIEW-TASK.md), R-01…R-20. Аппаратный прогон QA-03B — отдельным решением владельца.
**31.12.2026 · Sprint 11 предложен.** Групповое чтение SSM2 выходит из QA-команды в продукт: транспортный путь за политикой, симулятор, выключенность по умолчанию. [Стартовое задание](SPRINT-11-GROUP-READ-START.md) и [SDD](SPRINT-11-GROUP-READ-SDD.md). Решения владельца 31.12.2026: до 4 адресов, MCP не трогаем, деградации нет, QA-03B тонкий (2 и 4 адреса), QA-команда сохраняется. Реальный путь выключен по умолчанию и включается конфигурацией политики.

[Отчёт Sprint 09](SPRINT-09-LIVE-MCP-REPORT.md) и [заключительное ревью](SPRINT-09-LIVE-MCP-CODEX-FINAL-REVIEW.md) описывают версии до утверждения. Их хеши, номера строк, число решений и сценариев относятся к тем редакциям. При закрытии добавлены D-11 и T-K01–T-K05. Итоговый набор содержит 69 сценариев для последующей реализации.

Владелец согласовал переход к универсальным инструментам. LLM меняет профиль исследования через зарегистрированные ID. Допуск, соединение, планирование, сохранение данных и остановка остаются в локальном сервисе. Для AVCS используем общий путь MCP. Существующие CLI сохраняем для контрольных проверок.

**30.12.2026 · [Hardware QA-02](HARDWARE-QA-02-RESULTS.md).** HW-07–HW-11 и окончательный HW-END прошли. Первый HW-10 завершился таймаутом, повтор прошёл 20/20. Две серии на холостом ходу дали по 24/24. В отчёте сохранены согласованные исключения и отдельные OBD-снимки.

**Sprint 08 закрыт решением владельца. Все этапы 08.1–08.4 приняты.**
В Sprint 08.4 (Integration & Final QA) проверены полные и частичные окна
событий, порядок обработки команд stdio, завершение по EOF, поведение при
отказе и ограниченный обход страниц. Подробности приведены в
[тестах 08.4](tests/integration/test_mcp_final_08.py),
[контракте MCP](docs/specs/mcp-stdio.md) и
[документе контекста](docs/architecture/agent-context.md). На принятом
коммите `e32674d` проверены 310 тестов Sprint 08, из них 15 относятся к 08.4.
Подключение к реальному автомобилю через MCP остаётся отдельной задачей.

**Sprint 08.3 — Simulator Scenarios завершён.** Приняты все 16 подкритериев M21–M24. Локальный симулятор поддерживает выбор сценария, шаг виртуального времени и одно пороговое правило. На Python 3.13.2 и 3.12.12 прошли по 2886 тестов, включая 153 проверки 08.3. На 3.12.12 полный повтор прошёл после единичного таймаута в тесте обрыва ответа SSM CAN. Подробности в [контракте MCP](docs/specs/mcp-stdio.md) и [описании записи](docs/specs/simulator-recording.md).

**Hardware QA-01 CLI принят владельцем по итогам программной проверки.**
Операции `inventory`, `snapshot` и `ssm-id` реализованы по
[контракту hardware-qa/1](docs/specs/hardware-cli.md). После исправления
контроля общего дедлайна на Python 3.13.2 и 3.12.12 прошли по 349 тестов CLI
и по 3250 тестов полного Quality Gate.

**Hardware QA-01 · 29.12.2026.** [HW-01–HW-06 и HW-END прошли](HARDWARE-QA-01-RESULTS.md).
После исправления CAF1 на каждой версии Python прошли 3265 тестов. Подтверждены
12 PID и идентификация SSM2 CAN. Адресные чтения A8 не проверялись. K-Line остаётся
экспериментальным.

**Hardware QA-02 CLI · принят владельцем 29.12.2026 (`e5463af`).** [Заключительное ревью](HARDWARE-QA-02-REVIEW.md)
после R5 — 95/100. На Python 3.13.2 и 3.12.12 прошли по 3523 теста.
Лимиты согласованы владельцем. [План HW-07–HW-11](HARDWARE-QA-02-PLAN.md)
предусматривает до 1, 4, 4, 20 и 24 запросов A8 соответственно. Минимальный интервал
между стартами составляет 250 мс для HW-08–HW-10 и 500 мс для HW-11.
Новый аппаратный заход требует отдельного допуска по [чек-листу PowerShell](HARDWARE-QA-02-CHECKLIST.md).
[Спецификация](HARDWARE-QA-02-CLI-SDD.md) · [Контракт CLI](docs/specs/hardware-qa02.md).

**Sprint 08.2 — Trigger & Failure Visibility завершён.** Приняты все 14 подкритериев M17–M20. В [расширенном статусе MCP](docs/specs/mcp-stdio.md) доступны состояние правила и категория первичного сбоя [локальной записи](docs/specs/simulator-recording.md). На Windows с Python 3.13.2 и 3.12.12 прошли по 2733 теста, включая 77 проверок 08.2.

**Sprint 08.1 — MCP Diagnostic Metadata завершён.** Final QA принят по M01–M16. На Windows с Python 3.13.2 и 3.12.12 прошли все 2656 тестов на каждой версии, включая 65 проверок 08.1. [Диагностические метаданные](docs/specs/mcp-stdio.md) доступны для [локального симулятора](docs/specs/simulator-recording.md).

**Sprint 07 — Diagnostic Capabilities Audit & Architecture Review завершён.** Владелец принял аудит по всем 20 критериям. Следующий этап требует отдельного согласования.

| Этап | Результат | Условие перехода | Статус |
|---|---|---|---|
| 0 | Документы и первичный аудит | Пользователь согласовал SPEC и ADR; SHA сверены | ✅ Завершён |
| 1 | Python skeleton + TCP | pytest: connect, fragmented read, EOF, timeout, cancellation, close | ✅ Завершён |
| 2 | ELM driver + simulator | Тесты prompt, echo, error, malformed, oversize, timeout, serialization, forbidden commands | ✅ Завершён |
| 3 | Hardware probe | Подтверждены IP/порт, адаптер и протокол на неподвижной машине | HW-01–03 PASS |
| 4 | OBD-II и SSM | Пройдены тесты идентификации, capability, декодирования и отказа запрещённых операций, сохранены реальные ответы | HW-04–06 PASS для OBD и SSM2 CAN init, [SSM2-01](#ssm2-01-independent-address-validation) закрыта |
| 5 | Registry и telemetry | Частота в виртуальном времени, timestamps, scheduler, ограничение очереди, triggers, SQLite | ✅ Программная проверка завершена |
| 6 | MCP + replay | Тесты схем, разрешений, смены профиля и отсутствия raw endpoint | Завершён, включая 06.5.1 |
| 7 | Diagnostic Capabilities Audit & Architecture Review | Проверены доступность и происхождение диагностических данных, границы MCP и приоритеты расширения | Завершён, A07-01–A07-20 приняты |
| 8 | MCP, метаданные и сценарии | Проверены 08.1–08.4 на архиве и симуляторе в пределах контрактов | Закрыт |
| QA-02 | Одиночные чтения SSM2 CAN | Пять этапов PASS, итоговый HW-END подтверждён, отклонения описаны | Выполнено |
| 9 | Аудит и архитектура Live MCP | 20/20 документальных критериев, D-01–D-11 утверждены | Закрыт |
| 10 | `subaru-catalog/1` | 165 позиций эталонной выборки, поиск RU/EN, происхождение, совместимость и проверка прав без сети | Принят и закрыт |
| 10.1 | Исследование группового SSM2 | Сравнить одиночное, групповое и непрерывное чтение. Отдельные выводы по TX, RX, остановке и доказательствам | Принят и закрыт 31.12.2026 |
| 10.2 | Однократная группа на симуляторе | [Контракт](docs/specs/ssm2-group-simulator.md), реализация в памяти, политика всей группы, границы запроса и ответа, отказные тесты, Gate на обоих Python. Реальный путь выключен | Принят 31.12.2026: `simulator/group`, 128 тестов |
| QA-03A | Групповое чтение через ELM CAN | Отдельная проверка на стоянке, размер, целостность, задержка, прекращение обмена и HW-END. Без непрерывного потока | Обмен N=2 подтверждён на автомобиле 31.12.2026 ручной сегментацией; HW-END и приёмка не проводились |
| 11 | Подключение Live | Допуск, HMAC, один владелец, D-11, сначала SSM2 CAN, затем OBD-II CAN. Тестовые транспорты | После решения по группе. При отказе от неё сохранить одиночный путь |
| 12 | Универсальный снимок и мониторинг | Смена набора ID и частот с контролем ревизии без перезапуска MCP. Проверка длительности, отмены и неполных серий | После 11 |
| 12.1 | Архитектура Drive Recorder | Общий сервис, автономный запуск, завершение, качество, вычисляемые ID и архив. Утвердить план испытаний | После 12 |
| 12.2 | Длительная запись и профили | Многочастотное планирование, связь измерений с пакетом, контроль потерь, восстановление неполного архива | После 12.1, тестовые транспорты |
| 12.3 | Валидация регистратора | Длительные офлайн-тесты, затем ступенчатые проверки на стоянке. Отдельное решение по поездкам | После 12.2, физические этапы только с допуском |
| 13 | Диагностика, события и аналитика | Сопоставление временных окон, качества и статистики. Чтение DTC и freeze frame только при подтверждённой поддержке и утверждённом контракте | После 12.3 |
| 13.1 | Анализ поездок | Локальные сводки, события, окна, качество и экспорт CSV/JSON | После 13 |
| 13.2 | Сравнение поездок | Явный выбор архивов, сопоставимые режимы, статистика с учётом времени наблюдения | После 13.1 |
| 14 | Системный промпт диагноста | Воспроизводимые сценарии от вопроса до заключения с указанием пробелов и проверкой границ доступа | После 13.2 |
| QA-03B | Полевая проверка Live MCP | Отдельный допуск, AVCS и Roughness, затем топливные коррекции через те же инструменты. Проверяем отказ для недопущенных ID, остановку и HW-END | После 14 и разрешения владельца |

Для каждого программного этапа нужны SDD, TDD, отрицательные сценарии с тестовым транспортом, регрессии архива и симулятора и Quality Gate на обеих версиях Python. Измеренные частоты QA-02 не гарантируют производительность Live.

## Результаты по этапам

Промежуточные списки задач и размеры регрессионного набора отражают состояние на момент соответствующего этапа.

### Sprint 00 — Подготовка проекта

- Подготовлены SPEC, AGENTS, ADR и архитектурная документация.
- Сверены SHA референсных репозиториев.
- Настроены Git и виртуальное окружение.
- Начальный коммит: `da1d2a5`.
- Полный аудит референсных реализаций остаётся предметом последующих этапов.

### Sprint 01 — TCP Transport

- Реализован асинхронный TCP-транспорт.
- Пройден цикл TDD: RED → GREEN → REFACTOR/QA.
- pytest: 21 из 21 тестов пройдены.
- Время выполнения тестов: 0.38 секунды.
- Ruff: все проверки пройдены.
- mypy: ошибок нет.
- Среда разработки: Windows, Python 3.13.2.
- Минимальная целевая версия Python: 3.12; совместимость требует отдельной проверки.
- Проверка физического ELM327 отложена до Sprint 03.
- Коммит: `b6915d4`.

### Sprint 02 — ELM327 Driver + Simulator

- Реализован асинхронный драйвер ELM327.
- Реализован TCP-симулятор адаптера в интеграционных тестах.
- Пройден цикл TDD: RED → GREEN → REFACTOR/QA.
- pytest: 54 из 54 тестов пройдены.
- Модульные тесты TCP: 21.
- Модульные тесты ELM327: 17.
- Интеграционные тесты ELM327: 16.
- Время выполнения тестов: 0.82 секунды.
- Ruff: все проверки пройдены.
- mypy: ошибок нет.
- Реализована сериализация команд.
- Реализована обработка фрагментации, эха, ошибок, таймаутов и отмены операций.
- Реализован строгий список разрешённых AT-команд.
- Физический адаптер пока не проверен.


### Sprint 03 — Hardware Probe & ECU Protocol Detection

**Status:** SOFTWARE COMPLETE / HARDWARE QA PENDING

- Hardware Probe CLI implemented.
- ECU protocol detection implemented.
- Explicit opt-in ECU communication via `--detect-protocol`.
- Strict read-only command allowlists.
- Configurable protocol detection timeout.
- Atomic JSON report publication.
- TCP simulator integration tests completed.
- Linux and Windows software validation completed.
- pytest: 94 passed.
- Ruff: all checks passed.
- mypy: no issues found in 9 source files.
- pip check: no broken requirements.

**Pending:**
- Physical ELM327 connectivity validation.
- Actual adapter IP address and TCP port verification.
- Actual ECU protocol identification.
- SSM2 compatibility verification.
- Extended protocol code coverage and protocol-specific cancellation testing.

### Sprint 04.1 — OBD-II Client

**Status:** Completed (software QA)

- SPEC: completed.
- RED: 32 expected failures, 94 passed.
- GREEN: 126 passed.
- REFACTOR & QA: 150 passed.
- New automated tests: 56.
- Linux and Windows verification: passed.
- Ruff, mypy, pip check: passed.
- Hardware validation: pending.
- Read-only safety restrictions: preserved.
### Sprint 04.2 — SSM2 Reference Analysis

**Status:** Completed

- pySSM2 and subaru-ssm-dashboard reference analysis completed.
- SSM2 packet structure and checksum documented.
- CAN and K-Line transport differences documented.
- Cylinder Roughness 1–4 definitions identified.
- Capability flag indexing documented.
- Reuse First and GPLv3 private-use strategy approved.
- ADR 0002 accepted.
- SSM2 Packet Codec specification prepared.
- Regression tests: 150 passed.
- Ruff and mypy: passed.
- Hardware validation: pending.
- RomRaider upstream definition licensing verification: pending.
### Sprint 04.3 — SSM2 Packet Codec

Status: COMPLETE

- [x] SSM2 initialization request encoding
- [x] Read-only address request encoding
- [x] K-Line frame encoding and decoding
- [x] Checksum and frame validation
- [x] ECU identity decoding
- [x] Read response decoding
- [x] Strict input validation
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows QA

Results:
- 226 tests passed (76 new tests)
- Ruff: passed
- mypy: passed
- No new dependencies
- No regressions

Hardware validation: pending.
### Sprint 04.4.1 — Transport Interface & ELM Extension

Status: COMPLETE

- [x] Common SSM2 transport interface
- [x] Dedicated ELM327 configuration allowlist
- [x] CAN adapter configuration
- [x] SSM2 session lifecycle management
- [x] Concurrent operation serialization
- [x] Timeout and cancellation handling
- [x] Idempotent session close
- [x] Existing command allowlist isolation
- [x] TCP simulator integration
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows QA

Results:
- 257 tests passed (31 new tests)
- Ruff: passed
- mypy: passed
- No new dependencies
- No regressions

Technical debt:
- Exclusive driver ownership enforcement
- Additional transport close failure handling

Hardware validation: pending.

### Sprint 04.4.2 — SSM2 CAN Transport

Status: COMPLETE

- [x] SsmTransport interface implementation
- [x] ELM327 CAN session integration
- [x] ECU initialization (AA / EA)
- [x] Single-address read (A8 / E8)
- [x] Single-line HEX response parsing
- [x] Multiline CAF1 response parsing
- [x] Response validation using SSM2 codec
- [x] ECU identity caching
- [x] Concurrent operation serialization
- [x] Timeout and cancellation handling
- [x] Read-only command restrictions
- [x] Session lifecycle management
- [x] TCP simulator integration
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows QA

Results:
- 298 tests passed (41 new tests)
- Ruff: passed
- mypy: passed
- No new dependencies
- No regressions

Technical debt:
- CAF1 individual frame length validation
- Exclusive driver ownership enforcement
- Additional transport close failure handling
- ECU capability and address validation

Hardware validation: pending.

### Sprint 04.4.3 — SSM2 K-Line Transport

Status: COMPLETE

- [x] SsmTransport interface implementation
- [x] ELM327 K-Line configuration
- [x] 4800 baud configuration
- [x] ECU initialization (BF / FF)
- [x] Single-address read (A8 / E8)
- [x] SSM2 packet codec integration
- [x] Frame header and length validation
- [x] Checksum validation
- [x] HEX response parsing
- [x] ECU identity caching
- [x] Concurrent operation serialization
- [x] Timeout and cancellation handling
- [x] Read-only command restrictions
- [x] CAN / K-Line session isolation
- [x] Session lifecycle management
- [x] TCP simulator integration
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows QA

Results:
- 352 tests passed (54 new tests)
- Ruff: passed
- mypy: passed
- No new dependencies
- No regressions

Technical debt:
- Exclusive driver ownership enforcement
- Additional transport close failure handling
- ECU capability and address validation
- ELM327 K-Line compatibility verification

Hardware validation: pending.
K-Line transport remains experimental until
physical hardware validation is completed.

### Sprint 04.4.4 — Transport Integration & Final QA

Status: COMPLETE (software)

- [x] Unified transport contract
- [x] SSM2 transport factory
- [x] ECU Protocol Detector integration
- [x] Exclusive ElmDriver ownership
- [x] Diagnostic command isolation
- [x] Cleanup exception handling
- [x] CAF1 frame validation
- [x] Transport lifecycle management
- [x] TCP simulator integration
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows software QA
- [x] Ruff and mypy checks
- [x] Dependency validation
- [ ] Real hardware validation

Results:
- Baseline: 352 tests
- RED: 22 failed, 352 passed
- GREEN: 374 passed
- REFACTOR: 388 passed
- New tests: 36
- New dependencies: none

Remaining limitations:
- Real ELM327 hardware compatibility
- Experimental K-Line configuration
- Real adapter CAF1 response validation
- ECU capability and parameter address validation

### Sprint 04.5 — SSM2 Client

Status: COMPLETE (software)

- [x] Unified SsmClient API
- [x] ECU identification
- [x] Identity caching
- [x] ECU capability discovery
- [x] Capability bit validation
- [x] Single-address reading
- [x] Sequential multi-address reading
- [x] Batch prevalidation
- [x] Immutable data models
- [x] Raw response preservation
- [x] Concurrent operation serialization
- [x] Cancellation and cleanup handling
- [x] Client lifecycle management
- [x] CAN and K-Line TCP integration
- [x] RED / GREEN / REFACTOR
- [x] Linux and Windows software QA
- [x] Ruff and mypy checks
- [x] Dependency validation
- [ ] Real hardware validation

Results:
- Baseline: 388 tests
- RED: 24 failed, 388 passed
- GREEN: 412 passed
- REFACTOR: 429 passed
- New tests: 41
- New dependencies: none

Remaining limitations:
- Real ELM327 and ECU compatibility
- Exclusive transport ownership by caller contract
- Mutable address sequence handling while waiting for lock
- ECU-specific parameter availability

### Sprint 04.6.1 Results

- SPEC / RED / GREEN / REFACTOR completed.
- 40 functional tests.
- 19 additional QA tests.
- 488 total tests passed.
- Ruff: passed.
- Mypy: passed (21 source files).
- Dependency check: passed.
- No regressions.
- No additional dependencies.
- Hardware QA remains pending.

### Sprint 04.6.2 Results

- SPEC / RED / GREEN / REFACTOR completed.
- 17 functional tests.
- 24 additional QA tests.
- 529 total tests passed.
- Ruff: passed.
- Mypy: passed (23 source files).
- Dependency check: passed.
- End-to-end CAN and K-Line integration verified.
- OBD-II Client and Hardware Probe integration verified.
- No regressions.
- No additional dependencies.
- Hardware QA remains pending.

#### Technical Debt

- Command log size is currently unlimited.
- Adapter configuration persists between TCP connections.
- Dedicated reconnection and unexpected disconnect tests pending.
- Response delays and fault injection pending.
- Full ELM327 specification emulation is out of scope.

### Sprint 04.6.3.3.1 — Fault Injection Engine

Status: Completed

Results:

- Deterministic fault scheduling implemented.
- Immutable fault model implemented.
- Seven fault kinds supported.
- Two named fault profiles implemented.
- Reset and instance isolation verified.
- 55 new tests added.
- Final regression: 673 passed.
- Ruff, Mypy and pip checks passed.
- No new runtime dependencies.

Limitations:

- Fault decisions are not yet executed by SimulatorServer.
- Physical adapter failure characteristics are not validated.

### Sprint 05 — Parameter Registry & Telemetry Collector

- [x] 05.1 — Parameter Registry Model
- [x] 05.2 — RomRaider Parameter Definitions
- [x] 05.3 — Capability Discovery & Parameter Resolution
- [x] 05.4 — Telemetry Sample Model & Timestamping
- [x] 05.5 — Priority Polling Scheduler
- [x] 05.6 — Telemetry Collector & Session Management
- [x] 05.7 — Ring Buffer & Diagnostic Triggers
- [x] 05.8 — SQLite Persistence
- [x] 05.9 — Integration & Final QA

The regression suite grew from 810 passing tests at 05.1 to 2442 at 05.9.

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

### Sprint 05.2 — RomRaider Parameter Definitions

- [x] 05.2.1 — Definition Research & SDD
- [x] 05.2.2 — XML Parser
- [x] 05.2.3 — Parameter Mapping & Conversion
- [x] 05.2.4 — Integration & Final QA

Status: Software complete
Regression: 929 passing tests

### Sprint 05.3 — Capability Discovery & Parameter Resolution

**Status: COMPLETED (software validation)**

- [x] 05.3.1 — Capability Model & SDD
- [x] 05.3.2 — SSM Capability Resolver
- [x] 05.3.3 — OBD-II Capability Resolver
  - [x] 05.3.3.1 — OBD Capability Evidence Model & SDD
  - [x] 05.3.3.2 — Extended PID Discovery
  - [x] 05.3.3.3 — OBD-II Capability Resolver
  - [x] 05.3.3.4 — Simulator Integration & Final QA
- [x] 05.3.4 — Resolved Parameter Catalog
- [x] 05.3.5 — Integration & Final QA

Acceptance results:

- 1254 passing tests.
- 325 new tests during Sprint 05.3.
- Ruff, Mypy and dependency checks passed.
- CAN and K-Line simulator acceptance passed.
- No new runtime dependencies.
- Hardware validation remains pending.

Architecture readiness: `docs/architecture/capability-readiness.md`

### Sprint 05.4 — Telemetry Sample Model & Timestamping

The starting baseline was 1254 passing tests.

- [x] 05.4.1 — Telemetry Sample Model & SDD
  - [x] Specification
  - [x] RED
  - [x] GREEN
  - [x] REFACTOR
  - [x] Final QA
  - [x] Documentation
  - 63 new tests.
  - 1317 passing tests in full regression.

- [ ] 05.4.2 — Clock Abstraction & Timestamping
- [ ] 05.4.3 — Data Quality & Failure Representation
- [ ] 05.4.4 — Diagnostic Reading Mapping
- [ ] 05.4.5 — Integration & Final QA

#### Sprint 05.4 — Telemetry Sample Model & Timestamping

- [x] 05.4.1 — Telemetry Sample Model & SDD
- [x] 05.4.2 — Clock Abstraction & Timestamping
- [ ] 05.4.3 — Data Quality & Failure Representation
- [ ] 05.4.4 — Diagnostic Reading → Telemetry Sample Mapping
- [ ] 05.4.5 — Integration & Final QA

Sprint 05.4.2 completed:

- SDD / RED / GREEN / REFACTOR completed.
- 79 clock tests passed.
- Full regression: 1396 passed.
- Ruff, Mypy, Pip and Git checks passed.
- Hardware validation remains pending.


- [x] 05.4.1 Telemetry Sample Model & SDD
- [x] 05.4.2 Clock Abstraction & Timestamping
- [x] 05.4.3 Data Quality & Failure Representation
- [ ] 05.4.4 Diagnostic Reading → Telemetry Sample Mapping
- [ ] 05.4.5 Integration & Final QA


- [x] 05.4.1 Telemetry Sample Model & SDD
- [x] 05.4.2 Clock Abstraction & Timestamping
- [x] 05.4.3 Data Quality & Failure Representation
- [x] 05.4.4 Diagnostic Reading → Telemetry Sample Mapping
- [ ] 05.4.5 Integration & Final QA

- [x] 05.4 Telemetry Sample Model & Timestamping
  - [x] 05.4.1 Telemetry Sample Model & SDD
  - [x] 05.4.2 Clock Abstraction & Timestamping
  - [x] 05.4.3 Data Quality & Failure Representation
  - [x] 05.4.4 Diagnostic Reading → Telemetry Sample Mapping
  - [x] 05.4.5 Integration & Final QA
- [ ] 05.5 Priority Polling Scheduler

- [ ] 05.5 Priority Polling Scheduler
  - [x] 05.5.1 Polling Schedule Model & SDD
  - [ ] 05.5.2 Priority Scheduling Algorithm
  - [ ] 05.5.3 Deadline & Frequency Management
  - [ ] 05.5.4 Dynamic Polling Configuration
  - [ ] 05.5.5 Overload & Starvation Prevention
  - [ ] 05.5.6 Integration & Final QA

- [x] 05.5.2 Priority Scheduling Algorithm
  - [x] SDD specification
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Extended QA
  - [x] Full regression — 1628 passed

- [x] 05.5.1 Polling Schedule Model & SDD
- [x] 05.5.2 Priority Scheduling Algorithm
- [x] 05.5.3 Deadline & Frequency Management
- [ ] 05.5.4 Dynamic Polling Configuration
- [ ] 05.5.5 Overload & Starvation Prevention
- [ ] 05.5.6 Integration & Final QA


- [x] 05.5.4 Dynamic Polling Configuration
  - [x] SDD
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Final QA

- [x] 05.5.5 Overload & Starvation Prevention
  - [x] SDD
  - [x] TDD RED
  - [x] SDD Amendment
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Final QA


- [x] 05.5 Priority Polling Scheduler
  - [x] 05.5.1 Polling Schedule Model & SDD
  - [x] 05.5.2 Priority Scheduling Algorithm
  - [x] 05.5.3 Deadline & Frequency Management
  - [x] 05.5.4 Dynamic Polling Configuration
  - [x] 05.5.5 Overload & Starvation Prevention
  - [x] 05.5.6 Integration & Final QA
    - [x] SDD
    - [x] Integration Acceptance Tests
    - [x] Extended QA
    - [x] Collector Readiness
    - [x] Final QA

### Sprint 05.6 — Telemetry Collector & Session Management

- [x] 05.6.1 Collector Architecture & Session Model
  - [x] SDD
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Extended QA
  - [x] Final QA
- [x] 05.6.2 Diagnostic Session Lifecycle
  - [x] SDD
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Extended QA
  - [x] Final QA — 1926 passed
- [x] 05.6.3 Diagnostic Reading Execution
  - [x] SDD
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR
  - [x] Extended QA
  - [x] Final QA — 1973 passed
- [x] 05.6.4 Async Telemetry Collection Loop
- [x] 05.6.5 Error Handling & Cancellation
- [x] 05.6.6 Runtime Polling Configuration
- [x] 05.6.7 Telemetry Record Publication
- [x] 05.6.8 Integration & Final QA

#### 05.6.4 — Async Telemetry Collection Loop

- [x] Collection loop specification.
- [x] CollectionWaiter abstraction.
- [x] AsyncioCollectionWaiter implementation.
- [x] TelemetryCollectionLoop implementation.
- [x] Scheduler and executor integration.
- [x] Deadline and sequence management.
- [x] Graceful stop and interruptible waiting.
- [x] Cancellation propagation.
- [x] Callback backpressure.
- [x] TDD RED / GREEN / REFACTOR.
- [x] Extended QA.
- [x] Full regression: 2015 passed.
- [x] Ruff / Mypy / dependency checks.

Status: COMPLETED



##### 05.6.5.1 — Failure Classification & Policy

- [x] Existing exception hierarchy research.
- [x] Failure classification specification.
- [x] FailureKind mapping.
- [x] Protocol-aware continuation policy.
- [x] Strict NO DATA recognition.
- [x] Complete continuation policy matrix.
- [x] Input validation.
- [x] Exception inheritance and precedence.
- [x] Exception integrity preservation.
- [x] Cancellation exclusion.
- [x] TDD RED / GREEN / REFACTOR.
- [x] Extended QA: 74 tests passed.
- [x] Full regression: 2089 tests passed.
- [x] Ruff / Mypy / dependency checks.

Status: COMPLETED


#### 05.6.5 Intermediate QA results

- [x] 05.6.5.2 Failure-Aware Diagnostic Execution
  - [x] SDD specification
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR & Extended QA
  - [x] Backward Compatibility
  - [x] Final QA — 2138 tests passed
- [x] 05.6.5.3 Failure-Aware Collection Loop
  - [x] SDD specification
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR & Extended QA
  - [x] Backward Compatibility
  - [x] Final QA — 2160 tests passed
- [x] 05.6.5.4 Session Ownership & Cancellation
  - [x] SDD specification
  - [x] TDD RED
  - [x] TDD GREEN
  - [x] REFACTOR & Extended QA
  - [x] Resource ownership and cancellation tests
  - [x] Backward Compatibility
  - [x] Final QA — 2176 tests passed

#### 05.6.5 Error Handling & Cancellation — COMPLETE

- [x] 05.6.5.1 Failure Classification & Policy
- [x] 05.6.5.2 Failure-Aware Diagnostic Execution
- [x] 05.6.5.3 Failure-Aware Collection Loop
- [x] 05.6.5.4 Session Ownership & Cancellation
- [x] 05.6.5.5 Integration & Final QA
  - [x] SDD & Acceptance Test Design
  - [x] Integration RED
  - [x] Defect EH-001 identification
  - [x] Integration GREEN
  - [x] REFACTOR & Extended QA
  - [x] OBD-II / SSM2 CAN / SSM2 K-Line integration
  - [x] Fault Injection integration
  - [x] Cancellation & Resource Cleanup validation
  - [x] Backward Compatibility
  - [x] Final QA — 2194 tests passed

#### 05.6.6 Runtime Polling Configuration — SOFTWARE COMPLETE

- [x] SDD & Architecture (RPC-01–RPC-09)
- [x] TDD RED — 40 expected failures; 2194 baseline tests passed
- [x] TDD GREEN — 2234 tests passed
- [x] REFACTOR & Extended QA — 2255 tests passed
- [x] Integration & Final QA
  - [x] Live switching, empty-schedule wake and invalid batch rejection
  - [x] OBD-II CAN / SSM2 CAN / SSM2 K-Line TCP simulator integration
  - [x] Fault injection, NO DATA policy, publication and cancellation boundaries
  - [x] Resource cleanup, continuous sequence and exact read-only commands
  - [x] Backward Compatibility
  - [x] Linux Final QA — Python 3.12.16, 2286 passed in 13.52s
  - [x] Windows Final QA — Python 3.13.2, 2286 passed in 24.99s
  - [x] Ruff format and lint, strict mypy and `pip check` passed on both platforms
  - [x] Windows `git diff --check` passed
- [ ] Project owner approval for the 05.6.6 commit

The full regression includes 92 runtime configuration cases. The final 31
TCP integration cases extended the suite without changing production code.
See [final acceptance](docs/specs/runtime-configuration-integration.md).
The simulator cannot establish physical ELM327 or ECU compatibility.
Hardware testing remains deferred until the software is complete and the
owner authorizes it.

#### 05.6.7 Telemetry Record Publication — SOFTWARE COMPLETE

- [x] SDD & Architecture
- [x] RED — 8 unit cases confirmed the baseline implementation
- [x] GREEN — the existing production code meets the publication contract
- [x] REFACTOR review — the unit tests remain as approved
- [x] A13 — 6 TCP cases cover continuation and graceful stop on OBD-II CAN,
  SSM2 CAN and SSM2 K-Line
- [x] Windows Final QA — Python 3.13.2, 2300 tests passed
- [x] Ruff format and lint, strict mypy, pip check and Git diff check passed

Hardware compatibility remains unverified. [SSM2-01](#ssm2-01-independent-address-validation)
was accepted in 06.1. [Publication contract](docs/specs/telemetry-record-publication.md) ·
[TCP acceptance tests](tests/integration/test_telemetry_record_publication_tcp.py).

#### 05.6.8 Collector Integration & Final QA — SOFTWARE COMPLETE

- [x] [End-to-end collector acceptance](tests/integration/test_collector_integration_final.py) and full regression

### Sprint 05.7 — Ring Buffer & Diagnostic Triggers

- [x] [DiagnosticCapture](src/subaru_mcp/telemetry/capture.py) retains bounded history and threshold events, including partial windows at session end.

### Sprint 05.8 — SQLite Persistence

- [x] [SQLite v1](docs/specs/sqlite-persistence.md) stores sessions, effective profiles, polls and event windows.
- [x] [File-backed tests](tests/integration/test_sqlite_persistence.py) cover transactions, reopening and CSV export.
- [x] [Recording tests](tests/integration/test_sqlite_recording_tcp.py) cover cancellation, backpressure and three loopback transports.
- [x] Windows Final QA — 50 SQLite cases and 2384 existing tests passed.

### Sprint 05.9 — Integration & Final QA

[Eight integration cases](tests/integration/test_sprint_05_integration_final.py) cover overload and recovery on three transports, a trigger window spanning two profile revisions with a missing reading, and four session pairs sharing a database after fresh capability discovery. Each case compares published records with reopened SQLite data and CSV.

The overload scenario uses 620 ms of virtual time per transport. Rates count completed requests over this window. All seven requests succeeded. Latencies use nearest-rank percentiles. Age is measured from the last successful completion to the end of the window.

| OBD / SSM | Samples | Hz | p50 / p95 (ms) | Skipped periods | Age (ms) |
|---|---:|---:|---:|---:|---:|
| rpm / c4 | 3 | 4.839 | 10 / 150 | 1 | 10 |
| load / c3 | 3 | 4.839 | 10 / 150 | 1 | 0 |
| coolant / c2 | 1 | 1.613 | 150 / 150 | 0 | 170 |

These figures describe the deterministic simulator trace. Physical adapter throughput remains unverified.

### Sprint 06 — MCP & Replay

- [x] 06.1 — SSM2-01. Программные проверки A01–A05 приняты, 58 целевых вариантов и 2500 тестов в полном прогоне.
- [x] 06.2 — [Replay SQLite v1](docs/specs/replay.md) без соединения с автомобилем. На Windows прошли [32 варианта A06–A10](tests/integration/test_replay.py) и 2532 теста полного прогона.
- [x] 06.3 — [управление локальной записью на симуляторе](docs/specs/simulator-recording.md). На Windows прошли [37 вариантов A11–A15](tests/integration/test_recording_service.py) и 2569 тестов полного прогона.
- [x] 06.4 — [типизированный MCP stdio](docs/specs/mcp-stdio.md) принят. На Windows прошли [14 вариантов A16–A19](tests/integration/test_mcp_stdio.py) с Python 3.12 и 3.13. Полный прогон на Python 3.13 включал 2583 теста.
- [x] 06.5 — [сквозная запись и Replay](tests/integration/test_sprint_06_integration_final.py). Через stdio для OBD-II CAN, SSM2 CAN и SSM2 K-Line выполнены start → configure → stop, затем новый процесс Replay сверен с SQLite по ревизиям, измерениям, окнам и статистике. Синтетический архив проверяет непустые ошибки двух видов и окна. Подготовлено 5 вариантов A20 и повтор 141 варианта A01–A19. На момент приёмки на Windows прошли 2588 тестов полного прогона на Python 3.13.2 и на Python 3.12.12. Принят владельцем после независимого ревью, коммит `77e95dd`.
- [x] 06.5.1 — [контракт источника системных часов](tests/unit/test_system_clock_resolution.py). Итерация принята после независимого ревью, D-06.5-1 закрыт. В Windows на Python 3.12.12 прежний `GetTickCount64()` с шагом 15,625 мс мог давать нулевую задержку для запроса длительностью 5 мс. `SystemClock` переведён на `time.perf_counter_ns()`. По [CLK-002](docs/specs/telemetry-clock.md) требуется разрешение не хуже 1 мс. На проверенной системе с Python 3.12.12 и 3.13.2 `QueryPerformanceCounter()` сообщил разрешение 100 нс. На каждой версии прошёл 2591 тест, включая три новых теста часов и 146 вариантов A01–A20.

### Sprint 07 — Diagnostic Capabilities Audit & Architecture Review

- [x] [Аудит возможностей](docs/architecture/diagnostic-capabilities-audit.md) сопоставил требования с реализацией восьми MCP-инструментов. Разделены возможности внутренних модулей, архивного чтения и записи на симуляторе.
- [x] [Обзор архитектуры агента](docs/architecture/diagnostic-agent-review.md) описал индивидуальный профиль автомобиля, поиск применимых нормативов, проверку достоверности показаний и шесть диагностических сценариев.
- [x] Независимое ревью завершено. На Windows с Python 3.13.2 и 3.12.12 прошли по 308 целевых тестов и по 2591 тесту полной регрессии. Код и тесты в Sprint 07 не менялись.

P0304 остаётся первым практическим сценарием. Идентификация конкретного автомобиля и проверка датчиков на оборудовании в аудит не входили. Предложения по расширению MCP и разработке системного промпта требуют отдельного решения.

## Технический долг

### CAT-01 Расширенные параметры SSM (`ecuparam`)

- [ ] **204 записи RomRaider, действительные только для перечисленных ROM ID, отложены решением D-28.** Не генерируются, не попадают в каталог и не читаются. Каждая запись привязана к списку `<ecu id="…">`; без сверки с `identity.rom_id` это чтение чужого адреса под своим именем.

**Условия пробуждения:** сверка ROM ID (5 байт из `identity`) с перечнем записи; отдельное аппаратное свидетельство на конкретном блоке, что запись читается и означает заявленное; отдельное решение владельца. Основание — [ADR-0006](docs/decisions/0006-catalog-source.md) D-28, порядок работ — [задание Sprint 14](SPRINT-14-CATALOG-TASK.md) §7.

### QA-04 Невалидный по каталогу запрос узнаётся после чтения идентичности

`hardware_qa03b`: `--parameter p14` (нет в каталоге) и `--parameter p1` (один проводной
адрес) проходят разбор командной строки, открывают драйвер, читают идентичность и только
потом отказывают. `GROUP_BY_ID` статичен, поэтому оба условия известны до открытия
порта, и на машине это лишний обмен. Отдельно: `MAX_PARAMETERS = 4` считает параметры, а
не проводные адреса — `p8, p12, p63, p64` даёт шесть адресов и отвергается уже после
идентичности. Замечание P3-10 первого круга ревью. Чинится переносом `definitions_for` и
`expand_addresses` до `_probe` плюс тест, что при таком запросе драйвер не открывается.

### SSM2-01 Independent address validation

- [x] **Независимо проверять разрешение на чтение каждого SSM2-адреса непосредственно перед отправкой по CAN и K-Line.** Закрыто владельцем по итогам Final QA 06.1 на `efea8a6e09ea607f4d231889b54cccc8f928c963`.

В 06.1 клиент проверяет все адреса пакета, а драйвер под блокировкой сверяет владельца, поколение TCP-соединения и точный кадр для запрошенного адреса. Проверки выполнены на симуляторе. Аппаратные испытания согласуются отдельно. [Контракт](docs/specs/ssm2-client.md#sprint-061--ssm2-01) · [Тесты](tests/integration/test_ssm_read_permissions.py).

**Критерии приёмки**

- Проверять разрешение на чтение параметра в диагностическом сервисе. Перед отправкой по CAN и K-Line независимо сверять адрес с проверенным реестром и подтверждёнными возможностями ЭБУ текущей сессии.
- Отклонять чтение, если адрес неизвестен или не поддерживается, разрешение отсутствует либо относится к другой сессии. Для каждого случая тестовый транспорт должен зафиксировать ноль команд чтения.
- Для разрешённого адреса подтвердить ровно одно штатное чтение в отдельном тесте каждого транспорта. Сохранить запрет записи в ЭБУ и произвольных команд.

Основания — [SPEC F05](SPEC.md#L13), [ADR-0002](docs/decisions/0002-ssm2-transport.md#L5) и [правила проекта](AGENTS.md#L7).
Реализация — [политика](src/subaru_mcp/ssm/policy.py#L26), [исполнитель](src/subaru_mcp/collector/executor.py#L59), [SSM2-клиент](src/subaru_mcp/ssm/client.py#L67) и [драйвер ELM327](src/subaru_mcp/elm/driver.py#L141).
