# Реестр бэкендов шлюза: что подключено, какой канал (API или окно браузера) и куда слать запрос.
# Секреты лежат в config/secrets.local.json; наружу отдаётся только факт «задан».

from __future__ import annotations

import json
import ssl
import threading
import time
import urllib.request
from pathlib import Path
from urllib.error import HTTPError, URLError

from cloudecode.paths import root

TARGETS = ("local", "network", "deepseek", "alice", "gigachat", "orchestrator")
PROVIDERS = ("deepseek", "alice", "gigachat")
SECRET_KEYS = {
    "neyronet_api_key": "Ключ NeyroNet",
    "deepseek_api_key": "DeepSeek API-ключ (sk-...)",
    "alice_api_key": "Yandex Cloud API-ключ",
    "alice_folder_id": "Yandex Cloud folder id",
    "gigachat_auth_key": "GigaChat ключ авторизации",
}
LABELS = {
    "local": "Локальная модель",
    "network": "Сеть (NeyroNet)",
    "deepseek": "DeepSeek",
    "alice": "Алиса",
    "gigachat": "ГигаЧат",
    "orchestrator": "Оркестратор (окно браузера, авто)",
}
DEFAULTS = {
    "network": {"base_url": "", "model": "", "protocol": "anthropic"},
    "channels": {"deepseek": "auto", "alice": "auto", "gigachat": "auto"},
    "deepseek": {"url": "https://api.deepseek.com/chat/completions", "model": "deepseek-chat", "max_tokens": 8192},
    "alice": {"url": "https://ai.api.cloud.yandex.net/v1/chat/completions", "model": "aliceai-llm"},
    "gigachat": {
        "url": "https://api.giga.chat/v1/chat/completions",
        "oauth": "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        "scope": "GIGACHAT_API_PERS",
        "model": "GigaChat",
        "insecure_tls": False,
    },
}

LOCK = threading.Lock()
TOKENS: dict[str, tuple[str, float]] = {}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def gateway_config_path() -> Path:
    return root() / "config" / "gateway.json"


def secrets_path() -> Path:
    return root() / "config" / "secrets.local.json"


def route_path() -> Path:
    return root() / "cache" / "run" / "connection.json"


def load_settings() -> dict:
    user = _read_json(gateway_config_path())
    base = _read_json(root() / "config" / "cloudecode.json")
    network = dict(DEFAULTS["network"])
    cfg_network = base.get("network") or {}
    network["base_url"] = str(cfg_network.get("base_url") or "").rstrip("/")
    network["model"] = str(cfg_network.get("model") or "")
    result = {key: dict(value) for key, value in DEFAULTS.items()}
    result["network"] = network
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key].update(value)
    return result


def save_channel(provider: str, channel: str) -> None:
    if provider not in PROVIDERS or channel not in ("auto", "api", "web"):
        raise ValueError("Неверный провайдер или канал")
    user = _read_json(gateway_config_path())
    user.setdefault("channels", {})[provider] = channel
    _write_json(gateway_config_path(), user)


def load_secrets() -> dict:
    return _read_json(secrets_path())


def save_secret(name: str, value: str) -> None:
    if name not in SECRET_KEYS:
        raise ValueError("Неизвестный секрет")
    data = load_secrets()
    value = str(value or "").strip()
    if value:
        data[name] = value
    else:
        data.pop(name, None)
    _write_json(secrets_path(), data)
    with LOCK:
        TOKENS.clear()


def local_url() -> str:
    from cloudecode.server import endpoint

    return endpoint().rstrip("/")


def bridge_url() -> str:
    from cloudecode.bridge import endpoint

    return endpoint().rstrip("/")


