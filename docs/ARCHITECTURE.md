# Архитектура

Claude Code всегда говорит с одним адресом: шлюзом `http://127.0.0.1:8765` (Anthropic Messages API). Шлюз **не режет** запросы, а **конвертирует** их под выбранную нейросеть и возвращает ответ в формате Anthropic. Выбор нейросети меняется в веб-странице шлюза в любой момент, без перезапуска Claude.

## Компоненты

```mermaid
flowchart LR
    C["Claude Code<br/>(ANTHROPIC_BASE_URL)"] -->|"/v1/messages<br/>Anthropic API"| G["Шлюз :8765<br/>cloudecode.gateway<br/>+ веб-страница"]
    G --> R{"маршрут<br/>cache/run/connection.json"}
    R -->|local| L["llama-server :8766<br/>Qwen3.6-35B-A3B (без цензуры)"]
    R -->|network| N["NeyroNet<br/>Anthropic или OpenAI"]
    R -->|"deepseek / alice / gigachat<br/>есть API-ключ"| A["API провайдера<br/>OpenAI chat/completions"]
    R -->|"deepseek / alice / gigachat<br/>ключа нет"| B["Оркестратор :8767<br/>cloudecode.bridge"]
    R -->|orchestrator| B
    B --> H["BrowserHost :8768<br/>окно браузера + расширение"]
    H --> W["чаты DeepSeek / Алиса / ГигаЧат"]
    U["Браузер пользователя<br/>http://127.0.0.1:8765/"] -.->|"переключатель, ключи,<br/>трассировка"| G
```

| Порт | Процесс | Назначение |
|------|---------|------------|
| 8765 | `cloudecode.gateway` | шлюз и веб-страница |
| 8766 | `llama-server` | локальная модель |
| 8767 | `cloudecode.bridge` | оркестратор: веб-чаты как бэкенд |
| 8768 | `CloudeCode.BrowserHost.exe` | окно браузера для оркестратора |

Все порты слушают только `127.0.0.1`.

## Запрос Claude

```mermaid
sequenceDiagram
    participant C as Claude Code
    participant G as Шлюз
    participant D as Драйвер бэкенда
    participant M as Нейросеть
    C->>G: POST /v1/messages (Anthropic, stream)
    G->>G: читает маршрут, выбирает бэкенд и канал
    G->>D: конвертация запроса (system, tools, tool_result, image, max_tokens)
    D->>M: запрос в формате нейросети
    M-->>D: ответ или SSE-поток
    D-->>G: Anthropic SSE (text_delta, input_json_delta, usage)
    G->>G: safeguards → safeguard_results, context_management → applied_edits
    G-->>C: Anthropic SSE
    Note over G: каждый шаг сохраняется в трассировку (4 панели)
```

## Выбор бэкенда и канала

```mermaid
flowchart TD
    S["Запрос Claude"] --> T{"активный бэкенд"}
    T -->|local| L["llama-server<br/>Anthropic-протокол, prepare()"]
    T -->|network| NP{"network.protocol"}
    NP -->|anthropic| NA["прозрачная передача + Bearer"]
    NP -->|openai| NO["конвертер Anthropic → OpenAI"]
    T -->|"deepseek / alice / gigachat"| CH{"канал"}
    CH -->|"auto: ключ задан<br/>или api"| API["конвертер Anthropic → OpenAI<br/>+ заголовки провайдера"]
    CH -->|"auto: ключа нет<br/>или web"| BR["оркестратор → окно браузера"]
    T -->|orchestrator| BR
```

Канал по умолчанию `auto`: есть ключ — API, нет — окно браузера. Принудительно: `config/gateway.json` → `channels` или список «канал» на карточке в веб-странице.

## Конвертация Anthropic → OpenAI

| Anthropic | OpenAI chat/completions |
|-----------|-------------------------|
| `system` (строка или блоки) | первое сообщение `role: system` |
| `tool_use` в assistant | `assistant.tool_calls[].function` (`arguments` — строка JSON) |
| `tool_result` в user | сообщения `role: tool` с `tool_call_id` (перед текстом пользователя) |
| `tools[].input_schema` | `tools[].function.parameters` |
| `tool_choice` any / tool / none | `required` / `{function.name}` / без tools |
| `image` (base64, url) | `image_url`, если бэкенд умеет; иначе `[изображение]` |
| `thinking`-блоки в истории | не передаются |
| `stop_sequences` | `stop` (не больше 4) |
| `max_tokens` | `max_tokens`, не выше лимита провайдера (DeepSeek 8192) |
| `safeguards` | исполняет шлюз, в ответ — `safeguard_results` |
| `context_management` | в ответ — `{"applied_edits": []}` |
| advisor и серверные tools | не передаются |

