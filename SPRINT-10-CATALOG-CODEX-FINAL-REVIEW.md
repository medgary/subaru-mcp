# Sprint 10 · независимая проверка и исправления

30.12.2026 · ветка master · база subaru-mcp `71b1a6c20134a1fbba7fd2c4ca5851dcd1a12f03`. Исполнитель кода и исправлений — Codex. Другой агент review10 с отдельным контекстом по явному поручению владельца проверил снимок первой сдачи, затем исправления. Исполнитель запускал тесты и предоставлял результаты. Рецензент не редактировал проект. Данные об общем времени работы и токенах отсутствуют. Критерии и веса зафиксированы в AI-CODE-QUALITY-SCORECARD.md v1.0 до изменений.

**Рекомендация — готово к приёмке владельцем.** Повторная оценка 96,25/100, отлично. Закрыты два P1, пять P2 и один P3. Ограничения на реальные чтения не менялись.

[Задание](SPRINT-10-CATALOG-TASK.md) · [SDD с дополнением ревью](SPRINT-10-CATALOG-SDD.md) · [Контракт](docs/specs/subaru-catalog.md) · [Регрессии](tests/unit/test_catalog10_review.py).

Локальный SPRINT-10-CATALOG-FINAL-REPORT.md оставлен без перезаписи. Его 13 SHA-256 совпали с входными файлами. Статусы PASS в нём отражали самооценку автора. Входные C10-02/03/04/07/10/11/12/16/17/18/23 требовали исправлений либо дополнительных доказательств. Настоящая запись обновляет выводы и номера строк после ревью. Ещё более ранний отчёт DeepSeek относился к отсутствию сдачи. Изменения Sprint 10.1 не оценивались.

## Шкала качества

Порядок четырёх отметок совпадает со столбцами исходной рубрики. Единица даёт четверть веса. Оценки первой сдачи даны по исходному снимку до исправлений. Дополнительно к замечаниям рецензента исполнитель выявил пересечения диапазонов, двойной обход входа и несоответствие версии записи. Количество замечаний не вычитается второй раз.

| Критерий | Вес | Первая сдача | Балл | Основание оценки входа |
|---|---:|---|---:|---|
| SDD и матрица | 20 | 0010 | 5 | SDD 5–14, нет точных сигнатур, F/T и порядка отказов |
| Архитектура | 15 | 1101 | 11,25 | policy 52–73 дублирует вычисление масок |
| Корректность | 15 | 1101 | 11,25 | Несогласованность привязки и статуса при замене полей |
| Тесты | 15 | 0101 | 7,5 | Отсутствие отдельного RED для F и непойманные контрпримеры |
| Безопасность | 10 | 0100 | 2,5 | Ложный допуск и выдача маркеров на уровне Python |
| Типизация и читаемость | 5 | 1001 | 2,5 | Неописанные формы ответа и длинные ветвления |
| Ошибки и границы | 5 | 0111 | 3,75 | 12.0 проходит как PID 12 |
| Регрессии | 5 | 1111 | 5 | 3523 → 3688 на обеих версиях |
| Документация | 5 | 1111 | 5 | Оба проверяемых примера и границы |
| Достоверность отчёта | 5 | 1101 | 3,75 | C10-12/17/18 были заявлены шире проверок |

Первая сдача **57,50/100**, неудовлетворительно. Два P1 и четыре P2 независимого рецензента блокировали приёмку. Отдельно выявлена одна неточность P3. Повторный результат ниже учитывает доработки и новые доказательства.

### Повторная оценка независимого рецензента

| Критерий | Вес | Отметки | Балл | Основание |
|---|---:|---|---:|---|
| SDD и матрица | 20 | 1111 | 20 | Дополнение SDD 7–34 и матрица 23 критериев ниже |
| Архитектура | 15 | 1111 | 15 | policy.py 54–76, registry/ssm_resolver.py 12–20, общее вычисление битов и OBD-маски |
| Корректность | 15 | 1111 | 15 | model.py 139–177, reference.py 77–156, policy.py 101 до конца |
| Тесты | 15 | 0111 | 11,25 | Отдельный предварительный RED группы F исходной сдачи не проводился. Компенсирующие проверки зафиксированы ниже, исторический недостаток не устранить задним числом |
| Безопасность | 10 | 1111 | 10 | test_catalog10_review.py 99–148, 256–282 и проверка активной сессии |
| Типизация и читаемость | 5 | 1111 | 5 | directory.py 12–40, model.py 309–412, статические проверки |
| Ошибки и границы | 5 | 1111 | 5 | test_catalog10_review.py 138–229 и test_catalog10_directory.py 74–119 |
| Регрессии | 5 | 1111 | 5 | Два полных прогона и сверка дельты ниже |
| Документация | 5 | 1111 | 5 | docs/specs/subaru-catalog.md 7–119, буквальный запуск примеров |
| Достоверность отчёта | 5 | 1111 | 5 | Сверка хешей, коды возврата и Git, ограничения и история исправлений сохранены |

