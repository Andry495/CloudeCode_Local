from __future__ import annotations

import json
import os
import re
import shutil
import urllib.parse
import urllib.request
from pathlib import Path

from cloudecode.config import load_config
from cloudecode.inventory import (
    collect_local,
    default_inventory_path,
    project_file,
    summarize_host,
    summarize_log,
    summarize_table,
    write_report,
)
from cloudecode.diagram import render
from cloudecode.parser import parse_diagram
from cloudecode.paths import root, safe_join
from cloudecode.remote import github, gitlab, parse_remote
from cloudecode.results import fail, ok
from cloudecode.runners import check_language, run_cmd
from cloudecode.vcs import commit_all, current_remote, run_git


def fs_read(workspace: Path, args: dict) -> dict:
    try:
        path = safe_join(workspace, args.get("path", ""))
        if not path.is_file():
            return fail("файл не найден")
        return ok(path.read_text(encoding="utf-8", errors="replace")[:20000])
    except Exception as exc:
        return fail(str(exc))


def fs_write(workspace: Path, args: dict) -> dict:
    try:
        path = safe_join(workspace, args.get("path", ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args.get("content", ""), encoding="utf-8", newline="\n")
        return ok(f"записан {path.relative_to(workspace)}")
    except Exception as exc:
        return fail(str(exc))


def fs_list(workspace: Path, args: dict) -> dict:
    try:
        relative = args.get("path") or "."
        base = workspace.resolve() if relative in {"", "."} else safe_join(workspace, relative)
        if not base.exists():
            return fail("каталог не найден")
        lines = []
        for item in sorted(base.rglob("*")):
            rel = item.relative_to(workspace.resolve())
            if any(part in {".git", "__pycache__", "bin", "obj", "node_modules", ".gradle"} for part in rel.parts):
                continue
            lines.append(str(rel) + ("/" if item.is_dir() else ""))
            if len(lines) >= 200:
                lines.append("…")
                break
        return ok("\n".join(lines))
    except Exception as exc:
        return fail(str(exc))


def fs_search(workspace: Path, args: dict) -> dict:
    query = (args.get("query") or "").casefold()
    if not query:
        return fail("пустой запрос")
    matches = []
    for item in workspace.rglob("*"):
        if not item.is_file() or item.stat().st_size > 1_000_000:
            continue
        rel = item.relative_to(workspace)
        if any(part in {".git", "bin", "obj", "__pycache__", "node_modules"} for part in rel.parts):
            continue
        try:
            content = item.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for number, line in enumerate(content.splitlines(), 1):
            if query in line.casefold():
                matches.append(f"{rel}:{number}:{line.strip()[:180]}")
                if len(matches) >= 80:
                    return ok("\n".join(matches))
    return ok("\n".join(matches) or "ничего не найдено")


def shell_run(workspace: Path, args: dict) -> dict:
    command = args.get("command", "")
    if not command.strip():
        return fail("пустая команда")
    if len(command) > 2000:
        return fail("команда длиннее 2000 символов")
    timeout = int(args.get("timeout") or 120)
    return run_cmd(["cmd.exe", "/d", "/c", command], workspace, timeout=timeout)


def git_status(workspace: Path, _args: dict) -> dict:
    return run_git(workspace, ["status", "--short"])


def git_diff(workspace: Path, _args: dict) -> dict:
    return run_git(workspace, ["diff", "--", "."])


def git_log(workspace: Path, _args: dict) -> dict:
    return run_git(workspace, ["log", "--oneline", "-n", "20"])


def git_commit(workspace: Path, args: dict) -> dict:
    message = args.get("message") or "CloudeCode"
    return commit_all(workspace, message)


def git_remote(workspace: Path, _args: dict) -> dict:
    url = current_remote(workspace)
    return ok(url or "origin не настроен")


def _repo(workspace: Path, kind: str) -> dict | None:
    remote = parse_remote(current_remote(workspace))
    if not remote or remote["kind"] != kind:
        return None
    return remote


def github_whoami(_workspace: Path, _args: dict) -> dict:
    token = load_config()["secrets"].get("github_token", "")
    if not token:
        return fail("github_token пуст")
    result = github(token, "GET", "/user", timeout=8)
    if not result["ok"]:
        return fail(result["text"])
    return ok(str(result["data"].get("login", "")))


def github_issue(workspace: Path, args: dict) -> dict:
    remote = _repo(workspace, "github")
    if not remote:
        return fail("origin не указывает на GitHub")
    owner, repo = remote["path"].split("/", 1)
    result = github(
        load_config()["secrets"].get("github_token", ""),
        "POST",
        f"/repos/{owner}/{repo}/issues",
        {"title": args.get("title", "CloudeCode"), "body": args.get("body", "")},
    )
    return ok(result["text"][:1500]) if result["ok"] else fail(result["text"])


def github_pr(workspace: Path, args: dict) -> dict:
    remote = _repo(workspace, "github")
    if not remote:
        return fail("origin не указывает на GitHub")
    owner, repo = remote["path"].split("/", 1)
    result = github(
        load_config()["secrets"].get("github_token", ""),
        "POST",
        f"/repos/{owner}/{repo}/pulls",
        {
            "title": args.get("title", "CloudeCode"),
            "head": args.get("head", ""),
            "base": args.get("base", "main"),
            "body": args.get("body", ""),
        },
    )
    return ok(result["text"][:1500]) if result["ok"] else fail(result["text"])


def github_release(workspace: Path, args: dict) -> dict:
    remote = _repo(workspace, "github")
    if not remote:
        return fail("origin не указывает на GitHub")
    from cloudecode.remote import create_remote_release

    result = create_remote_release(
        remote,
        args.get("tag", "v0.1.0"),
        args.get("notes", ""),
        load_config()["secrets"],
    )
    return ok(result.get("text", "создан")) if result["ok"] else fail(result.get("text", ""))


def gitlab_whoami(_workspace: Path, _args: dict) -> dict:
    secrets = load_config()["secrets"]
    token = secrets.get("gitlab_token", "")
    if not token:
        return fail("gitlab_token пуст")
    result = gitlab(secrets.get("gitlab_url", "https://gitlab.com"), token, "GET", "/api/v4/user")
    if not result["ok"]:
        return fail(result["text"])
    return ok(str(result["data"].get("username", "")))


def gitlab_release(workspace: Path, args: dict) -> dict:
    remote = _repo(workspace, "gitlab")
    if not remote:
        return fail("origin не указывает на GitLab")
    from cloudecode.remote import create_remote_release

    result = create_remote_release(remote, args.get("tag", "v0.1.0"), args.get("notes", ""), load_config()["secrets"])
    return ok(result.get("text", "создан")) if result["ok"] else fail(result.get("text", ""))


def language_check(language: str):
    def inner(workspace: Path, _args: dict) -> dict:
        return check_language(language, workspace)

    return inner


def diagram_tool(workspace: Path, args: dict) -> dict:
    body = args.get("spec", "")
    wrapped = body if "```" in body else "```diagram\n" + body + "\n```"
    spec = parse_diagram(wrapped)
    if not spec:
        return fail("схема не разобрана, нужны строки title, box и arrow")
    out = workspace / "docs" / "cloudecode"
    out.mkdir(parents=True, exist_ok=True)
    render(spec, out / "diagram.svg", out / "diagram.png", out / "diagram.mmd")
    return ok(f"схема записана в {out}")


def _load_snapshot(relative: str) -> dict:
    path = project_file(relative)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8-sig"))


def analytics_table(_workspace: Path, args: dict) -> dict:
    try:
        return summarize_table(project_file(args.get("path", "")))
    except Exception as exc:
        return fail(str(exc))


def analytics_logs(_workspace: Path, args: dict) -> dict:
    try:
        return summarize_log(project_file(args.get("path", "")))
    except Exception as exc:
        return fail(str(exc))


def windows_collect(_workspace: Path, _args: dict) -> dict:
    if os.name != "nt":
        return fail("локальный сбор Windows запускается на Windows. На сервер скопируйте collectors/windows/collect.ps1")
    try:
        dest = default_inventory_path()
        snapshot = collect_local(dest)
        report = summarize_host(snapshot)
        written = write_report(report["text"], dest.stem + ".md")
        return ok(report["text"] + f"\nСнимок: {dest}\nОтчёт: {written}")
    except Exception as exc:
        return fail(str(exc))


def windows_summarize(_workspace: Path, args: dict) -> dict:
    try:
        snapshot = _load_snapshot(args.get("path", ""))
    except Exception as exc:
        return fail(str(exc))
    if not snapshot:
        return fail("снимок не найден")
    if snapshot.get("os_family") != "windows":
        return fail("это не снимок Windows")
    return summarize_host(snapshot)


def ubuntu_summarize(_workspace: Path, args: dict) -> dict:
    try:
        snapshot = _load_snapshot(args.get("path", ""))
    except Exception as exc:
        return fail(str(exc))
    if not snapshot:
        return fail("снимок не найден. На Ubuntu выполните: sh collectors/ubuntu/collect.sh data/inventory/host.json")
    if snapshot.get("os_family") != "ubuntu":
        return fail("это не снимок Ubuntu")
    return summarize_host(snapshot)


def web_search(_workspace: Path, args: dict) -> dict:
    query = " ".join(str(args.get("query", "")).split())
    if not query:
        return fail("пустой запрос")
    if len(query) > 200:
        return fail("запрос длиннее 200 символов")
    timeout = int(load_config().get("remote", {}).get("timeout_sec", 8))
    duck = _duckduckgo(query, timeout)
    if duck:
        return ok(duck)
    wiki = _wikipedia(query, timeout)
    if wiki:
        return ok(wiki)
    return fail("поиск не вернул результатов или сеть недоступна")


def _fetch_json(url: str, timeout: int):
    request = urllib.request.Request(url, headers={"User-Agent": "CloudeCode"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _duckduckgo(query: str, timeout: int) -> str:
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
    )
    try:
        payload = _fetch_json(url, timeout)
    except Exception:
        return ""
    lines = []
    abstract = str(payload.get("AbstractText") or "").strip()
    if abstract:
        lines.append(abstract[:500])
        if payload.get("AbstractURL"):
            lines.append(str(payload["AbstractURL"]))
    for topic in payload.get("RelatedTopics") or []:
        if isinstance(topic, dict) and topic.get("Text") and topic.get("FirstURL"):
            lines.append(f"{topic['Text'][:180]} — {topic['FirstURL']}")
        if len(lines) >= 8:
            break
    return "\n".join(lines)


def _wikipedia(query: str, timeout: int) -> str:
    url = "https://ru.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "opensearch", "search": query, "limit": "5", "namespace": "0", "format": "json"}
    )
    try:
        payload = _fetch_json(url, timeout)
    except Exception:
        return ""
    if not isinstance(payload, list) or len(payload) < 4:
        return ""
    lines = []
    for title, description, link in zip(payload[1], payload[2], payload[3]):
        lines.append(f"{title}: {str(description)[:180]} — {link}")
    return "\n".join(lines)


_PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,120}\Z")


