"""Search Claude skills on GitHub and install them into this portable folder."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "claude-home" / "skills"
MCP_PRESETS = ROOT / "claude-home" / "mcp-configs" / "mcp-servers.json"
MCP_LIVE = ROOT / ".mcp.json"
MCP_DIR = ROOT / "runtime" / "mcp"
NPM = ROOT / "runtime" / "node" / "npm.cmd"
HOOKS = ROOT / ".claude"
SETTINGS = ROOT / "claude-home" / "settings.json"
HOOK_EVENTS = {"bash", "file", "stop", "prompt", "all"}
HOOK_ACTIONS = {"warn", "block"}
CATALOGS = (
    ("anthropics", "skills", "skills"),
    ("ComposioHQ", "awesome-claude-skills", ""),
    ("affaan-m", "ECC", "skills"),
)
ALLOWED = {".md", ".txt", ".json", ".yml", ".yaml", ".py", ".js", ".ts", ".sh", ".toml"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", "__pycache__"}
MAX_FILES = 40
MAX_FILE = 512 * 1024
USER_AGENT = "cloudcode-skill-catalog"


def request(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8"))


def safe_name(value: str) -> str:
    name = value.strip().lower().replace("_", "-")
    name = re.sub(r"[^a-z0-9-]+", "-", name).strip("-")
    if not name or name in {".", ".."} or ".." in name:
        raise SystemExit("Имя скила пустое или небезопасное.")
    return name[:80]


def skill_name_from_text(text: str, fallback: str) -> str:
    match = re.search(r"(?m)^name:\s*[\"']?([A-Za-z0-9_.:/-]+)", text)
    return safe_name(match.group(1) if match else fallback)


def github_part(value: str) -> str:
    if value in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        raise SystemExit(f"Небезопасное имя GitHub: {value}")
    return value


def parse_spec(spec: str) -> tuple[str, str, str]:
    text = spec.strip().rstrip("/")
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?(?:/tree/[^/]+/(.*))?$", text)
    if match:
        owner, repo, path = match.group(1), match.group(2), (match.group(3) or "").strip("/")
    else:
        parts = [part for part in text.split("/") if part]
        if len(parts) < 2:
            raise SystemExit("Нужен адрес вида owner/repo или owner/repo/папка-скила.")
        owner, repo, path = parts[0], parts[1], "/".join(parts[2:])
    folder = "/".join(github_part(part) for part in path.split("/") if part)
    return github_part(owner), github_part(repo), folder


def local_skills() -> list[tuple[str, str]]:
    found = []
    if not SKILLS.is_dir():
        return found
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        desc = ""
        match = re.search(r"(?m)^description:\s*[\"']?(.+?)[\"']?\s*$", text)
        if match:
            desc = match.group(1).strip()
        found.append((path.parent.name, desc))
    return found


def list_dir(owner: str, repo: str, path: str) -> list[dict]:
    suffix = f"/{path}" if path else ""
    url = f"https://api.github.com/repos/{owner}/{repo}/contents{suffix}"
    data = request(url)
    if isinstance(data, dict):
        return [data]
    return data


def search(query: str) -> int:
    needle = query.lower()
    print("Уже стоят:")
    hits = 0
    for name, desc in local_skills():
        if needle in name.lower() or needle in desc.lower():
            print(f"  {name}  {desc[:140]}")
            hits += 1
    if hits == 0:
        print("  нет совпадений")

    print("В интернете:")
    remote = 0
    for owner, repo, path in CATALOGS:
        try:
            entries = list_dir(owner, repo, path)
        except urllib.error.HTTPError as exc:
            print(f"  {owner}/{repo}: каталог недоступен ({exc.code})")
            continue
        except urllib.error.URLError as exc:
            print(f"  {owner}/{repo}: нет сети ({exc.reason})")
            continue
        for entry in entries:
            if entry.get("type") != "dir":
                continue
            name = entry.get("name", "")
            if name.startswith(".") or name in SKIP_DIRS:
                continue
            if needle in name.lower():
                folder = f"{path}/{name}".strip("/")
                print(f"  {owner}/{repo}/{folder}")
                remote += 1
    quoted = urllib.parse.quote(query + " claude skill SKILL.md")
    try:
        data = request(f"https://api.github.com/search/repositories?q={quoted}&per_page=8")
        for item in data.get("items", []):
            print(f"  {item['full_name']}  {(item.get('description') or '')[:120]}")
            remote += 1
    except urllib.error.HTTPError as exc:
        print(f"  поиск GitHub недоступен ({exc.code})")
    except urllib.error.URLError as exc:
        print(f"  поиск GitHub: нет сети ({exc.reason})")
    if remote == 0:
        print("  ничего не найдено")
    return 0


def download_tree(owner: str, repo: str, path: str, dest: Path, files: list[Path]) -> None:
    try:
        entries = list_dir(owner, repo, path)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"GitHub не отдал {owner}/{repo}/{path}: {exc.code}") from exc
    for entry in entries:
        name = entry.get("name", "")
        if name in SKIP_DIRS or name.startswith("."):
            continue
        kind = entry.get("type")
        if kind == "dir":
            download_tree(owner, repo, entry.get("path", ""), dest / name, files)
            continue
        if kind != "file":
            continue
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED:
            print(f"  пропущен {name}")
            continue
        if entry.get("size", 0) > MAX_FILE:
            raise SystemExit(f"Файл {name} больше 512 КБ, скил не ставлю.")
        if len(files) >= MAX_FILES:
            raise SystemExit("В скиле больше 40 файлов, ставлю только небольшие скилы.")
        url = entry.get("download_url")
        if not url:
            continue
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as res:
            payload = res.read(MAX_FILE + 1)
        if len(payload) > MAX_FILE:
            raise SystemExit(f"Файл {name} больше 512 КБ, скил не ставлю.")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        files.append(target)


def install(spec: str, force: bool) -> int:
    owner, repo, path = parse_spec(spec)
    if not path:
        try:
            root_skill = list_dir(owner, repo, "SKILL.md")
        except urllib.error.HTTPError:
            root_skill = []
        if not any(item.get("name") == "SKILL.md" for item in root_skill):
            raise SystemExit("В корне репозитория нет SKILL.md. Укажи папку скила: owner/repo/имя.")
    probe = path or "SKILL.md"
    entries = list_dir(owner, repo, probe if path else "")
    skill_file = None
    if path:
        for entry in entries:
            if entry.get("name") == "SKILL.md" and entry.get("download_url"):
                skill_file = entry
                break
        if skill_file is None:
            raise SystemExit(f"В {owner}/{repo}/{path} нет SKILL.md.")
        req = urllib.request.Request(skill_file["download_url"], headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as res:
            preview = res.read(MAX_FILE).decode("utf-8", errors="replace")
        folder = skill_name_from_text(preview, Path(path).name)
    else:
        folder = safe_name(repo)
    dest = (SKILLS / folder).resolve()
    if SKILLS.resolve() not in dest.parents:
        raise SystemExit("Путь установки вышел за claude-home/skills.")
    if dest.exists() and not force:
        raise SystemExit(f"Скил {folder} уже стоит. Повторная установка: install --force {spec}")
    dest.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    download_tree(owner, repo, path, dest, files)
    if not (dest / "SKILL.md").is_file():
        raise SystemExit("SKILL.md не скачался, папка не готова.")
    print(f"Поставлен скил {folder}")
    print(dest)
    for item in files:
        print(f"  {item.relative_to(dest)}")
    return 0


def cmd_list() -> int:
    rows = local_skills()
    print(f"{len(rows)} скилов в {SKILLS}")
    for name, desc in rows:
        print(f"{name}\t{desc[:160]}")
    return 0


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def package_name(spec: str) -> str:
    if spec.startswith("@"):
        scope, rest = spec[1:].split("/", 1)
        return "@" + scope + "/" + rest.split("@", 1)[0]
    return spec.split("@", 1)[0]


def preset_package(config: dict) -> str | None:
    if config.get("command") not in {"npx", "npm"}:
        return None
    for arg in config.get("args") or []:
        if arg in {"-y", "--yes"} or str(arg).startswith("-"):
            continue
        return package_name(str(arg))
    return None


def preset_extra_args(config: dict) -> list[str]:
    extra = []
    seen_package = False
    for arg in config.get("args") or []:
        if arg in {"-y", "--yes"}:
            continue
        if not seen_package and not str(arg).startswith("-"):
            seen_package = True
            continue
        extra.append(str(arg))
    if any("YOUR_" in arg or arg.endswith("_HERE") for arg in extra):
        raise SystemExit("В аргументах сервера есть заглушка. Включать его вслепую не буду.")
    return extra


def missing_secrets(config: dict) -> list[str]:
    missing = []
    for key, value in (config.get("env") or {}).items():
        text = str(value)
        if "YOUR_" in text or text.endswith("_HERE") or "REPLACE" in text:
            missing.append(key)
    return missing


def parse_env(args: list[str]) -> dict[str, str]:
    found = {}
    index = 0
    while index < len(args):
        if args[index] != "--env":
            index += 1
            continue
        if index + 1 >= len(args) or "=" not in args[index + 1]:
            raise SystemExit("Формат ключа: --env ИМЯ=значение")
        key, value = args[index + 1].split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or not value:
            raise SystemExit(f"Небезопасное имя ключа: {key}")
        found[key] = value
        index += 2
    return found


def mcp_rows() -> tuple[dict, dict]:
    live = read_json(MCP_LIVE).get("mcpServers", {}) if MCP_LIVE.is_file() else {}
    presets = read_json(MCP_PRESETS).get("mcpServers", {}) if MCP_PRESETS.is_file() else {}
    return live, presets


def cmd_mcp_list() -> int:
    live, presets = mcp_rows()
    print(f"Включены ({len(live)}), поднимаются вместе с Клодом:")
    for name, config in live.items():
        print(f"  {name}  {config.get('description', '')[:140]}")
    print(f"Можно включить из каталога ({len(presets)}):")
    for name, config in presets.items():
        mark = "включён" if name in live else "выключен"
        secret = ", ".join(missing_secrets(config))
        extra = f", нужен {secret}" if secret else ""
        print(f"  {name} [{mark}{extra}]  {config.get('description', '')[:120]}")
    return 0


def cmd_mcp_search(query: str) -> int:
    needle = query.lower()
    live, presets = mcp_rows()
    print("Уже включены:")
    hits = 0
    for name, config in live.items():
        text = name + " " + str(config.get("description", ""))
        if needle in text.lower():
            print(f"  {name}  {config.get('description', '')[:140]}")
            hits += 1
    if hits == 0:
        print("  нет")
    print("В каталоге:")
    remote = 0
    for name, config in presets.items():
        text = name + " " + str(config.get("description", ""))
        if needle not in text.lower():
            continue
        state = "уже включён" if name in live else "можно включить"
        secret = ", ".join(missing_secrets(config))
        extra = f", спросить ключ {secret}" if secret else ""
        print(f"  {name}  {state}{extra}")
        remote += 1
    if remote == 0:
        print("  нет")
    return 0


def cmd_mcp_enable(name: str, env: dict[str, str]) -> int:
    live_doc = read_json(MCP_LIVE) if MCP_LIVE.is_file() else {"mcpServers": {}}
    live = live_doc.setdefault("mcpServers", {})
    if name in live:
        print(f"MCP {name} уже включён. Его инструменты есть в новом окне Клода.")
        return 0
    presets = read_json(MCP_PRESETS).get("mcpServers", {}) if MCP_PRESETS.is_file() else {}
    config = presets.get(name)
    if config is None:
        raise SystemExit(f"В каталоге нет MCP {name}. Сначала mcp search.")
    package = preset_package(config)
    if not package:
        raise SystemExit(f"{name} не ставится пакетом. Его команда: {config.get('command')}")
    still = [key for key in missing_secrets(config) if key not in env]
    if still:
        raise SystemExit("Спроси ключ и повтори с " + " ".join(f"--env {key}=ЗНАЧЕНИЕ" for key in still))
    extra = preset_extra_args(config)
    if not NPM.is_file():
        raise SystemExit(f"Нет переносного npm: {NPM}")
    print(f"Ставлю пакет {package} в runtime\\mcp")
    subprocess.run(["cmd", "/c", str(NPM), "install", package], cwd=str(MCP_DIR), check=True)
    slug = safe_name(package.split("/")[-1])
    launcher = ROOT / "bin" / f"mcp-{slug}.cmd"
    launcher.write_text(
        "@echo off\n"
        'set "ROOT=%~dp0.."\n'
        f'"%ROOT%\\runtime\\node\\node.exe" "%ROOT%\\bin\\run-mcp.js" "{package}" %*\n',
        encoding="ascii",
    )
    entry = {
        "command": str(launcher).replace("\\", "/"),
        "description": config.get("description", name),
    }
    if extra:
        entry["args"] = extra
    if env:
        entry["env"] = env
    live[name] = entry
    MCP_LIVE.write_text(json.dumps(live_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"MCP {name} записан в .mcp.json")
    print("Инструменты появятся после следующего запуска Start-CloudCode.bat.")
    return 0


def installed_hooks() -> list[str]:
    if not SETTINGS.is_file():
        return []
    text = SETTINGS.read_text(encoding="utf-8", errors="replace")
    return sorted(set(re.findall(r"scripts/hooks/([a-z0-9-]+\.js)", text)))


def cmd_hook_list() -> int:
    print("Хуки ECC уже стоят и срабатывают сами:")
    for name in installed_hooks():
        print(f"  {name}")
    print("Правила под задачу:")
    rules = sorted(HOOKS.glob("hookify.*.local.md")) if HOOKS.is_dir() else []
    if not rules:
        print("  нет")
    for path in rules:
        print(f"  {path.name}")
    return 0


def write_hook_rule(directory: Path, name: str, event: str, action: str, pattern: str, message: str) -> Path:
    slug = safe_name(name)
    if event not in HOOK_EVENTS:
        raise SystemExit("Событие: bash, file, stop, prompt или all.")
    if action not in HOOK_ACTIONS:
        raise SystemExit("Действие: warn или block.")
    if not pattern or len(pattern) > 512:
        raise SystemExit("Шаблон пустой или длиннее 512 символов.")
    if not message.strip():
        raise SystemExit("Нужен текст, который хук покажет Клоду.")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"hookify.{slug}.local.md"
    body = (
        "---\n"
        f"name: {slug}\n"
        "enabled: true\n"
        f"event: {event}\n"
        f"action: {action}\n"
        f"pattern: {json.dumps(pattern, ensure_ascii=False)}\n"
        "---\n\n"
        f"{message.strip()}\n"
    )
    if len(body.encode("utf-8")) > 64 * 1024:
        raise SystemExit("Правило больше 64 КБ.")
    target.write_text(body, encoding="utf-8")
    return target


def cmd_hook_add(args: list[str]) -> int:
    if not args:
        raise SystemExit("Нужно имя правила.")
    name = args[0]
    values = {}
    index = 1
    while index < len(args):
        flag = args[index]
        if flag not in {"--event", "--action", "--pattern", "--message"} or index + 1 >= len(args):
            raise SystemExit("Формат: hook add имя --event file --action warn --pattern шаблон --message текст")
        values[flag[2:]] = args[index + 1]
        index += 2
    for key in ("event", "action", "pattern", "message"):
        if key not in values:
            raise SystemExit(f"Не хватает --{key}")
    target = write_hook_rule(HOOKS, name, values["event"], values["action"], values["pattern"], values["message"])
    print(f"Правило записано: {target}")
    print("Уже стоящий хук подхватит его на следующем действии. Перезапуск Клода не нужен.")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in {"-h", "--help"}:
        print("catalog.py list")
        print("catalog.py search <слова>")
        print("catalog.py install <owner/repo/папка>")
        print("catalog.py mcp list")
        print("catalog.py mcp search <слова>")
        print("catalog.py mcp enable <имя> [--env КЛЮЧ=значение]")
        print("catalog.py hook list")
        print("catalog.py hook add <имя> --event file --action warn --pattern шаблон --message текст")
        return 0
    if argv[1] == "list":
        return cmd_list()
    if argv[1] == "search":
        if len(argv) < 3:
            raise SystemExit("Нужны слова для поиска.")
        return search(" ".join(argv[2:]))
    if argv[1] == "install":
        force = "--force" in argv[2:]
        specs = [arg for arg in argv[2:] if arg != "--force"]
        if len(specs) != 1:
            raise SystemExit("Нужен один адрес скила.")
        return install(specs[0], force)
    if argv[1] == "mcp":
        if len(argv) < 3:
            raise SystemExit("Команда mcp: list, search или enable.")
        if argv[2] == "list":
            return cmd_mcp_list()
        if argv[2] == "search":
            if len(argv) < 4:
                raise SystemExit("Нужны слова для поиска MCP.")
            return cmd_mcp_search(" ".join(argv[3:]))
        if argv[2] == "enable":
            if len(argv) < 4:
                raise SystemExit("Нужно имя MCP.")
            return cmd_mcp_enable(argv[3], parse_env(argv[4:]))
        raise SystemExit("Команда mcp: list, search или enable.")
    if argv[1] == "hook":
        if len(argv) < 3:
            raise SystemExit("Команда hook: list или add.")
        if argv[2] == "list":
            return cmd_hook_list()
        if argv[2] == "add":
            return cmd_hook_add(argv[3:])
        raise SystemExit("Команда hook: list или add.")
    raise SystemExit("Команда: list, search, install, mcp или hook.")


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"GitHub ответил {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"Нет сети: {exc.reason}") from exc
