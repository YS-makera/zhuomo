"""2026-12-18 审计后修复的回归测试（语义白名单、对照口径、写回保真、DRC 校验）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.ai.semantic import build_circuit_summary, resolve_supply, validate_semantic_payload
from zhuomo.eda.eprj3_parser import load_project_snapshot
from zhuomo.fixer.engine import FixEngine, _checked_drc
from zhuomo.models import (
    BoardSnapshot,
    CheckReport,
    ComponentInfo,
    Finding,
    PadInfo,
    Point2D,
    SemanticContext,
)
from zhuomo.reporting.html_report import render_html
from zhuomo.rules.config import load_rules_config


def _two_pin_ic_snapshot() -> BoardSnapshot:
    """U1 有两个同网电源脚，其中一个脚名是复合名（VCC/VDD）。"""
    return BoardSnapshot(
        project_path=Path("p.eprj3"),
        layer_count=2,
        components=[
            ComponentInfo(id="u1", designator="U1", footprint="LQFP", x_mm=0, y_mm=0),
            ComponentInfo(id="c1", designator="C1", footprint="C0603", x_mm=0, y_mm=4, value="100nF"),
        ],
        pads=[
            PadInfo(id="u1p15", component_id="u1", designator="U1", pad_number="15",
                    x_mm=0, y_mm=0, width_mm=1, height_mm=1, net_name="VBUS_5V", pin_name="VCC/VDD"),
            PadInfo(id="u1p16", component_id="u1", designator="U1", pad_number="16",
                    x_mm=0, y_mm=6, width_mm=1, height_mm=1, net_name="VBUS_5V", pin_name="V33"),
            PadInfo(id="c1p1", component_id="c1", designator="C1", pad_number="1",
                    x_mm=0, y_mm=4, width_mm=0.8, height_mm=0.8, net_name="VBUS_5V"),
            PadInfo(id="c1p2", component_id="c1", designator="C1", pad_number="2",
                    x_mm=0.8, y_mm=4, width_mm=0.8, height_mm=0.8, net_name="GND"),
        ],
    )


class SemanticGuardTests(unittest.TestCase):
    def test_composite_supply_pin_name_is_accepted(self) -> None:
        """真实器件的电源脚常写成 VCC/VDD，不能因此判成信号脚。"""
        info = resolve_supply({"VBUS_5V", "GND"}, [
            dict(name="VCC/VDD", number="15", net="VBUS_5V"),
            dict(name="P1.5/MOSI", number="3", net="VBUS_5V"),
        ], "VBUS_5V", "15")
        self.assertEqual(info["power_net"], "VBUS_5V")

    def test_numeric_only_pin_name_still_falls_back(self) -> None:
        """只有数字脚名（"5"）时应当按同网焊盘估算，而不是直接判成信号脚。"""
        info = resolve_supply({"VCC", "GND"}, [
            dict(name="5", number="5", net="VCC"),
        ], "VCC", "5")
        self.assertEqual(info["power_net"], "VCC")
        self.assertIn("缺少引脚名", "，".join(info["uncertainty"]))

    def test_target_pin_accepts_float_and_zero_padded(self) -> None:
        """JSON 里脚号可能是 15.0 或 "015"，应与 "15"/15 等价。"""
        snap = _two_pin_ic_snapshot()
        summary = build_circuit_summary(snap)
        base = {"critical_nets": [], "power_rail_min_width_mm": {}}
        known = {c.designator for c in snap.components}
        for pin in ("15", 15, 15.0, "015"):
            payload = dict(base, decoupling_pairs=[
                {"capacitor": "C1", "target": "U1", "power_net": "VBUS_5V", "target_pin": pin, "reason": "x"}
            ])
            ctx = validate_semantic_payload(payload, {"VBUS_5V", "GND"}, known, summary=summary, source="host-agent")
            self.assertEqual(ctx.decoupling_pairs, {"C1": "U1"}, msg=f"pin={pin!r}")

    def test_duplicate_pairs_deduped_but_conflicts_rejected(self) -> None:
        snap = _two_pin_ic_snapshot()
        summary = build_circuit_summary(snap)
        known = {c.designator for c in snap.components}
        row = {"capacitor": "C1", "target": "U1", "power_net": "VBUS_5V", "target_pin": "15", "reason": "x"}
        same = validate_semantic_payload(
            {"critical_nets": [], "power_rail_min_width_mm": {}, "decoupling_pairs": [row, dict(row)]},
            {"VBUS_5V", "GND"}, known, summary=summary, source="host-agent")
        self.assertEqual(same.decoupling_pairs, {"C1": "U1"})
        conflict = validate_semantic_payload(
            {"critical_nets": [], "power_rail_min_width_mm": {}, "decoupling_pairs": [
                row, dict(row, target="U2")]}, {"VBUS_5V", "GND"}, known, summary=summary, source="host-agent")
        self.assertEqual(conflict.decoupling_pairs, {})

    def test_truncated_false_on_last_page(self) -> None:
        """分页读到最后一页时必须给 truncated=False，否则宿主无法判断读完。"""
        snap = _two_pin_ic_snapshot()
        page1 = build_circuit_summary(snap, max_components=1, offset=0)
        page2 = build_circuit_summary(snap, max_components=1, offset=1)
        self.assertTrue(page1["truncated"])
        self.assertEqual(page1["next_offset"], 1)
        self.assertFalse(page2["truncated"])
        self.assertIsNone(page2["next_offset"])


class ComparisonReportTests(unittest.TestCase):
    def test_non_electrical_finding_not_reported_twice(self) -> None:
        """同一条制造类告警不能既算「当前」又算「仅静态」。"""
        def report() -> CheckReport:
            return CheckReport(project_path="d", mode="static", findings=[
                Finding(rule_id="MFG_PAD_SPACING", category="manufacturing", severity="error",
                        message="m", coordinates_mm=[Point2D(0, 0)], element_ids=["x"])])

        states = [state for _, state in report().compared_findings(report())]
        self.assertEqual(states, ["当前"])

    def test_board_svg_placeholder_is_not_expanded(self) -> None:
        """位号里出现 @DATA@ 时不能被模板二次替换，否则报告体积成倍膨胀。"""
        board = BoardSnapshot(project_path=Path("p.eprj3"), components=[
            ComponentInfo(id=f"c{i}", designator="@DATA@", footprint="R", x_mm=float(i), y_mm=1.0)
            for i in range(20)])
        plain = BoardSnapshot(project_path=Path("p.eprj3"), components=[
            ComponentInfo(id=f"c{i}", designator="R", footprint="R", x_mm=float(i), y_mm=1.0)
            for i in range(20)])
        report = CheckReport(project_path="p", mode="static", stats={"rules_executed": 0},
                             semantic_context=SemanticContext(source="static"))
        evil = render_html(board, report, None, True)
        normal = render_html(plain, report, None, True)
        self.assertLess(len(evil), len(normal) * 1.5)

    def test_html_survives_missing_stats_keys(self) -> None:
        """stats 缺 rules_executed、review_items 为 None 时不能抛异常。"""
        board = BoardSnapshot(project_path=Path("p.eprj3"),
                              components=[ComponentInfo(id="c", designator="R1", footprint="R", x_mm=0, y_mm=0)])
        report = CheckReport(project_path="p", mode="unexpected", stats={}, review_items=None,
                             semantic_context=SemanticContext(source="static"))
        html = render_html(board, report, None, True)
        self.assertIn("const data=", html)


class DrcValidationTests(unittest.TestCase):
    def test_contradictory_drc_result_is_rejected(self) -> None:
        """passed=True 但 violationCount>0 属于自相矛盾，必须拒绝而不是拿去回滚。"""
        with self.assertRaises(ValueError):
            _checked_drc(lambda _p: {"passed": True, "violationCount": 5, "violations": [{}] * 5}, Path("."))
        with self.assertRaises(ValueError):
            _checked_drc(lambda _p: {"passed": False, "violationCount": 3}, Path("."))
        self.assertEqual(_checked_drc(lambda _p: {"passed": True, "violationCount": 0, "violations": []},
                                      Path("."))["violationCount"], 0)


class WriteSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_append_only_preserves_crlf_and_foreign_lines(self) -> None:
        """写回必须是追加式：CRLF 与非记录行都要原样保留。"""
        proj = create_synthetic_eprj3(self.root, GoldenSpec("crlf_keep", defects=[{"type": "silkscreen_overlap"}]))
        pcb = proj / "pcb" / "PCB1.epcb2"
        marker = "# 外部工具写入的注释行".encode("utf-8")
        original = pcb.read_bytes().replace(b"\n", b"\r\n") + marker + b"\r\n"
        pcb.write_bytes(original)
        report = FixEngine(self.cfg, self.client).run(proj, apply=True)
        self.assertTrue(report.applied, msg=report.rollback_reason)
        after = pcb.read_bytes()
        self.assertTrue(after.startswith(original), "原始字节必须成为新文件的前缀")
        self.assertEqual(after.count(b"\r\n"), after.count(b"\n"))
        self.assertIn(marker, after)

    def test_concurrent_edit_during_check_aborts(self) -> None:
        """检查（含联网查料）期间的外部改动必须被发现，不能静默覆盖。"""
        proj = create_synthetic_eprj3(self.root, GoldenSpec("race_check", defects=[{"type": "silkscreen_overlap"}]))
        pcb = proj / "pcb" / "PCB1.epcb2"
        original = pcb.read_bytes()
        import zhuomo.fixer.engine as engine_mod

        real_load = engine_mod.load_project_snapshot

        def load_then_touch(path):
            snap = real_load(path)
            pcb.write_bytes(original + b"\n")
            return snap

        engine_mod.load_project_snapshot = load_then_touch
        try:
            report = FixEngine(self.cfg, self.client).run(proj, apply=True)
        finally:
            engine_mod.load_project_snapshot = real_load
        self.assertFalse(report.applied)
        self.assertIn("检查期间被其他程序修改", report.rollback_reason or "")
        self.assertEqual(pcb.read_bytes(), original + b"\n")

    def test_rollback_failure_is_logged_not_raised(self) -> None:
        """回滚写入本身失败时也必须落到日志里，不能把异常抛给调用方。"""
        proj = create_synthetic_eprj3(self.root, GoldenSpec("rb_fail", defects=[{"type": "silkscreen_overlap"}]))
        pcb = proj / "pcb" / "PCB1.epcb2"
        calls = {"n": 0}

        def regressing_drc(_p: Path) -> dict:
            calls["n"] += 1
            if calls["n"] == 1:
                return {"passed": True, "violationCount": 0, "violations": []}
            return {"passed": False, "violationCount": 2, "violations": [{"ruleName": "a"}, {"ruleName": "b"}]}

        import zhuomo.fixer.engine as engine_mod

        real_replace = engine_mod._replace_bytes
        original_bytes = pcb.read_bytes()
        seen = {"writes": 0}

        def flaky_replace(target: Path, data: bytes) -> None:
            # 第一次是正常写入；第二次（回滚回原始内容）才失败
            if target == pcb:
                seen["writes"] += 1
                if data == original_bytes:
                    raise PermissionError("file held by another process")
            real_replace(target, data)

        engine_mod._replace_bytes = flaky_replace
        try:
            report = FixEngine(self.cfg, self.client, regressing_drc).run(proj, apply=True)
        finally:
            engine_mod._replace_bytes = real_replace
        self.assertFalse(report.applied)
        self.assertIn("回滚", report.rollback_reason or "")
        self.assertTrue(report.fix_log_path and Path(report.fix_log_path).is_file())


class ViaMoveSafetyTests(unittest.TestCase):
    def test_foreign_net_track_blocks_via_move(self) -> None:
        """过孔旁边有异网走线时必须 skipped，绝不能把异网端点拖到过孔中心。"""
        from zhuomo.models import TrackInfo, ViaInfo

        snapshot = BoardSnapshot(
            project_path=Path("p.eprj3"), layer_count=2,
            components=[],
            vias=[ViaInfo(id="v1", x_mm=35.0, y_mm=0.5, diameter_mm=0.6, drill_mm=0.3, net_name="GND")],
            tracks=[TrackInfo(id="t_foreign", layer_id=1, start_x_mm=35.0, start_y_mm=0.79,
                              end_x_mm=40.0, end_y_mm=0.79, width_mm=0.2, net_name="SIG_X")],
            outlines=[],
        )
        from shapely.geometry import LineString

        outline = LineString([(10, 0), (40, 0), (40, 20), (10, 20), (10, 0)])
        plan = FixEngine._plan_via_inward_move(snapshot.vias[0], snapshot, outline, None, 0.3, 0.1)
        self.assertTrue(plan["skipped"])
        self.assertIn("异网", plan["reason"])


if __name__ == "__main__":
    unittest.main()
