from __future__ import annotations

import json
import time
from pathlib import Path

from cloudecode.catalog import clip, load_agents, load_skills, skill_text
from cloudecode.config import load_config
from cloudecode.diagram import render
from cloudecode.hardware import inference_profile
from cloudecode.llm import fit_max_tokens
from cloudecode.parser import extract_files, parse_diagram
from cloudecode.paths import assert_workspace, root, safe_join
from cloudecode.prompts import SYSTEM
from cloudecode.publish import publish_release
from cloudecode.results import fail, skip
from cloudecode.runners import check_language
from cloudecode.vcs import commit_all, tag_version


_SKIP_SKILLS = {
    "php", "python", "csharp", "android", "1c", "arduino", "perl",
    "review", "testing", "release", "git", "github", "gitlab", "diagrams",
    "powershell", "bash", "security",
}


def matched_analysis_skills(task: str, skills: dict[str, dict]) -> list[str]:
    text = task.casefold()
    found = []
    for name, skill in skills.items():
        if name in _SKIP_SKILLS:
            continue
        triggers = [part.strip().casefold() for part in skill.get("triggers", "").split(",") if part.strip()]
        if any(trigger in text for trigger in triggers):
            found.append(name)
    return found[:3]


def demo_reply(messages: list[dict], max_tokens: int = 200, temperature: float = 0.2) -> str:
    user = messages[-1]["content"]
    if "Этап: requirements" in user:
        return "Цель: сложить два целых числа.\nВход: пара чисел.\nВыход: сумма.\nКритерий приёмки: add(1, 2) возвращает 3."
    if "Этап: architecture" in user:
        return (
            "Один модуль calc и тест к нему.\n"
            "```diagram\n"
            "title Калькулятор\n"
            'box app "Вызов"\n'
            'box calc "calc.add"\n'
            'arrow app calc "числа"\n'
            "```"
        )
    if "Этап: plan" in user:
        return "1. Написать calc.py.\n2. Написать test_calc.py.\n3. Прогнать unittest и сделать локальный тег."
    if "Этап: implement" in user or "Этап: fix" in user:
        return "```file:calc.py\ndef add(a, b):\n    return a + b\n```"
    if "Этап: review" in user:
        return "Замечаний нет. Функция чистая и покрывается одним тестом."
    if "Этап: test" in user:
        return (
            "```file:test_calc.py\n"
            "import unittest\n"
            "import calc\n"
            "\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(calc.add(1, 2), 3)\n"
            "```"
        )
    if "Этап: release" in user:
        return "Первый локальный выпуск: сложение двух чисел и один unittest."
    return "Готово."


