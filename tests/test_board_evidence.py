"""Read-only evidence for the host Agent. Fixtures contain no third-party designs."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from zhuomo.ai.semantic import build_circuit_summary
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.eda.route import measure_path
from zhuomo.models import BoardSnapshot, ComponentInfo, PadInfo, TrackInfo, CheckReport, Finding


class PinEvidence(unittest.TestCase):
    def board(self, *, device="d", swap=False, nc="yes", extra=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        pcb = [
            ("DOCHEAD", "pcb", dict(docType="PCB", uuid="pcb")),
            ("COMPONENT", "j", dict(x=0, y=0, pinSwap=swap)),
            ("ATTR", "r", dict(parentId="j", key="Designator", value="J1")),
            ("ATTR", "d", dict(parentId="j", key="Device", value="d")),
            ("PAD", "a", dict(componentId="j", num="A5", netName="")),
            ("PAD", "b", dict(componentId="j", num="B5", netName="VBUS")),
        ]
        sch = [
            ("DOCHEAD", "s", dict(docType="SYMBOL", uuid="s")),
            ("PIN", "p", dict(partId="A")),
            ("ATTR", "n", dict(parentId="p", partId="A", key="Pin Number", value="A5")),
            ("ATTR", "v", dict(parentId="p", partId="A", key="Pin Name", value="CC1")),
            ("DOCHEAD", "page", dict(docType="SCH_PAGE", uuid="page")),
            ("COMPONENT", "usb-1", dict(partId="A")),
            ("ATTR", "des", dict(parentId="usb-1", key="Designator", value="J1")),
            ("ATTR", "dev", dict(parentId="usb-1", key="Device", value=device)),
            ("ATTR", "sym", dict(parentId="usb-1", key="Symbol", value="s")),
            ("ATTR", "nc", dict(parentId="usb-1-p", key="NO_CONNECT", value=nc)),
            *extra,
        ]
        for name, rows in [("a.epcb2", pcb), ("a.esch2", sch)]:
            (root / name).write_text("\n".join(format_log_line(t, i, k, body)
                for k, (t, i, body) in enumerate(rows)), encoding="utf8")
        return load_project_snapshot(root)

    def test_optional_empty_pin_with_traceable_nc(self):
        board = self.board()
        compact = build_circuit_summary(board)
        self.assertEqual(compact["components"][0]["pins"], [dict(number="B5", name="", net="VBUS")])
        full = build_circuit_summary(board, all_pins=True)
        a, b = full["components"][0]["pins"]
        self.assertEqual((a["number"], a["name"], a["net"], a["pad_id"]), ("A5", "CC1", "", "a"))
        self.assertEqual(a["no_connect"]["attr_id"], "nc")
        self.assertEqual(a["no_connect"]["page_id"], "page")
        self.assertIsNone(b["no_connect"])
        self.assertEqual(build_circuit_summary(board), compact)

    def test_empty_net_is_not_an_nc_marker(self):
        for kwargs in [dict(device="different"), dict(swap=True), dict(nc="no"),
                       dict(extra=[("ATTR", "nc", None)]),
                       dict(extra=[("COMPONENT", "other", {}),
                                   ("ATTR", "r2", dict(parentId="other", key="Designator", value="J1"))])]:
            with self.subTest(kwargs=kwargs):
                full = build_circuit_summary(self.board(**kwargs), all_pins=True)
                self.assertIsNone(full["components"][0]["pins"][0]["no_connect"])

    def test_conflicting_nc_and_other_symbol_part_stay_unknown(self):
        for extra in [[("ATTR", "nc2", dict(parentId="usb-1-p", key="NO_CONNECT", value="no"))],
                      [("COMPONENT", "usb-1", dict(partId="B"))],
                      [("COMPONENT", "usb-1", dict(partId="A", pinSwap=True))]]:
            with self.subTest(extra=extra):
                full = build_circuit_summary(self.board(extra=extra), all_pins=True)
                self.assertIsNone(full["components"][0]["pins"][0]["no_connect"])

    def test_topology_is_conditional_and_pagination_is_local(self):
        board = self.board()
        board.components.extend([ComponentInfo("u", "U2", "", 1, 1), ComponentInfo("r", "R1", "", 2, 1)])
        board.pads.extend([PadInfo("s", "u", "U2", "5", 1, 1, 1, 1, net_name="I2C_SDA"),
                           PadInfo("r1", "r", "R1", "1", 2, 1, 1, 1, net_name="I2C_SDA"),
                           PadInfo("r2", "r", "R1", "2", 3, 1, 1, 1, net_name="VCC")])
        page = build_circuit_summary(board, max_components=1, all_pins=True)
        self.assertNotIn("topology_review", page)
        self.assertNotIn("topology_review", build_circuit_summary(board, offset=1, all_pins=True))
        rows = build_circuit_summary(board, all_pins=True)["topology_review"]
        self.assertEqual({r["kind"] for r in rows}, {"cc", "i2c"})
        i2c = next(row for row in rows if row["kind"] == "i2c")
        self.assertEqual(i2c["resistor_branches"], [{"ref": "R1", "other_net": "VCC"}])
        self.assertIn("U2.5", i2c["endpoints"])
        board.pads.pop()
        rows = build_circuit_summary(board, all_pins=True)["topology_review"]
        self.assertEqual(next(r for r in rows if r["kind"] == "i2c")["resistor_branches"], [])


class RouteEvidence(unittest.TestCase):
    def setUp(self):
        self.board = BoardSnapshot(Path("."), copper_stack=[1, 2], pads=[
            PadInfo("a", "c", "C3", "1", .0002, 0, 1, 1, net_name="V"),
            PadInfo("z", "u", "U2", "8", 3, 4, 1, 1, layer_id=12, net_name="V"),
        ], tracks=[
            TrackInfo("b", 0, 4, 0, 0, .2, net_name="V"),
            TrackInfo("end", 0, 4, 3, 4, .3, net_name="V"),
            TrackInfo("dead", 0, 4, 0, 9, .5, net_name="V"),
        ])

    def route(self):
        return measure_path(self.board, "C3.1", "U2.8")

    def test_shortest_ordered_path_ignores_branch_other_net_layer_and_arc(self):
        self.board.tracks.extend([
            TrackInfo("foreign", 0, 0, 3, 4, .1, net_name="X"),
            TrackInfo("other_layer", 0, 0, 3, 4, .1, layer_id=2, net_name="V"),
            TrackInfo("arc", 0, 0, 3, 4, .1, net_name="V", points_mm=[(0, 0), (3, 4)]),
            TrackInfo("long", 0, 9, 3, 4, .1, net_name="V"),
        ])
        r = self.route()
        self.assertTrue(r["ok"])
        self.assertEqual(r["length_mm"], 7)
        self.assertAlmostEqual(r["direct_mm"], 5, places=3)
        self.assertEqual([t["id"] for t in r["segments"]], ["b", "end"])
        self.assertEqual(r["segments"][0]["from_mm"], [0, 0])
        self.assertEqual(r["segments"][1]["width_mm"], .3)
        self.assertIn("铜", r["scope"])

    def test_disconnected_or_missing_endpoint_cannot_be_measured(self):
        for change in ("gap", "layer", "far", "net", "blank", "duplicate", "arc", "mirror"):
            with self.subTest(change=change):
                board = copy.deepcopy(self.board)
                if change == "gap":
                    board.tracks[1].start_x_mm = .0001
                elif change == "layer":
                    board.tracks[0].layer_id = 2
                elif change == "far":
                    board.pads[1].x_mm += .01
                elif change == "net":
                    board.pads[0].net_name = "X"
                elif change == "blank":
                    for p in board.pads:
                        p.net_name = ""
                elif change == "duplicate":
                    board.pads.append(board.pads[0])
                elif change == "arc":
                    board.tracks[1].points_mm = [(0, 4), (3, 4)]
                else:
                    board.components.append(ComponentInfo("c", "C3", "", 0, 0, layer_id=2))
                r = measure_path(board, "C3.1", "U2.8")
                self.assertFalse(r["ok"])
                self.assertIsNone(r["length_mm"])
                self.assertTrue(r["reason"])

    def test_parser_defaults_must_not_create_a_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            for missing in ("startX", "layerId", "width", "centerX", None):
                with self.subTest(missing=missing):
                    a = dict(designator="C3", num="1", netName="V", centerX=0, centerY=0, layerId=1)
                    line = dict(netName="V", layerId=1, startX=0, startY=0, endX=30, endY=0, width=5)
                    if missing == "centerX":
                        del a[missing]
                    elif missing:
                        del line[missing]
                    rows = [("DOCHEAD", "pcb", dict(docType="PCB", uuid="pcb")),
                            ("PAD", "a", a),
                            ("PAD", "b", dict(designator="U2", num="8", netName="V",
                                              centerX=30, centerY=0, layerId=1)),
                            ("LINE", "l", line)]
                    (Path(tmp) / "board.epcb2").write_text("\n".join(
                        format_log_line(t, i, k, body) for k, (t, i, body) in enumerate(rows)), encoding="utf8")
                    r = measure_path(load_project_snapshot(tmp), "C3.1", "U2.8")
                    self.assertEqual(r["ok"], missing is None)

    def test_pad_center_does_not_bridge_two_nearby_endpoints(self):
        self.board.tracks.append(TrackInfo("close", .0004, 0, 3, 4, .2, net_name="V"))
        self.assertFalse(self.route()["ok"])


class WidthGroups(unittest.TestCase):
    def test_groups_preserve_ids_and_rank_relative_shortfall_not_count(self):
        from zhuomo.reporting.formatter import format_check_report
        report = CheckReport(".", "static")
        for net, width, tid in [("VCC", .4, "a"), ("VCC", .3, "b"), ("VBUS", .15, "c")]:
            report.findings.append(Finding(
                "ELEC_POWER_TRACE_WIDTH", "electrical", "warning", tid, element_ids=[tid],
                metadata=dict(net=net, width_mm=width, required_mm=.5, eval_source="static")))
        report.findings.append(Finding("OTHER", "other", "warning", "test"))
        data = json.loads(format_check_report(report, as_json=True))
        self.assertEqual(len(data["findings"]), 4)
        groups = data["width_groups"]
        self.assertEqual([g["net"] for g in groups], ["VBUS", "VCC"])
        self.assertEqual(groups[1]["element_ids"], ["a", "b"])
        self.assertEqual(groups[1]["min_width_mm"], .3)
        self.assertIn("线宽分组", format_check_report(report))
