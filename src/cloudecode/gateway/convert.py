# Конвертер Anthropic Messages API <-> OpenAI chat/completions.
# Чистые функции без сети: запрос Claude -> запрос нейросети, ответ нейросети -> ответ Claude.

from __future__ import annotations

import json
import uuid

FINISH = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "end_turn",
}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                kind = item.get("type")
                if kind in ("image", "document"):
                    parts.append("[" + str(item.get("title") or item.get("name") or kind) + "]")
                elif kind == "tool_reference":
                    parts.append("Инструмент: " + str(item.get("name") or item.get("tool_name") or ""))
                elif isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif "content" in item:
                    parts.append(_text(item["content"]))
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        return _text(value.get("content"))
    return str(value)


def _image_url(block) -> str:
    source = block.get("source") or {}
    if source.get("type") == "base64" and source.get("data"):
        return f"data:{source.get('media_type') or 'image/png'};base64,{source['data']}"
    if source.get("type") == "url" and source.get("url"):
        return str(source["url"])
    return ""


def _json_args(value):
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {"_raw": str(value)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def to_openai_messages(system, messages, images: bool = False) -> list[dict]:
    out: list[dict] = []
    system_text = _text(system).strip()
    if system_text:
        out.append({"role": "system", "content": system_text})
    for message in messages or []:
        role = "assistant" if message.get("role") == "assistant" else "user"
        content = message.get("content")
        if content is None or isinstance(content, str):
            out.append({"role": role, "content": content or ""})
            continue
        texts: list[str] = []
        parts: list[dict] = []
        calls: list[dict] = []
        results: list[dict] = []
        for block in content:
            if isinstance(block, str):
                texts.append(block)
                parts.append({"type": "text", "text": block})
                continue
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                text = block.get("text") or ""
                texts.append(text)
                parts.append({"type": "text", "text": text})
            elif kind == "image":
                url = _image_url(block) if images else ""
                if url:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                else:
                    texts.append("[изображение]")
                    parts.append({"type": "text", "text": "[изображение]"})
            elif kind == "document":
                note = "[документ: " + str(block.get("title") or "без названия") + "]"
                source = block.get("source") or {}
                if source.get("type") == "text" and source.get("data"):
                    note = str(source["data"])
                texts.append(note)
                parts.append({"type": "text", "text": note})
            elif kind == "tool_use":
                calls.append({
                    "id": block.get("id") or "call_" + uuid.uuid4().hex[:12],
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "tool",
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                })
            elif kind == "tool_result":
                body = _text(block.get("content"))
                if block.get("is_error"):
                    body = "Ошибка: " + body if body else "Ошибка"
                results.append({
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id") or "call_unknown",
                    "content": body,
                })
            # thinking / redacted_thinking / server_tool_use и прочее: нейросеть не получает
        if role == "assistant":
            entry: dict = {"role": "assistant", "content": "\n".join(texts)}
            if calls:
                entry["tool_calls"] = calls
            if entry["content"] or calls:
                out.append(entry)
        else:
            out.extend(results)  # tool-сообщения обязаны идти сразу за tool_calls
            if any(part["type"] == "image_url" for part in parts):
                out.append({"role": "user", "content": parts})
            elif texts:
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


def convert_tools(tools) -> list[dict]:
    out = []
    for tool in tools or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        kind = str(tool.get("type") or "custom")
        if kind != "custom" and not tool.get("input_schema"):
            continue  # серверные инструменты Anthropic (advisor, web_search...) нейросети не нужны
        schema = tool.get("input_schema") or {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description") or "",
                "parameters": schema,
            },
        })
    return out


