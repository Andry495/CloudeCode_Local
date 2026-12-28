# LiteLLM window guard for Claude and Cline.
# Claude Code talks /v1/messages; Cline talks /v1/chat/completions.
# Window follows the LiteLLM deployment that will serve this attempt
# (Cloud.ru / Sber / local), not a frozen llama 32k.

from __future__ import annotations

import json
import re
import os
import subprocess
from typing import Any

from litellm.integrations.custom_logger import CustomLogger

MAX_TOOL_RESULT_CHARS = int(os.environ.get("CLOUDCODE_MAX_TOOL_RESULT_CHARS", "6000"))
MAX_TOOL_RESULT_LINES = int(os.environ.get("CLOUDCODE_MAX_TOOL_RESULT_LINES", "120"))
SERVER_CONTEXT = int(os.environ.get("CLOUDCODE_SERVER_CONTEXT", "32768"))
AGENT_CONTEXT_CAP = int(os.environ.get("CLOUDCODE_AGENT_CONTEXT", "131072"))
MAX_OUTPUT_TOKENS = int(os.environ.get("CLOUDCODE_MAX_OUTPUT_TOKENS", "4096"))

# Fallback windows when the live router table is not yet visible.
_KNOWN_WINDOWS = (
    (re.compile(r"gigachat-4|gigachat/gigachat-4|gigachat-4-708", re.I), 1000000),
    (re.compile(r"gigachat-2|gigachat/gigachat-2", re.I), 128000),
    (re.compile(r"deepseek", re.I), 1000000),
    (re.compile(r"local-qwen|127\.0\.0\.1:8081|:8081/", re.I), 32768),
)

DROP_TOP = {
    "safeguards",
    "context_management",
    "output_config",
    "thinking",
    "mcp_servers",
    "container",
    "inference_geo",
    "stop_details",
}
# Chat completions keep the proxy auth key in metadata. Dropping the dict
# makes spend logging skip the request, so the admin log stays empty.
_PROXY_METADATA_KEEP = frozenset(
    {
        "tags",
        "model_info",
        "agent_id",
        "billing_agent_id",
        "requester_ip_address",
        "spend_logs_metadata",
        "standard_logging_guardrail_information",
    }
)
DROP_TOOL_KEYS = {"defer_loading", "strict", "cache_control", "eager_input_streaming"}


def flatten_content(value: Any) -> str:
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
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def clip_tool_text(value: Any) -> tuple[Any, bool]:
    text = value if isinstance(value, str) else flatten_content(value)
    original = text
    lines = text.splitlines()
    if len(lines) > MAX_TOOL_RESULT_LINES:
        text = "\n".join(lines[:MAX_TOOL_RESULT_LINES])
    if len(text) > MAX_TOOL_RESULT_CHARS:
        text = text[:MAX_TOOL_RESULT_CHARS]
    if text == original:
        return value if isinstance(value, str) else text, False
    omitted = max(0, len(original) - len(text))
    notice = (
        "\n\n[CloudCode: tool output truncated to "
        + str(MAX_TOOL_RESULT_LINES)
        + " lines / "
        + str(MAX_TOOL_RESULT_CHARS)
        + " chars ("
        + str(omitted)
        + " chars omitted). Re-read with a new offset and limit<=120. Do not repeat the same Read.]"
    )
    return text + notice, True


