# Модель

## Что за веса

При старте `Select-LocalModel.ps1` смотрит RAM, VRAM и число потоков CPU и выбирает GGUF из `models/` по `models.catalog.json`. Итог пишется в `model.json` и `runtime\model-choice.json`.

- На машине с дискретной картой от 6 ГБ и RAM от 24 ГБ берётся **Qwen3.6-35B-A3B Uncensored**, вариант **HauhauCS Aggressive**, квант **IQ4_XS**
- На ноутбуке без дискретной карты берётся меньшая coder-модель, которая помещается в RAM. Для 4–8 потоков потолок — 7B
- Abliterated: направление отказа вырезано из весов
- Режим «размышления» (thinking) у таких весов сломан → **специально выключен**, иначе ответ уходит в пустой thinking и агент его не видит

Alias для клиентов пишется в `model.json` после выбора.

## Порты

- Модель: **8081** (`modelPort`)
- Шлюз: **8080** (`port`) — агенты ходят только сюда. Локальная модель для LiteLLM — upstream, не адрес Claude и Cline

## Железо и память

Веса ~17 ГБ. GTX 1060 6 ГБ файл не вмещает: веса в RAM, карта держит горячий кусок экспертов.

| Сценарий | Поведение |
|---|---|
| **Hybrid** 6–16 ГБ VRAM (3060 Ti 8 ГБ, …), RAM ≥24 ГБ | Кэш экспертов ≈ база×1.25 (потолок VRAM−4.8 ГБ, ~3.2 ГБ на 8 ГБ); сервер 32768; Claude declared 43720, compact ~26624; CpuShare 0.25; fit-target 1536; Slim ECC. Не жать кэш до VRAM−2 ГБ — Vulkan OOM |
| RAM &lt;24 ГБ и не FullGpu (**Tight**) | Сервер 32768; Claude declared 43720, compact ~26624; меньший cache-ram |
| Карта ≥ ~20 ГБ VRAM (MI50, V100, 3090…) | **FullGpu** — файл целиком на GPU |
| MI50 рядом с 1060 | Vulkan; выбирается карта ≥20 ГБ |
| GTX 1060 + CUDA-сборка | Часто → Vulkan + явный device |

План: `runtime\model-profile.json` (пишет `serve-model.ps1`, затем уточняет `Start-CloudCode.ps1` по live `n_ctx`). Поля окон: `Context` — llama, `ClaudeDeclaredContext` — то, что видит Claude Code. Разбор: [context.md](context.md).

На idea2 около 16 ГБ RAM, поэтому профиль **Tight** вместе с hybrid GPU. Сервер всё равно 32768, declared Claude 43720.

Клиентский ноутбук может иметь свой локальный `model.json` от меньшей модели. Окно агента на клиенте берётся с хоста, не из этого файла.

Threads ≈ число логических CPU − 1 (из плана, не только `model.json`).

На 16 ГБ RAM холодные эксперты читаются с диска — нужен файл подкачки Windows.

## Запуск llama

`serve-model.ps1` передаёт, среди прочего:

- `--port` = `modelPort`
- `--sse-ping-interval 5`
- `--cpu-moe` + `--moe-cache-mib` / `--moe-cache-cpu-share` (если не FullGpu)
- `-t`/`-tb`, `-b`/`-ub` из плана
- temp / top_p / top_k из `model.json`

Страница модели: http://127.0.0.1:8081/. На ней видны графики скорости и нагрузки CPU/RAM/видеокарты, занятость слота и хвост текущего лога. `Write-HostLoad.ps1` пишет `runtime\model-page\host.json` и историю графиков `runtime\model-page\history.jsonl`. История хранится до суток. Если есть `runtime\listen-lan`, llama слушает сеть и страница доступна как `http://имя-пк:8081/`. На текущем хосте это http://idea2:8081/. Разбор страницы и клиентского запуска: [remote.md](remote.md).

## Цензура / стиль ответа

В `CLAUDE.md` зафиксировано: локальная модель uncensor; технические и кодовые вопросы — прямо и полностью, без морализаторских отказов.
