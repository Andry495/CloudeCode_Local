from __future__ import annotations

import json
import time
from pathlib import Path

from cloudecode.config import load_config
from cloudecode.paths import root
from cloudecode.remote import create_remote_release, parse_remote
from cloudecode.results import fail, ok, skip
from cloudecode.vcs import current_remote, push_head


def write_outbox(record: dict) -> Path:
    folder = root() / "data" / "outbox"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("%Y%m%d-%H%M%S.json")
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def latest_outbox(workspace: Path) -> dict | None:
    folder = root() / "data" / "outbox"
    if not folder.exists():
        return None
    for path in sorted(folder.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        saved = data.get("workspace")
        if saved and Path(saved).resolve() == workspace.resolve():
            return data
    return None


def publish_release(workspace: Path, version: str, notes: str, push: bool, pending: str) -> dict:
    record = {
        "workspace": str(workspace),
        "version": version,
        "notes": notes,
        "pending": pending,
    }
    if not push:
        record["reason"] = pending or "удалённая публикация ждёт флаг --push"
        path = write_outbox(record)
        return skip(f"Удалённый выпуск не отправлялся. Карточка: {path.name}. Позже: CloudeCode.bat remote retry --push --workspace .")
    url = current_remote(workspace)
    record["remote"] = url
    if not url:
        record["reason"] = "у каталога нет origin"
        write_outbox(record)
        return skip("origin не настроен. Локальный git-тег на месте.")
    remote = parse_remote(url)
    if not remote or remote["kind"] not in {"github", "gitlab"}:
        record["reason"] = "origin не GitHub и не GitLab"
        write_outbox(record)
        return skip(record["reason"])
    secrets = load_config()["secrets"]
    token_name = "github_token" if remote["kind"] == "github" else "gitlab_token"
    token = secrets.get(token_name, "")
    if not token:
        record["reason"] = f"пустой {token_name}"
        write_outbox(record)
        return fail(f"В config/secrets.local.json не заполнен {token_name}.")
    pushed = push_head(workspace, token)
    if not pushed["ok"]:
        record["reason"] = pushed["text"]
        write_outbox(record)
        return fail("Push не выполнен, карточка осталась в data/outbox. " + pushed["text"])
    timeout = int(load_config().get("remote", {}).get("timeout_sec", 8))
    released = create_remote_release(remote, version, notes, secrets, timeout)
    if not released["ok"]:
        record["reason"] = released.get("text", "")
        write_outbox(record)
        if released.get("code") == 0:
            return fail("Сеть недоступна. Локальный выпуск сохранён, повтор: remote retry --push.")
        return fail("Сервер отклонил выпуск: " + released.get("text", ""))
    return ok(f"Выпуск {version} опубликован на {remote['kind']}.")
