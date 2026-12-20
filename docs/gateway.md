# Шлюз LiteLLM

Код окна: `workspace/litellm/cloudcode_hooks.py`  
Конфиг на старте: `workspace/litellm/config.generated.yaml`  
Запуск: `Start-CloudCode.bat` поднимает модель и `serve-gateway.ps1`. Шлюз сам стартует portable PostgreSQL из `runtime/postgres` на `127.0.0.1:5433`, берёт Prisma из `runtime/prisma-cache` и слушает `port` из `model.json` (обычно 8080).

LiteLLM — единственный вход Claude, Cline и других агентов. Он же конвертирует Anthropic Messages в формат выбранной модели и возвращает ответ в формате клиента. Старый `workspace/anthropic-gateway/gateway.py` эту роль больше не выполняет и порт агентов не слушает.

## Зачем LiteLLM

- Claude Code шлёт Anthropic Messages на `ANTHROPIC_BASE_URL` → `POST /v1/messages`.
- Cline CLI шлёт OpenAI Compatible на `http://127.0.0.1:8080/v1`.
- Оба агента видят модели, которые зарегистрированы в LiteLLM. Локальный alias берётся из `model.json`.
- Имена, которые Claude шлёт вместо alias, маршрутизируются через скрытый `model_group_alias` на ту же модель.
- `drop_params: true` снимает поля, которые llama не принимает.
- Callback режет tool results, повторные Read одного файла, `max_tokens` и историю, которая не влезает в окно.

Админка `/ui` — место, где добавляют модели, выдают ключи и смотрят журналы. Агент в админку не ходит.

## Эндпоинты

| Путь | Клиент |
|---|---|
| `POST /v1/messages` | Claude Code |
| `POST /v1/chat/completions` | Cline и другие OpenAI-клиенты |
| `GET /cursor/models` | Список моделей для окна Cursor |
| `POST /cursor/chat/completions` | Запрос окна Cursor. Сам по себе не открывает localhost наружу |
| `GET /v1/models` | Список моделей; нужен ключ агента или master key из `model.json` |
| `GET /health/liveliness` | Готовность шлюза, без ключа. Ответ `I'm alive!` |
| `GET /ui` | Админка LiteLLM. Логин `admin`, пароль — ключ из `model.json` |

Корень `http://127.0.0.1:8080/` — справка API. После первого запуска локальная модель хранится в PostgreSQL и правится в админке. Claude и Cline ходят своими ключами `cloudcode-claude` и `cloudcode-cline`.

Окно Cursor может ходить в `/cursor`, но только если LiteLLM доступен с серверов Cursor. Терминальный `grok` может ходить в `/v1` на localhost. Оба пути описаны в [cursor.md](cursor.md) и сейчас не включены.

## Куда LiteLLM отправляет запрос

| Бэкенд | Как подключается |
|---|---|
| Локальная Qwen | `openai/<alias>` на `http://127.0.0.1:8081/v1` |
| Сетевая модель | OpenAI-совместимый URL, если у сервера есть API |
| Официальный API провайдера | Родной префикс LiteLLM и ключ провайдера. Ключ в репозиторий не пишется |
| Страница браузерного чата | Не напрямую. LiteLLM вызывает отдельный OpenAI-совместимый браузерный шлюз, см. [browser-gateway.md](browser-gateway.md) |

Переключение бэкенда делается в админке LiteLLM. `ANTHROPIC_BASE_URL` агента при этом остаётся `http://127.0.0.1:8080`.

## Keepalive

| Слой | Интервал | Механизм |
|---|---:|---|
| llama-server | 5 с | `--sse-ping-interval 5` в `serve-model.ps1` |
| LiteLLM | 10 с | `sse_keepalive_ping_interval_seconds: 10` |

У Claude сняты idle-таймеры (см. [launch.md](launch.md)).

## Окно 32k

- Tool results: 120 строк / 6000 символов.
- Повторный Read того же файла в истории схлопывается до последнего результата.
- `max_tokens` не выше 4096 и не выше остатка окна.
- Если история всё ещё больше окна, старые tool results снимаются.
- Заниженный `input_tokens` от llama переписывается оценкой промпта, чтобы Claude видел реальное заполнение и делал compact вовремя.
- Хуки Claude дополнительно запрещают повтор того же `path+offset+limit` и больше 4 Read за ход. После autocompact агент продолжает с summary.

## Auto mode

Claude Code в auto mode шлёт safeguards на POST /v1/messages и ждёт safeguard_results. Локальная Qwen сама этот вердикт не ставит, поэтому callback LiteLLM отвечает за неё: обычные правки и команды внутри рабочей папки получают `not_flagged`, опасные Bash-команды (`rm -rf`, `git push --force`, `curl | sh` и похожие) — `flagged`. Без этого Claude показывает, что проверка auto mode не проходит через 127.0.0.1:8080.

## Админка и внешние модели

Вход, PostgreSQL, Prisma и запуск на Windows описаны в [admin.md](admin.md). Где взять ключ официального API — в [providers.md](providers.md).

## Браузерный чат

LiteLLM ходит только в HTTP API. Открытая страница DeepSeek, Alice или GigaChat сама по себе не модель: у неё нет стабильного API для шлюза. Официальный API того же сервиса регистрируется в LiteLLM как обычный провайдер. Если ключа API нет и работа идёт через уже открытую страницу, запрос принимает браузерный шлюз. Он отдаёт LiteLLM `/v1/chat/completions`, `/v1/models` и `/health`. Агент в браузерный шлюз не ходит.

Фоновую проверку такой модели в LiteLLM нужно выключить (`model_info.disable_background_health_check`), чтобы шлюз не пинговал страницу чата.

В текущем релизе браузерный шлюз ещё не поднят. Рабочий путь агентов — LiteLLM и зарегистрированные в нём API-модели.
