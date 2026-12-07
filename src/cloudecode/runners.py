from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from cloudecode.bsl_lint import lint_text
from cloudecode.config import load_config
from cloudecode.hardware import memory_gb
from cloudecode.paths import root
from cloudecode.results import fail, ok, skip


def run_cmd(command: list[str], cwd: Path, timeout: int = 180) -> dict:
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return fail(f"таймаут {timeout} с: {' '.join(command)}", 124)
    except FileNotFoundError:
        return fail(f"команда не найдена: {command[0]}")
    text = ((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode != 0:
        return fail(text or f"код {result.returncode}", result.returncode)
    return ok(text)


def python_exe() -> str:
    bundled = root() / "runtime" / "python" / "python.exe"
    if bundled.exists():
        return str(bundled)
    return sys.executable


def php_exe() -> Path | None:
    bundled = root() / "runtime" / "php" / "php.exe"
    if bundled.exists():
        return bundled
    found = shutil.which("php")
    return Path(found) if found else None


def dotnet_exe() -> str | None:
    bundled = root() / "runtime" / "dotnet" / "dotnet.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("dotnet")


def arduino_exe() -> Path | None:
    direct = root() / "runtime" / "arduino-cli" / "arduino-cli.exe"
    if direct.exists():
        return direct
    base = root() / "runtime" / "arduino-cli"
    if base.exists():
        found = list(base.rglob("arduino-cli.exe"))
        if found:
            return found[0]
    located = shutil.which("arduino-cli")
    return Path(located) if located else None


def oscript_exe() -> Path | None:
    base = root() / "runtime" / "onescript"
    if base.exists():
        found = list(base.rglob("oscript.exe"))
        if found:
            return found[0]
    located = shutil.which("oscript")
    return Path(located) if located else None


def _source_files(workspace: Path, suffixes: set[str]) -> list[Path]:
    files = []
    for path in workspace.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".git", "bin", "obj", ".gradle", "vendor", "__pycache__"} for part in path.parts):
            continue
        if path.suffix.lower() in suffixes:
            files.append(path)
    return files


def python_check(workspace: Path) -> dict:
    exe = python_exe()
    compiled = run_cmd([exe, "-m", "compileall", "-q", str(workspace)], workspace)
    if not compiled["ok"]:
        return compiled
    names = [
        path
        for path in _source_files(workspace, {".py"})
        if path.name.startswith("test") or path.name.endswith("_test.py")
    ]
    if not names:
        compiled["text"] = (compiled["text"] + "\nТестовых файлов нет, проверена компиляция.").strip()
        return compiled
    code = (
        "import sys, unittest; "
        f"sys.path.insert(0, {str(workspace)!r}); "
        "unittest.main(module=None, argv=['unittest', 'discover', '-s', '.', '-p', 'test*.py'])"
    )
    return run_cmd([exe, "-c", code], workspace, timeout=180)


def php_check(workspace: Path) -> dict:
    files = _source_files(workspace, {".php"})
    if not files:
        return skip("PHP-файлов нет.")
    exe = php_exe()
    if exe is None:
        return skip("php.exe не найден. Код сохранён, синтаксис не проверен.")
    problems = []
    for path in files:
        result = run_cmd([str(exe), "-l", str(path)], workspace)
        if not result["ok"]:
            problems.append(result["text"])
    if problems:
        return fail("\n".join(problems))
    return ok(f"php -l: {len(files)} файлов")


def detect_tfm() -> str:
    exe = dotnet_exe()
    if not exe:
        return "net8.0"
    result = run_cmd([exe, "--version"], root(), timeout=40)
    major = result["text"].strip().split(".")[0]
    if result["ok"] and major.isdigit():
        return f"net{major}.0"
    return "net8.0"


def ensure_csharp_project(workspace: Path) -> None:
    if list(workspace.rglob("*.csproj")) or list(workspace.rglob("*.sln")):
        return
    sources = _source_files(workspace, {".cs"})
    if not sources:
        return
    tfm = detect_tfm()
    (workspace / "App.csproj").write_text(
        "\n".join(
            [
                "<Project Sdk=\"Microsoft.NET.Sdk\">",
                "  <PropertyGroup>",
                "    <OutputType>Exe</OutputType>",
                f"    <TargetFramework>{tfm}</TargetFramework>",
                "    <ImplicitUsings>enable</ImplicitUsings>",
                "    <Nullable>enable</Nullable>",
                "  </PropertyGroup>",
                "</Project>",
                "",
            ]
        ),
        encoding="utf-8",
    )