def _tool_path(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("file_path", "path", "filePath", "target_file"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.replace("\\", "/").strip().lower()
    return ""


def fit_anthropic_messages(messages: Any) -> int:
    if not isinstance(messages, list):
        return 0
    changed = 0
    uses: dict[str, dict[str, str]] = {}
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                uses[str(block.get("id") or "")] = {
                    "name": str(block.get("name") or ""),
                    "path": _tool_path(block.get("input") if isinstance(block.get("input"), dict) else {}),
                }
    latest_for_path: dict[str, tuple[int, int]] = {}
    for mi, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for bi, block in enumerate(content):
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            meta = uses.get(str(block.get("tool_use_id") or ""), {})
            path = meta.get("path") or ""
            name = (meta.get("name") or "").lower()
            if path and name in ("read", "read_file"):
                latest_for_path[path] = (mi, bi)
    for mi, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str) and len(content) > MAX_TOOL_RESULT_CHARS * 4:
            clipped, did = clip_tool_text(content)
            if did:
                message["content"] = clipped
                changed += 1
            continue
        if not isinstance(content, list):
            continue
        for bi, block in enumerate(content):
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            meta = uses.get(str(block.get("tool_use_id") or ""), {})
            path = meta.get("path") or ""
            name = (meta.get("name") or "").lower()
            if path and name in ("read", "read_file") and latest_for_path.get(path) != (mi, bi):
                block["content"] = "[CloudCode: earlier Read of " + path + " omitted; latest Read kept.]"
                changed += 1
                continue
            clipped, did = clip_tool_text(block.get("content"))
            if did:
                block["content"] = clipped
                changed += 1
    return changed


def fit_openai_messages(messages: Any) -> int:
    if not isinstance(messages, list):
        return 0
    changed = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role in ("tool", "function"):
            clipped, did = clip_tool_text(message.get("content"))
            if did:
                message["content"] = clipped
                changed += 1
    return changed


def estimate_tokens(value: Any) -> int:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if not raw:
        return 1
    ascii_n = 0
    other_n = 0
    for ch in raw:
        if ord(ch) < 128:
            ascii_n += 1
        else:
            other_n += 1
    # Conservative vs Qwen: ASCII denser than chars/4, non-ASCII often ~1 token/char.
    conservative = (ascii_n + 2) // 3 + other_n
    floor = (len(raw) + 3) // 4
    return max(1, conservative, floor)


def body_prompt_tokens(data: dict) -> int:
    return estimate_tokens(
        {
            "system": data.get("system"),
            "messages": data.get("messages"),
            "tools": data.get("tools"),
        }
    )



def _cap_window(window: int) -> int:
    value = int(window or 0)
    if value <= 0:
        value = SERVER_CONTEXT
    cap = AGENT_CONTEXT_CAP
    if cap > 0 and value > cap:
        value = cap
    if value < 4096:
        value = SERVER_CONTEXT
    return value


def _known_window(label: str) -> int:
    text = str(label or "")
    for pattern, window in _KNOWN_WINDOWS:
        if pattern.search(text):
            return window
    return 0


def _router_state():
    try:
        from litellm.proxy import proxy_server

        router = getattr(proxy_server, "llm_router", None)
        model_list = None
        if router is not None:
            model_list = getattr(router, "model_list", None)
        if not model_list:
            model_list = getattr(proxy_server, "llm_model_list", None)
        aliases = {}
        if router is not None:
            aliases = getattr(router, "model_group_alias", None) or {}
        return list(model_list or []), aliases if isinstance(aliases, dict) else {}
    except Exception:
        return [], {}


def _deployment_window(row: dict) -> int:
    info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
    params = row.get("litellm_params") if isinstance(row.get("litellm_params"), dict) else {}
    for key in ("max_input_tokens", "max_tokens", "max_output_tokens"):
        raw = info.get(key)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 0
        if value >= 4096 and key != "max_output_tokens":
            return value
    label = " ".join(
        str(x or "")
        for x in (
            row.get("model_name"),
            params.get("model"),
            params.get("api_base"),
        )
    )
    known = _known_window(label)
    return known or SERVER_CONTEXT


def _alias_target(name: str, aliases: dict) -> str:
    entry = aliases.get(name)
    if isinstance(entry, dict):
        target = entry.get("model")
        return str(target or "")
    if isinstance(entry, str):
        return entry
    return ""


def _match_window(name: str, deployments: list, aliases: dict) -> int:
    wanted = str(name or "").strip()
    if not wanted:
        return 0
    # Alias first: qwen3.6-... is also the local upstream id, so substring
    # matching would pin every agent request to the 32k llama window.
    target = _alias_target(wanted, aliases) or wanted
    names = {wanted, target}

    def _exact(row: dict) -> bool:
        params = row.get("litellm_params") if isinstance(row.get("litellm_params"), dict) else {}
        info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
        labels = {
            str(row.get("model_name") or ""),
            str(params.get("model") or ""),
            str(info.get("id") or ""),
        }
        return bool(names & labels)

    # Prefer the alias target deployment over a namesake local upstream.
    ordered = []
    for row in deployments:
        if isinstance(row, dict) and str(row.get("model_name") or "") == target:
            ordered.append(row)
    for row in deployments:
        if isinstance(row, dict) and row not in ordered:
            ordered.append(row)
    for row in ordered:
        if _exact(row):
            return _deployment_window(row)
        params = row.get("litellm_params") if isinstance(row.get("litellm_params"), dict) else {}
        upstream = str(params.get("model") or "")
        # Only treat the request as an upstream id, never as the agent alias
        # that happens to sit inside local-qwen's openai/<alias> path.
        if wanted and ("/" in wanted or wanted.lower().startswith("gigachat")):
            if upstream == wanted or upstream.endswith("/" + wanted) or wanted.endswith(upstream):
                return _deployment_window(row)
    known = _known_window(target) or _known_window(wanted)
    if known:
        return known
    return _disk_route_window(wanted)



def _project_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", ".."))


def _disk_route_window(name: str) -> int:
    """If the agent alias is not in the live table yet, follow runtime/cloud-route.json."""
    try:
        path = os.path.join(_project_root(), "runtime", "cloud-route.json")
        if not os.path.isfile(path):
            return 0
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        target = str((payload or {}).get("routeTarget") or "")
        alias_ok = (not name) or ("qwen" in name.lower()) or (name == target)
        if not alias_ok and name not in (target, ""):
            # Still honor cloud primary for hidden Claude picker names.
            if not str(name).lower().startswith("claude-"):
                return 0
        window = _known_window(target)
        if window:
            return window
        cap = int((payload or {}).get("agentContext") or 0)
        return cap if cap >= 4096 else 0
    except Exception:
        return 0


def resolve_request_window(data: dict) -> int:
    """Pick the window of the model that will serve this request/attempt."""
    deployments, aliases = _router_state()
    candidates = []
    if isinstance(data, dict):
        candidates.append(data.get("model"))
        meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        litellm_meta = data.get("litellm_metadata") if isinstance(data.get("litellm_metadata"), dict) else {}
        for bag in (meta, litellm_meta):
            candidates.extend(
                [
                    bag.get("model_group"),
                    bag.get("deployment"),
                    bag.get("deployment_model_name"),
                    bag.get("model_info_id"),
                ]
            )
            info = bag.get("model_info") if isinstance(bag.get("model_info"), dict) else {}
            candidates.append(info.get("id"))
            candidates.append(info.get("base_model"))
        params = data.get("litellm_params") if isinstance(data.get("litellm_params"), dict) else {}
        candidates.append(params.get("model"))
        candidates.append(data.get("model_id"))
    for raw in candidates:
        name = str(raw or "").strip()
        if not name:
            continue
        found = _match_window(name, deployments, aliases)
        if found:
            return _cap_window(found)
        known = _known_window(name)
        if known:
            return _cap_window(known)
    return _cap_window(SERVER_CONTEXT)


def shrink_messages_to_budget(data: dict, window: int | None = None) -> int:
    messages = data.get("messages")
    if not isinstance(messages, list):
        return 0
    reserve = MAX_OUTPUT_TOKENS + 1024
    changed = 0
    limit = int(window or SERVER_CONTEXT)

    def over() -> bool:
        return body_prompt_tokens(data) + reserve > limit

    if not over():
        return 0
    for message in messages:
        if not over():
            break
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str) and len(content) > 400 and message.get("role") != "system":
            message["content"] = "[CloudCode: older message shortened to keep the window.]"
            changed += 1
            continue
        if not isinstance(content, list):
            continue
        for block in content:
            if not over():
                break
            if isinstance(block, dict) and block.get("type") == "tool_result":
                text = flatten_content(block.get("content"))
                if isinstance(text, str) and len(text) > 240:
                    block["content"] = "[CloudCode: older tool output dropped to keep the window.]"
                    changed += 1
            elif isinstance(block, dict) and str(message.get("role") or "") in ("tool", "function"):
                pass
        if str(message.get("role") or "") in ("tool", "function"):
            text = flatten_content(message.get("content"))
            if over() and len(text) > 240:
                message["content"] = "[CloudCode: older tool output dropped to keep the window.]"
                changed += 1
    while over() and len(messages) > 2:
        messages.pop(0)
        changed += 1
    return changed


