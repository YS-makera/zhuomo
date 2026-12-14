"""CLI smoke tests for `zhuomo doctor` and `zhuomo providers`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


class CliSmokeTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        src_path = str(_REPO_ROOT / "src")
        env["PYTHONPATH"] = src_path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return subprocess.run(
            [sys.executable, "-m", "zhuomo", *args],
            cwd=str(_REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_doctor_json(self) -> None:
        proc = self._run_cli("doctor", "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["providers_total"], 6)
        self.assertTrue(data["dependencies"]["yaml"])
        self.assertTrue(data["dependencies"]["shapely"])

    def test_providers_json(self) -> None:
        proc = self._run_cli("providers", "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        rows = json.loads(proc.stdout)
        ids = [r["id"] for r in rows]
        self.assertEqual(ids, ["deepseek", "google", "qwen", "zhipu", "moonshot", "minimax"])


if __name__ == "__main__":
    unittest.main()
