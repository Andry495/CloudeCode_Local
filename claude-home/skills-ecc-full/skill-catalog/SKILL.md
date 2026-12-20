---
name: skill-catalog
description: "Ищет скилы, MCP и хуки и ставит их в эту папку, когда задача без них не делается. Скил читается сразу, правило хука срабатывает на следующем действии, MCP появляется после следующего запуска CloudCode."
---

# Каталог скилов, MCP и хуков

Всё ставится только внутрь этой папки CloudCode. В профиль Windows и в `~/.claude` ничего не писать.

Команды из корня папки через переносной Python:

```
runtime\python\python.exe workspace\skill-catalog\catalog.py search слова
runtime\python\python.exe workspace\skill-catalog\catalog.py install owner/repo/папка
runtime\python\python.exe workspace\skill-catalog\catalog.py mcp search слова
runtime\python\python.exe workspace\skill-catalog\catalog.py mcp enable имя
runtime\python\python.exe workspace\skill-catalog\catalog.py hook list
runtime\python\python.exe workspace\skill-catalog\catalog.py hook add имя --event file --action warn --pattern шаблон --message текст
```

## Что выбрать

Скил — это способ сделать вид работы: документ, ревью, сеть, интерфейс. Если подходящий скил уже стоит, прочитай его `SKILL.md` и работай по нему. Если нет, `search`, затем `install`, затем сразу прочитай поставленный `SKILL.md`. Ждать перезапуска для скила не нужно.

MCP — это внешний инструмент: GitHub, база, браузер, документация. Сначала `mcp search`. Если сервер в списке «Уже включены», вызывай его инструмент. Если он выключен и задача без него не делается, `mcp enable`. Ключ не выдумывать: если команда просит `--env`, спроси значение у пользователя. Инструменты нового MCP появляются после следующего `Start-CloudCode.bat`. В этом же окне их ещё нет.

Хук — это постоянная проверка, которая должна срабатывать сама. Хуки ECC уже стоят и сами проверяют команды, правки и конец сессии. Новую проверку под задачу пиши правилом `hook add`. Уже подключённый runtime подхватит файл `.claude/hookify.<имя>.local.md` на следующем действии. `settings.json` и чужие скрипты хуков из интернета не переписывать.

Ставь только то, без чего текущая задача не делается. Уже стоящее повторно не качай.
