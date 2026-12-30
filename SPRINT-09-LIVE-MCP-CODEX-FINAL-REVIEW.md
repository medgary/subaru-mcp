# Sprint 09 · независимое ревью и исправления Codex

> Архив до утверждения. 30.12.2026 владелец утвердил [D-01–D-11](docs/decisions/0004-live-mcp.md). Sprint 09 закрыт. Для проверки итоговой редакции в блоке ниже ожидается 11 строк решений вместо 10.

**Вердикт после правок — проект можно передать владельцу на рассмотрение.** Входная редакция требовала исправлений. Live ещё не реализован. Выбор из D-01–D-10 принадлежит владельцу. Приёмка, запуск Sprint 10 и полевые испытания не объявлены.

## Объём и исходное состояние

База subaru-mcp `9738a14223fda375d87e5d587899b09cc4d94808`. Пять файлов из [задания](SPRINT-09-LIVE-MCP-TASK.md) находились вне индекса. SHA-256 всех пяти совпали с таблицей `6.3 [ревью 5](SPRINT-09-LIVE-MCP-PRIMARY-REVIEW-5.md). Это ревизия 4 DeepSeek Flash. Входные 9 P2 и 12 P3 из ревью 5 требовали разбора. Исправления после этой точки выполнены Codex. Предыдущие отчёты рецензента оставлены как история.

Шкала AI-CODE-QUALITY-SCORECARD.md v1.0 прямо исключает архитектурный аудит из оценки кода. Оценка дана по покрытию 20 критериев. На входе я дополнительно отметил частичное соответствие L09-01 из-за неверного описания запуска симулятора. После правок 20 критериев покрыты на уровне проекта. Независимая оценка исходной сдачи и самопроверка моих правок разделены.

## Проверенные замечания и решения

| Замечания | Контрпример и последствие | Исправление и проверка |
|---|---|---|
| R-47, R-48, R-60 | Чистая отмена identify приводила к разным terminal, disconnect повторно мог показать ложный stopping. В connected без новых вызовов не было явного дедлайна | Контракт `4.3, `5.6, `5.9, `5.13 и `9.2, ADR `4.3. Повтор ключа возвращает квитанцию, новый ключ проверяет состояние. T-J04/05/12 |
| R-49, R-50, R-56 | Два профиля до connect давали неопределённый бюджет. До not_before и при ошибке store отказы не различались | `2.2, `5.4 и `5.12. Определены поколение store, закрытое состояние и порядок ошибок. T-A01, T-J01/02 |
| R-51 | После перезапуска operation_id потерян и снимок нельзя найти в мониторинговых страницах | `7.2. Отдельный проект чтения Replay v2 по паре ID, офлайн и без продолжения сессии. T-H03, T-J11. Схема хранения требует D-07 |
| R-52, R-53 | Сервис проверил разрешение, затем ожидал lock. За это время владелец отозвал допуск | Аудит `4 и контракт `6.1. Дополнены четыре строки повторного использования. Ожидания предшествуют окончательной проверке у записи. T-J03 контролирует физическую отправку |
| R-54, R-55, R-57 | При конфликте формул поиск ошибочно требовал поле value. При остановке тест запрещал финализацию архива | `5.7, T-C02/04/05, T-E08. Разделены метаданные, отказ операции и запись завершения |
| R-58, R-59, R-62 | Дефолт из реестра мог превысить профиль. Второй пакет мог попасть в окно до commit | `5.9–5.12, `8.2, T-J07–09. Пределы проверяются после подстановки, pending удерживается до решения writer |
| R-61, R-63 | Нет успешных измерений или ответ приходит после сессионного дедлайна | `5.15, `6.4, T-J06/10. Определены null, частоты, часы и различие между запретом новых отправок и временем уже начатого обмена |
| R-64–R-66 | В ADR потеряны overrides и нижняя граница OBD. Сценарий предполагает способ обновления допуска | ADR `3 и `4.6, валидация `7. Указана зависимость от D-08 |
| R-67 | Старый вызов Python через stdin не воспроизводится без текста | История сохранена. Ниже дан полный заменяющий блок проверки |

Дополнительные находки Codex при ручной сверке:

- **P2.** В `6.1 ожидание минимального интервала шло после проверки статуса и допуска. Дефект связан с R-53. В [исполнителе](src/subaru_mcp/collector/executor.py#L59-L115) проверка определения предшествует [блокировке драйвера](src/subaru_mcp/elm/driver.py#L151-L175). В [TCP](src/subaru_mcp/transport/tcp.py#L77-L84) передача происходит до drain. В проекте проверка помещена после ожиданий для A8 и PID. Также устранено противоречие между отказом preflight без смены состояния и обязательной остановкой при обнаружении отзыва.
- **P2.** Сценарий A мог пытаться открыть новый сеанс при занятом lease и ссылался на отсутствующее поле статуса expected_revision. Добавлены disconnect, ожидание terminal, генерация ключей клиентом и явное копирование revision. Для начального пустого задания определена граница без первого poll. Синтетические углы приведены к шагу однобайтного преобразования, для условной карточки выделено отдельное требование. Ни один флаг не заменяет полевой допуск.
- **P2.** T-F03 пытался обнаружить неподтверждённый снимок через выборку мониторинга. Разделены отказ commit снимка и отказ следующей записи мониторинга. См. T-F03/08. При EOF прекращены новые отправки и определён остаток принятого плана.
- **P3.** Симулятор без [непустого --allow](src/subaru_mcp/mcp/__main__.py#L137-L139) отклоняется при запуске. Исправлена таблица режимов аудита.

## Матрица результата

В каждой строке итог относится к полноте документации. Сценарии T — будущие проверки на тестовом транспорте. Они ещё не исполнялись.

| Критерий | До | После | Свидетельство |
|---|---|---|---|
| L09-01 | PARTIAL | PASS | Аудит `2, реальные права и поля восьми моделей |
| L09-02 | PARTIAL | PASS | Аудит `4, lifecycle, clock, reader, драйвер |
| L09-03 | PASS | PASS | ADR `3, варианты A/B/C |
| L09-04 | PARTIAL | PASS | Контракт `4, T-J04/05 |
| L09-05 | PARTIAL | PASS | `2, T-A01 и T-J01/02 |
| L09-06 | PASS | PASS | `3, пять независимых статусов |
| L09-07 | PARTIAL | PASS | `3 и `5.7, T-C04/05 |
| L09-08 | PASS | PASS | `5.1, таблица кандидатов и отсрочек |
| L09-09 | PARTIAL | PASS | `5 и `9, типы и исходы |
| L09-10 | PARTIAL | PASS | `5.11, `10, T-J07 |
| L09-11 | PARTIAL | PASS | `6.1, T-J03, T-F05/06 |
| L09-12 | PARTIAL | PASS | `8, 3,87/4 и 1,73–1,96/8, T-J06/08/09 |
| L09-13 | PARTIAL | PASS | `9, T-D03/05, T-E08, T-F01–08 |
| L09-14 | PARTIAL | PASS | `5.15 и `7, T-J10/11 |
| L09-15 | PARTIAL | PASS | Валидация `3, T-E03 |
| L09-16 | PARTIAL | PASS | Валидация `4, новый допуск OBD |
| L09-17 | PASS | PASS | Валидация `5.1, границы отказов |
| L09-18 | PARTIAL | PASS | Валидация `5, счётчики и отрицательные проверки |
| L09-19 | PASS | PASS | Валидация `6, этапы 10–14 и QA-03 |
| L09-20 | PARTIAL | PASS | Валидация `7, F01–17, команда ниже |

## Воспроизводимая проверка

Итоговый запуск из текста отчёта прошёл с exit 0. Проверены 5 файлов, 248 локальных ссылок, 105 диапазонов строк, 29 JSON-блоков, уникальность 64 сценариев, 8 действующих инструментов и 15 проектируемых. Сверены матрицы L09-01–20 и F01–17. Проверка структуры сценариев не является результатом тестов будущей реализации.

| Файл после исправлений | SHA-256 |
|---|---|
| [Контракт](docs/specs/live-mcp.md) | `af3daa1002838df98368f926327b8656e4eea627c55d8dcdffe58d4a967e2479` |
| [Валидация](docs/architecture/live-mcp-validation.md) | `a358c42c564ebad6412d88e6d2123b660bfebde961ccbdc466afcc4b849b914c` |
| [Аудит](docs/architecture/live-mcp-audit.md) | `810bb42aed3db72df4cc28e51bd53713115570c9bbd0e1333983ee66d6d6f5b7` |
| [ADR](docs/decisions/0004-live-mcp.md) | `828f3c88bac45795ee52927c60dd7b425398e8384b25d14365b7e658d4104a62` |
| [Отчёт сдачи с дополнением](SPRINT-09-LIVE-MCP-REPORT.md) | `0e7284ceb07aa6db671ee8bf0d1811e7bd0dd4f5b10c9ed823b76122977570cf` |

Запуск из корня проекта в PowerShell. Первый запуск интерпретатора в ограниченном окружении вернул 1 из-за недоступного базового Python. После разрешения запуска установленного интерпретатора проверка выполнена локально. Полный блок включает дополнительные проверки действующих моделей. Регулярные выражения проверяют локальные цели и диапазоны строк. Смысл ссылок, сценарии и выводы анализировались вручную. Формальной валидации будущего Live по исполняемой схеме пока нет.

```powershell
@'
from pathlib import Path
import re, json, hashlib, math
from datetime import datetime
root=Path.cwd()
files=[Path(x) for x in ('docs/specs/live-mcp.md','docs/architecture/live-mcp-validation.md','docs/architecture/live-mcp-audit.md','docs/decisions/0004-live-mcp.md','SPRINT-09-LIVE-MCP-REPORT.md')]
texts=[f.read_text(encoding="utf-8") for f in files]
def unique(pairs):
    d=dict(pairs)
    assert len(d)==len(pairs)
    return d
def reject(x): raise ValueError(x)
def walk(x):
    if isinstance(x,list):
        for v in x: walk(v)
    if not isinstance(x,dict): return
    for k,v in x.items():
        if k in ('operation_id','target_operation_id'): assert re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{15,63}',v)
        if k in ('sequence','revision','expected_revision','latency_ns','age_ns','request_index','committed_revision') and v is not None: assert isinstance(v,str) and v.isdecimal()
        if k.endswith('_utc') and v: assert v.endswith('Z') and datetime.fromisoformat(v)
        walk(v)
    if 'latency_ns' in x and x['latency_ns'] is not None:
        assert int(x['end_monotonic_ns'])-int(x['start_monotonic_ns'])==int(x['latency_ns'])
        assert round((datetime.fromisoformat(x['finished_utc'])-datetime.fromisoformat(x['started_utc'])).total_seconds()*1e9)==int(x['latency_ns'])
    if 'snapshot_id' in x:
        assert x['requested']==[i['parameter_id'] for i in x['items']]
        assert x['remaining']==[i['parameter_id'] for i in x['items'] if i['status']=='not_attempted']
    if x.get('admission_status')=='conditional' and 'requirements' in x:
        assert 'conditional_conversion' in x['requirements'] and 'conversion_verified' not in x['requirements']
    if x.get('parameter_id') in ('p48','p49') and x.get('value'):
        assert float(x['value']['value']).is_integer()
    if 'tools' in x:
        assert len(set(x['tools']))==len(x['tools'])==15
        assert set(x['tools'])==set(re.findall(r'^\| `(\w+)` \| `(?:read|control|configure|snapshot)`[^|]*\|',texts[0].split('Сводный список Live-инструментов:')[1].split('### 5.2')[0],re.M))
    if 'as_of_monotonic_ns' in x and 'start_ns' in x:
        for i in x['items']:
            assert math.isclose(i['attempt_hz'],int(i['attempts'])*1e9/(int(x['end_ns'])-int(x['start_ns'])))
            assert int(i['successes'])+sum(int(z['count']) for z in i['failures'])==int(i['attempts'])
links=anchors=blocks=0
for f,t in zip(files,texts):
    assert not t.startswith('\ufeff') and t.endswith('\n') and not re.search(r'[ \t]+$',t,re.M),f
    assert not re.search(r'(?i)AppData\\LocalLow|C:\\Users\\|QA0[12]-[a-f0-9]{32}',t)
    for path,frag in re.findall(r'\]\(([^)#]*)(?:#([^)]*))?\)',t):
        if '://' in path: continue
        p=(f.parent/path if path else f).resolve()
        assert p.is_relative_to(root) and p.is_file(),(f,path)
        links+=1
        if frag:
            m=re.fullmatch(r'L(\d+)(?:-L?(\d+))?',frag)
            assert m and 1<=int(m[1])<=int(m[2] or m[1])<=len(p.read_text(encoding='utf-8').splitlines()),(path,frag)
            anchors+=1
    for raw in re.findall(r'^```json\n(.*?)^```',t,re.M|re.S):
        blocks+=1
        walk(json.loads(raw,object_pairs_hook=unique,parse_constant=reject))
    print(f,hashlib.sha256(f.read_bytes()).hexdigest())
assert re.findall(r'^\| (L09-\d\d) \|',texts[4],re.M)==[f'L09-{i:02}' for i in range(1,21)]
assert re.findall(r'^\| (F\d\d) \|',texts[1],re.M)==[f'F{i:02}' for i in range(1,18)]
cases=re.findall(r'^\| (T-[A-Z]\d\d) \|',texts[1],re.M)
assert len(cases)==len(set(cases)) and all(f'T-J{i:02}' in cases for i in range(1,13))
print(links,anchors,blocks,len(cases))
from subaru_mcp.mcp.models import TOOLS, Configure, Start
assert set(Configure.model_fields)=={'session_id','expected_revision','overrides'}
assert set(Start.model_fields)=={'profile_id'}
rights=dict(re.findall(r'^\| `(\w+)` \| `(read|control|configure)` \|',texts[2],re.M))
assert len(TOOLS)==8 and rights=={k:v[0] for k,v in TOOLS.items()}
assert len(re.findall(r'^\| D-\d\d \|',texts[3],re.M))==10
assert len(re.findall(r'^```json$', '\n'.join(texts),re.M))==blocks
for t in texts[:4]:
    assert 'SPRINT-09-LIVE-MCP-REPORT.md' not in t
for t in texts:
    widths=[]
    for row in t.splitlines():
        if row.startswith('|') and row.endswith('|'):
            widths.append(len(re.findall(r'(?<!\\)\|',row)))
            assert widths[-1]==widths[0], row[:70]
        else: widths=[]
print("PASS")
'@ | & .\.venv\Scripts\python.exe -B -X utf8 -
```

`git diff --check` и `git diff --stat` дали exit 0. Новые файлы вне индекса проверяются отдельно приведённым блоком. Программный Gate не запускался. Никаких соединений с автомобилем или MCP.