def packages_install(_workspace: Path, args: dict) -> dict:
    name = str(args.get("name", "")).strip()
    if not _PACKAGE_NAME.fullmatch(name):
        return fail("имя пакета — один идентификатор без пробелов и без символов команды")
    manager = str(args.get("manager") or "auto").strip().lower()
    if manager == "auto":
        manager = "winget" if os.name == "nt" else "apt"
    if manager == "winget":
        if not shutil.which("winget"):
            return fail("winget не найден")
        command = [
            "winget",
            "install",
            "--id",
            name,
            "-e",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ]
    elif manager == "apt":
        if not shutil.which("apt-get"):
            return fail("apt-get не найден")
        command = ["apt-get", "install", "-y", name]
    elif manager == "cpan":
        perl = shutil.which("perl") or shutil.which("cpan")
        if not perl:
            return fail("perl не найден, модуль CPAN не ставлю")
        command = ["cpan", "-Ti", name] if shutil.which("cpan") else [perl, "-MCPAN", "-e", f"CPAN::Shell->install('{name}')"]
    elif manager == "pip":
        command = ["py", "-m", "pip", "install", "--user", name]
    else:
        return fail("менеджер должен быть auto, winget, apt, cpan или pip")
    return run_cmd(command, root(), timeout=300)


def check_syntax(workspace: Path, args: dict) -> dict:
    language = str(args.get("language") or "").strip().lower()
    raw = str(args.get("path") or "").strip()
    allowed = {"perl", "php", "csharp", "python", "powershell", "shell", "bsl"}
    if language not in allowed or not raw:
        return fail("language: perl, php, csharp, python, powershell, shell или bsl; path — один файл")
    path = Path(raw)
    path = path.resolve() if path.is_absolute() else (workspace / path).resolve()
    bases = {root().resolve(), workspace.resolve()}
    if not any(path == base or base in path.parents for base in bases):
        return fail("файл вне проекта")
    if not path.is_file():
        return fail("файл не найден")
    if language == "perl":
        exe = shutil.which("perl")
        return run_cmd([exe, "-c", str(path)], path.parent, timeout=30) if exe else fail("perl не найден")
    if language == "php":
        from cloudecode.runners import php_exe

        exe = php_exe()
        return run_cmd([str(exe), "-l", str(path)], path.parent, timeout=30) if exe else fail("php не найден")
    if language == "python":
        from cloudecode.runners import python_exe

        return run_cmd([str(python_exe()), "-m", "py_compile", str(path)], path.parent, timeout=30)
    if language == "csharp":
        dotnet = shutil.which("dotnet")
        if not dotnet:
            return fail("dotnet не найден")
        current = path.parent
        csproj = None
        stop = root().resolve()
        while True:
            found = sorted(current.glob("*.csproj"))
            if found:
                csproj = found[0]
                break
            if current == stop or current.parent == current:
                break
            current = current.parent
        if csproj is None:
            return fail("рядом нет .csproj, сборку не запускаю")
        return run_cmd([dotnet, "build", str(csproj), "--nologo", "-v", "q"], csproj.parent, timeout=120)
    if language == "powershell":
        exe = shutil.which("pwsh") or shutil.which("powershell")
        if not exe:
            return fail("pwsh не найден")
        note = "" if Path(exe).name.lower().startswith("pwsh") else "Использован Windows PowerShell 5, лучше pwsh 7. "
        os.environ["STACK_FILE"] = str(path)
        os.environ["POWERSHELL_TELEMETRY_OPTOUT"] = "1"
        script = (
            "$errs=$null; "
            "[void][System.Management.Automation.Language.Parser]::ParseFile("
            "$env:STACK_FILE, [ref]$null, [ref]$errs); "
            "if ($errs) { $errs | ForEach-Object { $_.ToString() }; exit 1 } else { 'syntax ok' }"
        )
        result = run_cmd([exe, "-NoProfile", "-NonInteractive", "-Command", script], path.parent, timeout=30)
        if note and result.get("text"):
            result["text"] = note + result["text"]
        return result
    if language == "shell":
        bash = shutil.which("bash")
        if shutil.which("shellcheck"):
            return run_cmd(["shellcheck", "-f", "gcc", str(path)], path.parent, timeout=30)
        if bash:
            return run_cmd([bash, "-n", str(path)], path.parent, timeout=30)
        return fail("нет shellcheck и bash")
    from cloudecode.bsl_lint import lint_text

    issues = lint_text(path.read_text(encoding="utf-8", errors="replace"), path.name)
    if issues:
        return fail("\n".join(issues[:20]))
    return ok("блоки BSL сходятся; платформа 1С этот файл не запускала")


