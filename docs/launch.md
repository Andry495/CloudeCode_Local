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
| `workspace\Fit-AgentContext.ps1` | Режим агента и declared-окно Claude под live llama `-c` |
| `workspace\model-profile.ps1` | План VRAM/RAM, live `n_ctx`, поля `ClaudeDeclaredContext` и `CompactAtTokens` |
| `workspace\Sync-AgentWindow.ps1` | Declared агента из `GET /v1/models`. Local 43720, Cloud.ru 131072, Sber 128000 |
| `bin\sync-agent-window.cmd` | Ручной прогон sync окна |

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
- `apiKey` — master key шлюза и пароль админки (`sk-local`). Claude и Cline получают отдельные ключи LiteLLM при запуске. Тот же ключ нужен llama `/props` и `/health`.
- `context` в файле — потолок из каталога модели. Hybrid/tight на 3060 Ti лаунчер опускает сервер до 32768.
- `claudeContext` в файле больше не объявляет окно Claude напрямую. После live `n_ctx` AgentFit пишет `ClaudeDeclaredContext`.
- План пишется в `runtime\model-profile.json`: `Context`, `ClaudeContext`, `ClaudeDeclaredContext`, `CompactAtTokens`. Разбор окон: [context.md](context.md).

## Что делает Start-CloudCode.ps1

1. Чинит пути после копирования папки.
2. Если есть клиентский `route.json` на другой хост, пропускает доставку runtime, выбор модели, llama и LiteLLM. Дальше только агент. См. [remote.md](remote.md).
3. На хосте вызывает `Ensure-PortableRuntime.ps1` и `Select-LocalModel.ps1`. Уже большее окно в `model.json` не уменьшается.
4. Поднимает PATH к `runtime\node`, `bin\` (graphify, MCP).
5. Hybrid/tight: `CLAUDE_CONFIG_DIR` → `claude-home-lean`. Иначе `claude-home`. Не `~/.claude`.
6. На хосте запускает модель и шлюз, если они ещё не отвечают. Ждёт `/health/liveliness` и `/ui`, затем `Ensure-LiteLLMAdmin.ps1` выдаёт ключи Claude и Cline. Живой шлюз после записи админки не перезапускается.
7. Читает live `n_ctx` llama с ключом хоста и заново вызывает AgentFit. На local Claude получает declared-окно 43720, Cline — окно сервера 32768.
8. Читает LiteLLM `GET /v1/models` (`max_input_tokens`). На Cloud.ru/Sber протокол поднимает окно агента. На local declared остаётся 43720, fit запроса всё равно 32768.
9. Печатает журнал «Следующий шаг».
10. Для Claude: `claude.exe --model <alias> …` с env idle-timeouts и `CLAUDE_CODE_MAX_CONTEXT_TOKENS`.
11. Для Cline: `CLINE_DIR=runtime\cline-home`, trusted workspace, провайдер на `http://<gatewayHost>:8080/v1`. `contextWindow` = окно сервера на local и окно протокола на Cloud.ru/Sber.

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

В `claude-home-lean\settings.json` и overlay `settings.local.json` (hybrid/tight). Overlay перекрывает основной файл, поэтому оба получают одно declared:

- `ANTHROPIC_BASE_URL=http://127.0.0.1:8080`
- `CLAUDE_CODE_MAX_CONTEXT_TOKENS=43720` при llama `-c 32768` (declared, autocompact около 26624). Разбор: [context.md](context.md)
- `CLAUDE_CODE_MAX_OUTPUT_TOKENS=4096`
- `API_FORCE_IDLE_TIMEOUT=0`
- `CLAUDE_STREAM_IDLE_TIMEOUT_MS=1800000` (30 мин)
- `CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS=1800000`
- `API_TIMEOUT_MS=1800000`
- `CLAUDE_CODE_MAX_RETRIES=2`

Без этих значений Claude Code 2.x рвёт custom base URL через ~5 минут тишины тела ответа.

Если есть клиентский `route.json`, `ANTHROPIC_BASE_URL` указывает на `http://<gatewayHost>:<port>`, не на localhost. Разбор клиентского режима: [remote.md](remote.md).
