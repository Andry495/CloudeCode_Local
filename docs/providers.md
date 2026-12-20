# Внешние модели и ключи LiteLLM

Сейчас шлюз CloudCode ходит только в локальную Qwen: `openai/<alias>` на `http://127.0.0.1:8081/v1`. Ключ `sk-local` из `model.json` — master key шлюза и пароль админки, не ключ облачного провайдера. Claude и Cline получают отдельные ключи LiteLLM: `cloudcode-claude` и `cloudcode-cline`.

LiteLLM 1.114.2 в `runtime/python` умеет больше сотни провайдеров. Ключ выдаёт провайдер. LiteLLM его только подставляет. Список: [docs.litellm.ai/docs/providers](https://docs.litellm.ai/docs/providers). Как задавать ключ: [docs.litellm.ai/docs/set_keys](https://docs.litellm.ai/docs/set_keys).

Официальный API провайдера регистрируется в LiteLLM: нужны URL, ключ и HTTP API. Страница браузерного чата без такого ключа в LiteLLM напрямую не добавляется. Её подключает отдельный OpenAI-совместимый шлюз, а агент по-прежнему ходит только в LiteLLM. Подробности: [browser-gateway.md](browser-gateway.md).

Сведения о бесплатных лимитах и доступе из России сверены 20 декабря 2026. Лимиты провайдеры меняют: перед подключением смотрите их текущую страницу.

## Как добавить модель

`serve-gateway.ps1` при каждом старте переписывает `workspace/litellm/config.generated.yaml` и оставляет один локальный alias из `model.json`. Имена Claude маршрутизируются через `model_group_alias`, без повторной записи той же модели. `store_model_in_db: true`: модель, добавленная в админке, сохраняется в PostgreSQL и не стирается этой перезаписью. Облачную модель можно добавить в админке или в генерацию конфига рядом с локальной, не вместо неё. Ключ провайдера в репозиторий не кладётся.

Пример для официального DeepSeek:

```yaml
- model_name: deepseek-flash
  litellm_params:
    model: deepseek/deepseek-flash
    api_key: os.environ/DEEPSEEK_API_KEY
```

Ключ не пишут в репозиторий. Его кладут в переменную окружения процесса шлюза. Для Claude и Cline модель должна уметь вызов инструментов.

## Где взять ключ

| Провайдер | Где ключ | Префикс | Переменная | Что важно |
|---|---|---|---|---|
| DeepSeek | [platform.deepseek.com/api_keys](https://platform.deepseek.com/api_keys) | `deepseek/` | `DEEPSEEK_API_KEY` | Официальный API. Модель `deepseek-flash` сейчас обслуживает DeepSeek-V4.1-Flash. Бесплатного тарифа нет. Документация: [api-docs.deepseek.com](https://api-docs.deepseek.com/) |
| Z.AI / GLM | [z.ai/manage-apikey/apikey](https://z.ai/manage-apikey/apikey) | `zai/` | `ZAI_API_KEY` | LiteLLM помечает `glm-4.5-flash` как free tier. Актуальный список моделей смотрите на z.ai |
| Qwen Cloud / DashScope | консоль Model Studio, страница API Key | `qwencloud/` или `dashscope/` | `QWENCLOUD_API_KEY` или `DASHSCOPE_API_KEY` | Международный адрес `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` |
| NVIDIA NIM | [build.nvidia.com](https://build.nvidia.com), Get API Key | `nvidia_nim/` | `NVIDIA_NIM_API_KEY` | Адрес `https://integrate.api.nvidia.com/v1`. Бесплатны только модели с меткой Free Endpoint |
| Google Gemini | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | `gemini/` | `GEMINI_API_KEY` | Бесплатный tier есть. России нет в [списке регионов](https://aistudio.google.com/docs/available-regions) |
| Groq | [console.groq.com/keys](https://console.groq.com/keys) | `groq/` | `GROQ_API_KEY` | Бесплатный лимит есть. Доступ из РФ отдельно не подтверждён |
| OpenRouter | [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys) | `openrouter/` | `OPENROUTER_API_KEY` | Один ключ на много моделей. Сторонние проверки в ноябре 2026 писали про 403 с российских IP |

## Ролик про бесплатный DeepSeek на NVIDIA

Ролик [БЕСПЛАТНО DeepSeek 4.1 FLASH](https://www.youtube.com/shorts/-Wb1F3HTzpM) предлагает взять ключ на build.nvidia.com и вызвать DeepSeek через NVIDIA.

На 20 декабря 2026 страница [deepseek-ai/deepseek-v4.1-flash](https://build.nvidia.com/deepseek-ai/deepseek-v4.1-flash) пишет: Free Endpoint deprecated. Тот же статус у проверенных страниц DeepSeek V4 Pro, V4 Flash, V3.2 и R1. Бесплатные endpoint в каталоге NVIDIA ещё есть у других моделей, это уже не бесплатный DeepSeek из ролика.

Официальный конфиг NVIDIA `otp-unsupported-countries.yaml` включает `RU`. С номером +7 ключ обычной SMS-проверкой не выдаётся. Поддержка NVIDIA: [форум NIM](https://forums.developer.nvidia.com/) и `help@build.nvidia.com`.

Для DeepSeek V4.1 Flash рабочий официальный путь — ключ на platform.deepseek.com и префикс `deepseek/`.

## Браузерный чат и официальный API

| Что есть | Куда добавлять |
|---|---|
| Ключ официального API | LiteLLM, админка `/ui` |
| Сетевой сервер с OpenAI API | LiteLLM |
| Открытая страница чата без API-ключа | Браузерный шлюз, затем эта модель регистрируется в LiteLLM |
| Пароль или cookie страницы | Только настройки браузерного шлюза, не репозиторий и не агент |

Пока браузерный шлюз не переписан, рабочий способ подключить DeepSeek, Alice или GigaChat — официальный ключ в LiteLLM, если он есть.

## Что остаётся локальным

Даже с облачной моделью агенты ходят в `http://127.0.0.1:8080`. Облачный ключ знает только шлюз. Локальная Qwen остаётся моделью по умолчанию, пока конфиг явно не добавит другой `model_name`.
