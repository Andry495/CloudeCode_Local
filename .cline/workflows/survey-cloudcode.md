# survey-cloudcode

Полный анализ набора для модернизации **по зонам**, без dump дерева.

1. `bin\ledger.cmd status --compact` и `search survey`
2. Если нет survey-next — создать по скилу `cloudcode-survey` (архитектура, модель, шлюз, агенты, ledger, graphify/docs, сводка)
3. Взять **один** открытый `survey:…`
4. `.\bin\graphify.cmd query "…"` → 2–5 файлов → `bin\ledger.cmd add note "survey/…"` → `done <id>`
5. Если окно забито — остановиться; иначе следующий survey-next
6. Когда survey-next кончились — `decision` + `modernize:` next-пункты, показать пользователю

Запрещено: `-Recurse` по workspace/runtime/claude-home. Разрешено: одноуровневый листинг зоны.
