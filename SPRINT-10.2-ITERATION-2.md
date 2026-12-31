# Sprint 10.2 · Вторая итерация симулятора

31.12.2026 · Основание subaru-mcp ab41e753c1388f7a438fec52bb7b23247170e826. Реализация подготовлена к независимому ревью. Оценка и приёмка не выставлены.

[Первая итерация](SPRINT-10.2-ITERATION-1.md) зафиксировала исходные ограничения. [Актуальный контракт и карта проверок](docs/specs/ssm2-group-simulator.md) охватывают все 51 номера [T-GR](docs/architecture/ssm2-group-validation-2.md#L285-L344). Это самопроверка охвата.

## Результаты

- [Сеанс](src/subaru_mcp/simulator/group/__init__.py) допускает одну передачу на явно подготовленный план. Новый план проверяется заново. Отзыв и отмена доступны при ожидании ответа. Таймаут не возвращает бюджет. Потеря записи отражается отдельно от ошибки пакета.
- [Архив](src/subaru_mcp/simulator/group/archive.py) проверяет порядок, отклоняет конфликт, отделяет подтверждённую часть от незавершённого хвоста и учитывает пропуски без догоняющих запросов.
- [План](src/subaru_mcp/simulator/group/plan.py), [модель](src/subaru_mcp/simulator/group/model.py) и [обмен](src/subaru_mcp/simulator/group/exchange.py) используют синтетические записи с отдельным условным допуском. Результаты вычислений проверяются с учётом качества, версии и ревизии.
- [К базовым 76 тестам](tests/unit/test_group102.py) добавлено [37 тестов сеанса](tests/unit/test_group102_session.py). Первый RED второй итерации — 25 failed, 77 passed. После исправления 102 passed. Дополнительный RED — 9 failed, 104 passed. Исправлены время первого старта, пробел при дедлайне, смена профиля, пять вариантов некорректного пропуска и блокировка после конфликта. Затем 113 passed на Python 3.12.

## Quality Gate

| Python | Полный pytest | Время | Целевые с регрессиями SSM | Повторные проверки гонок и ошибок |
|---|---|---|---|---|
| 3.13.2 | 3851 passed | 402,25 с | 249 passed | 8 × 5 прошли |
| 3.12.12 | 3851 passed | 446,69 с | 249 passed | 8 × 5 прошли |

Оба полных запуска завершились с кодом 0. Дельта +37 к 3814 первой итерации, +113 к принятой базе 3738. Исходные тесты сохранены. Ruff проверил формат 309 файлов и правила проекта, mypy проверил 111 файлов для каждого окружения. Импорт, pip check, статические проверки и git diff --check завершились с кодом 0. Отдельно проверены UTF-8, пробелы, хеши новых файлов и 33 ссылки спецификации.

Дополнительный перебор на 3.12.12 использовал все сочетания размеров 1…8 из 12 безусловных ID в обратном порядке. Независимая таблица ожидаемых чисел и ширин совпала для 3661 разрешённой группы и 135 отказов, покрыты все размеры от 2 до 10 байтов. В счётчик pytest этот эксперимент не включён.

## Повторение проверок из корня

```powershell
$p='.\.venv\Scripts\python.exe'
$q='.\.venv\qa064\sdk\Scripts\python.exe'
function Invoke-GroupQualityCheck([string]$program,[string[]]$arguments) {
 & $program @arguments
 if ($LASTEXITCODE -ne 0) {throw "exit $LASTEXITCODE for $program $arguments"}
}
foreach($exe in $p,$q){
 Invoke-GroupQualityCheck $exe @('-VV')
 Invoke-GroupQualityCheck $exe @('-c','import subaru_mcp')
 Invoke-GroupQualityCheck $exe @('-m','pip','check')
}
Invoke-GroupQualityCheck $p @('-m','ruff','format','--check','src','tests')
Invoke-GroupQualityCheck $p @('-m','ruff','check','src','tests')
Invoke-GroupQualityCheck $p @('-m','mypy','src')
Invoke-GroupQualityCheck $p @('-m','mypy','--python-version','3.12','--python-executable',$q,'src')
Invoke-GroupQualityCheck git @('diff','--check')
foreach($exe in '.\.venv\Scripts\python.exe','.\.venv\qa064\sdk\Scripts\python.exe'){
 & $exe -V
 & $exe -m pytest -q -W error --tb=short
 "pytest exit $LASTEXITCODE"
 if($LASTEXITCODE){exit $LASTEXITCODE}
}
foreach($exe in '.\.venv\Scripts\python.exe','.\.venv\qa064\sdk\Scripts\python.exe'){
 & $exe -V
 & $exe -m pytest -q -p no:cacheprovider -W error --tb=short tests/unit/test_group102.py tests/unit/test_group102_session.py tests/unit/test_ssm_client.py tests/unit/test_ssm_can.py tests/unit/test_ssm_can_qa.py tests/integration/test_ssm_read_permissions.py
 if($LASTEXITCODE){exit $LASTEXITCODE}
 foreach($n in 1..5){
 & $exe -m pytest -q -p no:cacheprovider -W error --tb=short tests/unit/test_group102.py::test_replay_and_race_19 tests/unit/test_group102_session.py::test_in_flight_27_51 tests/unit/test_group102_session.py::test_write_failure_during_timeout
 if($LASTEXITCODE){exit $LASTEXITCODE}
 }
}
```

## Границы и следующий шаг

Все новые операции выполняются в памяти. Время, недоступность писателя и отсутствие финала моделируются. SQLite v2, реальная шина, измерение скорости и управление потоком адаптера остаются вне этапа. MCP, CLI, зависимости, references и производственный путь A не менялись. Подключений к автомобилю не было. Следующий шаг — независимое ревью до решения владельца о приёмке. QA-03A не разрешена.

## SHA-256

```text
ssm2-group-simulator.md 7AA7440DE9A7611BCE7B21989AA8CF869515C7A69E616F4D8919063360856470
test_group102.py 8705DA9425EAC2A079CEA215D993F4BBCC023CA8ADC9E52525631B022C777EDF
test_group102_session.py 0BFA5FCE4CC324DE05895B8E374DEBFCB3EF1A13C65169F5EFC0A44AC4087E39
__init__.py 88EFA84FF6A7F6F39A5722343C4F438A5E9F6BEB4E104701DF7740B590AD377E
archive.py A58BE01F043448D9435842FCDDCD4C58DB69936535332A57A085937A2876A495
exchange.py CDFA31088A3A0DC36D01F321FEE6BA760B1474E5F89CD23617687CCA64A77376
model.py 166D06E2EF36108A3BCEF5DDC502B1A62A4FFAC83EE4705BEBF702BC08121ECE
plan.py 47A263E727CB52A519F1ED59E373799CADC670832AF024D2ABBCB160E3FE96AA
```
