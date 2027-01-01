# QA-03C · лист прогона: команды по шагам

Приложение к [`QA-03C-CHECKLIST.md`](QA-03C-CHECKLIST.md). Здесь только то, что
набирается руками, в порядке выполнения, с ожидаемым результатом после каждого
шага. Смысл проверок — в чек-листе, здесь — как именно это запускается.

**Не запускать без отдельного решения владельца.** Коммит здесь намеренно не
назван: лист правился трижды (после самопроверки, после первого круга ревью и
после переигранного прогона), и любой SHA устарел бы в момент добавления.
Каждая команда ниже выполнена на симуляторе через настоящую точку входа, кроме
двух случаев: шагов, которым нужен автомобиль, и шага 0b — его на 3.11 запустить
нельзя (§1), поэтому он идёт по интеграционным тестам и по вашему окружению
3.12+, а не по песочнице. Сверка 01.01.2027: 0a, A и B — `rc=0`, 10 из 10;
`p148` и `p93` — `parameter_outside_catalog` без обмена; блок без бита —
`parameter_not_supported` с двумя адресами в отчёте и `samples: null`.
Перед выездом сверьтесь с `git log` ветки `arena/29aa9d70-subaru-mcp` и с
[самопроверкой](SPRINT-13-PHASE-1-SELF-CHECK.md).

## 0. Подготовка (один раз за прогон)

```powershell
cd <корень проекта>
$p  = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$ev = Join-Path (Get-Location) 'qa-evidence'   # ровно этот каталог, без подпапок
New-Item -ItemType Directory -Force -Path $ev | Out-Null
$IP = '192.168.0.10'; $PORT = '35000'   # из протоколов QA-03A/QA-03B
```

**Почему без подпапок.** `subaru_mcp.hardware` и `subaru_mcp.hardware_qa03b` принимают
`--output` внутри репозитория **только** если его родитель — ровно
`<корень>\qa-evidence`. Подкаталог (`qa-evidence\qa03c\…`) отвергается как
`Invalid local configuration.` с `rc=2` **до** обмена, а `subaru_mcp.probe` такой
строгости не имеет — поэтому `probe` в подпапку пишет, а `ssm-id` и фазы A/B/C потом
отказывают. Прогоны различаются именами файлов (`qa03c-*`), а не папками; отчёты
прежних прогонов лежат рядом и не перезаписываются.

`$IP` — не догадка: `192.168.0.10`, TCP `35000` — это адаптер ELM327 Wi-Fi v1.5
из [QA-03A-RESULTS](QA-03A-RESULTS.md) и [QA-03B-RESULTS](QA-03B-RESULTS.md), тот
же, на котором сняты прежние прогоны. Сверить с настройками адаптера (у него может
быть свой адрес) и **проверить связь до `probe`**:

```powershell
Test-NetConnection -ComputerName $IP -Port $PORT | Select-Object TcpTestSucceeded
Find-NetRoute -RemoteIPAddress $IP | Select-Object -First 1 InterfaceAlias
```

Ожидается `TcpTestSucceeded: True` и `InterfaceAlias` = Wi-Fi, а не виртуальный
адаптер. Если `False` — ноутбук не в сети адаптера либо адрес другой; `probe` в
этом случае не «попробует ещё раз», а запишет отчёт об отказе.

**`probe` пишет отчёт и при отказе соединения.** Поэтому «Report already exists»
означает не «файл занят», а «этот шаг уже запускался». Удалять отчёт нельзя —
повторный шаг берёт **новое имя** (`qa03c-B-2.json`), а старый остаётся как
свидетельство: по нему видно, чем закончилась предыдущая попытка.

## 0a. Предполётная проверка (до того, как тянуться к машине)

Владелец подтвердил 01.01.2027: на ноутбуке 3.12.12 или 3.13.2 — ограничения из §1
по Python не действуют. Проверять это надо на машине, а не по памяти, и **сначала
проверить, что открыто правильное дерево**: на `master` нет
`tests/unit/test_qa03b_catalog.py` (файл добавлен в этой ветке), а `pytest` на
отсутствующем пути не «пропускает файл», а прекращает весь прогон с
`ERROR: file or directory not found` — то есть проверка молча не состоялась.

