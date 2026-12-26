"""Offline board evidence, filtering and repair comparisons."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3
from zhuomo.cli import main
from zhuomo.models import (BoardSnapshot, CheckReport, ComponentInfo, Finding,
                           FixOperation, FixReport, PadInfo, TrackInfo)
from zhuomo.reporting.html_report import render_html


def payload(page):
    return json.JSONDecoder().raw_decode(page.split('const data=', 1)[1])[0]


class BoardView(unittest.TestCase):
    def setUp(self):
        self.board = BoardSnapshot(Path("example"), components=[
            ComponentInfo("c", "C1", "", 0, 0), ComponentInfo("u", "U1", "", 3, 4)],
            pads=[PadInfo("a", "c", "C1", "1", 0, 0, 1, 1, net_name="VCC"),
                  PadInfo("b", "u", "U1", "8", 3, 4, 1, 1, net_name="VCC"),
                  PadInfo("d", "c", "C1", "2", 0, 1, 1, 1, net_name="GND"),
                  PadInfo("e", "u", "U1", "4", 0, 2, 1, 1, net_name="GND", pin_name="GND"),
                  PadInfo("f", "u", "U1", "5", 0, 3, 1, 1, net_name="GND", pin_name="WP")],
            tracks=[TrackInfo("x", 0, 0, 3, 0, .2, net_name="VCC"),
                    TrackInfo("y", 3, 4, 3, 0, .2, net_name="VCC"),
                    TrackInfo("z", 0, 1, 0, 2, .2, net_name="GND")])
        self.cap = Finding("ELEC_DECOUPLING_DISTANCE", "electrical", "info", "C1", element_ids=["c", "u"],
                           metadata=dict(cap="C1", ic="U1", power_net="VCC", target_pin="8", distance_mm=5))
        self.widths = [Finding("ELEC_POWER_TRACE_WIDTH", "electrical", "warning", t,
                       element_ids=[t], metadata=dict(net="VCC", eval_source="static",
                                                      width_mm=.2, required_mm=.5)) for t in "xy"]

    def report(self, findings, baseline=None):
        return payload(render_html(self.board, CheckReport(".", "static", findings), baseline, True))

    def test_priority_keeps_current_errors_and_groups_only_current_segments(self):
        error = Finding("OTHER", "manufacturing", "error", "urgent")
        report = self.report([self.cap, *self.widths, error], CheckReport(".", "static", [
            Finding("REMOVED", "electrical", "error", "old")]))
        self.assertEqual(len(report["rows"]), 5)
        top = report["priority"]
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0]["rule"], "OTHER")
        self.assertEqual(top[1]["ids"], ["x", "y"])
        self.assertEqual(top[2]["rule"], self.cap.rule_id)

    def test_two_paths_follow_named_supply_and_ground_not_control_pins(self):
        top = self.report([self.cap])["priority"][0]
        supply, ground = top["routes"]
        self.assertEqual(supply["ids"], ["x", "y"])
        self.assertEqual((supply["length_mm"], supply["direct_mm"]), (7, 5))
        self.assertEqual((ground["end"], ground["ids"]), ("U1.4", ["z"]))

    def test_connector_example_does_not_depend_on_pad_order_or_count_branches(self):
        self.board.pads = [
            PadInfo("p3", "j1", "J1", "B", 7, 0, 1, 1, net_name="VCC"),
            PadInfo("p2", "j2", "J2", "1", 3, 4, 1, 1, net_name="VCC"),
            PadInfo("p1", "j1", "J1", "A", 0, 0, 1, 1, net_name="VCC")]
        self.board.tracks.append(TrackInfo("branch", 3, 0, 7, 0, .2, net_name="VCC"))
        items = self.widths + [Finding("ELEC_POWER_TRACE_WIDTH", "electrical", "warning", "branch",
                                     element_ids=["branch"], metadata=self.widths[0].metadata)]
        group = self.report(items)["priority"][0]
        self.assertEqual(group["ids"], ["x", "y", "branch"])
        path, = group["routes"]
        self.assertEqual((path["start"], path["end"], path["ids"]), ("J1.A", "J2.1", ["x", "y"]))
        self.assertEqual(path["ratio"], 1.4)
        self.assertEqual(self.report(items)["rows"][0]["ids"], ["x"])

    def test_no_fabricated_routes_when_incomplete_or_ambiguous(self):
        self.board.tracks[0].layer_id = 2
        self.board.pads[-1].pin_name = "GND"
        top = self.report([self.cap])["priority"][0]
        self.assertFalse(top["routes"][0]["ok"])
        self.assertEqual(top["routes"][0]["ids"], [])
        self.assertFalse(top["routes"][1]["ok"])

    def test_baseline_only_items_do_not_populate_priority(self):
        r = self.report([], CheckReport(".", "static", self.widths))
        self.assertEqual(r["priority"], [])
        self.assertEqual(len(r["rows"]), 2)

    def test_track_ids_and_net_names_cannot_add_markup(self):
        value = '"><script>bad()</script>'
        self.board.tracks[0].id = value
        self.widths[0].element_ids = [value]
        self.widths[0].metadata["net"] = value
        html = render_html(self.board, CheckReport(".", "static", self.widths), None, True)
        self.assertNotIn('<script>bad()', html)
        self.assertIn(value, [i for g in payload(html)["priority"] for i in g["ids"]])


class FixView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "fix.html"
        self.board = create_synthetic_eprj3(root, GoldenSpec("view", defects=[{"type": "silkscreen_overlap"}]))
        self.pcb = next(self.board.rglob("*.epcb2"))

    def run_fix(self, *args):
        with redirect_stdout(io.StringIO()):
            return main(["fix", str(self.board), "--no-drc", "--offline-supply",
                         "--html", str(self.path), *args])

    def test_preview_and_apply_are_distinct(self):
        prior = self.pcb.read_bytes()
        self.assertEqual(self.run_fix(), 0)
        self.assertEqual(prior, self.pcb.read_bytes())
        page = self.path.read_text(encoding="utf8")
        self.assertIn("预览", page)
        self.assertNotIn(str(self.board), page)
        self.path = self.path.with_name("after.html")
        self.assertEqual(self.run_fix("--apply"), 0)
        self.assertNotEqual(prior, self.pcb.read_bytes())
        page = self.path.read_text(encoding="utf8")
        self.assertIn("已写入", page)
        self.assertIn("未运行原生 DRC", page)
        self.assertNotIn(str(self.board), page)

    def test_blocked_via_stays_skipped_in_html(self):
        self.board = create_synthetic_eprj3(self.path.parent, GoldenSpec("blocked", defects=[
            {"type": "via_to_edge", "clearance_mm": 0.2, "blocked_by_track": True}]))
        pcb = next(self.board.rglob("*.epcb2"))
        before = pcb.read_bytes()
        self.assertEqual(self.run_fix("--apply", "--rules", "MFG_VIA_TO_EDGE"), 0)
        html = self.path.read_text(encoding="utf8")
        self.assertIn("全部跳过", html)
        self.assertNotIn("已写入", html)
        self.assertIn("trk_blocker", html)
        self.assertEqual(before, pcb.read_bytes())

    def test_five_operations_recheck_failure_restores_original_and_renders_rollback(self):
        from tests.golden.generator import default_test_supply_client
        self.board = create_synthetic_eprj3(self.path.parent, GoldenSpec("rollback", defects=[
            {"type": "silkscreen_overlap"}, {"type": "via_to_edge", "clearance_mm": .20},
            {"type": "board_outline_open", "gap_mm": .5}, {"type": "missing_lcsc"},
            {"type": "dangling_net"}]))
        pcb = next(self.board.rglob("*.epcb2"))
        before = pcb.read_bytes()
        with patch("zhuomo.cli.LcscLookupClient", return_value=default_test_supply_client()), \
                patch("zhuomo.fixer.engine._check_drc_change", side_effect=ValueError("模拟复检失败")):
            self.assertEqual(self.run_fix("--apply"), 1)
        self.assertEqual(pcb.read_bytes(), before)
        page = self.path.read_text(encoding="utf8")
        self.assertIn("已回滚", page)
        self.assertIn("未运行原生 DRC", page)
        self.assertIn("写入尝试", page)
        self.assertNotIn("目标告警已消除", page)
        for action in ["板框闭合", "过孔内移", "删除悬空走线", "补填料号", "丝印移位"]:
            self.assertIn(action, page)

    def test_log_cannot_share_html_path(self):
        with patch("zhuomo.cli.FixEngine.run") as run, self.assertRaises(SystemExit):
            self.run_fix("--apply", "--fix-log", str(self.path))
        run.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_report_collision_refused_before_apply(self):
        self.path.write_text("keep", encoding="utf8")
        with patch("zhuomo.cli.FixEngine.run") as run, self.assertRaises(SystemExit):
            self.run_fix("--apply")
        run.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="utf8"), "keep")

    def test_status_and_sensitive_fields(self):
        from zhuomo.reporting.fix_view import render_fix
        for status, name in [("rolled_back", "已回滚"), ("skipped", "已跳过"), ("conflict", "冲突")]:
            op = FixOperation("R", "</script><bad>", "move_via_inward", {}, {}, "test", status)
            report = FixReport("private/path", False, operations=[op], apply_requested=True,
                               rolled_back=status == "rolled_back", rollback_reason="private/path")
            page = render_fix(BoardSnapshot(Path(".")), report)
            self.assertIn(name, page)
            self.assertNotIn("private/path", page)
            self.assertNotIn("<bad>", page)