Итого **96,25/100**. Оценка не заменяет решение владельца о приёмке.

## Что воспроизвели и исправили

Номера до исправлений относятся к исходным хешам. Для результатов приведены актуальные места и имена тестов. Ни один контрпример не отправлял данные автомобилю и не демонстрировал доступ через MCP.

| ID | Приоритет | Контрпример первой сдачи и последствие | Исправление и проверка |
|---|---|---|---|
| R1 | P1 | policy.py 76–134 и model.py 187–204. Подмена через dataclasses.replace превращала P52 в verified с доступным числом. Подмена адреса и capability P48 сохраняла conditional. Сравнение переданной версии только с Session допускало чужую запись | model.py 139–177, policy.py 54–105. Привязка к исходному снимку и версии каталога на всех путях публикации и допуска. Копирование изменённой записи не переносит привязку. test_direct_policy_does_not_promote_untrusted_records, test_wrong_membership |
| R2 | P1 | model.py 241–246 и directory.py 65–86. Вставленные в имя маркер и путь попадали в ответ. При повторном обходе изменяемой коллекции проверенная и опубликованная записи могли различаться | Единый снимок входа, контроль происхождения, типизированная проекция. test_altered_candidate_cannot_be_published, test_single_snapshot_of_input, test_scope_and_fingerprint |
| R3 | P2 | model.py 250–253. Числовое равенство int и float допускало неверный тип PID, последующая проверка могла вызвать TypeError | Точный тип PID, общее вычисление через supported_pids и capability_bit. test_same_id_with_mismatched_definition_is_not_a_valid_profile, test_obd_contract |
| R4 | P2 | reference.py 74–125. Не проверялись единица и сторона AVCS, отсутствовала часть происхождения | model.py 59–123, reference.py 100–175. Проверка описания и единицы по XML, пути, селектора, причины и обоих хешей. test_candidate_crosscheck, test_origin_is_internal, test_legacy_and_avcs_origin |
| R5 | P2 | reference.py 146–160. По числу вариантов нельзя было проверить точное наличие ключа ROM | model.py 124–133, reference.py 190–220. Внутренние отпечатки вариантов и строгий предикат. test_rom_match_is_exact_and_is_not_permission сравнивает точный, похожий, иной регистр, пустой и отсутствующий ключи. Без независимого подтверждения калибровки любая расширенная запись заблокирована |
| R6 | P2 | SDD 5–14 и исходные проверки C10-07/18. Не хватало приоритетов, трассировки сценариев и проверок побочных эффектов | Дополнение SDD, test_obd_contract, test_no_io_or_workers и отдельная проверка с активным контекстом ниже. Исторический пропуск RED не скрыт |
| R7 | P2 | Дополнительная находка исполнителя. Две пары SSM записей с общим адресом, одна пара не имела ambiguous | reference.py 77–98. Различать target и проверять пересечение всех байтов скалярных записей. test_same_address_is_ambiguous, test_overlapping_byte_ranges. В эталоне теперь 68 неоднозначных вместо 66 |
| R8 | P3 | В описании AVCS отсутствовал диапазон первичного XML | docs/specs/subaru-catalog.md 83–89. subaru-ssm-dashboard 94c2df3ca4b92e55a30b9350eed05eda368265d0, tools/romraider/logger_METRIC_EN_v370.xml.gz, XML 453–488. Сравнение pySSM2 10c72c1d1493a2984052075a900a12da19f3e5ca, logger.xml 299–334 и 516–551 |

Общее число первопричин с учётом дополнительной находки — 2 P1, 5 P2, 1 P3. Ревьюер подтвердил устранение блокеров в коде. Служебные методы сборки с префиксом подчёркивания принадлежат доверенному локальному процессу. Контроль целостности не предназначен для защиты от стороннего Python-кода, который уже выполняется с полным доступом к памяти.

## Матрица повторной проверки

