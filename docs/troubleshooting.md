# Типичные сбои

## Клиент рвётся, пока модель ещё считает

**Симптом:** Claude/Cline обрывает ответ на длинном промпте; модель в окне 8081 продолжает работу.

**Проверить:**

1. http://127.0.0.1:8080/health/liveliness отвечает `I'm alive!`.
2. Окно модели запущено с `--sse-ping-interval 5` (`serve-model.ps1`). LiteLLM шлёт свой ping каждые 10 с.
3. У Claude в env: `API_FORCE_IDLE_TIMEOUT=0`, stream idle ≥ 30 мин (`claude-home-lean/settings.json`).
4. Агент ходит в **8080**, не напрямую в 8081.

## Обрыв клиента в шлюзе

Если Claude или Cline закрыли сокет, пока LiteLLM ещё стримил ответ, в окне шлюза может быть обрыв соединения. Это не падение модели. Если агент отваливается посреди длинного промпта, сначала проверьте keepalive и что на 8080 отвечает именно LiteLLM, а не старый `gateway.py`.

## Модель «молчит» / пустой ответ

У abliterated-весов thinking сломан. Thinking должен быть выключен в конфиге сервера/шлюза. Иначе токены уходят в thinking, агент видит пустоту.

## Порт занят / старое окно

Раньше модель слушала 8080. Закройте старые окна llama/шлюза и запустите `Start-CloudCode.bat` заново. Сейчас: модель **8081**, шлюз **8080**.

## Cline не ставится / npm postinstall

Нужен `runtime\node` в PATH (лаунчер и `Install-PortableCline.ps1` это делают). При сбое postinstall используется `--ignore-scripts` + пакет `@cline/cli-windows-x64`. IDE не требуется.

## Cline не видит workspace / не может править

Проверить `CLINE_DIR=runtime\cline-home` и `trusted-workspaces.json` (ставит `Install-PortableCline.ps1`). `CLINE_TRUST_WORKSPACE=1` при старте.

## Claude ходит не туда / чужой ~/.claude

Должен быть `CLAUDE_CONFIG_DIR` → папка `claude-home` внутри набора. Запуск только через `Start-CloudCode.*`, не глобальный `claude`.

## Мало RAM / своп

На 32 ГБ закройте браузер. На 16 ГБ нужен файл подкачки; холодные эксперты читаются с диска — будет медленно, но должно работать.

## GPU не используется (1060)

CUDA-сборка может не видеть 1060 → должен включиться Vulkan с явным выбором устройства. Карта ≥20 ГБ в списке выбирается приоритетно.

## `Context limit reached` сразу после `/clear` (0s / Brewed 0s)

Причина: system+tools ≥ окна Claude. Лаунчер **сам** подбирает режим через `workspace/Fit-AgentContext.ps1`:
`full` → `hooks-slim` → `bare-slim`, пока overhead + ~6k рабочего места влезают в llama `-c`.

Смотрите в консоли `AgentFit: mode=...` и файл `runtime/agent-context-fit.txt`.  
Cline: окно сервера (`Context`) + `-s` lean prompt. Claude Code: declared-окно из AgentFit.

Автопроверка агента: `powershell -File workspace\Verify-AgentHooks.ps1`

## `Autocompact is thrashing`

Cline сам режет tool-output; Claude Code в `--bare` — нет, плюс старый баг: `Start-CloudCode` считал план **без VRAM** и мог выставить Claude окно 57–65k при llama `-c` 32768.

Сейчас:
- лаунчер определяет VRAM и после старта модели берёт `runtime/model-profile.json` + live `n_ctx` (на клиенте — с хоста, например idea2);
- Claude на 32k: **hooks-slim**. Read без `limit` хук сам ставит `limit=120`; широкий Glob `**/*.cs` запрещён.
- llama держит реальное окно 32768. Claude Code 2.1.x делает compact на `declared - 4096 - 13000`, поэтому в `CLAUDE_CODE_MAX_CONTEXT_TOKENS` на local пишется declared **43720**. Compact тогда около **26624**, ниже потолка llama.
- Cline на local видит окно сервера 32768. На Cloud.ru/Sber протокол LiteLLM поднимает окно агента.
- Шлюз обрезает tool results, clamp `max_tokens`, оценивает промпт с запасом и не пускает в модель запрос больше окна этой попытки. На local это 32768. `input_tokens` поднимается до этой оценки, чтобы Claude видел заполнение.
- Compact около 16k значит Claude получил declared=32768. `Prompt is too long` / 34973>32768 значит compact не успел: Claude видел ~22734, llama посчитала полный промпт.

