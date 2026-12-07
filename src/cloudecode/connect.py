"""Выбор бэкенда: Claude всегда ходит в шлюз; шлюз — в local / network / orchestrator."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from cloudecode.config import load_config
from cloudecode.paths import root

_SAFE = re.compile(r"[A-Za-z0-9_.:/-]+\Z")


def connection_path():
    return root() / "cache" / "run" / "connection.json"


def gateway_endpoint() -> str:
    cfg = load_config()
    port = int((cfg.get("model") or {}).get("gateway_port") or 8765)
    return f"http://127.0.0.1:{port}"


def model_endpoint() -> str:
    cfg = load_config()
    host = cfg["model"].get("host", "127.0.0.1")
    port = int(cfg["model"].get("port", 8766))
    return f"http://{host}:{port}"


def load_connection() -> dict:
    fallback = {
        "target": "local",
        "base_url": gateway_endpoint(),
        "upstream": model_endpoint(),
        "model": "cloudecode",
        "adapt": True,
        "api_key": "",
    }
    path = connection_path()
    if not path.is_file():
        return fallback
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        return fallback
    target = data.get("target")
    if target not in {"local", "network", "browser", "orchestrator", "deepseek", "alice", "gigachat"}:
        return fallback
    if target == "orchestrator":
        target = "browser"
    adapt = data.get("adapt")
    if adapt is None:
        adapt = target == "local"
    return {
        "target": target,
        "base_url": str(data.get("base_url") or fallback["base_url"]).rstrip("/"),
        "upstream": str(data.get("upstream") or fallback["upstream"]).rstrip("/"),
        "model": str(data.get("model") or fallback["model"]),
        "adapt": bool(adapt),
        "api_key": str(data.get("api_key") or ""),
    }


def claude_env(base_url: str, model: str, api_key: str) -> dict:
    return {
        "ANTHROPIC_BASE_URL": base_url.rstrip("/"),
        "ANTHROPIC_AUTH_TOKEN": api_key,
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_SMALL_FAST_MODEL": model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "32768",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "4096" if model == "orchestrator" else "1024",
    }


def normalize_target(value: str) -> str:
    cleaned = value.strip().lower()
    if cleaned in {"", "1", "local", "л"}:
        return "local"
    if cleaned in {"2", "network", "net", "с"}:
        return "network"
    if cleaned in {"3", "orchestrator", "browser", "о", "оркестратор"}:
        return "orchestrator"
    if cleaned in {"4", "deepseek"}:
        return "deepseek"
    if cleaned in {"5", "alice", "алиса"}:
        return "alice"
    if cleaned in {"6", "gigachat", "гигачат"}:
        return "gigachat"
    raise ValueError("Нужно выбрать цифру от 1 до 6.")


def prompt_target() -> str:
    print("Куда подключить Claude? (потом можно переключить на странице шлюза)")
    print("  1  локальная модель на этом ПК")
    print("  2  сеть http://192.168.10.110/")
    print("  3  оркестратор: окно браузера, провайдер выбирается сам")
    print("  4  DeepSeek (API-ключ или окно браузера)")
    print("  5  Алиса (API-ключ или окно браузера)")
    print("  6  ГигаЧат (API-ключ или окно браузера)")
    return normalize_target(input("Выбор [1]: "))


def _check_values(env: dict) -> None:
    for key, value in env.items():
        if not _SAFE.fullmatch(value):
            raise ValueError(f"Поле {key} содержит символ, который нельзя записать в запуск.")


def _write_settings(env: dict) -> None:
    for relative in ("config/claude/settings.json", ".claude/settings.local.json"):
        path = root() / relative
        data = {}
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                data = {}
        current = data.get("env") if isinstance(data.get("env"), dict) else {}
        current.pop("ANTHROPIC_API_KEY", None)
        current.update(env)
        data["env"] = current
        perms = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
        perms["defaultMode"] = "acceptEdits"
        deny = [item for item in (perms.get("deny") or []) if isinstance(item, str)]
        for rule in ("WebFetch", "WebSearch"):
            if rule not in deny:
                deny.append(rule)
        perms["deny"] = deny
        if env.get("ANTHROPIC_MODEL") == "orchestrator":
            allow = [item for item in (perms.get("allow") or []) if isinstance(item, str)]
            for rule in ("Bash(dotnet build *)", "Bash(dotnet run *)", "Bash(python *)", "Bash(python3 *)"):
                if rule not in allow:
                    allow.append(rule)
            perms["allow"] = allow
        data["permissions"] = perms
        data["attribution"] = {"commit": "", "pr": ""}
        if env.get("ANTHROPIC_MODEL") == "orchestrator":
            data["enabledMcpjsonServers"] = []
        elif not data.get("enabledMcpjsonServers"):
            data["enabledMcpjsonServers"] = ["stack-check"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_bat(env: dict) -> None:
    path = root() / "cache" / "run" / "claude-env.bat"
    path.parent.mkdir(parents=True, exist_ok=True)
    web = env.get("ANTHROPIC_MODEL") == "orchestrator"
    prompt = root() / "config" / "claude" / ("system-prompt-web.txt" if web else "system-prompt.txt")
    mcp = root() / "config" / "claude" / "mcp.empty.json" if web else root() / ".mcp.json"
    lines = ["@echo off", f'set "CLAUDE_CONFIG_DIR={root()}\\config\\claude"', "set ANTHROPIC_API_KEY="]
    lines.extend(f'set "{key}={value}"' for key, value in env.items())
    lines.append(f'set "CLAUDE_PROMPT={prompt}"')
    lines.append(f'set "CLAUDE_MCP={mcp}"')
    lines.append("set CLAUDE_BARE=1" if web else "set CLAUDE_BARE=")
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))


def _save_connection(
    target: str,
    *,
    upstream: str,
    model: str,
    adapt: bool,
    api_key: str = "",
) -> None:
    path = connection_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    stored_target = "browser" if target == "orchestrator" else target
    path.write_text(
        json.dumps(
            {
                "target": stored_target,
                "base_url": gateway_endpoint(),
                "upstream": upstream.rstrip("/"),
                "model": model,
                "adapt": adapt,
                "api_key": api_key,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _network_key() -> str:
    key = str(load_config()["secrets"].get("neyronet_api_key") or "").strip()
    if not key:
        raise RuntimeError(
            "В config\\secrets.local.json пустое поле neyronet_api_key. "
            "Ключ NeyroNet создаётся один раз в проекте NeyroNet скриптом scripts\\create_openai_api_key.py: "
            "это nnk_ и 64 hex-символа. В базу попадает только sha256, а клиент передаёт сам ключ заголовком Authorization: Bearer."
        )
    return key


def _probe_network(base_url: str, api_key: str) -> str:
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1/models",
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "CloudeCode"},
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("Сеть ответила 401: ключ neyronet_api_key не принят.") from exc
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Сеть ответила HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"Нет ответа от {base_url}: {exc}") from exc
    names = [str(item.get("id")) for item in payload.get("data") or [] if item.get("id")]
    shown = ", ".join(names[:8]) or "список пуст"
    return f"Сеть отвечает. Модели: {shown}."


def _write_mcp(enabled: bool = True) -> None:
    if enabled:
        python = root() / "runtime" / "python" / "python.exe"
        script = root() / "mcp" / "stdio_server.py"
        servers = {
            "stack-check": {
                "command": str(python),
                "args": [str(script), "stack", "--workspace", str(root().resolve())],
            }
        }
    else:
        servers = {}
    payload = {"mcpServers": servers}
    (root() / ".mcp.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def activate(target: str) -> str:
    from cloudecode import keys

    client_key = keys.ensure()["gateway_key"]  # Claude -> шлюз, создаётся и подставляется сам
    cfg = load_config()
    gateway = gateway_endpoint()
    notes: list[str] = []

    if target == "orchestrator":
        from cloudecode.bridge import start_bridge
        from cloudecode.gateway import start_gateway
        from cloudecode.server import stop_server

        browser = cfg.get("browser") or {}
        host = str(browser.get("host") or "127.0.0.1")
        port = int(browser.get("port") or 8767)
        upstream = f"http://{host}:{port}"
        model = "orchestrator"
        stop_server()
        notes.append(start_bridge())
        _save_connection("orchestrator", upstream=upstream, model=model, adapt=False, api_key="")
        env = claude_env(gateway, model, client_key)
        _check_values(env)
        _write_settings(env)
        _write_bat(env)
        _write_mcp(False)
        notes.append(start_gateway())
        return " ".join(notes) + f" Claude → шлюз {gateway} → оркестратор {upstream}."

    if target in {"deepseek", "alice", "gigachat"}:
        from cloudecode.bridge import start_bridge, stop_bridge
        from cloudecode.gateway import backends, start_gateway
        from cloudecode.server import stop_server

        channel = backends.pick_channel(target, backends.load_settings(), backends.load_secrets())
        if not channel:
            raise RuntimeError(f"{backends.LABELS[target]}: канал API выбран, но ключ не задан (страница шлюза → Бэкенд).")
        stop_server()
        upstream = model_endpoint()
        if channel == "web":
            model = "orchestrator"
            notes.append(start_bridge())
        else:
            model = "cloudecode"
            stop_bridge()
        _save_connection(target, upstream=upstream, model=model, adapt=False, api_key="")
        env = claude_env(gateway, model, client_key)
        _check_values(env)
        _write_settings(env)
        _write_bat(env)
        _write_mcp(channel == "api")
        notes.append(start_gateway())
        how = "API" if channel == "api" else "окно браузера"
        return " ".join(notes) + f" Claude → шлюз {gateway} → {backends.LABELS[target]} ({how})."

    if target == "local":
        from cloudecode.bridge import stop_bridge
        from cloudecode.gateway import start_gateway
        from cloudecode.server import start_server

        stop_bridge()
        upstream = model_endpoint()
        model = "cloudecode"
        _save_connection("local", upstream=upstream, model=model, adapt=True, api_key="")
        env = claude_env(gateway, model, client_key)
        _check_values(env)
        _write_settings(env)
        _write_bat(env)
        _write_mcp(True)
        notes.append(start_server())
        notes.append(start_gateway())
        return " ".join(notes) + f" Claude → шлюз {gateway} → локальная модель {upstream}."

    from cloudecode.bridge import stop_bridge
    from cloudecode.gateway import start_gateway
    from cloudecode.server import stop_server

    stop_bridge()
    stop_server()
    network = cfg.get("network") or {}
    upstream = str(network.get("base_url") or "http://192.168.10.110").rstrip("/")
    model = str(network.get("model") or "qwen2.5-cc:32k")
    api_key = _network_key()
    notes.append(_probe_network(upstream, api_key))
    _save_connection("network", upstream=upstream, model=model, adapt=False, api_key=api_key)
    env = claude_env(gateway, model, client_key)
    _check_values(env)
    _write_settings(env)
    _write_bat(env)
    _write_mcp(True)
    notes.append(start_gateway())
    return " ".join(notes) + f" Claude → шлюз {gateway} → сеть {upstream}, модель {model}."
