from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cloudecode import __version__
from cloudecode.config import load_config
from cloudecode.hardware import can_load_model, inference_profile, memory_gb
from cloudecode.inventory import (
    collect_local,
    default_inventory_path,
    project_file,
    summarize_host,
    summarize_log,
    summarize_table,
    write_report,
)
from cloudecode.llm import chat
from cloudecode.connect import activate, load_connection, normalize_target, prompt_target
from cloudecode.model_select import choose_model, startup_report
from cloudecode.mcp_server import main as mcp_main
from cloudecode.parser import parse_diagram
from cloudecode.paths import apply_portable_env, assert_workspace, root
from cloudecode.pipeline import Engine, demo_reply
from cloudecode.prompts import SYSTEM
from cloudecode.publish import latest_outbox, publish_release
from cloudecode.router import detect_language
from cloudecode.runners import (
    android_home,
    arduino_exe,
    check_language,
    dotnet_exe,
    oscript_exe,
    php_exe,
    python_exe,
)
from cloudecode.server import find_server, healthy, start_server, stop_server
from cloudecode.gateway import healthy as gateway_healthy
from cloudecode.diagram import render
from cloudecode.tools import TOOLS, call_tool
from cloudecode.vcs import git_exe


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _slug(text: str) -> str:
    chars = []
    for char in text.casefold()[:40]:
        chars.append(char if char.isalnum() else "-")
    name = "".join(chars).strip("-")
    while "--" in name:
        name = name.replace("--", "-")
    return name[:24] or "task"


def _read_task(value: str) -> str:
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8")
    return value


def _heavy() -> list[str]:
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except Exception:
        return []
    text = result.stdout.casefold()
    names = {
        "sldworks.exe": "SolidWorks",
        "photoshop.exe": "Photoshop",
        "illustrator.exe": "Illustrator",
        "coreldrw.exe": "CorelDRAW",
        "gimp.exe": "GIMP",
        "inkscape.exe": "Inkscape",
        "androidstudio64.exe": "Android Studio",
        "devenv.exe": "Visual Studio",
    }
    return [label for key, label in names.items() if key in text]


def cmd_doctor() -> int:
    cfg = load_config()
    total, free = memory_gb()
    profile = inference_profile(cfg)
    choice = choose_model()
    model = choice.path
    magic = ""
    if model.exists():
        with model.open("rb") as handle:
            magic = handle.read(4).decode("ascii", "replace")
    secrets = cfg["secrets"]
    rows = [
        f"CloudeCode {__version__}",
        f"Корень: {root()}",
        f"Процессор: {platform_processor()}",
        f"ОЗУ: всего {total:.1f} ГБ, свободно {free:.1f} ГБ",
        f"Профиль модели: контекст {profile.context}, потоки {profile.threads}. {profile.note}",
        *startup_report(),
        f"Файл: {model} ({'GGUF' if magic == 'GGUF' else 'нет файла'})",
        f"llama-server: {find_server(choice.device == 'gpu') or 'не найден'}",
        f"Модель сейчас: {'отвечает' if healthy() else 'остановлена'} ({load_connection().get('upstream', '')})",
        f"Шлюз: {'отвечает' if gateway_healthy() else 'остановлен'} {load_connection()['base_url']}",
        f"Подключение: {load_connection()['target']} → {load_connection().get('upstream', '')}",
        f"Python: {python_exe()}",
        f"PHP: {php_exe() or 'не найден'}",
        f"git: {git_exe() or 'не найден'}",
        f"dotnet: {dotnet_exe() or 'не найден'}",
        f"Java: {shutil.which('java') or 'не найдена'}",
        f"Arduino CLI: {arduino_exe() or 'не найден'}",
        f"OneScript: {oscript_exe() or 'не найден'}",
        f"Android SDK: {android_home() or 'не найден'}",
        f"GitHub-токен: {'задан' if secrets.get('github_token') else 'пуст'}",
        f"GitLab-токен: {'задан' if secrets.get('gitlab_token') else 'пуст'}",
        "Кэш, сессии и модель лежат в этой папке. Интернет для чата и генерации кода не нужен.",
        "Рядом могут быть открыты браузер, SolidWorks и графические редакторы: модель идёт на CPU с пониженным приоритетом.",
        "Фотореалистичные картинки здесь не считаются: нет дискретной NVIDIA, а диффузия заняла бы всю память.",
        "Схемы рисуются локально в SVG и PNG.",
    ]
    heavy = _heavy()
    if heavy:
        rows.append("Сейчас запущены тяжёлые программы: " + ", ".join(heavy))
    print("\n".join(rows))
    ready = model.exists() and magic == "GGUF" and find_server() is not None and Path(python_exe()).exists()
    return 0 if ready else 2