def clamp_max_tokens(data: dict, window: int | None = None) -> None:
    requested = data.get("max_tokens", data.get("max_completion_tokens"))
    try:
        requested_n = int(requested)
    except (TypeError, ValueError):
        requested_n = MAX_OUTPUT_TOKENS
    prompt = body_prompt_tokens(data)
    limit = int(window or SERVER_CONTEXT)
    room = limit - prompt - 128
    if room < 256:
        room = 256
    capped = min(requested_n, MAX_OUTPUT_TOKENS, room)
    if capped < 64:
        capped = 64
    data["max_tokens"] = capped
    if "max_completion_tokens" in data:
        data["max_completion_tokens"] = capped


def clean_tools(tools: Any) -> Any:
    if not isinstance(tools, list):
        return tools
    kept = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        kind = str(tool.get("type") or "")
        if kind.startswith("advisor"):
            continue
        kept.append({key: value for key, value in tool.items() if key not in DROP_TOOL_KEYS})
    return kept


def asked_safeguards(data: dict) -> bool:
    items = data.get("safeguards")
    return isinstance(items, list) and any(
        isinstance(item, dict) and item.get("type") == "dangerous_tool_use" for item in items
    )


def strip_client_metadata(data: dict) -> None:
    meta = data.get("metadata")
    if not isinstance(meta, dict):
        data.pop("metadata", None)
        return
    kept = {
        str(key): value
        for key, value in meta.items()
        if str(key).startswith("user_api_key") or str(key) in _PROXY_METADATA_KEEP
    }
    if kept:
        data["metadata"] = kept
    else:
        data.pop("metadata", None)



