# CloudeCode

Локальный цикл разработки, который запускается из этой папки и переносится вместе с ней. Агенты, навыки, MCP, кэш, сессии и память лежат здесь, а не в профиле Windows. Репозиторий: <https://github.com/Andry495/CloudeCode_Local>. Веса модели в репозиторий не входят (см. «Репозиторий и модель»).

Подробно: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — схемы и таблица конвертации, [docs/GATEWAY.md](docs/GATEWAY.md) — страница и HTTP-интерфейс шлюза.

## Схема: Claude → шлюз → любой бэкенд

```mermaid
flowchart LR
    C["Claude Code"] -->|"Anthropic API"| G["Шлюз :8765<br/>конвертер + веб-страница"]
    G -->|local| L["llama-server :8766<br/>Qwen3.6-35B-A3B"]
    G -->|network| N["NeyroNet"]
    G -->|"DeepSeek / Алиса / ГигаЧат<br/>API-ключ → OpenAI-формат"| A["API провайдеров"]
    G -->|"те же, ключа нет<br/>окно браузера"| B["оркестратор :8767<br/>→ BrowserHost :8768"]
```

Claude всегда смотрит только на шлюз (`ANTHROPIC_BASE_URL`). Шлюз конвертирует запрос Claude в формат выбранной нейросети (system, tools, tool_result, image, стриминг) и возвращает ответ в формате Anthropic. Активный бэкенд хранится в `cache\run\connection.json`, шлюз читает его на каждом запросе, поэтому переключать можно на лету: на веб-странице шлюза или командой `CloudeCode.bat connect`.

| Порт | Процесс |
|------|---------|
| 8765 | шлюз `cloudecode.gateway` |
| 8766 | локальная модель `llama-server` |
| 8767 | оркестратор `cloudecode.bridge` |
| 8768 | `CloudeCode.BrowserHost.exe` |

### Веб-страница шлюза `http://127.0.0.1:8765/`

- **Бэкенд** — переключатель в один клик, действует на следующий запрос Claude (перезапускать Claude не надо): локальная модель, сеть, DeepSeek, Алиса, ГигаЧат, оркестратор. Здесь же ввод ключей, выбор канала, запуск и выгрузка модели и оркестратора.
- **Трассировка** — 4 панели: Claude → шлюз, шлюз → нейросеть (после конвертации), ответ нейросети, ответ шлюза Claude.
- **Метрики** — счётчики шлюза.
- Канал DeepSeek, Алисы и ГигаЧата выбирается сам: есть API-ключ — идёт API, нет — окно браузера через оркестратор. Принудительно: список «канал» на карточке.
- Ключи пишутся в `config\secrets.local.json` (образец — `config\secrets.example.json`): `deepseek_api_key` (`sk-...`), `alice_api_key` и `alice_folder_id`, `gigachat_auth_key`, `neyronet_api_key`. Страница показывает только «задан / не задан». Настройки каналов — `config\gateway.json` (образец `config\gateway.example.json`).
- Служебные ключи создаются и подставляются сами (`config\keys.local.json`): `gateway_key` — Claude → шлюз (`ANTHROPIC_AUTH_TOKEN`), `model_key` — шлюз → локальная модель (`LLAMA_API_KEY`). Вводить их не нужно. Посмотреть (в маске): `CloudeCode.bat keys`, перевыпустить: `CloudeCode.bat keys --rotate`, затем снова `START.bat`.
- Окно браузера рассчитано на короткий запуск Claude (пункты 3–6 в `START.bat`), для API-каналов подходит обычный запуск с инструментами.

Окна сервисов: `scripts\serve-gateway.bat`, `scripts\serve-model.bat`. `STOP.bat` гасит модель, шлюз и bridge.

Чат и генерация кода после первой установки работают без интернета. GitHub и GitLab вызываются только по флагу `--push`, когда есть сеть, `origin` и токен.

## Этот компьютер

Процессор Intel Core i7-8565U, 4 ядра, встроенная графика Intel UHD 620, дискретной NVIDIA нет. Оперативной памяти 24 ГБ, и она часто занята браузером, SolidWorks или графическим редактором.

В проекте **одна** нейросеть без цензуры: **Qwen3.6-35B-A3B Uncensored (HauhauCS Aggressive)**, квант IQ4_XS, файл около 17,4 ГБ. Это MoE: всего 35B параметров, на токен работают около 3B, поэтому на CPU она заметно быстрее плотной 32B. Описание лежит в `models\model.json`, шаблон чата для вызовов инструментов Claude — в `templates\qwen3.6-35b-a3b-claude-compatible.jinja`. Файл модели общий с параллельным проектом `Сloud_Code` (жёсткая ссылка на том же диске, второй копии на 17 ГБ нет). Режим размышлений у таких весов выключен (`--reasoning off`).

