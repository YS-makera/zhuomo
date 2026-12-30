import io
import os
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zhuomo.cli import main
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.first_run import sample


class QuickCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolve: on Windows CI runners TEMP can carry an 8.3 short name
        # (RUNNER~1) while Path.resolve()/is_relative_to() use the long form.
        self.root = Path(tmp.name).resolve()
        self.project = sample(self.root)
        self.pcb = self.project / "demo.epcb2"
        self.package = self.root / "测试.epro2"
        self.out = self.root / "reports"

    def bundle(self, text):
        with zipfile.ZipFile(self.package, "w") as z:
            z.writestr("board.epru", text)
            z.writestr("../escape.txt", "unsafe")

    def run_json(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main([str(v) for v in args] + ["--json"]), 0)
        return json.loads(stream.getvalue())

    def quick(self, path, *args):
        return self.run_json("check", path, "--quick", "--report-dir", self.out, *args)

    def test_host_folder_first_and_no_changes_inside_design(self):
        local = self.root / "local"
        with patch.dict("os.environ", LOCALAPPDATA=str(local)), patch.object(Path, "cwd", return_value=self.root):
            result = self.run_json("check", self.project, "--quick", "--preview")
            folder = Path(result["html"]).parent
            self.assertEqual(folder.parent, self.root / "reports/zhuomo")
            self.assertTrue(Path(result["preview"]["html"]).is_file())
            self.assertFalse(local.exists())
            with patch.object(Path, "cwd", return_value=self.project):
                result = self.run_json("check", self.pcb, "--quick")
                self.assertEqual(Path(result["html"]).parent.parent, local / "Zhuomo/reports")
                self.assertFalse((self.project / "reports").exists())

    def test_explicit_denial_never_retries_even_if_access_claims_writable(self):
        self.out.mkdir()
        calls = []
        mkdir = os.mkdir
        def deny_child(path, *args, **kw):
            if Path(path).parent == self.out:
                calls.append(path)
                self.assertEqual(len(calls), 1, "权限失败不应继续生成随机目录名")
                raise PermissionError("拒绝创建")
            return mkdir(path, *args, **kw)
        with patch("os.mkdir", deny_child), patch("os.access", return_value=True):
            with self.assertRaisesRegex(SystemExit, "拒绝创建.*--report-dir"):
                self.quick(self.project, "--preview")
        self.assertEqual(len(calls), 1)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_name_collision_is_bounded_and_keeps_previous_files(self):
        self.out.mkdir()
        old = self.out / "check-fixed"
        old.mkdir()
        (old / "report.html").write_text("existing")
        with patch("secrets.token_hex", return_value="fixed") as token:
            with self.assertRaisesRegex(SystemExit, "重名"):
                self.quick(self.project)
            self.assertEqual(token.call_count, 5)
        self.assertEqual((old / "report.html").read_text(), "existing")

    def test_preview_denied_only_falls_back_for_implicit_root(self):
        local = self.root / "local"
        original = Path.open
        def deny_preview(path, *args, **kw):
            if path.name == "preview.html" and path.is_relative_to(self.out):
                raise PermissionError("无法写入预览")
            return original(path, *args, **kw)
        with patch.dict("os.environ", LOCALAPPDATA=str(local)), patch.object(Path, "cwd", return_value=self.root), patch.object(Path, "open", deny_preview):
            with self.assertRaisesRegex(SystemExit, "无法写入预览.*--report-dir"):
                self.quick(self.project, "--preview")
            self.assertFalse(local.exists())
            result = self.run_json("check", self.project, "--quick", "--preview")
            self.assertEqual(Path(result["html"]).parent.parent, local / "Zhuomo/reports")
            self.assertTrue(Path(result["preview"]["html"]).is_file())
            self.assertFalse(list(self.out.rglob("check-*")))

    def test_explicit_output_inside_project_fails_without_creating_anything(self):
        self.out = self.project / "new/reports"
        with self.assertRaisesRegex(SystemExit, "工程内.*--report-dir"):
            self.quick(self.project)
        self.assertFalse((self.project / "new").exists())

    def test_last_write_denial_cleans_only_new_files(self):
        original = Path.open
        def deny_html(path, *args, **kw):
            if path.name == "report.html":
                raise PermissionError("拒绝写入报告")
            return original(path, *args, **kw)
        self.out.mkdir()
        prior = self.out / "prior.html"
        prior.write_text("ok")
        with patch.object(Path, "open", deny_html), self.assertRaisesRegex(SystemExit, "--report-dir"):
            self.quick(self.project, "--preview")
        self.assertEqual(list(self.out.iterdir()), [prior])
        self.assertEqual(prior.read_text(), "ok")

    def test_windowed_launcher_without_stderr_keeps_json_clean(self):
        from zhuomo.first_run import quick_report
        with patch("sys.stderr", None):
            self.assertTrue(quick_report(None, self.out).is_file())

    def test_quick_gives_exact_output_flag_hint(self):
        with self.assertRaisesRegex(SystemExit, "--html.*--output.*--report-dir"):
            self.quick(self.project, "--preview", "--html", "a.html", "--output", "a.json")
        self.assertFalse(self.out.exists())

    def test_offline_report_and_binding(self):
        with patch("zhuomo.cli.OpenAICompatClient", side_effect=AssertionError), \
                patch("zhuomo.cli._emit_env_preflight", side_effect=AssertionError):
            result = self.quick(self.project, "--preview")
        self.assertEqual(result["mode"], "static")
        self.assertEqual(result["preview"]["applied"], False)
        self.assertTrue(Path(result["preview"]["html"]).exists())
        html = Path(result["html"]).read_text(encoding="utf8")
        self.assertIn("检查范围", html)
        self.assertIn(result["source"]["sha256"], html)
        self.assertIn("未运行原生 DRC", html)
        self.assertLess(len(result["groups"]), result["total"])
        self.assertEqual(sum(g["count"] for g in result["groups"]), result["total"])
        summary = json.loads(Path(result["summary"]).read_text(encoding="utf8"))
        self.assertEqual(summary["total_components"], 5)
        self.assertEqual({c["designator"] for c in summary["components"]}, {"C1", "J1", "J2", "U1", "R1"})
        digest = result["source"]["sha256"]
        labels = self.root / "labels.json"
        labels.write_text('{"critical_nets":[],"decoupling_pairs":[],"power_rail_min_width_mm":{"VCC":0.5}}')
        second = self.quick(self.project, "--semantic", labels, "--expect-source", digest)
        self.assertEqual(second["mode"], "host-agent")
        self.assertNotEqual(result["html"], second["html"])
        self.pcb.write_bytes(self.pcb.read_bytes() + b"\n")
        with self.assertRaisesRegex(SystemExit, "工程已变化"):
            self.quick(self.project, "--semantic", labels, "--expect-source", digest)

    def test_archive_read_only(self):
        self.bundle(self.pcb.read_text(encoding="utf8"))
        before = self.package.read_bytes()
        snap = load_project_snapshot(self.package)
        self.assertEqual(len(snap.pads), 11)
        self.assertEqual([(p.pad_number, p.net_name) for p in snap.pads if p.component_id == "R1"],
                         [("1", "GND"), ("2", "GND")])
        self.assertEqual(self.quick(self.package)["source"]["format"], "epro2")
        self.assertFalse((self.root / "escape.txt").exists())
        with self.assertRaisesRegex(SystemExit, "只读"):
            main(["fix", str(self.package), "--apply", "--no-drc"])
        with self.assertRaisesRegex(SystemExit, "覆盖"):
            main(["check", str(self.project), "--output", str(self.package), "--static-only"])
        self.assertEqual(before, self.package.read_bytes())

    def test_bad_package_no_fallback(self):
        self.package.write_bytes(b"opaque-data")
        with self.assertRaisesRegex(SystemExit, "原工程"):
            self.quick(self.package)
        self.bundle(self.pcb.read_text(encoding="utf8") * 2)
        with self.assertRaisesRegex(SystemExit, "单块"):
            self.quick(self.package)
        self.assertFalse(self.out.exists())

    def test_line_group_is_a_limit_not_open_circuit(self):
        page = self.project / "a.esch2"
        page.write_text(format_log_line("DOCHEAD", "s", 1, {"docType":"SCH_PAGE","uuid":"s"})
                        + "\n" + format_log_line("LINE","line",2,{"lineGroup":"missing"}) + "\n")
        result = self.quick(self.project, "--preview")
        self.assertTrue(any("导线组" in msg for msg in result["source"]["issues"]))
        self.assertIn("blocked", result["preview"])
        with self.assertRaisesRegex(SystemExit, "导线组"):
            main(["fix", str(self.project), "--apply", "--no-drc", "--offline-supply"])

    def test_multiple_boards_require_selection(self):
        (self.project / "second.epcb2").write_bytes(self.pcb.read_bytes())
        with self.assertRaisesRegex(SystemExit, "多块"):
            self.quick(self.project)
        self.assertEqual(self.quick(self.pcb)["source"]["pcb"], self.pcb.name)

    def test_folder_never_picks_nested_copy(self):
        wrapper = self.root / "old"
        wrapper.mkdir()
        self.project.rename(wrapper / "nested")
        (wrapper / "empty.eprj3").write_text("{}")
        with self.assertRaisesRegex(SystemExit, "子工程"):
            self.quick(wrapper / "empty.eprj3")

    def test_quick_skips_no_fallback_and_never_calls_api(self):
        with self.assertRaisesRegex(SystemExit, "--quick"):
            self.quick(self.project, "--provider", "deepseek")
        with self.assertRaisesRegex(SystemExit, "--expect-source"):
            self.quick(self.project, "--semantic", "labels.json")
        self.assertFalse(self.out.exists())

    def test_changed_schematic_invalidates_preview(self):
        expected = self.quick(self.project)["source"]["sha256"]
        page = self.project / "late.esch2"
        page.write_text(format_log_line("DOCHEAD","page",1,{"docType":"SCH_PAGE","uuid":"abc"}))
        with self.assertRaisesRegex(SystemExit, "工程已变化"):
            main(["fix", str(self.project), "--expect-source", expected])

    def test_archive_with_duplicate_documents_and_broken_stream(self):
        with zipfile.ZipFile(self.package, "w") as z:
            z.writestr("one.epru", self.pcb.read_bytes())
            z.writestr("two.epru", self.pcb.read_bytes())
        with self.assertRaisesRegex(SystemExit, "原工程"):
            self.quick(self.package)
        self.bundle(self.pcb.read_text(encoding="utf8") + "broken record")
        with self.assertRaisesRegex(SystemExit, "不完整"):
            self.quick(self.package)

    def test_first_run_delivers_pinned_summary(self):
        result = self.run_json("check", self.project, "--quick", "--report-dir", self.out)
        self.assertIn("原生 DRC", result["limits"])
        from zhuomo.first_run import quick_report
        report = quick_report(self.project, self.out)
        self.assertTrue(report.with_name("summary.json").exists())
