# Документация CloudCode

Переносной набор: локальная модель, шлюз LiteLLM и агенты (Claude Code, Cline CLI, Cursor/Grok). Агенты ходят только в LiteLLM. Официальные API регистрируются в LiteLLM. Страницы браузерных чатов подключает отдельный OpenAI-совместимый шлюз.

Старая схема репозитория, где Claude шёл в конвертер `:8765`, больше не действует.

| Документ | О чём |
|---|---|
| [quickstart.md](quickstart.md) | Запуск за минуту |
| [architecture.md](architecture.md) | Схема: агенты → LiteLLM → бэкенды |
| [gateway.md](gateway.md) | LiteLLM: вход агентов, keepalive, окно 32k |
| [browser-gateway.md](browser-gateway.md) | Браузерный шлюз как upstream, не вход агента |
| [launch.md](launch.md) | Лаунчеры, скрипты, `model.json` |
| [agents.md](agents.md) | Claude / Cline / Grok |
| [continuity.md](continuity.md) | SQLite ledger и хуки |
| [admin.md](admin.md) | Админка `/ui`, PostgreSQL, ключи |
| [providers.md](providers.md) | Официальные API и где брать ключи |
| [model.md](model.md) | Модель, VRAM/RAM, Vulkan/CUDA |
| [layout.md](layout.md) | Карта каталогов |
| [graphify.md](graphify.md) | Граф кода |
| [troubleshooting.md](troubleshooting.md) | Типичные сбои |

Корневые правила: [`../README.md`](../README.md), [`../AGENTS.md`](../AGENTS.md), [`../CLAUDE.md`](../CLAUDE.md).
