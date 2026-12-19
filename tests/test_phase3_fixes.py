"""阶段三复核修复的回归：真实板框/覆铜几何、POURED 填充、内电层与电源名识别。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from zhuomo.ai.semantic import (
    _looks_like_supply_token,
    _supply_name,
    resolve_supply,
    validate_semantic_payload,
)
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.models import (
    BoardSnapshot,
    CopperPourInfo,
    SemanticContext,
    TrackInfo,
)
from zhuomo.rules.electrical import CriticalRefGndRule


def _write_project(tmp: str, records: list[str]) -> Path:
    proj = Path(tmp) / "p.eprj3"
    pcb_dir = Path(tmp) / "pcb"
    pcb_dir.mkdir(parents=True, exist_ok=True)
    (pcb_dir / "PCB1.epcb2").write_bytes(("\n".join(records) + "\n").encode("utf-8"))
    proj.write_text(json.dumps({"name": "p", "format": "folder"}), encoding="utf-8")
    return proj


class SupplyRecognitionTests(unittest.TestCase):
    def test_real_power_net_names_are_accepted(self) -> None:
        for name in ("AVDDH", "AVDDL", "DVDDL", "DVDDIO_2", "SVDDH", "SVDDL",
                     "PLLVDDL", "VDDL", "SVDD", "PLLVDD"):
            self.assertTrue(_looks_like_supply_token(name), msg=name)

    def test_controls_and_ground_are_not_mistaken_for_supply(self) -> None:
        for name in ("VDD_EN", "VDD_RESET", "AVDD_EN", "VCC_PG", "BAT_EN",
                     "RESET", "NRST", "EN", "SW", "LX", "SW_NODE", "FB", "INTR"):
            self.assertFalse(_looks_like_supply_token(name), msg=name)

    def test_supply_pin_name_and_width_input_use_extended_names(self) -> None:
        self.assertTrue(_supply_name({"name": "AVDDH"}))
        self.assertTrue(_supply_name({"name": "DVDDIO_2"}))
        info = resolve_supply({"AVDDH", "GND"}, [
            {"name": "AVDDH", "number": "65", "net": "AVDDH"},
            {"name": "LX", "number": "66", "net": "AVDDH"},
        ], "AVDDH", "65")
        self.assertEqual(info["power_net"], "AVDDH")

        snap = BoardSnapshot(project_path=Path("."), pcb_file=None, sch_files=[])
        ctx = validate_semantic_payload(
            {"critical_nets": [], "power_rail_min_width_mm": {"AVDDH": 0.6, "DVDDIO_2": 0.5}},
            {"AVDDH", "DVDDIO_2", "GND"},
            set(),
            summary={"components": [], "nets": ["AVDDH", "DVDDIO_2", "GND"], "truncated": False},
            source="host-agent",
        )
        self.assertEqual(ctx.power_rail_min_width_mm, {"AVDDH": 0.6, "DVDDIO_2": 0.5})


class CriticalRefGndGeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rule = CriticalRefGndRule()
        self.cfg = {"min_ref_coverage": 0.95}
        self.semantic = SemanticContext(
            critical_nets=["CLK"], source="host-agent",
        )

    def test_actual_pour_fill_takes_priority_over_boundary(self) -> None:
        snap = BoardSnapshot(project_path=Path("."), pcb_file=None, sch_files=[])
        snap.tracks.append(TrackInfo(id="t1", start_x_mm=0, start_y_mm=0.05,
                                     end_x_mm=1.0, end_y_mm=0.05, width_mm=0.2,
                                     layer_id=1, net_name="CLK"))
        snap.pours.append(CopperPourInfo(
            id="p1", net_name="GND", layer_id=2,
            points_mm=[(0, 0), (1, 0), (1, 0.1), (0, 0.1)],
            # 实际填充只有一条细边：覆盖率约 10%，低于 95%
            fill_polygons_mm=[[(0, 0), (0.1, 0), (0.1, 0.1), (0, 0.1)]],
        ))
        findings = self.rule.check(snap, self.cfg, self.semantic)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].metadata["reference_basis"], "filled")
        self.assertLess(findings[0].metadata["coverage"], 0.95)
        self.assertNotIn("按覆铜边界估算", findings[0].message)

    def test_boundary_only_is_marked_as_approximate(self) -> None:
        snap = BoardSnapshot(project_path=Path("."), pcb_file=None, sch_files=[])
        snap.tracks.append(TrackInfo(id="t1", start_x_mm=0, start_y_mm=0.05,
                                     end_x_mm=1.0, end_y_mm=0.05, width_mm=0.2,
                                     layer_id=1, net_name="CLK"))
        snap.pours.append(CopperPourInfo(
            id="p1", net_name="GND", layer_id=2,
            points_mm=[(0, 0), (0.5, 0), (0.5, 0.1), (0, 0.1)],
        ))
        findings = self.rule.check(snap, self.cfg, self.semantic)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].metadata["reference_basis"], "boundary")
        self.assertIn("按覆铜边界估算", findings[0].message)

    def test_fully_covered_track_has_no_finding(self) -> None:
        snap = BoardSnapshot(project_path=Path("."), pcb_file=None, sch_files=[])
        snap.tracks.append(TrackInfo(id="t1", start_x_mm=0, start_y_mm=0.05,
                                     end_x_mm=1.0, end_y_mm=0.05, width_mm=0.2,
                                     layer_id=1, net_name="CLK"))
        snap.pours.append(CopperPourInfo(
            id="p1", net_name="GND", layer_id=2,
            points_mm=[(0, 0), (1.2, 0), (1.2, 0.1), (0, 0.1)],
            fill_polygons_mm=[[(0, 0), (1.2, 0), (1.2, 0.1), (0, 0.1)]],
        ))
        self.assertEqual(self.rule.check(snap, self.cfg, self.semantic), [])


class InnerPlaneFillTests(unittest.TestCase):
    def test_layer_fill_becomes_pour_with_net_and_polygons(self) -> None:
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("LAYER_FILL", json.dumps(["LAYER_FILL", 15]), 2, {
                "fill": [{"id": "f1", "netName": "GND",
                          "path": [[[10, 10, "L", 10, 90, 90, 90, 90, 10, 10, 10]]]}],
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        inner = [p for p in snap.pours if p.layer_id == 15]
        self.assertEqual(len(inner), 1)
        self.assertEqual(inner[0].net_name, "GND")
        self.assertTrue(inner[0].fill_polygons_mm)


if __name__ == "__main__":
    unittest.main()