def ubuntu_hint(_workspace: Path, _args: dict) -> dict:
    script = root() / "collectors" / "ubuntu" / "collect.sh"
    return ok(
        "На рабочей станции или сервере Ubuntu, из корня скопированной папки:\n"
        "sh collectors/ubuntu/collect.sh data/inventory/host.json\n"
        "Нужен системный python3. Готовый JSON разбирается здесь командой ubuntu.summarize.\n"
        f"Скрипт: {script}"
    )


def _entry(name: str, description: str, properties: dict, required: list[str], fn) -> dict:
    return {
        "name": name,
        "description": description,
        "schema": {"type": "object", "properties": properties, "required": required},
        "fn": fn,
    }


def _string(description: str) -> dict:
    return {"type": "string", "description": description}


TOOLS = {
    "filesystem": [
        _entry("read", "Прочитать файл в рабочем каталоге", {"path": _string("относительный путь")}, ["path"], fs_read),
        _entry("write", "Записать файл в рабочем каталоге", {"path": _string("путь"), "content": _string("содержимое")}, ["path", "content"], fs_write),
        _entry("list", "Показать файлы", {"path": _string("каталог")}, [], fs_list),
        _entry("search", "Найти текст", {"query": _string("строка")}, ["query"], fs_search),
    ],
    "git": [
        _entry("status", "git status", {}, [], git_status),
        _entry("diff", "git diff", {}, [], git_diff),
        _entry("log", "Последние коммиты", {}, [], git_log),
        _entry("commit", "Добавить все файлы и сделать локальный коммит", {"message": _string("сообщение")}, ["message"], git_commit),
        _entry("remote", "Показать origin", {}, [], git_remote),
    ],
    "github": [
        _entry("whoami", "Проверить токен GitHub", {}, [], github_whoami),
        _entry("issue", "Создать issue", {"title": _string("заголовок"), "body": _string("текст")}, ["title"], github_issue),
        _entry("pr", "Создать pull request", {"title": _string("заголовок"), "head": _string("ветка"), "base": _string("база"), "body": _string("текст")}, ["title", "head"], github_pr),
        _entry("release", "Создать релиз GitHub", {"tag": _string("тег"), "notes": _string("описание")}, ["tag"], github_release),
    ],
    "gitlab": [
        _entry("whoami", "Проверить токен GitLab", {}, [], gitlab_whoami),
        _entry("release", "Создать релиз GitLab", {"tag": _string("тег"), "notes": _string("описание")}, ["tag"], gitlab_release),
    ],
    "php": [_entry("lint", "php -l для всех PHP-файлов", {}, [], language_check("php"))],
    "python": [_entry("test", "compileall и unittest", {}, [], language_check("python"))],
    "perl": [_entry("lint", "perl -c для файлов .pl и .pm", {}, [], language_check("perl"))],
    "dotnet": [_entry("test", "dotnet build или dotnet test", {}, [], language_check("csharp"))],
    "android": [_entry("build", "Сборка Gradle, если хватает памяти и есть SDK", {}, [], language_check("android"))],
    "onec": [_entry("lint", "Проверка парности блоков BSL", {}, [], language_check("1c"))],
    "arduino": [_entry("compile", "Компиляция скетча через arduino-cli", {}, [], language_check("arduino"))],
    "diagram": [_entry("render", "Собрать SVG, PNG и Mermaid без интернета", {"spec": _string("строки title, box, arrow")}, ["spec"], diagram_tool)],
    "shell": [_entry("run", "Локальная команда в рабочем каталоге", {"command": _string("команда"), "timeout": {"type": "integer", "description": "секунды"}}, ["command"], shell_run)],
    "analytics": [
        _entry("table", "Сводка CSV, JSON или JSONL внутри папки проекта", {"path": _string("путь от корня проекта")}, ["path"], analytics_table),
        _entry("logs", "Частоты ERROR и WARN в текстовом журнале", {"path": _string("путь от корня проекта")}, ["path"], analytics_logs),
    ],
    "windows": [
        _entry("collect", "Снять локальный снимок этой Windows-машины", {}, [], windows_collect),
        _entry("summarize", "Разобрать снимок Windows cloudecode.host.v1", {"path": _string("путь к JSON от корня проекта")}, ["path"], windows_summarize),
    ],
    "ubuntu": [
        _entry("summarize", "Разобрать снимок Ubuntu cloudecode.host.v1", {"path": _string("путь к JSON от корня проекта")}, ["path"], ubuntu_summarize),
        _entry("collect", "Как снять снимок на рабочей станции или сервере Ubuntu", {}, [], ubuntu_hint),
    ],
    "web": [
        _entry("search", "Найти короткую справку в интернете", {"query": _string("поисковый запрос")}, ["query"], web_search),
    ],
    "packages": [
        _entry(
            "install",
            "Поставить один пакет: winget, apt, cpan или pip",
            {"name": _string("идентификатор пакета"), "manager": _string("auto, winget, apt, cpan или pip")},
            ["name"],
            packages_install,
        ),
    ],
    "stack": [
        _entry(
            "check_syntax",
            "Проверить синтаксис одного файла: perl, php, csharp, python, powershell, shell или bsl",
            {"language": _string("perl, php, csharp, python, powershell, shell или bsl"), "path": _string("один файл")},
            ["language", "path"],
            check_syntax,
        ),
    ],
}


def find_tool(server: str, name: str) -> dict:
    for tool in TOOLS.get(server, []):
        if tool["name"] == name:
            return tool
    raise KeyError(name)


def call_tool(server: str, name: str, workspace: Path, args: dict | None = None) -> dict:
    tool = find_tool(server, name)
    return tool["fn"](workspace, args or {})
