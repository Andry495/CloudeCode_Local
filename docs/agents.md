# Агенты

Все три варианта работают с **этой же папкой** как с репозиторием. API агента — только LiteLLM на `http://127.0.0.1:8080`. Браузерный шлюз, когда появится, будет upstream LiteLLM, не адресом агента.

| Агент | Как запустить | Куда ходит API | Правила |
|---|---|---|---|
| **Claude Code** | `Start-CloudCode.bat` | Anthropic → `http://127.0.0.1:8080` | `CLAUDE.md`, `.claude/settings.json`, ECC в `claude-home` |
| **Cline CLI** | `Start-Cline.bat` | OpenAI Compatible → `http://127.0.0.1:8080/v1` | `AGENTS.md`, `.cline/rules/`, workflow `continue-cloudcode` |
| **Cursor / Grok** | Открыть папку как workspace | Тот же LiteLLM, если агент направлен на шлюз | `AGENTS.md`, `CLAUDE.md`, журнал |

Cline = **терминальный CLI**, не расширение VS Code. VS Code в набор не кладётся.

## Самоулучшение набора

Разрешено править инфраструктуру корня:

- `Start-*.ps1`, `serve-*.ps1`, `Install-PortableCline.ps1`
- `workspace/litellm/`, `workspace/model-profile.ps1`, `workspace/model-status/`, `workspace/chat-bridge/`
- `model.json`, `README.md`, `docs/`, `CLAUDE.md`, `AGENTS.md`, `.cline/`, `.claude/`
- навыки набора в `claude-home/skills/` (например `cloudcode-continue`)

Новые пользовательские приложения и эксперименты — только в `workspace/`.

**Не трогать без явной просьбы:**

- `models/` (GGUF)
- тяжёлый `runtime/` (llama, node, python, claude, веса окружения)
- секреты/сессии в `claude-home/projects/`, `claude-home/sessions/`

Файлы правил:

- `AGENTS.md` — для всех агентов
- `CLAUDE.md` — Portable CloudCode + graphify + resume
- `.cline/rules/01-cloudcode-self-improve.md`
- `.cline/rules/02-progress-ledger.md`

## Контекст между сессиями

История чата при новом запуске пропадает. Общий источник правды:

→ [continuity.md](continuity.md) — `PROGRESS.md`, хуки, скил, workflow.
