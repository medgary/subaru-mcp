# Subaru MCP Diagnostics

Версия документации 0.1-draft · 23.12.2026 · Private (личное использование).

Цель: сбор диагностической телеметрии Subaru Impreza WRX 2008 через Wi-Fi ELM327 и последующий анализ P0304. Двигатель EJ205/EJ255 пока не установлен. Проект не управляет автомобилем и не заменяет механическую диагностику.

## Установка документации
Распакуйте архив в `C:\Users\Admin\PycharmProjects\subaru-mcp`, сохранив существующие `.venv` и `references`. Если файлы уже существуют, сравните их перед заменой. В PowerShell:

```powershell
 git status --short
 git -C references/pySSM2 rev-parse HEAD
 git -C references/subaru-ssm-dashboard rev-parse HEAD
 git check-ignore references/ .venv/ logs/
```

Если корневой Git не создан, выполните `git init` в корне и повторите проверку. Не добавляйте вложенные репозитории в индекс. Коммит только после согласования.

Читайте SPEC.md, ROADMAP.md, затем docs/research/reference-analysis.md. На этом этапе нет исполняемого кода, зависимостей или подключения к ЭБУ. Лицензия нового кода не выбрана; Private означает режим использования, а не замену лицензий источников.
