from __future__ import annotations

import json
import urllib.error
import urllib.request

from cloudecode.config import load_config
from cloudecode.connect import gateway_endpoint, load_connection


def _active() -> tuple[str, str, str]:
    """CLI всегда ходит в шлюз со служебным ключом шлюза; ключи нейросетей подставляет сам шлюз."""
    from cloudecode.keys import gateway_key

    conn = load_connection()
    return gateway_endpoint(), conn["model"], gateway_key()


def _payload(messages: list[dict], max_tokens: int, temperature: float | None, stream: bool, model: str) -> bytes:
    cfg = load_config()
    body = {
        "model": model,
        "messages": messages,
        "temperature": temperature if temperature is not None else float(cfg["model"].get("temperature", 0.2)),
        "max_tokens": max_tokens,
        "stream": stream,
    }
    return json.dumps(body).encode("utf-8")


def _request(url: str, body: bytes, api_key: str) -> urllib.request.Request:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return urllib.request.Request(url + "/v1/chat/completions", data=body, headers=headers)


def _message_text(message: dict) -> str:
    return str(message.get("content") or message.get("reasoning_content") or "")


def _pieces(event: dict) -> str:
    choice = (event.get("choices") or [{}])[0]
    delta = choice.get("delta") or {}
    if delta:
        return str(delta.get("content") or delta.get("reasoning_content") or "")
    message = choice.get("message") or {}
    return _message_text(message)


def _ensure_backends(force: bool = False) -> None:
    from cloudecode.gateway import ensure_gateway

    conn = load_connection()
    target = conn["target"]
    if target == "local":
        from cloudecode.server import ensure_server

        ensure_server(force=force)
    elif target == "browser":
        from cloudecode.bridge import start_bridge

        start_bridge()
    elif target == "network":
        if not str(conn.get("api_key") or "").strip():
            key = str(load_config()["secrets"].get("neyronet_api_key") or "").strip()
            if not key:
                raise RuntimeError("Для сетевой модели нужен neyronet_api_key в config\\secrets.local.json.")
    ensure_gateway()


def iter_chat(messages: list[dict], max_tokens: int = 512, temperature: float = 0.2, force: bool = False):
    base, model, api_key = _active()
    _ensure_backends(force=force)
    request = _request(base, _payload(messages, max_tokens, temperature, stream=True, model=model), api_key)
    yielded = False
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line or line.startswith(":"):
                    continue
                data = line[5:].strip() if line.startswith("data:") else line
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                piece = _pieces(event)
                if piece:
                    yielded = True
                    yield piece
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:1200]
        raise RuntimeError(f"Модель вернула HTTP {exc.code}: {detail}") from exc
    if not yielded:
        raise RuntimeError("Модель вернула пустой ответ.")


def chat(messages: list[dict], max_tokens: int = 512, temperature: float = 0.2, force: bool = False) -> str:
    return "".join(iter_chat(messages, max_tokens=max_tokens, temperature=temperature, force=force))


def fit_max_tokens(requested: int, context: int, prompt_chars: int) -> int:
    room = context - max(1, prompt_chars // 3) - 32
    return max(64, min(requested, room))
