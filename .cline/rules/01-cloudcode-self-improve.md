# Этот CloudCode — рабочий проект

Ты запущен из папки CloudCode. Её же можно и нужно улучшать.

Разрешено править:
- `Start-CloudCode.ps1`, `Start-CloudCode.bat`, `Start-Cline.bat`, `serve-model.ps1`, `serve-gateway.ps1`, `Install-PortableCline.ps1`
- `workspace/litellm/`, `workspace/model-profile.ps1`, `workspace/model-status/`
- адрес API только LiteLLM `:8080`; прежний `workspace/chat-bridge/` не является входом агента
- `model.json`, `README.md`, `CLAUDE.md`, `AGENTS.md`, `.cline/`
- шаблоны в `templates/`, навыки в `claude-home/skills/` которые относятся к этому набору

Новые пользовательские приложения и эксперименты клади в `workspace/`.

Не трогай без явной просьбы:
- `models/` (веса GGUF)
- `runtime/llama-*`, `runtime/claude`, `runtime/node`, `runtime/python` (бинарники)
- секреты и сессии в `claude-home/projects/`, `claude-home/sessions/`

Перед правками кода смотри `graphify-out/` через `bin\graphify.cmd query/path/explain`. После правок кода: `.\bin\graphify.cmd update .`.

Не начинай с рекурсивного листинга папки — см. `03-context-hygiene.md`.
