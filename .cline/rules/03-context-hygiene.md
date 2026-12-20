# Гигиена контекста ≠ запрет полного анализа

Окно ~32k. **Полный разбор проекта нужен** — workflow **survey-cloudcode**: зоны по очереди → graphify → заметки в ledger.

## Запрещено (Autocompact thrashing)

- `Get-ChildItem -Recurse`, `ls -R`, `tree`, массовый обход `runtime|node_modules|graphify-out|models`
- Read без `limit` / `limit>120` / целый файл ≫80KB (в т.ч. `ecc/ecc2/src/main.rs` ~450KB)
- Путать ECC `ecc/ecc2` с драйвером CloudCode (`model-profile` / `serve-model` / gateway)
- Читать пачкой ECC `rules/ecc/common/*.md`
- Пихать весь `GRAPH_REPORT.md` / `graph.json` в чат

## Разрешено и ожидаемо

- Одноуровневый листинг каталога зоны
- `graphify query|path|explain --budget 800` по одному вопросу
- `bin\ledger.cmd status|search|add note`
- 2–4 файла за проход с Read + **limit≤120** (+ offset); тот же кусок повторно не читать

## Старт

1. `bin\ledger.cmd status --compact`
2. Нужен обзор/модернизация целиком → скил **cloudcode-survey** или workflow `survey-cloudcode`
3. Уже есть план → **cloudcode-continue** / `continue-cloudcode`

Tool JSON всегда валидный; пустой `run_commands()` недопустим.
