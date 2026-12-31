# Gate Sprint 11 (C11-14)

Ворота проходят на машине владельца: в песочнице есть только Python 3.11, а
проект требует 3.12 и старше. Ожидаемый результат — ноль падений и ноль ошибок
сбора на обоих интерпретаторах, чистые `ruff`, `mypy` и `pip check`.

## 1. Забрать изменения

```powershell
cd C:\Users\Admin\PycharmProjects\subaru-mcp
git fetch origin arena/a31348d3-subaru-mcp
git checkout FETCH_HEAD -- src tests docs `
  SPRINT-11-GROUP-READ-START.md SPRINT-11-GROUP-READ-SDD.md `
  QA-03B-CHECKLIST.md SPRINT-11-GATE.md ROADMAP.md pyproject.toml
git status --short
```

Ожидаемо: в `git status` только изменённые и новые файлы этих путей, ветка не
переключена, `.venv` не тронут.

## 2. Проверить, что оба интерпретатора есть

```powershell
py -3.12 --version
py -3.13 --version
```

Ожидаемо: `Python 3.12.x` и `Python 3.13.x`. Если какой-то версии нет — второй
прогон откладывается, а не подменяется версией 3.11.

## 3. Прогон на 3.12

```powershell
py -3.12 -m venv .venv312
.\.venv312\Scripts\python -m pip install -q -U pip
.\.venv312\Scripts\python -m pip install -q -e ".[dev]"
.\.venv312\Scripts\python -m pytest -q 2>&1 | Tee-Object -FilePath gate-312.txt
.\.venv312\Scripts\python -m ruff format --check src tests docs tools
.\.venv312\Scripts\python -m ruff check .
.\.venv312\Scripts\python -m mypy src
.\.venv312\Scripts\python -m pip check
```

Ожидаемо:

* `pytest`: `0 failed, 0 errors`; число `passed` больше 3859 из Gate Sprint 10.2
  на число тестов QA-03A и 88 новых тестов Sprint 11;
* `ruff format --check src tests docs tools`: `... files already formatted`.
  Весь корень не проверяется намеренно: `HARDWARE-QA-02-CODEX-REVIEW.md` не
  проходит форматирование кодового блока с момента приёмки QA-02, это
  унаследованное замечание, а не Sprint 11. Второе ревью нашло это расхождение
  (P3-01) и предложило либо сузить и проверку, либо закрепить версию `ruff`;
  выбрано третье: проверка `ruff check` оставлена на весь корень, а
  `tools/qa03a_probe.py` приведён к правилам (`datetime.UTC`, `TimeoutError`,
  снятый лишний `noqa`) — поведение инструмента не менялось;
* `ruff check .`: `All checks passed!` — на весь корень, включая `tools`;
* `mypy src`: `Success: no issues found in ... source files`;
* `pip check`: `No broken requirements found.`.

## 4. Прогон на 3.13

```powershell
py -3.13 -m venv .venv313
.\.venv313\Scripts\python -m pip install -q -U pip
.\.venv313\Scripts\python -m pip install -q -e ".[dev]"
.\.venv313\Scripts\python -m pytest -q 2>&1 | Tee-Object -FilePath gate-313.txt
.\.venv313\Scripts\python -m ruff format --check src tests docs tools
.\.venv313\Scripts\python -m ruff check .
.\.venv313\Scripts\python -m mypy src
.\.venv313\Scripts\python -m pip check
```

Ожидаемо то же, что в разделе 3.

## 5. Что прислать

Только два файла `gate-312.txt` и `gate-313.txt` (в них последняя строка pytest и
итоги инструментов) либо последние двадцать строк каждого прогона. Файлы лежат
вне Git: в репозиторий попадает результат, а не логи.

## 6. Результат ворот

| Проверка | 3.12 | 3.13 |
|---|---|---|
| `pytest` — passed |  |  |
| `pytest` — failed / errors |  |  |
| `ruff format --check` |  |  |
| `ruff check` |  |  |
| `mypy src` |  |  |
| `pip check` |  |  |

Решение владельца:

```
[ ] ворота пройдены        [ ] ворота пройдены с замечаниями        [ ] не пройдены
```

Замечания:

```

```

Подпись и дата: ______________________
