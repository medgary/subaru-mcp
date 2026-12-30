# Hardware QA-02 · Чек-лист оператора и PowerShell

**CLI принят 29.12.2026 (`e5463af`). [HW-07–HW-11 · PASS, итоговый HW-END PASS](HARDWARE-QA-02-RESULTS.md).** [Решение владельца](HARDWARE-QA-02-REVIEW.md) · [План](HARDWARE-QA-02-PLAN.md) · [Контракт CLI](docs/specs/hardware-qa02.md) · [Формулы](HARDWARE-QA-02-CLI-SDD.md). Для каждого аппаратного этапа требуется отдельное разрешение владельца.

**Стоп** при любой ошибке, сомнении, просьбе владельца, нестабильном питании, предупреждении автомобиля, мигающем Check Engine, изменении режима, потере связи или появлении второго клиента. При необходимости Ctrl+C один раз, дождаться выхода и перейти к HW-END. Не повторять блоки, не сбрасывать ELM. Не вставлять весь документ в терминал.

## 0. До подключения

- [ ] Подтверждены завершение предыдущего HW-END и разрешение владельца на текущий заход. Известны оператор, этапы, условия и время доступа. Проверены исходные настройки адаптера по его инструкции. Выбран тот же автомобиль и тот же адаптер. Мобильное приложение и остальные клиенты закрыты.
- [ ] HW-07–10 проходят на стоянке, двигатель выключен. Для HW-11 отдельный заход только после HW-10 PASS. Машина неподвижна, стояночный тормоз включён. Для холостого хода владелец подтверждает пригодность места, устойчивый режим и отдельное разрешение. Никакой нагрузки, движения и повышения оборотов.
- [ ] Проверить принятый HW-06 по журналу. Нужен **успешный** ssm-id.json после исправления CAF1 и его SHA-256 из отдельной записи отчёта. Никаких правок JSON и подстановки текущего хеша вместо ожидаемого. Закрыть отладчик с выводом сырых кадров.
- [ ] Windows PowerShell, одно новое окно на заход, UTF-8. Локальный NTFS, приватный LocalLow вне Git, без сетевой синхронизации, ссылок и junction, поддерживает hard link. Не использовать папку старого захода.

**Офлайн можно выполнить только первый блок.** Он сверяет исходники и конфигурацию проекта с принятой ревизией, проверяет путь импорта и выводит справку. HEAD может отличаться из-за обновления документации. Если код отличается или загружается из другого места, остановиться и выяснить причину. Не откатывать рабочую копию. Остальные блоки выполнять по одному после согласования захода.

```powershell
Set-Location -LiteralPath (Join-Path $env:USERPROFILE 'PycharmProjects\subaru-mcp') -ErrorAction Stop
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$accepted = 'e5463af726f5de56caa89991417a53db39833a03'
$revision = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw 'Не удалось определить HEAD' }
git diff --quiet $accepted -- src pyproject.toml
if ($LASTEXITCODE -ne 0) { throw 'Не подтверждена принятая версия' }
$extra = @(git ls-files --others --exclude-standard -- src)
if ($LASTEXITCODE -ne 0 -or $extra.Count) { throw 'Проверить дополнительные файлы в src' }
$revision
git status --short --branch --untracked-files=no
$version = & $py -V
if ($LASTEXITCODE -ne 0) { throw 'Python недоступен' }
$version
& $py -c "from pathlib import Path; import subaru_mcp.hardware_qa02 as cli; p=Path(cli.__file__).resolve(); print(p); raise SystemExit(p != Path('src/subaru_mcp/hardware_qa02/__init__.py').resolve())"
if ($LASTEXITCODE -ne 0) { throw 'Проверить импорт CLI' }
& $py -m subaru_mcp.hardware_qa02 --help
if ($LASTEXITCODE -ne 0) { throw 'CLI не готов. Стоп' }
```

**Только после разрешения на заход.** Указать подтверждённые владельцем IPv4 и порт. Сначала выбрать HW-07. HW-08–10 допустимы первыми только при согласованном продолжении с документированными PASS всех предыдущих этапов. Для отдельного захода на холостом ходу выбрать HW-11. Вводить путь к успешному эталону из приватной папки. При ошибке подготовки не переходить к сети.

