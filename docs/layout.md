# Карта каталогов

```
cloudCode/
├── Start-CloudCode.bat / .ps1      # ярлык Claude
├── Start-Cline.bat                 # ярлык Cline
├── Start-ModelHost.bat             # только модель
├── Start-LiteLLMHost.bat           # только LiteLLM
├── route.json                      # только на клиенте, в git не входит
├── route.json.example              # образец клиентского маршрута
├── Start-CloudCode-Web.*           # прежний chat-bridge, мимо LiteLLM; в новой схеме не используется
├── serve-model.ps1                 # llama :8081
├── serve-gateway.ps1               # шлюз :8080 и админка /ui
├── Ensure-PortableRuntime.ps1      # доставка Node, Python-пакетов, PostgreSQL в runtime\
├── Select-LocalModel.ps1           # выбор GGUF под RAM, VRAM и CPU
├── models.catalog.json             # пороги железа для файлов в models\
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
├── bin/                            # graphify.cmd, ledger.cmd, sync-agent-window.cmd, MCP-обёртки
├── workspace/                      # пользовательские проекты + инфраструктура набора
│   ├── agent-memory/               # ledger, lean-hooks, litellm-window.js, window-protocol-hook.js
│   ├── Fit-AgentContext.ps1        # режим агента, declared Claude, порог compact
│   ├── model-profile.ps1           # план VRAM и live n_ctx
│   ├── Sync-AgentWindow.ps1        # объявленное окно агента из протокола LiteLLM
│   ├── Watch-AgentWindow.ps1       # следит за сменой окна и перезапускает агента
│   ├── Ensure-LeanConfigDir.ps1    # CLAUDE_CONFIG_DIR в claude-home-lean
│   ├── litellm/                    # callback окна, config.generated.yaml, UI админки, run_proxy_win.py
│   ├── anthropic-gateway/          # старый gateway.py, больше не слушает 8080
│   ├── chat-bridge/                # прежний Anthropic-мост на :8090
│   ├── model-status/               # страница модели, сборщик нагрузки и истории графиков
│   └── skill-catalog/
├── claude-home-lean/               # CLAUDE_CONFIG_DIR на hybrid/tight
├── claude-home/                    # полный ECC; на hybrid не используется как config dir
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
│   ├── listen-lan                  # если файл есть, 8080 и 8081 слушаются в LAN
│   ├── model-page/                 # страница, лог, host.json, history.jsonl
│   ├── model-profile.json          # Context, ClaudeDeclaredContext, CompactAtTokens
│   ├── agent-window.json           # declared/fit из протокола LiteLLM
│   ├── cloud-route.json            # есть, когда primary — Cloud.ru
│   └── agent-context-fit.txt       # отчёт AgentFit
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
- `CLAUDE_CONFIG_DIR` → `claude-home-lean` на hybrid/tight, иначе `claude-home`.
- `CLINE_DIR` → `runtime\cline-home`.
- После копирования на другой ПК `Start-CloudCode` сам чинит старые абсолютные пути (`.install-root`).
- Если в `runtime\` нет Node, pip, LiteLLM или PostgreSQL, `Start-CloudCode` вызывает `Ensure-PortableRuntime.ps1` и кладёт их в эту же папку.
- Перед стартом модели `Select-LocalModel.ps1` выбирает GGUF из `models/` под RAM, VRAM и CPU.
