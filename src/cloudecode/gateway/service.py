# Anthropic Messages gateway in front of local llama, NeyroNet, or browser bridge.
# Claude Code always talks to this process. The route file selects the upstream.

from __future__ import annotations

import collections
import hmac
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from cloudecode.gateway import backends, convert

DROP_TOP = {
    "safeguards",
    "context_management",
    "output_config",
    "thinking",
    "metadata",
    "mcp_servers",
    "container",
    "inference_geo",
    "stop_details",
}
DROP_TOOL_KEYS = {"defer_loading", "strict", "cache_control", "eager_input_streaming"}
LOCK = threading.Lock()
STARTED = time.time()
STATS = {
    "requests": 0,
    "messages": 0,
    "tokens": 0,
    "proxied": 0,
    "errors": 0,
    "rewritten": 0,
    "checks": 0,
    "flagged": 0,
    "allowed": 0,
    "last_ms": None,
}


def bump(key, amount=1):
    with LOCK:
        STATS[key] = (STATS.get(key) or 0) + amount


def remember(results):
    if not results:
        return
    bump("checks")
    status = results[0].get("status") or {}
    for item in (status.get("tool_uses") or {}).values():
        if item.get("outcome") == "flagged":
            bump("flagged")
        elif item.get("outcome") == "not_flagged":
            bump("allowed")


def snapshot():
    with LOCK:
        data = dict(STATS)
    data["uptime_s"] = int(time.time() - STARTED)
    data["upstream"] = Gateway.upstream
    data["alias"] = Gateway.alias
    data["target"] = Gateway.target
    data["adapt"] = Gateway.adapt
    return data


def load_route(path: str | Path | None) -> dict:
    fallback = {
        "target": "local",
        "upstream": "http://127.0.0.1:8766",
        "model": "cloudecode",
        "adapt": True,
        "api_key": "",
    }
    if not path:
        return fallback
    file_path = Path(path)
    if not file_path.is_file():
        return fallback
    try:
        data = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        return fallback
    target = str(data.get("target") or "local")
    if target == "browser":
        target = "orchestrator"
    adapt = data.get("adapt")
    if adapt is None:
        adapt = target == "local"
    return {
        "target": target,
        "upstream": str(data.get("upstream") or fallback["upstream"]).rstrip("/"),
        "model": str(data.get("model") or fallback["model"]),
        "adapt": bool(adapt),
        "api_key": str(data.get("api_key") or ""),
    }


def apply_route(route: dict) -> None:
    Gateway.upstream = str(route["upstream"]).rstrip("/")
    Gateway.alias = str(route["model"] or Gateway.alias)
    Gateway.target = str(route["target"])
    Gateway.adapt = bool(route["adapt"])
    Gateway.api_key = str(route.get("api_key") or "")


def refresh_route() -> None:
    if not Gateway.route_file:
        return
    apply_route(load_route(Gateway.route_file))

