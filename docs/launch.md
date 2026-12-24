# Запуск и скрипты

## Точки входа

| Файл | Назначение |
|---|---|
| `Start-CloudCode.bat` / `.ps1` | Claude Code. Без `route.json` поднимает модель и шлюз, затем агента. С `route.json` на другой хост стартует только агент |
| `Start-Cline.bat` | Cline CLI. С `route.json` тоже только агент, шлюз берётся с `gatewayHost` |
| `Start-ModelHost.bat` | Только модель на этом ПК. На idea2 — ярлык нейросети. При `runtime\listen-lan` страница модели слушает порт 8081 в сети |
| `Start-LiteLLMHost.bat` | Только LiteLLM. Сначала должна отвечать модель. Если есть `runtime\listen-lan`, шлюз слушает сеть |
| `route.json` | Только на клиенте. `gatewayHost`, `remoteRoot`, `port`. Образец: `route.json.example` |
| `runtime\listen-lan` | Пустой файл на хосте: llama и LiteLLM слушают все интерфейсы |
| `Start-CloudCode-Web.bat` / `.ps1` | Прежний chat-bridge. Уводит Claude на `:8090` мимо LiteLLM. В новой схеме не используется |
| `serve-model.ps1` | Только llama-server на `modelPort` |
| `Ensure-PortableRuntime.ps1` | Если нет Node, pip, LiteLLM, graphify или PostgreSQL — скачивает их в `runtime\` этой папки |
| `Select-LocalModel.ps1` | Выбирает GGUF из `models/` под RAM, VRAM и CPU и пишет `model.json` |
| `serve-postgres.ps1` | Portable PostgreSQL на `127.0.0.1:5433` из `runtime/postgres` |
| `serve-gateway.ps1` | LiteLLM на `port` → llama `modelPort`, админка `/ui`, PostgreSQL и Prisma из папки проекта |
| `serve-bridge.ps1` | Прежний chat-bridge, не вход агентов |
| `Install-PortableCline.ps1` | Поставить/обновить Cline CLI в `runtime\cline` |

Аргументы агента:

```bat
Start-CloudCode.bat
Start-Cline.bat
```

`Start-CloudCode.bat` — ярлык Claude. `Start-Cline.bat` — ярлык Cline.

## model.json

```json
{
  "alias": "qwen3.6-35b-a3b-uncensored",
  "file": "models/….gguf",
  "port": 8080,
  "modelPort": 8081,
  "context": 65536,
  "claudeContext": 57344,
  "threads": 4,
  "temperature": 0.7,
  "topP": 0.8,
  "topK": 20,
  "minFreeRamGb": 20,
  "apiKey": "sk-local"
}
```

- `alias` — имя модели для Claude и Cline.
- `apiKey` — master key шлюза и пароль админки (`sk-local`). Claude и Cline получают отдельные ключи LiteLLM при запуске.
- План VRAM/контекста пишется в `runtime\model-profile.json` при старте; лаунчер подстраивает кэш экспертов и окно Claude.

## Что делает Start-CloudCode.ps1

1. Чинит пути после копирования папки.
2. Вызывает `Ensure-PortableRuntime.ps1`: недостающие Node, pip, LiteLLM, graphify и PostgreSQL кладутся в `runtime\`.
3. Вызывает `Select-LocalModel.ps1`: модель выбирается под железо этого ПК. Уже большее окно в `model.json` не уменьшается.
4. Поднимает PATH к `runtime\node`, `bin\` (graphify, MCP).
5. Ставит `CLAUDE_CONFIG_DIR` → `claude-home` (не `~/.claude`).
6. Если модель или шлюз уже отвечают, второй экземпляр не стартует. Иначе поднимает их в отдельных окнах. Лаунчер ждёт `/health/liveliness`, затем `Ensure-LiteLLMAdmin.ps1` выдаёт ключи Claude и Cline. Живой шлюз после записи админки не перезапускается.
7. Печатает путь к `workspace\agent-memory\PROGRESS.md` и блок «Следующий шаг».
8. Для Claude: `claude.exe --model <alias> …` с env idle-timeouts.
9. Для Cline: `CLINE_DIR=runtime\cline-home`, trusted workspace, провайдер на `http://127.0.0.1:8080/v1` или на `gatewayHost` клиента.
10. Окно агента берётся из LiteLLM `GET /v1/models` (`max_input_tokens`) и пишется в lean settings / Cline. Подробности: [gateway.md](gateway.md).

## Portable Cline

```powershell
.\Install-PortableCline.ps1          # полный install CLI
.\Install-PortableCline.ps1 -ConfigOnly  # только providers / trusted
```

- Пакет: `runtime\cline` (npm `cline` + `@cline/cli-windows-x64`).
- Данные: `runtime\cline-home` (`CLINE_DIR`), не профиль пользователя.
- IDE / VS Code **не** входят в поставку.
- Подсказка провайдера дублируется в `workspace\cline-openai.json`.

## Окружение Claude (фрагмент)

В `claude-home\settings.json` (и overlay `settings.local.json` при tight-профиле):

- `ANTHROPIC_BASE_URL=http://127.0.0.1:8080`
- `API_FORCE_IDLE_TIMEOUT=0`
- `CLAUDE_STREAM_IDLE_TIMEOUT_MS=1800000` (30 мин)
- `CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS=1800000`
- `API_TIMEOUT_MS=1800000`
- `CLAUDE_CODE_MAX_RETRIES=2`

Без этих значений Claude Code 2.x рвёт custom base URL через ~5 минут тишины тела ответа.

Если есть клиентский `route.json`, `ANTHROPIC_BASE_URL` указывает на `http://<gatewayHost>:<port>`, не на localhost. Разбор клиентского режима: [remote.md](remote.md).