def _probe(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (URLError, OSError, ValueError):
        return False


def normalize_target(target: str) -> str:
    target = str(target or "local").strip().lower()
    return "orchestrator" if target == "browser" else target


def pick_channel(provider: str, settings: dict, secrets: dict) -> str:
    """api, web или '' (если выбранный канал не настроен)."""
    wanted = settings["channels"].get(provider, "auto")
    if provider == "deepseek":
        has_api = bool(secrets.get("deepseek_api_key"))
    elif provider == "alice":
        has_api = bool(secrets.get("alice_api_key") and secrets.get("alice_folder_id"))
    else:
        has_api = bool(secrets.get("gigachat_auth_key"))
    if wanted == "api":
        return "api" if has_api else ""
    if wanted == "web":
        return "web"
    return "api" if has_api else "web"


def _ssl_context(insecure: bool):
    if not insecure:
        return None
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def open_url(request: urllib.request.Request, backend: dict, timeout=None):
    return urllib.request.urlopen(request, timeout=timeout, context=_ssl_context(backend.get("insecure_tls")))


def gigachat_token(auth_key: str, settings: dict) -> str:
    with LOCK:
        cached = TOKENS.get("gigachat")
        if cached and cached[1] > time.time():
            return cached[0]
    import uuid
    from urllib.parse import urlencode

    config = settings["gigachat"]
    request = urllib.request.Request(
        config["oauth"],
        data=urlencode({"scope": config["scope"]}).encode("utf-8"),
        headers={
            "Authorization": "Basic " + auth_key,
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with open_url(request, {"insecure_tls": config.get("insecure_tls")}, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RuntimeError(f"GigaChat OAuth: HTTP {error.code}") from error
    except (URLError, ssl.SSLError, OSError) as error:
        reason = getattr(error, "reason", error)
        hint = ""
        if "CERTIFICATE" in str(reason).upper():
            hint = " (нет корневого сертификата Минцифры; поставьте его или задайте gigachat.insecure_tls=true в config/gateway.json)"
        raise RuntimeError(f"GigaChat OAuth недоступен: {reason}{hint}") from error
    token = str(data.get("access_token") or "")
    if not token:
        raise RuntimeError("GigaChat OAuth не вернул токен")
    with LOCK:
        TOKENS["gigachat"] = (token, time.time() + 25 * 60)
    return token


def resolve(target: str, route: dict | None = None) -> dict:
    """Описание бэкенда для шлюза. kind: anthropic | openai | bridge."""
    route = route or {}
    target = normalize_target(target)
    settings = load_settings()
    secrets = load_secrets()
    label = LABELS.get(target, target)
    if target == "local":
        from cloudecode import keys

        return {
            "id": target, "label": label, "kind": "anthropic", "channel": "local",
            "upstream": str(route.get("upstream") or local_url()).rstrip("/"),
            "model": str(route.get("model") or "cloudecode"), "adapt": True, "headers": {},
            "api_key": keys.load().get("model_key", ""),  # ключ шлюза → llama-server
        }
    if target == "orchestrator":
        return {
            "id": target, "label": label, "kind": "bridge", "channel": "web",
            "upstream": bridge_url(), "model": "orchestrator", "adapt": False, "headers": {},
        }
    if target == "network":
        net = settings["network"]
        key = str(secrets.get("neyronet_api_key") or "")
        headers = {"Authorization": f"Bearer {key}", "x-api-key": key} if key else {}
        if net["protocol"] == "openai":
            return {
                "id": target, "label": label, "kind": "openai", "channel": "api",
                "url": net["base_url"] + "/v1/chat/completions", "model": net["model"] or "default",
                "headers": headers, "images": True, "tools": True,
            }
        return {
            "id": target, "label": label, "kind": "anthropic", "channel": "api",
            "upstream": net["base_url"], "model": net["model"] or "default", "adapt": False,
            "headers": headers, "api_key": key,
        }
    if target not in PROVIDERS:
        raise ValueError(f"Неизвестный бэкенд: {target}")
    channel = pick_channel(target, settings, secrets)
    if channel == "web":
        return {
            "id": target, "label": label, "kind": "bridge", "channel": "web",
            "upstream": bridge_url(), "model": target, "adapt": False, "headers": {},
        }
    if not channel:
        raise ValueError(f"{label}: ключ API не задан (канал API выбран принудительно)")
    config = settings[target]
    if target == "deepseek":
        key = str(secrets["deepseek_api_key"])
        return {
            "id": target, "label": label, "kind": "openai", "channel": "api",
            "url": config["url"], "model": config["model"], "headers": {"Authorization": f"Bearer {key}"},
            "max_tokens_cap": int(config.get("max_tokens") or 8192), "images": False, "tools": True,
        }
    if target == "alice":
        folder = str(secrets["alice_folder_id"])
        model = config["model"]
        if not model.startswith("gpt://"):
            model = f"gpt://{folder}/{model}"
        return {
            "id": target, "label": label, "kind": "openai", "channel": "api",
            "url": config["url"], "model": model,
            "headers": {"Authorization": "Api-Key " + str(secrets["alice_api_key"]), "OpenAI-Project": folder},
            "images": False, "tools": True,
        }
    auth = str(secrets["gigachat_auth_key"])
    return {
        "id": target, "label": label, "kind": "openai", "channel": "api",
        "url": config["url"], "model": config["model"], "images": False, "tools": True,
        "stream_usage": False, "insecure_tls": bool(config.get("insecure_tls")),
        "headers_fn": lambda: {"Authorization": "Bearer " + gigachat_token(auth, settings)},
    }


def describe(active: str) -> list[dict]:
    """Состояние всех бэкендов для страницы шлюза (без секретов)."""
    settings = load_settings()
    secrets = load_secrets()
    active = normalize_target(active)
    local_up = _probe(local_url() + "/health")
    bridge_up = _probe(bridge_url() + "/health")
    items = []
    for target in TARGETS:
        item = {
            "id": target, "label": LABELS[target], "active": target == active,
            "channel": "", "ready": False, "detail": "", "secrets": [],
        }
        if target == "local":
            item.update(channel="local", ready=local_up,
                        detail="модель запущена" if local_up else "модель не запущена")
        elif target == "orchestrator":
            item.update(channel="web", ready=bridge_up,
                        detail="оркестратор работает" if bridge_up else "оркестратор не запущен")
        elif target == "network":
            net = settings["network"]
            has_key = bool(secrets.get("neyronet_api_key"))
            ready = bool(net["base_url"])
            detail = net["base_url"] or "адрес не задан (config/cloudecode.json → network)"
            item.update(channel="api", ready=ready,
                        detail=f"{detail} · {net['protocol']}" + ("" if has_key else " · без ключа"))
            item["secrets"] = ["neyronet_api_key"]
        else:
            channel = pick_channel(target, settings, secrets)
            wanted = settings["channels"].get(target, "auto")
            if channel == "api":
                detail = "API-ключ задан"
                ready = True
            elif channel == "web":
                ready = bridge_up
                detail = "окно браузера: оркестратор работает" if bridge_up else "окно браузера: запустите оркестратор"
            else:
                ready = False
                detail = "канал API выбран, ключ не задан"
            item.update(channel=channel or "-", ready=ready, detail=detail)
            item["wanted"] = wanted
            item["secrets"] = {
                "deepseek": ["deepseek_api_key"],
                "alice": ["alice_api_key", "alice_folder_id"],
                "gigachat": ["gigachat_auth_key"],
            }[target]
        item["secret_state"] = {name: bool(secrets.get(name)) for name in item["secrets"]}
        items.append(item)
    return items


def set_route(target: str, path: str | Path | None = None) -> dict:
    target = normalize_target(target)
    if target not in TARGETS:
        raise ValueError("Неизвестный бэкенд")
    path = Path(path) if path else route_path()
    data = _read_json(path)
    data["target"] = target
    _write_json(path, data)
    return data
