from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from cloudecode.config import load_config
from cloudecode.hardware import can_load_model, inference_profile
from cloudecode.keys import model_key
from cloudecode.model_select import choose_model
from cloudecode.paths import apply_portable_env, root

CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def state_path() -> Path:
    return root() / "cache" / "run" / "server.json"


def log_path() -> Path:
    return root() / "cache" / "logs" / "llama-server.log"


def find_server(gpu: bool = False) -> Path | None:
    if gpu:
        cuda = root() / "runtime" / "llama-cuda" / "llama-server.exe"
        if cuda.is_file():
            return cuda
    base = root() / "runtime" / "llama"
    direct = base / "llama-server.exe"
    if direct.exists():
        return direct
    if not base.exists():
        return None
    found = list(base.rglob("llama-server.exe"))
    return found[0] if found else None


def _load_state() -> dict:
    path = state_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def endpoint() -> str:
    cfg = load_config()
    host = cfg["model"].get("host", "127.0.0.1")
    port = int(cfg["model"].get("port", 8766))
    return f"http://{host}:{port}"


def running_context() -> int | None:
    try:
        with urllib.request.urlopen(endpoint() + "/v1/models", timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    rows = payload.get("data") or []
    if not rows:
        return None
    try:
        value = int(rows[0].get("meta", {}).get("n_ctx") or 0)
    except (TypeError, ValueError):
        return None
    return value or None


def healthy() -> bool:
    for suffix in ("/health", "/v1/models"):
        try:
            with urllib.request.urlopen(endpoint() + suffix, timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:
            continue
    return False


def stop_server() -> str:
    state = _load_state()
    pid = state.get("pid")
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    elif healthy():
        subprocess.run(["taskkill", "/IM", "llama-server.exe", "/T", "/F"], capture_output=True, check=False)
    else:
        return "Сервер модели не запущен."
    state_path().unlink(missing_ok=True)
    return "Сервер модели остановлен."


def _help_text(exe: Path) -> str:
    env = os.environ.copy()
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    result = subprocess.run(
        [str(exe), "--help"],
        cwd=str(exe.parent),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    return (result.stdout or "") + "\n" + (result.stderr or "")


def _args(
    exe: Path,
    model: Path,
    profile,
    host: str,
    port: int,
    optional: bool,
    gpu_layers: int = 0,
    entry: dict | None = None,
) -> list[str]:
    help_text = _help_text(exe) if optional else ""
    args = [str(exe), "-m", str(model), "--host", host, "--port", str(port), "-c", str(profile.context), "-t", str(profile.threads), "-b", str(profile.batch)]
    if not optional:
        return args
    if gpu_layers and "--n-gpu-layers" in help_text:
        args.extend(["--n-gpu-layers", str(gpu_layers)])
    entry = entry or {}

    def add(flag: str, value: str | None = None) -> None:
        if flag in help_text:
            args.append(flag)
            if value is not None:
                args.append(value)

    add("-fa", "on")
    add("--cache-type-k", "q8_0")
    add("--cache-type-v", "q8_0")
    add("-np", "1")
    add("--alias", str(entry.get("alias") or "cloudecode"))
    add("--jinja")
    template = entry.get("chat_template")
    if template and (root() / str(template)).is_file():
        add("--chat-template-file", str(root() / str(template)))
    sampling = entry.get("sampling") or {}
    if "temperature" in sampling:
        add("--temp", str(sampling["temperature"]))
    if "top_p" in sampling:
        add("--top-p", str(sampling["top_p"]))
    if "top_k" in sampling:
        add("--top-k", str(sampling["top_k"]))
    add("--no-webui")
    # У abliterated-весов режим размышлений ломает ответ: он уходит в пустой thinking.
    add("--reasoning", "off")
    log_path().parent.mkdir(parents=True, exist_ok=True)
    add("--log-file", str(log_path()))
    return args


def _spawn(args: list[str], exe: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    env["LLAMA_API_KEY"] = model_key()  # ключ шлюза → модель; в командной строке его не видно
    startup = subprocess.STARTUPINFO()
    startup.lpTitle = "CloudeCode model"
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 1
    return subprocess.Popen(
        args,
        cwd=str(exe.parent),
        env=env,
        creationflags=CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS,
        startupinfo=startup,
    )


def _publish_claude_context(context: int) -> None:
    for relative in ("config/claude/settings.json", ".claude/settings.local.json"):
        path = root() / relative
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        env = data.setdefault("env", {})
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(context)
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = "2048"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def start_server(force: bool = False) -> str:
    apply_portable_env()
    cfg = load_config()
    if healthy() and not _load_state().get("console"):
        stop_server()
        for _ in range(40):
            if not healthy():
                break
            time.sleep(0.25)
    choice = choose_model()
    allowed, message = can_load_model(cfg, force, choice)
    if not allowed:
        raise RuntimeError(message)
    exe = find_server(choice.device == "gpu")
    if exe is None:
        raise RuntimeError("Не найден runtime\\llama\\llama-server.exe. Запустите python scripts\\bootstrap.py")
    model = choice.path
    if not model.exists():
        raise RuntimeError(f"Не найдена модель {model}. Запустите python scripts\\bootstrap.py")
    with model.open("rb") as handle:
        if handle.read(4) != b"GGUF":
            raise RuntimeError("Файл модели повреждён: нет подписи GGUF.")
    profile = inference_profile(cfg, int(choice.entry.get("params_b", 3)))
    if healthy():
        current = running_context()
        state = _load_state()
        if current is not None and current >= profile.context and state.get("console") and state.get("keyed"):
            _publish_claude_context(profile.context)
            return "Сервер модели уже отвечает на 127.0.0.1. Журнал в окне CloudeCode model."
        stop_server()
        for _ in range(40):
            if not healthy():
                break
            time.sleep(0.25)
    host = cfg["model"].get("host", "127.0.0.1")
    port = int(cfg["model"].get("port", 8766))
    process = _spawn(
        _args(exe, model, profile, host, port, optional=True, gpu_layers=choice.gpu_layers, entry=choice.entry),
        exe,
    )
    time.sleep(2)
    if process.poll() is not None:
        process = _spawn(_args(exe, model, profile, host, port, optional=False), exe)
    deadline = time.time() + 180
    while time.time() < deadline:
        if process.poll() is not None:
            tail = ""
            if log_path().exists():
                tail = "\n".join(log_path().read_text(encoding="utf-8", errors="replace").splitlines()[-30:])
            raise RuntimeError("Сервер модели остановился при запуске.\n" + tail)
        if healthy():
            state_path().parent.mkdir(parents=True, exist_ok=True)
            state_path().write_text(
                json.dumps(
                    {
                        "pid": process.pid,
                        "port": port,
                        "context": profile.context,
                        "threads": profile.threads,
                        "model": str(model),
                        "console": True,
                        "keyed": True,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            _publish_claude_context(profile.context)
            return (
                f"Модель запущена: {choice.entry['id']}, контекст {profile.context}, потоки {profile.threads}. "
                f"{profile.note}. {choice.reason}"
            )
        time.sleep(1)
    raise TimeoutError("Модель не ответила за 180 секунд. Смотрите cache\\logs\\llama-server.log")


def ensure_server(force: bool = False) -> str:
    return start_server(force=force)


def run_foreground(force: bool = False) -> int:
    """Запуск llama-server в текущем окне (для scripts\\serve-model.bat)."""
    apply_portable_env()
    cfg = load_config()
    if healthy():
        stop_server()
        for _ in range(40):
            if not healthy():
                break
            time.sleep(0.25)
    choice = choose_model()
    allowed, message = can_load_model(cfg, force, choice)
    if not allowed:
        raise RuntimeError(message)
    exe = find_server(choice.device == "gpu")
    if exe is None:
        raise RuntimeError("Не найден runtime\\llama\\llama-server.exe. Запустите python scripts\\bootstrap.py")
    model = choice.path
    if not model.exists():
        raise RuntimeError(f"Не найдена модель {model}. Запустите python scripts\\bootstrap.py")
    with model.open("rb") as handle:
        if handle.read(4) != b"GGUF":
            raise RuntimeError("Файл модели повреждён: нет подписи GGUF.")
    profile = inference_profile(cfg, int(choice.entry.get("params_b", 3)))
    host = cfg["model"].get("host", "127.0.0.1")
    port = int(cfg["model"].get("port", 8766))
    args = _args(exe, model, profile, host, port, optional=True, gpu_layers=choice.gpu_layers, entry=choice.entry)
    env = os.environ.copy()
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    env["LLAMA_API_KEY"] = model_key()
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "port": port,
                "context": profile.context,
                "threads": profile.threads,
                "model": str(model),
                "console": True,
                "keyed": True,
                "foreground": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _publish_claude_context(profile.context)
    print(
        f"Модель (foreground): {choice.entry['id']}, контекст {profile.context}, "
        f"http://{host}:{port}/  {choice.reason}",
        flush=True,
    )
    completed = subprocess.run(args, cwd=str(exe.parent), env=env, check=False)
    state_path().unlink(missing_ok=True)
    return int(completed.returncode)
