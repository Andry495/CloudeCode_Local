# Документация CloudCode

Переносной набор: локальная модель, шлюз LiteLLM и агенты (Claude Code, Cline CLI, Cursor/Grok). Claude и Cline ходят только в LiteLLM. Подключение Cursor описано отдельно и пока не включено. Официальные API регистрируются в LiteLLM. Страницы браузерных чатов подключает отдельный OpenAI-совместимый шлюз.

Старая схема репозитория, где Claude шёл в конвертер `:8765`, больше не действует.

| Документ | О чём |
|---|---|
| [quickstart.md](quickstart.md) | Запуск за минуту |
| [architecture.md](architecture.md) | Схема: агенты → LiteLLM → бэкенды |
| [gateway.md](gateway.md) | LiteLLM: вход агентов, keepalive, живое окно и протокол для агентов |
| [context.md](context.md) | llama `-c`, declared Claude, autocompact, Cloud.ru/Sber окна |
| [browser-gateway.md](browser-gateway.md) | Браузерный шлюз как upstream, не вход агента |
| [launch.md](launch.md) | Лаунчеры, скрипты, `model.json` |
| [remote.md](remote.md) | Хост модели, клиентский `route.json`, LAN и страница модели |
| [agents.md](agents.md) | Claude / Cline / Grok |
| [cursor.md](cursor.md) | Как направить Cursor и терминальный grok на LiteLLM |
| [continuity.md](continuity.md) | SQLite ledger и хуки |
| [admin.md](admin.md) | Админка `/ui`, PostgreSQL, ключи |
| [providers.md](providers.md) | Официальные API и где брать ключи |
| [model.md](model.md) | Модель, VRAM/RAM, Vulkan/CUDA |
| [layout.md](layout.md) | Карта каталогов |
| [graphify.md](graphify.md) | Граф кода |
| [troubleshooting.md](troubleshooting.md) | Типичные сбои |

Корневые правила: [`../README.md`](../README.md), [`../AGENTS.md`](../AGENTS.md), [`../CLAUDE.md`](../CLAUDE.md).