Прежние Qwen2.5-Coder (3B, 7B, 14B, 32B, все кванты) лежат вне проекта, в `D:\Project\Neyro\models-qwen2.5-coder`. Текущий выбор и проверку железа показывает `CloudeCode.bat models`.

Сервер llama.cpp — сборка CPU b12431. Он занимает не больше 4 потоков, работает с приоритетом ниже обычного и слушает только `127.0.0.1:8766`. Файл читается через mmap, поэтому свободной памяти нужно около 10 ГБ, а не весь размер файла; при меньшем запасе модель не загружается, пока не закрыта тяжёлая программа или не указан `--force`. Если свободно меньше 4 ГБ, контекст уменьшается до 16384. Пока в памяти холодные эксперты, первые ответы медленные: их подгружает с диска.

Фотореалистичные картинки здесь не генерируются: диффузия на этом процессоре заняла бы всю память. Схемы собираются локально в SVG, PNG и Mermaid за доли секунды.

## Репозиторий и модель

Исходники, конфиги, агенты, навыки, документация и тесты лежат в репозитории <https://github.com/Andry495/CloudeCode_Local>. В репозиторий **не входят**: веса модели (`*.gguf`, 17,4 ГБ), `runtime\` (портативные Python, llama.cpp, MinGit и др.), `cache\`, `data\`, `work\`, ключи (`config\secrets.local.json`) и локальные настройки шлюза (`config\gateway.json`).

После `git clone`:

1. `python scripts\bootstrap.py` — скачает портативные компоненты в `runtime\` (нужен интернет).
2. Положите файл модели в `models\` под именем из `models\model.json` (`Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-IQ4_XS.gguf`): скопируйте из параллельного проекта `Сloud_Code\models` или скачайте GGUF у автора HauhauCS. Без модели работают остальные бэкенды (сеть, DeepSeek, Алиса, ГигаЧат).
3. Скопируйте `config\secrets.example.json` в `config\secrets.local.json` и впишите нужные ключи (или введите их на странице шлюза).

## Первый запуск

Пока `scripts/bootstrap.py` качает компоненты, нужен интернет. Дальше он не нужен.

```bat
python scripts\bootstrap.py
START.bat
```

`START.bat` спрашивает, куда подключить Claude (потом можно переключить на странице шлюза): `1` — локальная модель на этом ПК, `2` — сеть `http://192.168.10.110/`, `3` — оркестратор (окно браузера, провайдера выбирает по задаче), `4` — DeepSeek, `5` — Алиса, `6` — ГигаЧат. Для 4–6 канал берётся из настроек шлюза: ключ задан — API, иначе окно браузера. В окне браузера bridge на `127.0.0.1:8767` отдаёт Claude тот же `/v1/messages`, а запрос уходит в уже открытый чат: картинки рисует Алиса, правку фото и Kandinsky берёт ГигаЧат, код и обычный текст идут в DeepSeek. Для сети в `config\secrets.local.json` нужен `neyronet_api_key` вида `nnk_` и 64 hex-символа. Его один раз создаёт `scripts\create_openai_api_key.py` в проекте NeyroNet; в базу пишется только sha256, а шлюз передаёт ключ заголовком `Authorization: Bearer`. Окно Claude запускается с коротким системным промптом `config\claude\system-prompt.txt`, инструментами Read, Grep, Glob, Edit, Write, Bash и одной проверкой `check_syntax`. Встроенные WebFetch и WebSearch отключены: интернет и установка пакетов идут только по прямой просьбе. Служебные команды:

```bat
CloudeCode.bat doctor
CloudeCode.bat run --lang python "функция сложения и unittest"
CloudeCode.bat run --demo
CloudeCode.bat check --workspace work\проект
CloudeCode.bat diagram examples\scheme.txt
CloudeCode.bat mcp list
CloudeCode.bat mcp config
CloudeCode.bat connect 4
CloudeCode.bat serve-gateway
CloudeCode.bat keys
CloudeCode.bat keys --rotate
CloudeCode.bat stop
scripts\serve-model.bat
STOP.bat
```

`connect` принимает номер из меню `START.bat` (1 локальная, 2 сеть, 3 оркестратор, 4 DeepSeek, 5 Алиса, 6 ГигаЧат). `STOP.bat` выгружает модель, шлюз и оркестратор. Его стоит вызвать перед тяжёлым сеансом SolidWorks, если свободной памяти мало. `doctor` показывает, какие тяжёлые программы уже запущены. Самопроверка шлюза: `runtime\python\python.exe -m cloudecode.gateway --check`.

