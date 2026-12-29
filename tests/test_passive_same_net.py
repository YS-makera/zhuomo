"""Same-net evidence must not be inferred from incomplete or unrelated pads."""
import json
import tempfile
import unittest
from pathlib import Path

from zhuomo.first_run import quick_report
from zhuomo.models import BoardSnapshot, ComponentInfo, PadInfo
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config

RULE = "ELEC_PASSIVE_SAME_NET"


class PassiveNetTests(unittest.TestCase):
    def setUp(self):
        self.c = ComponentInfo("a", "R37", "0805", 1, 2, value="10K")
        self.p = PadInfo("left", "a", "R37", "1", 0, 2, 1, 1, net_name="GND")
        self.q = PadInfo("right", "a", "R37", "2", 2, 2, 1, 1, net_name="GND")
        self.b = BoardSnapshot(Path("."), components=[self.c], pads=[self.p, self.q])
        self.engine = RuleEngine(load_rules_config())

    def findings(self):
        return self.engine.run(self.b, only_rules={RULE}).findings

    def test_both_ends_with_known_net(self):
        for ref in ("R37", "C22"):
            self.c.designator = ref
            self.p.designator = self.q.designator = ref
            found, = self.findings()
            self.assertEqual(found.element_ids, ["left", "right"])
            self.assertEqual(found.metadata["net"], "GND")
            self.assertEqual(len(found.coordinates_mm), 2)
            self.assertFalse(found.fixable)

    def test_negative_controls(self):
        for a, b in [("", ""), (" ", " "), ("NC", "NC"), ("GND", "gnd"), ("VCC", "GND")]:
            self.p.net_name, self.q.net_name = a, b
            self.assertFalse(self.findings())
        self.p.net_name = self.q.net_name = "GND"
        self.q.pad_number = "1"
        self.assertFalse(self.findings())
        self.q.pad_number = "2"
        self.q.component_id = "different"
        self.assertFalse(self.findings())
        self.q.component_id = "a"
        self.c.designator = "J1"
        self.assertFalse(self.findings())
        self.c.designator = "R37"
        self.b.pads.append(self.p)
        self.assertFalse(self.findings())

    def test_synthetic_demo_visible_to_host_and_human(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = quick_report(None, Path(tmp))
            summary = json.loads(report.with_name("summary.json").read_text(encoding="utf8"))
            row, = [c for c in summary["components"] if c["designator"] == "R1"]
            self.assertEqual((row["value"], row["value_source"]), ("10K", "device"))
            self.assertEqual([p["net"] for p in row["pins"]], ["GND", "GND"])
            html = report.read_text(encoding="utf8")
            self.assertIn('data-number="1" data-net="GND"', html)
            self.assertIn('data-number="2" data-net="GND"', html)
            self.assertIn("查看修复对比", html)
            compare = report.with_name("preview.html").read_text(encoding="utf8")
            self.assertIn("丝印移位", compare)
            self.assertNotIn(RULE, compare)
            data = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
            item, = [r for r in data["priority"] if r["rule"] == RULE]
            self.assertFalse(item["fixable"])
            self.assertEqual(item["ids"], ["R1-1", "R1-2"])
            self.assertIn("器件库", item["message"])
