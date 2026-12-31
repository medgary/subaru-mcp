# Gate Sprint 11 (C11-14)

Ворота проходят на машине владельца: в песочнице есть только Python 3.11, а
проект требует 3.12 и старше. Ожидаемый результат — ноль падений и ноль ошибок
сбора на обоих интерпретаторах, чистые `ruff`, `mypy` и `pip check`.

Интерпретаторы уже есть в проекте, новые окружения не создаются и зависимости не
переустанавливаются: обе целевые версии живут внутри `.venv`, поэтому `py -0p`
их не показывает. Так же проходили ворота Sprint 10.2 — 3859 passed на 3.13.2 и
на 3.12.12.

| Роль | Путь | Версия |
|---|---|---|
| Основной | `.\.venv\Scripts\python.exe` | 3.13.2 |
| Второй | `.\.venv\qa064\sdk\Scripts\python.exe` | 3.12.12 (Anaconda) |
| Резервный | `.\.venv\qa064\core\Scripts\python.exe` | 3.12.12 |

## 1. Забрать изменения

```powershell
cd C:\Users\Admin\PycharmProjects\subaru-mcp
git fetch origin arena/a31348d3-subaru-mcp
git checkout FETCH_HEAD -- src tests docs `
  SPRINT-11-GROUP-READ-START.md SPRINT-11-GROUP-READ-SDD.md `
  QA-03B-CHECKLIST.md SPRINT-11-GATE.md .gitignore
git status --short
```

Ожидаемо: в `git status` только изменённые и новые файлы этих путей, ветка не
переключена, `.venv` не тронут.

## 2. Проверить интерпретаторы и источник импорта

```powershell
$p = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$q = (Resolve-Path '.\.venv\qa064\sdk\Scripts\python.exe').Path
& $p -VV
& $q -VV
& $p -c "import subaru_mcp; print(subaru_mcp.__file__)"
& $q -c "import subaru_mcp; print(subaru_mcp.__file__)"
```

Ожидаемо: `3.13.2` и `3.12.12`, а путь импорта ведёт в
`...\subaru-mcp\src\subaru_mcp\__init__.py`. Если путь ведёт в `site-packages`
или в `qa064\core`, прогон недействителен: проверяется дерево, а не старая
установленная копия.

Каталоги `.venv312` и `.venv313` не нужны: если они остались после неудачных
попыток создать отдельные окружения, их можно удалить. `.gitignore` их уже
закрывает, в Git они не попадут.

## 3. Полный прогон на обеих версиях

`-W error` обязателен (предупреждения скрывают проблемы разбора),
`-p no:cacheprovider` — чтобы прогон ничего не писал в дерево.

```powershell
& $p -m pytest --collect-only -q | Select-Object -Last 1
& $p -m pytest -q -W error -p no:cacheprovider --tb=short 2>&1 |
  Tee-Object -FilePath gate-313.txt | Select-Object -Last 20
"pytest 3.13 exit $LASTEXITCODE"

& $q -m pytest --collect-only -q | Select-Object -Last 1
& $q -m pytest -q -W error -p no:cacheprovider --tb=short 2>&1 |
  Tee-Object -FilePath gate-312.txt | Select-Object -Last 20
"pytest 3.12 exit $LASTEXITCODE"
```

Ожидаемо: `0 failed`, `0 errors`, код возврата `0`, число `passed` равно числу
из `--collect-only` того же интерпретатора и не меньше 3859 линии Sprint 10.2
(плюс тесты Sprint 11). Числа на 3.13.2 и 3.12.12 должны совпасть между собой.

## 4. Инструменты

```powershell
& $p -m pip check
& $q -m pip check
& $p -m ruff format --check src tests docs tools
& $p -m ruff check .
& $p -m mypy src
& $p -m mypy --python-version 3.12 --python-executable $q src
git diff --check
git status --short
```

Ожидаемо:

* `pip check`: `No broken requirements found.` на обеих версиях;
* `ruff format --check src tests docs tools`: `... files already formatted`.
  Весь корень не проверяется намеренно: `HARDWARE-QA-02-CODEX-REVIEW.md` не
  проходит форматирование кодового блока с момента приёмки QA-02, это
  унаследованное замечание, а не Sprint 11. Второе ревью нашло это расхождение
  (P3-01) и предложило либо сузить проверку, либо закрепить версию `ruff`;
  выбрано третье: проверка `ruff check` оставлена на весь корень, а
  `tools/qa03a_probe.py` приведён к правилам (`datetime.UTC`, `TimeoutError`,
  снятый лишний `noqa`) — поведение инструмента не менялось;
