# QA-03C · лист прогона: команды по шагам

Приложение к [`QA-03C-CHECKLIST.md`](QA-03C-CHECKLIST.md). Здесь только то, что
набирается руками, в порядке выполнения, с ожидаемым результатом после каждого
шага. Смысл проверок — в чек-листе, здесь — как именно это запускается.

**Не запускать без отдельного решения владельца.** Составлен по ветке
`arena/29aa9d70-subaru-mcp`, коммит `378fcfd`; каждая команда ниже выполнена на
симуляторе через настоящую точку входа, кроме шагов, которым нужен автомобиль.
Дефекты команд, найденные этой проверкой, — в
[самопроверке исполнителя](SPRINT-13-PHASE-1-SELF-CHECK.md); независимое ревью на
момент составления листа ещё не проводилось. Если вершина ветки ушла дальше —
сверьтесь с заданием и самопроверкой, а не с этим листом.

## 0. Подготовка (один раз за прогон)

```powershell
cd <корень проекта>
$p  = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$ev = Join-Path (Get-Location) 'qa-evidence'
New-Item -ItemType Directory -Force -Path $ev | Out-Null
$IP = '<IP моста>'; $PORT = '35000'
```

Три правила, из-за которых команды отвергаются **до** любого обмена:

- `--output` — **абсолютный** путь (`Join-Path $ev ...`), иначе `exit 2`
  («Output path must be absolute»);
- файла по этому пути **ещё не должно быть**: существующий отчёт не
  перезаписывается, команда отвечает `exit 2`;
- повторный шаг = новое имя файла (`...-2.json`), а не тот же путь.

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

Ожидается: оба `exit 0`; идентичность 105 байт, `sha256[:16]` совпадает с
прежними прогонами QA-03B.

`qa03c-identity.json` содержит **сырые `ssm_id` и `rom_id`**: файл остаётся в
`qa-evidence\` и никуда не пересылается — наружу идут только `sha256[:16]`, число
байт и hex-блок `capabilities`. Шаг 0a требует Python 3.12+ (`Path.is_junction`).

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
| `exit 1`, `код ошибки: parameter_not_supported` | бит снят; в отчёте `addresses` есть, `samples: null` — групповой запрос не отправлялся | остановиться. Замена параметра — решение владельца и только из [`SPRINT-13-MULTIBYTE-CANDIDATES.md`](SPRINT-13-MULTIBYTE-CANDIDATES.md), до прогона |
| `exit 1`, `identity_unavailable` | блок не ответил на инициализацию | остановиться, разобраться с мостом; повторов нет |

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

Пример из симулятора: `p8=12000` → 3000 rpm, `p12=318` → 3,18 g/s. Ничего не
подгонять: если на холостых выходит неправдоподобно, это результат прогона.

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
- коды возврата каждой команды.

Сами JSON лежат в `qa-evidence\` и в Git не попадают — репозиторий публичный.
