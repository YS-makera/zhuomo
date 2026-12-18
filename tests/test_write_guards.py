"""Audit regressions. All write tests use disposable, generated projects."""
import tempfile
import unittest
from pathlib import Path

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot, parse_log_file
from zhuomo.fixer.backup import verify_untouched_records
from zhuomo.fixer.engine import FixEngine, _checked_drc, _violations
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
        """位置/序号/描述/间隙属于同一条违规的呈现细节，修好一条过孔内移时它们会自然漂移。"""
        for field, values in (("position", ({"x": 1.0, "y": 0.2}, {"x": 1.0, "y": 0.6})),
                              ("globalIndex", ("err0", "err1")),
                              ("net", ("GND", "VCC")),
                              ("description", ("a", "b")),
                              ("explanation", ("a", "b")),
                              ("clearance", (0.1, 0.2))):
            with self.subTest(field=field):
                root = create_synthetic_eprj3(self.root, GoldenSpec(f"volatile_{field}", defects=[{"type": "dangling_net"}]))
                results = iter(dict(passed=False, violationCount=1, violations=[
                    {"ruleName": "clearance", "obj1": "A", field: value}
                ]) for value in values)
                report = FixEngine(self.cfg, self.client, lambda _: next(results)).run(root, apply=True)
                self.assertFalse(report.rolled_back, report.rollback_reason)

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
