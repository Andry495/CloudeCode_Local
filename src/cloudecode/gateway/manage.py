"""Запуск и остановка процесса шлюза в отдельном окне."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from cloudecode.config import load_config
from cloudecode.paths import apply_portable_env, root

CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200


def state_path() -> Path:
    return root() / "cache" / "run" / "gateway.json"


def route_path() -> Path:
    return root() / "cache" / "run" / "connection.json"


def gateway_port() -> int:
    cfg = load_config()
    model = cfg.get("model") or {}
    return int(model.get("gateway_port") or 8765)


def endpoint() -> str:
    return f"http://127.0.0.1:{gateway_port()}"


def _load_state() -> dict:
    path = state_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def healthy() -> bool:
    try:
        with urllib.request.urlopen(endpoint() + "/gateway/status", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def stop_gateway() -> str:
    state = _load_state()
    pid = state.get("pid")
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        state_path().unlink(missing_ok=True)
        for _ in range(20):
            if not healthy():
                break
            time.sleep(0.2)
        return "Шлюз остановлен."
    if healthy():
        state_path().unlink(missing_ok=True)
        return "Шлюз отвечал, но PID неизвестен — закройте окно CloudeCode gateway."
    state_path().unlink(missing_ok=True)
    return "Шлюз не запущен."


def _python() -> Path:
    portable = root() / "runtime" / "python" / "python.exe"
    if portable.is_file():
        return portable
    return Path(sys.executable)


def _spawn() -> subprocess.Popen:
    apply_portable_env()
    py = _python()
    route = route_path()
    args = [
        str(py),
        "-m",
        "cloudecode.gateway",
        "--port",
        str(gateway_port()),
        "--route-file",
        str(route),
        "--alias",
        "cloudecode",
    ]
    env = os.environ.copy()
    startup = subprocess.STARTUPINFO()
    startup.lpTitle = "CloudeCode gateway"
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 1
    return subprocess.Popen(
        args,
        cwd=str(root()),
        env=env,
        creationflags=CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP,
        startupinfo=startup,
    )


def start_gateway() -> str:
    if healthy():
        return f"Шлюз уже отвечает на {endpoint()}."
    process = _spawn()
    deadline = time.time() + 30
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Шлюз остановился при запуске.")
        if healthy():
            state = _load_state()
            if not state.get("pid"):
                state_path().parent.mkdir(parents=True, exist_ok=True)
                state_path().write_text(
                    json.dumps({"pid": process.pid, "port": gateway_port()}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            return f"Шлюз запущен: {endpoint()}."
        time.sleep(0.25)
    raise TimeoutError("Шлюз не ответил за 30 секунд.")


def ensure_gateway() -> str:
    return start_gateway()
