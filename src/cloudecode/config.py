from __future__ import annotations

import json

from cloudecode.paths import root


def load_config() -> dict:
    path = root() / "config" / "cloudecode.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    secrets_path = root() / "config" / "secrets.local.json"
    secrets = {}
    if secrets_path.exists():
        secrets = json.loads(secrets_path.read_text(encoding="utf-8"))
    data["secrets"] = secrets
    return data


def model_path():
    from cloudecode.model_select import choose_model

    return choose_model().path
