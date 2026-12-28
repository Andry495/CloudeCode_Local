# Окно контекста и autocompact

Локальная llama на hybrid/tight держит **реальное** окно. Claude Code считает compact по **объявленному** окну. Это разные числа. Если их смешать, агент либо часто жмёт историю около 16k, либо доходит до отказа llama `ContextWindowExceededError`.

На текущем хосте idea2 live `n_ctx` = **32768**. То же число LiteLLM отдаёт в `/v1/models` как `max_input_tokens`, пока запрос обслуживает local.

Если primary — Cloud.ru или Sber, fit запроса и declared агента берутся из протокола LiteLLM, а llama 32768 остаётся запасным local-бэкендом.

## Три величины на local 32k

| Имя | Где живёт | Для 32k сервера | Кто читает |
|---|---|---|---|
| `Context` / llama `-c` | `runtime/model-profile.json`, live `/props` | **32768** | llama, LiteLLM fit, Cline |
| `ClaudeDeclaredContext` | тот же план, env Claude | **43720** | Claude Code `CLAUDE_CODE_MAX_CONTEXT_TOKENS` |
| `CompactAtTokens` | AgentFit | **26624** | порог autocompact Claude |

Cline на local берёт окно сервера: `contextWindow = Context`. Ему declared 43720 не ставят: иначе Cline решит, что можно слать больше, чем llama примет.

`model.json` поле `claudeContext` — старый потолок профиля. `Start-CloudCode.ps1` после live `n_ctx` заново вызывает AgentFit и пишет declared сам. На клиентском ноутбуке локальный `model.json` может быть от 7B и в расчёт окна хоста не входит.

## Почему declared больше сервера

Claude Code 2.1.x:

```
compact ≈ declared − min(max_output, 20000) − 13000
```

У нас `CLAUDE_CODE_MAX_OUTPUT_TOKENS=4096`, поэтому

```
declared = server + 13000 − 2048
compact  = declared − 4096 − 13000 = server − 2048 − 4096
```

Для 32768: declared **43720**, compact около **26624**. Запас 2048 оставляет место под ответ и следующий ход.

Если объявить Claude ровно 32768, compact стартует около `32768 − 4096 − 13000 = 15672` и на длинной задаче начинает thrash. Если объявить слишком много или оставить заводские ~200k, compact не успевает до потолка llama.

Код: `Get-ClaudeDeclaredContext` и `Get-ClaudeCompactThreshold` в `workspace/Fit-AgentContext.ps1`. Та же формула local declared есть в `workspace/agent-memory/litellm-window.js` и `workspace/Sync-AgentWindow.ps1`.

## Что делает лаунчер

`Start-CloudCode.ps1`:

1. На хосте читает live `n_ctx` с `http://127.0.0.1:8081`. На клиенте — с `http://<gatewayHost>:8081`.
2. llama `/props` без ключа отвечает 401. Лаунчер передаёт `apiKey` из `model.json` хоста.
3. AgentFit выбирает режим `full` → `hooks-slim` → `bare-slim` по overhead. На 32k обычно **hooks-slim**.
4. В план пишет `Context=32768`, `ClaudeContext=32768`, `ClaudeDeclaredContext=43720`, `CompactAtTokens=26624`.
5. Читает `GET /v1/models`. На local declared остаётся 43720. На Cloud.ru/Sber, если протокол дал большее окно, лаунчер его не зажимает обратно в 43720.
6. Claude получает env и overlay `settings.local.json` с **declared**. Hybrid/tight живут в `claude-home-lean`, не в полном `claude-home`.
7. Отчёт: `runtime/agent-context-fit.txt`. Ожидаемая строка на local: `Server=32768 Claude=32768 Declared=43720 Compact~26624`.

`settings.local.json` перекрывает `settings.json`. Если overlay снова получит 32768, Claude опять увидит узкое declared и compact около 16k. Оба файла лаунчер выравнивает на declared при каждом старте.

`Ensure-LeanConfigDir.ps1` тоже пишет declared в lean settings, если в профиле ещё нет `ClaudeDeclaredContext`.

## Протокол LiteLLM

Два слоя. Fit запроса смотрит на модель, которая обслуживает этот запрос. Declared агента пишется один раз на старт процесса и обновляется, если маршрут сменился.

| Маршрут | Fit запроса (`max_input_tokens`) | Declared агента |
|---|---|---|
| local Qwen | 32768 | 43720 |
| Sber `gigachat-2-max` | до 128000 | 128000 |
| Cloud.ru `gigachat-4-708b` | потолок агента 131072, модель может быть больше | 131072 |

