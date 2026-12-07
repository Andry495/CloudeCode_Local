import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from cloudecode.bsl_lint import lint_text
from cloudecode.diagram import render
from cloudecode.hardware import inference_profile, memory_gb
from cloudecode.config import load_config
from cloudecode.mcp_server import handle, read_message, write_message
from cloudecode.parser import extract_files, parse_diagram
from cloudecode.paths import assert_workspace, root, safe_join
from cloudecode.router import detect_language
from cloudecode.tools import call_tool


class CoreTests(unittest.TestCase):
    def test_memory_and_thread_cap(self):
        total, free = memory_gb()
        self.assertGreater(total, 8)
        self.assertGreaterEqual(free, 0)
        profile = inference_profile(load_config())
        self.assertLessEqual(profile.threads, 4)
        self.assertGreaterEqual(profile.threads, 2)
        self.assertGreaterEqual(profile.context, 8192)
        self.assertLessEqual(profile.context, 32768)

    def test_parser_and_diagram(self):
        text = "```file:src/app.py\nprint(1)\n```\n```diagram\ntitle Обмен\nbox api \"API\"\nbox db \"База\"\narrow api db \"SQL\"\n```"
        files = extract_files(text)
        self.assertEqual(files, [("src/app.py", "print(1)")])
        spec = parse_diagram(text)
        self.assertEqual(spec["title"], "Обмен")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            render(spec, out / "diagram.svg", out / "diagram.png", out / "diagram.mmd")
            self.assertTrue((out / "diagram.svg").read_text(encoding="utf-8").startswith("<svg"))
            self.assertEqual((out / "diagram.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertIn("API", (out / "diagram.mmd").read_text(encoding="utf-8"))

    def test_bsl_pairs(self):
        self.assertEqual(lint_text("Процедура Тест()\nКонецПроцедуры\n", "m.bsl"), [])
        issues = lint_text("Процедура Тест()\n", "m.bsl")
        self.assertTrue(issues)

    def test_language_router(self):
        self.assertEqual(detect_language("сделай php api"), "php")
        self.assertEqual(detect_language("скетч arduino для uno"), "arduino")
        self.assertEqual(detect_language("модуль 1с для справочника"), "1c")
        self.assertEqual(detect_language("сервис на c#"), "csharp")
        self.assertEqual(detect_language("экран android на kotlin"), "android")
        self.assertEqual(detect_language("непонятная задача"), "python")
        self.assertEqual(detect_language("скрипт на perl"), "perl")

    def test_connection_env(self):
        from cloudecode.connect import claude_env, normalize_target

        self.assertEqual(normalize_target("2"), "network")
        self.assertEqual(normalize_target(""), "local")
        env = claude_env("http://192.168.10.110/", "qwen2.5-cc:32k", "nnk_" + "ab" * 32)
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://192.168.10.110")
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertTrue(env["ANTHROPIC_AUTH_TOKEN"].startswith("nnk_"))
        self.assertTrue(env["ANTHROPIC_MODEL"].startswith("qwen2.5"))
        self.assertEqual(normalize_target("3"), "orchestrator")
        self.assertEqual(normalize_target("4"), "deepseek")
        self.assertEqual(normalize_target("gigachat"), "gigachat")
        with self.assertRaises(ValueError):
            normalize_target("9")

    def test_browser_prompt(self):
        from cloudecode.bridge import anthropic_stream, choose_provider, prompt_text

        text = prompt_text(
            {
                "system": "коротко",
                "messages": [{"role": "user", "content": [{"type": "text", "text": "привет"}]}],
            }
        )
        self.assertIn("коротко", text)
        self.assertIn("user: привет", text)
        long = prompt_text({"messages": [{"role": "user", "content": "а" * 30000}]})
        self.assertLess(len(long), 30000)
        self.assertIn("обрезана", long)
        self.assertEqual(choose_provider("orchestrator", "нарисуй открытку с котом"), "alice")
        self.assertEqual(choose_provider("orchestrator", "отреставрируй старое фото"), "gigachat")
        self.assertEqual(choose_provider("orchestrator", "напиши функцию на php"), "deepseek")
        self.assertEqual(choose_provider("orchestrator", "какие новости сегодня"), "alice")
        self.assertEqual(choose_provider("alice", "напиши код"), "alice")
        from cloudecode.bridge import browser_prompt

        web = browser_prompt(
            {
                "system": "x-anthropic-billing-header: cc_version=1\nYou are Claude Code, Anthropic's official CLI for Claude.\nТы помощник программиста.",
                "messages": [
                    {"role": "user", "content": "<system-reminder>\nCLAUDE.md\n</system-reminder>\n\nПривет"},
                    {"role": "system", "content": "# Environment\nWindows"},
                    {"role": "assistant", "content": "Привет! Чем помочь?"},
                    {"role": "user", "content": "напиши программу на C#"},
                    {"role": "system", "content": "The following MCP servers failed CONNECT_TIMEOUT"},
                ],
            }
        )
        self.assertIn("Ты помощник программиста.", web)
        self.assertIn("напиши программу на C#", web)
        self.assertNotIn("billing-header", web)
        self.assertNotIn("system-reminder", web)
        self.assertNotIn("# Environment", web)
        self.assertNotIn("CONNECT_TIMEOUT", web)
        self.assertNotIn("You are Claude Code", web)
        stream = anthropic_stream("ответ", "deepseek").decode("utf-8")
        self.assertIn("event: message_start", stream)
        self.assertIn("event: message_stop", stream)
        self.assertIn("ответ", stream)

    def test_run_program_skill(self):
        skill = (root() / "skills" / "run-program" / "SKILL.md").read_text(encoding="utf-8")
        web = (root() / "config" / "claude" / "system-prompt-web.txt").read_text(encoding="utf-8")
        agent = (root() / "config" / "claude" / "agents" / "run-program.md").read_text(encoding="utf-8")
        self.assertIn("как скомпилировать", skill.casefold())
        self.assertIn("Windows", skill)
        self.assertIn("не отправляй", skill)
        self.assertIn("как это сделать", web)
        self.assertNotIn("run-program", web)
        self.assertIn(".NET 9", agent)
        from cloudecode.local_run import local_begin, local_followup

        page = (
            "csharp\nКопировать\nСкачать\nusing System;\n\nConsole.WriteLine(\"PC Benchmark\");\n"
            "Как запустить на Windows: dotnet run benchmark.cs"
        )
        payload = {"messages": [{"role": "user", "content": "собери и запусти ее на данном ПК"}]}
        first = local_begin(payload, page)
        self.assertEqual(first["tool"]["name"], "Write")
        self.assertTrue(str(first["tool"]["input"]["file_path"]).endswith("Program.cs"))
        self.assertIn("Console.WriteLine", first["tool"]["input"]["content"])
        self.assertNotIn("Как запустить", first["tool"]["input"]["content"])
        payload["messages"].extend(
            [
                {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_local_0", "name": "Write", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_local_0", "content": "wrote"}]},
            ]
        )
        second = local_followup(payload)
        self.assertEqual(second["tool"]["name"], "Write")
        self.assertTrue(str(second["tool"]["input"]["file_path"]).endswith("App.csproj"))

    def test_perl_web_and_packages(self):
        from cloudecode.catalog import load_skills
        from cloudecode.pipeline import matched_analysis_skills
        from cloudecode.tools import packages_install

        skills = load_skills()
        self.assertIn("perl", skills)
        found = matched_analysis_skills("найди в интернете документацию и установи пакет JSON", skills)
        self.assertIn("web", found)
        self.assertIn("packages", found)
        denied = packages_install(root(), {"name": "git && calc"})
        self.assertFalse(denied["ok"])
        self.assertIn("powershell", skills)
        self.assertIn("bash", skills)
        self.assertIn("security", skills)

    def test_short_claude_prompt(self):
        prompt = (root() / "config" / "claude" / "system-prompt.txt").read_text(encoding="utf-8")
        start = (root() / "START.bat").read_bytes()
        self.assertLess(len(prompt), 1600)
        self.assertIn("check_syntax", prompt)
        self.assertIn(b"--system-prompt-file", start)
        self.assertIn(b"--disable-slash-commands", start)
        self.assertIn(b"\r\n", start)
        outside = call_tool("stack", "check_syntax", root(), {"language": "python", "path": "C:\\Windows\\win.ini"})
        self.assertFalse(outside["ok"])
        agents = list((root() / "config" / "claude" / "agents").glob("*.md"))
        self.assertGreaterEqual(len(agents), 8)

    def test_workspace_guard(self):
        blocked = root() / "src" / "nope-workspace"
        with self.assertRaises(ValueError):
            assert_workspace(blocked)
        self.assertFalse(blocked.exists())
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            with self.assertRaises(ValueError):
                safe_join(base, "../outside.txt")
            result = call_tool("filesystem", "write", base, {"path": "note.txt", "content": "да"})
            self.assertTrue(result["ok"])
            self.assertIn("да", call_tool("filesystem", "read", base, {"path": "note.txt"})["text"])
            denied = call_tool("filesystem", "write", base, {"path": "../secret.txt", "content": "нет"})
            self.assertFalse(denied["ok"])

    def test_mcp_framing_and_call(self):
        buffer = io.BytesIO()
        write_message(buffer, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        buffer.seek(0)
        self.assertEqual(read_message(buffer)["method"], "ping")
        with tempfile.TemporaryDirectory() as folder:
            response = handle(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "write", "arguments": {"path": "a.txt", "content": "локально"}},
                },
                "filesystem",
                Path(folder),
            )
            self.assertFalse(response["result"]["isError"])
            self.assertEqual((Path(folder) / "a.txt").read_text(encoding="utf-8"), "локально")

    def test_mcp_process_lists_tools(self):
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as folder:
            process = subprocess.Popen(
                [sys.executable, str(root() / "mcp" / "stdio_server.py"), "python", "--workspace", folder],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8")
            process.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
            process.stdin.flush()
            found = {}

            def read() -> None:
                found["message"] = read_message(process.stdout)

            thread = threading.Thread(target=read)
            thread.start()
            thread.join(15)
            process.kill()
            process.wait(timeout=10)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            self.assertFalse(thread.is_alive())
            names = [item["name"] for item in found["message"]["result"]["tools"]]
            self.assertIn("test", names)
