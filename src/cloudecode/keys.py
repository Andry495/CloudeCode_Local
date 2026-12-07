"""Служебные ключи, которые создаются сами и подставляются без участия пользователя.

gateway_key — ключ Claude Code для входа в шлюз (ANTHROPIC_AUTH_TOKEN).
model_key   — ключ шлюза для входа в локальную модель (llama-server, LLAMA_API_KEY).
Файл config/keys.local.json не попадает в репозиторий.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from cloudecode.paths import root

NAMES = {"gateway_key": "ccg_", "model_key": "ccm_"}
_CACHE: dict = {"mtime": None, "data": {}}


def path() -> Path:
    return root() / "config" / "keys.local.json"


def _valid(value) -> bool:
    return isinstance(value, str) and len(value) >= 32


def load() -> dict:
    """Читает ключи, ничего не создавая (для шлюза на каждый запрос)."""
    file_path = path()
    try:
        mtime = file_path.stat().st_mtime_ns
    except OSError:
        return {}
    if _CACHE["mtime"] == mtime:
        return dict(_CACHE["data"])
    try:
        data = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    _CACHE.update(mtime=mtime, data=data)
    return dict(data)


def ensure(rotate: bool = False) -> dict:
    """Создаёт недостающие ключи (или все заново при rotate) и возвращает их."""
    data = {} if rotate else load()
    changed = rotate
    for name, prefix in NAMES.items():
        if not _valid(data.get(name)):
            data[name] = prefix + secrets.token_urlsafe(32)
            changed = True
    if changed:
        file_path = path()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        temp = file_path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, file_path)
        _CACHE["mtime"] = None
    return {name: data[name] for name in NAMES}


def gateway_key() -> str:
    return ensure()["gateway_key"]


def model_key() -> str:
    return ensure()["model_key"]


def mask(value: str) -> str:
    return value[:8] + "…" + value[-4:] if value and len(value) > 14 else "(нет)"
