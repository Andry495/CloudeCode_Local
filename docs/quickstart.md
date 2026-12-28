# Быстрый старт

1. Скопируйте папку CloudCode на Windows 64-bit (после копирования пути переписываются сами).
2. Claude: двойной щелчок по `Start-CloudCode.bat`. Cline: `Start-Cline.bat`.
3. Если в `runtime\` нет Node, LiteLLM или PostgreSQL, первый запуск сам скачает их в эту папку.
4. Дождитесь окон: **модель** (`8081`) и **шлюз** (`8080`). Шлюз сам поднимает PostgreSQL на `5433`. Окна не закрывайте.
5. В консоли появится фрагмент журнала «Следующий шаг» — агент должен продолжать с него.

Cursor / Grok: откройте эту папку как workspace — те же `AGENTS.md` / `CLAUDE.md` / журнал.

Claude и Cline после запуска смотрят только на LiteLLM. На одном ПК это `http://127.0.0.1:8080`. Если рядом лежит `route.json` с чужим `gatewayHost`, на этом компьютере стартует только агент: `Start-CloudCode.bat` или `Start-Cline.bat`. Модель и LiteLLM в этом случае уже работают на указанном ПК, там их поднимают ярлыками `Start-ModelHost.bat` и `Start-LiteLLMHost.bat`. На хосте `route.json` не кладут. Модель переключают в админке `/ui`. `Start-CloudCode-Web` в эту проверку не входит: он относится к прежнему мосту чатов.

Подробно про хост idea2, клиент и сетевые адреса: [remote.md](remote.md). Окно llama 32768, declared Claude 43720, autocompact и окна Cloud.ru/Sber: [context.md](context.md).

## Проверка, что всё живо

| Адрес | Что видно |
|---|---|
| http://127.0.0.1:8081/ | Страница модели: графики скорости и нагрузки, слот, лог. История графиков до суток. Если есть `runtime\listen-lan`, та же страница открывается как `http://имя-пк:8081/` |
| http://127.0.0.1:8080/health/liveliness | LiteLLM жив (`I'm alive!`) |
| http://127.0.0.1:8080/ui | Админка: логин `admin`, пароль `sk-local`. Ключи агентов: `cloudcode-claude`, `cloudcode-cline` |
| 127.0.0.1:5433 | Portable PostgreSQL админки, только localhost |
| http://idea2:8081/ и http://idea2:8080/ui | Те же страницы хоста, если на нём есть `runtime\listen-lan` |

Пока модель долго считает, llama шлёт ping каждые 5 с, LiteLLM — каждые 10 с. Иначе клиент рвёт тишину.

## Память

- На 32 ГБ RAM закройте браузер перед стартом (~20 ГБ свободно).
- GTX 1060 6 ГБ не вмещает веса: эксперты частично в RAM, карта держит горячий кусок через Vulkan.
- Карта от ~20 ГБ VRAM (MI50, V100, 3090…) может забрать файл целиком.

Подробности: [model.md](model.md), [architecture.md](architecture.md), [remote.md](remote.md).
