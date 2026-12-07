from __future__ import annotations

import os
from pathlib import Path


def root() -> Path:
    return Path(__file__).resolve().parents[2]


def ensure_tree() -> None:
    for relative in (
        "cache/logs",
        "cache/temp",
        "cache/home",
        "cache/pyc",
        "cache/pip",
        "cache/huggingface",
        "cache/nuget",
        "cache/gradle",
        "cache/composer",
        "cache/dotnet",
        "cache/run",
        "cache/arduino-downloads",
        "data/sessions",
        "data/memory",
        "data/outbox",
        "work",
        "models",
        "runtime/arduino-data",
        "runtime/arduino-user",
    ):
        (root() / relative).mkdir(parents=True, exist_ok=True)


def apply_portable_env() -> None:
    ensure_tree()
    base = root()
    os.environ["CC_ROOT"] = str(base)
    os.environ["TEMP"] = str(base / "cache" / "temp")
    os.environ["TMP"] = str(base / "cache" / "temp")
    os.environ["HOME"] = str(base / "cache" / "home")
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONNOUSERSITE"] = "1"
    os.environ["PYTHONPYCACHEPREFIX"] = str(base / "cache" / "pyc")
    os.environ["HF_HOME"] = str(base / "cache" / "huggingface")
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(base / "cache" / "huggingface")
    os.environ["PIP_CACHE_DIR"] = str(base / "cache" / "pip")
    os.environ["NUGET_PACKAGES"] = str(base / "cache" / "nuget")
    os.environ["GRADLE_USER_HOME"] = str(base / "cache" / "gradle")
    os.environ["COMPOSER_HOME"] = str(base / "cache" / "composer")
    os.environ["DOTNET_CLI_HOME"] = str(base / "cache" / "dotnet")
    os.environ["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"
    os.environ["DOTNET_NOLOGO"] = "1"
    os.environ["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    os.environ["GIT_CONFIG_GLOBAL"] = str(base / "config" / "gitconfig")
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.environ["GCM_INTERACTIVE"] = "Never"
    os.environ["ARDUINO_DIRECTORIES_DATA"] = str(base / "runtime" / "arduino-data")
    os.environ["ARDUINO_DIRECTORIES_USER"] = str(base / "runtime" / "arduino-user")
    os.environ["ARDUINO_DIRECTORIES_DOWNLOADS"] = str(base / "cache" / "arduino-downloads")
    prefixes = [
        base / "runtime" / "llama",
        base / "runtime" / "git" / "cmd",
        base / "runtime" / "php",
        base / "runtime" / "arduino-cli",
        base / "runtime" / "dotnet",
        base / "runtime" / "glab",
        base / "runtime" / "onescript" / "bin",
        base / "runtime" / "onescript",
    ]
    current = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join(str(path) for path in prefixes) + os.pathsep + current


def safe_join(workspace: Path, relative: str) -> Path:
    rel = relative.strip().strip('"').strip("'").replace("\\", "/")
    if not rel or rel.startswith("/") or rel.split("/")[0].endswith(":"):
        raise ValueError(f"недопустимый путь: {relative}")
    path = (workspace / rel).resolve()
    base = workspace.resolve()
    if path != base and base not in path.parents:
        raise ValueError(f"путь выходит за пределы рабочего каталога: {relative}")
    return path


def assert_workspace(workspace: Path) -> Path:
    workspace = workspace.resolve()
    base = root().resolve()
    work = (base / "work").resolve()
    inside = workspace == base or base in workspace.parents
    allowed = workspace == work or work in workspace.parents
    if inside and not allowed:
        raise ValueError("Внутри папки CloudeCode рабочий каталог может быть только в work/.")
    workspace.mkdir(parents=True, exist_ok=True)
    return workspace
