# Шлюз LiteLLM

Код окна: `workspace/litellm/cloudcode_hooks.py`  
Конфиг на старте: `workspace/litellm/config.generated.yaml`  
Запуск: `Start-CloudCode.bat` поднимает модель и `serve-gateway.ps1`. Шлюз сам стартует portable PostgreSQL из `runtime/postgres` на `127.0.0.1:5433`, берёт Prisma из `runtime/prisma-cache` и слушает `port` из `model.json` (обычно 8080).

LiteLLM — единственный вход Claude, Cline и других агентов. Он же конвертирует Anthropic Messages в формат выбранной модели и возвращает ответ в формате клиента. Старый `workspace/anthropic-gateway/gateway.py` эту роль больше не выполняет и порт агентов не слушает.

## Зачем LiteLLM

- Claude Code шлёт Anthropic Messages на `ANTHROPIC_BASE_URL` → `POST /v1/messages`.
- Cline CLI шлёт OpenAI Compatible на `http://127.0.0.1:8080/v1`.
- Оба агента видят модели, которые зарегистрированы в LiteLLM. Локальный alias берётся из `model.json`.
- Имя из `model.json` и имена выбора Claude — скрытые alias. Сначала Cloud.ru `gigachat-4-708b` (бесплатный Preview, несколько потоков сразу). Если Cloud.ru отвечает ошибкой — Sber `gigachat-2-max`, затем `local-qwen`. Sber freemium — один поток, поэтому он не первый, когда Claude и Cline работают вместе. Claude шлёт `/v1/messages`; шлюз для Cloud.ru вызывает `/chat/completions`, потому что у Cloud.ru нет `/responses`.
- `drop_params: true` снимает поля, которые llama не принимает.
- Callback режет tool results, повторные Read одного файла, `max_tokens` и историю. Окно берётся у модели, которая обслуживает этот запрос: Cloud.ru (потолок агента 131072), Sber 128000, local 32768. После fallback хук подгоняет запрос ещё раз.
- Если модель в админке `blocked`, LiteLLM сам по себе отвечает 403 и не идёт по fallback. Хук `prefer_unblocked_model` на каждый запрос агентского alias выбирает первую живую из цепочки Cloud.ru → Sber → local. `Ensure-LiteLLMAdmin` тоже не ставит alias на blocked.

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

## Окно агента

Два слоя. Шлюз на каждый запрос подгоняет историю под модель, которая реально обслуживает этот запрос. Агент объявляет окно один раз при старте процесса: Claude и Cline сами это число потом не перечитывают.

Шлюз:

- `GET /v1/models` отдаёт `max_input_tokens` у listed model и у agent alias. Это живое окно первой незаблокированной модели цепочки Cloud.ru → Sber → local.
- Ответ `chat/completions` и `/v1/messages` несёт заголовки `x-cloudcode-context-window` (fit этого запроса) и `x-cloudcode-route`.
- `CloudCodeWindowGuard` режет историю под fit: local 32768, Sber до 128000, Cloud.ru с потолком агента 131072.
- Объявленное окно локальной Qwen может быть больше 32768 (`model.json` и lean settings). Fit запроса всё равно 32768, пока обслуживает local.

Агент:

- `workspace/agent-memory/litellm-window.js` читает `GET /v1/models`, берёт `max_input_tokens` и пишет lean settings. Local declared = server + 13000 − 2048 (43720 при 32768). Cline на local лаунчер оставляет на окне сервера; на Cloud.ru/Sber окно Cline поднимается вместе с протоколом.
- Хуки `SessionStart` и `UserPromptSubmit` (`workspace/agent-memory/window-protocol-hook.js`, список в `lean-hooks.json`) делают то же на старте и на каждом промпте. Если env агента разошёлся с протоколом, хук перезапускает агента.
- `workspace/Sync-AgentWindow.ps1` пишет `runtime/agent-window.json`. `workspace/Watch-AgentWindow.ps1` из лаунчера смотрит block/unblock в админке и перезапускает агента, если объявленное окно сменилось. Ручной прогон: `bin\sync-agent-window.cmd`.
- `runtime/cloud-route.json` пишется, когда primary — Cloud.ru.

На хосте агент читает окно с локального LiteLLM. На клиенте тот же `GET /v1/models` идёт на `gatewayHost` из `route.json`.

На local реальный потолок задаёт llama `-c`. На hybrid/tight это 32768. Claude для compact получает declared 43720. Подробная схема: [context.md](context.md).

Callback `cloudcode_hooks.py` на каждом запросе:

- Tool results: 120 строк / 6000 символов.
- Повторный Read того же файла в истории схлопывается до последнего результата.
- Оценка промпта консервативная: ASCII плотнее чем 4 символа на токен, не-ASCII почти по символу. Считаются system, messages и tools.
- Если оценка плюс ответ не влезают в окно модели, которая обслуживает запрос, снимаются старые tool results и старые сообщения. На local это 32768, на Sber до 128000, на Cloud.ru потолок агента 131072.
- Если после сжатия промпт всё ещё больше этого окна, шлюз отвечает `Prompt is too long` и upstream этот запрос не получает.
- `max_tokens` не выше 4096 и не выше остатка окна.
- `input_tokens` для Claude = максимум из ответа модели и оценки шлюза. Иначе Claude видит заниженное заполнение и не делает compact вовремя.
- Хуки Claude дополнительно запрещают повтор того же `path+offset+limit` и больше 8 Read за ход. После autocompact агент продолжает с summary.

`CLOUDCODE_SERVER_CONTEXT` шлюз берёт из `runtime/model-profile.json` при старте `serve-gateway.ps1`. После правки хука процесс LiteLLM нужно перезапустить.

## Auto mode

Claude Code в auto mode шлёт safeguards на POST /v1/messages и ждёт safeguard_results. Локальная Qwen сама этот вердикт не ставит, поэтому callback LiteLLM отвечает за неё: обычные правки и команды внутри рабочей папки получают `not_flagged`, опасные Bash-команды (`rm -rf`, `git push --force`, `curl | sh` и похожие) — `flagged`. Без этого Claude показывает, что проверка auto mode не проходит через 127.0.0.1:8080.

## Админка и внешние модели

Вход, PostgreSQL, Prisma и запуск на Windows описаны в [admin.md](admin.md). Где взять ключ официального API — в [providers.md](providers.md).

## Браузерный чат

LiteLLM ходит только в HTTP API. Открытая страница DeepSeek, Alice или GigaChat сама по себе не модель: у неё нет стабильного API для шлюза. Официальный API того же сервиса регистрируется в LiteLLM как обычный провайдер. Если ключа API нет и работа идёт через уже открытую страницу, запрос принимает браузерный шлюз. Он отдаёт LiteLLM `/v1/chat/completions`, `/v1/models` и `/health`. Агент в браузерный шлюз не ходит.

Фоновую проверку такой модели в LiteLLM нужно выключить (`model_info.disable_background_health_check`), чтобы шлюз не пинговал страницу чата.

В текущем релизе браузерный шлюз ещё не поднят. Рабочий путь агентов — LiteLLM и зарегистрированные в нём API-модели.

## Хост и клиент

Хост поднимает модель и LiteLLM. Клиент с `route.json` стартует только агента и ходит в шлюз хоста. Подробности: [remote.md](remote.md).