Готовый проект появляется в `work\`. Папку самого CloudeCode цикл не изменяет: рабочий каталог внутри установки может быть только в `work\`.

## Цикл

Один запуск `run` проходит весь путь:

1. Аналитик собирает цель и критерии приёмки.
2. Архитектор описывает модули и рисует схему.
3. Планировщик раскладывает шаги.
4. Профильный разработчик пишет файлы: PHP, Python, Perl, C#, Android, 1С или Arduino.
5. Ревьюер сверяет результат с критериями.
6. Тестировщик добавляет проверку, оркестратор её запускает.
7. Если проверка упала, разработчик получает вывод и правит код один раз.
8. После успешной проверки пишутся `VERSION`, `CHANGELOG.md`, локальный коммит и тег.

CLI `run` ходит в LLM через тот же шлюз `8765`, что и Claude.

Отчёт лежит в `data\sessions\...\REPORT.md` и в `docs\cloudecode` созданного проекта. Короткая память задач дописывается в `data\memory\MEMORY.md`.

Проверки делают не модель, а локальные команды: `unittest`, `php -l`, `perl -c`, `dotnet build`, `arduino-cli compile`, проверка парности блоков BSL. Gradle и эмулятор Android не запускаются при малом запасе памяти. Конфигуратор 1С, Android Studio и Arduino IDE сами не открываются.

## Навыки и MCP

Навыки лежат в `skills\`, роли агентов — в `agents\`. Оба каталога читаются из папки проекта.

Локальные MCP-серверы: filesystem, git, github, gitlab, php, python, perl, dotnet, android, onec, arduino, diagram, shell, analytics, windows, ubuntu, web, packages, stack. В окно Claude подключается только stack с инструментом `check_syntax`, чтобы не раздувать запрос к модели. Команда `CloudeCode.bat mcp config` печатает абсолютные пути для текущего расположения папки. После переноса команду нужно выполнить заново: пути изменятся, файлы останутся на месте.

## Анализ данных и машин

Сводка считается без модели и без интернета, чтобы не занимать память рядом с браузером и SolidWorks. Файлы лежат в папке проекта: таблицы и журналы где удобно, снимки машин в `data\inventory`, отчёты в `data\reports`.

```bat
CloudeCode.bat analyze --local
CloudeCode.bat analyze --table work\metrics.csv
CloudeCode.bat analyze --log work\app.log
CloudeCode.bat analyze --snapshot data\inventory\host.json
```

`--local` снимает эту Windows-машину: рабочая станция или сервер определяется по типу ОС. На другую Windows-машину копируется `collectors\windows\collect.ps1`, он только читает CPU, память, диски, службы, ошибки System за сутки и IPv4. На рабочую станцию или сервер Ubuntu копируется папка и выполняется `sh collectors/ubuntu/collect.sh data/inventory/host.json` системным python3. Готовый JSON той же схемы разбирается здесь. Пароли, ключи и командные строки процессов не собираются, и CloudeCode сам по сети на чужой хост не заходит.

Инструмент shell выполняет команду внутри выбранного рабочего каталога и не выходит в интернет сам по себе.

## GitHub и GitLab

Токены записываются в `config\secrets.local.json` (образец — `config\secrets.example.json`, там же поля ключей нейросетей):

```json
{
  "github_token": "",
  "gitlab_token": "",
  "gitlab_url": "https://gitlab.com"
}
```

Файл не попадает в репозиторий (`.gitignore`).

Без флага `--push` выпуск остаётся локальным, а карточка для повтора лежит в `data\outbox`. Когда появятся сеть, `origin` и токен:

```bat
CloudeCode.bat remote retry --push --workspace work\проект
```

Запрос к API обрывается за несколько секунд. Окно ввода пароля не открывается. Если сети нет, локальный тег сохраняется.

## Перенос

Скопируйте всю папку `CloudeCode_Local`, включая `models`, `runtime`, `cache`, `data` и `config` (либо клонируйте репозиторий и выполните шаги из раздела «Репозиторий и модель»). На другом 64-битном Windows запуск снова начинается с `START.bat`. Отдельная установка Python, модели или llama.cpp в профиль пользователя не требуется.

При копировании папки на другой диск жёсткая ссылка на модель превращается в обычный файл на 17 ГБ. В этой папке уже лежат портативный Python 3.12, llama.cpp, модель, MinGit, Arduino CLI, OneScript и GitLab CLI. PHP с windows.php.net с этой сети не скачался, .NET SDK в папку не встал: для C# используется установленный в системе `dotnet`. Ядра Arduino сохраняются в `runtime\arduino-data`. Android SDK и платформа 1С слишком велики и лицензионно чужие: они находятся на машине, если уже установлены, но внутрь папки не кладутся.

## Состав третьих сторон

- llama.cpp, сборка CPU b12431, лицензия MIT
- Python 3.12 embeddable, лицензия PSF
- модель Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive IQ4_XS (базовая модель Qwen, лицензию смотрите в карточке автора HauhauCS)
- MinGit (Git, GPL-2.0), Arduino CLI (GPL-3.0), OneScript, GitLab CLI

Их архивы остаются в `cache\downloads`, чтобы распаковку можно было повторить без сети.
