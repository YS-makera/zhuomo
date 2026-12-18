"""Audit regressions. All write tests use disposable, generated projects."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot, parse_log_file
from zhuomo.fixer.backup import verify_untouched_records
from zhuomo.fixer.engine import FixEngine, _checked_drc, _violations
from zhuomo.models import mm_to_mil
from zhuomo.rules.config import load_rules_config


class WriteGuards(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()

    def test_object_identity_changes_restore_original_bytes(self):
        """同数但换成另一条违规（对象/规则/层变了）必须回滚。"""
        for field in ("ruleName", "errorType", "obj1", "obj2", "obj1Type"):
            with self.subTest(field=field):
                root = create_synthetic_eprj3(self.root, GoldenSpec(field, defects=[{"type": "dangling_net"}]))
                pcb = root / "pcb/PCB1.epcb2"
                old = pcb.read_bytes()
                results = iter(dict(passed=False, violationCount=1, violations=[
                    {"ruleName": "clearance", "obj1": "A", field: value}
                ]) for value in ("first", "second"))
                report = FixEngine(self.cfg, self.client, lambda _: next(results)).run(root, apply=True)
                self.assertTrue(report.rolled_back, report.rollback_reason)
                self.assertEqual(pcb.read_bytes(), old)

    def test_volatile_detail_changes_do_not_trigger_rollback(self):
        """坐标、序号或描述单独变化时允许正常写入。"""
        for field, values in (("position", ({"x": 1.0, "y": 0.2}, {"x": 1.0, "y": 0.6})),
                              ("globalIndex", ("err0", "err1")),
                              ("description", ("a", "b")),
                              ("explanation", ("a", "b"))):
            with self.subTest(field=field):
                root = create_synthetic_eprj3(self.root, GoldenSpec(f"volatile_{field}", defects=[{"type": "dangling_net"}]))
                results = iter(dict(passed=False, violationCount=1, violations=[
                    {"ruleName": "clearance", "obj1": "A", field: value}
                ]) for value in values)
                report = FixEngine(self.cfg, self.client, lambda _: next(results)).run(root, apply=True)
                self.assertTrue(report.applied, report.rollback_reason)
                self.assertFalse(report.rolled_back, report.rollback_reason)

    def check_via(self, before, after, *, rollback):
        """Move a via in a generated project and supply controlled pre/post DRC responses."""
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            project = create_synthetic_eprj3(Path(folder), GoldenSpec("via", defects=[
                dict(type="via_to_edge", clearance_mm=.2)]))
            pcb = project / "pcb/PCB1.epcb2"
            original = pcb.read_bytes()
            responses = iter(dict(passed=not items, violationCount=len(items), violations=items)
                             for items in (before, after))
            report = FixEngine(self.cfg, self.client, lambda _: next(responses)).run(project, apply=True)
            self.assertTrue(any(op.action == "move_via_inward" for op in report.operations))
            self.assertEqual(report.rolled_back, rollback, report.rollback_reason)
            self.assertEqual(report.applied, not rollback, report.rollback_reason)
            self.assertEqual(pcb.read_bytes() == original, rollback)
            self.assertEqual(report.drc_before["violationCount"], len(before))
            return report

    @staticmethod
    def gap(actual=.5, required=.6, **fields):
        return dict(ruleName="clearance", errorType="spacing", obj1="via_edge_1", obj1Type="VIA",
                    obj2="pad", obj2Type="PAD", layerIds=[1], minDistance=actual, clearance=required, **fields)

    def test_worse_distance_rolls_back_same_count_and_names_objects(self):
        report = self.check_via([self.gap()], [self.gap(.1)], rollback=True)
        self.assertIn("间距", report.rollback_reason)
        self.assertIn("via_edge_1", report.rollback_reason)
        self.assertIn("0.5", report.rollback_reason)
        self.assertIn("0.1", report.rollback_reason)

    def test_compare_deficit_when_both_measurements_change(self):
        for actual, required, rollback in ((.55, .6, False), (.5, .8, True), (.65, .7, False),
                                           (.55, .8, True), (.4, .5, False), (0, .6, True)):
            with self.subTest(actual=actual, required=required):
                self.check_via([self.gap()], [self.gap(actual, required)], rollback=rollback)

    def test_severity_and_multiplicity_are_order_independent(self):
        before = [self.gap(.2), self.gap(.5)]
        self.check_via(before, list(reversed(before)), rollback=False)
        self.check_via(before, [self.gap(.4), self.gap(.3)], rollback=True)
        self.check_via(before, [self.gap(.1)], rollback=True)
        self.check_via(before, [self.gap(.4)], rollback=False)
        self.check_via(before, before + [self.gap(.5)], rollback=True)

    def test_new_or_changed_net_or_layer_rolls_back(self):
        for key in ("net", "netName", "net1", "net2"):
            with self.subTest(key=key):
                self.check_via([self.gap(**{key: "GND"})], [self.gap(.55, **{key: "VCC"})], rollback=True)
        self.check_via([self.gap()], [dict(self.gap(), layerIds=[2])], rollback=True)

    def test_reloaded_via_and_followed_tracks_keep_their_net_without_drc_net_fields(self):
        for target in ("via_edge_1", "attached"):
            with self.subTest(target=target):
                root = create_synthetic_eprj3(self.root, GoldenSpec(target, defects=[
                    dict(type="via_to_edge", clearance_mm=.2)]))
                pcb = root / "pcb/PCB1.epcb2"
                with pcb.open("a", encoding="utf8") as out:
                    print(format_log_line("LINE", "attached", 1000, dict(
                        netName="GND", layerId=1, startX=mm_to_mil(35), startY=mm_to_mil(.5),
                        endX=mm_to_mil(35), endY=mm_to_mil(3), width=8)), file=out)
                before = pcb.read_bytes()

                def corrupt_net(kind, rid, ticket, body):
                    if rid == target:
                        body = dict(body, netName="VCC")
                    return format_log_line(kind, rid, ticket, body)

                fixer = FixEngine(self.cfg, self.client, lambda _: dict(passed=True, violationCount=0))
                with patch("zhuomo.fixer.engine.format_log_line", side_effect=corrupt_net):
                    report = fixer.run(root, apply=True, only_rules={"MFG_VIA_TO_EDGE"})
                self.assertTrue(report.rolled_back, report.rollback_reason)
                self.assertIn("网络", report.rollback_reason)
                self.assertIn(target, report.rollback_reason)
                self.assertEqual(before, pcb.read_bytes())

    def test_partial_measurements_are_not_treated_as_zero(self):
        base = dict(ruleName="spacing", obj1="via_edge_1")
        for field, good, bad in (("minDistance", .55, .1), ("clearance", .4, .8)):
            with self.subTest(field=field):
                a = dict(base, **{field: .5})
                self.check_via([a], [dict(base, **{field: good})], rollback=False)
                self.check_via([a], [dict(base, **{field: bad})], rollback=True)
                self.check_via([self.gap()], [dict(self.gap(), **{field: None})], rollback=True)
        self.check_via([self.gap()], [{k: v for k, v in self.gap().items() if k != "minDistance"}],
                       rollback=True)

    def test_invalid_metric_cannot_authorize_writing(self):
        for bad in (float("nan"), float("inf"), False, "", "0.5"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "minDistance"):
                _checked_drc(lambda _: dict(passed=False, violationCount=1, violations=[self.gap(bad)]),
                             self.root)

    def test_resolved_violation_does_not_mask_other_regression(self):
        self.check_via([self.gap(), dict(self.gap(.01), obj2="other")], [self.gap(.3)], rollback=True)
        self.check_via([self.gap()], [], rollback=False)

    def test_missing_invalid_or_partial_drc_items_stop_before_write(self):
        for items in ([], [None], [{}], ["x"], [{"ruleName": "a"}, {"ruleName": "b"}]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                _checked_drc(lambda _: dict(passed=False, violationCount=1, violations=items), self.root)

    def test_violation_order_does_not_matter_but_multiplicity_does(self):
        a = dict(ruleName="a", layerIds=[1, 2], position=dict(x=1, y=2))
        b = dict(ruleName="b")
        self.assertEqual(_violations(dict(violations=[a, b])),
                         _violations(dict(violations=[b, dict(a, layerIds=[2, 1])])))
        self.assertNotEqual(_violations(dict(violations=[a])), _violations(dict(violations=[a, a])))

    def test_only_typed_target_in_one_document_is_exempt(self):
        def fixture(name, x, y, z):
            path = self.root / name
            records = [("DOCHEAD", "a", dict(docType="FOOTPRINT", uuid="a")), ("LINE", "id", dict(x=x)),
                       ("DOCHEAD", "b", dict(docType="PCB", uuid="b")), ("VIA", "id", dict(x=y)),
                       ("LINE", "id", dict(x=z))]
            path.write_text("\n".join(format_log_line(t, i, n, b) for n, (t, i, b) in enumerate(records)))
            return path

        before = fixture("a", 1, 1, 1)
        target = {(1, "LINE", "id")}
        after = fixture("b", 1, 1, 2)
        self.assertFalse(verify_untouched_records(before, after, {"id"})[0])
        self.assertTrue(verify_untouched_records(before, after, target)[0])
        for change in [(2, 1, 2), (1, 2, 2)]:
            self.assertFalse(verify_untouched_records(before, fixture("c", *change), target)[0])


class OutlineGuards(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = create_synthetic_eprj3(Path(folder.name), GoldenSpec(
            "gap", defects=[dict(type="board_outline_open", gap_mm=.5)]))
        self.pcb = self.root / "pcb/PCB1.epcb2"
        self.fixer = FixEngine(load_rules_config(), default_test_supply_client())

    def declare(self, layer, **flags):
        with self.pcb.open("a", encoding="utf8") as out:
            print(format_log_line("LAYER", f"l{layer}", 1000,
                                  dict(layerId=layer, layerType="OUTLINE", **flags)), file=out)

    def test_declared_layer_round_trip(self):
        self.pcb.write_text(self.pcb.read_text().replace('"layerId":11,', '"layerId":77,'))
        self.declare(77)
        self.assertEqual(len(load_project_snapshot(self.root).outlines), 4)
        report = self.fixer.run(self.root, apply=True, only_rules={"MFG_BOARD_OUTLINE_OPEN"})
        self.assertTrue(report.applied, report.rollback_reason)
        doc = parse_log_file(self.pcb).get_primary_doc("PCB")
        self.assertEqual(doc.active_records()["POLY", report.operations[0].element_id].body["layerId"], 77)

    def require_skip(self):
        before = self.pcb.read_bytes()
        report = self.fixer.run(self.root, apply=True, only_rules={"MFG_BOARD_OUTLINE_OPEN"})
        self.assertFalse(report.applied)
        self.assertEqual(report.operations[0].status, "skipped")
        self.assertEqual(self.pcb.read_bytes(), before)

    def test_locked_outline_skipped(self):
        self.declare(11, locked=True)
        self.require_skip()

    def test_conflicting_layer_declarations_skipped(self):
        self.declare(11)
        self.declare(77)
        self.require_skip()

    def test_trailing_non_pcb_doc_does_not_receive_edits(self):
        with self.pcb.open("a", encoding="utf8") as out:
            print(format_log_line("DOCHEAD", "s", 1000, dict(docType="SYMBOL", uuid="s")), file=out)
        before = self.pcb.read_bytes()
        report = self.fixer.run(self.root, apply=True, only_rules={"MFG_BOARD_OUTLINE_OPEN"})
        self.assertFalse(report.applied)
        self.assertFalse(report.rolled_back)
        self.assertIn("末尾", report.rollback_reason)
        self.assertEqual(self.pcb.read_bytes(), before)
