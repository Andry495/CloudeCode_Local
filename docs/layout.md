# Карта каталогов

```
cloudCode/
├── Start-CloudCode.bat / .ps1      # ярлык Claude
├── Start-Cline.bat                 # ярлык Cline
├── Start-CloudCode-Web.*           # прежний chat-bridge, мимо LiteLLM; в новой схеме не используется
├── serve-model.ps1                 # llama :8081
├── serve-gateway.ps1               # шлюз :8080 и админка /ui
├── Ensure-LiteLLMAdmin.ps1         # модели и ключи Claude/Cline в LiteLLM
├── serve-postgres.ps1              # portable PostgreSQL :5433
├── serve-bridge.ps1                # прежний chat-bridge
├── Install-PortableCline.ps1
├── model.json                      # alias, порты, ключ, сэмплинг
├── README.md                       # вход для человека
├── AGENTS.md / CLAUDE.md           # правила агентов
├── docs/                           # эта документация
├── .claude/settings.json           # проектные хуки (resume + graphify)
├── .cline/                         # rules + workflows Cline
├── bin/                            # graphify.cmd, MCP-обёртки
├── workspace/                      # пользовательские проекты + инфраструктура набора
│   ├── agent-memory/               # PROGRESS.md, resume-hook.js
│   ├── litellm/                    # callback, config.generated.yaml, UI админки, run_proxy_win.py
│   ├── anthropic-gateway/          # старый gateway.py, больше не слушает 8080
│   ├── chat-bridge/                # прежний Anthropic-мост на :8090
│   ├── model-status/
│   └── skill-catalog/
├── claude-home/                    # CLAUDE_CONFIG_DIR (не ~/.claude)
│   ├── settings.json / settings.local.json
│   ├── skills/                     # LEAN: cloudcode-continue, cloudcode-survey
│   ├── skills-ecc-full/            # архив ~318 ECC skills (hybrid)
│   ├── commands-ecc-full/          # архив slash-commands
│   └── LEAN_MODE.txt
├── runtime/                        # бинарники — не пересобирать без нужды
│   ├── node / python / claude
│   ├── llama-*
│   ├── cline / cline-home
│   ├── postgres / postgres-data    # portable PostgreSQL админки
│   ├── prisma-cache                # query engine и schema engine
│   └── model-profile.json          # пишется при старте
├── models/                         # GGUF
├── ecc/                            # Everything Claude Code (агенты, MCP-каталог)
├── graphify-out/                   # граф кода
├── templates/
├── downloads/                      # кэши npm и т.п.
└── home/                           # вспомогательный home runtime
```

## Корень vs workspace

| Зона | Назначение | Править? |
|---|---|---|
| Корень (`Start-*`, `serve-*`, `model.json`, …) | Инфраструктура набора | Да |
| `workspace/litellm`, `workspace/agent-memory` | Инфраструктура внутри workspace | Да |
| `workspace/<ваши приложения>` | Эксперименты пользователя | Да, сюда новое |
| `models/`, тяжёлый `runtime/` | Веса и бинарники | Только по явной просьбе |
| `claude-home/projects|sessions` | Секреты/сессии | Не трогать |

## Переносимость

- Нет зависимости от глобального Node / Python / Claude / `~/.claude`.
- `CLAUDE_CONFIG_DIR` → `claude-home`.
- `CLINE_DIR` → `runtime\cline-home`.
- После копирования на другой ПК `Start-CloudCode` сам чинит старые абсолютные пути (`.install-root`).
