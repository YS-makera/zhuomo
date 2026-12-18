"""Regression cases for decoupling evidence, review and summary coverage."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.ai.providers import verify_provider
from zhuomo.ai.semantic import build_circuit_summary, validate_semantic_payload
from zhuomo.cli import main
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.models import BoardSnapshot, ComponentInfo, PadInfo
from zhuomo.reporting.formatter import format_check_report
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config


def payload(pairs):
    return dict(critical_nets=[], decoupling_pairs=pairs, power_rail_min_width_mm={})


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.board = BoardSnapshot(Path("."), nets=["TMR", "VBUS", "GND", "LOCAL"])
        for ref in ["C1", "C3", "U1", "R4", "C9", "U2"]:
            self.board.components.append(ComponentInfo(ref, ref, "", 0, 0))

        def pin(ref, num, net, x, name=""):
            pad = PadInfo(ref+num, ref, ref, num, x, 0, .4, .4, net_name=net)
            pad.pin_name = name
            self.board.pads.append(pad)

        pin("C1", "1", "VBUS", 0)
        pin("C1", "2", "GND", 1)
        pin("U1", "4", "VBUS", 9, "VCC")
        pin("U1", "8", "VBUS", 2, "CE")
        pin("C3", "1", "TMR", 15)
        pin("C3", "2", "GND", 16)
        pin("U1", "2", "TMR", 6, "TRIG")
        pin("R4", "1", "VBUS", 20)
        pin("U2", "1", "LOCAL", 30, "VDD")
        pin("C9", "1", "LOCAL", 40)
        pin("C9", "2", "GND", 41)
        self.engine = RuleEngine(load_rules_config(), supply_client=default_test_supply_client())

    def review(self, pairs):
        ctx = validate_semantic_payload(payload(pairs), set(self.board.nets),
                                        {c.designator for c in self.board.components},
                                        snapshot=self.board, source="host-agent")
        return self.engine.run(self.board, semantic=ctx, only_rules={"ELEC_DECOUPLING_DISTANCE"})

    def test_timer_and_resistor_pairs_rejected_with_reasons(self):
        report = self.review({"C3": "U1", "C1": "R4"})
        self.assertEqual(report.semantic_context.decoupling_pairs, {})
        self.assertTrue(report.semantic_degraded)
        self.assertFalse(report.findings)
        text = format_check_report(report)
        self.assertIn("TMR", text)
        self.assertIn("R4", text)
        self.assertNotIn("未发现问题", text)

    def test_measure_supply_pin_not_nearest_enable(self):
        report = self.review({"C1": "U1"})
        self.assertEqual(len(report.findings), 1)
        f = report.findings[0]
        self.assertEqual(f.metadata["distance_mm"], 9)
        self.assertIn("VCC", f.message)
        self.assertIn("VBUS", f.message)

    def test_named_power_pin_supports_nonstandard_rail_and_reason(self):
        report = self.review([dict(capacitor="C9", target="U2", power_net="LOCAL",
                                   target_pin="VDD", reason="自定义供电网")])
        self.assertEqual(report.semantic_context.decoupling_pairs, {"C9": "U2"})
        self.assertIn("自定义供电网", format_check_report(report))

    def test_complete_empty_list_is_explicit_but_incomplete_payload_falls_back(self):
        self.assertFalse(self.review([]).semantic_degraded)
        self.assertFalse(self.review([]).findings)
        ctx = validate_semantic_payload({"decoupling_pairs": []}, set(self.board.nets), set(), snapshot=self.board)
        self.assertIn("decoupling_pairs", ctx.invalidated_fields)

    def test_signal_and_ground_are_not_power_rails(self):
        data = payload({})
        data["power_rail_min_width_mm"] = dict(TMR=.4, GND=.4, VBUS=.5, LOCAL=.3)
        ctx = validate_semantic_payload(data, set(self.board.nets), set(), snapshot=self.board)
        self.assertEqual(ctx.power_rail_min_width_mm, dict(VBUS=.5, LOCAL=.3))
        self.assertEqual(ctx.dropped_count, 2)
        self.assertIn("TMR", str(ctx.review_items))

    def test_wrong_pin_or_rail_cannot_be_used(self):
        for pin, net in [("CE", "VBUS"), ("4", "LOCAL"), ("9", "VBUS")]:
            with self.subTest(pin=pin, net=net):
                r = self.review([dict(capacitor="C1", target="U1", power_net=net, target_pin=pin)])
                self.assertTrue(r.semantic_degraded)
                self.assertIn("C1", format_check_report(r))

    def test_partial_rejection_preserves_good_pair_and_reports_degradation(self):
        report = self.review({"C9": "U2", "C3": "U1"})
        self.assertEqual(report.semantic_context.decoupling_pairs, {"C9": "U2"})
        self.assertTrue(report.semantic_degraded)
        self.assertEqual(report.findings[0].metadata["source"], "host-agent")

    def test_static_chooses_supply_over_closer_reset_only_chip(self):
        for pad in self.board.pads:
            if pad.net_name == "VBUS":
                pad.net_name = "VCC"
        next(c for c in self.board.components if c.id == "U1").x_mm = 9
        self.board.pads.append(PadInfo("u2reset", "U2", "U2", "5", 2, 0, .4, .4,
                                       net_name="VCC", pin_name="RESET"))
        report = self.engine.run(self.board, only_rules={"ELEC_DECOUPLING_DISTANCE"})
        self.assertEqual([f.metadata["ic"] for f in report.findings], ["U1"])

    def test_same_components_different_power_pins_are_a_difference(self):
        self.board.pads.append(PadInfo("second", "U1", "U1", "7", 7, 0, .4, .4,
                                       net_name="VBUS", pin_name="VDD"))
        one = self.review([dict(capacitor="C1", target="U1", target_pin="4")])
        two = self.review([dict(capacitor="C1", target="U1", target_pin="7")])
        self.assertEqual([state for f, state in one.compared_findings(two)], ["仅语义", "仅静态"])

    def test_no_pin_names_is_an_estimate(self):
        for pad in self.board.pads:
            pad.pin_name = ""
        report = self.review({"C1": "U1"})
        self.assertIn("复核", format_check_report(report))
        self.assertIn("C1", str(report.to_dict()["review_items"]))

    def test_provider_validation_uses_same_evidence(self):
        with patch.dict(os.environ, DEEPSEEK_API_KEY="test"), patch(
            "zhuomo.ai.providers.OpenAICompatClient.chat_json", return_value=payload({"C3": "U1"})
        ):
            self.assertFalse(verify_provider("deepseek", build_circuit_summary(self.board))["ok"])

    def test_explicit_empty_can_no_longer_hide_baseline_in_json_or_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec("diff", defects=[{"type": "critical_ref_gnd"}]))
            for flags in (["--json"], []):
                with patch("sys.stdin", io.StringIO(json.dumps(payload({})))), redirect_stdout(io.StringIO()) as out:
                    main(["check", str(proj), "--semantic", "-", "--offline-supply", "--no-doctor", *flags])
                self.assertIn("仅静态", out.getvalue())
                if flags:
                    report = json.loads(out.getvalue())
                    self.assertEqual(report["findings"], [])
                    self.assertTrue(report["review_items"])

    def test_full_summary_by_default_in_cli_and_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec("large", component_count=305))
            with redirect_stdout(io.StringIO()) as out:
                main(["summary", str(proj), "--json"])
            self.assertEqual(len(json.loads(out.getvalue())["components"]), 305)
            self.assertFalse(build_circuit_summary(load_project_snapshot(proj))["truncated"])

    def test_pages_reassemble_without_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(Path(tmp), GoldenSpec("pages", component_count=215))
            refs = []
            for offset in (0, 100, 200):
                with redirect_stdout(io.StringIO()) as out:
                    main(["summary", str(proj), "--max-components", "100", "--offset", str(offset), "--json"])
                page = json.loads(out.getvalue())
                self.assertEqual(page["next_offset"], offset+100 if offset < 200 else None)
                refs.extend(c["designator"] for c in page["components"])
            self.assertEqual(len(set(refs)), 215)
            self.assertEqual(len(refs), 215)

    def test_skill_copy_drift_is_visible_in_doctor(self):
        with tempfile.TemporaryDirectory() as tmp, patch("zhuomo.cli.Path.home", return_value=Path(tmp)), \
                patch("zhuomo.cli.LcedaCliBridge.doctor", return_value={}):
            target = Path(tmp) / ".agents/skills/zhuomo"
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text("old")
            for expected in ("outdated", "current"):
                with redirect_stdout(io.StringIO()) as out:
                    main(["doctor", "--json"])
                self.assertEqual(json.loads(out.getvalue())["skills"]["agents"], expected)
                if expected == "outdated":
                    with redirect_stdout(io.StringIO()):
                        main(["skill", "install", "--target", str(target)])

    def test_symbol_pin_number_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pcb = root / "board.epcb2"
            records = [
                ("DOCHEAD","s",dict(docType="SYMBOL", uuid="s")),
                ("PIN","p",{}),
                ("ATTR","n",dict(parentId="p", key="Pin Number", value="4")),
                ("ATTR","v",dict(parentId="p", key="Pin Name", value="VCC")),
                ("DOCHEAD","d",dict(docType="DEVICE", uuid="d")),
                ("META","META",dict(attributes={"Symbol": "s"})),
                ("DOCHEAD","pcb",dict(docType="PCB", uuid="pcb")),
                ("COMPONENT","u",dict(x=10,y=10)),
                ("ATTR","ref",dict(parentId="u", key="Designator", value="U1")),
                ("ATTR","dev",dict(parentId="u", key="Device", value="d")),
                ("PAD","a",dict(componentId="u", num="4", netName="VBUS")),
            ]
            pcb.write_text("\n".join(format_log_line(t, i, k, b) for k,(t,i,b) in enumerate(records)))
            data = build_circuit_summary(load_project_snapshot(pcb))
            self.assertIn("VCC", str(data["components"][0]))
