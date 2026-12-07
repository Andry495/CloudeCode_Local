"""Локальный вход Claude (/v1/messages) и выход в чат Chrome: DeepSeek или Алиса."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cloudecode.config import load_config
from cloudecode.local_run import local_begin, local_followup
from cloudecode.paths import root

CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200


class Hub:
    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.pending: dict | None = None
        self.last_poll = 0.0

    def submit(self, provider: str, prompt: str, timeout: float) -> dict:
        with self.cv:
            if self.pending is not None:
                raise RuntimeError("Предыдущий запрос к браузеру ещё не закончился.")
            job = {
                "id": uuid.uuid4().hex,
                "provider": provider,
                "prompt": prompt,
                "taken": False,
                "result": None,
            }
            self.pending = job
            self.cv.notify_all()
            deadline = time.time() + timeout
            while job["result"] is None and time.time() < deadline:
                self.cv.wait(timeout=1)
            if self.pending is job:
                self.pending = None
            if job["result"] is None:
                raise TimeoutError(
                    "Chrome не ответил. Включите расширение browser\\extension и откройте чат."
                )
            return job["result"]

    def take(self, wait: float) -> dict | None:
        with self.cv:
            self.last_poll = time.time()
            deadline = time.time() + wait
            while (self.pending is None or self.pending.get("taken")) and time.time() < deadline:
                self.cv.wait(timeout=min(1, max(0.1, deadline - time.time())))
            job = self.pending
            if job is None or job.get("taken"):
                return None
            job["taken"] = True
            return {"id": job["id"], "provider": job["provider"], "prompt": job["prompt"]}

    def release(self, job_id: str) -> None:
        with self.cv:
            job = self.pending
            if job and job.get("id") == job_id and job.get("result") is None:
                job["taken"] = False
                self.cv.notify_all()

    def finish(self, payload: dict) -> bool:
        with self.cv:
            job = self.pending
            if not job or payload.get("id") != job["id"]:
                return False
            job["result"] = {
                "ok": bool(payload.get("ok")),
                "text": str(payload.get("text") or ""),
            }
            self.cv.notify_all()
            return True

    def extension_age(self) -> float | None:
        if not self.last_poll:
            return None
        return time.time() - self.last_poll


HUB = Hub()


def _content_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") in {"text", "input_text"} or "text" in block:
                    parts.append(str(block.get("text") or ""))
                elif block.get("type") == "tool_use":
                    parts.append("вызов " + str(block.get("name") or "") + " " + json.dumps(block.get("input") or {}, ensure_ascii=False))
                elif block.get("type") == "tool_result":
                    parts.append("результат инструмента: " + _content_text(block.get("content")))
                else:
                    parts.append(json.dumps(block, ensure_ascii=False))
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        return _content_text(content.get("content") or content.get("text"))
    return str(content)


def prompt_text(payload: dict, limit: int = 24000) -> str:
    chunks = []
    system = payload.get("system")
    if isinstance(system, str) and system.strip():
        chunks.append(system.strip())
    elif isinstance(system, list):
        text = "\n".join(_content_text(item) for item in system).strip()
        if text:
            chunks.append(text)
    for message in payload.get("messages") or []:
        if not isinstance(message, dict):
            continue
        chunks.append(f"{message.get('role') or 'user'}: {_content_text(message.get('content'))}")
    full = "\n\n".join(chunk for chunk in chunks if chunk).strip()
    if len(full) <= limit:
        return full
    tail = max(1000, limit - 1600)
    return full[:1500] + "\n\n…[середина промпта обрезана]\n\n" + full[-tail:]


_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL | re.IGNORECASE)


def _system_text(payload: dict) -> str:
    system = payload.get("system")
    if isinstance(system, str):
        return system.strip()
    if isinstance(system, list):
        return "\n".join(_content_text(item) for item in system).strip()
    return ""


def _clean_block(text: str) -> str:
    text = _REMINDER.sub("", text)
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("x-anthropic-billing-header:"):
            continue
        if stripped.startswith("You are Claude Code,"):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _noise_message(role: str, text: str) -> bool:
    if role != "system":
        return False
    head = text.lstrip()
    return (
        head.startswith("# Environment")
        or head.startswith("The following MCP")
        or head.startswith("Attribution for git")
        or "CONNECT_TIMEOUT" in head
    )


def browser_prompt(payload: dict, limit: int = 24000) -> str:
    chunks = []
    system = _clean_block(_system_text(payload))
    if system:
        chunks.append(system)
    for message in payload.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user")
        text = _clean_block(_content_text(message.get("content")))
        if not text or _noise_message(role, text):
            continue
        chunks.append(f"{role}: {text}")
    full = "\n\n".join(chunks).strip() or prompt_text(payload, limit)
    if len(full) <= limit:
        return full
    tail = max(1000, limit - 1600)
    return full[:1500] + "\n\n…[середина промпта обрезана]\n\n" + full[-tail:]


def last_user_text(payload: dict) -> str:
    for message in reversed(payload.get("messages") or []):
        if isinstance(message, dict) and message.get("role") == "user":
            return _content_text(message.get("content"))
    return ""


_SITE_LIMIT = {
    "deepseek": "Ограничение сети: отвечай только текстом. Файлы и картинки не прикладывай.",
    "alice": "Ограничение сети: текст или новая картинка. Сгенерированный файл верни в ответе.",
    "gigachat": "Ограничение сети: текст, новая картинка, правка или оживление фото. Сгенерированный файл верни в ответе.",
}


def _for_site(provider: str, prompt: str) -> str:
    note = _SITE_LIMIT.get(provider, "")
    if not note or note in prompt:
        return prompt
    return prompt.rstrip() + "\n\n" + note


def choose_provider(model: str, text: str) -> str:
    name = (model or "").casefold()
    if name in {"alice", "deepseek", "gigachat"}:
        return name
    task = text.casefold()
    if any(word in task for word in ("гигачат", "кандинск")):
        return "gigachat"
    if any(word in task for word in ("алис", "яндекс")):
        return "alice"
    if any(word in task for word in ("deepseek", "дипсик")):
        return "deepseek"
    if any(word in task for word in ("реставр", "стилиз", "отредактируй фото", "измени фото", "видео")):
        return "gigachat"
    if any(word in task for word in ("нарисуй", "картин", "изображен", "иллюстрац", "открытк", "аватар")):
        return "alice"
    if any(word in task for word in ("новост", "погод", "что сейчас", "найди в интернете", "курс ")):
        return "alice"
    return "deepseek"


def _listen() -> tuple[str, int]:
    browser = load_config().get("browser") or {}
    return str(browser.get("host") or "127.0.0.1"), int(browser.get("port") or 8767)


def endpoint() -> str:
    host, port = _listen()
    return f"http://{host}:{port}"


def state_path():
    return root() / "cache" / "run" / "bridge.json"


def bridge_status() -> dict:
    try:
        with urllib.request.urlopen(endpoint() + "/health", timeout=2) as response:
            if response.status != 200:
                return {}
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def healthy() -> bool:
    return bool(bridge_status())


def _chrome_exe():
    candidates = [
        os.environ.get("PROGRAMFILES", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("LOCALAPPDATA", "") + r"\Google\Chrome\Application\chrome.exe",
    ]
    from pathlib import Path

    for item in candidates:
        path = Path(item)
        if path.is_file():
            return path
    return None


def _open_extensions() -> None:
    chrome = _chrome_exe()
    if chrome is None:
        return
    subprocess.Popen([str(chrome), "chrome://extensions"], close_fds=True)


def host_endpoint() -> str:
    return "http://127.0.0.1:8768"


def host_up() -> bool:
    try:
        with urllib.request.urlopen(host_endpoint() + "/health", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def host_exe():
    return root() / "browser" / "host" / "bin" / "Debug" / "net9.0-windows" / "CloudeCode.BrowserHost.exe"


def start_host() -> str:
    if host_up():
        return "Окно входа уже открыто."
    exe = host_exe()
    if not exe.is_file():
        raise RuntimeError("Окно входа не собрано: " + str(exe))
    subprocess.Popen([str(exe)], cwd=str(root()), creationflags=CREATE_NEW_PROCESS_GROUP)
    for _ in range(50):
        if host_up():
            return "Окно входа открыто."
        time.sleep(0.25)
    raise RuntimeError("Окно входа не открыло порт 8768")


def stop_host() -> str:
    path = root() / "cache" / "run" / "host.json"
    pid = None
    if path.is_file():
        try:
            pid = json.loads(path.read_text(encoding="utf-8")).get("pid")
        except json.JSONDecodeError:
            pid = None
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        path.unlink(missing_ok=True)
        return "Окно входа закрыто."
    return "Окно входа не запущено."


def ask_host(provider: str, prompt: str, timeout: float) -> dict:
    body = json.dumps({"provider": provider, "prompt": prompt}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        host_endpoint() + "/ask",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError(raw or exc.reason) from exc
    if not isinstance(data, dict):
        raise RuntimeError("окно входа ответило не JSON")
    return data


def start_bridge() -> str:
    hint = (
        " Окно входа открыто. Один раз войдите: DeepSeek через Google, "
        "Алиса через Яндекс, ГигаЧат по телефону. Дальше туда уходит промпт Claude."
    )
    if healthy() and bridge_status().get("route") != "orchestrator":
        stop_bridge()
        for _ in range(40):
            if not healthy():
                break
            time.sleep(0.25)
    if healthy():
        start_host()
        return "Конвертер браузера уже слушает " + endpoint() + "." + hint
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root() / "src")
    env["PYTHONUTF8"] = "1"
    startup = subprocess.STARTUPINFO()
    startup.lpTitle = "CloudeCode browser"
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 1
    subprocess.Popen(
        [sys.executable, "-m", "cloudecode.bridge"],
        cwd=str(root()),
        env=env,
        creationflags=CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP,
        startupinfo=startup,
    )
    for _ in range(40):
        if healthy():
            start_host()
            return "Конвертер браузера слушает " + endpoint() + "." + hint
        time.sleep(0.25)
    raise RuntimeError("Конвертер браузера не открыл порт " + endpoint())


def stop_bridge() -> str:
    path = state_path()
    pid = None
    if path.is_file():
        try:
            pid = json.loads(path.read_text(encoding="utf-8")).get("pid")
        except json.JSONDecodeError:
            pid = None
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        path.unlink(missing_ok=True)
        stop_host()
        return "Конвертер браузера остановлен."
    if healthy():
        return "Конвертер отвечает, но его процесс не записан. Закройте окно CloudeCode browser."
    return "Конвертер браузера не запущен."


def _json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def anthropic_message(text: str, model: str) -> dict:
    return {
        "id": "msg_bridge",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": max(1, len(text) // 4)},
    }


def anthropic_turn(text: str, model: str, tool: dict | None) -> dict:
    message = anthropic_message(text, model)
    if not tool:
        return message
    message["content"] = [
        {"type": "text", "text": text},
        {"type": "tool_use", "id": tool["id"], "name": tool["name"], "input": tool["input"]},
    ]
    message["stop_reason"] = "tool_use"
    return message


def anthropic_stream_turn(text: str, model: str, tool: dict | None) -> bytes:
    if not tool:
        return anthropic_stream(text, model)
    message = anthropic_message("", model)
    message["content"] = []
    message["stop_reason"] = None
    partial = json.dumps(tool["input"], ensure_ascii=False)
    events = [
        ("message_start", {"type": "message_start", "message": message}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": tool["id"], "name": tool["name"], "input": {}}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": partial}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 1}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(
        f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n" for name, payload in events
    ).encode("utf-8")


def anthropic_stream(text: str, model: str) -> bytes:
    message = anthropic_message("", model)
    message["content"] = []
    message["stop_reason"] = None
    events = [
        ("message_start", {"type": "message_start", "message": message}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": max(1, len(text) // 4)}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(
        f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n" for name, payload in events
    ).encode("utf-8")


def openai_message(text: str, model: str) -> dict:
    return {
        "id": "chatcmpl-bridge",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
    }


def openai_stream(text: str, model: str) -> bytes:
    parts = [
        {"id": "chatcmpl-bridge", "object": "chat.completion.chunk", "model": model, "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
        {"id": "chatcmpl-bridge", "object": "chat.completion.chunk", "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    body = "".join(f"data: {json.dumps(part, ensure_ascii=False)}\n\n" for part in parts)
    return (body + "data: [DONE]\n\n").encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        print("[bridge]", self.command, self.path, flush=True)

    def _send(self, status: int, body: bytes, content_type: str) -> bool:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        try:
            self.end_headers()
            self.wfile.write(body)
            return True
        except (ConnectionError, BrokenPipeError, TimeoutError):
            return False

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _send_turn(self, payload: dict, model: str, turn: dict) -> None:
        text = str(turn.get("text") or "")
        tool = turn.get("tool")
        if payload.get("stream"):
            self._send(200, anthropic_stream_turn(text, model, tool), "text/event-stream; charset=utf-8")
            return
        self._send(200, _json_bytes(anthropic_turn(text, model, tool)), "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        payload = {"type": "error", "error": {"type": "api_error", "message": message}}
        self._send(status, _json_bytes(payload), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/health":
            age = HUB.extension_age()
            body = {"ok": True, "route": "orchestrator", "extension_age_sec": None if age is None else round(age, 1)}
            self._send(200, _json_bytes(body), "application/json; charset=utf-8")
            return
        if path == "/v1/models":
            body = {
                "object": "list",
                "data": [
                    {"id": "orchestrator", "object": "model"},
                    {"id": "deepseek", "object": "model"},
                    {"id": "alice", "object": "model"},
                    {"id": "gigachat", "object": "model"},
                ],
            }
            self._send(200, _json_bytes(body), "application/json; charset=utf-8")
            return
        if path == "/bridge/next":
            job = HUB.take(20)
            sent = self._send(200, _json_bytes(job or {}), "application/json; charset=utf-8")
            if job and not sent:
                HUB.release(job["id"])
            return
        self._error(404, "неизвестный путь")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            payload = self._read_json()
        except json.JSONDecodeError:
            self._error(400, "тело запроса не JSON")
            return
        if path == "/bridge/result":
            self._send(200 if HUB.finish(payload) else 404, b'{"ok":true}', "application/json")
            return
        if path == "/v1/messages/count_tokens":
            text = prompt_text(payload)
            self._send(200, _json_bytes({"input_tokens": max(1, len(text) // 4)}), "application/json")
            return
        if path not in {"/v1/messages", "/v1/chat/completions"}:
            self._error(404, "неизвестный путь")
            return
        model = str(payload.get("model") or "orchestrator")
        if path == "/v1/messages":
            follow = local_followup(payload)
            if follow is not None:
                step = follow["tool"]["name"] if follow.get("tool") else "готово"
                print(f"[bridge] запуск на ПК, шаг {step}", flush=True)
                self._send_turn(payload, model, follow)
                return
        user_text = last_user_text(payload)
        provider = choose_provider(model, user_text)
        prompt = browser_prompt(payload)
        prompt = _for_site(provider, prompt)
        if not prompt:
            self._error(400, "пустой запрос")
            return
        print(f"[bridge] сеть {provider}, промпт Claude {len(prompt)} символов", flush=True)
        try:
            if not host_up():
                start_host()
            result = ask_host(provider, prompt, 150)
        except TimeoutError:
            self._error(504, "Окно входа не дождалось ответа сайта.")
            return
        except Exception as exc:
            self._error(503, str(exc))
            return
        text = result.get("text") or ""
        if not result.get("ok"):
            self._error(502, text or "чат не ответил")
            return
        print(f"[bridge] ответ, символов {len(text)}", flush=True)
        if path == "/v1/messages":
            started = local_begin(payload, text)
            if started is not None:
                print("[bridge] запуск на ПК, шаг Write", flush=True)
                self._send_turn(payload, model, started)
                return
        if path == "/v1/chat/completions":
            if payload.get("stream"):
                self._send(200, openai_stream(text, model), "text/event-stream; charset=utf-8")
            else:
                self._send(200, _json_bytes(openai_message(text, model)), "application/json; charset=utf-8")
            return
        if payload.get("stream"):
            self._send(200, anthropic_stream(text, model), "text/event-stream; charset=utf-8")
            return
        self._send(200, _json_bytes(anthropic_message(text, model)), "application/json; charset=utf-8")


class BridgeServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        exc = sys.exception()
        if isinstance(exc, (ConnectionError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main() -> int:
    host, port = _listen()
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")
    server = BridgeServer((host, port), Handler)
    print(f"Конвертер слушает http://{host}:{port}", flush=True)
    print("Вход для Claude: POST /v1/messages. Выход: окно входа DeepSeek, Алиса, ГигаЧат.", flush=True)
    print("Расширение: " + str(root() / "browser" / "extension"), flush=True)
    try:
        server.serve_forever()
    finally:
        path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
