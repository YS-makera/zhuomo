"""阶段三复审修复的回归：内电层角度倍率/挖空、相邻参考层、截断路径与独立圆弧。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from shapely.geometry import Polygon

from zhuomo.eda.eprj3_parser import (
    _parse_poly_paths,
    format_log_line,
    load_project_snapshot,
)
from zhuomo.models import (
    BoardSnapshot,
    CopperPourInfo,
    SemanticContext,
    TrackInfo,
)
from zhuomo.rules.electrical import CriticalRefGndRule, _shape_geometry


def _write_project(tmp: str, records: list[str]) -> Path:
    proj = Path(tmp) / "p.eprj3"
    pcb_dir = Path(tmp) / "pcb"
    pcb_dir.mkdir(parents=True, exist_ok=True)
    (pcb_dir / "PCB1.epcb2").write_bytes(("\n".join(records) + "\n").encode("utf-8"))
    proj.write_text(json.dumps({"name": "p", "format": "folder"}), encoding="utf-8")
    return proj


class RobustPathTests(unittest.TestCase):
    def test_truncated_paths_do_not_raise(self) -> None:
        self.assertEqual(_parse_poly_paths([0, 0, "ARC", 90, 1]), [[(0.0, 0.0)]])
        self.assertEqual(_parse_poly_paths([0, 0, "L", 2]), [[(0.0, 0.0)]])

    def test_standalone_arc_becomes_polyline_track(self) -> None:
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("ARC", "a1", 2, {
                "netName": "D-", "layerId": 1, "width": 10,
                "startX": 100, "startY": 0, "endX": 0, "endY": 100, "angle": 90, "arcType": "DOT",
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        arc = next(t for t in snap.tracks if t.id == "a1")
        self.assertGreater(len(arc.points_mm), 3)
        # 逆时针：中点应在 (70.7, 70.7) mil 附近
        mid = arc.points_mm[len(arc.points_mm) // 2]
        self.assertAlmostEqual(mid[0], 70.7107 * 0.0254, delta=0.05)
        self.assertAlmostEqual(mid[1], 70.7107 * 0.0254, delta=0.05)


class FillHoleAndScaleTests(unittest.TestCase):
    def test_layer_fill_arc_angle_is_tenths_of_degree(self) -> None:
        """LAYER_FILL 的 ARC 角度 1800 表示 180°，不是 1800°。"""
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("LAYER_FILL", json.dumps(["LAYER_FILL", 15]), 2, {
                "fill": [{"id": "f1", "netName": "GND",
                          "path": [[0, 0, "L", 100, 0, "ARC", 1800, 0, 0]]}],
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        shape = snap.pours[0].fill_shapes_mm[0][0]
        ys = [p[1] for p in shape]
        # 半径 50mil=1.27mm 的半圆，最高点约 1.27mm
        self.assertAlmostEqual(max(ys), 1.27, delta=0.05)
        self.assertLess(max(p[0] for p in shape), 2.6)

    def test_odd_even_hole_is_cut_from_shape(self) -> None:
        outer = [(0, 0), (2, 0), (2, 1), (0, 1)]
        hole = [(0.4, 0), (0.6, 0), (0.6, 1), (0.4, 1)]
        geom = _shape_geometry([outer, hole])
        self.assertAlmostEqual(geom.area, 2.0 - 0.2, places=6)

    def test_poured_stroke_entries_are_ignored(self) -> None:
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("POUR", "e1", 2, {
                "netName": "GND", "layerId": 1,
                "path": [["R", 0, 1000, 1000, 1000, 0, 0]],
            }),
            format_log_line("POURED", json.dumps(["POURED", "e1"]), 3, {
                "pourFill": [
                    {"id": "f1", "fill": False, "strokeWidth": 1,
                     "path": [[[10, 10, "L", 10, 90, 90, 90, 90, 10, 10, 10]]]},
                ],
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        pour = next(p for p in snap.pours if p.id == "e1")
        self.assertEqual(pour.fill_shapes_mm, [])

    def test_fill_outside_board_is_marked_suspect(self) -> None:
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("POLY", "o1", 2, {
                "polyType": "BOARD_OUTLINE", "layerId": 11,
                "path": ["R", 0, 0, 1000, 1000, 0, 0],
            }),
            format_log_line("POUR", "p1", 3, {
                "netName": "GND", "layerId": 1,
                "path": [["R", 0, 1000, 1000, 1000, 0, 0]],
            }),
            format_log_line("POURED", json.dumps(["POURED", "p1"]), 4, {
                "pourFill": [{"id": "f1", "fill": True, "strokeWidth": 0,
                              "path": [[[0, 100, "L", 0, 1100, 1000, 1100, 1000, 100, 0, 100]]]}],
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        suspect = [p for p in snap.pours if p.id == "p1"][0]
        self.assertTrue(suspect.geometry_suspect)
        self.assertTrue(snap.parse_notes)


class AdjacentReferenceLayerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rule = CriticalRefGndRule()
        self.cfg = {"min_ref_coverage": 0.95}
        self.sem = SemanticContext(critical_nets=["CLK"], source="host-agent")

    def _snap(self) -> BoardSnapshot:
        snap = BoardSnapshot(project_path=Path("."), pcb_file=None, sch_files=[],
                             layer_count=4, copper_stack=[1, 15, 16, 2])
        snap.tracks.append(TrackInfo(id="t1", start_x_mm=0, start_y_mm=0.5,
                                     end_x_mm=1.0, end_y_mm=0.5, width_mm=0.2,
                                     layer_id=1, net_name="CLK"))
        return snap

    def test_far_layer_complete_does_not_mask_adjacent_slot(self) -> None:
        snap = self._snap()
        # 邻层 15 有 GND，但只盖住 x=0..0.4 的缺口槽
        snap.pours.append(CopperPourInfo(
            id="p15", net_name="GND", layer_id=15,
            points_mm=[(0, 0), (0.4, 0), (0.4, 1), (0, 1)],
            fill_shapes_mm=[[[(0, 0), (0.4, 0), (0.4, 1), (0, 1)]]],
        ))
        # 远层 2 完整覆盖
        snap.pours.append(CopperPourInfo(
            id="p2", net_name="GND", layer_id=2,
            points_mm=[(0, 0), (2, 0), (2, 1), (0, 1)],
            fill_shapes_mm=[[[(0, 0), (2, 0), (2, 1), (0, 1)]]],
        ))
        findings = self.rule.check(snap, self.cfg, self.sem)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].metadata["reference_layers"], [15])
        self.assertAlmostEqual(findings[0].metadata["coverage"], 0.4, places=3)

    def test_missing_adjacent_gnd_is_reported(self) -> None:
        snap = self._snap()
        snap.pours.append(CopperPourInfo(
            id="p2", net_name="GND", layer_id=2,
            points_mm=[(0, 0), (2, 0), (2, 1), (0, 1)],
            fill_shapes_mm=[[[(0, 0), (2, 0), (2, 1), (0, 1)]]],
        ))
        findings = self.rule.check(snap, self.cfg, self.sem)
        self.assertEqual(len(findings), 1)
        self.assertIn("邻层缺少 GND", findings[0].message)
        self.assertEqual(findings[0].metadata["neighbor_layers"], [15])


if __name__ == "__main__":
    unittest.main()
