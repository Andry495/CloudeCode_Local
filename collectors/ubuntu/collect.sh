#!/bin/sh
# Запускать из корня проекта на Ubuntu: sh collectors/ubuntu/collect.sh data/inventory/host.json
ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
exec python3 "$ROOT/collectors/host_collect.py" "$@"