PREFERRED_MODELS = (
    "gigachat-4-708b",
    "gigachat-2-max",
    "local-qwen",
)


def _blocked_model_names() -> set[str]:
    try:
        from litellm.proxy import proxy_server

        router = getattr(proxy_server, "llm_router", None)
        if router is None:
            return set()
        health = router.health()
        names = health.fully_blocked_model_names()
        return set(names or [])
    except Exception:
        return set()


def _deployment_is_blocked(row: dict) -> bool:
    info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
    return info.get("blocked") is True



_LAST_PUBLISHED_ROUTE = ""


def _schedule_agent_window_sync(route_name: str | None = None) -> None:
    """Refresh runtime/agent-window.json (+ recycle agents) after admin/route flips."""
    global _LAST_PUBLISHED_ROUTE
    route = str(route_name or "").strip()
    if route and route == _LAST_PUBLISHED_ROUTE:
        return
    if route:
        _LAST_PUBLISHED_ROUTE = route
    try:
        root = _project_root()
        script = os.path.join(root, "workspace", "Sync-AgentWindow.ps1")
        if not os.path.isfile(script):
            return
        flags = ["/c", "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-RecycleIfChanged"]
        creation = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            ["cmd.exe", *flags],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation,
        )
    except Exception:
        pass


def prefer_unblocked_model(data: dict) -> str | None:
    """Send agent traffic to the first unblocked preferred model.

    Admin UI `blocked` skips LiteLLM fallbacks and returns 403. For the shared
    agent alias (and our cloud/sber/local chain) retarget each request to the
    first live deployment: Cloud.ru → Sber → local.
    """
    if not isinstance(data, dict):
        return None
    deployments, aliases = _router_state()
    blocked = _blocked_model_names()
    if not blocked and deployments:
        blocked = {
            str(row.get("model_name") or "")
            for row in deployments
            if isinstance(row, dict) and _deployment_is_blocked(row) and row.get("model_name")
        }

    requested = str(data.get("model") or "").strip()
    target = _alias_target(requested, aliases) or requested
    known = {str(row.get("model_name") or "") for row in deployments if isinstance(row, dict)}
    # Do not match provider-qualified upstreams (openai/qwen…): those are
    # already-resolved deployment models. Rewriting them to model_name breaks
    # litellm ("LLM Provider NOT provided").
    agentish = (
        requested in aliases
        or requested.startswith("claude-")
        or requested in PREFERRED_MODELS
        or target in PREFERRED_MODELS
        or ("/" not in requested and "qwen" in requested.lower())
    )
    if not agentish:
        return None

    def live(name: str) -> bool:
        if not name or name in blocked:
            return False
        return (not known) or (name in known)

    # Already on a live preferred model_name — leave it.
    if requested in PREFERRED_MODELS and live(requested):
        return requested
    if target in PREFERRED_MODELS and live(target) and requested == target:
        return target

    for name in PREFERRED_MODELS:
        if not live(name):
            continue
        if name != requested:
            data["model"] = name
            data["cloudcode_reroute_from"] = requested or target
            _schedule_agent_window_sync(name)
        else:
            _schedule_agent_window_sync(name)
        return name
    return None


