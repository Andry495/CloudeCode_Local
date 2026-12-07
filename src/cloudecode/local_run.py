"""После ответа сети Claude сам записывает код и запускает его своими инструментами."""

from __future__ import annotations

import json
import re

from cloudecode.paths import root

_FENCE = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
_RUN = ("собери", "запусти", "выполни", "скомпилируй")


def wants_local_run(text: str) -> bool:
    task = (text or "").casefold().replace("ё", "е")
    return any(word in task for word in _RUN)


def _blocks(message: dict) -> list[dict]:
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def _text_of(block: dict) -> str:
    if block.get("type") == "tool_use":
        data = block.get("input") if isinstance(block.get("input"), dict) else {}
        return str(data.get("content") or "")
    if block.get("type") == "text":
        return str(block.get("text") or "")
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_text_of(item) if isinstance(item, dict) else str(item) for item in content)
    return ""


def _prose(line: str) -> bool:
    stripped = line.strip()
    if not stripped or line[:1] in {" ", "\t"} or stripped.startswith(("#", "//", "/*")):
        return False
    if any(stripped.startswith(prefix) for prefix in ("import ", "from ", "def ", "class ", "if ", "for ", "while ", "return ", "using ", "namespace ", "public ", "static ", "Console.", "<")):
        return False
    return bool(re.search(r"[А-Яа-я]{4,}", stripped) and " " in stripped and not stripped.endswith((":", "{", ";")))


def _plain_code(text: str) -> tuple[str, str]:
    lines = text.replace("Копировать", "\n").replace("Скачать", "\n").splitlines()
    best = ("", "")
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped.startswith(("#!", "import ", "from ", "using ", "<Project", "<?php")):
            index += 1
            continue
        body = []
        for line in lines[index:]:
            if body and _prose(line):
                break
            body.append(line)
        code = "\n".join(body).strip()
        if len(code) > len(best[1]):
            lang = "python"
            if stripped.startswith(("using ", "namespace ", "<Project")) or "static void Main" in code:
                lang = "csharp"
            elif stripped.startswith("<?php"):
                lang = "php"
            best = (lang, code)
        index += max(1, len(body))
    return best


def _code_in(text: str) -> tuple[str, str]:
    found = ("", "")
    for lang, body in _FENCE.findall(text):
        code = body.strip()
        if len(code) > len(found[1]):
            found = (lang.strip().lower(), code)
    lang, code = _plain_code(text)
    if len(code) > len(found[1]):
        found = (lang, code)
    return found


def _history_text(payload: dict, extra: str = "") -> str:
    parts = [extra]
    for message in payload.get("messages") or []:
        if isinstance(message, dict):
            parts.extend(_text_of(block) for block in _blocks(message))
    return "\n".join(parts)


def latest_code(payload: dict, extra: str = "") -> tuple[str, str]:
    return _code_in(_history_text(payload, extra))


def _user_task(payload: dict) -> str:
    for message in reversed(payload.get("messages") or []):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        blocks = _blocks(message)
        if any(block.get("type") == "tool_result" for block in blocks):
            continue
        return "\n".join(_text_of(block) for block in blocks)
    return ""


def _results(payload: dict) -> list[dict]:
    found = []
    for message in payload.get("messages") or []:
        if not isinstance(message, dict):
            continue
        for block in _blocks(message):
            if block.get("type") == "tool_result" and str(block.get("tool_use_id") or "").startswith("toolu_local_"):
                found.append(block)
    return found


def _failed(block: dict) -> bool:
    if block.get("is_error"):
        return True
    text = _text_of(block).casefold()
    return "build failed" in text or "error cs" in text


def _state_path():
    return root() / "cache" / "run" / "local-run.json"


def _save_program(lang: str, code: str) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"lang": lang, "code": code}, ensure_ascii=False), encoding="utf-8")


def _load_program() -> tuple[str, str]:
    path = _state_path()
    if not path.is_file():
        return "", ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    return str(data.get("lang") or ""), str(data.get("code") or "")


def _clear_program() -> None:
    _state_path().unlink(missing_ok=True)


def _steps(lang: str, code: str) -> list[dict]:
    folder = (root() / "work" / "perfcheck").resolve()
    shown = str(folder).replace("\\", "/")
    if lang in {"csharp", "cs", "c#"} or "static void Main" in code or code.lstrip().startswith("using "):
        csproj = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net9.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
</Project>
"""
        files = [(folder / "Program.cs", code + "\n"), (folder / "App.csproj", csproj)]
        commands = [
            (f'dotnet build "{shown}"', "Собрать программу"),
            (f'dotnet run --project "{shown}" --no-build', "Запустить тест"),
        ]
    else:
        files = [(folder / "benchmark.py", code + "\n")]
        commands = [(f'python "{shown}/benchmark.py"', "Запустить тест")]
    steps = [
        {"id": f"toolu_local_{index}", "name": "Write", "input": {"file_path": str(path), "content": content}}
        for index, (path, content) in enumerate(files)
    ]
    steps.extend(
        {"id": f"toolu_local_{index}", "name": "Bash", "input": {"command": command, "timeout": 180000, "description": title}}
        for index, (command, title) in enumerate(commands, start=len(files))
    )
    return steps


def _turn(step: dict | None, text: str) -> dict:
    return {"tool": step, "text": text}


def local_followup(payload: dict) -> dict | None:
    done = _results(payload)
    if not done or not wants_local_run(_user_task(payload)):
        return None
    lang, code = _load_program()
    if not code:
        lang, code = latest_code(payload)
    if not code:
        return _turn(None, "Запуск на этом ПК остановился: в диалоге нет текста программы.")
    steps = _steps(lang, code)
    if _failed(done[-1]):
        _clear_program()
        output = _text_of(done[-1])[-4000:]
        return _turn(None, "Запуск на этом ПК остановился.\n" + output)
    if len(done) >= len(steps):
        _clear_program()
        output = _text_of(done[-1])[-4000:]
        return _turn(None, "Программа собрана и запущена на этом ПК.\n" + output)
    step = steps[len(done)]
    return _turn(step, "Запускаю программу на этом ПК.")


def local_begin(payload: dict, network_text: str) -> dict | None:
    if _results(payload) or not wants_local_run(_user_task(payload)):
        return None
    lang, code = latest_code(payload, network_text)
    if len(code) < 40:
        return None
    _save_program(lang, code)
    return _turn(_steps(lang, code)[0], "Записываю программу и запускаю её на этом ПК.")
