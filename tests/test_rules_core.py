"""Unit tests for all 12 rules, exact boundary thresholds, YAML overrides, and AI vs static context."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.ai.nl_config import generate_nl_override, validate_override_dict
from zhuomo.ai.semantic import build_static_semantic_context
from zhuomo.eda.eprj3_parser import load_project_snapshot
from zhuomo.models import SemanticContext
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config


class RulesCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()
        self.engine = RuleEngine(self.cfg, supply_client=self.client)

    def _run_spec(self, tmp: str, spec: GoldenSpec, semantic: SemanticContext | None = None) -> set[str]:
        proj = create_synthetic_eprj3(Path(tmp), spec)
        snap = load_project_snapshot(proj)
        rep = self.engine.run(snap, semantic=semantic)
        return {f.rule_id for f in rep.findings}

    def test_clean_board_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            found = self._run_spec(tmp, GoldenSpec(name="clean", layer_count=4, component_count=8))
            self.assertEqual(found, set())

    def test_via_to_edge_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn(
                "MFG_VIA_TO_EDGE",
                self._run_spec(tmp, GoldenSpec(name="via029", defects=[{"type": "via_to_edge", "clearance_mm": 0.29}])),
            )
            self.assertNotIn(
                "MFG_VIA_TO_EDGE",
                self._run_spec(tmp, GoldenSpec(name="via030", defects=[{"type": "via_to_edge", "clearance_mm": 0.30}])),
            )
            self.assertNotIn(
                "MFG_VIA_TO_EDGE",
                self._run_spec(tmp, GoldenSpec(name="via031", defects=[{"type": "via_to_edge", "clearance_mm": 0.31}])),
            )

    def test_pad_spacing_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn(
                "MFG_PAD_SPACING",
                self._run_spec(tmp, GoldenSpec(name="pad029", defects=[{"type": "pad_spacing", "spacing_mm": 0.29}])),
            )
            self.assertNotIn(
                "MFG_PAD_SPACING",
                self._run_spec(tmp, GoldenSpec(name="pad030", defects=[{"type": "pad_spacing", "spacing_mm": 0.30}])),
            )
            self.assertNotIn(
                "MFG_PAD_SPACING",
                self._run_spec(tmp, GoldenSpec(name="pad031", defects=[{"type": "pad_spacing", "spacing_mm": 0.31}])),
            )

    def test_all_twelve_rules_detect_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            found_a = self._run_spec(
                tmp,
                GoldenSpec(
                    name="all_a",
                    defects=[
                        {"type": "silkscreen_overlap"},
                        {"type": "via_to_edge", "clearance_mm": 0.20},
                        {"type": "pad_spacing", "spacing_mm": 0.20},
                        {"type": "board_outline_open", "gap_mm": 0.5},
                        {"type": "missing_lcsc"},
                        {"type": "dangling_net"},
                    ],
                ),
            )
            self.assertEqual(
                found_a,
                {
                    "MFG_SILKSCREEN_OVERLAP",
                    "MFG_VIA_TO_EDGE",
                    "MFG_PAD_SPACING",
                    "MFG_BOARD_OUTLINE_OPEN",
                    "SUP_MISSING_LCSC",
                    "ELEC_DANGLING_NET",
                },
            )

            found_b = self._run_spec(
                tmp,
                GoldenSpec(
                    name="all_b",
                    defects=[
                        {"type": "out_of_stock"},
                        {"type": "power_trace_width", "width_mm": 0.20},
                        {"type": "critical_ref_gnd"},
                        {"type": "decoupling_distance"},
                    ],
                ),
                semantic=SemanticContext(
                    critical_nets=["USB_DP"],
                    decoupling_pairs={"C1": "U1"},
                    power_rail_min_width_mm={"VCC": 0.50},
                    source="ai",
                ),
            )
            self.assertEqual(
                found_b,
                {
                    "SUP_OUT_OF_STOCK",
                    "ELEC_POWER_TRACE_WIDTH",
                    "ELEC_CRITICAL_REF_GND",
                    "ELEC_DECOUPLING_DISTANCE",
                },
            )

            found_c = self._run_spec(
                tmp,
                GoldenSpec(name="all_c", defects=[{"type": "eol_part"}, {"type": "footprint_mismatch"}]),
            )
            self.assertEqual(found_c, {"SUP_EOL_PART", "SUP_FOOTPRINT_MISMATCH"})

    def test_yaml_override_and_ai_vs_static_behavior(self) -> None:
        override = generate_nl_override("四层板，过孔离板边 0.4mm")
        merged = load_rules_config(override_dict=override)
        self.assertEqual(merged["rules"]["MFG_VIA_TO_EDGE"]["min_distance_mm"], 0.4)

        with self.assertRaises(ValueError):
            validate_override_dict({"rules": {"UNKNOWN_RULE": {"foo": 1}}})

        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="sem", defects=[{"type": "power_trace_width", "width_mm": 0.30}]),
            )
            snap = load_project_snapshot(proj)
            static_sem = build_static_semantic_context(snap, self.cfg)
            self.assertEqual(static_sem.source, "static")
            self.assertIn("ELEC_POWER_TRACE_WIDTH", {f.rule_id for f in self.engine.run(snap, semantic=static_sem).findings})
            ai_sem = SemanticContext(power_rail_min_width_mm={"VCC": 0.25}, source="ai")
            self.assertNotIn("ELEC_POWER_TRACE_WIDTH", {f.rule_id for f in self.engine.run(snap, semantic=ai_sem).findings})


if __name__ == "__main__":
    unittest.main()