def fit_request(data: dict) -> dict:
    data["cloudcode_safeguards"] = asked_safeguards(data)
    data["cloudcode_context_management"] = "context_management" in data
    # Resolve before metadata strip: alias/model_group live there.
    data["cloudcode_window"] = resolve_request_window(data)
    for key in list(data.keys()):
        if key in DROP_TOP:
            data.pop(key, None)
    strip_client_metadata(data)
    if "tools" in data:
        data["tools"] = clean_tools(data.get("tools"))
    messages = data.get("messages")
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        sample = messages[0].get("content")
        anthropicish = isinstance(sample, list) or any(
            isinstance(item, dict) and str(item.get("role") or "") == "user" and isinstance(item.get("content"), list)
            for item in messages
            if isinstance(item, dict)
        )
        if anthropicish or any(
            isinstance(item, dict)
            and isinstance(item.get("content"), list)
            and any(isinstance(block, dict) and block.get("type") in ("tool_use", "tool_result") for block in item.get("content"))
            for item in messages
            if isinstance(item, dict)
        ):
            fit_anthropic_messages(messages)
        fit_openai_messages(messages)
    window = int(data.get("cloudcode_window") or 0) or resolve_request_window(data)
    shrink_messages_to_budget(data, window)
    prompt = body_prompt_tokens(data)
    if prompt + 64 > window:
        shrink_messages_to_budget(data, window)
        prompt = body_prompt_tokens(data)
    if prompt + 64 > window:
        msg = (
            "Prompt is too long: request (%s tokens) exceeds the available context size (%s tokens)"
            % (prompt, window)
        )
        try:
            from fastapi import HTTPException
        except ImportError:
            raise RuntimeError(msg)
        raise HTTPException(status_code=400, detail=msg)
    clamp_max_tokens(data, window)
    data["_cloudcode_prompt_tokens"] = prompt
    data.pop("cloudcode_window", None)
    return data