def platform_processor() -> str:
    import platform

    return platform.processor() or platform.machine()


def cmd_chat(force: bool) -> int:
    print("\n".join(startup_report()))
    print("CloudeCode. Команды: /help /doctor /stop /exit")
    history: list[dict] = []
    while True:
        try:
            line = input("вы> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in {"/exit", "/quit"}:
            return 0
        if line == "/help":
            print("Обычный текст уходит в локальную модель. /doctor показывает память. /stop выгружает модель.")
            continue
        if line == "/doctor":
            cmd_doctor()
            continue
        if line == "/stop":
            print(stop_server())
            continue
        history.append({"role": "user", "content": line})
        history = history[-8:]
        try:
            answer = chat(
                [{"role": "system", "content": SYSTEM}, *history],
                max_tokens=700,
                temperature=0.3,
                force=force,
            )
        except Exception as exc:
            history.pop()
            print(f"ошибка: {exc}")
            continue
        history.append({"role": "assistant", "content": answer})
        print(answer)


def cmd_run(args: argparse.Namespace) -> int:
    task = _read_task(" ".join(args.task).strip())
    if not task:
        print("Нужен текст задачи или @файл.")
        return 2
    workspace = Path(args.workspace) if args.workspace else root() / "work" / f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(task)}"
    language = "python" if args.demo else detect_language(task, workspace if workspace.exists() else None, args.lang)
    if args.demo:
        llm = demo_reply
    else:
        allowed, message = can_load_model(load_config(), args.force)
        if not allowed:
            print(message)
            return 2

        def llm(messages, max_tokens=512, temperature=0.2):
            return chat(messages, max_tokens=max_tokens, temperature=temperature, force=args.force)

    engine = Engine(
        llm=llm,
        workspace=workspace,
        task=task,
        language=language,
        push=args.push,
        commit=not args.no_commit,
    )
    result = engine.run()
    print(f"отчёт: {engine.session / 'REPORT.md'}")
    return 0 if result.get("ok") else 1


def cmd_check(args: argparse.Namespace) -> int:
    workspace = assert_workspace(Path(args.workspace))
    language = detect_language("", workspace, args.lang)
    result = check_language(language, workspace)
    print(result["text"])
    return 0 if result["ok"] else 1


def cmd_diagram(args: argparse.Namespace) -> int:
    raw = Path(args.spec).read_text(encoding="utf-8")
    wrapped = raw if "```" in raw else "```diagram\n" + raw + "\n```"
    spec = parse_diagram(wrapped)
    if not spec:
        print("В файле нужны строки title, box и arrow.")
        return 2
    out = Path(args.out) if args.out else Path(args.spec).parent
    out.mkdir(parents=True, exist_ok=True)
    render(spec, out / "diagram.svg", out / "diagram.png", out / "diagram.mmd")
    print(out / "diagram.svg")
    print(out / "diagram.png")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    if args.action == "list":
        data = json.loads((root() / "mcp" / "servers.json").read_text(encoding="utf-8"))
        for item in data["servers"]:
            names = ", ".join(tool["name"] for tool in TOOLS.get(item["id"], []))
            print(f"{item['id']}: {item['description']} [{names}]")
        return 0
    if args.action == "config":
        python = root() / "runtime" / "python" / "python.exe"
        if not python.exists():
            python = Path(sys.executable)
        script = root() / "mcp" / "stdio_server.py"
        workspace = str((root() / "work").resolve())
        servers = {}
        for server in TOOLS:
            servers[server] = {
                "command": str(python),
                "args": [str(script), server, "--workspace", workspace],
            }
        print(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2))
        return 0
    if args.action == "serve":
        if not args.server:
            print("Укажите имя сервера, например filesystem.")
            return 2
        extra = [args.server or ""]
        if args.workspace:
            extra.extend(["--workspace", args.workspace])
        return mcp_main(extra)
    if args.action == "call":
        if not args.server or not args.tool:
            print("Нужны сервер и инструмент.")
            return 2
        workspace = assert_workspace(Path(args.workspace or root() / "work"))
        payload = json.loads(args.payload or "{}")
        result = call_tool(args.server, args.tool, workspace, payload)
        print(result["text"])
        return 0 if result["ok"] else 1
    print("действие mcp: list, config, serve, call")
    return 2


