"""Device META defaults on boards without per-instance copies of library fields."""
import json
import tempfile
import unittest
from pathlib import Path

from tests.golden.generator import default_test_supply_client
from zhuomo.ai.semantic import build_circuit_summary
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.fixer.engine import FixEngine
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config


class DeviceDefaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load_rules_config()
        self.client = default_test_supply_client()
        self.defaults = {"Footprint": "fp", "Supplier Part": "C12345"}
        self.component = dict(x=100, y=100, layerId=1)
        self.instance = {"Designator": "Q8", "Device": "dev"}
        self.pad_key = ["PAD_NET", "q", "2", "p"]
        self.sch = []
        self.records = []
        self.extra_pad = None
        self.line = dict(netName="VIN", layerId=1, width=4, startX=120, startY=100, endX=300, endY=100)

    def load(self):
        records = [
            ("DOCHEAD", "fp", dict(docType="FOOTPRINT", uuid="fp")),
            ("META", "META", dict(title="SOT-23")),
            ("PAD", "p", dict(num="2", centerX=20, centerY=0, layerId=1,
                              defaultPad=dict(width=12, height=12))),
            ("DOCHEAD", "dev", dict(docType="DEVICE", uuid="dev")),
            ("META", "META", dict(attributes=self.defaults)),
            ("DOCHEAD", "pcb", dict(docType="PCB", uuid="pcb")),
            ("COMPONENT", "q", self.component),
            ("PAD_NET", json.dumps(self.pad_key), dict(padNet="VIN")),
            ("LINE", "trace", self.line),
            ("PAD", "other", dict(x=300, y=100, layerId=1, netName="VIN")),
            *self.records,
        ]
        if self.extra_pad:
            records.insert(3, ("PAD", "p2", self.extra_pad))
        for key, value in self.instance.items():
            records.append(("ATTR", key, dict(parentId="q", key=key, value=value)))
        for suffix, data in [("epcb2", records), ("esch2", self.sch)]:
            (self.root / f"fixture.{suffix}").write_text("\n".join(
                format_log_line(t, i, n, b) for n, (t, i, b) in enumerate(data)), encoding="utf8")
        self.snap = load_project_snapshot(self.root)
        self.report = RuleEngine(self.cfg, supply_client=self.client).run(
            self.snap, only_rules={"SUP_MISSING_LCSC", "ELEC_DANGLING_NET"})
        return build_circuit_summary(self.snap)["components"][0]

    def test_uuid_recovers_pin_and_connectivity(self):
        info = self.load()
        self.assertEqual(info["nets"], ["VIN"])
        self.assertEqual(info["pins"][0]["number"], "2")
        self.assertEqual(info["footprint"], "SOT-23")
        self.assertAlmostEqual(self.snap.pads[0].x_mm, 120 * .0254)
        self.assertFalse(self.report.findings)

    def test_rotation_does_not_mask_a_real_disconnect(self):
        self.component["angle"] = 90
        self.load()
        self.assertEqual(len(self.snap.pads), 2)
        self.assertEqual([f.rule_id for f in self.report.findings], ["ELEC_DANGLING_NET"])

    def test_incompatible_local_pad_or_swap_requires_review(self):
        for local, swap in [("bad", False), ("p", True)]:
            with self.subTest(local=local):
                self.pad_key[3] = local
                self.component["pinSwap"] = swap
                self.assertFalse(self.load()["pins"])
                self.assertTrue(any("封装" in item for item in self.report.review_items))
                self.assertFalse(any(f.fixable for f in self.report.findings))

    def test_direct_pad_is_not_duplicated(self):
        self.records.append(("PAD", "direct", dict(componentId="q", num="2", netName="VIN",
                                                   x=120, y=100, layerId=1)))
        self.assertEqual(len(self.load()["pins"]), 1)
        self.assertEqual(len(self.snap.pads), 2)

    def test_unrelated_device_cannot_supply_defaults(self):
        self.instance["Device"] = "unrelated"
        info = self.load()
        self.assertFalse(info["pins"])
        self.assertIn("SUP_MISSING_LCSC", [f.rule_id for f in self.report.findings])

    def test_library_part_is_candidate_only_even_with_null_attribute(self):
        self.instance["Supplier Part"] = None
        info = self.load()
        self.assertEqual(info["lcsc"], "")
        self.assertEqual(info["lcsc_source"], "device_candidate")
        self.assertEqual(info["lcsc_candidates"], ["C12345"])
        self.assertTrue(any("C12345" in item for item in self.report.review_items))
        self.assertFalse(self.report.findings)
        preview = FixEngine(self.cfg, supply_client=self.client).run(self.root, apply=False)
        self.assertFalse(any(op.action == "fill_lcsc_part" for op in preview.operations))

    def test_explicit_clear_is_not_inherited_or_refilled(self):
        self.instance["Supplier Part"] = " "
        info = self.load()
        self.assertEqual(info["lcsc"], "")
        self.assertFalse(any(f.fixable for f in self.report.findings))
        self.assertEqual(info["lcsc_source"], "cleared")
        self.assertTrue(any("清空" in item for item in self.report.review_items))

    def test_board_override_wins_over_library(self):
        self.instance["LCSC"] = "C998"
        info = self.load()
        self.assertEqual(info["lcsc"], "C998")
        self.assertEqual(info["lcsc_source"], "pcb")
        self.assertTrue(any("C12345" in item and "C998" in item for item in self.report.review_items))

    def test_schematic_assignment_takes_precedence_over_device(self):
        self.sch = [("DOCHEAD", "s", dict(docType="SCH_PAGE", uuid="s")),
                    ("COMPONENT", "p", {}),
                    ("ATTR", "d", dict(parentId="p", key="Designator", value="Q8")),
                    ("ATTR", "v", dict(parentId="p", key="Supplier Part", value="C77"))]
        info = self.load()
        self.assertEqual(info["lcsc"], "C77")
        self.assertEqual(info["lcsc_source"], "schematic")

    def test_conflicting_libraries_do_not_choose_or_fill(self):
        self.sch = [("DOCHEAD", "d", dict(docType="DEVICE", uuid="dev")),
                    ("META", "META", dict(attributes={"Footprint": "another", "Supplier Part": "C42"}))]
        info = self.load()
        self.assertEqual(info["lcsc"], "")
        self.assertFalse(info["pins"])
        self.assertEqual(info["lcsc_source"], "conflict")
        self.assertEqual(set(info["lcsc_candidates"]), {"C12345", "C42"})
        self.assertFalse(any(f.fixable for f in self.report.findings))
        self.assertTrue(any("冲突" in item for item in self.report.review_items))

    def test_true_missing_still_reported(self):
        del self.defaults["Supplier Part"]
        self.load()
        self.assertEqual([f.rule_id for f in self.report.findings], ["SUP_MISSING_LCSC"])
        self.assertTrue(self.report.findings[0].fixable)

    def test_explicit_blank_footprint_cannot_authorize_isolated_trace_removal(self):
        self.instance["Footprint"] = ""
        self.line["endX"] = 200
        self.assertEqual(self.load()["pins"], [])
        self.assertEqual([f.rule_id for f in self.report.findings], ["ELEC_DANGLING_NET"])
        self.assertFalse(self.report.findings[0].fixable)
        self.assertTrue(any("封装" in item for item in self.report.review_items))

    def test_number_only_mapping_requires_unique_pad(self):
        self.pad_key.pop()
        self.assertEqual(self.load()["nets"], ["VIN"])
        self.extra_pad = dict(num="2", centerX=40, centerY=20, layerId=1)
        self.assertEqual(self.load()["pins"], [])

    def test_shared_pin_number_does_not_connect_unmapped_copper(self):
        self.extra_pad = dict(num="2", centerX=80, centerY=0, layerId=1)
        self.line["startX"] = 180
        self.load()
        self.assertEqual([f.rule_id for f in self.report.findings], ["ELEC_DANGLING_NET"])

    def test_mismatched_schematic_device_does_not_assign_a_part(self):
        self.sch = [("DOCHEAD", "s", dict(docType="SCH_PAGE", uuid="s")),
                    ("COMPONENT", "p", {}),
                    ("ATTR", "d", dict(parentId="p", key="Designator", value="Q8")),
                    ("ATTR", "dev", dict(parentId="p", key="Device", value="different")),
                    ("ATTR", "v", dict(parentId="p", key="Supplier Part", value="C77"))]
        info = self.load()
        self.assertEqual(info["lcsc"], "")
        self.assertTrue(any("Device" in item for item in self.report.review_items))

    def test_conflicting_instance_aliases_require_manual_review(self):
        self.instance.update({"LCSC": "C20", "Supplier Part": "C30"})
        info = self.load()
        self.assertEqual(info["lcsc"], "")
        self.assertEqual(info["lcsc_source"], "conflict")
        self.assertFalse(self.report.findings)

    def test_value_precedence_and_summary(self):
        self.defaults["Value"] = "100nF"
        self.assertEqual(self.load()["value"], "100nF")
        self.assertEqual(build_circuit_summary(self.snap, all_pins=True)["components"][0]["value_source"], "device")
        self.sch = [("DOCHEAD", "s", dict(docType="SCH_PAGE", uuid="s")),
                    ("COMPONENT", "u", {}),
                    ("ATTR", "r", dict(parentId="u", key="Designator", value="Q8")),
                    ("ATTR", "d", dict(parentId="u", key="Device", value="dev")),
                    ("ATTR", "v", dict(parentId="u", key="Value", value="1uF"))]
        self.instance["Value"] = None
        self.assertEqual(self.load()["value"], "1uF")
        self.assertEqual(self.snap.components[0].value_source, "schematic")
        self.instance["Value"] = "2.2uF"
        self.assertEqual(self.load()["value"], "2.2uF")
        self.assertEqual(self.snap.components[0].value_source, "pcb")
        self.instance["Value"] = ""
        self.assertEqual(self.load()["value"], "")
        self.assertEqual(self.snap.components[0].value_source, "cleared")
        self.instance["Value"] = 0
        self.assertEqual(self.load()["value"], "0")

    def test_conflicting_defaults_do_not_pick_a_value(self):
        self.defaults["Value"] = "10K"
        self.sch = [("DOCHEAD", "d", dict(docType="DEVICE", uuid="dev")),
                    ("META", "meta", dict(attributes={"Value": "47K"}))]
        self.assertEqual(self.load()["value"], "")
        self.assertTrue(any("Q8" in m and "Value" in m for m in self.snap.parse_notes))
        self.instance["Value"] = "22K"
        self.assertEqual(self.load()["value"], "22K")

    def test_unrelated_or_formula_value_is_not_a_rating(self):
        self.defaults["Value"] = "={Resistance}"
        self.assertEqual(self.load()["value"], "")
        self.defaults["Value"] = "10K"
        self.instance["Device"] = "other"
        self.assertEqual(self.load()["value"], "")

    def test_unrelated_instance_value_is_not_joined_by_designator(self):
        self.defaults["Value"] = "10K"
        self.sch = [("DOCHEAD", "s", dict(docType="SCH_PAGE", uuid="s"))]
        for name, device, val in [("a", "other", "4K7"), ("b", "dev", None)]:
            self.sch.extend([
                ("COMPONENT", name, {}),
                ("ATTR", name+"r", dict(parentId=name, key="Designator", value="Q8")),
                ("ATTR", name+"d", dict(parentId=name, key="Device", value=device)),
                ("ATTR", name+"v", dict(parentId=name, key="Value", value=val))])
        self.assertEqual(self.load()["value"], "10K")

    def test_conflicting_pcb_values_are_not_overridden_by_library(self):
        self.defaults["Value"] = "100nF"
        self.instance["Value"] = "220nF"
        self.records.append(("ATTR", "alternate", dict(parentId="q", key="Value", value="1uF")))
        self.assertEqual(self.load()["value"], "")
        self.assertEqual(self.snap.components[0].value_source, "conflict")
