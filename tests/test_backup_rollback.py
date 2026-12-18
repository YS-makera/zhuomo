"""Integration tests for dry-run diff, apply, untouched-region zero-diff, skip-on-reroute, and DRC rollback."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.eda.eprj3_parser import load_project_snapshot
from zhuomo.fixer.backup import BACKUP_DIR_NAME
from zhuomo.fixer.engine import FixEngine
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config


class BackupAndRollbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()

    def test_dry_run_does_not_modify_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="dry", defects=[{"type": "silkscreen_overlap"}, {"type": "dangling_net"}]),
            )
            pcb_file = proj / "pcb" / "PCB1.epcb2"
            before_bytes = pcb_file.read_bytes()

            fixer = FixEngine(self.cfg, supply_client=self.client)
            report = fixer.run(proj, apply=False)

            self.assertFalse(report.applied)
            self.assertGreaterEqual(len(report.operations), 2)
            self.assertEqual(pcb_file.read_bytes(), before_bytes)
            self.assertFalse((proj / BACKUP_DIR_NAME).exists())

    def test_apply_fixes_all_five_rules_with_zero_untouched_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(
                    name="fix5",
                    defects=[
                        {"type": "silkscreen_overlap"},
                        {"type": "via_to_edge", "clearance_mm": 0.20},
                        {"type": "board_outline_open", "gap_mm": 0.5},
                        {"type": "missing_lcsc"},
                        {"type": "dangling_net"},
                    ],
                ),
            )
            fixer = FixEngine(self.cfg, supply_client=self.client)
            report = fixer.run(proj, apply=True)

            self.assertTrue(report.applied)
            self.assertFalse(report.rolled_back)
            self.assertTrue(report.untouched_verified)
            self.assertTrue(Path(report.backup_path).exists())
            self.assertTrue((proj / "fix_log.json").exists())

            log_data = json.loads((proj / "fix_log.json").read_text(encoding="utf-8"))
            self.assertEqual(len(log_data["operations"]), 5)
            self.assertTrue(all(op["status"] == "applied" for op in log_data["operations"]))

            snap_after = load_project_snapshot(proj)
            recheck = RuleEngine(self.cfg, supply_client=self.client).run(snap_after)
            self.assertEqual(recheck.findings, [])

    def test_blocked_via_is_skipped_without_rerouting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="blocked_via", defects=[{"type": "via_to_edge", "clearance_mm": 0.20, "blocked_by_track": True}]),
            )
            fixer = FixEngine(self.cfg, supply_client=self.client)
            report = fixer.run(proj, apply=False)
            via_ops = [op for op in report.operations if op.rule_id == "MFG_VIA_TO_EDGE"]
            self.assertEqual(len(via_ops), 1)
            self.assertEqual(via_ops[0].status, "skipped")
            self.assertIn("重布线", via_ops[0].reason)

    def test_drc_regression_triggers_verbatim_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="rb", defects=[{"type": "silkscreen_overlap"}, {"type": "dangling_net"}]),
            )
            pcb_file = proj / "pcb" / "PCB1.epcb2"
            before_bytes = pcb_file.read_bytes()

            calls = {"n": 0}

            def _regressing_drc(_proj_dir: Path) -> dict:
                calls["n"] += 1
                if calls["n"] == 1:
                    return {"passed": True, "violationCount": 0}
                return {"passed": False, "violationCount": 2}

            fixer = FixEngine(self.cfg, supply_client=self.client, drc_runner=_regressing_drc)
            report = fixer.run(proj, apply=True)

            self.assertFalse(report.applied)
            self.assertTrue(report.rolled_back)
            self.assertIn("回滚", report.rollback_reason or "")
            self.assertEqual(pcb_file.read_bytes(), before_bytes)
            self.assertTrue(all(op.status == "rolled_back" for op in report.operations))


    def test_drc_regression_on_full_five_rule_batch_rolls_back_everything(self) -> None:
        """立项要求「两次人为制造 DRC 变差」的第二次：五项缺陷一起修时 DRC 恶化，必须整库回滚。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(
                    name="rb5",
                    defects=[
                        {"type": "silkscreen_overlap"},
                        {"type": "via_to_edge", "clearance_mm": 0.20},
                        {"type": "board_outline_open", "gap_mm": 0.5},
                        {"type": "missing_lcsc"},
                        {"type": "dangling_net"},
                    ],
                ),
            )
            pcb_file = proj / "pcb" / "PCB1.epcb2"
            before_bytes = pcb_file.read_bytes()

            calls = {"n": 0}

            def _regressing_drc(_proj_dir: Path) -> dict:
                calls["n"] += 1
                if calls["n"] == 1:
                    # 必须自洽：passed 与 violationCount 矛盾或缺少 violations 明细会被判为无效 DRC
                    return {"passed": False, "violationCount": 3,
                            "violations": [{"ruleName": "r1"}, {"ruleName": "r2"}, {"ruleName": "r3"}]}
                return {"passed": False, "violationCount": 5,
                        "violations": [{"ruleName": f"r{i}"} for i in range(1, 6)]}

            fixer = FixEngine(self.cfg, supply_client=self.client, drc_runner=_regressing_drc)
            report = fixer.run(proj, apply=True)

            self.assertEqual(calls["n"], 2)
            self.assertFalse(report.applied)
            self.assertTrue(report.rolled_back)
            self.assertIn("回滚", report.rollback_reason or "")
            self.assertGreaterEqual(len(report.operations), 5)
            self.assertTrue(all(op.status == "rolled_back" for op in report.operations))
            self.assertEqual(pcb_file.read_bytes(), before_bytes)

    def test_confirm_lcsc_fills_supplier_part_when_no_candidate_matches(self) -> None:
        """立项承诺「查库或确认后补填立创编号」：人工确认的编号必须能覆盖候选并写回。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = create_synthetic_eprj3(
                Path(tmp),
                GoldenSpec(name="lcsc_confirm", defects=[{"type": "missing_lcsc"}]),
            )
            fixer = FixEngine(self.cfg, supply_client=self.client)
            report = fixer.run(proj, apply=True, confirmed_lcsc={"R1": "C25744"})

            self.assertTrue(report.applied)
            filled = [op for op in report.operations if op.rule_id == "SUP_MISSING_LCSC"]
            self.assertEqual(len(filled), 1)
            self.assertEqual(filled[0].status, "applied")
            self.assertEqual(filled[0].after.get("lcsc"), "C25744")

            snap_after = load_project_snapshot(proj)
            recheck = RuleEngine(self.cfg, supply_client=self.client).run(
                snap_after, only_rules={"SUP_MISSING_LCSC"}
            )
            self.assertEqual(recheck.findings, [])


if __name__ == "__main__":
    unittest.main()