Пути реализации относительно src/subaru_mcp/catalog. Название review::test_wrong_membership означает tests/unit/test_catalog10_review.py::test_wrong_membership. Связь с F/D/T и границы применимости описаны в SDD.

| ID | Статус | Код и строки | Проверка |
|---|---|---|---|
| C10-01 | PASS | model.py 59–180, directory.py 12–40 | contracts::test_public_projection |
| C10-02 | PASS | model.py 23–49, 163–176, 309–412 | build::test_invalid, limits::test_bad_definition, review::test_single_snapshot_of_input и test_same_id_with_mismatched_definition_is_not_a_valid_profile |
| C10-03 | PASS | model.py 95–177, reference.py 158–171 | review::test_origin_is_internal, test_wrong_membership, build::test_order |
| C10-04 | PASS | reference.py 48–98 и 158 до конца | limits::test_selection, review::test_same_address_is_ambiguous и test_overlapping_byte_ranges, сверка 165 |
| C10-05 | PASS | policy.py 54–76, registry/ssm_resolver.py 12–20 | limits::test_mask, policy::test_capability |
| C10-06 | PASS | model.py 218–240, policy.py 54–97 | policy::test_obd, limits::test_obd_context, review::test_obd_contract |
| C10-07 | PASS | policy.py 79–98, reference.py 100–157 | review::test_candidate_crosscheck, test_obd_contract и числовой аудит ниже |
| C10-08 | PASS | model.py 255–305, 470 до конца | policy::test_legacy, limits::test_catalog_extension |
| C10-09 | PASS | directory.py 78–135, policy.py 101 до конца | contracts::test_unknown_after_bit, directory::test_flow |
| C10-10 | PASS | policy.py 11–76 и 101 до конца | policy::test_denial, review::test_wrong_membership, семь замен контекста |
| C10-11 | PASS | reference.py 100–157, policy.py 101 до конца | review::test_candidate_crosscheck, policy::test_conditional |
| C10-12 | PASS | model.py 124–133, reference.py 190–220 | review::test_rom_match_is_exact_and_is_not_permission и test_direct_policy_does_not_promote_untrusted_records |
| C10-13 | PASS | model.py 218–305, directory.py 78–135 | limits::test_aliases, двукратная реальная сборка |
| C10-14 | PASS | directory.py 147–196 | directory::test_search, limits::test_search_matches_card |
| C10-15 | PASS | directory.py 42–76 и 137–196 | directory::test_pages, test_expired, test_scope, review::test_cursor_scope_filter_and_session |
| C10-16 | PASS | directory.py 78–135 и 197 до конца | limits::test_search_matches_card, directory::test_ambiguous, пересчёт страниц |
| C10-17 | PASS | model.py 139–177, directory.py 78–135 | review::test_altered_candidate_cannot_be_published, limits::test_scope_and_fingerprint, contracts::test_untrusted_fields |
| C10-18 | PASS | reference.py 40–47, directory.py 137 до конца | contracts::test_import_and_queries_do_not_connect, review::test_no_io_or_workers и контроль активной сессии ниже |
| C10-19 | PASS | Общий помощник registry/ssm_resolver.py, без изменения публичного resolve_ssm | Полные Gate и сверка восьми TOOLS |
| C10-20 | PASS | directory.py 147 до конца | directory::test_flow и синтетический публичный пример |
| C10-21 | PASS | README.md 111, docs/specs/subaru-catalog.md 7–119 | Опубликованные команды выполнены, проверены ссылки |
| C10-22 | PASS | Шесть файлов test_catalog10_*.py | Gate и повторы ниже |
| C10-23 | PASS | Этот отчёт и предыдущий локальный отчёт первой сдачи | Сверка статусов, команд и хешей |

## Доказательства

История разработки первой сдачи сохранена. Исходный полный набор до разработки содержал 3523 теста, первая сдача — 3688 на каждом интерпретаторе. Повторное ревью проверило входные хеши. Входная оценка использует сохранённый Gate. Отдельного повторного полного запуска до начала исправлений не проводили.

Корректирующий RED на tests/unit/test_catalog10_review.py — 16 failed из 17, затем 23 failed из 24 после расширения проверок. После первой правки 2 failed из 39 по привязке версии и отпечатку XML. Дополнительные проверки границ и чисел выполнены сразу на новой реализации. При замене подменённых вручную фикстур на явную сборку выявились две последовательные ошибки настройки тестовой группы. Их исправили без отмены проверок отказа. mypy выявил два неверных именованных аргумента update для TypedDict, заменены присваиванием конкретных ключей. GREEN — 215 passed. Пропущенный при первой сдаче предварительный RED группы F остаётся историческим недостатком. Результаты первой попытки не переписывались.