```powershell
git -C . rev-parse --abbrev-ref HEAD          # ожидается arena/29aa9d70-subaru-mcp
git -C . log --oneline -1                     # не старше 8ec959d (коммит с этой проверкой)
& $p -VV                                      # ожидается 3.12.12 или 3.13.2
& $p -c "from pathlib import Path; Path('.').is_junction(); print('is_junction ok')"

$files = @(
  'tests/unit/test_qa03b_catalog.py',
  'tests/unit/test_catalog10_policy.py',
  'tests/unit/test_catalog10_contracts.py',
  'tests/unit/test_romraider_mapping.py',
  'tests/integration/test_qa03b_cli_simulator.py',
  'tests/integration/test_qa03b_product_path.py'
)
$missing = $files | Where-Object { -not (Test-Path $_) }
if ($missing) { $missing | ForEach-Object { Write-Host "НЕТ: $_" -ForegroundColor Red } }
if (-not $missing) { & $p -m pytest -q @files }

Write-Host ("qa-evidence: файлов " + (Get-ChildItem $ev | Measure-Object).Count)
```

Ожидается:

| Проверка | Ожидание | Если не так |
|---|---|---|
| ветка | `arena/29aa9d70-subaru-mcp` | `master` — это не то дерево: `git fetch origin`, затем `git switch arena/29aa9d70-subaru-mcp`, и повторить |
| версия | `Python 3.12.12` или `3.13.2` | 3.11 → шаг 0b не пойдёт (§1), менять окружение, а не адаптер |
| `is_junction ok` | напечатано | `AttributeError` — это 3.11 |
| список файлов | ничего красного | красная строка = не то дерево или не тот коммит |
| `pytest` | **174 passed** (проверено на 3.11.2; на 3.12/3.13 число то же) | любое падение — стоп: дерево не сходится с этой инструкцией |
| `qa-evidence\` | файлы `qa03c-*` перечислены, **подпапок нет** | подпапка = лист от прежней редакции: отчёты лежат прямо в `qa-evidence`, различаются именами |

Две ловушки, на которых проверка уже спотыкалась 01.01.2027:

- **`else` на отдельной строке** в интерактивной консоли не работает: PowerShell
  читает `}` как конец команды и отвечает `Имя "else" не распознано`. Поэтому в
  блоке выше два независимых `if`, а не `if/else`. Каждая строка самодостаточна —
  вставляйте по одной.
- **`switch` не пускает из-за незакоммиченных правок.** Если `git switch` пишет
  «Your local changes would be overwritten», прятать правки, а не удалять:

  ```powershell
  git -C . stash push -u -m "master leftovers before QA-03C"
  git -C . switch arena/29aa9d70-subaru-mcp
  git -C . status -sb
  ```

  После проверки ветки тайник можно выбросить (`git stash drop`) — всё, что в нём
  лежит, уже есть в ветке. Если `stash` почему-то откажется: `git -C . commit -m
  "wip: local master leftovers"`, потом `switch`; коммит потом снимается
  `git -C . reset --soft HEAD~1`. Удалять рабочие файлы нельзя ни в одном из
  вариантов.

Три правила, из-за которых команды отвергаются **до** любого обмена:

- `--output` — **абсолютный** путь (`Join-Path $ev ...`), иначе `exit 2`
  («Output path must be absolute»);
- файла по этому пути **ещё не должно быть**: существующий отчёт не
  перезаписывается, команда отвечает `exit 2`;
- повторный шаг = новое имя файла (`...-2.json`), а не тот же путь. Это правило
  действует и для **неудачных** отчётов: `probe` пишет файл и при отказе
  соединения (`status: "error"`, `ecu_protocol: null`, `steps: []`), поэтому
  `Report already exists` означает «шаг уже запускался», а не «файл занят».
  Старый отчёт не удаляется: он показывает, чем закончилась прошлая попытка.

## 1. Шаг 0a · идентичность и биты capability (обменов группой нет)

```powershell
& $p -m subaru_mcp.probe --host $IP --port $PORT --timeout 5 `
  --detect-protocol --protocol-timeout 30 `
  --output (Join-Path $ev 'qa03c-B.json')

& $p -m subaru_mcp.hardware ssm-id --host $IP --port $PORT `
  --probe-report (Join-Path $ev 'qa03c-B.json') `
  --confirm-read --confirm-ssm can --timeout 5 `
  --output (Join-Path $ev 'qa03c-identity.json')
```

Перед повторным запуском (или если `qa03c-B.json` уже существует) — прочитать, что
в нём, не удаляя:

```powershell
Get-Content (Join-Path $ev 'qa03c-B.json') -Raw | ConvertFrom-Json |
  Select-Object status, ecu_protocol, host, port
```