Перезапуск: закрыть Claude → `Start-CloudCode.bat claude`. В `runtime/agent-context-fit.txt`: `Server=32768 Declared=43720 Compact~26624`. После правки хука шлюза перезапустить LiteLLM на хосте. Полная схема: [context.md](context.md).

Сессию, которая уже получила `Prompt is too long`, не продолжать в том же чате: новый запуск или `/compact`. На клиенте окно берётся с хоста, не из локального `model.json` ноутбука.

## `PreToolUse:Bash … [Fact-Forcing Gate]`

GateGuard на локальной модели выключен (`GATEGUARD_DISABLED=1`, профиль hooks `minimal`). Перезапустите Claude через `Start-CloudCode.bat`.

## `runtimenodenode.exe: command not found`

Хуки шли через bash: `\` съедались. В `.claude/settings.json` — `runtime/node/node.exe …`.

## ~15 t/s при GPU ~40% (3060 Ti 8 ГБ)

MoE 35B не влезает в 8 ГБ целиком. Hybrid чуть поднимает moe-cache (~3.2 ГБ, не 6+) и режет KV (32768). Threads ≈ logical−1. Полный GPU невозможен; цель — стабильный старт без OOM и чуть выше util.

## `ErrorOutOfDeviceMemory` / `failed to fit params` при старте модели

Слишком большой `--moe-cache-mib` на 8 ГБ (например 6190). Нужен резерв ~4.8 ГБ под слои/KV/compute. Перезапустите после правки профиля; в окне модели смотрите строку «кэш экспертов … МиБ» — для 3060 Ti ожидайте ~3200, не ~6000.

## ClinePass / «нужна авторизация»

Провайдер локальный (`openai-compatible` → шлюз). Флаг `ext-cline-pass` в кэше сбрасывается в `false`. Лаунчер: `--config`, `--data-dir`, `--thinking none`. Модалка: любая клавиша кроме Enter закрывает; подписка не нужна.

## Агент «забыл» задачу после рестарта

1. `workspace/agent-memory/PROGRESS.md` → «Следующий шаг».
2. Claude: SessionStart-хук; Cline: workflow `continue-cloudcode`.

## Админка `/ui` не открывается

1. Запускайте `Start-CloudCode.bat`, не старый `serve-gateway.ps1` без базы.
2. http://127.0.0.1:8080/health/liveliness должен ответить `I'm alive!`, затем откройте http://127.0.0.1:8080/ui.
3. Логин `admin`, пароль — `apiKey` из `model.json`.
4. PostgreSQL должен слушать только `127.0.0.1:5433`. Лог: `runtime/postgres-data/postgres.log`.
5. Если шлюз стартует и сразу гаснет, смотрите [admin.md](admin.md): на Windows LiteLLM нельзя запускать без `run_proxy_win.py`.

Корень `http://127.0.0.1:8080/` — справка API. Это не админка.

## Агент ушёл мимо LiteLLM

Правильный адрес Claude и Cline — `http://127.0.0.1:8080`. Порт `8081` — локальная модель для шлюза. Порт `8090` — прежний chat-bridge, его поднимает `Start-CloudCode-Web`. Схема репозитория, где Claude смотрел на конвертер `8765`, больше не используется.

Если нужен браузерный чат без официального API, его нельзя ставить адресом агента. Сначала модель регистрируют в LiteLLM. Пока браузерный шлюз не переписан, страница чата сама по себе моделью LiteLLM не является. Официальный ключ добавляют в админке `/ui`, см. [providers.md](providers.md).

## Клиент не достучался до хоста

1. На хосте модель слушает `8081`, LiteLLM — `8080`. Проверка с клиента: `http://имя-хоста:8080/health/liveliness` и `http://имя-хоста:8081/health`.
2. На хосте должен быть файл `runtime\listen-lan`. Без него процессы слушают только localhost.
3. Брандмауэр хоста пропускает TCP 8080 и 8081.
4. На клиенте лежит `route.json` с `gatewayHost` хоста. На самом хосте этого файла нет.
5. Claude на клиенте должен смотреть на `http://имя-хоста:8080`, не на `127.0.0.1:8080`.

Страница модели, пустые графики и нагрузка: [remote.md](remote.md).

## Graphify ругается / огромный граф

Норма. `graphify update .` после правок; для вопросов — `query`/`path`/`explain`.
