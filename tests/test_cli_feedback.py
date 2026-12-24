"""CLI feedback and standalone report regressions, without API or EDA access."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3
from zhuomo.cli import main


class CliFeedbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.board = create_synthetic_eprj3(self.root, GoldenSpec("clean"))
        self.html = self.root / "report.html"

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def check(self, *args):
        return self.invoke("check", str(self.board), "--offline-supply", "--no-doctor",
                           "--json", "--html", str(self.html), *args)

    def test_check_passes_timeout_to_model_transport(self):
        payload = dict(critical_nets=[], decoupling_pairs=[], power_rail_min_width_mm={})
        body = {"choices": [{"message": {"content": json.dumps(payload)}}]}
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())) as call:
            code, out, err = self.check("--base-url", "http://localhost/v1", "--timeout", "240")
        self.assertEqual(code, 0, err)
        self.assertEqual(call.call_args.kwargs["timeout"], 240)
        self.assertEqual(json.loads(out)["semantic_source"], "ai")
        self.assertEqual(err, "")

    def test_invalid_timeout_does_not_call_model(self):
        for value in ("0", "-1", "1.5"):
            with self.subTest(value=value), patch("urllib.request.urlopen") as call:
                code, _, err = self.check("--timeout", value)
                self.assertEqual(code, 2)
                self.assertIn("--timeout", err)
                call.assert_not_called()

    def test_timeout_warns_on_stderr_and_in_report_without_breaking_json(self):
        for exc in (TimeoutError(), urllib.error.URLError(TimeoutError())):
            with self.subTest(exc=exc), patch.dict(os.environ, MOONSHOT_API_KEY="test-only"), \
                    patch("urllib.request.urlopen", side_effect=exc) as call:
                code, out, err = self.check("--provider", "moonshot")
                self.assertEqual(code, 0, err)
                self.assertEqual(call.call_args.kwargs["timeout"], 60)
                report = json.loads(out)
                self.assertEqual(report["semantic_source"], "static")
                self.assertTrue(report["semantic_degraded"])
                self.assertIn("请求超时", report["semantic_degraded_reason"])
                self.assertIn("60 秒", err)
                self.assertIn("静态", err)
                self.assertIn("--timeout", err)
                html = self.html.read_text(encoding="utf8")
                self.assertIn('id="degradation"', html)
                self.assertIn("请求超时", html)
                self.assertNotIn("test-only", html)

    def test_custom_endpoint_timeout_is_not_attributed_to_default_provider(self):
        with patch.dict(os.environ, ZHUOMO_PROVIDER="deepseek"), \
                patch("urllib.request.urlopen", side_effect=TimeoutError()):
            code, out, err = self.check("--base-url", "http://localhost/v1", "--timeout", "1")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertTrue(report["semantic_degraded"])
        for text in (report["semantic_degraded_reason"], err, self.html.read_text(encoding="utf8")):
            self.assertIn("自定义端点 请求超时（1 秒）", text)
            self.assertNotIn("DeepSeek", text)
            self.assertNotIn("localhost", text)

    def test_custom_endpoint_http_and_connection_errors_use_neutral_name(self):
        url = "http://localhost/v1"
        for error, expected in (
            (urllib.error.HTTPError(url, 503, "unavailable", {}, None), "HTTP 503"),
            (urllib.error.URLError("offline"), "请求失败"),
        ):
            with self.subTest(error=error), patch("urllib.request.urlopen", side_effect=error):
                code, out, err = self.check("--base-url", url)
                self.assertEqual(code, 0)
                self.assertIn("自定义端点 " + expected, err)
                self.assertIn("自定义端点 " + expected, json.loads(out)["semantic_degraded_reason"])

    def test_invalid_response_distinguishes_custom_endpoint_and_named_provider(self):
        for options, label in (
            ([], "自定义端点"),
            (["--provider", "moonshot"], "月之暗面"),
        ):
            with self.subTest(label=label), patch("urllib.request.urlopen", return_value=io.BytesIO(b"{}")):
                code, out, err = self.check("--base-url", "http://localhost/v1", *options)
                self.assertEqual(code, 0)
                self.assertIn(label + " 返回内容解析失败", err)
                self.assertIn(label + " 返回内容解析失败", json.loads(out)["semantic_degraded_reason"])

    def test_explicit_static_clean_board_is_not_a_failed_call(self):
        with patch("urllib.request.urlopen") as call:
            code, out, err = self.check("--static-only")
        call.assert_not_called()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["findings"], [])
        html = self.html.read_text(encoding="utf8")
        self.assertIn("本次检查未发现告警", html)
        self.assertIn("没有匹配的记录", html)

    def test_designators_draw_above_clickable_pins(self):
        self.board = create_synthetic_eprj3(self.root, GoldenSpec("overlap", defects=[
            {"type": "silkscreen_overlap"}]))
        self.assertEqual(self.check("--static-only")[0], 0)
        html = self.html.read_text(encoding="utf8")
        self.assertIn('id="designators" pointer-events="none"', html)
        self.assertLess(html.index('id="pins"'), html.index(">R1</text>"))

    def test_apply_all_skipped_keeps_pcb_and_reports_request(self):
        blocked = create_synthetic_eprj3(self.root, GoldenSpec("blocked", defects=[
            {"type": "via_to_edge", "clearance_mm": 0.2, "blocked_by_track": True}]))
        pcb = blocked / "pcb/PCB1.epcb2"
        before = pcb.read_bytes()
        args = ("fix", str(blocked), "--no-drc", "--offline-supply", "--rules", "MFG_VIA_TO_EDGE")
        self.assertIn("仅预览", self.invoke(*args)[1])
        code, out, err = self.invoke(*args, "--apply")
        self.assertEqual(code, 0, err)
        self.assertIn("全部跳过", out)
        self.assertNotIn("仅预览", out)
        self.assertIn("trk_blocker", out)
        data = json.loads(self.invoke(*args, "--apply", "--json")[1])
        self.assertTrue(data["apply_requested"])
        self.assertFalse(data["applied"])
        self.assertEqual(data["operations"][0]["status"], "skipped")
        self.assertEqual(pcb.read_bytes(), before)
        self.assertFalse((blocked / ".zhuomo_backups").exists())

    def test_apply_clean_has_no_operations(self):
        code, out, err = self.invoke("fix", str(self.board), "--apply", "--offline-supply", "--no-drc")
        self.assertEqual(code, 0, err)
        self.assertNotIn("仅预览", out)
        self.assertNotIn("全部跳过", out)
        self.assertIn("无可执行", out)
