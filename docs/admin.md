# Админка LiteLLM

Админка: [http://127.0.0.1:8080/ui](http://127.0.0.1:8080/ui). Логин `admin`. Пароль — `apiKey` из `model.json`, обычно `sk-local`.

Корень [http://127.0.0.1:8080/](http://127.0.0.1:8080/) — справка API, не админка. Страница модели остаётся на [http://127.0.0.1:8081/](http://127.0.0.1:8081/). При `runtime\listen-lan` админка открывается как `http://имя-пк:8080/ui`, страница модели — как `http://имя-пк:8081/`. На idea2: http://idea2:8080/ui и http://idea2:8081/.

## Что поднимает батник

`Start-CloudCode.bat` и `Start-Cline.bat` вызывают `Start-CloudCode.ps1`. Лаунчер считает шлюз готовым только когда отвечают и `/health/liveliness`, и `/ui/`.

`serve-gateway.ps1` сам:

1. Стартует portable PostgreSQL через `serve-postgres.ps1`.
2. Ставит `DATABASE_URL=postgresql://postgres@127.0.0.1:5433/litellm`.
3. Берёт UI из `workspace/litellm/ui` через `LITELLM_UI_PATH`.
4. Запускает LiteLLM через `workspace/litellm/run_proxy_win.py`.

Системный PostgreSQL, служба Windows и `C:\Program Files\PostgreSQL` не нужны. Если `runtime\postgres` пуст, `Ensure-PortableRuntime.ps1` скачивает бинарники EDB в эту папку.

Батники вызывают `Start-CloudCode.ps1` и `serve-gateway.ps1`. Старые `Start-CloudCodeAdmin.ps1` и `serve-gateway-admin.ps1` поднимают тот же шлюз.

## PostgreSQL

| Что | Где |
|---|---|
| Бинарники | `runtime/postgres/bin` |
| Данные | `runtime/postgres-data` |
| Адрес | только `127.0.0.1:5433` |
| База | `litellm` |
| Пользователь | `postgres`, локальный trust |
| Лог | `runtime/postgres-data/postgres.log` |

Если каталога данных ещё нет, `serve-postgres.ps1` делает `initdb`. Если базы `litellm` нет, создаёт её. LiteLLM сам применяет миграции из `litellm_proxy_extras`. `prisma db push` перед миграциями ломает историю (`P3009`, тип `JobStatus` уже есть) и в лаунчере не используется.

Журнал запросов пишется в эту базу. `store_prompts_in_spend_logs` стоит в `general_settings`: LiteLLM читает этот переключатель оттуда, и страница Admin Settings показывает то же значение. В логах админки видны промпты и ответы. Это локальные данные на этом компьютере.

## UI

Колесо LiteLLM 1.114.2 не содержит собранный UI, `/ui` без файлов отвечает 404. Файлы лежат в `workspace/litellm/ui` и взяты из колеса 1.113.5. Страница ссылается на `/litellm-asset-prefix/_next/...`.

Вход в браузере: форма на `/ui`. Программный вход — `POST /v2/login` с JSON `{"username":"admin","password":"<apiKey>"}`.

## Prisma

Движки и кэш Node лежат в папке проекта, не в профиле пользователя:

| Переменная | Путь |
|---|---|
| `PRISMA_HOME_DIR` | `runtime/prisma-home` |
| `PRISMA_BINARY_CACHE_DIR` | `runtime/prisma-cache/binaries` |
| `PRISMA_NODEENV_CACHE_DIR` | `runtime/prisma-nodeenv` |
| `PRISMA_QUERY_ENGINE_BINARY` | `runtime/prisma-cache/binaries/5.17.0/393aa359c9ad4a4bb28630fb5613f9c281cde053/node_modules/prisma/query-engine-windows.exe` |
| `PRISMA_SCHEMA_ENGINE_BINARY` | `runtime/prisma-cache/binaries/5.17.0/393aa359c9ad4a4bb28630fb5613f9c281cde053/node_modules/@prisma/engines/schema-engine-windows.exe` |

Лаунчер ставит в PATH `runtime/node`, `runtime/python` и `runtime/python/Scripts`, и включает `PRISMA_USE_GLOBAL_NODE=true`.

## Windows и Prisma engine

На Windows `os.kill(pid, 0)` — это не проверка, жив ли процесс, а `CTRL_C_EVENT`. LiteLLM так проверяет query engine примерно раз в секунду и убивает его с кодом `0xC000013A`. После этого запросы к базе падают, uvicorn стартует и сразу гаснет.

`run_proxy_win.py` подменяет только `os.kill(pid, 0)`: процесс считается живым, если `GetExitCodeProcess` вернул `STILL_ACTIVE` (259). Остальные сигналы идут в настоящий `os.kill`. Запуск через `python -m litellm` не используется: у пакета нет `__main__`.

## Что видно в админке

Админка — страницы того же процесса LiteLLM на порту 8080, не отдельный шлюз.

- Logs и Usage читают журнал запросов из PostgreSQL: и Claude `/v1/messages`, и Cline `/v1/chat/completions`. В записи лежит тело запроса и ответ.
- Logging & Alerts показывает callback `cloudcode_hooks.proxy_handler_instance`.
- Router Settings показывает таймаут, повторы, стратегию и `model_group_alias`. Имена выбора Claude (`claude-sonnet-4-5` и соседние) — скрытые alias на локальную модель, не отдельные деплойменты.
- Health Status обновляется фоновой проверкой одной локальной модели раз в 300 секунд.
- Guardrails и Guardrails Monitor показывают `cloudcode-local-checks`: до вызова пишется проверка окна, после ответа — вердикт auto-mode по опасным командам. Сам запрос этот guardrail не меняет.

Админка — место, где правятся модели, ключи, router и запись промптов. `serve-gateway.ps1` при старте смотрит PostgreSQL. Если локальная модель уже лежит в базе, файл `config.generated.yaml` её не повторяет, и правка в админке переживает перезапуск. То же для `router_settings` и `store_prompts_in_spend_logs`: после первой записи в базу файл эти ключи больше не задаёт.

В файле остаются только то, без чего процесс не стартует: master key, адрес базы, `store_model_in_db`, callback окна, локальный guardrail и фоновая проверка модели. Фоновую проверку LiteLLM читает до подключения к базе, поэтому её нельзя отдать только админке.

`Start-CloudCode.ps1` после подъёма шлюза вызывает `Ensure-LiteLLMAdmin.ps1`. Скрипт записывает локальную модель в PostgreSQL, ставит alias агента на первую незаблокированную модель (Cloud.ru → Sber → local), убирает старые дубли имён Claude, сохраняет настройки админки и выдаёт ключи `cloudcode-claude` и `cloudcode-cline`, если их ещё нет. Если шлюз уже отвечает, лаунчер не перезапускает его после записи админки. Секреты пишутся в `runtime/litellm-agent-keys.json`, эта папка в репозиторий не входит. Claude ходит с ключом `cloudcode-claude`, Cline — с `cloudcode-cline`. Пустой список моделей у ключа значит доступ ко всем моделям шлюза, включая те, что потом добавят в админке. Если ключ удалить или перевыпустить в админке, следующий запуск батника выдаст новый и пропишет его агенту.

Админка LiteLLM — единственное место, где добавляют модели для агентов: локальную, сетевую, официальный API и, после переписывания, браузерный чат как OpenAI-модель. Страница браузерного шлюза модели агентам не выдаёт и ключи Claude/Cline не хранит.

Для браузерной модели фоновую проверку выключают: `disable_background_health_check`. Иначе LiteLLM будет периодически вызывать страницу чата.

Пароль входа в админку остаётся `apiKey` из `model.json`. Это master key шлюза, не ключ агента и не ключ облачного провайдера. Облачный провайдер описан в [providers.md](providers.md).

`Start-CloudCodeAdmin.ps1` и `serve-gateway-admin.ps1` запускают тот же `serve-gateway.ps1`.
