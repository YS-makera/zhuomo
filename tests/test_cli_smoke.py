"""CLI smoke tests for `zhuomo doctor` and `zhuomo providers`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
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

    def test_parse_confirm_lcsc_pairs(self) -> None:
        """fix --confirm-lcsc 的入参解析：位号统一大写、空白容忍、格式错误立即失败。"""
        from zhuomo.cli import _parse_lcsc_pairs

        self.assertEqual(
            _parse_lcsc_pairs(["R5=C25744", " c1 = c123 ", ""]),
            {"R5": "C25744", "C1": "C123"},
        )
        self.assertEqual(_parse_lcsc_pairs(None), {})
        with self.assertRaises(SystemExit):
            _parse_lcsc_pairs(["R5C25744"])
        with self.assertRaises(SystemExit):
            _parse_lcsc_pairs(["=C25744"])

    def test_check_rejects_missing_path(self) -> None:
        """路径不存在时必须报可读错误，而不是抛 Python 堆栈。"""
        proc = self._run_cli("check", str(Path(tempfile.gettempdir()) / "zhuomo_no_such_dir_9527"), "--no-doctor")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("工程路径不存在", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_check_rejects_directory_without_pcb(self) -> None:
        """空目录过去会静默输出「未发现问题」，现在必须报错退出。"""
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_cli("check", tmp, "--offline-supply", "--no-doctor")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("未能定位 PCB 源文件", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_check_rejects_empty_pcb_file(self) -> None:
        """有 .epcb2 但一条图元都没有时，不能假装检查通过。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / "pcb").mkdir()
            (proj / "fake.eprj3").write_text("", encoding="utf-8")
            (proj / "pcb" / "PCB1.epcb2").write_text("", encoding="utf-8")
            proc = self._run_cli("check", tmp, "--offline-supply", "--no-doctor")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("读不到任何图元", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_skill_install_copies_manifest(self) -> None:
        """`zhuomo skill install --target` 必须把 SKILL.md 落到目标目录，供宿主 Agent 加载。"""
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_cli("skill", "install", "--target", tmp, "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            info = json.loads(proc.stdout)
            dest = Path(info["installed"])
            self.assertTrue(dest.is_file())
            text = dest.read_text(encoding="utf-8")
            self.assertIn("name: zhuomo", text)
            self.assertIn("强制执行顺序", text)


if __name__ == "__main__":
    unittest.main()
