from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


def parse_remote(url: str) -> dict | None:
    raw = url.strip()
    if not raw:
        return None
    if raw.startswith("git@"):
        host, path = raw[4:].split(":", 1)
    elif "://" in raw:
        parsed = urllib.parse.urlparse(raw)
        host = parsed.hostname or ""
        path = parsed.path.lstrip("/")
    else:
        return None
    path = path[:-4] if path.endswith(".git") else path
    if not host or "/" not in path:
        return None
    if "github" in host:
        kind = "github"
    elif "gitlab" in host:
        kind = "gitlab"
    else:
        kind = "other"
    return {"host": host, "path": path, "kind": kind, "url": raw}


def _request(url: str, method: str, headers: dict, payload: dict | None, timeout: int) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            body = json.loads(raw) if raw else {}
            return {"ok": True, "code": response.status, "data": body, "text": raw[:1500]}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:1500]
        return {"ok": False, "code": exc.code, "text": body, "data": {}}
    except Exception as exc:
        return {"ok": False, "code": 0, "text": f"сеть недоступна или сервер не ответил: {exc}", "data": {}}


def github(token: str, method: str, path: str, payload: dict | None = None, timeout: int = 8) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "CloudeCode"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return _request("https://api.github.com" + path, method, headers, payload, timeout)


def gitlab(base: str, token: str, method: str, path: str, payload: dict | None = None, timeout: int = 8) -> dict:
    headers = {"User-Agent": "CloudeCode"}
    if token:
        headers["PRIVATE-TOKEN"] = token
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return _request(base.rstrip("/") + path, method, headers, payload, timeout)


def create_remote_release(remote: dict, version: str, notes: str, secrets: dict, timeout: int = 8) -> dict:
    tag = version if version.startswith("v") else f"v{version}"
    if remote["kind"] == "github":
        owner, repo = remote["path"].split("/", 1)
        if "/" in repo:
            return {"ok": False, "text": "Для GitHub ожидается адрес owner/repo."}
        return github(
            secrets.get("github_token", ""),
            "POST",
            f"/repos/{owner}/{repo}/releases",
            {"tag_name": tag, "name": tag, "body": notes},
            timeout,
        )
    if remote["kind"] == "gitlab":
        project = urllib.parse.quote(remote["path"], safe="")
        base = secrets.get("gitlab_url") or f"https://{remote['host']}"
        return gitlab(
            base,
            secrets.get("gitlab_token", ""),
            "POST",
            f"/api/v4/projects/{project}/releases",
            {"tag_name": tag, "name": tag, "description": notes},
            timeout,
        )
    return {"ok": False, "text": "Удалённый адрес не похож на GitHub или GitLab."}
