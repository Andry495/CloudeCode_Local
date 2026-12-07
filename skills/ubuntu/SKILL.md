---
id: ubuntu
title: Ubuntu
triggers: ubuntu, убунту, linux, journalctl, systemctl
---
Снимок рабочей станции или сервера Ubuntu снимается на самой машине: sh collectors/ubuntu/collect.sh data/inventory/host.json. Нужен системный python3. Скрипт читает /proc, диски ext4/xfs/btrfs, systemctl --failed, journalctl -p err и IPv4. Файлы теней, ключи и домашние каталоги не читаются. JSON той же схемы cloudecode.host.v1 разбирает ubuntu.summarize уже на этой Windows-папке, без сети.