```powershell
$qa2 = @{ Next = 'STOP' }
& {
    $q = $qa2
    $q.IP = Read-Host 'IPv4 адаптера'
    $q.Port = Read-Host 'TCP-порт'
    $ipValue = $null
    if ($q.IP -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or
        ![Net.IPAddress]::TryParse($q.IP,[ref]$ipValue) -or
        $ipValue.ToString() -cne $q.IP -or
        $q.Port -notmatch '^[1-9][0-9]{0,4}$' -or [int]$q.Port -gt 65535) {
        throw 'Остановиться и проверить параметры адаптера'
    }
    $q.First = Read-Host 'Первый согласованный этап HW-07, HW-08, HW-09, HW-10 или HW-11'
    if ($q.First -cnotin 'HW-07','HW-08','HW-09','HW-10','HW-11') { throw 'Стоп' }
    $q.Ref = (Read-Host 'Абсолютный локальный путь к успешному ssm-id.json').Trim('"')
    $q.Hash = Read-Host 'Ожидаемый SHA-256 эталона из журнала HW-06'
    if ($q.Ref -notmatch '^[A-Za-z]:\\' -or $q.Hash -notmatch '^[a-f0-9]{64}$' -or
        (Get-FileHash -LiteralPath $q.Ref -Algorithm SHA256).Hash -ne $q.Hash) { throw 'Проверить эталон' }
    $ref = Get-Content -LiteralPath $q.Ref -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($ref.schema_version -cne 'hardware-qa/1' -or $ref.operation -cne 'ssm-id' -or
        $ref.status -cne 'ok' -or $ref.last_phase -cne 'complete' -or
        $null -ne $ref.error_code -or $null -ne $ref.cleanup_error -or
        $ref.ssm.transport -cne 'can' -or $ref.ssm.capabilities_length -ne 96 -or
        $ref.protocol.probe.code -cne '6' -or $ref.protocol.probe.family -cne 'CAN' -or
        $ref.protocol.probe.automatic -isnot [bool]) { throw 'Нет успешного эталона HW-06' }
    $q.Automatic = $ref.protocol.probe.automatic
    $q.Dir = Join-Path $env:USERPROFILE ('AppData\LocalLow\SubaruQA\QA02-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $q.Dir | Out-Null
    $q.Log = Join-Path $q.Dir 'report.md'
    $q.A = Join-Path $q.Dir 'A.json'
    $q.B = Join-Path $q.Dir 'B.json'
    "Hardware QA-02 $($q.First) UTC $([datetime]::UtcNow.ToString('o'))" | Set-Content -LiteralPath $q.Log -Encoding UTF8
    "CLI $accepted HEAD $revision $version HW-06 SHA256 $($q.Hash)" | Add-Content -LiteralPath $q.Log -Encoding UTF8
    $q.Dir
    $q.Next = 'A'
}
```

В журнале заполнить шапку из раздела 6. Вводить путь из проверенной приватной папки. Приведённые блоки не заменяют проверки путей и входов в самом CLI.

## 1. Сеть и probe A

- [ ] Подключить оборудование по инструкции владельца и производителя. Перед HW-11 двигатель уже работает на устойчивом холостом ходу. Не запускать его при активном клиенте.
- [ ] Вручную сверить сеть адаптера, локальный маршрут к подтверждённому IPv4 и отсутствие другого клиента. Сверить параметры с владельцем, ничего не подбирать. Если Windows не даёт проверить маршрут, остановиться. Не менять DNS и метрики этим чек-листом.

```powershell
netsh wlan show interfaces
route print -4
netstat -an | Select-String -SimpleMatch "$($qa2.IP):$($qa2.Port)"
```

Загрузить функции. Они блокируют следующий шаг до проверки результата, записывают код выхода и сверяют probe A/B. Если код отсутствует из-за прерывания, отметить это вручную. Не восстанавливать `Next` вручную.