- `workspace/agent-memory/litellm-window.js` читает `GET /v1/models` и пишет `runtime/agent-window.json`, lean settings и план.
- `workspace/Sync-AgentWindow.ps1` делает тот же sync. `workspace/Watch-AgentWindow.ps1` на хосте перезапускает агента, если declared сменился.
- Хуки `SessionStart` и `UserPromptSubmit` (`window-protocol-hook.js`) сверяют env с протоколом.
- Callback на каждый запрос режет историю под fit **этой** попытки. После fallback Cloud.ru → Sber → local хук подгоняет запрос ещё раз.
- `/v1/models` отдаёт живое окно модели, не declared Claude. На local это 32768, даже если Claude видит 43720.

Cloud.ru в модели может держать окно около 1M. Агенту протокол объявляет потолок **131072**, иначе Claude и Cline копят историю без compact.

## Клиент и хост

На idea2 полный набор: модель, LiteLLM, агент. `route.json` там нет.

На ноутбуке лежит `route.json` с `gatewayHost=idea2`. Лаунчер не стартует llama и LiteLLM. Окно берётся с хоста: remote `model.json`, remote `runtime/model-profile.json`, live `n_ctx` и `GET /v1/models` хостового LiteLLM. Локальный laptop-профиль 7B на это не влияет.

После смены окна или хука:

1. На хосте перезапустить LiteLLM, если менялся `workspace/litellm/cloudcode_hooks.py`.
2. Закрыть Claude.
3. Снова `Start-CloudCode.bat claude`.

Сессию, которая уже упёрлась в `Prompt is too long`, лучше не продолжать: новый чат или `/compact` до следующего длинного хода.

## Что делает шлюз

Callback `workspace/litellm/cloudcode_hooks.py`. Базовый local лимит — `CLOUDCODE_SERVER_CONTEXT` (`serve-gateway.ps1` берёт `Context` из `runtime/model-profile.json`). На каждый запрос хук ещё выбирает окно модели, которая будет обслуживать эту попытку.

Порядок на каждом запросе:

1. Режет tool results до 120 строк / 6000 символов.
2. Схлопывает повторный Read того же файла до последнего результата.
3. Оценивает промпт консервативно: ASCII плотнее чем 4 символа на токен, не-ASCII почти по символу. Оценка берётся по system + messages + tools.
4. Если оценка плюс ответ не влезают в окно этой модели, снимает старые tool results и старые сообщения.
5. Если после сжатия промпт всё ещё больше окна, отвечает `Prompt is too long` и **не** зовёт upstream.
6. Режет `max_tokens` до 4096 и до остатка окна.
7. В ответе Claude `input_tokens` = максимум из того, что сказала модель, и оценки шлюза.

Это нужно, потому что счётчики расходятся. В отказной сессии Claude хранил **22734**, а llama насчитала **34973**. Compact смотрит на usage Claude, поэтому без правки usage порог 26624 не достигался, хотя llama уже была выше 32768.

## AgentFit на 32k

`workspace/Fit-AgentContext.ps1` оценивает system + tools + skills + hooks.

На этом наборе для lean home:

- `full` не влезает
- `hooks-slim` влезает: tools `Read,Edit,Write,Bash,Grep,Glob`
- `--bare` не включается, пока hooks-slim помещается: без хуков снова растут дампы Read/Glob

Проверка: консоль `AgentFit: mode=hooks-slim ...` и `runtime/agent-context-fit.txt`.

Хуки Read: повтор того же `path+offset+limit` запрещён, больше **8** Read за ход тоже.

## Как проверить

На хосте или с клиента, пока обслуживает local:

- live llama `n_ctx` = 32768
- LiteLLM `max_input_tokens` = 32768
- Claude env / lean overlay: `CLAUDE_CODE_MAX_CONTEXT_TOKENS=43720`
- compact в логе сессии около 26–30k, не около 16k и не после 32k
- огромный промпт шлюз сжимает или отвечает `Prompt is too long`; llama не должна получать `request (34973 tokens) exceeds ... 32768`

На Cloud.ru/Sber `GET /v1/models` и declared агента больше local 32k. Fit local при fallback всё равно 32768.

Автопроверки агента: `workspace\Verify-AgentBoot.ps1`, `workspace\Verify-AgentHooks.ps1`. Они тоже ставят declared, не сырой `-c`.

Сбои и перезапуск: [troubleshooting.md](troubleshooting.md). Хост и клиент: [remote.md](remote.md). Шлюз: [gateway.md](gateway.md).
