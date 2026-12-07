import json
import tempfile
import unittest
from pathlib import Path

from cloudecode.catalog import load_skills
from cloudecode.inventory import project_file, summarize_host, summarize_log, summarize_table
from cloudecode.mcp_server import handle
from cloudecode.pipeline import matched_analysis_skills
from cloudecode.tools import call_tool


def host(family: str, **overrides) -> dict:
    snapshot = {
        "schema": "cloudecode.host.v1",
        "os_family": family,
        "collected_at": "2026-11-16T12:00:00",
        "host": {"name": "lab", "os": family, "version": "1", "arch": "x64", "role": "server"},
        "cpu": {"model": "cpu", "logical": 4, "physical": 2},
        "memory": {"total_bytes": 1000, "available_bytes": 50},
        "uptime_sec": 10,
        "load": [9, 8, 7] if family == "ubuntu" else [],
        "disks": [{"mount": "C:" if family == "windows" else "/", "total_bytes": 1000, "free_bytes": 40}],
        "processes": [{"name": "svc", "pid": 4, "rss_bytes": 10}],
        "services": {"running": 2, "stopped": 1, "failed": [{"name": "nginx", "detail": "failed"}]},
        "errors": [{"time": "t", "source": "disk", "message": "full"}],
        "network": [{"name": "eth0", "state": "up", "addresses": ["10.0.0.5"]}],
    }
    snapshot.update(overrides)
    return snapshot


class AnalyticsTests(unittest.TestCase):
    def test_table_and_log(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            table = base / "metrics.csv"
            table.write_text("name;value\nalpha;10\nalpha;30\nbeta;\n", encoding="utf-8")
            text = summarize_table(table)["text"]
            self.assertIn("медиана 20", text)
            self.assertIn("alpha (2)", text)
            log = base / "app.log"
            log.write_text("ERROR disk 1\nERROR disk 2\nWARN slow\n", encoding="utf-8")
            logged = summarize_log(log)["text"]
            self.assertIn("ERROR: 2", logged)
            self.assertIn("WARN: 1", logged)

    def test_windows_and_ubuntu_snapshots(self):
        windows = summarize_host(host("windows"))
        self.assertIn("критично мало памяти", windows["text"])
        self.assertIn("мало места на C:", windows["text"])
        ubuntu = summarize_host(host("ubuntu"))
        self.assertIn("высокая нагрузка", ubuntu["text"])
        self.assertIn("nginx", ubuntu["text"])
        self.assertFalse(summarize_host({"schema": "other"})["ok"])

    def test_project_path_and_mcp(self):
        with self.assertRaises(ValueError):
            project_file("../outside.json")
        with tempfile.TemporaryDirectory() as folder:
            denied = call_tool("windows", "summarize", Path(folder), {"path": "../outside.json"})
            self.assertFalse(denied["ok"])
            response = handle(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                "ubuntu",
                Path(folder),
            )
            names = [item["name"] for item in response["result"]["tools"]]
            self.assertIn("summarize", names)
            self.assertIn("collect", names)

    def test_skill_match_stays_out_of_language_list(self):
        found = matched_analysis_skills("разбор журнала ubuntu и csv", load_skills())
        self.assertIn("ubuntu", found)
        self.assertIn("analytics", found)
        self.assertNotIn("python", found)
        self.assertLessEqual(len(found), 3)

    def test_roundtrip_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "host.json"
            path.write_text(json.dumps(host("ubuntu")), encoding="utf-8")
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["os_family"], "ubuntu")
