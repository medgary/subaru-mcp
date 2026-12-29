# Hardware QA-01 · Чек-лист и команды PowerShell

**[Первый цикл завершён](HARDWARE-QA-01-RESULTS.md).** Программная приёмка CLI завершена. Выполнять только после отдельного решения владельца о выезде и объёме. [План и критерии PASS](HARDWARE-QA-01-PLAN.md) · [Копия отчёта](HARDWARE-QA-01-REPORT.md) · [Спецификация CLI](docs/specs/hardware-cli.md)

Один заход, одно окно PowerShell, один оператор. Копировать **по одному блоку целиком**, проверять результат и заполнять локальный отчёт перед следующим шагом. Ввод слова подтверждения фиксирует решение оператора, согласие владельца получить заранее. При отказе, ошибке, сомнении или нехватке времени сразу перейти к HW-END. Не перезапускать блоки для обхода остановки.

**Стоп при любом исходе вне плана.** Потеря приглашения ELM, неоднозначный ответ, разрыв связи, изменение питания или состояния машины, предупреждение о неисправности, мигающий Check Engine либо просьба владельца означают конец захода. При необходимости прерывания нажать Ctrl+C один раз и дождаться выхода. Не отправлять пустых команд, сбросов или повторов. Не запускать двигатель, нагрузку, дорожные тесты, запись в ЭБУ, очистку DTC, исполнительные команды или произвольные пакеты.

## 1. HW-00 · Подготовка без подключения

- [ ] Согласовать машину, оператора, время, первичную проверку адаптера и границы доступа. Записать модель, год, рынок, двигатель и источник сведений, маркировку адаптера. VIN не нужен.
- [ ] Машина на стоянке, стояночный тормоз включён, двигатель выключен. Проверить порядок подключения по документации машины и адаптера. Ноутбук заряжен, инструкции доступны офлайн. Закрыть остальные клиенты, включая телефон.
- [ ] Подтвердить Wi-Fi, IPv4 и порт именно этого TCP-адаптера. Шлюз сам по себе адрес не подтверждает. Без сканирования, подбора и дополнительной TCP-пробы.
- [ ] Проверить, что каталог AppData\LocalLow текущего пользователя расположен на локальном NTFS вне репозиториев и синхронизируемых папок, допускает жёсткие ссылки. Исключить UNC, сетевые диски, символьные ссылки и junction во всём пути. Использовать только новые абсолютные пути.