def build_request(body: dict, model: str, stream: bool, *, max_tokens_cap=None, images=False, tools_ok=True, stream_usage=True) -> dict:
    request: dict = {
        "model": model,
        "messages": to_openai_messages(body.get("system"), body.get("messages"), images),
        "stream": bool(stream),
    }
    max_tokens = body.get("max_tokens")
    if max_tokens:
        value = int(max_tokens)
        request["max_tokens"] = min(value, int(max_tokens_cap)) if max_tokens_cap else value
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            request[key] = body[key]
    stop = body.get("stop_sequences")
    if stop:
        request["stop"] = list(stop)[:4]
    tools = convert_tools(body.get("tools")) if tools_ok else []
    choice = body.get("tool_choice")
    mode = choice.get("type") if isinstance(choice, dict) else None
    if tools and mode != "none":
        request["tools"] = tools
        if mode == "any":
            request["tool_choice"] = "required"
        elif mode == "tool" and choice.get("name"):
            request["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}}
        else:
            request["tool_choice"] = "auto"
    if stream and stream_usage:
        request["stream_options"] = {"include_usage": True}
    return request


def estimate_tokens(body: dict) -> int:
    return max(1, len(json.dumps(body, ensure_ascii=False)) // 4)


def _usage(raw) -> dict:
    raw = raw or {}
    return {
        "input_tokens": int(raw.get("prompt_tokens") or 0),
        "output_tokens": int(raw.get("completion_tokens") or 0),
    }


def to_anthropic_message(response: dict, model: str) -> dict:
    choice = (response.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    blocks: list[dict] = []
    text = message.get("content")
    if isinstance(text, list):
        text = _text(text)
    if text:
        blocks.append({"type": "text", "text": text})
    calls = list(message.get("tool_calls") or [])
    legacy = message.get("function_call")
    if legacy and not calls:
        calls = [{"id": None, "function": legacy}]
    for call in calls:
        function = call.get("function") or {}
        blocks.append({
            "type": "tool_use",
            "id": call.get("id") or "toolu_" + uuid.uuid4().hex[:20],
            "name": function.get("name") or "tool",
            "input": _json_args(function.get("arguments")),
        })
    has_tools = any(block["type"] == "tool_use" for block in blocks)
    stop = "tool_use" if has_tools else FINISH.get(choice.get("finish_reason"), "end_turn")
    return {
        "id": "msg_" + uuid.uuid4().hex[:24],
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": blocks or [{"type": "text", "text": ""}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": _usage(response.get("usage")),
    }


def error_body(status: int, raw: bytes) -> tuple[int, dict]:
    """Ошибка нейросети -> ошибка в формате Anthropic."""
    text = ""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            text = str(error.get("message") or "")
        elif isinstance(error, str):
            text = error
        elif isinstance(data, dict):
            text = str(data.get("message") or data.get("detail") or "")
    except ValueError:
        pass
    if not text:
        text = raw.decode("utf-8", "replace")[:300] or f"HTTP {status}"
    if status in (401, 403):
        kind = "authentication_error"
    elif status == 404:
        kind = "not_found_error"
    elif status == 429:
        kind = "rate_limit_error"
    elif status == 413:
        kind = "request_too_large"
    elif 400 <= status < 500:
        kind = "invalid_request_error"
    else:
        kind = "api_error"
    return status, {"type": "error", "error": {"type": kind, "message": text}}


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


class StreamTranslator:
    """OpenAI SSE (строки data: ...) -> Anthropic SSE (события message_*, content_block_*)."""

    def __init__(self, model: str, thinking: bool = False):
        self.model = model
        self.thinking = thinking
        self.started = False
        self.finished = False
        self.index = -1
        self.open = None  # "text" | "tool" | "thinking"
        self.tools: dict[int, int] = {}
        self.finish = None
        self.usage: dict = {}
        self.blocks = 0
        self.message_id = "msg_" + uuid.uuid4().hex[:24]

    def _start(self, out):
        if self.started:
            return
        self.started = True
        out.append(sse("message_start", {
            "type": "message_start",
            "message": {
                "id": self.message_id,
                "type": "message",
                "role": "assistant",
                "model": self.model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        }))

    def _close(self, out):
        if self.open is not None:
            out.append(sse("content_block_stop", {"type": "content_block_stop", "index": self.index}))
            self.open = None

    def _open(self, out, kind, block):
        self._close(out)
        self.index += 1
        self.blocks += 1
        self.open = kind
        out.append(sse("content_block_start", {"type": "content_block_start", "index": self.index, "content_block": block}))

    def feed(self, data: str) -> list[bytes]:
        out: list[bytes] = []
        data = data.strip()
        if not data:
            return out
        if data == "[DONE]":
            return self.end()
        try:
            chunk = json.loads(data)
        except ValueError:
            return out
        if isinstance(chunk, dict) and chunk.get("error"):
            error = chunk["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            self._start(out)
            self._open(out, "text", {"type": "text", "text": ""})
            out.append(sse("content_block_delta", {
                "type": "content_block_delta",
                "index": self.index,
                "delta": {"type": "text_delta", "text": f"[ошибка нейросети: {message}]"},
            }))
            return out
        self._start(out)
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            reasoning = delta.get("reasoning_content")
            if reasoning and self.thinking:
                if self.open != "thinking":
                    self._open(out, "thinking", {"type": "thinking", "thinking": "", "signature": ""})
                out.append(sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": self.index,
                    "delta": {"type": "thinking_delta", "thinking": reasoning},
                }))
            content = delta.get("content")
            if isinstance(content, list):
                content = _text(content)
            if content:
                if self.open != "text":
                    self._open(out, "text", {"type": "text", "text": ""})
                out.append(sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": self.index,
                    "delta": {"type": "text_delta", "text": content},
                }))
            calls = list(delta.get("tool_calls") or [])
            if delta.get("function_call"):
                calls.append({"index": 0, "function": delta["function_call"]})
            for call in calls:
                slot = call.get("index", 0)
                function = call.get("function") or {}
                if slot not in self.tools:
                    self._open(out, "tool", {
                        "type": "tool_use",
                        "id": call.get("id") or "toolu_" + uuid.uuid4().hex[:20],
                        "name": function.get("name") or "tool",
                        "input": {},
                    })
                    self.tools[slot] = self.index
                arguments = function.get("arguments")
                if arguments:
                    out.append(sse("content_block_delta", {
                        "type": "content_block_delta",
                        "index": self.tools[slot],
                        "delta": {"type": "input_json_delta", "partial_json": arguments},
                    }))
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
        return out

    def end(self) -> list[bytes]:
        out: list[bytes] = []
        if self.finished:
            return out
        self.finished = True
        self._start(out)
        if self.blocks == 0:
            self._open(out, "text", {"type": "text", "text": ""})
        self._close(out)
        stop = "tool_use" if self.tools else FINISH.get(self.finish, "end_turn")
        out.append(sse("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": _usage(self.usage),
        }))
        out.append(sse("message_stop", {"type": "message_stop"}))
        return out
