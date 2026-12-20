"""过孔内移只允许可跟随的直线端点，写后须保留原接触。"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.golden.generator import default_test_supply_client
from tests.test_phase3_review_fixes import _write_project
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.fixer.engine import FixEngine, _follower_contacts, _via_contacts, _via_copper_contacts
from zhuomo.models import SemanticContext
from zhuomo.rules.config import load_rules_config
from zhuomo.rules.electrical import DanglingNetRule


class ViaContactTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.fixer = FixEngine(load_rules_config(), default_test_supply_client())

    def board(self, kind=None, **geometry):
        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "b", 2, dict(layerId=11, path=["R", 0, 400, 400, 400, 0, 0])),
            format_log_line("VIA", "v", 3, dict(netName="N", centerX=8, centerY=200,
                                               viaDiameter=12, holeDiameter=6)),
            format_log_line("LINE", "l", 4, dict(layerId=2, netName="N", width=4,
                                                 startX=8, startY=200, endX=150, endY=200)),
        ]
        if kind:
            records.append(format_log_line(kind, "a", 5, dict(
                layerId=1, netName="N", width=4, startY=180, endY=220, **geometry)))
        return _write_project(str(self.root), records)

    def branch_board(self, kind, layer=1, *, straight=False, net="N", main_net="N", offset=0, branch_dy=-20):
        # y=8 + (140-60)/4=28 mil, so the branch touches the trace before the via moves.
        x = 200 if straight else 140
        y = (8 if straight else 28) + offset
        if kind == "PAD":
            branch = dict(x=x, y=y, width=8, height=8, shape="ROUND", padNumber="1")
        else:
            branch = dict(startX=x, startY=y, endX=x, endY=y + branch_dy, width=4)
            if kind == "ARC":
                branch.update(arcType="DOT", angle=45)
        return _write_project(str(self.root), [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "b", 2, dict(layerId=11, path=["R", 0, 400, 400, 400, 0, 0])),
            format_log_line("VIA", "v", 3, dict(netName=main_net, centerX=60, centerY=8,
                                               viaDiameter=12, holeDiameter=6)),
            format_log_line("LINE", "long", 4, dict(layerId=1, netName=main_net, width=4,
                                                    startX=60, startY=8, endX=340, endY=8 if straight else 78)),
            format_log_line(kind, "branch", 5, dict(layerId=layer, netName=net, **branch)),
        ])

    def obstacle_board(self, kind, *, net="M", layer=1, attached=True, y=39):
        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "b", 2, dict(layerId=11, path=["R", 0, 400, 400, 400, 0, 0])),
            format_log_line("VIA", "v", 3, dict(netName="N", centerX=60, centerY=8,
                                                viaDiameter=12, holeDiameter=6)),
        ]
        if attached:
            records.append(format_log_line("LINE", "long", 4, dict(
                layerId=1, netName="N", width=4, startX=60, startY=8, endX=340, endY=78)))
        if kind == "VIA":
            records.append(format_log_line("VIA", "w", 5, dict(
                netName=net, centerX=120, centerY=y, viaDiameter=12, holeDiameter=6)))
        else:
            # POUR uses mil, POURED uses 10 mil. A via spans the stack even with no follower.
            x, top, height = (115, y + 7, 12) if attached else (55, 34, 10)
            boundary = ["R", x, top, 10, height]
            path = ["R", x / 10, top / 10, 1, height / 10]
            if kind == "HOLE":
                boundary = ["R", 20, 70, 80, 70]
                path = [["R", 2, 7, 8, 7], ["R", 4, 4, 4, 3.95]]
            if kind == "BROKEN":
                boundary = [55, 34, "L", 65]
            records.append(format_log_line("POUR", "p", 5, dict(layerId=layer, netName=net, path=boundary)))
            if kind != "BOUNDARY":
                records.append(format_log_line("POURED", '["POURED","p"]', 6, dict(
                    pourFill=[dict(fill=True, path=path)])))
        return _write_project(str(self.root), records)

    def test_follower_avoids_foreign_and_unknown_vias_and_fills(self):
        for kind, attached, layer, expected in [
            ("VIA", True, 1, "过孔 w"), ("POUR", True, 1, "铺铜 p"),
            ("POUR", False, 2, "铺铜 p"), ("BOUNDARY", False, 1, "铺铜 p"),
            ("BROKEN", False, 1, "铺铜 p"),
        ]:
            for net in ("M", "", " "):
                with self.subTest(kind=kind, attached=attached, net=net):
                    project = self.obstacle_board(kind, net=net, layer=layer, attached=attached)
                    pcb = self.root / "pcb/PCB1.epcb2"
                    original = pcb.read_bytes()
                    for apply in (False, True):
                        report = self.fixer.run(project, apply=apply, only_rules={"MFG_VIA_TO_EDGE"})
                        self.assertEqual([op.status for op in report.operations], ["skipped"])
                        self.assertIn(expected, report.operations[0].reason)
                        self.assertFalse(report.applied)
                        self.assertEqual(pcb.read_bytes(), original)

    def test_through_via_preserves_inner_plane_and_checks_bad_fill(self):
        for net, path, reason in [
            ("M", ["R", 55, 34, 10, 10], "异网"),
            ("N", ["R", 55, 11, 10, 8], "失去接触"),
            ("M", [55, 34, "L", 65], "几何待核"),
        ]:
            with self.subTest(net=net, path=path):
                project = self.obstacle_board("HOLE", attached=False)
                pcb = self.root / "pcb/PCB1.epcb2"
                with pcb.open("a", encoding="utf8") as out:
                    print(format_log_line("LAYER_FILL", '["LAYER_FILL",15]', 7, dict(
                        fill=[dict(netName=net, path=path)])), file=out)
                original = pcb.read_bytes()
                report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertEqual(report.operations[0].status, "skipped")
                self.assertIn("第 15 层", report.operations[0].reason)
                self.assertIn(reason, report.operations[0].reason)
                self.assertEqual(pcb.read_bytes(), original)

    def test_same_net_different_layer_and_fill_cutout_allow_move(self):
        for kind, options in [
            ("VIA", dict(net="N")), ("POUR", dict(net="N")),
            ("POUR", dict(layer=2)), ("HOLE", dict(attached=False)),
        ]:
            with self.subTest(kind=kind, options=options):
                project = self.obstacle_board(kind, **options)
                if kind == "HOLE":
                    self.assertEqual(len(load_project_snapshot(project).pours[0].fill_shapes_mm[0]), 2)
                report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.applied, report.operations)

    def test_write_corruption_creating_via_or_pour_contact_rolls_back(self):
        def rotate(kind, rid, ticket, body):
            if rid == "long":
                body = dict(body, endY=140)
            return format_log_line(kind, rid, ticket, body)

        for kind, expected in [("VIA", "过孔 w"), ("POUR", "铺铜 p")]:
            with self.subTest(kind=kind):
                project = self.obstacle_board(kind, y=49)
                pcb = self.root / "pcb/PCB1.epcb2"
                original = pcb.read_bytes()
                with patch("zhuomo.fixer.engine.format_log_line", side_effect=rotate):
                    report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.rolled_back, report.operations)
                self.assertIn(expected, report.rollback_reason)
                self.assertEqual(pcb.read_bytes(), original)

    def test_unknown_net_never_moves_via_or_deletes_branch(self):
        for name in (" ", "", "\t\u3000"):
            for anchored in (False, True):
                with self.subTest(name=name, anchored=anchored):
                    project = self.branch_board("LINE", main_net=name, net=name, offset=8, branch_dy=24)
                    pcb = self.root / "pcb/PCB1.epcb2"
                    if anchored:
                        with pcb.open("a", encoding="utf8") as out:
                            print(format_log_line("PAD", "anchor", 6, dict(
                                layerId=1, netName=name, x=140, y=60, width=8, height=8, shape="ROUND")), file=out)
                    original = pcb.read_bytes()
                    report = self.fixer.run(project, apply=True)
                    self.assertFalse(report.applied)
                    self.assertEqual([(op.action, op.status) for op in report.operations],
                                     [("move_via_inward", "skipped")])
                    self.assertIn("网络名未知", report.operations[0].reason)
                    self.assertEqual(pcb.read_bytes(), original)

    def test_unconfirmed_contact_is_not_same_net(self):
        for kind in ("LINE", "PAD"):
            for name, other in [("", ""), (" ", " "), ("N", " N "), ("N", "N")]:
                with self.subTest(kind=kind, name=name, other=other):
                    snapshot = load_project_snapshot(self.branch_board(kind, net=other, main_net=name))
                    same, foreign = _follower_contacts(snapshot, {"long"})
                    known = name == other == "N"
                    self.assertEqual((len(same), len(foreign)), (1, 0) if known else (0, 1))
                    same, foreign = _via_contacts(snapshot, {"v"}, set())
                    self.assertEqual((len(same), len(foreign)), (1, 0) if name == "N" else (0, 1))

    def test_rotation_preserves_tee_arc_and_pad_contacts_or_skips(self):
        for kind, layer in [("LINE", 1), ("ARC", 1), ("PAD", 1), ("PAD", 12)]:
            with self.subTest(kind=kind, layer=layer):
                project = self.branch_board(kind, layer)
                pcb = self.root / "pcb/PCB1.epcb2"
                before = pcb.read_bytes()
                for apply in (False, True):
                    for rules in (None, {"MFG_VIA_TO_EDGE"}):
                        report = self.fixer.run(project, apply=apply, only_rules=rules)
                        moves = [op for op in report.operations if op.action == "move_via_inward"]
                        self.assertEqual([op.status for op in moves], ["skipped"])
                        self.assertIn("branch", moves[0].reason)
                        self.assertEqual(pcb.read_bytes(), before)

    def test_unrelated_layer_does_not_block_rotation(self):
        for kind in ("PAD", "LINE"):
            with self.subTest(kind=kind):
                project = self.branch_board(kind, 2)
                report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.applied, report.rollback_reason)

    def test_rotating_into_foreign_pad_is_blocked(self):
        project = self.branch_board("PAD", net="VCC", offset=8)
        report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
        self.assertFalse(report.applied)
        self.assertEqual(report.operations[0].status, "skipped")

    def test_write_corruption_losing_tee_or_pad_restores_original(self):
        def detach(kind, rid, ticket, body):
            if rid == "long":
                body = dict(body, endY=80)
            return format_log_line(kind, rid, ticket, body)

        for kind in ("LINE", "PAD"):
            with self.subTest(kind=kind):
                project = self.branch_board(kind, straight=True, offset=4)
                # An upward move of the via normally keeps contact with this branch.
                pcb = self.root / "pcb/PCB1.epcb2"
                before = pcb.read_bytes()
                preview = self.fixer.run(project, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertEqual([op.status for op in preview.operations], ["planned"])
                with patch("zhuomo.fixer.engine.format_log_line", side_effect=detach):
                    report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.rolled_back, report.rollback_reason)
                self.assertIn("branch", report.rollback_reason)
                self.assertEqual(pcb.read_bytes(), before)

    def test_off_center_endpoint_explains_skip(self):
        project = self.board()
        pcb = self.root / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf8") as out:
            print(format_log_line("LINE", "offset", 7, dict(netName="N", layerId=1, width=4,
                                                            startX=14, startY=200, endX=80, endY=200)), file=out)
        report = self.fixer.run(project, only_rules={"MFG_VIA_TO_EDGE"})
        self.assertEqual(report.operations[0].status, "skipped")
        self.assertIn("中心", report.operations[0].reason)

    def test_via_touching_middle_is_not_moved_in_preview_or_apply(self):
        for kind, shape in [
            ("ARC", dict(startX=28, endX=28, angle=-180, arcType="DOT")),
            ("LINE", dict(startX=8, endX=8)),
            ("LINE", dict(startX=15, endX=15)),  # 仅铜箔边缘重叠
        ]:
            with self.subTest(kind=kind, shape=shape):
                project = self.board(kind, **shape)
                pcb = self.root / "pcb/PCB1.epcb2"
                original = pcb.read_bytes()
                for apply in (False, True):
                    report = self.fixer.run(project, apply=apply, only_rules={"MFG_VIA_TO_EDGE"})
                    self.assertEqual([op.status for op in report.operations], ["skipped"])
                    self.assertFalse(report.applied)
                    self.assertEqual(pcb.read_bytes(), original)

    def test_arc_at_via_is_not_offered_for_deletion(self):
        project = self.board("ARC", startX=28, endX=28, angle=-180, arcType="DOT")
        snapshot = load_project_snapshot(project)
        findings = DanglingNetRule().check(snapshot, {}, SemanticContext())
        self.assertFalse(any(f.fixable for f in findings if "a" in f.element_ids))

    def test_isolated_arc_is_diagnostic_only(self):
        project = self.board("ARC", startX=128, endX=128, angle=-180, arcType="DOT")
        findings = DanglingNetRule().check(load_project_snapshot(project), {}, SemanticContext())
        arc = next(f for f in findings if "a" in f.element_ids)
        self.assertFalse(arc.fixable)

    def test_follower_cannot_break_contact_with_stationary_via(self):
        project = self.board()
        pcb = self.root / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf8") as stream:
            print(format_log_line("VIA", "v2", 6, dict(netName="N", centerX=90, centerY=200,
                                                      viaDiameter=12, holeDiameter=6)), file=stream)
        original = pcb.read_bytes()

        def rotate_follower(kind, rid, ticket, body):
            if kind == "LINE" and rid == "l":
                body = dict(body, endY=300)
            return format_log_line(kind, rid, ticket, body)

        with patch("zhuomo.fixer.engine.format_log_line", side_effect=rotate_follower):
            report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
        self.assertTrue(report.rolled_back)
        self.assertIn("v2", report.rollback_reason)
        self.assertEqual(pcb.read_bytes(), original)

    def test_endpoint_can_follow(self):
        project = self.board()
        report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
        self.assertTrue(report.applied, report.rollback_reason)
        snap = load_project_snapshot(project)
        self.assertGreater(snap.vias[0].x_mm, 0.5)
        self.assertAlmostEqual(snap.vias[0].x_mm, snap.tracks[0].start_x_mm)

    def test_same_net_endpoint_detachment_rolls_back(self):
        project = self.board()
        pcb = self.root / "pcb/PCB1.epcb2"
        original = pcb.read_bytes()

        def disconnect(kind, rid, ticket, body):
            if kind == "LINE" and rid == "l":
                body = dict(body, startX=50)
            return format_log_line(kind, rid, ticket, body)

        with patch("zhuomo.fixer.engine.format_log_line", side_effect=disconnect):
            report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
        self.assertTrue(report.rolled_back)
        self.assertIn("接触", report.rollback_reason)
        self.assertEqual(pcb.read_bytes(), original)

    def via_neighbor_board(
        self, kind, *, net="N", wx=76.5, wy=6.5, layer=1, shape="ROUND",
        with_v_track=True, with_w_track=True,
    ):
        records = [
            format_log_line("DOCHEAD", "", 1, dict(docType="PCB", uuid="pcb1")),
            format_log_line("POLY", "b", 2, dict(layerId=11, path=["R", 0, 400, 400, 400, 0, 0])),
            format_log_line("VIA", "v", 3, dict(netName="N", centerX=60, centerY=12.5,
                                               viaDiameter=24, holeDiameter=12)),
        ]
        if with_v_track:
            records.append(format_log_line("LINE", "l1", 4, dict(
                layerId=1, netName="N", width=4, startX=60, startY=12.5, endX=60, endY=180)))
        if kind == "VIA":
            records.append(format_log_line("VIA", "w", 5, dict(
                netName=net, centerX=wx, centerY=wy, viaDiameter=12, holeDiameter=6)))
        else:
            records.append(format_log_line("PAD", "w", 5, dict(
                layerId=layer, netName=net, x=wx, y=wy, width=12, height=12, shape=shape, padNumber="1")))
        if with_w_track:
            w_track_layer = 1 if kind == "VIA" or layer == 12 else layer
            records.append(format_log_line("LINE", "l2", 6, dict(
                layerId=w_track_layer, netName=net, width=4, startX=wx, startY=wy, endX=230, endY=wy)))
        return _write_project(str(self.root), records)

    def test_via_touching_same_or_unknown_via_or_pad_is_skipped(self):
        cases = [
            ("VIA", dict(net="N"), "同网过孔 w"),
            ("PAD", dict(net="N", layer=1, shape="ROUND"), "同网焊盘 w"),
            ("PAD", dict(net="N", layer=2, shape="ROUND"), "同网焊盘 w"),
            ("PAD", dict(net="N", layer=12, shape="RECT", wx=77.5, wy=5.5), "同网焊盘 w"),
            ("VIA", dict(net=""), "未知网络过孔 w"),
            ("PAD", dict(net=" ", layer=1, shape="ROUND"), "未知网络焊盘 w"),
        ]
        for kind, opts, expected in cases:
            with self.subTest(kind=kind, opts=opts):
                project = self.via_neighbor_board(kind, **opts)
                pcb = self.root / "pcb/PCB1.epcb2"
                original = pcb.read_bytes()
                for apply in (False, True):
                    for rules in (None, {"MFG_VIA_TO_EDGE"}):
                        report = self.fixer.run(project, apply=apply, only_rules=rules)
                        moves = [op for op in report.operations if op.action == "move_via_inward"]
                        self.assertTrue(moves and all(op.status == "skipped" for op in moves))
                        v_op = next(op for op in moves if op.element_id == "v")
                        self.assertIn(expected, v_op.reason)
                        self.assertFalse(report.applied)
                        self.assertEqual(pcb.read_bytes(), original)

    def test_non_touching_same_net_via_or_pad_allows_move(self):
        for kind in ("VIA", "PAD"):
            with self.subTest(kind=kind):
                project = self.via_neighbor_board(kind, wx=95, wy=6.5)
                report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.applied, report.operations)

    def test_via_copper_contact_loss_and_foreign_collision_roll_back(self):
        # 1) 写后若丢失原有同网过孔或焊盘接触（模拟预演被绕过），写后复检须拦截并逐字节回滚
        for kind, expected in [("VIA", "同网过孔 w"), ("PAD", "同网焊盘 w")]:
            with self.subTest(mode="loss", kind=kind):
                project = self.via_neighbor_board(kind, net="N")
                pcb = self.root / "pcb/PCB1.epcb2"
                original = pcb.read_bytes()
                snap = load_project_snapshot(project)
                same, foreign, unknown = _via_copper_contacts(snap, {"v"})
                self.assertEqual((len(same), len(foreign), len(unknown)), (1, 0, 0))
                def fake_plan(via, *args, **kwargs):
                    if via.id != "v":
                        return {"skipped": True, "reason": "skip other"}
                    return {
                        "skipped": False,
                        "new_xy_mm": (60 * 0.0254, 26.5 * 0.0254),
                        "attached_tracks": [("l1", "start")],
                        "candidate": snap,
                    }
                with patch.object(FixEngine, "_plan_via_inward_move", side_effect=fake_plan):
                    report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.rolled_back, report.operations)
                self.assertIn(expected, report.rollback_reason)
                self.assertEqual(pcb.read_bytes(), original)

        # 2) 写后若损坏坐标把过孔移到异网或未知网络过孔/焊盘上，须回滚
        for kind, net, expected in [
            ("VIA", "M", "过孔 w"),
            ("PAD", "M", "焊盘 w"),
            ("PAD", " ", "焊盘 w"),
        ]:
            with self.subTest(mode="foreign", kind=kind, net=net):
                project = self.via_neighbor_board(
                    kind, net=net, wx=150, wy=150, with_v_track=False, with_w_track=False,
                )
                pcb = self.root / "pcb/PCB1.epcb2"
                original = pcb.read_bytes()

                def corrupt_via(rec_type, rid, ticket, body):
                    if rec_type == "VIA" and rid == "v":
                        body = dict(body, centerX=150, centerY=150)
                    return format_log_line(rec_type, rid, ticket, body)

                with patch("zhuomo.fixer.engine.format_log_line", side_effect=corrupt_via):
                    report = self.fixer.run(project, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.rolled_back, report.operations)
                self.assertIn(expected, report.rollback_reason)
                self.assertEqual(pcb.read_bytes(), original)