В новом окне проверить сборку, версию Python, путь импортируемого пакета и справку. Сверить с [принятой версией](ROADMAP.md#L15) и исходниками в `src\subaru_mcp`. При неожиданных отличиях остановиться до выяснения.

```powershell
Set-Location -LiteralPath (Join-Path $env:USERPROFILE 'PycharmProjects\subaru-mcp') -ErrorAction Stop
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
git rev-parse HEAD
git status --short --branch --untracked-files=no
& $python -V
& $python -c "import subaru_mcp.hardware, subaru_mcp.probe; print(subaru_mcp.hardware.__file__, subaru_mcp.probe.__file__)"
if ($LASTEXITCODE -ne 0) { throw 'Проверить установку проекта' }
& $python -m subaru_mcp.probe --help
if ($LASTEXITCODE -ne 0) { throw 'Проверить probe' }
& $python -m subaru_mcp.hardware --help
if ($LASTEXITCODE -ne 0) { throw 'Проверить hardware' }
```

Создать новую папку и ввести подтверждённые параметры. Для полевого маршрута подходят частные адреса 10/8, 172.16–31 и 192.168/16. Адрес 127.0.0.1 относится к локальному симулятору.

```powershell
$qa = @{ Next = 'STOP' }
& {
    $qa.IP = Read-Host 'IPv4 адаптера'
    $qa.Port = Read-Host 'TCP-порт'
    $ipValue = $null
    if ($qa.IP -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or
        ![Net.IPAddress]::TryParse($qa.IP,[ref]$ipValue) -or
        $ipValue.ToString() -cne $qa.IP -or
        $qa.Port -notmatch '^[1-9][0-9]{0,4}$' -or [int]$qa.Port -gt 65535) {
        throw 'Остановиться и проверить параметры адаптера'
    }
    $qa.Dir = Join-Path $env:USERPROFILE ('AppData\LocalLow\SubaruQA\QA01-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $qa.Dir | Out-Null
    Copy-Item -LiteralPath '.\HARDWARE-QA-01-REPORT.md' -Destination (Join-Path $qa.Dir 'report.md')
    $qa.B = Join-Path $qa.Dir 'B.json'
    $qa.Dir
    $qa.Next = 'A'
}
```

Загрузить в это же окно вспомогательные функции. Они проверяют порядок и читают локальные результаты. После начала операции следующий шаг заблокирован до успешной проверки блока. Содержимое JSON дополнительно проверяет оператор.

```powershell
function Start-SubaruQaStep($step, $confirmation) {
    $expected = $qa.Next
    $qa.Next = 'STOP'
    if ($expected -cne $step) { throw 'Нарушен порядок. HW-END' }
    $qa.File = Join-Path $qa.Dir "$step.json"
    if (Test-Path -LiteralPath $qa.File) { throw 'Файл уже существует. HW-END' }
    if ($step -in 'inventory','snapshot','ssm-id') {
        if ((Get-FileHash -LiteralPath $qa.B -Algorithm SHA256).Hash -cne $qa.HashB) {
            throw 'B изменён. HW-END'
        }
    }
    if ((Read-Host "Только при согласии владельца введите $confirmation") -cne $confirmation) {
        throw 'Нет подтверждения. HW-END'
    }
    Write-Host "$step UTC start $([datetime]::UtcNow.ToString('o'))"
}
function Read-SubaruQaResult($step, $exitCode) {
    Write-Host "$step UTC end $([datetime]::UtcNow.ToString('o')) exit $exitCode"
    if (!(Test-Path -LiteralPath $qa.File -PathType Leaf)) { throw 'Нет JSON. HW-END' }
    $r = Get-Content -LiteralPath $qa.File -Raw -Encoding UTF8 | ConvertFrom-Json
    $r | Format-List status,last_phase,error_code,cleanup_error,error | Out-Host
    if ($exitCode -ne 0 -or $r.status -cne 'ok') { throw 'Сохранить результат. HW-END' }
    if ($step -in 'A','B') {
        $r.steps | Format-Table command,response,elapsed_ms | Out-Host
        if ($r.host -cne $qa.IP -or $r.port -ne [int]$qa.Port -or
            ($r.steps.command -join ',') -cne 'ATI,ATE0,ATL0,ATS0' -or
            !$r.adapter -or ($r.steps[0].response -join "`n") -cne $r.adapter -or
            @($r.steps[1..3] | Where-Object { ($_.response -join ',') -cne 'OK' }).Count -or
            (($step -eq 'A') -ne ($null -eq $r.ecu_protocol))) { throw 'Ошибка probe. HW-END' }
    } else {
        if ($r.schema_version -cne 'hardware-qa/1' -or $r.operation -cne $step -or
            $r.last_phase -cne 'complete' -or $null -ne $r.error_code -or
            $null -ne $r.cleanup_error) { throw 'Ошибка отчёта. HW-END' }
        $r.protocol | Format-List | Out-Host
        if ($step -ne 'ssm-id') {
            $r.obd.pages | Format-Table | Out-Host
            $r.obd.continuation | Format-List | Out-Host
            $r.obd.candidates | Format-Table pid,support,reason_code,read_status,value,unit,elapsed_ms | Out-Host
        }
    }
    return $r
}
```

- [ ] Заполнять только `report.md` в выведенной папке. Для каждой операции записывать UTC начала и конца, exit, файл, предупреждения и решение. Если процесс прерван и кода нет, отметить это явно.
- [ ] По инструкции производителя подключить адаптер, проверить питание и подключить ноутбук к подтверждённой Wi-Fi сети. Отсутствие интернета само по себе не означает отказ локальной связи.

## 2. HW-01 и HW-02 · Один запуск A для адаптера

Только после допуска к адаптеру. Команда меняет настройки интерфейса ELM. Определение протокола выключено.

```powershell
& {
    Start-SubaruQaStep A ADAPTER
    & $python -m subaru_mcp.probe --host $qa.IP --port $qa.Port --timeout 5 --output $qa.File
    $qa.AResult = Read-SubaruQaResult A $LASTEXITCODE
    $qa.Next = 'B'
}
```

- [ ] HW-01 — сверить сеть и адрес. Ответ ATI по этому TCP-соединению подтверждает доступность даже при последующей ошибке настройки. Отдельно записать результат HW-02.
- [ ] HW-02 — в `A.json` проверить exit 0 по консоли, `status=ok`, осмысленный ATI, затем по одному OK для ATE0, ATL0 и ATS0, четыре неотрицательных `elapsed_ms` и `ecu_protocol=null`. Версия чипа по ATI не доказана.
- [ ] **Пауза перед ЭБУ.** Показать A владельцу. Без отдельного согласия на HW-03 перейти к HW-END.

## 3. HW-03 · Определение OBD-II и сохранение B

Подтвердить прежнюю машину, адаптер и адрес. Включить зажигание по инструкции машины, двигатель оставить выключенным. B повторяет A, затем выполняет ATSP0, 0100, ATDP, ATDPN. Автовыбор меняет настройку ELM. На всю фазу определения выделено 30 секунд.

```powershell
& {
    Start-SubaruQaStep B OBD
    & $python -m subaru_mcp.probe --host $qa.IP --port $qa.Port --timeout 5 --detect-protocol --protocol-timeout 30 --output $qa.B
    $b = Read-SubaruQaResult B $LASTEXITCODE
    if ($b.adapter -cne $qa.AResult.adapter) { throw 'Изменился ATI. HW-END' }
    $qa.Protocol = $b.ecu_protocol
    $qa.Protocol | Format-List
    $qa.HashB = (Get-FileHash -LiteralPath $qa.B -Algorithm SHA256).Hash
    $qa.Next = 'choice'
}
```

- [ ] Повторить проверки A для инициализации B. Сверить `name`, `code`, `automatic` и `family` вручную. Код — один знак, 3–5 соответствуют K-Line, 6–9 CAN, 1, 2, A–C Other. Автовыбор отражает boolean `automatic`. Например, ответ A6 даёт код 6 и true. При противоречии имени и семейства остановиться.
- [ ] B не содержит времени привязки к машине, масок и числа ответивших ЭБУ. Сохранить исходный UTF-8 JSON без пересохранения или исправлений. Только B этого непрерывного захода допустим для следующих операций. При утрате непрерывности перейти к HW-END.

## 4. HW-04 · Выбор маршрута и инвентаризация

**Базовый заход можно закончить здесь через HW-END.** Для продолжения владелец отдельно подтверждает условия, оператора и объём HW-04–06. Каждый запуск hardware открывает одно соединение, сверяет ATI с B и закрывает соединение. Таймаут I/O — 5 с, общий сетевой бюджет с закрытием — 60 с. Очистка и публикация могут задержать выход процесса. Не запускать вторую копию.

Выбрать `inventory` для отдельных масок либо `snapshot` для согласованного совместного HW-04–05. Блок выбора не открывает TCP.

```powershell
& {
    if ($qa.Next -cne 'choice') { throw 'Нет успешного B. HW-END' }
    $qa.Next = 'STOP'
    $mode = Read-Host 'После проверки B и согласования введите inventory или snapshot'
    if ($mode -cnotin 'inventory','snapshot') { throw 'HW-END' }
    $qa.Next = $mode
}
```

**Если выбрали snapshot, пропустить следующий блок**, перейти к разделу 5 и применить обе группы критериев к `snapshot.json`. Для отдельной инвентаризации выполнить только этот блок.

```powershell
& {
    Start-SubaruQaStep inventory INVENTORY
    & $python -m subaru_mcp.hardware inventory --host $qa.IP --port $qa.Port --probe-report $qa.B --output $qa.File --confirm-read --timeout 5
    $qa.Inventory = Read-SubaruQaResult inventory $LASTEXITCODE
    $qa.Next = 'snapshot'
}
```

Проверки HW-04 для `inventory.json` или `snapshot.json` выполняются локально. Открыть файл только для просмотра, если таблица сокращена.

- [ ] Сверить общие критерии плана, `run_id`, UTC, `steps`, `protocol.probe` и `protocol.confirmed` с B по code, automatic и family. Имя ATDP сверяет сам CLI. Несколько ответов на запрос OBD не объединять.
- [ ] В `obd.pages` первая страница 00 имеет `ok` и восемь hex-цифр маски 01–20. При `first_to_second=true` обязательна успешная 20 с маской 21–40. При false ожидать `not_requested` и null у второй маски. При null у признака продолжения вывод о бите невозможен. Зафиксировать `second_to_third`. Даже при бите 40 запрос 0140 запрещён, `third_page_requested=false`.
- [ ] Перенести `advertised_pids` и `unregistered_advertised_pids` из obd или сослаться на локальный файл. Проверить 12 кандидатов 04, 05, 06, 07, 0B, 0C, 0D, 0E, 0F, 10, 11, 33, поля `support` и `reason_code`. Недоступная страница и снятый бит имеют разный смысл. Маска не гарантирует наличие физического датчика.
- [ ] Для inventory все `read_status=not_requested`, значения и времена чтений null. Если согласованы только маски, завершить через HW-END. Если нет поддерживаемых кандидатов, отметить HW-05 BLOCKED и закончить.

## 5. HW-05 · Один снимок

После PASS отдельного inventory либо при прямом выборе совместного маршрута. Получить согласие на скалярные чтения до запуска. Снимок заново проверяет маски и протокол. Набор определяет текущая сессия.

```powershell
& {
    Start-SubaruQaStep snapshot SNAPSHOT
    & $python -m subaru_mcp.hardware snapshot --host $qa.IP --port $qa.Port --probe-report $qa.B --output $qa.File --confirm-read --timeout 5
    $qa.Snapshot = Read-SubaruQaResult snapshot $LASTEXITCODE
    $qa.Next = 'ssm-id'
}
```

- [ ] Проверить `snapshot.json` по разделу 4. Сравнить маски с отдельным inventory, если он был. При расхождении зафиксировать обе версии и остановиться.
- [ ] Минимум одно успешное измерение. Для каждого supported — ровно одно чтение в `steps`, `read_status=ok`, число, единица, `measured_utc` и `elapsed_ms`. Ноль допустим. Для unsupported ожидать skipped. Не считать unknown, not_attempted, no_data, error или null измерением. Сохранить частичные данные, не дочитывать вручную.
- [ ] Снять показания при выключенном двигателе достаточно для проверки обмена. Не оценивать по ним нормы, исправность или пропуски под нагрузкой. При отсутствии отдельного допуска на SSM2 перейти к HW-END.

## 6. HW-06 · Последняя операция, SSM2 init

Только после ручного PASS HW-04 и HW-05. Сверить B с владельцем и получить решение **по одной ветви**. Код 6 и CAN допускают `can`. Коды 3, 4, 5 и K-Line допускают экспериментальный `kline` с предупреждением в stderr. Для прочих сочетаний, включая CAN 7–9, отметить BLOCKED и завершить. Совместимость не гарантируется. Настройки ELM могут сохраниться после закрытия.

```powershell
& {
    $p = $qa.Protocol
    if ($p.code -ceq '6' -and $p.family -ceq 'CAN') {
        $branch = 'can'
    } elseif ($p.code -cin '3','4','5' -and $p.family -ceq 'K-Line') {
        $branch = 'kline'
    } else { throw 'HW-06 BLOCKED. HW-END' }
    Start-SubaruQaStep ssm-id "SSM-$branch"
    & $python -m subaru_mcp.hardware ssm-id --host $qa.IP --port $qa.Port --probe-report $qa.B --output $qa.File --confirm-read --confirm-ssm $branch --timeout 5
    $r = Read-SubaruQaResult ssm-id $LASTEXITCODE
    $s = $r.ssm
    $s | Format-List transport,capabilities_length,measured_utc,elapsed_ms
    if ($s.transport -cne $branch -or $s.ssm_id -cnotmatch '^[0-9a-f]{6}$' -or
        $s.rom_id -cnotmatch '^[0-9a-f]{10}$' -or $null -eq $s.capabilities -or
        $s.capabilities -cnotmatch '^([0-9a-f]{2})*$' -or
        $null -eq $s.capabilities_length -or $s.capabilities.Length -ne 2 * $s.capabilities_length) {
        throw 'Неполная идентификация. HW-END'
    }
}
```

- [ ] Сверить `ssm-id.json` и выбранную ветвь. В этой сессии нет OBD, `protocol.confirmed=null`. Только одна инициализация AA для CAN или BF в кадре K-Line. Отметить факт получения SSM ID (3 байта), ROM ID (5 байт), длину capabilities и время. Пустая строка и длина 0 допустимы. Полные ID остаются в приватном JSON.
- [ ] При любом результате сразу HW-END. Без A8, чтения адресов, запасной ветви, повторного OBD или сброса ELM.

## 7. HW-END · При успехе, отказе и прерывании

1. Дождаться выхода процесса, убедиться в отсутствии активного клиента. Неопределённость закрытия записать как инцидент. Выключить зажигание и отключить оборудование по инструкциям машины и адаптера. Не оставлять зажигание включённым для анализа.
2. Записать код, последнее подтверждённое действие, первичную ошибку, состояние очистки и причину остановки. Не считать отсутствие JSON доказательством отсутствия запросов.

| Код или сигнал | Как оценивать |
|---|---|
| 0 | Проверить опубликованный JSON и критерии соответствующего этапа |
| 1 у probe | Ошибка выполнения, прерывание или публикация. Проверить локальный файл, если появился |
| 1 у hardware | Включая partial, error, empty_snapshot, отказ публикации или очистки. Даже при JSON со статусом ok нет PASS |
| 2 | Ошибка аргументов probe либо локальной конфигурации hardware до TCP. Проверить параметры и пути офлайн |
| 130 у hardware или прерывание без кода | Зафиксировать отмену. Файл может отсутствовать |
| `timeout` / `operation_timeout` | Таймаут I/O / исчерпан общий сетевой бюджет |
| `cleanup_error=cleanup_failed` | Ошибка закрытия ресурса. Отдельно записать `last_phase` и `error_code` |
| `Hardware QA temporary report cleanup failed.` | Возможен остаток staging. Отметить предупреждение даже при наличии итогового файла. Не публиковать остатки |

3. После отключения сверить файлы и перенести SHA-256 в локальный журнал. Блок только читает каталог. Если папка не создана, пропустить его.

```powershell
& {
    $qa.Next = 'STOP'
    Get-ChildItem -LiteralPath $qa.Dir -Force | Select-Object Name,Length,LastWriteTimeUtc
    Get-ChildItem -LiteralPath $qa.Dir -File -Filter '*.json' |
        Get-FileHash -Algorithm SHA256 | Format-List Path,Hash
}
```

4. Заполнить матрицу PASS / FAIL / BLOCKED / NOT RUN, отдельно указать базовый результат, инвентаризацию, снимок и SSM2. Передать владельцу только согласованную сводку. Не помещать в Git, чат или внешние сервисы сырые JSON, адреса, локальные ID и журналы. Закрыть окно. Новый заход согласовать отдельно, проверить исходное состояние ELM по документации и начать с новой папки и A.
