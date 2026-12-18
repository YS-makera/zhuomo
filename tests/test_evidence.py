"""Check evidence must distinguish a baseline, valid annotation and uncertainty."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3
from zhuomo.ai.providers import verify_provider
from zhuomo.ai.semantic import build_circuit_summary
from zhuomo.cli import main
from zhuomo.eda.eprj3_parser import load_project_snapshot


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = create_synthetic_eprj3(Path(tmp.name), GoldenSpec("example", defects=[
            {"type": "critical_ref_gnd"}, {"type": "silkscreen_overlap"}]))

    def test_offline_html_shows_removed_warning_without_leaking_path_or_markup(self):
        output = self.board.parent / "check.html"
        semantic = self.board.parent / "input.json"
        semantic.write_text(json.dumps(dict(critical_nets=[], decoupling_pairs={},
            power_rail_min_width_mm={}, notes=["</script><bad>"])))
        with redirect_stdout(io.StringIO()) as stream:
            code = main(["check", str(self.board), "--html", str(output), "--semantic", str(semantic),
                         "--json", "--offline-supply", "--no-doctor"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stream.getvalue())["stats"]["total_findings"], 1)
        html = output.read_text(encoding="utf8")
        self.assertIn("ELEC_CRITICAL_REF_GND", html)
        self.assertIn("MFG_SILKSCREEN_OVERLAP", html)
        self.assertIn("仅静态", html)
        self.assertIn("<svg", html)
        self.assertNotIn("<bad>", html)
        self.assertNotIn(str(self.board.parent), html)

    def test_golden_counts_duplicate_rule_instances_and_all_twelve_rules(self):
        from tests.golden.generator import evaluate_golden_suite
        result = evaluate_golden_suite(self.board.parent)
        self.assertEqual(result.get("covered_rules"), 12)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (15, 0, 0))
        self.assertTrue(result["all_exact_match"])

    def test_powershell_bom_input(self):
        from zhuomo.ai.semantic import load_semantic_payload

        data = dict(critical_nets=["USB_DP"], decoupling_pairs={}, power_rail_min_width_mm={})
        with patch("sys.stdin", io.StringIO(chr(0xfeff) + json.dumps(data))):
            ctx = load_semantic_payload("-", load_project_snapshot(self.board))
        self.assertEqual(ctx.critical_nets, ["USB_DP"])

    def test_json_transport_alone_is_not_provider_verification(self):
        snapshot = load_project_snapshot(self.board)
        summary = build_circuit_summary(snapshot)
        valid = dict(critical_nets=["USB_DP"], decoupling_pairs={"C1": "U1"}, power_rail_min_width_mm={})
        for payload, ok in [({}, False), (dict(valid, critical_nets=["UNKNOWN"]), False), (valid, True)]:
            with self.subTest(payload=payload), patch.dict(os.environ, DEEPSEEK_API_KEY="test"), \
                    patch("zhuomo.ai.providers.OpenAICompatClient.chat_json", return_value=payload):
                record = verify_provider("deepseek", summary)
                self.assertEqual(record["ok"], ok)
                self.assertTrue(record["transport_ok"])
