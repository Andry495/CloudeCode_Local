# Graphify

В наборе есть knowledge graph кода: `graphify-out/` (узлы, сообщества, связи между файлами).

CLI: `.\bin\graphify.cmd` (на PATH после `Start-CloudCode`).

## Когда что вызывать

| Задача | Команда |
|---|---|
| Вопрос по коду / архитектуре | `graphify query "…"` **до** первого grep/read |
| Связь A ↔ B | `graphify path "A" "B"` |
| Понятие | `graphify explain "…"` |
| После правок кода | `graphify update .` (AST-only, без API) |
| Широкий обзор | `graphify-out/GRAPH_REPORT.md` или wiki, если есть |

Правила продублированы в `CLAUDE.md` / `AGENTS.md`. В промпт субагентов, которые исследуют код, тоже класть «сначала graphify».

## Хуки

В `.claude/settings.json`:

- PreToolUse `Bash|Grep` → `graphify hook-guard search`
- PreToolUse `Read|Glob` → `graphify hook-guard read`
- SessionStart `compact` → `graphify hook-guard compact`

Они подталкивают агента к графу вместо слепого обхода дерева.

## Артефакты

- `graphify-out/graph.json` — полный граф (при rebuild большой diff ожидаем)
- `graphify-out/graph.html` — визуализация (на больших графах — агрегат сообществ)
- `graphify-out/GRAPH_REPORT.md` — текстовый отчёт
- кэш AST в `graphify-out/cache/`

Не предлагать «пропустить rebuild графа» как оптимизацию PR: полный rewrite `graph.json` — норма.
