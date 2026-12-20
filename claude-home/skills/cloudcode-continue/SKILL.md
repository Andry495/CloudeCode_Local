---
name: cloudcode-continue
description: "Продолжает работу над CloudCode после перезапуска по ledger (status/done/next). Если нужно сначала понять весь проект — переключись на скил cloudcode-survey."
---

# Продолжение CloudCode

Если пользователь просит разобрать/модернизировать набор целиком, а в ledger ещё нет `survey:` / `modernize:` — сначала скил **cloudcode-survey**, потом этот.

## При старте любой сессии

1. `bin\ledger.cmd status --compact` (или slim `PROGRESS.md`) — не весь прошлый лог.
2. Возьми пункты «Следующий шаг» по id по порядку.
3. По коду — `graphify query`; по прошлым решениям — `bin\ledger.cmd search "…"`.
4. Не делай `-Recurse` по тяжёлым деревьям; полный охват — через survey по зонам.

## Во время работы

- Один next-пункт → проверяемый результат → `bin\ledger.cmd done <id>`.
- Новые приложения — в `workspace/`. Инфраструктуру набора править можно.
- После правок кода: `.\bin\graphify.cmd update .`.

## Перед паузой, compact или концом хода

```
bin\ledger.cmd done <id>
bin\ledger.cmd add next "…"
bin\ledger.cmd add decision "…"   # если зафиксировали выбор
```

`export-md` обычно уже вызван из add/done. Источник правды — `ledger.sqlite`, не растущий markdown.
