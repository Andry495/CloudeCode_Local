---
id: github
title: GitHub
triggers:
---
Токен хранится в config/secrets.local.json в поле github_token и уезжает вместе с папкой. Запросы идут на https://api.github.com с таймаутом около 8 секунд. Без сети или без токена команда не зависает: результат пишется в data/outbox. Доступны пользователь, issue, pull request и релиз. Push не спрашивает пароль в консоли.
