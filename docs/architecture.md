# Архитектура

Агенты не выбирают бэкенд сами. Claude, Cline и другие клиенты ходят только в LiteLLM. LiteLLM вызывает ту модель, которая зарегистрирована в его админке.

```mermaid
flowchart TB
  subgraph agents["Агенты"]
    Claude["Claude Code<br/>Anthropic Messages"]
    Cline["Cline CLI<br/>OpenAI /v1"]
    Other["Другие агенты"]
  end
  LiteLLM["LiteLLM :8080<br/>единственный вход агентов<br/>админка /ui"]
  PG["PostgreSQL :5433<br/>модели, ключи, журналы"]
  Llama["llama-server :8081<br/>локальная Qwen"]
  Net["Сетевой сервер<br/>есть HTTP API"]
  Cloud["Официальный API<br/>DeepSeek, Alice, GigaChat и другие"]
  Browser["Браузерный шлюз<br/>OpenAI /v1/chat/completions"]
  Pages["Открытые страницы чатов<br/>из настроек шлюза"]
  BrowserUi["Страница браузерного шлюза<br/>настройки, управление, мониторинг"]

  Claude --> LiteLLM
  Cline --> LiteLLM
  Other --> LiteLLM
  LiteLLM --> PG
  LiteLLM --> Llama
  LiteLLM --> Net
  LiteLLM --> Cloud
  LiteLLM --> Browser
  Browser --> Pages
  Browser --- BrowserUi
```

Старый конвертер Anthropic перед агентами в этой схеме не стоит. `workspace/anthropic-gateway/gateway.py` больше не слушает порт агентов. Конвертацию форматов делает LiteLLM.

## Кто куда ходит

| Кто | Куда | Зачем |
|---|---|---|
| Claude Code | `http://127.0.0.1:8080` `/v1/messages` | Единственный адрес агента. С клиентским `route.json` — `http://<gatewayHost>:8080` |
| Cline CLI | `http://127.0.0.1:8080/v1` | Тот же шлюз, OpenAI-формат. На клиенте — хост из `route.json` |
| Человек | `http://127.0.0.1:8080/ui` | Модели, ключи агентов, журналы |
| LiteLLM | `http://127.0.0.1:8081/v1` | Локальная модель |
| LiteLLM | URL сетевой модели или официальный API | Бэкенд с ключом провайдера |
| LiteLLM | OpenAI API браузерного шлюза | Только если чат без официального API зарегистрирован как модель |
| Человек | страница браузерного шлюза | Список чатов, вход в страницы, мониторинг. Это не админка LiteLLM |

Агенты не ходят в `8081`, в официальный API провайдера и в браузерный шлюз.

## Порты рабочего набора

| Порт | Процесс | Скрипт | Назначение |
|---:|---|---|---|
| **8081** | `llama-server` | `serve-model.ps1` | Локальная модель, upstream LiteLLM |
| **8080** | LiteLLM | `serve-gateway.ps1` | Вход агентов, админка `/ui` |
| **5433** | PostgreSQL | `serve-postgres.ps1` | База админки, только `127.0.0.1` |

Порт браузерного шлюза появится вместе с его переписыванием. Сейчас этот процесс в рабочем запуске не участвует.

Прежний `Start-CloudCode-Web` поднимает chat-bridge на `8090` и направляет Claude туда с ключом `sk-bridge`. Этот путь обходит LiteLLM и для новой схемы не используется.

## Поток запроса

1. Клиент шлёт stream-запрос на `8080` своим ключом LiteLLM.
2. LiteLLM выбирает модель по имени. Имена Claude (`claude-sonnet-4-5` и соседние) и alias из `model.json` указывают на первую незаблокированную модель цепочки Cloud.ru → Sber → local.
3. LiteLLM вызывает upstream в формате этого upstream: OpenAI для llama, сети и будущего браузерного шлюза; родной API провайдера, если модель так зарегистрирована.
4. Ответ возвращается клиенту в его формате. Пока llama считает, llama шлёт SSE-ping каждые **5 с**; LiteLLM при тишине добавляет ping каждые **10 с**.
5. Callback LiteLLM режет tool output, повторные Read, `max_tokens` и слишком длинную историю под окно модели, которая обслуживает запрос. Если после сжатия промпт всё ещё больше окна, шлюз отвечает `Prompt is too long` сам. Агент читает объявленное окно из `GET /v1/models` (`max_input_tokens`).
6. На local llama Claude Code получает declared-окно больше `-c`, чтобы autocompact случился до отказа модели. Cline видит окно сервера. На Cloud.ru и Sber протокол поднимает окно агента. Разбор: [context.md](context.md).

## Окна процессов

`Start-CloudCode.ps1` без клиентского `route.json` поднимает:

1. Окно модели (`serve-model.ps1`), если llama ещё не отвечает
2. Окно LiteLLM (`serve-gateway.ps1`), portable PostgreSQL и админку `/ui`, если шлюз ещё не отвечает
3. В текущем окне — Claude Code или Cline CLI, уже с окном из протокола LiteLLM

На хосте модель и шлюз можно поднять отдельно: `Start-ModelHost.bat`, затем `Start-LiteLLMHost.bat`. На клиенте с `route.json` лаунчер открывает только агента.

Браузерный шлюз, когда будет переписан, поднимается отдельно. Его падение не должно уводить агента мимо LiteLLM: локальная модель остаётся доступна через `:8080`.

## Метрики

- Шлюз: http://127.0.0.1:8080/health/liveliness — процесс жив, ответ `I'm alive!`.
- Админка: http://127.0.0.1:8080/ui — логин `admin`, пароль из `model.json`.
- База админки: `127.0.0.1:5433`.
- Модель: http://127.0.0.1:8081/. При `runtime\listen-lan` страница модели слушает сеть на порту 8081.
- На странице модели графики скорости и нагрузки, текущий лог. История графиков хранится сутки в `runtime\model-page\history.jsonl`.

Подробнее: [gateway.md](gateway.md), [browser-gateway.md](browser-gateway.md), [admin.md](admin.md), [remote.md](remote.md).
