"""Local Anthropic endpoint. Claude talks here; this process talks to DeepSeek, Alice, or GigaChat."""

import base64
import json
import os
import ssl
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS = os.path.join(ROOT, "accounts.json")
CONFIG = os.path.join(ROOT, "bridge.json")
PROVIDERS = ("deepseek", "alice", "gigachat")
PROJECT = os.path.dirname(os.path.dirname(ROOT))
_TOKENS = {}
_LOGIN_LOCK = threading.Lock()
RUNTIME = {"active": "", "accounts": {}}


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def save_accounts(data):
    with open(ACCOUNTS, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def accounts():
    forced = (os.environ.get("BRIDGE_PROVIDER") or "").strip().lower()
    if forced in PROVIDERS and not RUNTIME["active"]:
        RUNTIME["active"] = forced
    active = RUNTIME["active"] if RUNTIME["active"] in PROVIDERS else "deepseek"
    merged = {}
    for name in PROVIDERS:
        block = RUNTIME["accounts"].get(name) or {}
        merged[name] = {
            "login": str(block.get("login") or ""),
            "password": str(block.get("password") or ""),
            "session": str(block.get("session") or ""),
        }
    return {"active": active, "accounts": merged}


def provider_account(data, provider):
    block = (data.get("accounts") or {}).get(provider) or {}
    if not isinstance(block, dict):
        return {"login": "", "password": ""}
    return {
        "login": str(block.get("login") or ""),
        "password": str(block.get("password") or ""),
        "session": str(block.get("session") or ""),
    }


def account_label(account):
    login = account["login"].strip()
    if login:
        return login
    if account["password"].strip():
        return "секрет задан"
    return "пусто"


def account_ready(name, account):
    secret = account["password"].strip()
    session = account.get("session", "").strip()
    if name == "deepseek":
        if secret.startswith("sk-") or len(session) >= 40:
            return True
        return "@" in account["login"] and bool(secret)
    return bool(secret)


def account_view(data):
    view = {}
    for name in PROVIDERS:
        account = provider_account(data, name)
        view[name] = {
            "login": account["login"],
            "ready": account_ready(name, account),
        }
    return view


def text_of(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(item.get("text") or "")
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    return json.dumps(value, ensure_ascii=False)


def to_openai(system, messages):
    out = []
    system_text = text_of(system).strip()
    if system_text:
        out.append({"role": "system", "content": system_text})
    for message in messages or []:
        role = message.get("role") or "user"
        content = message.get("content")
        if isinstance(content, str) or content is None:
            out.append({"role": role, "content": text_of(content)})
            continue
        texts = []
        calls = []
        results = []
        for block in content:
            if not isinstance(block, dict):
                texts.append(str(block))
                continue
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text") or "")
            elif kind == "tool_use":
                calls.append({
                    "id": block.get("id") or ("toolu_" + uuid.uuid4().hex[:12]),
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "tool",
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                })
            elif kind == "tool_result":
                results.append(block)
            else:
                texts.append(text_of(block.get("content") or block.get("text")))
        joined = "\n".join(part for part in texts if part)
        if role == "assistant" and calls:
            out.append({"role": "assistant", "content": joined, "tool_calls": calls})
        elif results:
            if joined:
                out.append({"role": "user", "content": joined})
            for block in results:
                out.append({
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id") or "",
                    "content": text_of(block.get("content")),
                })
        else:
            out.append({"role": role if role in ("user", "assistant", "system") else "user", "content": joined})
    return out


def to_tools(tools):
    converted = []
    for tool in tools or []:
        converted.append({
            "type": "function",
            "function": {
                "name": tool.get("name") or "tool",
                "description": tool.get("description") or "",
                "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
            },
        })
    return converted


def host_of(url):
    return urllib.request.urlparse(url).hostname or ""


def http_call(url, payload, headers, timeout=180, form=False):
    if form:
        data = payload if isinstance(payload, bytes) else payload.encode("utf-8")
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = dict(headers)
        headers.setdefault("Content-Type", "application/json")
    contexts = [ssl.create_default_context()]
    host = host_of(url)
    if host.endswith("sberbank.ru") or host.endswith("giga.chat"):
        contexts.append(ssl._create_unverified_context())
    last = None
    raw = b""
    for context in contexts:
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace")
            raise RuntimeError(f"{error.code} {host}: {body[:900]}") from error
        except urllib.error.URLError as error:
            last = error
            if "CERTIFICATE_VERIFY_FAILED" in str(error) and context is contexts[0] and len(contexts) > 1:
                continue
            raise RuntimeError(f"Нет связи с {host}: {error.reason}") from error
    else:
        raise RuntimeError(f"Нет связи с {host}: {last}")
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return {}
    if text.startswith("data:") or "\ndata:" in text:
        return {"_sse": text}
    return json.loads(text)


def read_choice(data):
    if data.get("_sse"):
        chunks = []
        for line in data["_sse"].splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            piece = line[5:].strip()
            if not piece or piece == "[DONE]":
                continue
            try:
                event = json.loads(piece)
            except json.JSONDecodeError:
                chunks.append(piece)
                continue
            delta = ((event.get("choices") or [{}])[0].get("delta") or {}).get("content")
            if delta:
                chunks.append(delta)
        return {"text": "".join(chunks), "tools": []}
    choice = ((data.get("choices") or [{}])[0].get("message") or {})
    text = choice.get("content") or ""
    if isinstance(text, list):
        text = text_of(text)
    tools = []
    for call in choice.get("tool_calls") or []:
        function = call.get("function") or {}
        raw = function.get("arguments") or "{}"
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        if not isinstance(parsed, dict):
            parsed = {"value": parsed}
        tools.append({
            "id": call.get("id") or ("toolu_" + uuid.uuid4().hex[:12]),
            "name": function.get("name") or "tool",
            "input": parsed,
        })
    return {"text": text or "", "tools": tools}


def openai_chat(url, headers, model, system, messages, tools):
    payload = {
        "model": model,
        "messages": to_openai(system, messages),
        "stream": False,
    }
    converted = to_tools(tools)
    if converted:
        payload["tools"] = converted
    data = http_call(url, payload, headers)
    return read_choice(data)


def require_secret(name, secret, hint):
    if not (secret or "").strip():
        raise RuntimeError(f"В accounts.json пустой пароль для {name}. {hint}")
    return secret.strip()


def token_value(raw):
    raw = (raw or "").strip()
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            raw = str(parsed.get("value") or raw).strip()
        except json.JSONDecodeError:
            pass
    return raw


def deepseek_kind(account):
    login = (account.get("login") or "").strip()
    password = token_value(account.get("password"))
    session = token_value(account.get("session"))
    if password.startswith("sk-"):
        return "api", password
    if len(session) >= 40 and " " not in session:
        return "web", session
    if len(password) >= 40 and " " not in password and "@" not in login:
        return "web", password
    return "google", password


def google_login(login, password):
    with _LOGIN_LOCK:
        script = os.path.join(ROOT, "deepseek-google.js")
        node = os.path.join(PROJECT, "runtime", "node", "node.exe")
        if not os.path.exists(node) or not os.path.exists(script):
            raise RuntimeError("Нет программы входа DeepSeek через Google.")
        env = os.environ.copy()
        env["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(PROJECT, "runtime", "playwright-browsers")
        print("Беру вход DeepSeek из уже открытого Chrome. Если Chrome спросит Allow, нажмите его.")
        result = subprocess.run(
            [node, script],
            input=b"{}",
            stdout=subprocess.PIPE,
            cwd=PROJECT,
            env=env,
            timeout=360,
        )
        lines = [line.strip() for line in result.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        token = lines[-1] if lines else ""
        if result.returncode != 0 or len(token) < 40 or " " in token:
            raise RuntimeError(
                "Вход в DeepSeek через Google не завершился. Если Google просил подтверждение, доделайте его в окне и запустите снова."
            )
        return token


def ensure_deepseek_session():
    current = provider_account(accounts(), "deepseek")
    session = token_value(current.get("session"))
    if len(session) >= 40 and " " not in session:
        return session
    session = google_login(current["login"], current["password"])
    RUNTIME["accounts"].setdefault("deepseek", {})
    RUNTIME["accounts"]["deepseek"]["session"] = session
    RUNTIME["accounts"]["deepseek"]["password"] = ""
    return session


def accept_credentials(provider, login, password):
    if provider not in PROVIDERS:
        raise RuntimeError("Провайдер: deepseek, alice или gigachat.")
    account = {"login": str(login or ""), "password": str(password or ""), "session": ""}
    RUNTIME["active"] = provider
    RUNTIME["accounts"][provider] = account
    if provider == "deepseek":
        try:
            kind, _secret = deepseek_kind(account)
            if kind == "google":
                account["session"] = google_login(account["login"], account["password"])
                account["password"] = ""
        except Exception:
            account["password"] = ""
            raise
    if not account_ready(provider, account):
        raise RuntimeError("Для этой сети не хватает логина или пароля.")
    return {"active": provider, "login": account["login"].strip(), "ready": True}


def deepseek_chat(account, system, messages, tools):
    kind, secret = deepseek_kind(account)
    if kind == "google":
        secret = ensure_deepseek_session()
        kind = "web"
    if kind == "api":
        return openai_chat(
            "https://api.deepseek.com/chat/completions",
            {"Authorization": "Bearer " + secret},
            "deepseek-chat",
            system,
            messages,
            tools,
        )
    prompt = text_of(system)
    for message in to_openai(None, messages):
        prompt += f"\n\n[{message.get('role')}]\n{message.get('content') or ''}"
    headers = {
        "Authorization": "Bearer " + secret,
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
    }
    created = http_call(
        "https://chat.deepseek.com/api/v0/chat_session/create",
        {"character_id": None},
        headers,
    )
    blob = created.get("data") or created
    biz = blob.get("biz_data") or blob
    session = (biz.get("chat_session") or {}).get("id") or biz.get("chat_session_id") or blob.get("id")
    if not session:
        code = created.get("code")
        raise RuntimeError(
            "DeepSeek не открыл сессию по этому userToken"
            + (f" (code {code})" if code is not None else "")
            + ". Войдите на сайт заново и скопируйте userToken ещё раз. "
            "Если сайт просит проверку браузера, поставьте ключ sk-."
        )
    result = http_call(
        "https://chat.deepseek.com/api/v0/chat/completion",
        {
            "chat_session_id": session,
            "parent_message_id": None,
            "prompt": prompt.strip(),
            "ref_file_ids": [],
            "thinking_enabled": False,
            "search_enabled": False,
        },
        headers,
        timeout=180,
    )
    if result.get("code") not in (None, 0):
        raise RuntimeError(
            "Сайт DeepSeek отклонил запрос без браузерной проверки. "
            "Поставьте в password ключ sk- с platform.deepseek.com: с ним Claude сохраняет вызов инструментов."
        )
    choice = read_choice(result)
    if choice["text"] or choice["tools"]:
        return choice
    nested = result.get("data") or {}
    content = nested.get("content") or nested.get("response") or ""
    if not content:
        raise RuntimeError(
            "Сайт DeepSeek не вернул текст. Для правок файлов нужен ключ sk-: веб-сессия не передаёт инструменты Claude."
        )
    return {"text": content if isinstance(content, str) else text_of(content), "tools": []}


def alice_chat(account, system, messages, tools):
    folder = (account.get("login") or "").strip()
    secret = require_secret(
        "Алисы",
        account.get("password"),
        "Логин — идентификатор каталога, пароль — API-ключ из Yandex AI Studio.",
    )
    if not folder or len(secret) < 20 or " " in secret:
        raise RuntimeError(
            "Алиса в браузере не принимает пароль Яндекс ID из файла. "
            "Логин — идентификатор каталога, пароль — API-ключ из https://aistudio.yandex.ru/ "
            "(его выдают после входа в Яндекс ID)."
        )
    return openai_chat(
        "https://ai.api.cloud.yandex.net/v1/chat/completions",
        {"Authorization": "Api-Key " + secret, "OpenAI-Project": folder},
        f"gpt://{folder}/aliceai-llm",
        system,
        messages,
        tools,
    )


def gigachat_key(account):
    login = (account.get("login") or "").strip()
    secret = require_secret(
        "GigaChat",
        account.get("password"),
        "Пароль — ключ авторизации из кабинета developers.sber.ru.",
    )
    if secret.lower().startswith("basic "):
        secret = secret.split(None, 1)[1].strip()
    if ":" in secret:
        secret = base64.b64encode(secret.encode("utf-8")).decode("ascii")
    elif login and len(secret) < 40:
        secret = base64.b64encode(f"{login}:{secret}".encode("utf-8")).decode("ascii")
    if len(secret) < 20:
        raise RuntimeError(
            "GigaChat не входит по паролю Сбер ID: там SMS и проверка. "
            "В password нужен ключ авторизации с https://developers.sber.ru/studio "
            "(его выдают после входа в кабинет)."
        )
    return secret


def gigachat_token(account):
    key = gigachat_key(account)
    cached = _TOKENS.get(key)
    if cached and cached[0] > time.time() + 20:
        return cached[1]
    data = http_call(
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        b"scope=GIGACHAT_API_PERS",
        {
            "Authorization": "Basic " + key,
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        form=True,
    )
    token = data.get("access_token")
    if not token:
        raise RuntimeError("GigaChat не выдал токен. Проверьте ключ авторизации.")
    _TOKENS[key] = (time.time() + 25 * 60, token)
    return token


def gigachat_chat(account, system, messages, tools):
    token = gigachat_token(account)
    return openai_chat(
        "https://api.giga.chat/v1/chat/completions",
        {"Authorization": "Bearer " + token},
        "GigaChat",
        system,
        messages,
        tools,
    )


DRIVERS = {
    "deepseek": deepseek_chat,
    "alice": alice_chat,
    "gigachat": gigachat_chat,
}


def pick_provider(body, data):
    model = str(body.get("model") or "").lower()
    for name in PROVIDERS:
        if name in model:
            return name
    active = str(data.get("active") or "deepseek").lower()
    return active if active in PROVIDERS else "deepseek"


def content_blocks(result):
    blocks = []
    if result.get("text"):
        blocks.append({"type": "text", "text": result["text"]})
    for tool in result.get("tools") or []:
        blocks.append({
            "type": "tool_use",
            "id": tool["id"],
            "name": tool["name"],
            "input": tool["input"],
        })
    if not blocks:
        blocks.append({"type": "text", "text": ""})
    return blocks


def sse(event, payload):
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def stream_bytes(model, result):
    blocks = content_blocks(result)
    stop = "tool_use" if result.get("tools") else "end_turn"
    parts = [
        sse("message_start", {
            "type": "message_start",
            "message": {
                "id": "msg_" + uuid.uuid4().hex[:12],
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": model,
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        })
    ]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            parts.append(sse("content_block_start", {
                "type": "content_block_start",
                "index": index,
                "content_block": {"type": "text", "text": ""},
            }))
            parts.append(sse("content_block_delta", {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "text_delta", "text": block["text"]},
            }))
        else:
            parts.append(sse("content_block_start", {
                "type": "content_block_start",
                "index": index,
                "content_block": {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}},
            }))
            parts.append(sse("content_block_delta", {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "input_json_delta", "partial_json": json.dumps(block["input"], ensure_ascii=False)},
            }))
        parts.append(sse("content_block_stop", {"type": "content_block_stop", "index": index}))
    parts.append(sse("message_delta", {
        "type": "message_delta",
        "delta": {"stop_reason": stop, "stop_sequence": None},
        "usage": {"output_tokens": 0},
    }))
    parts.append(sse("message_stop", {"type": "message_stop"}))
    return b"".join(parts)


def answer(body):
    data = accounts()
    provider = pick_provider(body, data)
    account = provider_account(data, provider)
    result = DRIVERS[provider](account, body.get("system"), body.get("messages") or [], body.get("tools") or [])
    return provider, result


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print("[bridge]", self.command, self.path.split("?", 1)[0])

    def _send(self, status, body, content_type):
        encoded = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _json(self, status, payload):
        self._send(status, payload, "application/json; charset=utf-8")

    def _error(self, message):
        self._json(502, {"type": "error", "error": {"type": "api_error", "message": message}})

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/"):
            try:
                active = accounts().get("active")
            except Exception as error:
                self._json(200, {"status": "setup", "detail": str(error)})
                return
            self._json(200, {"status": "ok", "provider": active, "accounts": account_view(accounts())})
            return
        if path == "/v1/models":
            data = accounts()
            view = account_view(data)
            self._json(200, {
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "login": view[name]["login"], "ready": view[name]["ready"]}
                    for name in PROVIDERS
                ],
            })
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._error("Не разобрал тело запроса.")
            return
        try:
            if path == "/credentials":
                result = accept_credentials(
                    str(body.get("provider") or "").lower(),
                    body.get("login"),
                    body.get("password"),
                )
                self._json(200, result)
                return
            if path == "/switch":
                name = str(body.get("provider") or "").lower()
                if name not in PROVIDERS:
                    raise RuntimeError("Провайдер: deepseek, alice или gigachat.")
                RUNTIME["active"] = name
                account = provider_account(accounts(), name)
                self._json(200, {"active": name, "login": account["login"], "ready": account_ready(name, account)})
                return
            if path == "/v1/messages/count_tokens":
                self._json(200, {"input_tokens": max(1, len(raw) // 4)})
                return
            if path != "/v1/messages":
                self._json(404, {"error": "not found"})
                return
            provider, result = answer(body)
            model = body.get("model") or provider
            if body.get("stream"):
                payload = stream_bytes(model, result)
                self._send(200, payload, "text/event-stream; charset=utf-8")
                return
            blocks = content_blocks(result)
            self._json(200, {
                "id": "msg_" + uuid.uuid4().hex[:12],
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": blocks,
                "stop_reason": "tool_use" if result.get("tools") else "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            })
        except Exception as error:
            self._error(str(error))


def self_check():
    converted = to_openai(
        "sys",
        [
            {"role": "user", "content": [{"type": "text", "text": "hi"}]},
            {"role": "assistant", "content": [{
                "type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"path": "a"},
            }]},
            {"role": "user", "content": [{
                "type": "tool_result", "tool_use_id": "toolu_1", "content": "ok",
            }]},
        ],
    )
    assert converted[0]["role"] == "system"
    assert converted[2]["tool_calls"][0]["function"]["name"] == "Read"
    assert converted[3]["role"] == "tool"
    blob = stream_bytes("deepseek", {"text": "pong", "tools": []})
    assert b"event: message_stop" in blob
    sample = {
        "active": "deepseek",
        "accounts": {
            "deepseek": {"login": "deepseek-user", "password": "secret-d"},
            "alice": {"login": "folder-alice", "password": "secret-a"},
            "gigachat": {"login": "", "password": "secret-g"},
        },
    }
    assert pick_provider({"model": "alice"}, sample) == "alice"
    assert provider_account(sample, "alice")["password"] == "secret-a"
    assert provider_account(sample, "deepseek")["password"] == "secret-d"
    assert provider_account(sample, "gigachat")["login"] == ""
    assert account_view(sample)["gigachat"]["ready"] is True
    assert account_label(provider_account(sample, "alice")) == "folder-alice"
    kind, _secret = deepseek_kind({"login": "me@gmail.com", "password": "google-pass", "session": ""})
    assert kind == "google"
    kind, secret = deepseek_kind({"login": "me@gmail.com", "password": "google-pass", "session": "t" * 40})
    assert kind == "web" and secret == "t" * 40
    kind, secret = deepseek_kind({"login": "", "password": "sk-localkey", "session": ""})
    assert kind == "api" and secret == "sk-localkey"
    assert account_ready("deepseek", {"login": "me@gmail.com", "password": "google-pass", "session": ""}) is True
    print("bridge check ok")


def main():
    if "--check" in sys.argv:
        self_check()
        return
    config = load_json(CONFIG, {"host": "127.0.0.1", "port": 8090})
    host = config.get("host") or "127.0.0.1"
    port = int(config.get("port") or 8090)
    print(f"Конвертер http://{host}:{port}")
    print("Логин и пароль задаются при запуске и в файл не пишутся.")
    class Server(ThreadingHTTPServer):
        allow_reuse_address = True

    Server((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