| Интерпретатор | До разработки | Первая сдача | После ревью | Длительность | Exit |
|---|---:|---:|---:|---:|---:|
| Python 3.13.2 | 3523 | 3688 | 3738 passed | 418,25 с | 0 |
| Python 3.12.12 | 3523 | 3688 | 3738 passed | 466,75 с | 0 |

Дельта +215 к базе, +50 к исходной сдаче на каждой версии. Все 50 новых проверок собраны из test_catalog10_review.py с параметризацией. Прежние 165 проверок каталога сохранены, три теста с вручную изменёнными записями переведены на проверяемые фикстуры или явный отказ. Набор до Sprint 10 не менялся.

Пять повторов по 215 проверок каждой версии, все exit 0. Python 3.13.2 — 1,60 / 1,69 / 1,69 / 1,73 / 1,68 с. Python 3.12.12 — 2,04 / 2,58 / 2,40 / 2,07 / 2,02 с. Ruff format и check 302 файла, mypy 106 модулей на обеих версиях, pip check, проверка импорта и git diff --check без ошибок, блок 5,18 с. У новых файлов отдельно проверены UTF-8, конечный перевод строки, отсутствие хвостовых пробелов, 53 локальные ссылки и три диапазона. Сами отчёты исключены из хешей продуктов.

[Два блока спецификации](docs/specs/subaru-catalog.md) исполнены буквально, оба exit 0 на обоих Python, 0,89 и 3,41 с соответственно за пары. Синтетика дала `27 6 not_evaluated`. Реальная сборка на обоих интерпретаторах дала 58 стандартных, 40 переключателей, 55 ROM-зависимых кандидатов и 12 OBD. Из 58 стандартных пять target=3 и пять двухбайтовых, включая одну общую позицию. Формулы — 20 verified, 4 candidate, 2 conflict, 139 unsupported. Из 139 неоднозначны 68. Отпечатки вариантов ROM не выдаются, адреса расширенных записей отсутствуют.

Повторён блок «Контрольная сверка прав и выдачи» из SPRINT-10-CATALOG-FINAL-REPORT.md на обоих Python. Синтетическая полная поддержка и тестовое разрешение дали SSM 8 admitted, 4 conditional, 12 not_admitted, 141 blocked. OBD 12 admitted, 12 not_admitted, 141 blocked. Все семь отрицательных изменений контекста исключили разрешённые записи. Все 256 значений четырёх AVCS сверены. Не проверяет автомобиль. Внешние источники остаются на диске владельца. Подтверждение реальной прошивки, настройка прав Live и аппаратный доступ в этот этап не входят.

### Команды из корня проекта

Полные pytest запускались двумя отдельными процессами. Для воспроизведения приведён последовательный эквивалент. Контрольный прогон проверки единиц и нижней границы OBD под запретом I/O, сети и фоновых задач — оба exit 0, 12/12. Тесты с существующими аппаратными названиями выполнялись только на программных стендах.

```powershell
$py = '.\.venv\Scripts\python.exe'
$p12 = '.\.venv\qa064\sdk\Scripts\python.exe'
git rev-parse HEAD
git status --short
& $py -m pytest -q -W error --tb=line tests/unit/test_catalog10_review.py
foreach ($exe in $py,$p12) {
    & $exe -VV
    & $exe -c "import subaru_mcp"
    & $exe -m pip check
    & $exe -m pytest -q -W error --tb=short
}
& $py -m ruff format --check src tests
& $py -m ruff check src tests
& $py -m mypy src
& $py -m mypy --python-version 3.12 --python-executable $p12 src
git diff --check
$f=@(Get-ChildItem tests/unit/test_catalog10_*.py|Sort-Object Name|ForEach-Object FullName)
foreach($exe in $py,$p12){
& $exe -VV
foreach ($i in 1..5) {
$sw=[Diagnostics.Stopwatch]::StartNew()
& $exe -m pytest -q --no-header -W error --tb=short @f
"iteration=$i exit=$LASTEXITCODE seconds=$($sw.Elapsed.TotalSeconds)"
if($LASTEXITCODE -ne 0){throw 'catalog tests failed'}
}}
```

