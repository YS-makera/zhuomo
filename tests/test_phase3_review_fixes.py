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


class PadSpacingTests(unittest.TestCase):
    def test_only_known_identical_pad_nets_are_exempt(self):
        from zhuomo.rules.manufacturing import PadSpacingRule

        for left, right, count in [(" ", " ", 1), ("\t\u3000", "\t\u3000", 1), ("", "", 1),
                                   ("N", " N ", 1), ("N", "M", 1), ("N", "N", 0)]:
            with self.subTest(left=left, right=right), tempfile.TemporaryDirectory() as tmp:
                records = [format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1"))]
                for i, net in enumerate((left, right)):
                    records.append(format_log_line("PAD", f"p{i}", i + 2, dict(
                        componentId=f"c{i}", layerId=1, netName=net, x=100 + 16 * i, y=100,
                        width=12, height=12, shape="ROUND")))
                snap = load_project_snapshot(_write_project(tmp, records))
                findings = PadSpacingRule().check(snap, {}, SemanticContext())
                self.assertEqual(len(findings), count)
                if count:
                    self.assertEqual(findings[0].metadata["spacing_mm"], 0.1016)


class RobustPathTests(unittest.TestCase):
    def test_truncated_paths_do_not_raise(self) -> None:
        self.assertEqual(_parse_poly_paths([0, 0, "ARC", 90, 1]), [[(0.0, 0.0)]])
        self.assertEqual(_parse_poly_paths([0, 0, "L", 2]), [[(0.0, 0.0)]])

    def test_missing_argument_before_command_is_reported_without_partial_outline(self):
        for path in ([0, 0, "ARC", 90, 1, "L", 2, 3], [0, 0, "L", 1, "ARC", 90, 2, 3],
                     [0, 0, "L", 10, 10, "ARC", 90, 1], ["R", 0, None, 3, 4]):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                records = [
                    format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
                    format_log_line("POLY", "bad", 2, {"layerId": 11, "path": path}),
                ]
                snap = load_project_snapshot(_write_project(tmp, records))
                self.assertFalse(snap.outlines)
                self.assertTrue(snap.outline_write_block)
                self.assertTrue(any("bad" in item for item in snap.parse_notes))

    def test_outline_dependency_follows_rule_declaration(self):
        from zhuomo.rules.base import RuleEngine
        from zhuomo.rules.manufacturing import BoardOutlineOpenRule

        class NewOutlineRule(BoardOutlineOpenRule):
            rule_id = "TEST_OUTLINE"

        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("LINE", "gap", 2, dict(layerId=11, startX=0, startY=0, endX=20, endY=0)),
        ]
        engine = RuleEngine({"rules": {"TEST_OUTLINE": {"auto_fixable": True}}}, rules=[NewOutlineRule()])
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = load_project_snapshot(_write_project(tmp, records))
            normal, = engine.run(snapshot).findings
            self.assertTrue(normal.fixable)
            self.assertIn("板框未闭合", normal.message)
            snapshot.outline_incomplete = True
            partial, = engine.run(snapshot).findings
            self.assertFalse(partial.fixable)
            self.assertTrue(partial.metadata["pending"])

    def test_partial_outline_keeps_read_only_checks_but_blocks_geometry_writes(self):
        from zhuomo.rules.base import RuleEngine
        from zhuomo.rules.config import load_rules_config
        from zhuomo.fixer.engine import FixEngine

        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "good", 2, dict(layerId=11, path=["R", 0, 400, 400, 400, 0, 0])),
            format_log_line("POLY", "bad", 3, dict(layerId=11, path=[0, 0, "ARC", 90, 1])),
            format_log_line("VIA", "v", 4, dict(netName="N", centerX=60, centerY=8,
                                               viaDiameter=12, holeDiameter=6)),
            format_log_line("LINE", "gap", 5, dict(layerId=11, startX=200, startY=50, endX=220, endY=50)),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            project = _write_project(tmp, records)
            snapshot = load_project_snapshot(project)
            self.assertEqual({seg.id for seg in snapshot.outlines}, {"good", "gap"})
            rules = {"MFG_VIA_TO_EDGE", "MFG_BOARD_OUTLINE_OPEN"}
            cfg = load_rules_config()
            check = RuleEngine(cfg).run(snapshot, only_rules=rules)
            self.assertEqual({f.rule_id for f in check.findings}, rules)
            self.assertTrue(all(not f.fixable and f.metadata["pending"] for f in check.findings))
            self.assertTrue(any("bad" in item for item in check.review_items))
            opening = next(f for f in check.findings if f.rule_id == "MFG_BOARD_OUTLINE_OPEN")
            self.assertIn("板框解析不完整", opening.message)
            self.assertIn("可能由缺段造成", opening.message)
            original = snapshot.pcb_file.read_bytes()
            for apply in (False, True):
                fix = FixEngine(cfg).run(project, apply=apply, only_rules=rules)
                self.assertFalse(fix.applied)
                self.assertFalse(any(op.status in ("planned", "applied") for op in fix.operations))
                self.assertEqual(snapshot.pcb_file.read_bytes(), original)

    def test_partial_nested_outline_preserves_good_ring_and_checks_fill_bounds(self):
        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "mixed", 2, dict(layerId=11, path=[
                ["R", 0, 100, 100, 100], [0, 0, "ARC", 90, 1]])),
            format_log_line("POUR", "p", 3, dict(layerId=2, netName="GND", path=["R", 0, 100, 100, 100])),
            format_log_line("POURED", '["POURED","p"]', 4, {
                "pourFill": [{"fill": True, "path": [["R", 0, 100, 100, 100]]}]}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        self.assertEqual(len(snap.outlines), 1)
        self.assertTrue(snap.outline_write_block)
        self.assertTrue(snap.pours[0].geometry_suspect)

    def test_broken_hole_cannot_turn_into_solid_ground(self):
        records = [
            format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
            format_log_line("POUR", "p", 2, dict(layerId=2, netName="GND", path=["R", 0, 100, 100, 100])),
            format_log_line("POURED", '["POURED","p"]', 3, {
                "pourFill": [{"fill": True, "path": [["R", 0, 10, 10, 10], [2, 3, "L", 2]]}]}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap = load_project_snapshot(_write_project(tmp, records))
        self.assertTrue(snap.parse_notes)
        self.assertTrue(snap.pours[0].geometry_suspect)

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

    def test_incomplete_stack_cannot_clear_reference_from_far_layer(self):
        for stack in ([], [1, 2], [1, 15, 15, 2], [1, 16, 2]):
            with self.subTest(stack=stack):
                snap = self._snap()
                snap.copper_stack = stack
                snap.pours = [
                    CopperPourInfo("near", "GND", 15, [(0, 0), (.4, 0), (.4, 1), (0, 1)]),
                    CopperPourInfo("far", "GND", 2, [(0, 0), (2, 0), (2, 1), (0, 1)]),
                ]
                findings = self.rule.check(snap, self.cfg, self.sem)
                self.assertEqual(len(findings), 1)
                self.assertTrue(findings[0].metadata["pending"])
                self.assertNotIn("coverage", findings[0].metadata)

    def test_inner_copper_with_only_outer_stack_is_pending(self):
        snap = self._snap()
        snap.copper_stack = [1, 2]
        snap.layer_count = 2
        snap.pours = [
            CopperPourInfo("inner", "GND", 15, [(0, 0), (.4, 0), (.4, 1), (0, 1)]),
            CopperPourInfo("far", "GND", 2, [(0, 0), (2, 0), (2, 1), (0, 1)]),
        ]
        findings = self.rule.check(snap, self.cfg, self.sem)
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0].metadata["pending"])

    def test_duplicate_or_missing_physical_order_is_reported(self):
        for positions in ([0, 1, 1, 3], [0, None, 2, 3]):
            records = [format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"})]
            for lid, z in zip([1, 15, 16, 2], positions):
                records.append(format_log_line("LAYER_PHYS", f"layer{lid}", lid + 2,
                                               dict(layerId=lid, zIndex=z)))
            with tempfile.TemporaryDirectory() as tmp:
                snap = load_project_snapshot(_write_project(tmp, records))
            self.assertEqual(snap.layer_count, 4)
            self.assertFalse(snap.copper_stack)
            self.assertTrue(snap.parse_notes)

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
