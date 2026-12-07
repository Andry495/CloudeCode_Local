import tempfile
import unittest
from pathlib import Path

from cloudecode.cli import main


class CycleTests(unittest.TestCase):
    def test_demo_cycle_writes_code_diagram_and_git_tag(self):
        with tempfile.TemporaryDirectory() as folder:
            code = main(["run", "--demo", "--no-commit", "--workspace", folder, "калькулятор двух чисел"])
            self.assertEqual(code, 0)
            workspace = Path(folder)
            self.assertIn("return a + b", (workspace / "calc.py").read_text(encoding="utf-8"))
            self.assertTrue((workspace / "test_calc.py").exists())
            png = workspace / "docs" / "cloudecode" / "diagram.png"
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertIn("Калькулятор", (workspace / "docs" / "cloudecode" / "diagram.svg").read_text(encoding="utf-8"))
            self.assertTrue((workspace / "VERSION").read_text(encoding="utf-8").startswith("0.1.0"))

    def test_demo_cycle_commits_when_git_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            code = main(["run", "--demo", "--workspace", folder, "калькулятор двух чисел"])
            self.assertEqual(code, 0)
            workspace = Path(folder)
            self.assertTrue((workspace / ".git").exists())
            self.assertTrue((workspace / "CHANGELOG.md").exists())
