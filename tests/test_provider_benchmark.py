"""固定任务不联网回放，接口通、字段合法、任务正确分别核对。"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zhuomo.ai import benchmark
from zhuomo.ai.providers import verify_provider
from zhuomo.ai.semantic import SEMANTIC_PROMPT
from zhuomo.cli import main


def answer():
    return {
        "critical_nets": [],
        "decoupling_pairs": [
            dict(capacitor="C1", target="U2", power_net="VBUS", target_pin="4", reason="VCC"),
            dict(capacitor="C5", target="U1", power_net="VBAT", target_pin="8", reason="VDD"),
        ],
        "power_rail_min_width_mm": {"VBUS": 0.4, "VBAT": 0.6},
        "notes": [],
    }


EMPTY = dict(critical_nets=[], decoupling_pairs=[], power_rail_min_width_mm={})
SUMMARY = dict(components=[], nets=[], truncated=False)


class ProviderBenchmarkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enter_patch(patch.dict(os.environ, {"DEEPSEEK_API_KEY": "dummy-one",
                                                  "DASHSCOPE_API_KEY": "dummy-two"}, clear=True))
        self.http = self.enter_patch(patch("urllib.request.urlopen", side_effect=AssertionError("unexpected call")))
        self.enter_patch(patch("zhuomo.cli.load_project_snapshot"))
        self.enter_patch(patch("zhuomo.cli.build_circuit_summary", return_value=SUMMARY))
        self.enter_patch(patch.object(benchmark, "SUMMARY_555", benchmark.summary_digest(SUMMARY)))

    def enter_patch(self, p):
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def cli(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["providers", "--verify", "fixture", "--benchmark", "555", "--json", *extra])
        return code, json.loads(out.getvalue())

    def test_missing_answers_do_not_get_credit_for_exclusions(self):
        self.assertFalse(benchmark.score_555(EMPTY)["passed"])
        good = answer()
        self.assertTrue(benchmark.score_555(good)["passed"])
        good["decoupling_pairs"].append(dict(capacitor="C2", target="U2", power_net="VBAT",
                                            target_pin="5", reason="BAT"))
        self.assertTrue(benchmark.score_555(good)["passed"])
        good["decoupling_pairs"][-1]["capacitor"] = "C3"
        self.assertFalse(benchmark.score_555(good)["passed"])

    def test_raw_pin_is_required_even_if_validator_can_infer_it(self):
        for pin in ("8", "", None):
            data = answer()
            data["decoupling_pairs"][0]["target_pin"] = pin
            self.assertFalse(benchmark.score_555(data)["passed"])
        for bad in (True, 0, "0.5", float("nan")):
            data = answer()
            data["power_rail_min_width_mm"]["VBAT"] = bad
            self.assertFalse(benchmark.score_555(data)["passed"])

    def test_dry_run_cannot_spend_quota_and_detects_drift(self):
        code, rows = self.cli("--dry-run")
        self.assertEqual((code, len(rows)), (0, 6))
        self.assertTrue(all(r["mode"] == "dry_run" and not r["ok"] for r in rows))
        with patch.object(benchmark, "SUMMARY_555", "stale"):
            code, rows = self.cli("--provider", "deepseek")
        self.assertNotEqual(code, 0)
        self.assertIn("摘要", rows[0]["error"])
        self.http.assert_not_called()

    def test_replay_never_counts_as_a_provider_call(self):
        path = self.root / "answer.json"
        path.write_text(json.dumps(EMPTY), encoding="utf8")
        code, rows = self.cli("--replay", str(path))
        self.assertNotEqual(code, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mode"], "replay")
        self.assertTrue(rows[0]["validation_ok"])
        self.assertFalse(rows[0]["transport_ok"])
        self.assertFalse(rows[0]["ok"])
        self.assertNotIn("saved_to", rows[0])
        self.http.assert_not_called()

    def test_single_provider_empty_task_fails_despite_valid_json(self):
        self.http.side_effect = None
        payload = {"model": "reply-revision", "choices": [{"message": {"content": json.dumps(EMPTY)}}]}
        self.http.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        with patch("zhuomo.cli.Path", side_effect=lambda name: self.root / name):
            code, rows = self.cli("--provider", "deepseek", "--model", "requested")
        self.assertEqual(len(rows), 1)
        self.http.assert_called_once()
        self.assertIn("api.deepseek.com", self.http.call_args.args[0].full_url)
        self.assertNotEqual(code, 0)
        row = rows[0]
        self.assertEqual((row["model"], row["returned_model"]), ("requested", "reply-revision"))
        self.assertTrue(row["transport_ok"] and row["validation_ok"])
        self.assertFalse(row["task"]["passed"])
        self.assertFalse(row["ok"])
        saved = Path(row["saved_to"]).read_text(encoding="utf8")
        self.assertNotIn("dummy-one", saved)
        for key in ("summary_sha256", "prompt_sha256", "source_sha256", "task"):
            self.assertEqual(json.loads(saved)[key], row[key])

    def test_bad_model_content_does_not_erase_http_success(self):
        self.http.side_effect = None
        self.http.return_value.__enter__.return_value.read.return_value = b'{"choices":[{"message":{"content":null}}]}'
        row = verify_provider("deepseek", SUMMARY)
        self.assertTrue(row["transport_ok"])
        self.assertFalse(row["validation_ok"])
        self.assertFalse(row["ok"])

    def test_empty_replay_path_never_falls_through_to_live_call(self):
        with patch("sys.stderr", io.StringIO()):
            code = main(["providers", "--verify", "fixture", "--benchmark", "555", "--replay", ""])
        self.assertNotEqual(code, 0)
        self.http.assert_not_called()

    def test_no_key_or_wrong_board_is_not_a_live_trial(self):
        with patch.dict(os.environ, {}, clear=True):
            code, rows = self.cli("--provider", "deepseek")
        self.assertEqual(code, 1)
        self.assertEqual(rows[0]["mode"], "skipped")
        self.assertNotIn("saved_to", rows[0])
        self.http.assert_not_called()

    def test_http_error_leaves_no_credentials_in_evidence(self):
        from urllib.error import HTTPError
        self.http.side_effect = HTTPError("url", 401, "denied", {}, io.BytesIO(b"dummy-one"))
        row = verify_provider("deepseek", SUMMARY, output_dir=self.root)
        self.assertFalse(row["transport_ok"])
        self.assertIn("401", row["error"])
        self.assertNotIn("dummy-one", Path(row["saved_to"]).read_text(encoding="utf8"))

    def test_semantic_prompt_excludes_ground_nets_without_leaking_benchmark_answers(self):
        self.assertIn("GND", SEMANTIC_PROMPT)
        self.assertIn("notes", SEMANTIC_PROMPT)
        for token in ("VBUS", "VBAT", "C1", "C5", "U1", "U2"):
            self.assertNotIn(token, SEMANTIC_PROMPT)
        with_gnd = answer()
        with_gnd["power_rail_min_width_mm"]["GND"] = 0.8
        self.assertFalse(benchmark.score_555(with_gnd)["passed"])
