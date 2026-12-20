---
name: cloudcode-survey
description: "AUTO when user asks to look at / analyze / modernize / optimize the CloudCode project, engine, agents, or driver without naming a skill. Staged full-kit survey via graphify + ledger zones — never dump the whole tree. Russian triggers: посмотри проект, разбери, модернизируй, оптимизируй, как устроен, перепиши драйвер/движок."
---

# Survey CloudCode (полный анализ по частям)

Пользователь скил **не называет** — ты включаешь этот режим сам по смыслу запроса.

Цель — **охватить весь набор**, но не за один tool-call. Локальное окно ~32k: один проход = одна зона + запись в ledger. Между сессиями — `bin\ledger.cmd status`.

**Жёстко:** Read только с `limit<=120` (+ `offset` для продолжения). Не читать целиком `ecc/ecc2/src/main.rs` (~450KB) — это не драйвер CloudCode. Драйвер/движок kit = `model-profile` / `serve-model` / gateway / GPU hybrid.

## Когда включать (автоматически)

- Любой широкий разбор/модернизация/оптимизация набора, движка, агентов
- «Посмотри проект», «как устроен», «что улучшить»
- После `/clear`, если задача всё ещё про обзор проекта

## Фаза 0 — каркас (всегда первым)

1. `bin\ledger.cmd status --compact`
2. `bin\ledger.cmd search "survey"` — нет ли уже открытого обследования
3. Прочитай только:
   - `docs/README.md` (оглавление)
   - `AGENTS.md` / `CLAUDE.md` (границы правок)
4. Если нет открытого survey-плана — создай next-пункты (по одному на зону):

```bat
bin\ledger.cmd add next "survey: архитектура портов/шлюз (docs/architecture + LiteLLM)"
bin\ledger.cmd add next "survey: модель/hybrid профиль (model-profile + serve-model)"
bin\ledger.cmd add next "survey: агенты Claude/Cline/хуки (.claude + .cline + resume-hook)"
bin\ledger.cmd add next "survey: ledger/continuity (agent-memory)"
bin\ledger.cmd add next "survey: graphify/MCP/docs пробелы"
bin\ledger.cmd add next "survey: сводка модернизации → decision + приоритизированные next"
```

Свяжи их с целью: после создания можно `bin\ledger.cmd link <id> <id> --rel part-of`.

## Фаза 1 — зоны (один next = один проход)

Для **текущего** survey-next:

1. `graphify query "<вопрос по зоне>"` — не Grep по всему репо
2. При необходимости `graphify path "A" "B"` / `graphify explain "…"`
3. Открой **2–5 конкретных файлов** — каждый Read с **limit≤120** (и offset при необходимости); пути из графа или docs
4. Одноуровневый листинг каталога зоны — можно; `-Recurse` — нельзя
5. `graphify query` всегда с `--budget 800` (не тащить сотни узлов)
6. Запиши выводы компактно:

```bat
bin\ledger.cmd add note "survey/<зона>: <вывод в 1–3 предложения>" --body "файлы: …; риск: …; идея: …"
bin\ledger.cmd done <id-этого-survey-next>
```

Не начинай следующий survey-next в том же ходе, если контекст уже > ~60% окна — лучше `done` + пауза / новая сессия.

## Фаза 2 — сводка модернизации

Когда все survey-next закрыты:

1. `bin\ledger.cmd search "survey/"`
2. Сформулируй 3–7 приоритетов
3. Зафиксируй:

```bat
bin\ledger.cmd add decision "модернизация: <краткий план>"
bin\ledger.cmd add next "modernize: <первый конкретный шаг>"
bin\ledger.cmd add next "modernize: <второй шаг>"
```

Покажи пользователю сводку (коротко) и жди подтверждения перед крупными правками.

## Карта зон CloudCode (что считать «всем проектом»)

| Зона | С чего начать |
|---|---|
| Запуск | `docs/launch.md`, `Start-CloudCode.ps1` |
| Модель | `docs/model.md`, `workspace/model-profile.ps1`, `serve-model.ps1` |
| Шлюз | docs/gateway.md, workspace/litellm/cloudcode_hooks.py, serve-gateway.ps1 |
| Агенты | `docs/agents.md`, `.claude/settings.json`, `.cline/rules/` |
| Память | `docs/continuity.md`, `workspace/agent-memory/` |
| Граф/MCP | `docs/graphify.md`, `.mcp.json`, `bin/` |
| Документация | `docs/`, `README.md` |

`runtime/`, `models/`, `node_modules/`, веса — **не сканировать** (бинарники/вендор).

## Антипаттерны

- `Get-ChildItem -Recurse` / `tree` / «выведи все файлы workspace»
- Read без limit / limit>120 / целый `ecc/ecc2/src/main.rs` или другие ≫80KB файлы
- Путать ECC (`ecc/ecc2`) с драйвером CloudCode (llama/hybrid/gateway)
- Читать пачкой `claude-home/rules/ecc/common/*.md`
- Пихать весь GRAPH_REPORT.md / graph.json в чат — только query/path/explain
- Модернизировать всё сразу без decision + согласованных next

## Связь с cloudcode-continue

Survey **создаёт** план в ledger. Continue **выполняет** modernize-next по одному после рестартов. Не смешивай: сначала закрыть survey-сводку, потом кодить.
