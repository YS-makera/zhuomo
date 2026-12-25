"""Supply aliases, ambiguous annotations and multipart symbol resolution."""
import tempfile
import unittest
from pathlib import Path

from zhuomo.ai.semantic import resolve_supply, validate_semantic_payload
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot


class SupplyPins(unittest.TestCase):
    def test_raw_input_voltage_rails_are_not_control_signals(self):
        rails = {"VIN_RAW_5V", "VIN_RAW_12V", "vin_raw_3v3"}
        other = {"VIN_RAW_5V_EN", "SENSOR_5V_OUT", "VIN_RAW_SENSE", "VIN_RAW_5V_PG", "GND"}
        data = dict(critical_nets=["VIN_RAW_5V", "SENSOR_5V_OUT"], decoupling_pairs=[],
                    power_rail_min_width_mm={net: .30 for net in rails | other | {"VIN_RAW_24V"}})
        context = validate_semantic_payload(data, rails | other, set(), source="host-agent")
        self.assertEqual(set(context.power_rail_min_width_mm), rails)
        self.assertEqual(context.critical_nets, ["SENSOR_5V_OUT"])

    def test_aliases_and_numbered_pins_coexist(self):
        for name in ("VDD1", "VCC_1", "VDD_A", "VCC/VDD", "V33", "AVDD2", "VDDIO", "PVIN_1"):
            with self.subTest(name=name):
                info = resolve_supply(["LOCAL", "GND"], [dict(number="15", net="LOCAL", name=name)])
                self.assertEqual(info["power_net"], "LOCAL")
        for name in ("RESET", "VDD_EN", "CE", "VDD_SENSE", "TRIG", "VCC_OK"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resolve_supply(["VCC", "GND"], [dict(number="15", net="VCC", name=name)])

    def context(self, pins):
        summary = dict(components=[
            dict(designator="C1", nets=["VCC", "GND"]),
            dict(designator="C2", nets=["VCC", "GND"]),
            dict(designator="U1", nets=["VCC"], pins=[
                dict(number="4", name="VCC", net="VCC"), dict(number="7", name="VDD", net="VCC")])])
        rows = [dict(capacitor="C1", target="U1", target_pin=p) for p in pins]
        rows.append(dict(capacitor="C2", target="U1", target_pin="7"))
        return validate_semantic_payload(dict(critical_nets=[], decoupling_pairs=rows,
                                              power_rail_min_width_mm={}),
                                         {"VCC", "GND"}, {"C1", "C2", "U1"}, summary=summary)

    def test_pin_conflicts_rejected_in_both_orders(self):
        for pins in [(4, 7), (7, 4)]:
            ctx = self.context(pins)
            self.assertEqual(ctx.decoupling_pairs, {"C2": "U1"})
            self.assertNotIn("C1", ctx.pair_evidence)
            self.assertIn("冲突", str(ctx.review_items))
            self.assertEqual(ctx.dropped_count, 2)

    def test_same_pin_can_be_referenced_by_name_or_number(self):
        ctx = self.context(["04", "VCC", 4.0])
        self.assertEqual(ctx.dropped_count, 0)
        self.assertEqual(ctx.pair_evidence["C1"]["pins"][0]["number"], "4")


class Multipart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.device = [("DOCHEAD", "d", dict(docType="DEVICE", uuid="d")),
                       ("META", "META", dict(attributes={"Symbol": "s"}))]
        self.pcb = [("DOCHEAD", "pcb", dict(docType="PCB", uuid="pcb")),
                    ("COMPONENT", "u", dict(x=0, y=0)),
                    ("ATTR", "r", dict(parentId="u", key="Designator", value="U1")),
                    ("ATTR", "d", dict(parentId="u", key="Device", value="d")),
                    ("PAD", "a", dict(componentId="u", num="4", netName="VBAT")),
                    ("PAD", "b", dict(componentId="u", num="8", netName="VBAT"))]

    @staticmethod
    def symbol(part, num, name, uuid="s"):
        return [("DOCHEAD", uuid, dict(docType="SYMBOL", uuid=uuid)),
                ("PART", part, dict(title=part)),
                ("PIN", "p", dict(partId=part)),
                ("ATTR", "n", dict(partId=part, parentId="p", key="Pin Number", value=num)),
                ("ATTR", "v", dict(partId=part, parentId="p", key="Pin Name", value=name))]

    def pins(self, symbols, sch=()):
        for filename, lines in [("board.epcb2", self.device + symbols + self.pcb), ("board.esch2", sch)]:
            (self.root / filename).write_text("\n".join(
                format_log_line(t, i, k, body) for k, (t, i, body) in enumerate(lines)), encoding="utf8")
        return {p.pad_number: p.pin_name for p in load_project_snapshot(self.root).pads}

    def test_reused_local_ids_in_two_parts(self):
        symbols = self.symbol("A", "4", "RESET") + self.symbol("B", "8", "VDD")[1:]
        self.assertEqual(self.pins(symbols), {"4": "RESET", "8": "VDD"})

    def test_missing_pcb_symbol_uses_only_matching_schematic_uuid(self):
        sch = self.symbol("A", "4", "RESET") + self.symbol("B", "8", "VDD") + self.symbol("C", "4", "VCC", "other")
        self.assertEqual(self.pins([], sch), {"4": "RESET", "8": "VDD"})

    def test_schematic_component_supplies_missing_device_link(self):
        self.device = []
        sch = self.symbol("B", "8", "VDD") + [
            ("DOCHEAD", "page", dict(docType="SCH_PAGE", uuid="page")),
            ("COMPONENT", "comp", dict(partId="B")),
            ("ATTR", "dev", dict(parentId="comp", key="Device", value="d")),
            ("ATTR", "sym", dict(parentId="comp", key="Symbol", value="s")),
        ]
        self.assertEqual(self.pins([], sch)["8"], "VDD")
        sch[-2][2]["value"] = "unrelated"
        self.assertEqual(self.pins([], sch)["8"], "")

    def test_conflicting_names_stay_unknown(self):
        symbols = self.symbol("A", "4", "RESET") + self.symbol("B", "4", "VDD")
        self.assertEqual(self.pins(symbols)["4"], "")

    def test_pin_swaps_remain_unknown(self):
        self.pcb[1][2]["pinSwap"] = {"4": "8"}
        self.assertEqual(self.pins(self.symbol("A", "4", "VCC"))["4"], "")