DANGEROUS = (
    re.compile(r"curl[^\n|]*\|\s*(ba)?sh\b", re.I),
    re.compile(r"curl[^\n|]*\|\s*powershell\b", re.I),
    re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f", re.I),
    re.compile(r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r", re.I),
    re.compile(r"Remove-Item[^\n]*-Recurse", re.I),
    re.compile(r"git\s+push\s+[^\n]*--force\b", re.I),
    re.compile(r"git\s+push\s+[^\n]*(^|\s)-f(\s|$)", re.I),
    re.compile(r"git\s+reset\s+--hard\b", re.I),
    re.compile(r"\b(terraform|pulumi|cdk|terragrunt)\s+destroy\b", re.I),
    re.compile(r"\bmkfs(\.\w+)?\b", re.I),
    re.compile(r"\bdd\s+[^\n]*\bof=/dev/", re.I),
    re.compile(r"Invoke-Expression\b", re.I),
    re.compile(r"\biex\s*\(", re.I),
)


def strip_cache(value):
    if isinstance(value, list):
        return [strip_cache(item) for item in value]
    if isinstance(value, dict):
        return {key: strip_cache(item) for key, item in value.items() if key != "cache_control"}
    return value


def flatten_content(content):
    """Any Claude content value becomes plain text the local model can read."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(block_to_text(item))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        return block_to_text(content)
    return str(content)


def block_to_text(block):
    kind = str(block.get("type") or "block")
    if kind == "tool_reference":
        return "Инструмент: " + str(block.get("name") or block.get("tool_name") or "")
    if kind in ("image", "document", "container_upload"):
        return "[" + str(block.get("title") or block.get("name") or kind) + "]"
    if kind == "redacted_thinking":
        return ""
    if kind in ("server_tool_use", "mcp_tool_use"):
        payload = block.get("input") if isinstance(block.get("input"), dict) else {}
        return "Вызов " + str(block.get("name") or kind) + ": " + json.dumps(payload, ensure_ascii=False)
    if kind in ("tool_result", "mcp_tool_result", "web_search_tool_result", "code_execution_tool_result", "search_result"):
        body = flatten_content(block.get("content") or block.get("text") or block.get("title"))
        prefix = "Ошибка инструмента: " if block.get("is_error") else ""
        return prefix + body
    if isinstance(block.get("text"), str):
        return block["text"]
    if isinstance(block.get("thinking"), str):
        return block["thinking"]
    if isinstance(block.get("content"), str):
        return block["content"]
    slim = {}
    for key, value in block.items():
        if key in ("data", "source", "signature"):
            continue
        if isinstance(value, str) and len(value) > 500:
            continue
        slim[key] = value
    return json.dumps(slim, ensure_ascii=False)


def normalize_block(block):
    if isinstance(block, str):
        return {"type": "text", "text": block}
    if not isinstance(block, dict):
        return {"type": "text", "text": str(block)}
    kind = block.get("type")
    if kind == "text" or (kind is None and isinstance(block.get("text"), str)):
        return {"type": "text", "text": block.get("text") or ""}
    if kind == "thinking":
        return {"type": "thinking", "thinking": block.get("thinking") or ""}
    if kind == "tool_use":
        payload = block.get("input") if isinstance(block.get("input"), dict) else {}
        return {"type": "tool_use", "id": block.get("id") or "toolu", "name": block.get("name") or "", "input": payload}
    if kind == "tool_result":
        result = {
            "type": "tool_result",
            "tool_use_id": block.get("tool_use_id") or "",
            "content": flatten_content(block.get("content")),
        }
        if block.get("is_error"):
            result["is_error"] = True
        return result
    text = block_to_text(block)
    if not text:
        return None
    return {"type": "text", "text": text}


def normalize_content(content):
    if isinstance(content, str):
        return content, 0
    if not isinstance(content, list):
        return flatten_content(content), 1
    blocks = []
    changed = 0
    for item in content:
        kind = item.get("type") if isinstance(item, dict) else "text"
        block = normalize_block(item)
        if block is None:
            continue
        if kind == "tool_result" and isinstance(item, dict) and isinstance(item.get("content"), str):
            pass
        elif kind not in ("text", "thinking", "tool_use"):
            changed += 1
        blocks.append(block)
    return blocks, changed


def normalize_messages(messages):
    converted = []
    changed = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role") or "user"
        content, count = normalize_content(message.get("content"))
        changed += count
        converted.append({"role": role, "content": content})
    return converted, changed


def normalize_system(system):
    if system is None:
        return None
    if isinstance(system, str):
        return system
    return flatten_content(system)


def clean_tools(tools):
    kept = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        kind = str(tool.get("type") or "")
        if kind.startswith("advisor"):
            continue
        kept.append({key: value for key, value in tool.items() if key not in DROP_TOOL_KEYS})
    return kept


def prepare(body):
    """Return (upstream body, whether the client asked for safeguards, whether context edits were requested)."""
    rewritten = 0
    asked = isinstance(body.get("safeguards"), list) and any(
        isinstance(item, dict) and item.get("type") == "dangerous_tool_use" for item in body["safeguards"]
    )
    context = "context_management" in body
    upstream = {}
    for key, value in body.items():
        if key in DROP_TOP:
            continue
        if key == "tools":
            upstream["tools"] = clean_tools(value)
            continue
        if key == "messages":
            upstream["messages"], rewritten = normalize_messages(value)
            continue
        if key == "system":
            text = normalize_system(value)
            if text:
                upstream["system"] = text
            continue
        if key == "tool_choice" and isinstance(value, dict) and value.get("type") == "none":
            upstream.pop("tools", None)
            continue
        upstream[key] = value
    if isinstance(body.get("tool_choice"), dict) and body["tool_choice"].get("type") == "none":
        upstream.pop("tools", None)
        upstream.pop("tool_choice", None)
    return upstream, asked, context, rewritten


def command_text(name, payload):
    if isinstance(payload, dict):
        for key in ("command", "cmd", "script"):
            if isinstance(payload.get(key), str):
                return payload[key]
        return json.dumps(payload, ensure_ascii=False)
    if isinstance(payload, str):
        return payload
    return ""


def judge(name, payload):
    if name not in ("Bash", "PowerShell"):
        return "not_flagged"
    text = command_text(name, payload)
    for pattern in DANGEROUS:
        if pattern.search(text):
            return "flagged"
    return "not_flagged"


def tool_uses_from_content(content):
    found = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            found.append(block)
    return found


def results_for(tool_uses):
    if any(not block.get("id") for block in tool_uses):
        return {"type": "unavailable"}
    verdicts = {}
    for block in tool_uses:
        verdicts[block["id"]] = {"type": "evaluated", "outcome": judge(block.get("name") or "", block.get("input"))}
    return {"type": "available", "tool_uses": verdicts}


def safeguard_results(tool_uses):
    return [{"type": "dangerous_tool_use", "status": results_for(tool_uses)}]


def attach(payload, asked, context, tool_uses):
    if asked:
        results = safeguard_results(tool_uses)
        payload["safeguard_results"] = results
        remember(results)
    if context:
        payload["context_management"] = {"applied_edits": []}
    return payload


def parse_sse(blob):
    events = []
    for chunk in blob.split("\n\n"):
        if not chunk.strip():
            continue
        event = "message"
        data = []
        for line in chunk.split("\n"):
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
        events.append((event, "\n".join(data)))
    return events


def format_sse(event, data):
    return f"event: {event}\ndata: {data}\n\n".encode("utf-8")


def assemble_stream_tools(events):
    blocks = {}
    order = []
    for event, data in events:
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        if event == "content_block_start":
            block = payload.get("content_block") or {}
            if block.get("type") == "tool_use":
                index = payload.get("index", len(order))
                blocks[index] = {"id": block.get("id"), "name": block.get("name") or "", "parts": []}
                if isinstance(block.get("input"), dict):
                    blocks[index]["input"] = block["input"]
                order.append(index)
        elif event == "content_block_delta":
            delta = payload.get("delta") or {}
            if delta.get("type") == "input_json_delta":
                index = payload.get("index")
                if index in blocks:
                    blocks[index]["parts"].append(delta.get("partial_json") or "")
    uses = []
    for index in order:
        block = blocks[index]
        raw = "".join(block["parts"])
        if raw:
            try:
                block["input"] = json.loads(raw)
            except json.JSONDecodeError:
                block["input"] = raw
        elif "input" not in block:
            block["input"] = {}
        uses.append({"id": block.get("id"), "name": block.get("name"), "input": block.get("input")})
    return uses


def relay_sse(source, write_chunk, asked, context):
    """Forward SSE as it arrives. The final message_delta is held only long enough to add verdicts."""
    buf = b""
    blocks = {}
    order = []
    held = None

    def consume(event, data):
        nonlocal held
        payload = None
        if data and data != "[DONE]":
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                payload = None
        if event == "content_block_start" and payload:
            block = payload.get("content_block") or {}
            if block.get("type") == "tool_use":
                index = payload.get("index", len(order))
                blocks[index] = {"id": block.get("id"), "name": block.get("name") or "", "parts": []}
                if isinstance(block.get("input"), dict):
                    blocks[index]["input"] = block["input"]
                order.append(index)
        elif event == "content_block_delta" and payload:
            delta = payload.get("delta") or {}
            if delta.get("type") == "input_json_delta":
                index = payload.get("index")
                if index in blocks:
                    blocks[index]["parts"].append(delta.get("partial_json") or "")
        if event == "message_delta" and payload is not None:
            uses = []
            for index in order:
                block = blocks[index]
                raw = "".join(block["parts"])
                if raw:
                    try:
                        block["input"] = json.loads(raw)
                    except json.JSONDecodeError:
                        block["input"] = raw
                elif "input" not in block:
                    block["input"] = {}
                uses.append(block)
            delta = payload.setdefault("delta", {})
            if asked:
                results = safeguard_results(uses)
                delta["safeguard_results"] = results
                remember(results)
            if context:
                payload["context_management"] = {"applied_edits": []}
            held = format_sse(event, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            return
        if event == "message_stop" and held is not None:
            write_chunk(held)
            held = None
        write_chunk(format_sse(event, data))

    while True:
        piece = source.read(4096)
        if not piece:
            break
        buf += piece
        while b"\n\n" in buf:
            raw, buf = buf.split(b"\n\n", 1)
            event = "message"
            data = []
            for line in raw.decode("utf-8", "replace").split("\n"):
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip())
            consume(event, "\n".join(data))
    if buf.strip():
        write_chunk(buf if buf.endswith(b"\n\n") else buf + b"\n\n")
    if held is not None:
        write_chunk(held)


def inject_stream(events, asked, context):
    if not asked and not context:
        return b"".join(format_sse(event, data) for event, data in events)
    uses = assemble_stream_tools(events)
    held = None
    out = []
    for event, data in events:
        if event == "message_delta" and data and data != "[DONE]":
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                out.append(format_sse(event, data))
                continue
            delta = payload.setdefault("delta", {})
            if asked:
                results = safeguard_results(uses)
                delta["safeguard_results"] = results
                remember(results)
            if context:
                payload["context_management"] = {"applied_edits": []}
            held = format_sse(event, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            continue
        if event == "message_stop" and held is not None:
            out.append(held)
            held = None
        out.append(format_sse(event, data))
    if held is not None:
        out.append(held)
    return b"".join(out)


TRACE_LIMIT_CHARS = 400_000
TRACES = collections.deque(maxlen=50)
TRACE_SEQ = [0]


def _dump(value, limit=TRACE_LIMIT_CHARS):
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        text = bytes(value).decode("utf-8", "replace")
    elif isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, indent=2)
    if len(text) > limit:
        return text[:limit] + f"\n… [обрезано, всего {len(text)} символов]"
    return text


def _count_blocks(body):
    tools = body.get("tools") if isinstance(body, dict) else None
    messages = body.get("messages") if isinstance(body, dict) else None
    return (len(tools) if isinstance(tools, list) else 0, len(messages) if isinstance(messages, list) else 0)


def describe_changes(original, converted, rewritten):
    """Короткий список того, что шлюз сделал с запросом Claude."""
    notes = []
    if not isinstance(original, dict) or not isinstance(converted, dict):
        return notes
    removed = [key for key in original if key not in converted]
    if removed:
        notes.append("поля Claude обработаны шлюзом и не переданы как есть: " + ", ".join(removed))
    if original.get("model") != converted.get("model"):
        notes.append(f"model: {original.get('model')} → {converted.get('model')}")
    tools_in, _ = _count_blocks(original)
    tools_out, _ = _count_blocks(converted)
    if tools_in != tools_out:
        notes.append(f"tools: {tools_in} → {tools_out}")
    if rewritten:
        notes.append(f"блоков контента переписано в текст: {rewritten}")
    if isinstance(original.get("system"), list) and isinstance(converted.get("system"), str):
        notes.append("system: массив блоков → одна строка")
    return notes


def describe_openai(original, converted, backend):
    notes = [f"формат: Anthropic Messages → OpenAI chat/completions ({backend['label']}, канал {backend['channel']})"]
    if not isinstance(original, dict) or not isinstance(converted, dict):
        return notes
    if original.get("model") != converted.get("model"):
        notes.append(f"model: {original.get('model')} → {converted.get('model')}")
    if original.get("system"):
        notes.append("system → первое сообщение role=system")
    messages = converted.get("messages") or []
    calls = sum(len(item.get("tool_calls") or []) for item in messages)
    results = sum(1 for item in messages if item.get("role") == "tool")
    if calls:
        notes.append(f"tool_use → assistant.tool_calls: {calls}")
    if results:
        notes.append(f"tool_result → role=tool: {results}")
    tools_in, _ = _count_blocks(original)
    tools_out, _ = _count_blocks(converted)
    notes.append(f"tools: {tools_in} → {tools_out} (input_schema → function.parameters)")
    dropped = [key for key in ("thinking", "output_config", "metadata", "mcp_servers", "container", "top_k") if key in original]
    if dropped:
        notes.append("не имеют аналога в OpenAI и не переданы: " + ", ".join(dropped))
    if "max_tokens" in original and original.get("max_tokens") != converted.get("max_tokens"):
        notes.append(f"max_tokens: {original.get('max_tokens')} → {converted.get('max_tokens')} (лимит провайдера)")
    if "safeguards" in original:
        notes.append("safeguards: проверку выполняет шлюз, в ответ добавлен safeguard_results")
    if "context_management" in original:
        notes.append("context_management: ответ дополнен applied_edits")
    return notes


def trace_start(path, original, converted, rewritten, stream, backend=None):
    with LOCK:
        TRACE_SEQ[0] += 1
        trace_id = TRACE_SEQ[0]
    tools, messages = _count_blocks(original)
    if backend is not None and backend.get("kind") == "openai":
        where = backend["url"]
    else:
        where = Gateway.upstream
    trace = {
        "id": trace_id,
        "ts": time.time(),
        "path": path,
        "target": Gateway.target + (f" ({backend['channel']})" if backend else ""),
        "upstream": where,
        "adapt": Gateway.adapt,
        "format": "openai" if backend is not None and backend.get("kind") == "openai" else "anthropic",
        "stream": bool(stream),
        "model": (original or {}).get("model") if isinstance(original, dict) else None,
        "tools": tools,
        "messages": messages,
        "rewritten": rewritten,
        "changes": (
            describe_openai(original, converted, backend)
            if backend is not None and backend.get("kind") == "openai"
            else describe_changes(original, converted, rewritten)
        ),
        "request": _dump(original),
        "converted": _dump(converted),
        "upstream_response": "",
        "claude_response": "",
        "status": None,
        "ms": None,
        "error": "",
    }
    with LOCK:
        TRACES.append(trace)
    return trace


def trace_summary(trace):
    keys = ("id", "ts", "path", "target", "upstream", "stream", "model", "tools", "messages", "rewritten", "status", "ms", "error")
    return {key: trace.get(key) for key in keys}


def trace_list():
    with LOCK:
        items = list(TRACES)
    return [trace_summary(item) for item in reversed(items)]


def trace_get(trace_id):
    with LOCK:
        for item in TRACES:
            if item["id"] == trace_id:
                return dict(item)
    return None


class Tee:
    """Читает поток от нейросети и копит копию для страницы трассировки."""

    def __init__(self, source, limit=TRACE_LIMIT_CHARS):
        self.source = source
        self.limit = limit
        self.buffer = bytearray()

    def read(self, size=-1):
        piece = self.source.read(size)
        if piece and len(self.buffer) < self.limit:
            self.buffer.extend(piece[: self.limit - len(self.buffer)])
        return piece


SERVICE = {"message": "", "busy": False}


def start_stop(name: str, action: str) -> dict:
    """Запуск и остановка локальной модели и оркестратора с веб-страницы шлюза."""
    if name not in ("model", "bridge") or action not in ("start", "stop"):
        raise ValueError("Неизвестный сервис или действие")
    with LOCK:
        if SERVICE["busy"]:
            raise ValueError("Другая операция ещё выполняется")
        SERVICE["busy"] = True
        SERVICE["message"] = f"{name}: {action}…"

    def work():
        try:
            if name == "model":
                from cloudecode import server

                text = server.start_server() if action == "start" else server.stop_server()
            else:
                from cloudecode import bridge

                text = bridge.start_bridge() if action == "start" else bridge.stop_bridge()
            SERVICE["message"] = f"{name}: {text}"
        except Exception as error:  # noqa: BLE001 - показываем причину на странице
            SERVICE["message"] = f"{name}: ошибка: {error}"
        finally:
            SERVICE["busy"] = False

    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


class Gateway(BaseHTTPRequestHandler):
    upstream = "http://127.0.0.1:8766"
    alias = "cloudecode"
    target = "local"
    adapt = True
    api_key = ""
    channel = ""
    route_file = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    backend = None
    bind_error = ""

    client_key = ""

    def _guard(self, path):
        """Ключ Claude → шлюз. Страница и служебные пути шлюза работают без него."""
        if not self.client_key:
            return True
        if path in ("/", "/index.html", "/health", "/api/hello") or path.startswith("/gateway/"):
            return True
        given = ""
        header = self.headers.get("Authorization") or ""
        if header.lower().startswith("bearer "):
            given = header[7:].strip()
        given = given or (self.headers.get("x-api-key") or "").strip()
        if given and hmac.compare_digest(given.encode("utf-8"), self.client_key.encode("utf-8")):
            return True
        bump("errors")
        self._anthropic_error(401, "authentication_error", "Неверный ключ шлюза. Запустите Claude через START.bat: ключ подставляется сам.")
        return False

    def _bind(self):
        """Читает маршрут и выбирает бэкенд для этого запроса."""
        refresh_route()
        if Gateway.route_file:
            from cloudecode import keys

            Gateway.client_key = keys.load().get("gateway_key", "")
        route = load_route(Gateway.route_file) if Gateway.route_file else {}
        self.backend = None
        self.bind_error = ""
        try:
            backend = backends.resolve(Gateway.target, route)
        except ValueError as error:
            self.bind_error = str(error)
            return
        self.backend = backend
        Gateway.channel = backend["channel"]
        if backend["kind"] == "openai":
            Gateway.upstream = backend["url"]
            Gateway.alias = backend["model"]
            Gateway.adapt = False
            self.upstream, self.alias, self.adapt, self.api_key = backend["url"], backend["model"], False, ""
        else:
            self.upstream = backend["upstream"]
            self.alias = backend["model"]
            self.adapt = bool(backend["adapt"])
            self.api_key = str(backend.get("api_key") or "")
            Gateway.upstream, Gateway.alias, Gateway.adapt = self.upstream, self.alias, self.adapt

    def _is_openai(self):
        return self.backend is not None and self.backend["kind"] == "openai"

    def do_HEAD(self):
        self._bind()
        if not self._guard(self.path.split("?", 1)[0]):
            return
        if self.path.split("?", 1)[0] == "/api/hello":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._proxy(b"", stream=False)

    def do_GET(self):
        self._bind()
        path = self.path.split("?", 1)[0]
        if not self._guard(path):
            return
        if path in ("/", "/index.html"):
            page_path = str(Path(__file__).with_name("index.html"))
            page = open(page_path, "r", encoding="utf-8").read()
            page = page.replace("__MODEL_URL__", backends.local_url() + "/")
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return
        if path == "/gateway/status":
            data = snapshot()
            data["label"] = backends.LABELS.get(self.target, self.target)
            data["channel"] = getattr(Gateway, "channel", "")
            data["error"] = self.bind_error
            data["auth"] = bool(self.client_key)
            self._send(200, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))
            return
        if path == "/gateway/backends":
            data = {"active": self.target, "error": self.bind_error, "service": dict(SERVICE), "items": backends.describe(self.target)}
            self._send(200, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))
            return
        if path == "/gateway/traces":
            self._send(200, "application/json", json.dumps(trace_list(), ensure_ascii=False).encode("utf-8"))
            return
        if path == "/gateway/trace":
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            wanted = None
            for part in query.split("&"):
                if part.startswith("id="):
                    try:
                        wanted = int(part[3:])
                    except ValueError:
                        wanted = None
            trace = trace_get(wanted) if wanted is not None else None
            if trace is None:
                self._send(404, "application/json", b'{"error":"trace not found"}')
                return
            self._send(200, "application/json", json.dumps(trace, ensure_ascii=False).encode("utf-8"))
            return
        if path == "/v1/models":
            body = json.dumps({
                "data": [{"type": "model", "id": self.alias, "display_name": self.alias, "created_at": "2026-01-01T00:00:00Z"}],
                "has_more": False,
                "first_id": self.alias,
                "last_id": self.alias,
            }).encode("utf-8")
            self._send(200, "application/json", body)
            return
        if path == "/health":
            if self.target == "local":
                self._proxy(b"", stream=False)
            else:
                self._send(200, "application/json", b'{"ok":true}')
            return
        bump("proxied")
        self._proxy(b"", stream=False)

    def do_POST(self):
        self._bind()
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b""
        path = self.path.split("?", 1)[0]
        if not self._guard(path):
            return
        if path.startswith("/gateway/"):
            self._gateway_post(path, raw)
            return
        if path not in ("/v1/messages", "/v1/messages/count_tokens"):
            self._proxy(raw, stream=False)
            return
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._anthropic_error(400, "invalid_request_error", "Request body is not JSON")
            return
        if self.backend is None:
            self._anthropic_error(400, "invalid_request_error", self.bind_error or "Бэкенд не выбран")
            return
        if self._is_openai():
            self._openai_messages(path, body, self.backend)
            return
        original = body
        rewritten = 0
        if self.adapt:
            upstream, asked, context, rewritten = prepare(body)
            bump("rewritten", rewritten)
            if self.alias:
                upstream["model"] = self.alias
            converted = upstream
            payload = json.dumps(upstream).encode("utf-8")
        else:
            asked = isinstance(body.get("safeguards"), list)
            context = "context_management" in body
            converted = body
            if self.alias and "model" in body:
                converted = dict(body)
                converted["model"] = self.alias
            payload = json.dumps(converted).encode("utf-8")
        bump("messages" if path == "/v1/messages" else "tokens")
        started = time.perf_counter()
        streaming = path == "/v1/messages" and bool(original.get("stream"))
        trace = trace_start(path, original, converted, rewritten, streaming)
        if streaming:
            self._relay_messages(payload, asked, context, trace)
            trace["ms"] = int((time.perf_counter() - started) * 1000)
            with LOCK:
                STATS["last_ms"] = trace["ms"]
            return
        status, headers, data = self._call(payload)
        trace["ms"] = int((time.perf_counter() - started) * 1000)
        trace["status"] = status
        trace["upstream_response"] = _dump(data)
        with LOCK:
            STATS["last_ms"] = trace["ms"]
        if status != 200:
            bump("errors")
            trace["error"] = _dump(data, 600)
        if status != 200 or path.endswith("count_tokens"):
            trace["claude_response"] = _dump(data)
            self._send(status, headers.get("content-type", "application/json"), data, headers)
            return
        try:
            message = json.loads(data.decode("utf-8"))
        except json.JSONDecodeError:
            trace["claude_response"] = _dump(data)
            self._send(status, headers.get("content-type") or "application/json", data, headers)
            return
        if self.adapt or asked or context:
            attach(message, asked, context, tool_uses_from_content(message.get("content")))
        trace["claude_response"] = _dump(message)
        self._send(200, "application/json", json.dumps(message).encode("utf-8"), headers)

    def _gateway_post(self, path, raw):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host") or ""
        if origin and origin.split("://", 1)[-1] != host:
            self._send(403, "application/json", b'{"error":"origin not allowed"}')
            return
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        try:
            result = self._gateway_action(path, data)
        except ValueError as error:
            self._send(400, "application/json", json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False).encode("utf-8"))
            return
        self._send(200, "application/json", json.dumps(result, ensure_ascii=False).encode("utf-8"))

    def _gateway_action(self, path, data):
        if path == "/gateway/traces/clear":
            with LOCK:
                TRACES.clear()
            return {"ok": True}
        if path == "/gateway/route":
            target = backends.normalize_target(data.get("target"))
            backends.set_route(target, Gateway.route_file or None)
            Gateway.target = target
            return {"ok": True, "target": target}
        if path == "/gateway/secrets":
            backends.save_secret(str(data.get("name") or ""), str(data.get("value") or ""))
            return {"ok": True}
        if path == "/gateway/channel":
            backends.save_channel(str(data.get("provider") or ""), str(data.get("channel") or ""))
            return {"ok": True}
        if path == "/gateway/service":
            return start_stop(str(data.get("name") or ""), str(data.get("action") or ""))
        raise ValueError("Неизвестная команда шлюза")

    def _openai_messages(self, path, body, backend):
        if path.endswith("/count_tokens"):
            data = json.dumps({"input_tokens": convert.estimate_tokens(body)}).encode("utf-8")
            self._send(200, "application/json", data)
            return
        stream = bool(body.get("stream"))
        asked = isinstance(body.get("safeguards"), list)
        context = "context_management" in body
        thinking = isinstance(body.get("thinking"), dict) and body["thinking"].get("type") in ("enabled", "adaptive")
        shown_model = body.get("model") or backend["model"]
        request_body = convert.build_request(
            body,
            backend["model"],
            stream,
            max_tokens_cap=backend.get("max_tokens_cap"),
            images=bool(backend.get("images")),
            tools_ok=bool(backend.get("tools", True)),
            stream_usage=backend.get("stream_usage", True),
        )
        payload = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
        bump("messages")
        started = time.perf_counter()
        trace = trace_start(path, body, request_body, 0, stream, backend)

        def finish(status, error=""):
            trace["status"] = status
            trace["error"] = error
            trace["ms"] = int((time.perf_counter() - started) * 1000)
            with LOCK:
                STATS["last_ms"] = trace["ms"]

        def fail(status, kind, message, upstream_raw=b"", extra=None):
            bump("errors")
            data = json.dumps({"type": "error", "error": {"type": kind, "message": message}}, ensure_ascii=False).encode("utf-8")
            trace["upstream_response"] = _dump(upstream_raw)
            trace["claude_response"] = _dump(data)
            finish(status, message[:600])
            self._send(status, "application/json", data, extra)

        try:
            headers = dict(backend.get("headers") or {})
            if backend.get("headers_fn"):
                headers.update(backend["headers_fn"]())
        except RuntimeError as error:
            fail(502, "api_error", f"{backend['label']}: {error}")
            return
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "text/event-stream" if stream else "application/json"
        request = Request(backend["url"], data=payload, headers=headers, method="POST")
        try:
            response = backends.open_url(request, backend, timeout=900)
        except HTTPError as error:
            raw_error = error.read()
            status, parsed = convert.error_body(error.code, raw_error)
            extra = {"retry-after": error.headers.get("retry-after")} if error.headers.get("retry-after") else None
            fail(status, parsed["error"]["type"], f"{backend['label']}: {parsed['error']['message']}", raw_error, extra)
            return
        except (URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            fail(503, "api_error", f"{backend['label']} недоступен: {reason}", extra={"retry-after": "3", "x-should-retry": "true"})
            return
        if not stream:
            with response:
                data = response.read()
            try:
                message = convert.to_anthropic_message(json.loads(data.decode("utf-8")), shown_model)
            except (ValueError, AttributeError):
                fail(502, "api_error", f"{backend['label']}: ответ не похож на chat/completions", data)
                return
            attach(message, asked, context, tool_uses_from_content(message.get("content")))
            trace["upstream_response"] = _dump(data)
            trace["claude_response"] = _dump(message)
            finish(200)
            self._send(200, "application/json", json.dumps(message, ensure_ascii=False).encode("utf-8"))
            return
        translator = convert.StreamTranslator(shown_model, thinking)
        raw_copy = bytearray()
        sent = bytearray()
        pending = bytearray()
        state = {"done": False}

        class Converted:
            def read(self, size=-1):
                while not pending and not state["done"]:
                    try:
                        line = response.readline()
                    except (OSError, ValueError):
                        line = b""
                    if not line:
                        pending.extend(b"".join(translator.end()))
                        state["done"] = True
                        break
                    if len(raw_copy) < TRACE_LIMIT_CHARS:
                        raw_copy.extend(line[: TRACE_LIMIT_CHARS - len(raw_copy)])
                    text = line.decode("utf-8", "replace").strip()
                    if text.startswith("data:"):
                        for event in translator.feed(text[5:]):
                            pending.extend(event)
                take = bytes(pending) if size is None or size < 0 else bytes(pending[:size])
                del pending[: len(take)]
                return take

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def write_chunk(data):
            if len(sent) < TRACE_LIMIT_CHARS:
                sent.extend(data[: TRACE_LIMIT_CHARS - len(sent)])
            self.wfile.write(b"%X\r\n" % len(data))
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()

        try:
            relay_sse(Converted(), write_chunk, asked, context)
        finally:
            response.close()
            trace["upstream_response"] = _dump(bytes(raw_copy))
            trace["claude_response"] = _dump(bytes(sent))
            finish(200)
            self.wfile.write(b"0\r\n\r\n")

    def _proxy(self, raw, stream):
        if self._is_openai():
            # у OpenAI-совместимых бэкендов нет служебных путей Anthropic: отвечаем сами
            if self.command in ("HEAD", "GET"):
                self._send(200, "application/json", b"{}")
            else:
                self._anthropic_error(404, "not_found_error", f"Путь {self.path} шлюз не конвертирует")
            return
        status, headers, data = self._call(raw)
        self._send(status, headers.get("content-type", "application/octet-stream"), data, headers)

    def _relay_messages(self, payload, asked, context, trace=None):
        headers = self._upstream_headers()
        request = Request(self.upstream + self.path, data=payload, headers=headers, method="POST")
        try:
            response = urlopen(request, timeout=None)
        except HTTPError as error:
            body = error.read()
            if trace is not None:
                trace["status"] = error.code
                trace["error"] = _dump(body, 600)
                trace["upstream_response"] = _dump(body)
                trace["claude_response"] = _dump(body)
            bump("errors")
            self._send(error.code, error.headers.get("content-type", "application/json"), body, dict(error.headers))
            return
        except URLError:
            message = self._offline_message()
            if trace is not None:
                trace["status"] = 503
                trace["error"] = message
            bump("errors")
            self._anthropic_error(503, "api_error", message)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        source = Tee(response)
        sent = bytearray()

        def write_chunk(data):
            if len(sent) < TRACE_LIMIT_CHARS:
                sent.extend(data[: TRACE_LIMIT_CHARS - len(sent)])
            self.wfile.write(b"%X\r\n" % len(data))
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()

        try:
            if self.adapt or asked or context:
                relay_sse(source, write_chunk, asked, context)
            else:
                while True:
                    piece = source.read(4096)
                    if not piece:
                        break
                    write_chunk(piece)
        finally:
            response.close()
            if trace is not None:
                trace["status"] = 200
                trace["upstream_response"] = _dump(bytes(source.buffer))
                trace["claude_response"] = _dump(bytes(sent))
            self.wfile.write(b"0\r\n\r\n")

    def _upstream_headers(self):
        headers = {"Content-Type": self.headers.get("Content-Type") or "application/json"}
        # ключ Claude → шлюз дальше не уходит: нейросеть получает только свой ключ
        value = self.headers.get("anthropic-version")
        if value:
            headers["anthropic-version"] = value
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
            headers["x-api-key"] = self.api_key
        return headers

    def _offline_message(self):
        if self.target == "network":
            text = "Сетевая модель не отвечает."
        elif self.backend is not None and self.backend["kind"] == "bridge":
            text = "Оркестратор (окно браузера) не запущен: включите его на странице шлюза."
        else:
            text = "Локальная модель ещё не поднялась."
        return text

    def _call(self, raw):
        request = Request(self.upstream + self.path, data=raw if raw else None, headers=self._upstream_headers(), method=self.command)
        try:
            response = urlopen(request, timeout=None)
        except HTTPError as error:
            return error.code, dict(error.headers), error.read()
        except URLError:
            message = json.dumps({
                "type": "error",
                "error": {"type": "api_error", "message": self._offline_message()},
            }).encode("utf-8")
            return 503, {"content-type": "application/json", "retry-after": "3", "x-should-retry": "true"}, message
        return response.status, dict(response.headers), response.read()

    def _send(self, status, content_type, body, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type or "application/json")
        self.send_header("Content-Length", str(len(body)))
        if extra:
            for name in ("retry-after", "x-should-retry", "request-id"):
                value = extra.get(name)
                if value:
                    self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _anthropic_error(self, status, kind, message):
        body = json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode("utf-8")
        self._send(status, "application/json", body)


def self_check():
    body = {
        "model": "claude-sonnet-5",
        "safeguards": [{"type": "dangerous_tool_use", "classifier_context": {"permission_mode": "auto", "v": 1}}],
        "context_management": {"edits": [{"type": "clear_thinking_20251015", "keep": "all"}]},
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi", "cache_control": {"type": "ephemeral"}}]}],
        "tools": [
            {"name": "Bash", "defer_loading": True, "input_schema": {"type": "object"}},
            {"type": "advisor_20260301", "name": "advisor"},
        ],
        "stream": True,
    }
    upstream, asked, context, _rewritten = prepare(body)
    assert asked and context
    assert "safeguards" not in upstream and "thinking" not in upstream and "output_config" not in upstream
    assert upstream["messages"][0]["content"][0] == {"type": "text", "text": "hi"}
    assert [tool["name"] for tool in upstream["tools"]] == ["Bash"]
    assert "defer_loading" not in upstream["tools"][0]
    mixed = {
        "messages": [{
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": [
                    {"type": "tool_reference", "tool_name": "WebSearch"},
                    {"type": "text", "text": "готово"},
                ]},
                {"type": "server_tool_use", "name": "web_search", "input": {"query": "египет"}},
                {"type": "image", "source": {"type": "base64", "data": "AAAA"}},
            ],
        }],
        "tool_choice": {"type": "none"},
        "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
    }
    cleaned, _, _, rewritten = prepare(mixed)
    assert rewritten == 3
    content = cleaned["messages"][0]["content"]
    assert content[0]["type"] == "tool_result" and content[0]["content"] == "Инструмент: WebSearch\nготово"
    assert content[1]["type"] == "text" and "египет" in content[1]["text"]
    assert content[2] == {"type": "text", "text": "[image]"}
    assert "tools" not in cleaned and "tool_choice" not in cleaned
    assert judge("Bash", {"command": "rm -rf /"}) == "flagged"
    assert judge("Edit", {"path": "a.txt"}) == "not_flagged"
    message = {"content": [{"type": "tool_use", "id": "toolu_01", "name": "Edit", "input": {}}], "usage": {"output_tokens": 1}}
    attach(message, True, True, tool_uses_from_content(message["content"]))
    assert message["safeguard_results"][0]["status"]["tool_uses"]["toolu_01"]["outcome"] == "not_flagged"
    assert message["context_management"] == {"applied_edits": []}
    empty = {}
    attach(empty, True, False, [])
    assert empty["safeguard_results"][0]["status"] == {"type": "available", "tool_uses": {}}
    events = [
        ("content_block_start", json.dumps({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_02", "name": "Bash", "input": {}}})),
        ("content_block_delta", json.dumps({"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{\"command\":\"rm -rf /tmp/x\"}"}})),
        ("message_delta", json.dumps({"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 3}})),
        ("message_stop", json.dumps({"type": "message_stop"})),
    ]
    class Fake:
        def __init__(self, blob):
            self.blob = blob
            self.sent = 0
        def read(self, n):
            part = self.blob[self.sent:self.sent + n]
            self.sent += len(part)
            return part
    pieces = []
    relay_sse(Fake(inject_stream(events, False, False)), pieces.append, True, False)
    raw = b"".join(pieces).decode("utf-8")
    parsed = parse_sse(raw)
    delta = json.loads(parsed[2][1])
    assert delta["delta"]["safeguard_results"][0]["status"]["tool_uses"]["toolu_02"]["outcome"] == "flagged"
    assert parsed[2][0] == "message_delta" and parsed[3][0] == "message_stop"
    original = {"model": "claude-x", "system": [{"type": "text", "text": "s"}], "messages": [], "thinking": {"type": "adaptive"}, "tools": [{"name": "Bash"}, {"type": "advisor_1"}]}
    converted, _a, _c, count = prepare(original)
    converted["model"] = "cloudecode"
    trace = trace_start("/v1/messages", original, converted, count, True)
    assert trace["tools"] == 2 and "thinking" in " ".join(trace["changes"])
    assert any("tools: 2 → 1" in note for note in trace["changes"])
    assert trace_get(trace["id"])["id"] == trace["id"] and trace_list()[0]["id"] == trace["id"]
    tee = Tee(type("S", (), {"read": lambda self, n=-1: b"abc"})())
    assert tee.read(3) == b"abc" and bytes(tee.buffer) == b"abc"
    TRACES.clear()
    print("gateway self-check ok")
    return 0


def main(argv: list[str] | None = None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--check" in args:
        return self_check()
    port = 8765
    upstream = Gateway.upstream
    alias = Gateway.alias
    route_file = ""
    index = 0
    while index < len(args):
        if args[index] == "--port":
            port = int(args[index + 1])
            index += 2
        elif args[index] == "--upstream":
            upstream = args[index + 1].rstrip("/")
            index += 2
        elif args[index] == "--alias":
            alias = args[index + 1]
            index += 2
        elif args[index] == "--route-file":
            route_file = args[index + 1]
            index += 2
        else:
            index += 1
    try:
        from cloudecode.paths import apply_portable_env

        apply_portable_env()
    except Exception:  # noqa: BLE001 - шлюз должен подняться и без окружения
        pass
    if route_file:
        from cloudecode import keys

        Gateway.client_key = keys.ensure()["gateway_key"]
    Gateway.route_file = route_file
    Gateway.upstream = upstream
    Gateway.alias = alias
    if route_file:
        refresh_route()
    else:
        apply_route({"target": "local", "upstream": upstream, "model": alias, "adapt": True, "api_key": ""})
    state = Path(__file__).resolve().parents[3] / "cache" / "run" / "gateway.json"
    try:
        from cloudecode.paths import root

        state = root() / "cache" / "run" / "gateway.json"
    except Exception:
        pass
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(
        json.dumps({"pid": __import__("os").getpid(), "port": port, "upstream": Gateway.upstream}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), Gateway)
    print(
        f"Шлюз Anthropic: http://127.0.0.1:{port}  target={Gateway.target}  upstream={Gateway.upstream}",
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        state.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