```powershell
function Start-SubaruQa2Step([string]$Stage, [string]$Token) {
    $q = $qa2
    $q.Result = $null
    $expected = $q.Next
    $q.Next = 'STOP'
    if ($expected -cne $Stage) { throw 'Порядок нарушен. HW-END' }
    $q.File = Join-Path $q.Dir "$Stage.json"
    if (Test-Path -LiteralPath $q.File) { throw 'Выход уже существует. HW-END' }
    if ((Read-Host "При наличии разрешения введите $Token") -cne $Token) { throw 'HW-END' }
    "$Stage start UTC $([datetime]::UtcNow.ToString('o'))" | Add-Content -LiteralPath $q.Log -Encoding UTF8
}
function Read-SubaruQa2Result([int]$ExitCode) {
    $q = $qa2
    $line = "end UTC $([datetime]::UtcNow.ToString('o')) exit $ExitCode"
    Write-Host $line
    $line | Add-Content -LiteralPath $q.Log -Encoding UTF8
    if (!(Test-Path -LiteralPath $q.File -PathType Leaf)) { throw 'Нет файла. HW-END' }
    $q.Digest = (Get-FileHash -LiteralPath $q.File -Algorithm SHA256).Hash
    "$(Split-Path -Leaf $q.File) SHA256 $($q.Digest)" | Add-Content -LiteralPath $q.Log -Encoding UTF8
    $r = Get-Content -LiteralPath $q.File -Raw -Encoding UTF8 | ConvertFrom-Json
    $r | Format-List status,last_phase,error_code,cleanup_error | Out-Host
    if ($ExitCode -ne 0 -or $r.status -cne 'ok') { throw 'Разбор офлайн. HW-END' }
    return $r
}
function Confirm-SubaruQa2Probe($Report, [string]$Step) {
    $q = $qa2
    if ($Report.host -cne $q.IP -or $Report.port -ne [int]$q.Port -or
        !$Report.adapter -or ($Report.steps.command -join ',') -cne 'ATI,ATE0,ATL0,ATS0' -or
        ($Report.steps[0].response -join "`n") -cne $Report.adapter) { throw 'Ошибка probe. HW-END' }
    foreach ($i in 0..3) {
        $s = $Report.steps[$i]
        if ($null -eq $s.elapsed_ms -or $s.elapsed_ms -lt 0 -or
            ($i -gt 0 -and ($s.response.Count -ne 1 -or $s.response[0] -cne 'OK'))) {
            throw 'Проверить шаги probe. HW-END'
        }
    }
    $Report.steps | Format-Table command,response,elapsed_ms | Out-Host
    if ((Read-Host "После сверки $Step и отсутствия ошибок очистки введите PASS") -cne 'PASS') {
        throw 'HW-END'
    }
    "$Step PASS" | Add-Content -LiteralPath $q.Log -Encoding UTF8
}
```

Только после ручной сверки сети и допуска к адаптеру выполнить A. Один вызов, без определения протокола.

```powershell
& {
    $q = $qa2
    if (!$q.IP -or !$q.Port) { throw 'Проверить параметры адаптера' }
    # Использовать только введённые при подготовке параметры.
    Start-SubaruQa2Step A ADAPTER
    & $py -m subaru_mcp.probe --host $q.IP --port $q.Port --timeout 5 --output $q.A
    $q.Adapter = Read-SubaruQa2Result $LASTEXITCODE
    if ($null -ne $q.Adapter.ecu_protocol) { throw 'HW-END' }
    Confirm-SubaruQa2Probe $q.Adapter 'A'
    # Переход к B требует отдельного подтверждения OBD.
    $q.Next = 'B'
}
```

- [ ] A.json — exit 0, status ok, адрес совпал, осмысленный ATI, затем ровно три OK, четыре неотрицательных длительности, ecu_protocol null. При любом расхождении HW-END. Показать результат владельцу и подтвердить допуск к ЭБУ.

## 2. Свежий probe B

- [ ] HW-07–10 — включить зажигание по инструкции, двигатель оставить выключенным. Для HW-11 режим холостого хода уже подтверждён, не переключать зажигание. С этого момента до завершения не менять машину, режим, адаптер, сеть и клиента.

```powershell
& {
    $q = $qa2
    Start-SubaruQa2Step B OBD
    & $py -m subaru_mcp.probe --host $q.IP --port $q.Port --timeout 5 --detect-protocol --protocol-timeout 30 --output $q.B
    $b = Read-SubaruQa2Result $LASTEXITCODE
    $b.ecu_protocol | Format-List | Out-Host
    if ($b.adapter -cne $q.Adapter.adapter -or $b.ecu_protocol.code -cne '6' -or
        $b.ecu_protocol.family -cne 'CAN' -or $b.ecu_protocol.automatic -isnot [bool] -or
        $b.ecu_protocol.automatic -ne $q.Automatic) { throw 'HW-END' }
    Confirm-SubaruQa2Probe $b 'B'
    $q.BHash = $q.Digest
    $q.Next = $q.First
}
```

- [ ] Повторить проверку всех четырёх шагов A. Сверить вручную имя ISO 15765-4 CAN 11/500, code 6, family CAN, automatic с эталоном. При противоречии остановиться. B содержит только сведения OBD. Сравнение ЭБУ делает новый CLI после своей AA.
- [ ] Не запускать старые snapshot, ssm-id или PyCharm vehicle. После первого SSM нет возврата к OBD в этом заходе.

## 3. Загрузить функцию одного согласованного запуска

Блок только определяет функцию. Никакого цикла запуска профилей. Параметры передаются массивом для путей с пробелами. Объект $qa2.Result доступен локально при успешном чтении. Перед следующим вызовом требуется ручная проверка и отдельное решение о продолжении.

```powershell
function Invoke-SubaruQa2Stage([string]$Stage) {
    $q = $qa2
    $modes = @{'HW-07'='roughness-4'; 'HW-08'='roughness-all'; 'HW-09'='context'; 'HW-10'='timing'; 'HW-11'='idle'}
    $counts = @{'HW-07'=1; 'HW-08'=4; 'HW-09'=4; 'HW-10'=20; 'HW-11'=24}
    $nextStep = @{'HW-07'='HW-08'; 'HW-08'='HW-09'; 'HW-09'='HW-10'; 'HW-10'='END'; 'HW-11'='END'}
    if ($Stage -cnotin $modes.Keys) { throw 'Недопустимый этап' }
    $token = if ($Stage -ceq 'HW-11') { 'HW-11-IDLE' } else { $Stage }
    Start-SubaruQa2Step $Stage $token
    if ((Get-FileHash -LiteralPath $q.B -Algorithm SHA256).Hash -ne $q.BHash -or
        (Get-FileHash -LiteralPath $q.Ref -Algorithm SHA256).Hash -ne $q.Hash) { throw 'Изменён вход. HW-END' }
    $op = $modes[$Stage]
    $cliArgs = @($op,'--host',$q.IP,'--port',$q.Port,'--probe-report',$q.B,
        '--identity-report',$q.Ref,'--identity-sha256',$q.Hash,'--output',$q.File,
        '--confirm-read','--confirm-ssm','can','--confirm-stage',$Stage,'--timeout','5')
    if ($Stage -ceq 'HW-11') { $cliArgs += '--confirm-idle' }
    & $py -m subaru_mcp.hardware_qa02 @cliArgs
    $r = Read-SubaruQa2Result $LASTEXITCODE
    $q.Result = $r
    $rough = @('p70','p63','p64','p69')
    $contextIds = @('p1','p2','p3','p4')
    $ids = switch ($Stage) {
        'HW-07' { 'p70' }
        'HW-08' { $rough }
        'HW-09' { $contextIds }
        'HW-10' { $rough }
        'HW-11' { $rough + $contextIds }
    }
    $ids = @($ids)
    $cycles = $counts[$Stage] / $ids.Count
    $gap = if ($Stage -eq 'HW-07') { 0 } elseif ($Stage -eq 'HW-11') { 500 } else { 250 }
    $engine = if ($Stage -eq 'HW-11') { 'idle' } else { 'off' }
    $r.checks | Format-List
    $r.plan | Format-List
    $r.samples | Format-Table seq,cycle,id,status,raw_u8,value,unit,elapsed_ms
    $r.summary | ConvertTo-Json -Depth 6
    if ($r.schema_version -cne 'hardware-qa/2' -or $r.stage -cne $Stage -or
        $r.operation -cne $op -or $r.last_phase -cne 'complete' -or
        $null -ne $r.error_code -or $null -ne $r.cleanup_error -or
        $r.engine_state -cne $engine -or ($r.plan.ids -join ',') -cne ($ids -join ',') -or
        $r.plan.cycles -ne $cycles -or $r.plan.interval_ms -ne $gap -or
        $r.plan.planned_count -ne $counts[$Stage] -or $r.plan.deadline_s -ne 60 -or
        $r.plan.timeout_s -ne 5 -or $r.summary.planned -ne $counts[$Stage] -or
        $r.summary.attempted -ne $counts[$Stage] -or
        $r.samples.Count -ne $counts[$Stage] -or $r.summary.succeeded -ne $counts[$Stage] -or
        $r.summary.failed -ne 0 -or $r.summary.not_attempted -ne 0 -or
        $r.summary.overall.n -ne $counts[$Stage] -or
        @($r.samples | Where-Object { $_.status -cne 'ok' -or $null -eq $_.value }).Count) {
        throw 'Неполный результат. HW-END'
    }
    foreach ($field in 'adapter_match','ssm_id_match','rom_id_match','capabilities_match','plan_authorized') {
        if ($r.checks.$field -isnot [bool] -or !$r.checks.$field) { throw 'Нет допуска. HW-END' }
    }
    foreach ($id in $ids) {
        if ($r.summary.by_id.$id.n -ne $cycles) { throw 'Неверное число выборок. HW-END' }
    }
    for ($i = 0; $i -lt $counts[$Stage]; $i++) {
        $v = $r.samples[$i]
        if ($v.seq -ne ($i + 1) -or $v.cycle -ne (1 + [math]::Floor($i / $ids.Count)) -or
            $v.id -cne $ids[$i % $ids.Count] -or $null -eq $v.raw_u8 -or
            $v.raw_u8 -lt 0 -or $v.raw_u8 -gt 255 -or $null -ne $v.error_code -or
            !$v.started_utc -or !$v.measured_utc -or $null -eq $v.elapsed_ms -or $v.elapsed_ms -lt 0 -or
            $null -eq $v.start_offset_ms -or $v.start_offset_ms -lt 0 -or $null -eq $v.end_offset_ms -or
            $v.end_offset_ms -lt $v.start_offset_ms) { throw 'Некорректная выборка. HW-END' }
        $x = [double]$v.raw_u8
        if ($x -ne [math]::Floor($x)) { throw 'Ожидался целый байт. HW-END' }
        $unit = 'misfire count'
        $expectedValue = $x
        if ($v.id -ceq 'p1') { $unit = '%'; $expectedValue = 100.0 * $x / 255.0 }
        if ($v.id -ceq 'p2') { $unit = 'C'; $expectedValue = $x - 40.0 }
        if ($v.id -cin 'p3','p4') { $unit = '%'; $expectedValue = 100.0 * ($x - 128.0) / 128.0 }
        if ($v.unit -cne $unit -or [math]::Abs([double]$v.value - $expectedValue) -gt 1e-9) {
            throw 'Неверная конверсия. HW-END'
        }
        if ($i -gt 0) {
            $prev = $r.samples[$i - 1]
            if ($v.start_offset_ms -lt $prev.end_offset_ms -or
                ($v.start_offset_ms - $prev.start_offset_ms) -lt $gap) { throw 'Нарушен интервал. HW-END' }
        }
    }
    if ((Read-Host 'После сверки всех критериев этапа введите PASS') -cne 'PASS') { throw 'HW-END' }
    "$Stage PASS run_id $($r.run_id)" | Add-Content -LiteralPath $q.Log -Encoding UTF8
    $q.Next = $nextStep[$Stage]
}
```

## 4. Пять отдельных решений

Перед каждым запуском сверить ожидаемый этап, условия и согласие. После запуска перед вводом PASS проверить все общие критерии плана, отсутствие предупреждений, правильные ID, seq, cycle, единицы, raw_u8, конверсии, времена и статистику. Если строка обрезана, открыть JSON только для просмотра в приватной папке. Ожидание ввода PASS начинается после выхода процесса. При сомнении завершить заход без PASS. Длительный разбор оставить на время после выключения зажигания.

### HW-07 · Один Roughness #4

- [ ] Подтверждены A/B и эталон. Двигатель выключен. Ожидается один p70, cycle 1, единица misfire count, целое 0–255 с value=raw_u8. Ноль допустим. Отдельно записать факт успешного ответа, без диагноза.

```powershell
Invoke-SubaruQa2Stage 'HW-07'
```

### HW-08 · Все цилиндры

- [ ] HW-07 PASS. Проверить четыре результата p70, p63, p64, p69 в порядке цилиндров 4, 1, 2, 3. Раздельные времена. Не требовать равенства значений p70 в разных запусках. Интервал стартов не менее 250 мс.

```powershell
Invoke-SubaruQa2Stage 'HW-08'
```

### HW-09 · Контекст

- [ ] HW-08 PASS. Четыре результата p1, p2, p3, p4. Сверить нагрузку 100x/255 %, температуру x−40 C и обе коррекции 100(x−128)/128 %. В частности, x=128 у коррекций означает 0 %. Не сравнивать как синхронные с прежним OBD-снимком. Интервал стартов не менее 250 мс.

```powershell
Invoke-SubaruQa2Stage 'HW-09'
```

### HW-10 · Задержки

- [ ] HW-09 PASS. Согласована серия из 20 отдельных чтений. Проверить пять циклов порядка HW-08, интервал стартов не менее 250 мс, по пять значений на ID, p50, p95, effective_hz, max_gap_ms и age_ms. Нет минимального порога частоты. После операции обязательно HW-END.

```powershell
Invoke-SubaruQa2Stage 'HW-10'
```

### HW-11 · Холостой ход

- [ ] **Не продолжать из окна HW-10.** Прежний заход завершён. Владелец отдельно разрешил холостой ход, HW-10 PASS. Пройти заново разделы 0–3 с первым этапом HW-11 и новым A/B. Никаких команд запуска двигателя, нажатия педали или нагрузки. Ожидается ввод HW-11-IDLE.
- [ ] Три цикла p70, p63, p64, p69, p1, p2, p3, p4. 24/24, по три измерения на ID, минимум 500 мс между стартами, измерения и статистика сохранены. Отметить подтверждённое владельцем состояние. В профиле нет измерения RPM. Далее HW-END.

```powershell
Invoke-SubaruQa2Stage 'HW-11'
```

## 5. HW-END при любом исходе

- [ ] Прекратить обмен, при необходимости однократно Ctrl+C, дождаться выхода. Убедиться в отсутствии активного клиента. Не перезапускать при ошибке или отсутствии файла. Не восстанавливать ELM сбросом.
- [ ] Владелец останавливает двигатель, если работал, выключает зажигание и отключает оборудование по инструкции. Получить подтверждение физического завершения. Не оставлять зажигание включённым для анализа.
- [ ] Если каталог создан, проверить локальные артефакты. Сохранить сведения об остатках staging, ничего автоматически не удалять. Не переносить JSON, идентификаторы и текст консоли в Git, чат или внешние сервисы.

Если переменная `$qa2` и каталог созданы, выполнить финальную сверку. При отсутствии каталога зафиксировать обстоятельства вручную.

```powershell
$qa2.Next = 'END'
netstat -an | Select-String -SimpleMatch "$($qa2.IP):$($qa2.Port)"
Get-ChildItem -LiteralPath $qa2.Dir -Force | Select-Object Name,Length,LastWriteTimeUtc
Get-ChildItem -LiteralPath $qa2.Dir -File -Filter '*.json' |
    Get-FileHash -Algorithm SHA256 | Format-List Path,Hash