def correct_usage(usage: Any, prompt_tokens: int) -> Any:
    if not isinstance(usage, dict):
        usage = {}
    else:
        usage = dict(usage)
    reported = 0
    try:
        reported = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    except (TypeError, ValueError):
        reported = 0
    # Always surface the larger of llama usage and our estimate so Claude compact
    # sees the real fill. Last overflow: Claude stored 22734 while llama counted 34973.
    filled = max(reported, int(prompt_tokens or 0))
    if filled > 0 and filled != reported:
        if "prompt_tokens" in usage or "completion_tokens" in usage:
            usage["prompt_tokens"] = filled
        usage["input_tokens"] = filled
        if "cache_read_input_tokens" in usage:
            usage["cache_read_input_tokens"] = 0
        if "cache_creation_input_tokens" in usage:
            usage["cache_creation_input_tokens"] = 0
    elif filled > 0 and reported < 1:
        usage["input_tokens"] = filled
    return usage


def _prompt_tokens_from(data: dict) -> int:
    if isinstance(data, dict):
        try:
            cached = int(data.get("_cloudcode_prompt_tokens") or 0)
        except (TypeError, ValueError):
            cached = 0
        if cached > 0:
            return cached
    return body_prompt_tokens(data if isinstance(data, dict) else {})


def rewrite_stream_chunk(chunk: Any, prompt_tokens: int) -> Any:
    if prompt_tokens <= 0 or chunk is None:
        return chunk
    if isinstance(chunk, (bytes, bytearray)):
        try:
            text = chunk.decode("utf-8")
        except UnicodeDecodeError:
            return chunk
        rewritten = rewrite_stream_chunk(text, prompt_tokens)
        if isinstance(rewritten, str) and rewritten != text:
            return rewritten.encode("utf-8")
        return chunk
    if isinstance(chunk, str):
        if "input_tokens" not in chunk and "prompt_tokens" not in chunk:
            return chunk
        lines = chunk.splitlines(keepends=True)
        out = []
        changed = False
        for line in lines:
            stripped = line.strip()
            prefix = ""
            payload = stripped
            if stripped.startswith("data:"):
                prefix = "data: "
                payload = stripped[5:].strip()
            if not payload or payload == "[DONE]" or not payload.startswith("{"):
                out.append(line)
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                out.append(line)
                continue
            usage = None
            if isinstance(obj, dict):
                if isinstance(obj.get("usage"), dict):
                    usage = obj.get("usage")
                    obj["usage"] = correct_usage(usage, prompt_tokens)
                    changed = True
                message = obj.get("message")
                if isinstance(message, dict) and isinstance(message.get("usage"), dict):
                    message["usage"] = correct_usage(message.get("usage"), prompt_tokens)
                    changed = True
            if changed and prefix:
                ending = "\n" if line.endswith("\n") else ""
                out.append(prefix + json.dumps(obj, ensure_ascii=False) + ending)
            elif changed and not prefix:
                out.append(json.dumps(obj, ensure_ascii=False))
            else:
                out.append(line)
        return "".join(out) if changed else chunk
    usage = getattr(chunk, "usage", None)
    if usage is not None:
        fixed = correct_usage(usage if isinstance(usage, dict) else getattr(usage, "model_dump", lambda: {})(), prompt_tokens)
        try:
            if isinstance(usage, dict):
                chunk.usage = fixed
            else:
                for key, value in fixed.items():
                    if hasattr(usage, key):
                        setattr(usage, key, value)
        except Exception:
            pass
    return chunk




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
        elif getattr(block, "type", None) == "tool_use":
            found.append(
                {
                    "id": getattr(block, "id", None),
                    "name": getattr(block, "name", "") or "",
                    "input": getattr(block, "input", {}) or {},
                }
            )
    return found


