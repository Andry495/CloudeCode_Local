# Журнал между перезапусками (SQLite)

Источник правды: `workspace/agent-memory/ledger.sqlite` через `bin\ledger.cmd`.
`PROGRESS.md` — только slim-выгрузка, не копите в него историю.

В начале задачи:
```
bin\ledger.cmd status --compact
```
Продолжай с пунктов «Следующий шаг» (есть id).

Поиск по прошлому (не читай всю БД в чат):
```
bin\ledger.cmd search "ключевое слово"
```

В конце шага:
```
bin\ledger.cmd done <id>
bin\ledger.cmd add next "следующий пункт"
```

Не полагайся только на историю чата. Не делай `Get-ChildItem -Recurse`.