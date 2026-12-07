from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from cloudecode.paths import root
from cloudecode.results import fail, ok


def git_exe() -> str | None:
    bundled = root() / "runtime" / "git" / "cmd" / "git.exe"
    if bundled.exists():
        return str(bundled)
    found = shutil.which("git")
    return found


def run_git(workspace: Path, args: list[str], timeout: int = 60, env: dict | None = None) -> dict:
    exe = git_exe()
    if not exe:
        return fail("git не найден ни в runtime\\git, ни в PATH")
    merged = os.environ.copy()
    if env:
        merged.update(env)
    try:
        result = subprocess.run(
            [exe, "-C", str(workspace), "-c", "safe.directory=*", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=merged,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return fail(f"git {' '.join(args)} превысил {timeout} с", 124)
    text = ((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode != 0:
        return fail(text or f"git завершился с кодом {result.returncode}", result.returncode)
    return ok(text)


def ensure_repo(workspace: Path) -> dict:
    if (workspace / ".git").exists():
        return ok("репозиторий уже есть")
    created = run_git(workspace, ["init", "-b", "main"])
    if created["ok"]:
        return created
    created = run_git(workspace, ["init"])
    if not created["ok"]:
        return created
    return run_git(workspace, ["checkout", "-b", "main"])


def commit_all(workspace: Path, message: str) -> dict:
    created = ensure_repo(workspace)
    if not created["ok"]:
        return created
    ignore = workspace / ".gitignore"
    template = root() / "templates" / "workspace.gitignore"
    if not ignore.exists() and template.exists():
        ignore.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
    added = run_git(workspace, ["add", "-A"])
    if not added["ok"]:
        return added
    status = run_git(workspace, ["status", "--porcelain"])
    if not status["ok"]:
        return status
    if not status["text"].strip():
        return ok("нет изменений для коммита")
    return run_git(
        workspace,
        ["-c", "user.name=CloudeCode", "-c", "user.email=cloudecode@local", "commit", "-m", message],
    )


def current_remote(workspace: Path) -> str:
    result = run_git(workspace, ["remote", "get-url", "origin"])
    return result["text"].strip() if result["ok"] else ""


def push_head(workspace: Path, token: str = "") -> dict:
    env = {}
    if token:
        env = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: bearer {token}",
        }
    result = run_git(workspace, ["push", "-u", "origin", "HEAD"], timeout=20, env=env)
    if token and token in result["text"]:
        result["text"] = result["text"].replace(token, "***")
    return result


def tag_version(workspace: Path, version: str, message: str) -> dict:
    name = version if version.startswith("v") else f"v{version}"
    existing = run_git(workspace, ["tag", "--list", name])
    if existing["ok"] and name in existing["text"].split():
        return ok(f"тег {name} уже есть")
    return run_git(
        workspace,
        ["-c", "user.name=CloudeCode", "-c", "user.email=cloudecode@local", "tag", "-a", name, "-m", message[:500] or name],
    )