def dotnet_check(workspace: Path) -> dict:
    ensure_csharp_project(workspace)
    exe = dotnet_exe()
    if not exe:
        return skip("dotnet не найден. Код C# сохранён, сборка пропущена.")
    solutions = list(workspace.rglob("*.sln"))
    projects = list(workspace.rglob("*.csproj"))
    if not solutions and not projects:
        return skip("Нет csproj. Код C# не найден.")
    target = solutions[0] if solutions else projects[0]
    command = "test" if any("test" in path.name.casefold() for path in projects) else "build"
    return run_cmd([exe, command, str(target)], workspace, timeout=300)


def android_home() -> str:
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(key)
        if value and Path(value).exists():
            return value
    user = os.environ.get("USERPROFILE", "")
    candidate = Path(user) / "AppData" / "Local" / "Android" / "Sdk"
    if candidate.exists():
        return str(candidate)
    return ""


def android_check(workspace: Path) -> dict:
    _total, free = memory_gb()
    gradle = workspace / "gradlew.bat"
    if not gradle.exists():
        nested = list(workspace.rglob("gradlew.bat"))
        gradle = nested[0] if nested else gradle
    if not gradle.exists():
        return skip("Нет gradlew.bat. Проект Android записан, сборка не запускалась, эмулятор не открывался.")
    if free < 6:
        return skip("Свободно меньше 6 ГБ. Gradle не запускаю рядом с моделью, браузером или SolidWorks.")
    if not android_home():
        return skip("ANDROID_HOME не найден. Сборку Android Studio не запускаю.")
    return run_cmd([str(gradle), "assembleDebug", "--offline"], gradle.parent, timeout=600)


def normalize_sketch(workspace: Path) -> Path | None:
    sketches = _source_files(workspace, {".ino"})
    if not sketches:
        return None
    sketch = sketches[0]
    if sketch.parent.name == sketch.stem:
        return sketch.parent
    folder = workspace / sketch.stem
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / sketch.name
    if sketch.resolve() != target.resolve():
        shutil.move(str(sketch), str(target))
    return folder


def arduino_check(workspace: Path) -> dict:
    folder = normalize_sketch(workspace)
    if folder is None:
        return skip("Файлов .ino нет.")
    exe = arduino_exe()
    if exe is None:
        return skip("arduino-cli не найден. Скетч сохранён. GUI Arduino IDE не открывался.")
    fqbn = load_config().get("arduino", {}).get("fqbn", "arduino:avr:uno")
    _total, free = memory_gb()
    if free < 1.5:
        return skip("Слишком мало свободной памяти для компилятора AVR.")
    return run_cmd([str(exe), "compile", "--fqbn", fqbn, str(folder)], workspace, timeout=300)


def onec_check(workspace: Path) -> dict:
    files = _source_files(workspace, {".bsl", ".os"})
    if not files:
        return skip("Файлов 1С нет.")
    issues: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        issues.extend(lint_text(text, str(path.relative_to(workspace))))
    exe = oscript_exe()
    if exe:
        for path in files:
            if path.suffix.lower() != ".os":
                continue
            result = run_cmd([str(exe), "-check", str(path)], workspace, timeout=60)
            if not result["ok"]:
                issues.append(result["text"])
    if issues:
        return fail("\n".join(issues))
    extra = " OneScript тоже проверил .os." if exe else " Платформа 1С и конфигуратор не запускались."
    return ok(f"Проверено файлов BSL: {len(files)}.{extra}")


def perl_exe() -> Path | None:
    located = shutil.which("perl")
    return Path(located) if located else None


def perl_check(workspace: Path) -> dict:
    files = _source_files(workspace, {".pl", ".pm"})
    if not files:
        return skip("Файлов Perl нет.")
    exe = perl_exe()
    if exe is None:
        return skip("perl не найден в PATH. Код сохранён, синтаксис не проверен.")
    problems = []
    for path in files:
        result = run_cmd([str(exe), "-c", str(path)], workspace)
        if not result["ok"]:
            problems.append(result["text"])
    if problems:
        return fail("\n".join(problems))
    return ok(f"perl -c: {len(files)} файлов")


def check_language(language: str, workspace: Path) -> dict:
    if language == "python":
        return python_check(workspace)
    if language == "php":
        return php_check(workspace)
    if language == "perl":
        return perl_check(workspace)
    if language == "csharp":
        return dotnet_check(workspace)
    if language == "android":
        return android_check(workspace)
    if language == "arduino":
        return arduino_check(workspace)
    if language == "1c":
        return onec_check(workspace)
    return fail(f"нет проверки для языка {language}")
