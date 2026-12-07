# -*- coding: utf-8 -*-
"""Download portable runtimes and the local model into this project folder."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = ROOT / "cache" / "downloads"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CloudeCode/1.0"


def log(message: str) -> None:
    print(message, flush=True)


def curl(url: str, dest: Path | None = None, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    cmd = [
        "curl.exe",
        "-L",
        "--fail",
        "--ssl-no-revoke",
        "--connect-timeout",
        "30",
        "--retry",
        "3",
        "--retry-delay",
        "2",
        "-A",
        UA,
    ]
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and dest.stat().st_size > 0:
            cmd.extend(["-C", "-"])
        cmd.extend(["-o", str(dest)])
    else:
        cmd.append("-fsSL")
    cmd.append(url)
    return subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=None if dest is not None else subprocess.PIPE,
        stderr=subprocess.STDOUT if dest is None else None,
        timeout=timeout,
        check=False,
    )


def fetch_text(url: str) -> str:
    result = curl(url, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"не удалось скачать {url}: {result.stdout}")
    return result.stdout or ""


def download(url: str, dest: Path, timeout: int = 3600) -> None:
    if dest.exists() and dest.stat().st_size > 1_000_000 and zipfile.is_zipfile(dest):
        log(f"уже есть {dest.name}")
        return
    log(f"скачиваю {dest.name}")
    result = curl(url, dest, timeout=timeout)
    if result.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
        raise RuntimeError(f"ошибка загрузки {url}")


def extract_zip(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(dest)


def find_php_url() -> str | None:
    try:
        raw = fetch_text("https://windows.php.net/downloads/releases/releases.json")
        data = json.loads(raw)
    except Exception as exc:
        log(f"список PHP недоступен: {exc}")
        return None
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str) and "nts-" in node and node.endswith("x64.zip") and "Win32" in node:
            found.append(node)

    walk(data)
    if not found:
        return None
    def version_key(path: str) -> tuple[int, int, int]:
        match = re.search(r"php-(\d+)\.(\d+)\.(\d+)", path)
        if not match:
            return (0, 0, 0)
        return tuple(int(part) for part in match.groups())

    found.sort(key=version_key)
    path = found[-1]
    if path.startswith("http"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return "https://windows.php.net" + path


def find_named_asset(api_url: str, predicate) -> str | None:
    try:
        data = json.loads(fetch_text(api_url))
    except Exception as exc:
        log(f"релиз недоступен {api_url}: {exc}")
        return None
    assets = data.get("assets") or []
    for asset in assets:
        name = asset.get("name") or ""
        if predicate(name):
            return asset.get("browser_download_url")
    return None


def find_glab_url() -> str | None:
    try:
        data = json.loads(
            fetch_text("https://gitlab.com/api/v4/projects/gitlab-org%2Fcli/releases?per_page=1")
        )
    except Exception as exc:
        log(f"GitLab CLI недоступен: {exc}")
        return None
    if not data:
        return None
    for link in (data[0].get("assets") or {}).get("links") or []:
        url = link.get("direct_asset_url") or link.get("url") or ""
        name = (link.get("name") or "") + url
        lowered = name.lower()
        if "windows" in lowered and ("amd64" in lowered or "x86_64" in lowered) and lowered.endswith(".zip"):
            return url
    return None


def find_dotnet_url() -> str | None:
    for channel in ("8.0", "9.0", "10.0"):
        try:
            version = fetch_text(
                f"https://builds.dotnet.microsoft.com/dotnet/Sdk/{channel}/productVersion.txt"
            ).strip()
        except Exception:
            continue
        if version:
            return (
                "https://builds.dotnet.microsoft.com/dotnet/Sdk/"
                f"{version}/dotnet-sdk-{version}-win-x64.zip"
            )
    return None


def patch_python() -> None:
    py_dir = ROOT / "runtime" / "python"
    pth_files = list(py_dir.glob("python*._pth"))
    if not pth_files:
        raise RuntimeError("в портативном Python нет ._pth")
    pth = pth_files[0]
    zip_name = next((line for line in pth.read_text(encoding="utf-8").splitlines() if line.endswith(".zip")), "python312.zip")
    pth.write_text(
        f"{zip_name}\n.\n..\\..\\src\nimport site\n",
        encoding="utf-8",
    )
    (py_dir / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)


def patch_php() -> None:
    php = ROOT / "runtime" / "php"
    if not (php / "php.exe").exists():
        return
    (php / "php.ini").write_text(
        "\n".join(
            [
                "[PHP]",
                "engine = On",
                "short_open_tag = Off",
                "expose_php = Off",
                "memory_limit = 256M",
                'extension_dir = "ext"',
                "date.timezone = Europe/Moscow",
                "implicit_flush = On",
                "",
            ]
        ),
        encoding="utf-8",
    )


def optional_download(name: str, url: str | None, dest: Path) -> bool:
    if not url:
        log(f"пропуск {name}: адрес не найден")
        return False
    try:
        download(url, dest)
        return True
    except Exception as exc:
        log(f"пропуск {name}: {exc}")
        if dest.exists() and dest.stat().st_size < 100_000:
            dest.unlink(missing_ok=True)
        return False


def install_one(entry: dict) -> bool:
    dest = ROOT / "models" / entry["file"]
    expected = int(entry["bytes"])
    if dest.is_file() and dest.stat().st_size == expected:
        with dest.open("rb") as handle:
            if handle.read(4) == b"GGUF":
                log(f"{entry['id']} уже на месте")
                return True
    if dest.exists() and dest.stat().st_size != expected:
        with dest.open("rb") as handle:
            magic = handle.read(4)
        if magic != b"GGUF":
            dest.unlink(missing_ok=True)
    sys.path.insert(0, str(ROOT / "src"))
    from cloudecode.model_select import model_urls

    urls = model_urls(entry)
    if not urls:
        log(
            f"{entry['id']}: файла нет, прямых адресов в models\\model.json нет. "
            f"Скопируйте {entry['file']} из параллельного проекта Сloud_Code\\models в models\\."
        )
        return False
    for url in urls:
        try:
            download(url, dest, timeout=12 * 3600)
            with dest.open("rb") as handle:
                magic = handle.read(4)
            if magic == b"GGUF" and dest.stat().st_size == expected:
                return True
            log(f"{entry['id']} не сошлась по размеру ({dest.stat().st_size} байт)")
            if dest.stat().st_size > expected or magic != b"GGUF":
                dest.unlink(missing_ok=True)
                continue
            log(f"{entry['id']}: частичный файл сохранён, повтор продолжит загрузку")
            return False
        except Exception as exc:
            log(f"{entry['id']} не скачалась: {exc}")
            if dest.exists():
                size = dest.stat().st_size
                with dest.open("rb") as handle:
                    magic = handle.read(4)
                if magic == b"GGUF" and size < expected:
                    log(f"{entry['id']}: частичный файл сохранён")
                    return False
                dest.unlink(missing_ok=True)
            continue
    return False


def install_model() -> bool:
    sys.path.insert(0, str(ROOT / "src"))
    from cloudecode.model_select import choose_model, load_catalog

    ok = True
    for entry in load_catalog():
        if not install_one(entry):
            ok = False
    log(choose_model().reason)
    return ok


def install_avr_core() -> None:
    exe = ROOT / "runtime" / "arduino-cli" / "arduino-cli.exe"
    if not exe.exists():
        return
    env = dict(**{k: v for k, v in __import__("os").environ.items()})
    env["ARDUINO_DIRECTORIES_DATA"] = str(ROOT / "runtime" / "arduino-data")
    env["ARDUINO_DIRECTORIES_USER"] = str(ROOT / "runtime" / "arduino-user")
    env["ARDUINO_DIRECTORIES_DOWNLOADS"] = str(ROOT / "cache" / "arduino-downloads")
    for args in (
        ["core", "update-index"],
        ["core", "install", "arduino:avr"],
    ):
        log("arduino-cli " + " ".join(args))
        result = subprocess.run(
            [str(exe), *args],
            cwd=str(ROOT),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            check=False,
        )
        if result.returncode != 0:
            log("ядро Arduino AVR не установлено. Позже можно повторить эту команду без удаления проекта.")
            return


def write_manifest(ok_model: bool) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from cloudecode.model_select import choose_model

    choice = choose_model()
    manifest = {
        "model": {
            "file": f"models/{choice.entry['file']}",
            "id": choice.entry["id"],
            "present": ok_model and choice.present,
            "source": choice.entry["source"],
            "quant": choice.entry["quant"],
            "restrictions": "abliterated",
            "reason": choice.reason,
        },
        "catalog": "models/model.json",
        "archive": "../models-qwen2.5-coder (вне проекта)",
        "llama_cpp": "b12431 win-cpu-x64",
        "python": "3.12.10 embed-amd64",
    }
    (ROOT / "models" / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for relative in (
        "cache/downloads",
        "cache/logs",
        "cache/temp",
        "cache/home",
        "cache/huggingface",
        "cache/nuget",
        "cache/gradle",
        "cache/composer",
        "cache/arduino-downloads",
        "cache/run",
        "data/sessions",
        "data/memory",
        "data/outbox",
        "models",
        "runtime",
        "work",
    ):
        (ROOT / relative).mkdir(parents=True, exist_ok=True)

    model_box: dict[str, bool] = {}

    def _model() -> None:
        model_box["ok"] = install_model()

    model_thread = threading.Thread(target=_model, daemon=True)
    model_thread.start()

    required = {
        "python": False,
        "llama": False,
    }
    python_zip = DOWNLOADS / "python-3.12.10-embed-amd64.zip"
    llama_zip = DOWNLOADS / "llama-b12431-bin-win-cpu-x64.zip"
    try:
        download(
            "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
            python_zip,
        )
        required["python"] = True
    except Exception as exc:
        log(f"Python не скачан: {exc}")
    try:
        download(
            "https://github.com/ggml-org/llama.cpp/releases/download/b12431/llama-b12431-bin-win-cpu-x64.zip",
            llama_zip,
        )
        required["llama"] = True
    except Exception as exc:
        log(f"llama.cpp не скачан: {exc}")

    php_zip = DOWNLOADS / "php-nts-x64.zip"
    git_zip = DOWNLOADS / "MinGit-2.56.1-64-bit.zip"
    arduino_zip = DOWNLOADS / "arduino-cli-1.6.0-win64.zip"
    dotnet_zip = DOWNLOADS / "dotnet-sdk-win-x64.zip"
    onescript_zip = DOWNLOADS / "onescript.zip"
    glab_zip = DOWNLOADS / "glab.zip"

    optional = {
        "php": optional_download("PHP", find_php_url(), php_zip),
        "git": optional_download(
            "MinGit",
            "https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.1/MinGit-2.56.1-64-bit.zip",
            git_zip,
        ),
        "arduino": optional_download(
            "Arduino CLI",
            "https://github.com/arduino/arduino-cli/releases/download/v1.6.0/arduino-cli_1.6.0_Windows_64bit.zip",
            arduino_zip,
        ),
        "dotnet": optional_download(".NET SDK", find_dotnet_url(), dotnet_zip),
        "onescript": optional_download(
            "OneScript",
            find_named_asset(
                "https://api.github.com/repos/EvilBeaver/OneScript/releases/latest",
                lambda name: name.lower().endswith(".zip") and "win" in name.lower() and "x64" in name.lower(),
            ),
            onescript_zip,
        ),
        "glab": optional_download("GitLab CLI", find_glab_url(), glab_zip),
    }

    if required["python"]:
        extract_zip(python_zip, ROOT / "runtime" / "python")
        patch_python()
    if required["llama"]:
        extract_zip(llama_zip, ROOT / "runtime" / "llama")
    if optional["php"] and zipfile.is_zipfile(php_zip):
        extract_zip(php_zip, ROOT / "runtime" / "php")
        patch_php()
    if optional["git"] and zipfile.is_zipfile(git_zip):
        extract_zip(git_zip, ROOT / "runtime" / "git")
    if optional["arduino"] and zipfile.is_zipfile(arduino_zip):
        extract_zip(arduino_zip, ROOT / "runtime" / "arduino-cli")
    if optional["dotnet"] and zipfile.is_zipfile(dotnet_zip):
        extract_zip(dotnet_zip, ROOT / "runtime" / "dotnet")
    if optional["onescript"] and zipfile.is_zipfile(onescript_zip):
        extract_zip(onescript_zip, ROOT / "runtime" / "onescript")
    if optional["glab"] and zipfile.is_zipfile(glab_zip):
        glab_dir = ROOT / "runtime" / "glab"
        extract_zip(glab_zip, glab_dir)
        nested = list(glab_dir.rglob("glab.exe"))
        if nested and nested[0].parent != glab_dir:
            for item in nested[0].parent.iterdir():
                target = glab_dir / item.name
                if target.exists():
                    continue
                shutil.move(str(item), str(target))

    model_thread.join()
    ok_model = bool(model_box.get("ok"))
    write_manifest(ok_model)
    if optional["arduino"]:
        install_avr_core()

    if not (required["python"] and required["llama"] and ok_model):
        log("Обязательные части не собраны: Python, llama.cpp и модель должны лежать в папке проекта.")
        return 2
    log("Портативные компоненты на месте.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