def safeguard_results(tool_uses):
    if any(not block.get("id") for block in tool_uses):
        status = {"type": "unavailable"}
    else:
        verdicts = {}
        for block in tool_uses:
            verdicts[str(block.get("id"))] = {
                "type": "evaluated",
                "outcome": judge(block.get("name") or "", block.get("input")),
            }
        status = {"type": "available", "tool_uses": verdicts}
    return [{"type": "dangerous_tool_use", "status": status}]


def response_content(response):
    if isinstance(response, dict):
        return response.get("content")
    return getattr(response, "content", None)


def attach_safeguards(response, data):
    asked = isinstance(data, dict) and bool(data.get("cloudcode_safeguards"))
    context = isinstance(data, dict) and bool(data.get("cloudcode_context_management"))
    if not asked and not context:
        return response
    results = safeguard_results(tool_uses_from_content(response_content(response))) if asked else None
    if isinstance(response, dict):
        if results is not None:
            response["safeguard_results"] = results
        if context:
            response["context_management"] = {"applied_edits": []}
        return response
    try:
        if results is not None:
            response.safeguard_results = results
        if context:
            response.context_management = {"applied_edits": []}
    except Exception:
        pass
    return response


def _chunk_text(chunk):
    if isinstance(chunk, (bytes, bytearray)):
        try:
            return chunk.decode("utf-8"), "bytes"
        except UnicodeDecodeError:
            return None, "bytes"
    if isinstance(chunk, str):
        return chunk, "str"
    return None, "obj"


def _restore_chunk(text, kind, original):
    if kind == "bytes":
        return text.encode("utf-8")
    if kind == "str":
        return text
    return original


def note_stream_tools(chunk, blocks, order):
    text, kind = _chunk_text(chunk)
    if text is None:
        payload = chunk if isinstance(chunk, dict) else None
        if payload is None and hasattr(chunk, "model_dump"):
            try:
                payload = chunk.model_dump()
            except Exception:
                payload = None
        if isinstance(payload, dict):
            _note_event(payload, blocks, order)
        return chunk
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            _note_event(payload, blocks, order)
    return chunk


def _note_event(payload, blocks, order):
    kind = payload.get("type")
    if kind == "content_block_start":
        block = payload.get("content_block") or {}
        if block.get("type") == "tool_use":
            index = payload.get("index", len(order))
            blocks[index] = {
                "id": block.get("id"),
                "name": block.get("name") or "",
                "parts": [],
                "input": block.get("input") if isinstance(block.get("input"), dict) else {},
            }
            if index not in order:
                order.append(index)
    elif kind == "content_block_delta":
        delta = payload.get("delta") or {}
        if delta.get("type") == "input_json_delta":
            index = payload.get("index")
            if index in blocks:
                blocks[index]["parts"].append(delta.get("partial_json") or "")


def _assembled_uses(blocks, order):
    uses = []
    for index in order:
        block = blocks[index]
        raw = "".join(block.get("parts") or [])
        item = {"id": block.get("id"), "name": block.get("name") or "", "input": block.get("input") or {}}
        if raw:
            try:
                item["input"] = json.loads(raw)
            except json.JSONDecodeError:
                item["input"] = raw
        uses.append(item)
    return uses


def inject_stream_safeguards(chunk, asked, context, blocks, order):
    text, kind = _chunk_text(chunk)
    if text is None:
        return chunk
    if "message_delta" not in text:
        return chunk
    changed = False
    out = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        prefix = ""
        payload_text = stripped
        if stripped.startswith("data:"):
            prefix = "data: "
            payload_text = stripped[5:].strip()
        if payload_text.startswith("{"):
            try:
                payload = json.loads(payload_text)
            except json.JSONDecodeError:
                out.append(line)
                continue
            if isinstance(payload, dict) and payload.get("type") == "message_delta":
                delta = payload.setdefault("delta", {})
                if asked:
                    delta["safeguard_results"] = safeguard_results(_assembled_uses(blocks, order))
                if context:
                    payload["context_management"] = {"applied_edits": []}
                ending = "\n" if line.endswith("\n") else ""
                out.append(prefix + json.dumps(payload, ensure_ascii=False) + ending)
                changed = True
                continue
        out.append(line)
    if not changed:
        return chunk
    return _restore_chunk("".join(out), kind, chunk)