def cmd_tool(args: argparse.Namespace) -> int:
    if "." not in args.name:
        print("Имя задаётся как сервер.инструмент, например filesystem.read")
        return 2
    server, _dot, name = args.name.partition(".")
    workspace = assert_workspace(Path(args.workspace or root() / "work"))
    result = call_tool(server, name, workspace, json.loads(args.payload or "{}"))
    print(result["text"])
    return 0 if result["ok"] else 1


def cmd_analyze(args: argparse.Namespace) -> int:
    try:
        if args.local:
            dest = default_inventory_path()
            snapshot = collect_local(dest)
            report = summarize_host(snapshot)
            written = write_report(report["text"], dest.stem + ".md")
            print(report["text"])
            print(f"снимок: {dest}")
            print(f"отчёт: {written}")
            return 0 if report["ok"] else 1
        if args.snapshot:
            snapshot = json.loads(project_file(args.snapshot).read_text(encoding="utf-8-sig"))
            report = summarize_host(snapshot)
        elif args.table:
            report = summarize_table(project_file(args.table))
        elif args.log:
            report = summarize_log(project_file(args.log))
        else:
            print("Укажите --local, --snapshot, --table или --log. Путь считается от корня проекта.")
            return 2
    except Exception as exc:
        print(exc)
        return 1
    written = write_report(report["text"], time.strftime("analyze-%Y%m%d-%H%M%S.md"))
    print(report["text"])
    print(f"отчёт: {written}")
    return 0 if report["ok"] else 1


def cmd_connect(args: argparse.Namespace) -> int:
    try:
        target = prompt_target() if not args.target else normalize_target(args.target)
        print(activate(target))
        return 0
    except Exception as exc:
        print(exc)
        return 1


