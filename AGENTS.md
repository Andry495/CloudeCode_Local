# CloudCode — агенты правят этот же проект

Docs: `docs/README.md`. Журнал: `bin\ledger.cmd`.
Стартовый промпт (Claude + Cline): `workspace/agent-memory/lean-system-prompt.md`.

## Автомаршрут

- Обзор/модернизация/драйвер/движок → survey (ledger + graphify), без вопроса «какой скил?»
- Продолжить → `bin\ledger.cmd status --compact` + continue

## Границы

Агенты ходят только в LiteLLM. Править можно: лаунчеры, шлюз LiteLLM (workspace/litellm, serve-gateway.ps1), model.json, docs, .cline/, workspace/agent-memory.
Не трогать без просьбы: `models/`, тяжёлый `runtime/`.

Hybrid: `CLAUDE_CONFIG_DIR=claude-home-lean`, Claude AgentFit (`hooks-slim` на 32k, без `--bare` пока влезает), Cline `-s` lean prompt.
