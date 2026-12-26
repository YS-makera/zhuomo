"""First-run checks with a synthetic board, an isolated home and no model calls."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zhuomo.cli import main
from zhuomo.rules.config import find_default_config_path


class FirstRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "试用 目录"
        self.root.mkdir()
        self.source = self.root / "download.exe"
        self.skill = self.root / "template.md"
        self.source.write_bytes(b"test binary")
        self.skill.write_text("琢磨", encoding="utf8")
        self.bin = self.root / "local/Zhuomo/bin/zhuomo.exe"
        self.dest = self.root / ".agents/skills/zhuomo/SKILL.md"

    def install(self, host="codex"):
        from zhuomo.first_run import install_windows
        return install_windows(self.source, self.skill, host, self.root, self.root / "local")

    def test_install_is_repeatable_and_host_scoped(self):
        self.install()
        stamp = self.dest.stat().st_mtime_ns
        self.install()
        self.assertEqual(stamp, self.dest.stat().st_mtime_ns)
        self.assertEqual(self.bin.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.dest.read_bytes(), self.skill.read_bytes())
        other = self.root / ".claude/skills/zhuomo/SKILL.md"
        self.assertFalse(other.exists())
        self.install("claude")
        self.assertEqual(other.read_bytes(), self.skill.read_bytes())

    def test_custom_skill_and_other_binary_are_preserved(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(b"custom")
        with self.assertRaises(FileExistsError):
            self.install()
        self.assertFalse(self.bin.exists())
        self.assertEqual(self.dest.read_bytes(), b"custom")
        self.bin.parent.mkdir(parents=True)
        self.bin.write_bytes(b"unrelated")
        with self.assertRaises(FileExistsError):
            self.install("claude")
        self.assertEqual(self.bin.read_bytes(), b"unrelated")
        self.assertFalse((self.root / ".claude/skills/zhuomo/SKILL.md").exists())

    def test_failure_installing_skill_removes_only_new_binary(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.parent.joinpath("notes").write_bytes(b"keep")
        original = Path.open
        def blocked(path, *args, **kwargs):
            if path == self.dest:
                raise PermissionError("blocked")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", blocked), self.assertRaises(PermissionError):
            self.install()
        self.assertFalse(self.bin.exists())
        self.assertEqual((self.dest.parent / "notes").read_bytes(), b"keep")

    def test_offline_sample_and_recheck_without_model_or_eda(self):
        out = self.root / "reports"
        def generate(*args):
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(main(["start", *args, "--output-dir", str(out)]), 0)
            return Path(json.loads(stream.getvalue())["report"])
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "unused"}), \
                patch("urllib.request.urlopen", side_effect=AssertionError), \
                patch("zhuomo.cli.LcedaCliBridge.doctor", side_effect=AssertionError):
            report = generate("--demo")
            board = next(out.rglob("*.epcb2"))
            before = board.read_bytes()
            check = generate("--project", str(board))
            self.assertNotEqual(report, check)
            self.assertEqual(before, board.read_bytes())
        for f in [report, check]:
            html = f.read_text(encoding="utf8")
            data = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
            self.assertEqual(data["mode"], "static")
            self.assertTrue(data["offline"])
            self.assertNotIn("unused", html)
            self.assertNotIn(str(self.root), html)
            routes = [r for item in data["priority"] for r in item["routes"]]
            self.assertEqual([r.get("length_mm") for r in routes], [18, 10])

    def test_invalid_project_has_no_success_report(self):
        with self.assertRaises(SystemExit):
            main(["start", "--project", str(self.root), "--output-dir", str(self.root / "reports")])
        self.assertFalse(list(self.root.rglob("*.html")))

    def test_packaged_resources_override_cwd_and_dev_tree(self):
        from zhuomo.cli import _locate_skill_file
        from zhuomo.ai.benchmark import source_digest
        folder = self.root / "share/zhuomo"
        for f in ["skill/SKILL.md", "config/rules.default.yaml", "source.sha256"]:
            dest = folder / f
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("a"*64, encoding="utf8")
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", str(self.root), create=True):
            self.assertEqual(find_default_config_path(), folder / "config/rules.default.yaml")
            self.assertEqual(_locate_skill_file(), folder / "skill/SKILL.md")
            self.assertEqual(source_digest(), "a"*64)