Ответ: `choices[0].message` → блоки `text` и `tool_use`; `finish_reason` → `stop_reason` (`stop`→`end_turn`, `length`→`max_tokens`, `tool_calls`→`tool_use`); `usage` → `input_tokens`/`output_tokens`. Поток: `delta.content` → `text_delta`, `delta.tool_calls` → `content_block_start` + `input_json_delta`, `reasoning_content` → `thinking_delta` (если Claude просил thinking). Ошибки провайдера → `{"type":"error"}` с типом Anthropic (401 → `authentication_error`, 429 → `rate_limit_error`).

## Провайдеры (канал API)

| Бэкенд | Адрес | Авторизация | Модель |
|--------|-------|-------------|--------|
| DeepSeek | `https://api.deepseek.com/chat/completions` | `Bearer sk-...` | `deepseek-chat` |
| Алиса | `https://ai.api.cloud.yandex.net/v1/chat/completions` | `Api-Key ...`, `OpenAI-Project: <folder>` | `gpt://<folder>/aliceai-llm` |
| ГигаЧат | `https://api.giga.chat/v1/chat/completions` | OAuth `https://ngw.devices.sberbank.ru:9443/api/v2/oauth`, токен 25 мин | `GigaChat` |
| NeyroNet | `config/cloudecode.json` → `network.base_url` | `Bearer nnk_...` | `network.model` |

## Служебные ключи (создаются и подставляются сами)

```mermaid
flowchart LR
    K["config/keys.local.json<br/>(создаётся при первом запуске)"] -->|gateway_key| E["START.bat → connect:<br/>ANTHROPIC_AUTH_TOKEN"]
    E --> C["Claude Code"]
    C -->|"Authorization: Bearer ccg_..."| G["Шлюз"]
    K -->|model_key| S["serve: LLAMA_API_KEY"]
    S --> L["llama-server"]
    G -->|"Authorization: Bearer ccm_..."| L
```

| Ключ | Кто выдаёт | Куда подставляется | Кто проверяет |
|------|-----------|--------------------|---------------|
| `gateway_key` (`ccg_...`) | `cloudecode.keys` | `ANTHROPIC_AUTH_TOKEN` в `claude-env.bat` и настройках Claude, CLI `run` | шлюз (401 при неверном) |
| `model_key` (`ccm_...`) | `cloudecode.keys` | переменная окружения `LLAMA_API_KEY` при запуске модели; заголовки шлюза к модели | `llama-server` |

Ключ Claude дальше шлюза не уходит: нейросеть получает только свой ключ. Страница шлюза и пути `/gateway/*`, `/health` открыты для локального браузера (порт слушает только `127.0.0.1`, изменяющие запросы проверяют `Origin`). Перевыпуск: `CloudeCode.bat keys --rotate` (останавливает модель, шлюз и оркестратор; новые ключи подхватит следующий `START.bat`). Ключи внешних провайдеров (DeepSeek, Алиса, ГигаЧат, NeyroNet) вводятся вручную и лежат в `config/secrets.local.json`.

## Файлы состояния

| Файл | Что хранит | В репозитории |
|------|-----------|---------------|
| `cache/run/connection.json` | активный бэкенд (target) | нет |
| `config/keys.local.json` | служебные ключи Claude → шлюз и шлюз → модель (создаются сами) | нет |
| `config/secrets.local.json` | ключи внешних сервисов; образец `config/secrets.example.json` | нет |
| `config/gateway.json` | канал по провайдерам, протокол сети; образец `config/gateway.example.json` | нет |
| `config/cloudecode.json` | порты, контекст, адрес сети | да |
| `models/model.json` | описание штатной модели | да |
| `models/*.gguf` | веса модели | нет |

## Исходный код

```mermaid
flowchart TD
    cli["cli.py / connect.py<br/>START.bat"] --> manage["gateway/manage.py<br/>запуск и остановка шлюза"]
    manage --> service["gateway/service.py<br/>HTTP-сервер, трассировка"]
    service --> backends["gateway/backends.py<br/>реестр, каналы, секреты"]
    service --> convert["gateway/convert.py<br/>Anthropic ↔ OpenAI, SSE"]
    service --> page["gateway/index.html<br/>страница шлюза"]
    service --> server["server.py<br/>llama-server"]
    service --> bridge["bridge.py<br/>оркестратор"]
    llm["llm.py<br/>CLI run"] --> service
```
