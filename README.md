# Переносной CloudCode

Запуск Claude: двойной щелчок по `Start-CloudCode.bat`. Запуск Cline: `Start-Cline.bat`.

Сборка лежит целиком здесь. На другом Windows 64-bit достаточно скопировать папку и снова запустить батник. Node, Python, Claude и Ollama в систему ставить не нужно. После копирования скрипт сам переписывает старые пути. Если в `runtime\` нет Node, LiteLLM или PostgreSQL, первый запуск скачает их в папку проекта.

Репозиторий: [Andry495/CloudeCode_Local](https://github.com/Andry495/CloudeCode_Local). В git лежит исходный набор. Веса `models/` и бинарники `runtime/` копируются вместе с папкой и в репозиторий не входят.

## Схема

Claude и Cline ходят только в LiteLLM. Cursor можно направить туда же отдельной моделью: окну нужен публичный адрес шлюза, терминальному `grok` достаточно localhost. Сейчас это не включено, см. [docs/cursor.md](docs/cursor.md). Локальная модель, сетевой сервер и официальный API провайдера регистрируются в LiteLLM. Браузерный чат без API ключа LiteLLM напрямую не вызывает: его подключает отдельный OpenAI-совместимый шлюз, а агент этот шлюз не видит.

```mermaid
flowchart LR
  Claude["Claude Code"] -->|"Anthropic /v1/messages"| LiteLLM["LiteLLM :8080"]
  Cline["Cline CLI"] -->|"OpenAI /v1/chat/completions"| LiteLLM
  Other["Другие агенты"] --> LiteLLM
  LiteLLM --> Admin["Админка /ui<br/>модели, ключи, журналы"]
  LiteLLM --> Local["llama-server :8081<br/>локальная Qwen"]
  LiteLLM --> Net["Сетевая модель<br/>OpenAI-совместимый API"]
  LiteLLM --> Api["Официальный API провайдера"]
  LiteLLM --> BrowserGw["Браузерный шлюз<br/>OpenAI upstream"]
  BrowserGw --> Pages["Страницы чатов<br/>DeepSeek, Alice, GigaChat"]
  BrowserGw --> BrowserUi["Своя страница<br/>настройки и мониторинг"]
```

Claude всегда смотрит только на шлюз (`ANTHROPIC_BASE_URL`). Шлюз вызывает выбранную модель и возвращает ответ в формате клиента. Активный бэкенд хранится в LiteLLM и читается на каждом запросе, поэтому модель переключают в админке `/ui`, а не в настройках агента.

Подробно: [docs/architecture.md](docs/architecture.md), [docs/browser-gateway.md](docs/browser-gateway.md), [docs/gateway.md](docs/gateway.md).

Сейчас в этом релизе рабочий путь уже такой: Claude и Cline идут в LiteLLM `:8080`, локальная модель — `llama-server` `:8081`. Браузерный шлюз в этой схеме ещё не поднят: старый `Start-CloudCode-Web` направляет Claude на прежний chat-bridge и в правильной схеме не используется. Переписывание этого шлюза — следующий шаг после документации.

## Документация

Полное описание — в [`docs/`](docs/README.md):

| Раздел | |
|---|---|
| [Быстрый старт](docs/quickstart.md) | Запуск и проверка портов |
| [Архитектура](docs/architecture.md) | LiteLLM, бэкенды, порты |
| [Шлюз LiteLLM](docs/gateway.md) | Вход агентов, конвертация, keepalive, протокол окна |
| [Окно и compact](docs/context.md) | llama 32k, declared Claude, autocompact, Cloud.ru/Sber |
| [Cursor](docs/cursor.md) | Отдельная модель в Cursor и условие публичного адреса |
| [Браузерный шлюз](docs/browser-gateway.md) | Страницы чатов как upstream LiteLLM |
| [Запуск и скрипты](docs/launch.md) | Лаунчеры, `model.json`, env |
| [Хост и клиент](docs/remote.md) | idea2, `route.json`, LAN, страница модели |
| [Агенты](docs/agents.md) | Claude / Cline / Grok |
| [Контекст между сессиями](docs/continuity.md) | ledger, хуки, скилы |
| [Модель](docs/model.md) | VRAM/RAM, Vulkan/CUDA |
| [Карта каталогов](docs/layout.md) | Что где лежит |
| [Админка](docs/admin.md) | `/ui`, ключи, PostgreSQL |
| [Провайдеры](docs/providers.md) | Официальные API и ключи |
| [Graphify](docs/graphify.md) | Граф кода |
| [Сбои](docs/troubleshooting.md) | Типичные проблемы |

Правила для агентов: [`AGENTS.md`](AGENTS.md), [`CLAUDE.md`](CLAUDE.md). Журнал работ: [`workspace/agent-memory/PROGRESS.md`](workspace/agent-memory/PROGRESS.md).

## Кратко

- **Модель** http://127.0.0.1:8081/ и **шлюз** http://127.0.0.1:8080/ — два окна. Агенты ходят только в шлюз. При `runtime\listen-lan` оба адреса открываются по имени ПК в сети. На хосте idea2 это http://idea2:8081/ и http://idea2:8080/. Страница модели показывает графики нагрузки и хранит их до суток.
- Клиентский ПК кладёт `route.json` и запускает только агента. Модель и LiteLLM остаются на хосте. Образец: `route.json.example`.
- Claude → Anthropic API LiteLLM. Cline CLI → OpenAI Compatible `http://127.0.0.1:8080/v1`. IDE в поставку не входит.
- Админка LiteLLM: `/ui`. База — portable PostgreSQL на `5433`. Ключи агентов выдаёт сам запуск: `cloudcode-claude` и `cloudcode-cline`.
- Официальный API провайдера добавляется в LiteLLM. Пароль страницы чата в LiteLLM не кладётся.
- Пока llama считает, ping каждые 5 с на модели и до 10 с на LiteLLM.
- На 32k llama Claude получает declared 43720, compact около 26624. Cline видит окно сервера. На Cloud.ru/Sber окно агента берётся из `GET /v1/models`. Схема: [docs/context.md](docs/context.md).
- Между перезапусками контекст держит `workspace/agent-memory/ledger.sqlite` (`bin\ledger.cmd status|search`). `PROGRESS.md` только выгрузка.
- Graphify: `graphify query` до поиска по коду; после правок — `graphify update .`.
- Свои приложения — в `workspace/`.

## Что внутри

- Claude Code + Everything Claude Code в `claude-home`
- Портативный Cline CLI в `runtime\cline` (`Install-PortableCline.ps1`)
- Graphify → `graphify-out`
- Локальные MCP без ключей: memory, sequential-thinking, filesystem, context7, playwright
- Модель: Qwen3.6-35B-A3B Uncensored (HauhauCS Aggressive), IQ4_XS

## Модель и этот компьютер

Видеокарта GTX 1060 6 ГБ не вмещает файл (~17 ГБ): веса в RAM, карта держит горячий кусок экспертов. На 32 ГБ RAM нужно ~20 ГБ свободно. Карта от ~20 ГБ забирает файл целиком. Подробности: [docs/model.md](docs/model.md).

Abliterated-модель: thinking выключен специально. LiteLLM принимает Anthropic и OpenAI. Callback держит fit локальной модели 32k; объявленное окно агента берётся из `GET /v1/models`.

Свои файлы кладите в `workspace`. Окна модели и шлюза не закрывайте, пока работаете.