`status: "error"` и `ecu_protocol: null` — это отказ соединения: адрес или порт
неверны либо ноутбук не в сети адаптера. Тогда следующий запуск пишет
`qa03c-B-2.json`, и `ssm-id` получает `--probe-report` уже с этим именем.

Ожидается: оба `exit 0`; идентичность 105 байт, `sha256[:16]` совпадает с
прежними прогонами QA-03B.

`qa03c-identity.json` содержит **сырые `ssm_id` и `rom_id`**: файл остаётся в
`qa-evidence\` и **целиком не пересылается** — наружу идут только `sha256[:16]`,
число байт и hex-блок `capabilities`.

**Python под шаги разные.** 0a (`subaru_mcp.probe`) работает и на 3.11 — проверено
01.01.2027: `rc=0`, `ecu_protocol` заполняется. 0b (`subaru_mcp.hardware ssm-id`)
требует 3.12+: `hardware/config.py` зовёт `Path.is_junction`, и на 3.11 команда
печатает только `Hardware QA failed.` с `rc=1` — то есть выглядит как отказ моста.
Шаги A/B/C (`subaru_mcp.hardware_qa03b`) работают и на 3.11: `rc=0`, 10 из 10.
Целевые окружения — 3.13.2 и 3.12.12: на них проходят все шаги.

Биты берутся из `ssm.capabilities` (hex) в `qa03c-identity.json`:

| Параметр | Байт | Проверка | Ожидание |
|---|---|---|---|
| `p8` Engine Speed | `8` = первые две hex-цифры | `0x01` | бит выставлен |
| `p12` Mass Airflow | `9` = третьи-четвёртые hex-цифры | `0x10` | бит выставлен |

Если `probe` не определил протокол (`ecu_protocol: null` в B.json), `ssm-id` не
запустится — это тот же отказ, что и на симуляторе; тогда шаг 0b всё равно
покажет ответ блока по существу.

## 2. Шаг 0b · врата: один параметр, одно чтение

Это проверка того самого правила, которое мы поставляем: без бита — без чтения.
Команда либо откажет **до группового запроса**, либо прочитает один раз. Отказ не
означает «тишины на проводе»: до проверки бита читается идентичность, и в эфир
уходят девять команд — `ATE0/ATL0/ATS0`, `ATSP6/ATCAF1/ATH0/ATSH7E0/ATCRA7E8`, `AA`.
Не отправляется именно запрос группы `0xA8`.

```powershell
& $p -m subaru_mcp.hardware_qa03b --host $IP --port $PORT `
  --parameter p8 --repeat 1 --accept-group-read `
  --output (Join-Path $ev 'qa03c-gate.json')
```

| Исход | Что это значит | Что делать |
|---|---|---|
| `exit 0`, `статус: ok`, `период 300 мс` | бит `8:0` выставлен, значение прочитано | переходить к шагу A с **новым** именем файла |
| `exit 1`, `код ошибки: parameter_not_supported` | бит снят; в отчёте `addresses` есть, `parameters` есть, `samples: null` — групповой запрос не отправлялся (сверено на симуляторе) | остановиться. Замена параметра — решение владельца и только из [`SPRINT-13-MULTIBYTE-CANDIDATES.md`](SPRINT-13-MULTIBYTE-CANDIDATES.md), до прогона |
| `exit 1`, `identity_unavailable` | блок не ответил на инициализацию | остановиться, разобраться с мостом; повторов нет |
| `exit 1`, `parameter_outside_catalog` | идентификатор не из утверждённого набора; в отчёте `addresses: null` и `parameters: null` | не повторять: это не отказ железа (так отвечают, например, `p148` и любой параметр блока АКПП) |

## 3. Шаг A · один широкий параметр, 10 чтений

Период 300 мс (D-20: два проводных адреса).

```powershell
& $p -m subaru_mcp.hardware_qa03b --host $IP --port $PORT `
  --parameter p8 --repeat 10 --accept-group-read --timings `
  --output (Join-Path $ev 'qa03c-wide-1.json')
```

Ожидается:

```
параметр p8: адрес 0x00000E, ширина 2 байт
адреса обмена: 0x00000E, 0x00000F
период между чтениями: 300 мс
успешных чтений: 10 из 10, всего 0 отказов
период 300 мс: соблюдён, превышений 0
статус: ok
```

В строках чтений печатается **сырое** собранное значение, без конверсии:
`значения p8=48000` — это `0xBB80`, то есть 12000 rpm после деления на 4.

## 4. Шаг B · два широких параметра, 10 чтений

Период 450 мс (D-21: четыре проводных адреса).

```powershell
& $p -m subaru_mcp.hardware_qa03b --host $IP --port $PORT `
  --parameter p8 --parameter p12 --repeat 10 --accept-group-read --timings `
  --output (Join-Path $ev 'qa03c-wide-2.json')
