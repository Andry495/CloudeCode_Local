# Anthropic Messages gateway in front of llama-server.
# Claude Code sends the full Claude API, including beta headers, context_management,
# output_config, thinking, cache_control, and auto-mode safeguards.
# llama-server only accepts the core messages fields, so this process keeps port 8080,
# answers the Claude fields itself, and forwards a reduced body to the model.

import errno
import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

KEEPALIVE_S = 10
PING = b":\n\n"
# Cline already clips tool results in-process; Claude Code (--bare) does not.
MAX_TOOL_RESULT_CHARS = int(os.environ.get("CLOUDCODE_MAX_TOOL_RESULT_CHARS", "6000"))
MAX_TOOL_RESULT_LINES = int(os.environ.get("CLOUDCODE_MAX_TOOL_RESULT_LINES", "120"))
SERVER_CONTEXT = int(os.environ.get("CLOUDCODE_SERVER_CONTEXT", "32768"))
MAX_OUTPUT_TOKENS = int(os.environ.get("CLOUDCODE_MAX_OUTPUT_TOKENS", "4096"))

CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class ClientGone(Exception):
    """Claude (or another client) closed the socket while the model was still streaming."""


def client_gone(exc):
    if isinstance(exc, CLIENT_GONE):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, "winerror", None) == 10054:
            return True
        if exc.errno in (errno.EPIPE, errno.ECONNRESET, errno.ECONNABORTED):
            return True
    return False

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
    "dropped": 0,
    "pings": 0,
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
    return data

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



def clip_tool_text(text):
    if not isinstance(text, str):
        text = flatten_content(text)
    original = text
    lines = text.splitlines()
    if len(lines) > MAX_TOOL_RESULT_LINES:
        text = '\n'.join(lines[:MAX_TOOL_RESULT_LINES])
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS]
    if text == original:
        return original, False
    omitted = max(0, len(original) - len(text))
    notice = (
        '\n\n[CloudCode: tool output truncated to '
        + str(MAX_TOOL_RESULT_LINES)
        + ' lines / '
        + str(MAX_TOOL_RESULT_CHARS)
        + ' chars ('
        + str(omitted)
        + ' chars omitted). Re-read with offset+limit<=120. Do not repeat the same Read.]'
    )
    return text + notice, True


def _tool_path(payload):
    if not isinstance(payload, dict):
        return ''
    for key in ('file_path', 'path', 'filePath', 'target_file'):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.replace('\\', '/').strip().lower()
    return ''


def fit_anthropic_messages(messages):
    changed = 0
    uses = {}
    for message in messages or []:
        content = message.get('content')
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                uses[str(block.get('id') or '')] = {
                    'name': str(block.get('name') or ''),
                    'path': _tool_path(block.get('input') if isinstance(block.get('input'), dict) else {}),
                }
    latest_for_path = {}
    for mi, message in enumerate(messages or []):
        content = message.get('content')
        if not isinstance(content, list):
            continue
        for bi, block in enumerate(content):
            if not isinstance(block, dict) or block.get('type') != 'tool_result':
                continue
            meta = uses.get(str(block.get('tool_use_id') or ''), {})
            path = meta.get('path') or ''
            name = (meta.get('name') or '').lower()
            if path and name in ('read', 'read_file'):
                latest_for_path[path] = (mi, bi)
    for mi, message in enumerate(messages or []):
        content = message.get('content')
        if not isinstance(content, list):
            if isinstance(content, str) and len(content) > MAX_TOOL_RESULT_CHARS * 4:
                clipped, did = clip_tool_text(content)
                if did:
                    message['content'] = clipped
                    changed += 1
            continue
        for bi, block in enumerate(content):
            if not isinstance(block, dict) or block.get('type') != 'tool_result':
                continue
            meta = uses.get(str(block.get('tool_use_id') or ''), {})
            path = meta.get('path') or ''
            name = (meta.get('name') or '').lower()
            if path and name in ('read', 'read_file') and latest_for_path.get(path) != (mi, bi):
                block['content'] = '[CloudCode: earlier Read of ' + path + ' omitted; latest Read kept.]'
                changed += 1
                continue
            clipped, did = clip_tool_text(block.get('content'))
            if did:
                block['content'] = clipped
                changed += 1
    return messages, changed


