# Контекст между перезапусками

Агенты должны работать **последовательно** и не начинать с нуля после рестарта.

## Источник правды: SQLite ledger (portable)

| Файл | Роль |
|---|---|
| `workspace/agent-memory/ledger.sqlite` | **Источник правды** — задачи, решения, события, FTS-поиск |
| `workspace/agent-memory/PROGRESS.md` | Slim-выгрузка для людей и хуков (`export-md`) |
| `bin/ledger.cmd` | CLI без установки (stdlib sqlite3 в `runtime\python`) |

Не вести длинную историю только в markdown: файл растёт, поиск тяжелеет, compact thrashing усиливается. Пишите в БД, в контекст агента кладите **status --compact** или результат **search**.

### Команды

```bat
bin\ledger.cmd status --compact
bin\ledger.cmd add next "пункт"
bin\ledger.cmd add decision "решение"
bin\ledger.cmd done 12
bin\ledger.cmd search "hybrid"
bin\ledger.cmd link 12 15 --rel solves
bin\ledger.cmd graph
bin\ledger.cmd export-md
bin\ledger.cmd import-md --replace
```

Связи `link` / `graph` — мини-граф **работ** (не путать с graphify по коду).

MCP `memory` (`claude-home/memory.json`) — отдельное хранилище фактов ECC; рабочий журнал CloudCode — **ledger.sqlite**.

## Claude Code

Хуки SessionStart / PreCompact / Stop → `resume-hook.js` → `ledger.py status --compact` (не весь markdown).

Скил: `cloudcode-continue`.

## Cline / Grok

Правила: `.cline/rules/02-progress-ledger.md`, `03-context-hygiene.md`, `AGENTS.md`.

Старт: `bin\ledger.cmd status --compact`, не `Get-ChildItem -Recurse`.

## Полный анализ проекта (survey)

Нужно понять набор целиком и что модернизировать — это **не** dump дерева. Пользователь **не выбирает скил**: хук `UserPromptSubmit` (`prompt-route-hook.js`) и правила `AGENTS.md` / `.cline/rules/04-auto-route.md` сами направляют агента.

Скил: `claude-home/skills/cloudcode-survey/SKILL.md`  
Workflow Cline: `.cline/workflows/survey-cloudcode.md`

Агент сам дробит работу:

1. Создаёт `survey:` next по зонам (запуск, модель, шлюз, агенты, ledger, graphify/docs).
2. За проход закрывает **одну** зону: graphify → 2–5 файлов → `add note` → `done`.
3. В конце — `decision` + очередь `modernize:`.
4. Дальше обычный continue по modernize-next между рестартами.

Так «полный анализ» накапливается в SQLite, а чат остаётся узким.

## Минимальный цикл (уже есть план)

```
status --compact → взять id из «Следующий шаг»
→ сделать и проверить
→ ledger done <id>  /  add next "…"
→ export-md (обычно сами done/add)
```
