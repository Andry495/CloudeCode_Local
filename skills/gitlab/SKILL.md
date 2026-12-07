---
id: gitlab
title: GitLab
triggers:
---
Токен лежит в gitlab_token, адрес сервера — в gitlab_url. По умолчанию это https://gitlab.com, для своего сервера поменяй адрес. Выпуск создаётся через /api/v4/projects/.../releases. Таймаут короткий. Если сервер недоступен, карточка остаётся в data/outbox, локальный тег не теряется.