```

Ожидается:

```
параметр p8: адрес 0x00000E, ширина 2 байт
параметр p12: адрес 0x000013, ширина 2 байт
адреса обмена: 0x00000E, 0x00000F, 0x000013, 0x000014
период между чтениями: 450 мс
успешных чтений: 10 из 10, всего 0 отказов
период 450 мс: соблюдён, превышений 0
статус: ok
```

Сырые пары: `значения p8=48000, p12=31800` — это `0xBB80` и `0x7C38`.

## 5. Шаг C · двигатель работает (правдоподобие и порядок байт)

Три шага, ровно как в чек-листе §5:

1. Двигатель выключен, зажигание включено — это уже записанный шаг A.
2. Запустить двигатель, дать выйти на холостые, записать 10 чтений **новым** файлом
   (`qa03c-idle.json`).
3. Заглушить двигатель.

```powershell
& $p -m subaru_mcp.hardware_qa03b --host $IP --port $PORT `
  --parameter p8 --parameter p12 --repeat 10 --accept-group-read --timings `
  --output (Join-Path $ev 'qa03c-idle.json')
```

Арифметика проверяется на бумаге, не в коде: отчёт несёт **сырую пару**
(`samples[].assembled[].value`, старший байт первым), значит

```
обороты, rpm  = значение p8  / 4
расход,  g/s  = значение p12 / 100
```

Пример на холостых: `p8=3000` → 750 rpm, `p12=318` → 3,18 g/s (в отчёте — сырые
`3000` и `318`, деление на бумаге). Ничего не подгонять: если на холостых выходит
неправдоподобно, это результат прогона.

## 6. Стоп-правила (коротко)

Остановиться и не повторять: `flow_control_wait`, `no_flow_control`, `no_answer`,
`flow_control_overflow`, `group_not_permitted`, `group_size_invalid`,
`period нарушен`, `stopped_after_failed_restore`, `parameter_outside_catalog`,
`parameter_not_supported`, `policy_unavailable`. Адреса, период и размер группы на
ходу не меняются; автоповторов нет.

## 7. Что прислать назад

Из каждого отчёта — только эти поля (без VIN, ROM ID, SSM ID и сырых байтов
идентичности):

- `status`, `error_code`, `period_ms`, `addresses`;
- `identity.sha256_16`, `identity.received_bytes`, `identity.complete`;
- `summary`: `ok`, `count`, `failed`, `min_ms`, `median_ms`, `max_ms`, `overruns`;
- по одному `samples[].assembled` из первого и последнего чтения (значения и
  `byte_length`);
- `summary.period_respected` (должно быть `true`) и `parameters[].capability`
  (`byte_index`, `bit`) — по ним видно, что читался именно тот бит;
- коды возврата каждой команды.

Сами JSON лежат прямо в `qa-evidence\` и в Git не попадают —
`.gitignore` закрывает `qa-evidence/` целиком, репозиторий публичный.

## 8. Где смотреть в отчёте (сверено на симуляторе 01.01.2027)

| Что проверяем | Где именно | Значение на симуляторе |
|---|---|---|
| ширина параметра | `parameters[].byte_length` | `2` у `p8` и `p12` |
| проводные адреса | `addresses` (верхний уровень, по возрастанию) | `0x00000E, 0x00000F` в фазе A; четыре в фазе B |
| сырые байты чтения | `samples[].values` | `0xBB, 0x80` (старший первым) |
| собранное значение | `samples[].assembled[].value` + `quality` | `48000` (`good`), `p12=31800` |
| период и превышения | `summary.period_ms`, `summary.overruns`, `summary.period_respected` | `300`/`450`, `0`, `true` |
| бит, по которому прочитано | `parameters[].capability` | `8:0` у `p8`, `9:4` у `p12` |
| идентичность без сырых байт | `identity.sha256_16`, `identity.received_bytes`, `identity.complete` | `7de1382bb215f154`, `11`, `true` |

Число кадров в `samples[].outcomes` — подсказка, а не критерий: на симуляторе в
фазе A это один кадр (`flow_control → answered`), в фазе B — два
(`flow_control → silence → answered`). На машине число кадров может отличаться;
критерий приёмки — `status: ok`, `byte_length = 2`, правильный порядок байт и
период.
