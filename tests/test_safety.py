"""Safety regressions using isolated boards and a simulated external DRC."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.ai.semantic import validate_semantic_payload
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.fixer.engine import FixEngine
from zhuomo.models import BoardSnapshot, PadInfo, SemanticContext, TrackInfo, mm_to_mil
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config
from zhuomo.rules.electrical import DanglingNetRule


class SafetyTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()

    def test_tee_connected_at_midpoint(self):
        board = BoardSnapshot(self.root)
        board.tracks = [TrackInfo("bus", 0, 0, 10, 0, .25, net_name="N"),
                        TrackInfo("branch", 5, 0, 5, 5, .25, net_name="N")]
        board.pads = [PadInfo(str(i), "", "", "", x, y, 1, 1, net_name="N")
                      for i, (x, y) in enumerate([(0, 0), (10, 0), (5, 5)])]
        self.assertEqual(DanglingNetRule().check(board, {}, SemanticContext()), [])

    def test_partial_wrong_net_and_interior_contacts_never_auto_delete(self):
        for x, net in [(0, "N"), (0, "OTHER"), (5, "N")]:
            with self.subTest(x=x, net=net):
                board = BoardSnapshot(self.root)
                board.tracks = [TrackInfo("bus", 0, 0, 10, 0, .25, net_name="N")]
                board.pads = [PadInfo("p", "", "", "", x, 0, 1, 1, net_name=net)]
                issue, = DanglingNetRule().check(board, {}, SemanticContext())
                self.assertFalse(issue.fixable)

    def test_invalid_drc_after_write_restores_only_pcb(self):
        for i, bad in enumerate([{"passed": False, "violationCount": -1}, {},
                                 {"passed": False, "violationCount": 0}, TimeoutError("timeout")]):
            with self.subTest(bad=bad):
                proj = create_synthetic_eprj3(self.root, GoldenSpec(str(i), defects=[{"type": "dangling_net"}]))
                pcb = proj / "pcb/PCB1.epcb2"
                before = pcb.read_bytes()
                marker = proj / "other.txt"

                def drc(path):
                    if pcb.read_bytes() == before:
                        return {"passed": True, "violationCount": 0}
                    marker.write_text("concurrent")
                    if isinstance(bad, Exception):
                        raise bad
                    return bad

                report = FixEngine(self.cfg, self.client, drc).run(proj, apply=True)
                self.assertTrue(report.rolled_back)
                self.assertFalse(report.applied)
                self.assertEqual(pcb.read_bytes(), before)
                self.assertEqual(marker.read_text(), "concurrent")

    def test_native_check_refuses_an_open_project_instead_of_saving_a_stale_tab(self):
        from zhuomo.cli import _make_drc_runner

        with patch("zhuomo.cli.LcedaCliBridge") as factory:
            bridge = factory.return_value
            bridge.doctor.return_value = {"available": True, "connected": True}
            bridge.list_sessions.return_value = [dict(sessionId="busy", path=str(self.root), status="alive")]
            bridge.run_pcb_drc.return_value = {"passed": True, "violationCount": 0}
            result = _make_drc_runner(None)(self.root)
            self.assertFalse(result["passed"])
            self.assertIn("关闭", result["error"])

    def test_terminal_record_without_separator_is_delimited_before_append(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("delim", defects=[{"type": "silkscreen_overlap"}]))
        pcb = proj / "pcb/PCB1.epcb2"
        pcb.write_bytes(pcb.read_bytes().rstrip(b"|\r\n"))
        result = FixEngine(self.cfg, self.client).run(proj, apply=True)
        self.assertTrue(result.applied)
        self.assertTrue(all(line.endswith(b"|") for line in pcb.read_bytes().splitlines()[:-1]))

    def test_concurrent_edit_to_target_survives_rollback(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("race", defects=[{"type": "dangling_net"}]))
        pcb = proj / "pcb/PCB1.epcb2"
        original = pcb.read_bytes()

        def drc(_):
            if pcb.read_bytes() != original:
                pcb.write_bytes(original + b"\n")
            return {"passed": True, "violationCount": 0}

        report = FixEngine(self.cfg, self.client, drc).run(proj, apply=True)
        self.assertEqual(pcb.read_bytes(), original + b"\n")
        self.assertFalse(report.applied)
        self.assertFalse(report.rolled_back)
        self.assertTrue(report.rollback_reason)
        self.assertEqual((Path(report.backup_path) / "pcb/PCB1.epcb2").read_bytes(), original)

    def test_locked_track_is_not_deleted(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("locked", defects=[{"type": "dangling_net"}]))
        pcb = proj / "pcb/PCB1.epcb2"
        pcb.write_text(pcb.read_text().replace('"netName":"FLOAT_SIG"', '"netName":"FLOAT_SIG","locked":true'))
        before = pcb.read_bytes()
        report = FixEngine(self.cfg, self.client).run(proj, apply=True)
        self.assertEqual(pcb.read_bytes(), before)
        self.assertFalse(report.applied)

    def test_engine_respects_protected_connections(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("stub"))
        pcb = proj / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf8") as out:
            print(format_log_line("LINE", "stub", 501, dict(layerId=1, startX=mm_to_mil(10),
                  startY=mm_to_mil(10), endX=0, endY=0, netName="VCC", width=10)), file=out)
        report = FixEngine(self.cfg, self.client).run(proj)
        self.assertFalse(any(op.action == "delete_dangling_track" for op in report.operations))

    def test_incomplete_detailed_drc_cannot_pass(self):
        from zhuomo.eda.cli_bridge import LcedaCliBridge, LcedaCliError
        bridge = LcedaCliBridge()
        with patch.object(bridge, "invoke", return_value=dict(state="incomplete", failedItems=1,
                                                             totalCount=0, violations=[])):
            with self.assertRaises(LcedaCliError):
                bridge.run_pcb_drc("test")

    def test_equal_counts_cannot_hide_a_new_violation(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("swap", defects=[{"type": "dangling_net"}]))
        responses = iter([dict(passed=False, violationCount=1, violations=[{"ruleName": "short", "obj1": x}])
                          for x in ("A", "B")])
        result = FixEngine(self.cfg, self.client, lambda _: next(responses)).run(proj, apply=True)
        self.assertTrue(result.rolled_back)

    def test_no_edit_when_baseline_unavailable(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("bad", defects=[{"type": "dangling_net"}]))
        pcb = proj / "pcb/PCB1.epcb2"
        before = pcb.read_bytes()
        report = FixEngine(self.cfg, self.client, lambda _: {}).run(proj, apply=True)
        self.assertFalse(report.applied)
        self.assertEqual(pcb.read_bytes(), before)
        self.assertIn("DRC", report.rollback_reason)

    def test_silk_uses_visible_left_bottom_origin(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("origin"))
        pcb = proj / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf8") as out:
            for i, (x, visible) in enumerate([(9.1, True), (10, False), (10.6, True)]):
                print(format_log_line("ATTR", "comp_r1e1", 601+i, dict(parentId="comp_r1", key="Designator",
                      value="R1", valueVisible=visible, layerId=3, x=mm_to_mil(x), y=mm_to_mil(10),
                      origin="LEFT_BOTTOM", fontSize=45)), file=out, flush=True)
                snap = load_project_snapshot(proj)
                issues = RuleEngine(self.cfg, supply_client=self.client).run(
                    snap, only_rules={"MFG_SILKSCREEN_OVERLAP"}).findings
                self.assertEqual(len(issues), int(i == 0))

    def test_silk_readback_keeps_submicron_anchor(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("precision"))
        with (proj / "pcb/PCB1.epcb2").open("a", encoding="utf8") as out:
            print(format_log_line("STRING", "s", 501, dict(x=mm_to_mil(10.00041), y=mm_to_mil(10.00041),
                                                           layerId=3, text="X")), file=out)
        result = FixEngine(self.cfg, self.client).run(proj, apply=True)
        self.assertTrue(result.applied, result.rollback_reason)

    def test_real_via_and_string_fields_survive_reload(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("fields"))
        pcb = proj / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf8") as out:
            print(format_log_line("VIA", "v", 501, dict(centerX=mm_to_mil(35), centerY=mm_to_mil(.5),
                                                       viaDiameter=mm_to_mil(.6), netName="GND")), file=out)
            print(format_log_line("STRING", "s", 502, dict(x=mm_to_mil(10), y=mm_to_mil(10),
                                                           layerId=3, text="X")), file=out)
        report = FixEngine(self.cfg, self.client).run(proj, apply=True)
        self.assertTrue(report.applied)
        board = load_project_snapshot(proj)
        self.assertGreater(board.vias[0].y_mm, .6)
        self.assertEqual(RuleEngine(self.cfg, supply_client=self.client).run(board).findings, [])
        self.assertEqual({op.element_id for op in report.operations}, {"s", "v"})

    def test_missing_semantics_cannot_hide_defects(self):
        proj = create_synthetic_eprj3(self.root, GoldenSpec("missing", defects=[
            {"type": "critical_ref_gnd"}, {"type": "decoupling_distance"}]))
        board = load_project_snapshot(proj)
        for data in [{}, {"critical_nets": None, "decoupling_pairs": []}]:
            sem = validate_semantic_payload(data, set(board.nets), set(), snapshot=board, source="host-agent")
            report = RuleEngine(self.cfg, supply_client=self.client).run(board, semantic=sem)
            self.assertTrue(report.semantic_degraded)
            self.assertEqual({f.rule_id for f in report.findings},
                             {"ELEC_CRITICAL_REF_GND", "ELEC_DECOUPLING_DISTANCE"})

    def test_cli_requires_explicit_internal_only(self):
        from zhuomo.cli import main
        proj = create_synthetic_eprj3(self.root, GoldenSpec("cli", defects=[{"type": "dangling_net"}]))
        with patch("zhuomo.cli._make_drc_runner", return_value=None):
            with self.assertRaisesRegex(SystemExit, "DRC"):
                main(["fix", str(proj), "--apply", "--offline-supply"])
        self.assertFalse((proj / ".zhuomo_backups").exists())