def cmd_remote(args: argparse.Namespace) -> int:
    workspace = assert_workspace(Path(args.workspace))
    saved = latest_outbox(workspace)
    if not saved:
        print("Для этого каталога нет карточки выпуска.")
        return 2
    if not args.push:
        print(json.dumps(saved, ensure_ascii=False, indent=2))
        print("Добавьте --push, когда появится сеть, origin и токен.")
        return 0
    result = publish_release(workspace, saved.get("version", "0.1.0"), saved.get("notes", ""), push=True, pending="")
    print(result["text"])
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cloudecode", description="Локальный цикл разработки CloudeCode")
    parser.add_argument("--version", action="store_true")
    sub = parser.add_subparsers(dest="command")

    chat = sub.add_parser("chat", help="диалог в командной строке, без Claude Code")
    chat.add_argument("--force", action="store_true")

    run = sub.add_parser("run", help="требования, схема, код, проверка и локальный выпуск")
    run.add_argument("task", nargs="*")
    run.add_argument("--lang", choices=["php", "python", "csharp", "android", "1c", "arduino", "perl"])
    run.add_argument("--workspace")
    run.add_argument("--demo", action="store_true", help="прогнать цикл без модели на примере калькулятора")
    run.add_argument("--push", action="store_true")
    run.add_argument("--no-commit", action="store_true")
    run.add_argument("--force", action="store_true")

    check = sub.add_parser("check", help="проверка уже написанного проекта без модели")
    check.add_argument("--workspace", required=True)
    check.add_argument("--lang", choices=["php", "python", "csharp", "android", "1c", "arduino", "perl"])

    doctor = sub.add_parser("doctor", help="память, модель и инструменты")
    del doctor
    sub.add_parser("models", help="какие модели без цензуры влезут в эту машину")

    connect = sub.add_parser("connect", help="локальная модель, сеть, DeepSeek или Алиса")
    connect.add_argument("target", nargs="?", help="1 local, 2 network, 3 orchestrator")

    serve = sub.add_parser("serve", help="только сервер модели")
    serve.add_argument("--force", action="store_true")
    serve.add_argument("--foreground", action="store_true", help="llama в этом окне (serve-model.bat)")
    sub.add_parser("serve-gateway", help="только Anthropic-шлюз")
    keys_cmd = sub.add_parser("keys", help="служебные ключи: Claude → шлюз и шлюз → локальная модель")
    keys_cmd.add_argument("--rotate", action="store_true", help="создать новые ключи и перезапустить сервисы")
    sub.add_parser("stop", help="выгрузить модель, шлюз и оркестратор")

    diagram = sub.add_parser("diagram", help="нарисовать схему из текстового файла")
    diagram.add_argument("spec")
    diagram.add_argument("--out")

    mcp = sub.add_parser("mcp", help="локальные MCP-серверы")
    mcp.add_argument("action", choices=["list", "config", "serve", "call"])
    mcp.add_argument("server", nargs="?")
    mcp.add_argument("tool", nargs="?")
    mcp.add_argument("payload", nargs="?")
    mcp.add_argument("--workspace")

    tool = sub.add_parser("tool", help="вызвать инструмент напрямую")
    tool.add_argument("name")
    tool.add_argument("payload", nargs="?", default="{}")
    tool.add_argument("--workspace")

    analyze = sub.add_parser("analyze", help="сводка таблицы, журнала или снимка Windows/Ubuntu")
    analyze.add_argument("--local", action="store_true", help="снять снимок этой Windows-машины")
    analyze.add_argument("--snapshot", help="JSON cloudecode.host.v1 от корня проекта")
    analyze.add_argument("--table", help="CSV, JSON или JSONL от корня проекта")
    analyze.add_argument("--log", help="текстовый журнал от корня проекта")

    remote = sub.add_parser("remote", help="повторить отложенный выпуск")
    remote.add_argument("action", nargs="?", default="retry")
    remote.add_argument("--workspace", required=True)
    remote.add_argument("--push", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    apply_portable_env()
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(__version__)
        return 0
    if args.command == "chat":
        return cmd_chat(getattr(args, "force", False))
    if args.command is None:
        print(
            "Диалог ведётся в Claude Code. Запустите START.bat: "
            "шлюз (8765), модель или сеть, затем Claude Code."
        )
        return 0
    if args.command == "doctor":
        return cmd_doctor()
    if args.command == "models":
        print("\n".join(startup_report()))
        return 0
    if args.command == "run":
        return cmd_run(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "connect":
        return cmd_connect(args)
    if args.command == "serve":
        try:
            if getattr(args, "foreground", False):
                from cloudecode.server import run_foreground

                return run_foreground(force=args.force)
            print(start_server(force=args.force))
            return 0
        except Exception as exc:
            print(exc)
            return 1
    if args.command == "serve-gateway":
        from cloudecode.gateway.service import main as gateway_main

        return gateway_main(
            [
                "--port",
                str(int(load_config()["model"].get("gateway_port") or 8765)),
                "--route-file",
                str(root() / "cache" / "run" / "connection.json"),
                "--alias",
                "cloudecode",
            ]
        )
    if args.command == "keys":
        from cloudecode import keys as key_store
        from cloudecode.bridge import stop_bridge
        from cloudecode.gateway import stop_gateway

        if args.rotate:
            print(stop_server())
            print(stop_gateway())
            print(stop_bridge())
            current = key_store.ensure(rotate=True)
            print("Ключи созданы заново. Запустите START.bat: Claude получит новый ключ сам.")
        else:
            current = key_store.ensure()
        print(f"Claude → шлюз:   {key_store.mask(current['gateway_key'])}")
        print(f"шлюз → модель:   {key_store.mask(current['model_key'])}")
        print(f"файл: {key_store.path()}")
        return 0
    if args.command == "stop":
        from cloudecode.bridge import stop_bridge
        from cloudecode.gateway import stop_gateway

        print(stop_server())
        print(stop_gateway())
        print(stop_bridge())
        return 0
    if args.command == "diagram":
        return cmd_diagram(args)
    if args.command == "mcp":
        return cmd_mcp(args)
    if args.command == "tool":
        return cmd_tool(args)
    if args.command == "analyze":
        return cmd_analyze(args)
    if args.command == "remote":
        return cmd_remote(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
