# Журнал CloudCode

Сгенерировано из `ledger.sqlite` (`bin\ledger.cmd export-md`). Источник правды — SQLite; этот файл — slim-вид для хуков и людей.

## Цель

Сделать переносной CloudCode устойчивым на локальной модели: модель и шлюз раздельно, keepalive, агенты (Claude/Cline) правят этот же набор и не теряют контекст между перезапусками; на hybrid GPU (3060 Ti) — выше util и меньше autocompact thrashing.

## Сделано

- [x] Выбрать движок и переписать Modularis с Unity на новый
- [x] modernize Modularis: fix GameWorld.cs - use ContentCatalog not Content, add missing RoleCatalog/VehicleCatalog/PersonalityCatalog/SoilCatalog properties
- [x] Закрыть Claude; Start-CloudCode.bat claude; повторить анализ Modularis без thrashing
- [x] Закрыть Claude; Start-CloudCode.bat claude; лог AgentFit mode=hooks-slim; без --bare
- [x] Закрыть старый Claude; Start-CloudCode.bat claude; проверить AgentFit и что окно Claude = окно сервера 32768
- [x] Start-CloudCode.bat claude — в логе AgentFit mode=bare-slim; первый промпт без Context limit
- [x] User Start-CloudCode.bat claude — look for AgentFit mode=hooks-slim; survey prompt must not Context limit
- [x] Interactive Claude with hygiene hooks: staged survey zone model-profile only
- [x] User relaunches Start-CloudCode.bat claude (hygiene hooks ON); continue staged survey of model-profile/serve-model only
- [x] Interactive Start-CloudCode.bat claude/cline session; then staged survey driver/engine via ledger+graphify
- [x] Закрыть старый Claude → Start-CloudCode.bat claude; в консоли строка Claude: --bare; первое сообщение без Context limit
- [x] User must Start-CloudCode.bat claude and confirm console shows Claude: --bare
- [x] User: full restart Start-CloudCode.bat claude — must print CLAUDE_CONFIG_DIR=claude-home-lean; then ask to survey project
- [x] After /clear: run cloudcode-survey for modernization (zones via ledger+graphify)
- [x] On full review/modernize request: run cloudcode-survey and create survey: next items per zone
- [x] При необходимости связать шаги: bin\ledger.cmd link <id> <id> и ledger graph
- [x] Агенты читают bin\ledger.cmd status / search, не раздувают PROGRESS.md
- [x] Убедиться, что модель жива (кэш ~3200 МиБ, без OOM) и Cline без обязательного ClinePass.
- [x] В агенте `/clear` или новая сессия — не листить `workspace -Recurse`; идти с `PROGRESS.md`.
- [x] Гигиена контекста: запрет Recurse-листингов (правила + PreToolUse `tool-hygiene-hook.js`); старт с PROGRESS.md
- [x] Хуки: forward-slash пути; compact → slim-журнал; Slim ECC; ClinePass off
- [x] Hybrid-профиль 3060 Ti (безопасный): moe-cache ~3.2 ГБ (не 6.1 — OOM), Claude 24576, сервер 32768, fit 1536, CpuShare 0.25
- [x] Документация в `docs/`
- [x] Общий журнал + скил/хуки/workflow продолжения
- [x] Правила самоулучшения: `AGENTS.md`, `CLAUDE.md`, `.cline/rules/`
- [x] Cline CLI в `runtime\cline`, конфиг в `runtime\cline-home`, workspace trusted
- [x] Переключатель агента: Claude Code / Cline CLI (без VS Code)
- [x] Таймауты Claude Code сняты; SSE keepalive в модели и шлюзе
- [x] Конвертация команд Claude → llama, safeguards для auto mode
- [x] Модель на 8081, шлюз Anthropic/OpenAI на 8080, отдельные окна и метрики

## Следующий шаг

1. 59b: Survey Core subdirs (Agents, Entities, Fields, Networks, Save, Simulation, World, Content) — find Unity-only vs Godot coverage
2. 67: Port Unity-only rendering features to Godot — add missing camera controls (WASD, F1/F2 underground, F3 overlay toggle, H HUD, Esc menu), selection raycasting, zoom Y-axis fix

## В работе

- (пусто)

## Блокеры

- (нет)

## Решения

- Cline = CLI, не VS Code.
- Hybrid: режем контекст (thrashing) и слегка поднимаем moe-cache; резерв VRAM ≥4.8 ГБ обязателен.
- ECC SessionStart на hybrid выключен.
- Bash-хуки только с `/` в путях.
- Контекст работ — portable SQLite FTS (ledger.sqlite), PROGRESS.md только export; не растущий markdown и не внешняя БД
- Full analysis = skill cloudcode-survey (zones+graphify+notes); continue runs modernize-next
- Local profile: ECC_HOOK_PROFILE=minimal GATEGUARD off; ECC common rules stubbed; ClaudeContext must stay below llama -c
- User never picks skills: UserPromptSubmit prompt-route-hook + AGENTS/CLAUDE auto-route to survey|continue
- LEAN claude-home: archive 318 ECC skills; keep cloudcode-*; ClaudeContext 28672; ECC_HOOKS_ENABLED false — fixes context limit right after /clear
- Hybrid uses CLAUDE_CONFIG_DIR=claude-home-lean (no ECC hooks/skills); llama -c 40960 Claude 32768; MCP only filesystem
- Схема: агенты и API только через LiteLLM, браузерный шлюз как upstream
- Релиз в CloudeCode_Local: исходники и docs без models, runtime, сессий и ключей агентов. Незавершённый browser-gateway в релиз не входит.

## Как обновлять

Не правьте этот файл вручную как единственный источник. Используйте:

```bat
bin\ledger.cmd status
bin\ledger.cmd add next "следующий пункт"
bin\ledger.cmd done <id>
bin\ledger.cmd search "слово"
bin\ledger.cmd export-md
```