def fit_openai_messages(messages):
    changed = 0
    fitted = []
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        item = dict(message)
        role = str(item.get('role') or '')
        if role in ('tool', 'function'):
            clipped, did = clip_tool_text(item.get('content'))
            if did:
                item['content'] = clipped
                changed += 1
        fitted.append(item)
    return fitted, changed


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
    converted, fit_changed = fit_anthropic_messages(converted)
    changed += fit_changed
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



def estimate_tokens(value):
    raw = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return max(1, (len(raw) + 3) // 4)



def body_prompt_tokens(body):
    return estimate_tokens({"system": body.get("system"), "messages": body.get("messages"), "tools": body.get("tools")})


def shrink_messages_to_budget(body):
    """Drop old tool dumps if the fitted request still cannot leave room for output."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return 0
    reserve = MAX_OUTPUT_TOKENS + 256
    changed = 0

    def over():
        return body_prompt_tokens(body) + reserve > SERVER_CONTEXT

    if not over():
        return 0
    for message in messages:
        if not over():
            break
        content = message.get("content")
        if not isinstance(content, list):
            if isinstance(content, str) and len(content) > 400:
                message["content"] = "[CloudCode: older message shortened to keep the window.]"
                changed += 1
            continue
        for block in content:
            if not over():
                break
            if isinstance(block, dict) and block.get("type") == "tool_result":
                text = flatten_content(block.get("content"))
                if isinstance(text, str) and len(text) > 240:
                    block["content"] = "[CloudCode: older tool output dropped to keep the window.]"
                    changed += 1
    while over() and len(messages) > 2:
        messages.pop(0)
        changed += 1
    return changed


def correct_usage(usage, prompt_tokens):
    """llama often under-reports input_tokens; Claude then shows thousands of % until compact."""
    if not isinstance(usage, dict):
        usage = {}
    else:
        usage = dict(usage)
    reported = 0
    try:
        reported = int(usage.get("input_tokens") or 0)
    except (TypeError, ValueError):
        reported = 0
    cache = 0
    for key in ("cache_read_input_tokens", "cache_creation_input_tokens"):
        try:
            cache += int(usage.get(key) or 0)
        except (TypeError, ValueError):
            pass
    total = reported + cache
    if prompt_tokens > 0 and (total < 1 or total < int(prompt_tokens * 0.7)):
        usage["input_tokens"] = int(prompt_tokens)
        usage["cache_read_input_tokens"] = 0
        usage["cache_creation_input_tokens"] = 0
    return usage


def clamp_max_tokens(body):
    """Claude asks max_tokens=32000; with a grown prompt that overflows llama -c 32768."""
    requested = body.get("max_tokens")
    try:
        requested = int(requested)
    except (TypeError, ValueError):
        requested = MAX_OUTPUT_TOKENS
    prompt = body_prompt_tokens(body)
    room = SERVER_CONTEXT - prompt - 128
    if room < 256:
        room = 256
    capped = min(requested, MAX_OUTPUT_TOKENS, room)
    if capped < 64:
        capped = 64
    body["max_tokens"] = capped
    return body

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
    rewritten += shrink_messages_to_budget(upstream)
    clamp_max_tokens(upstream)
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


def arm_socket_timeout(source, seconds):
    try:
        source.fp.raw._sock.settimeout(seconds)
    except Exception:
        try:
            source.fp._sock.settimeout(seconds)
        except Exception:
            pass


def read_upstream(source, write_chunk, ping_interval=KEEPALIVE_S):
    """Read bytes from upstream; on silence send SSE comment pings so clients stay alive."""
    arm_socket_timeout(source, ping_interval)
    while True:
        try:
            piece = source.read(4096)
        except socket.timeout:
            write_chunk(PING)
            bump("pings")
            continue
        if not piece:
            return
        yield piece


def is_comment_frame(raw):
    lines = raw.split(b"\n")
    return all(not line or line.startswith(b":") for line in lines)


def relay_sse(source, write_chunk, asked, context, ping_interval=KEEPALIVE_S, prompt_tokens=0):
    """Forward SSE as it arrives. Pings pass through. message_delta is held for verdicts."""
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
        if event == "message_start" and payload and prompt_tokens:
            msg = payload.get("message") if isinstance(payload.get("message"), dict) else {}
            msg["usage"] = correct_usage(msg.get("usage"), prompt_tokens)
            payload["message"] = msg
            write_chunk(format_sse(event, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))
            return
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

    for piece in read_upstream(source, write_chunk, ping_interval):
        buf += piece
        while b"\n\n" in buf:
            raw, buf = buf.split(b"\n\n", 1)
            if is_comment_frame(raw):
                write_chunk(raw + b"\n\n")
                continue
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


def relay_raw_sse(source, write_chunk, ping_interval=KEEPALIVE_S):
    """Copy an OpenAI-compatible SSE stream, injecting pings on silence."""
    for piece in read_upstream(source, write_chunk, ping_interval):
        write_chunk(piece)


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


class Gateway(BaseHTTPRequestHandler):
    upstream = "http://127.0.0.1:8081"
    alias = "qwen3.6-35b-a3b-uncensored"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_HEAD(self):
        if self.path.split("?", 1)[0] == "/api/hello":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._proxy(b"", stream=False)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            page_path = __file__[:__file__.rfind("gateway.py")] + "index.html"
            page = open(page_path, "r", encoding="utf-8").read()
            page = page.replace("__MODEL_URL__", self.upstream + "/")
            self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
            return
        if path == "/gateway/status":
            self._send(200, "application/json", json.dumps(snapshot()).encode("utf-8"))
            return
        if path == "/v1/models":
            body = json.dumps({
                "data": [{
                    "type": "model",
                    "id": self.alias,
                    "display_name": self.alias,
                    "created_at": "2026-01-01T00:00:00Z",
                    "max_input_tokens": SERVER_CONTEXT,
                    "max_tokens": MAX_OUTPUT_TOKENS,
                    "context_window": SERVER_CONTEXT,
                }],
                "has_more": False,
                "first_id": self.alias,
                "last_id": self.alias,
            }).encode("utf-8")
            self._send(200, "application/json", body)
            return
        if path != "/health":
            bump("proxied")
        self._proxy(b"", stream=False)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b""
        path = self.path.split("?", 1)[0]
        if path == "/v1/chat/completions":
            self._openai_chat(raw)
            return
        if path not in ("/v1/messages", "/v1/messages/count_tokens"):
            self._proxy(raw, stream=False)
            return
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._anthropic_error(400, "invalid_request_error", "Request body is not JSON")
            return
        upstream, asked, context, rewritten = prepare(body)
        bump("rewritten", rewritten)
        bump("messages" if path == "/v1/messages" else "tokens")
        if self.alias:
            upstream["model"] = self.alias
        payload = json.dumps(upstream).encode("utf-8")
        started = time.perf_counter()
        streaming = path == "/v1/messages" and bool(body.get("stream"))
        if streaming:
            self._relay_messages(payload, asked, context)
            with LOCK:
                STATS["last_ms"] = int((time.perf_counter() - started) * 1000)
            return
        status, headers, data = self._call(payload)
        with LOCK:
            STATS["last_ms"] = int((time.perf_counter() - started) * 1000)
        if status != 200:
            bump("errors")
        if status != 200 or path.endswith("count_tokens"):
            self._send(status, headers.get("content-type", "application/json"), data, headers)
            return
        try:
            message = json.loads(data.decode("utf-8"))
        except json.JSONDecodeError:
            self._send(status, headers.get("content-type") or "application/json", data, headers)
            return
        attach(message, asked, context, tool_uses_from_content(message.get("content")))
        message["usage"] = correct_usage(message.get("usage"), body_prompt_tokens(upstream))
        self._send(200, "application/json", json.dumps(message).encode("utf-8"), headers)

    def _proxy(self, raw, stream):
        status, headers, data = self._call(raw)
        self._send(status, headers.get("content-type", "application/octet-stream"), data, headers)

    def _openai_chat(self, raw):
        bump("messages")
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(400, "application/json", b'{"error":{"message":"Request body is not JSON"}}')
            return
        if self.alias:
            body["model"] = self.alias
        if isinstance(body.get("messages"), list):
            body["messages"], fit_changed = fit_openai_messages(body.get("messages"))
            if fit_changed:
                bump("rewritten", fit_changed)
        shrink_messages_to_budget(body)
        clamp_max_tokens(body)
        payload = json.dumps(body).encode("utf-8")
        if body.get("stream"):
            started = time.perf_counter()
            self._relay_openai(payload)
            with LOCK:
                STATS["last_ms"] = int((time.perf_counter() - started) * 1000)
            return
        status, headers, data = self._call(payload, path="/v1/chat/completions")
        if status != 200:
            bump("errors")
        self._send(status, headers.get("content-type", "application/json"), data, headers)

    def _begin_sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

    def _write_chunk(self, data):
        try:
            self.wfile.write(b"%X\r\n" % len(data))
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()
        except Exception as exc:
            if client_gone(exc):
                raise ClientGone from None
            raise

    def _open_upstream(self, payload, path=None):
        target = self.upstream + (path or self.path)
        headers = self._upstream_headers()
        request = Request(target, data=payload, headers=headers, method="POST")
        box = {"response": None, "error": None}

        def connect():
            try:
                box["response"] = urlopen(request, timeout=None)
            except Exception as exc:
                box["error"] = exc

        worker = threading.Thread(target=connect, daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(KEEPALIVE_S)
                if worker.is_alive():
                    self._write_chunk(PING)
                    bump("pings")
        except ClientGone:
            worker.join(1)
            if box["response"] is not None:
                try:
                    box["response"].close()
                except Exception:
                    pass
            raise
        if box["error"] is not None:
            raise box["error"]
        return box["response"]

    def _finish_stream(self, response, alive):
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if alive:
            try:
                self.wfile.write(b"0\r\n\r\n")
            except Exception as exc:
                if client_gone(exc):
                    bump("dropped")
                else:
                    raise

    def _relay_messages(self, payload, asked, context):
        response = None
        alive = True
        try:
            try:
                self._begin_sse()
                self._write_chunk(b": gateway-open\n\n")
            except Exception as exc:
                if client_gone(exc):
                    bump("dropped")
                    return
                raise
            try:
                response = self._open_upstream(payload)
            except HTTPError as error:
                body = error.read()
                # Headers already sent as SSE — emit an error event instead of HTTP status.
                msg = body.decode("utf-8", "replace") if body else str(error)
                self._write_chunk(format_sse("error", json.dumps({
                    "type": "error",
                    "error": {"type": "api_error", "message": msg},
                }, ensure_ascii=False)))
                bump("errors")
                return
            except URLError:
                self._write_chunk(format_sse("error", json.dumps({
                    "type": "error",
                    "error": {"type": "api_error", "message": "Локальная модель ещё не поднялась."},
                }, ensure_ascii=False)))
                bump("errors")
                return
            try:
                prompt_tokens = body_prompt_tokens(json.loads(payload.decode("utf-8")))
            except Exception:
                prompt_tokens = 0
            relay_sse(response, self._write_chunk, asked, context, prompt_tokens=prompt_tokens)
        except ClientGone:
            alive = False
            bump("dropped")
            sys.stderr.write("Клиент закрыл поток, пока модель ещё считала.\n")
            sys.stderr.flush()
        finally:
            self._finish_stream(response, alive)

    def _relay_openai(self, payload):
        response = None
        alive = True
        try:
            try:
                self._begin_sse()
                self._write_chunk(b": gateway-open\n\n")
            except Exception as exc:
                if client_gone(exc):
                    bump("dropped")
                    return
                raise
            try:
                response = self._open_upstream(payload, path="/v1/chat/completions")
            except HTTPError as error:
                body = error.read() or b'{"error":{"message":"upstream error"}}'
                self._write_chunk(b"data: " + body + b"\n\n")
                bump("errors")
                return
            except URLError:
                self._write_chunk(b'data: {"error":{"message":"model offline"}}\n\n')
                bump("errors")
                return
            relay_raw_sse(response, self._write_chunk)
        except ClientGone:
            alive = False
            bump("dropped")
            sys.stderr.write("Клиент закрыл поток, пока модель ещё считала.\n")
            sys.stderr.flush()
        finally:
            self._finish_stream(response, alive)

    def _upstream_headers(self):
        headers = {"Content-Type": self.headers.get("Content-Type") or "application/json"}
        for name in ("Authorization", "x-api-key", "anthropic-version"):
            value = self.headers.get(name)
            if value:
                headers[name] = value
        return headers

    def _call(self, raw, path=None):
        target = self.upstream + (path or self.path)
        request = Request(target, data=raw if raw else None, headers=self._upstream_headers(), method=self.command)
        try:
            response = urlopen(request, timeout=None)
        except HTTPError as error:
            return error.code, dict(error.headers), error.read()
        except URLError:
            message = json.dumps({
                "type": "error",
                "error": {"type": "api_error", "message": "Локальная модель ещё не поднялась."},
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
    huge = {
        "messages": [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_r1", "name": "Read", "input": {"file_path": "README.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_r1", "content": "\n".join(["line"] * 400)}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_r2", "name": "Read", "input": {"file_path": "README.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_r2", "content": "latest readme"}]},
        ]
    }
    fitted, _, _, fit_n = prepare(huge)
    assert fit_n >= 1
    first = fitted["messages"][1]["content"][0]["content"]
    second = fitted["messages"][3]["content"][0]["content"]
    assert "earlier Read" in first
    assert second == "latest readme"
    long_one = {
        "messages": [
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "Z" * 20000}]},
        ]
    }
    clipped, _, _, _ = prepare(long_one)
    body_txt = clipped["messages"][0]["content"][0]["content"]
    assert "truncated" in body_txt and len(body_txt) < 8000
    clamped = {"max_tokens": 32000, "messages": [{"role": "user", "content": "hi"}]}
    clamp_max_tokens(clamped)
    assert clamped["max_tokens"] <= 4096
    fixed = correct_usage({"input_tokens": 12, "cache_read_input_tokens": 100}, 8000)
    assert fixed["input_tokens"] == 8000
    huge = {
        "max_tokens": 32000,
        "messages": [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "z", "content": "Q" * 200000}]}],
    }
    fitted, _, _, _ = prepare(huge)
    assert fitted["max_tokens"] <= 4096
    assert body_prompt_tokens(fitted) + fitted["max_tokens"] <= SERVER_CONTEXT + 64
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
    print("gateway self-check ok")
    return 0


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if client_gone(exc) or isinstance(exc, ClientGone):
            return
        super().handle_error(request, client_address)


def main():
    if "--check" in sys.argv:
        return self_check()
    port = 8080
    upstream = Gateway.upstream
    alias = Gateway.alias
    args = sys.argv[1:]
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
        else:
            index += 1
    Gateway.upstream = upstream
    Gateway.alias = alias
    server = QuietServer(("127.0.0.1", port), Gateway)
    print(f"Шлюз Anthropic: http://127.0.0.1:{port}  модель: {upstream}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