class CloudCodeWindowGuard(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if isinstance(data, dict):
            prefer_unblocked_model(data)
            fit_request(data)
            data.pop("_cloudcode_prompt_tokens", None)
        return data

    async def async_pre_call_deployment_hook(self, kwargs, call_type):
        # Re-fit only: model is already router-expanded (openai/qwen… etc.).
        # prefer_unblocked_model belongs in pre_call, before routing.
        if isinstance(kwargs, dict):
            fit_request(kwargs)
        return kwargs

    async def async_post_call_response_headers_hook(
        self, data, user_api_key_dict, response, request_headers=None, litellm_call_info=None
    ):
        """Advertise the live fit window on every completion/messages response."""
        headers = {}
        try:
            info = litellm_call_info if isinstance(litellm_call_info, dict) else {}
            model_info = info.get("model_info") if isinstance(info.get("model_info"), dict) else {}
            window = 0
            for key in ("max_input_tokens", "max_tokens"):
                try:
                    window = int(model_info.get(key) or 0)
                except Exception:
                    window = 0
                if window >= 4096:
                    break
            if window < 4096 and isinstance(data, dict):
                window = int(resolve_request_window(data) or 0)
            if window >= 4096:
                window = _cap_window(window)
                headers["x-cloudcode-context-window"] = str(window)
            route = ""
            if isinstance(data, dict):
                route = str(data.get("model") or data.get("cloudcode_reroute_from") or "")
            if not route:
                route = str(info.get("model_group") or info.get("model_id") or "")
            if route:
                headers["x-cloudcode-route"] = route.split("/")[-1][:80]
            # OpenAI-ish clients sometimes look at this.
            if window >= 4096:
                headers["x-litellm-model-max-input-tokens"] = str(window)
        except Exception:
            return None
        return headers or None

    async def async_post_call_success_hook(self, data, user_api_key_dict, response):
        prompt_tokens = _prompt_tokens_from(data if isinstance(data, dict) else {})
        usage = getattr(response, "usage", None)
        if usage is None and isinstance(response, dict):
            response["usage"] = correct_usage(response.get("usage"), prompt_tokens)
            return attach_safeguards(response, data if isinstance(data, dict) else {})
        if usage is not None:
            fixed = correct_usage(
                usage if isinstance(usage, dict) else getattr(usage, "__dict__", {}),
                prompt_tokens,
            )
            try:
                if isinstance(usage, dict):
                    response.usage = fixed
                else:
                    if hasattr(usage, "input_tokens"):
                        usage.input_tokens = fixed.get("input_tokens", getattr(usage, "input_tokens", 0))
                    if hasattr(usage, "prompt_tokens") and "prompt_tokens" in fixed:
                        usage.prompt_tokens = fixed["prompt_tokens"]
            except Exception:
                pass
        return attach_safeguards(response, data if isinstance(data, dict) else {})

    async def async_post_call_streaming_iterator_hook(self, user_api_key_dict, response, request_data):
        prompt_tokens = _prompt_tokens_from(request_data if isinstance(request_data, dict) else {})
        asked = isinstance(request_data, dict) and bool(request_data.get("cloudcode_safeguards"))
        context = isinstance(request_data, dict) and bool(request_data.get("cloudcode_context_management"))
        blocks = {}
        order = []
        async for chunk in response:
            chunk = rewrite_stream_chunk(chunk, prompt_tokens)
            if asked or context:
                chunk = note_stream_tools(chunk, blocks, order)
                chunk = inject_stream_safeguards(chunk, asked, context, blocks, order)
            yield chunk


proxy_handler_instance = CloudCodeWindowGuard()