class Engine:
    def __init__(self, llm, workspace: Path, task: str, language: str, push: bool = False, commit: bool = True):
        self.llm = llm
        self.workspace = assert_workspace(workspace)
        self.task = task.strip()
        self.language = language
        self.push = push
        self.commit = commit
        self.cfg = load_config()
        self.profile = inference_profile(self.cfg)
        self.agents = load_agents()
        self.skills = load_skills()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.session = root() / "data" / "sessions" / f"{stamp}-{language}"
        self.session.mkdir(parents=True, exist_ok=True)
        self.trace_path = self.session / "trace.jsonl"

    def run(self) -> dict:
        report = {
            "ok": False,
            "language": self.language,
            "workspace": str(self.workspace),
            "session": str(self.session),
        }
        requirements = self.ask("requirements", "analyst", [], 500, 0.3, "")
        self.save("requirements.md", requirements)
        architecture = self.ask("architecture", "architect", ["diagrams"], 700, 0.3, requirements)
        self.save("architecture.md", architecture)
        diagram = parse_diagram(architecture) or parse_diagram(
            "```diagram\ntitle Поток\nbox task \"Задача\"\nbox code \""
            + self.language
            + "\"\nbox check \"Проверка\"\narrow task code \"код\"\narrow code check \"тест\"\n```"
        )
        docs = self.workspace / "docs" / "cloudecode"
        docs.mkdir(parents=True, exist_ok=True)
        render(diagram, docs / "diagram.svg", docs / "diagram.png", docs / "diagram.mmd")
        render(diagram, self.session / "diagram.svg", self.session / "diagram.png", self.session / "diagram.mmd")
        report["diagram_png"] = str(docs / "diagram.png")
        plan = self.ask("plan", "planner", [], 500, 0.2, architecture)
        self.save("plan.md", plan)
        produced = self.implement(requirements, architecture, plan)
        if not produced:
            report["error"] = "Модель не вернула ни одного файла."
            self.write_report(report)
            return report
        review = self.ask("review", "reviewer", ["review"], 600, 0.2, self.snapshot())
        self.save("review.md", review)
        self.apply(review)
        tests_text = self.ask("test", "tester", [self.language, "testing"], 900, 0.2, self.snapshot())
        self.save("tests-from-model.md", tests_text)
        self.apply(tests_text)
        checks = check_language(self.language, self.workspace)
        if not checks["ok"]:
            fix = self.ask("fix", self.language, [self.language], 900, 0.2, "Ошибка проверки:\n" + checks["text"][:2500])
            self.save("fix.md", fix)
            self.apply(fix)
            checks = check_language(self.language, self.workspace)
        self.save("test-report.md", checks["text"])
        report["tests"] = checks
        notes = self.ask("release", "release", ["release", "git"], 350, 0.3, checks["text"][:1000])
        self.save("release-notes.md", notes)
        release = self.release(notes, checks)
        report["release"] = release
        report["ok"] = bool(checks["ok"])
        self.write_report(report)
        self.remember(report)
        return report

    def matched_skills(self) -> list[str]:
        return matched_analysis_skills(self.task, self.skills)

    def implement(self, requirements: str, architecture: str, plan: str) -> list[str]:
        extra = "\n\n".join([clip(requirements, 1200), clip(architecture, 1200), clip(plan, 800)])
        answer = self.ask("implement", self.language, [self.language, *self.matched_skills()], 1400, 0.2, extra)
        self.save("implement.md", answer)
        written = self.apply(answer)
        if written:
            return written
        retry = self.ask(
            "implement",
            self.language,
            [self.language],
            1400,
            0.1,
            "Прошлый ответ не содержал блоков file. Верни только блоки ```file:путь.",
        )
        self.save("implement-retry.md", retry)
        return self.apply(retry)

    def ask(self, stage: str, agent_id: str, skill_names: list[str], max_tokens: int, temperature: float, extra: str) -> str:
        agent = self.agents.get(agent_id) or {"title": agent_id, "body": "Выполни этап и будь конкретен."}
        memory = self.memory()
        user = "\n\n".join(
            [
                f"# Этап: {stage}",
                f"# Роль: {agent['title']}",
                clip(agent.get("body", ""), 900),
                "# Навык\n" + skill_text(self.skills, skill_names),
                "# Задача\n" + self.task,
                "# Уже известно\n" + clip(extra, 2500),
            ]
        )
        system = SYSTEM + "\nПамять прошлых задач:\n" + clip(memory, 600)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        limit = fit_max_tokens(max_tokens, self.profile.context, len(system) + len(user))
        started = time.time()
        print(f"== {stage} ==", flush=True)
        answer = self.llm(messages, max_tokens=limit, temperature=temperature)
        record = {"stage": stage, "seconds": round(time.time() - started, 1), "chars": len(answer)}
        with self.trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(answer[:1200], flush=True)
        return answer

    def apply(self, text: str) -> list[str]:
        written = []
        for relative, content in extract_files(text):
            path = safe_join(self.workspace, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
            written.append(relative.replace("\\", "/"))
        if written:
            print("записаны файлы: " + ", ".join(written), flush=True)
        return written

    def snapshot(self) -> str:
        parts = []
        used = 0
        allowed = {".py", ".php", ".cs", ".csproj", ".kt", ".java", ".xml", ".bsl", ".os", ".ino", ".gradle", ".md", ".json"}
        for path in sorted(self.workspace.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in allowed:
                continue
            if "cloudecode" in path.parts and path.suffix.lower() in {".svg", ".png", ".mmd"}:
                continue
            block = f"\n## {path.relative_to(self.workspace)}\n{path.read_text(encoding='utf-8', errors='replace')[:1200]}\n"
            if used + len(block) > 4000:
                break
            parts.append(block)
            used += len(block)
        return "".join(parts) or "Файлов пока нет."

    def release(self, notes: str, checks: dict) -> dict:
        if not checks["ok"]:
            return fail("Проверки не прошли. Локальный тег не создан.")
        version_path = self.workspace / "VERSION"
        current = version_path.read_text(encoding="utf-8").strip() if version_path.exists() else ""
        version = current or "0.1.0"
        if current:
            pieces = current.lstrip("v").split(".")
            if len(pieces) == 3 and all(piece.isdigit() for piece in pieces):
                pieces[2] = str(int(pieces[2]) + 1)
                version = ".".join(pieces)
        version_path.write_text(version + "\n", encoding="utf-8")
        changelog = self.workspace / "CHANGELOG.md"
        previous = changelog.read_text(encoding="utf-8") if changelog.exists() else "# Журнал\n"
        stamp = time.strftime("%Y-%m-%d")
        entry = f"## {version} — {stamp}\n\n{notes.strip()}\n\nПроверка: {checks['text'][:500]}\n"
        changelog.write_text(entry + "\n" + previous, encoding="utf-8")
        if not self.commit:
            return skip(f"Версия {version} записана. Коммит отключён флагом --no-commit.")
        committed = commit_all(self.workspace, f"CloudeCode {version}: {self.language}\n\n{notes.strip()[:400]}")
        if not committed["ok"]:
            return committed
        if checks.get("skipped"):
            remote = publish_release(self.workspace, version, notes, push=False, pending="проверка пропущена из-за инструмента или памяти")
            return {"ok": True, "text": committed["text"] + "\nТег не поставлен: " + remote["text"]}
        tagged = tag_version(self.workspace, version, notes)
        remote = publish_release(self.workspace, version, notes, push=self.push, pending="" if self.push else "нужен флаг --push")
        text = "\n".join([committed["text"], tagged["text"], remote["text"]])
        return {"ok": tagged["ok"], "text": text}

    def save(self, name: str, text: str) -> None:
        (self.session / name).write_text(text, encoding="utf-8")

    def memory(self) -> str:
        path = root() / "data" / "memory" / "MEMORY.md"
        if not path.exists():
            return ""
        return "\n".join(path.read_text(encoding="utf-8").splitlines()[-30:])

    def remember(self, report: dict) -> None:
        path = root() / "data" / "memory" / "MEMORY.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("# Память CloudeCode\n", encoding="utf-8")
        line = f"{time.strftime('%Y-%m-%d')} {self.language} {self.workspace.name}: {self.task[:120].replace(chr(10), ' ')}"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def write_report(self, report: dict) -> None:
        lines = [
            "# Отчёт CloudeCode",
            "",
            f"- Язык: {report.get('language')}",
            f"- Каталог: {report.get('workspace')}",
            f"- Сессия: {report.get('session')}",
            f"- Успех: {report.get('ok')}",
            "",
        ]
        if report.get("error"):
            lines.append(report["error"])
        tests = report.get("tests") or {}
        if tests:
            lines.extend(["## Проверка", "", tests.get("text", "")])
        release = report.get("release") or {}
        if release:
            lines.extend(["", "## Выпуск", "", str(release.get("text", release))])
        text = "\n".join(lines) + "\n"
        (self.session / "REPORT.md").write_text(text, encoding="utf-8")
        docs = self.workspace / "docs" / "cloudecode"
        docs.mkdir(parents=True, exist_ok=True)
        (docs / "REPORT.md").write_text(text, encoding="utf-8")