* `ruff check .`: `All checks passed!` — на весь корень, включая `tools`;
* `mypy src`: `Success: no issues found in ... source files`;
* `mypy --python-version 3.12 --python-executable $q src`: то же самое для 3.12;
* `git diff --check`: пусто; `git status --short` — только ожидаемые файлы.

Прерванный `pip install` оставляет в корне каталог `pip-build-env-*` со
сгенерированным `sitecustomize.py`. Проектного кода в нём нет, но `ruff check .`
его видит и падает на нём. Поэтому:

* такие каталоги удаляются перед воротами:
  `Remove-Item -Recurse -Force .\pip-build-env-*`;
* в `pyproject.toml` добавлен `extend-exclude = ["pip-build-env-*"]`, чтобы
  повтор не зависел от того, прерывали ли установку. Это исключение
  сгенерированного кода pip, а не проектного: область `ruff check .` остаётся
  весь корень, включая `tools` (P3-01).

## 4a. Полученные свидетельства

Логи `gate-313.txt` и `gate-312.txt` от 31.12.2026, машина владельца:

| Прогон | Интерпретатор | Итог | Время |
|---|---|---|---|
| 3.13 | `.venv`, Python 3.13.2 | `4022 passed` | 266,88 с |
| 3.12 | `.venv\qa064\sdk`, Python 3.12.12 | `4022 passed` | 372,53 с |

Ни `failed`, ни `errors`, ни предупреждений в логах нет. Прирост к линии Sprint
10.2 (3859 passed) — 163 теста Sprint 11; числа на обеих версиях совпали, и оба
`--collect-only` дали те же 4022, то есть ни один тест не потерялся в прогоне.

Инструменты (3.13.2): `pip check` и `mypy src` чисты, `mypy --python-version 3.12
--python-executable` на 3.12.12 — 126 файлов без замечаний, `ruff format --check
src tests docs tools` — 435 файлов, `git diff --check` пуст. Единственный
пункт, `ruff check .`, падал на каталоге `pip-build-env-t2b7t_d4`, оставшемся от
прерванного `pip install` в `.venv313`; после удаления этого каталога и записи
`extend-exclude = ["pip-build-*"]` повтор дал `All checks passed!`. К коду
Sprint 11 замечание отношения не имело (подробности в §4).

`ruff format --check` и `ruff check .` выполнены на 3.13.2: это единственная
версия, где стоит `ruff` как инструмент ворот — так же было в 10.2; тесты же
прогнаны на обеих, что и требуется от R-17.

## 5. Что прислать

Только два файла `gate-312.txt` и `gate-313.txt` (в них последняя строка pytest и
итоги инструментов) либо последние двадцать строк каждого прогона. Файлы лежат
вне Git: `.gitignore` закрывает `gate-*.txt`, репозиторий публичный.

## 6. Результат ворот

| Проверка | 3.13.2 (`.venv`) | 3.12.12 (`qa064\sdk`) |
|---|---|---|
| Версия `-VV` | 3.13.2 | 3.12.12 |
| Путь импорта `subaru_mcp` | `src\subaru_mcp\__init__.py` | `src\subaru_mcp\__init__.py` |
| `pytest --collect-only` | 4022 | 4022 |
| `pytest` — passed | 4022 | 4022 |
| `pytest` — failed / errors | 0 / 0 | 0 / 0 |
| Код возврата `pytest` | 0 | 0 |
| `pip check` | No broken requirements | No broken requirements |
| `ruff format --check src tests docs tools` | 435 files already formatted | — |
| `ruff check .` | All checks passed! | — |
| `mypy src` | no issues, 126 файлов | — |
| `mypy --python-version 3.12` | no issues, 126 файлов | — |
| `git diff --check` | пусто | — |

Итог: **13 из 13 проверок чистые** на целевых версиях, падений и ошибок сбора
нет ни на 3.13.2, ни на 3.12.12. Технических препятствий к приёмке Sprint 11 не
осталось; решение ниже — за владельцем.

Решение владельца:

```
[ ] ворота пройдены        [ ] ворота пройдены с замечаниями        [ ] не пройдены
```

Замечания:

```

```

Подпись и дата: ______________________