```

| Сигнал | Действие после HW-END |
|---|---|
| 0 | Сверить JSON, критерии этапа и отсутствие ошибок очистки. Отдельно оценить достоверность |
| 1 | Зафиксировать фазу, частичные данные, первичный код и cleanup_error. Даже опубликованный ok при exit 1 не PASS | При EOF до дедлайна и просроченном закрытии ожидаются `disconnected` и `cleanup_failed`. Сохранить успешные выборки и число `not_attempted`. Не повторять чтение.
| 2 | Проверить аргументы, файлы и подтверждения офлайн. Не исправлять исходные JSON вручную |
| 130 у нового CLI либо прерывание без кода | Зафиксировать отмену и фактическое наличие отчёта. У старого probe прерывание может дать 1 |
| Отсутствие файла, предупреждение staging, неожиданная ошибка | Сохранить обстоятельства и неопределённость. Уже отправленные запросы возможны |

## 6. Шаблон для приватного report.md

Внести в файл, созданный в разделе 0, сохранив автоматически добавленные строки. Не держать несохранённую редакторскую копию открытой во время автодобавления.

- Дата и зона ___, UTC начала и конца ___, оператор ___, согласие владельца и пределы каждого этапа ___.
- Псевдоним автомобиля ___, адаптер и источник endpoint ___, подтверждённый режим и питание ___, один клиент ___, условия остановки ___.
- Python ___, HEAD и отличия ___, хеш эталона и источник его проверки ___, предшествующие PASS и номера заходов ___.
- A и B — время ___, exit ___, ATI и OK ___, протокол ___, файлы и суммы ___.
- На этап — HW-xx ___, статус ___, имя операции ___, подтверждения ___, run_id ___, UTC ___, exit ___, checks ___, planned/attempted/succeeded/failed/not_attempted ___, коды и последняя фаза ___, файл и SHA-256 ___.
- Для серий — общая статистика ___, по каждому ID n / p50 / p95 / effective_hz / max_gap_ms / age_ms ___, пропуски и ограничения ___.
- HW-END ___, TCP ___, физическое отключение и подтверждение владельца ___, инциденты ___, оставшиеся вопросы ___, решение о продолжении ___.

Заполнить все строки HW-07–11, включая NOT RUN и BLOCKED с причинами. Закрыть окно по завершении.