```powershell
foreach ($exe in @('.\.venv\Scripts\python.exe','.\.venv\qa064\sdk\Scripts\python.exe')) {
@'
import sys
import asyncio
import threading
from unittest.mock import patch
from subaru_mcp.catalog.directory import Directory
from subaru_mcp.catalog.model import demo
from subaru_mcp.catalog.policy import Session, decode
from subaru_mcp.obd.evidence import ObdCapabilityEvidence
def deny(*args, **kwargs):
    raise AssertionError("unexpected work")
def audit(event,args):
    if event=="open" or event.startswith("socket."):
        deny()
c=demo()
s=Session("sample",c.version,"obd",frozenset(x.group for x in c.entries),True,True,
          masks=ObdCapabilityEvidence(b"\xff"*4,b"\xff"*4),operation_allowed=True)
d=Directory(c)
expected={"rpm":("rpm",0),"speed":("km/h",0),"load":("%",0),"throttle":("%",0),
"map":("kPa",0),"baro":("kPa",0),"coolant":("C",-40),"iat":("C",-40),
"stft":("%",-100),"ltft":("%",-100),"maf":("g/s",0),"timing":("deg",-64)}
with patch.object(threading.Thread,"start",deny),patch.object(asyncio,"create_task",deny):
    sys.addaudithook(audit)
    for k,(unit,minimum) in expected.items():
        card=d.info({"parameter_id":k,"session_id":"sample"},s)
        assert card["admission_status"]=="admitted" and card["unit"]==unit
        e=c.get(k)
        assert decode(e,bytes(e.width))==minimum
print("PASS",sys.version_info[:3],len(expected))
'@ | & $exe -B -X utf8 -
if ($LASTEXITCODE -ne 0) {throw 'OBD contract'}
}
```

## SHA-256 повторной сдачи

```text
5AC19A2B86A0E189B89C087DA5377DB7D51F85E6CC54C5C40A80F79190AFF25B  src/subaru_mcp/registry/ssm_resolver.py
EA6BF63E8D1E8CADA6D92E764721A3D833F0D382BE199FF0287506E0C584ADAC  README.md
3DA5C0611A9DF64C9F2FA566AE7DA76969C4258266B1FF9D99AB570BEB132C1B  SPRINT-10-CATALOG-SDD.md
CA3A1093DA25F5FB1203619611298B7B5D82B12C52AEC6975EB93381D7CD09AC  docs/specs/subaru-catalog.md
714C6155E78D0F9D3ACA7FD37BD8980057D76C0FCCE8AAD7B72701A6A9339B01  src/subaru_mcp/catalog/__init__.py
F25C550D1ED38AD17296B02F85F32252A207F343BBD3A7C302F6E0EBBC071AED  src/subaru_mcp/catalog/directory.py
FFE4E9D4822A862F778B0E84F90F03B520AC868C3D977A4EA5B63C5E54D81A1F  src/subaru_mcp/catalog/model.py
9EA72DB277795C69866353421CE2D15CD06BE59E61B78E532CCCE7BC9BC11B37  src/subaru_mcp/catalog/policy.py
EB27049EB0DEA84DA49F3D7E6EE91B394640C43A4ADE5E95309598C6DE903124  src/subaru_mcp/catalog/reference.py
BC4F28C194309E4B702523CBA88A666B05CA5E9EBFEE9BE6AE9D7A8DAA706969  tests/unit/test_catalog10_build.py
DF6959F53BDF290FC821D712EC8BFADE5F24019A4D1A008518F7B870AB425C65  tests/unit/test_catalog10_contracts.py
9E43A870C45BA3E85126441E121E2610B9723FBB5F787A5FFEF2D9805B7AFC9C  tests/unit/test_catalog10_directory.py
EF93E9941D9D7623A2383B07BA3D531B5641D6A691AEBC21D81AC836C51AA085  tests/unit/test_catalog10_limits.py
E846A932431046D96AEA12C9393CD5C37E1B3DA1FA79252D9A6BFC4A1908DF09  tests/unit/test_catalog10_policy.py
F9997EF4ED70F58AE89683317F0DFEF9D9D6FF75A3B205B07AC5331AABFDF7C7  tests/unit/test_catalog10_review.py
```

Изменены отслеживаемые README.md и src/subaru_mcp/registry/ssm_resolver.py. Новые файлы каталога, тестов, SDD и спецификации остались без индексации. Входной отчёт игнорируется Git, текущий локальный отчёт не проиндексирован. Ранее существовавшие посторонние файлы не затронуты. Коммит, push и аппаратные операции не выполнялись.
