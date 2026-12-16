"""Unit tests for `.eprj3` log parser, ticket precedence, deletions, and LF serialization."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from zhuomo.eda.eprj3_parser import (
    format_log_line,
    load_project_snapshot,
    parse_log_file,
    serialize_log_file,
    write_log_file,
)
from zhuomo.models import mil_to_mm, mm_to_mil


class Eprj3ParserTests(unittest.TestCase):
    def test_ticket_precedence_and_tombstone_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            epcb = Path(tmp) / "test.epcb2"
            content = "\n".join(
                [
                    format_log_line("DOCHEAD", "pcb1", 1, {"docType": "PCB", "uuid": "pcb1"}),
                    format_log_line("VIA", "v1", 2, {"x": 100, "y": 100, "diameter": 24, "holeDiameter": 12}),
                    format_log_line("VIA", "v1", 5, {"x": 200, "y": 300, "diameter": 24, "holeDiameter": 12}),
                    format_log_line("LINE", "l_del", 3, {"layerId": 1, "startX": 0, "startY": 0, "endX": 10, "endY": 0}),
                    format_log_line("LINE", "l_del", 6, ""),
                ]
            ) + "\n"
            epcb.write_bytes(content.encode("utf-8"))

            parsed = parse_log_file(epcb)
            self.assertEqual(len(parsed.documents), 1)
            active = parsed.documents[0].active_records()
            self.assertIn(("VIA", "v1"), active)
            self.assertEqual(active[("VIA", "v1")].body["x"], 200)
            self.assertEqual(active[("VIA", "v1")].ticket, 5)
            self.assertNotIn(("LINE", "l_del"), active)

    def test_strict_lf_serialization_and_unit_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            epcb = Path(tmp) / "lf.epcb2"
            epcb.write_bytes(
                (format_log_line("DOCHEAD", "pcb1", 1, {"docType": "PCB", "uuid": "pcb1"}) + "\n").encode("utf-8")
            )
            parsed = parse_log_file(epcb)
            out_path = Path(tmp) / "out.epcb2"
            write_log_file(parsed, out_path)
            raw = out_path.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            self.assertTrue(raw.endswith(b"|\n"))
            self.assertAlmostEqual(mil_to_mm(mm_to_mil(0.30)), 0.30, places=9)
            self.assertIn("||", serialize_log_file(parsed))

    def test_real_eda_record_shapes_and_multi_pcb_selection(self) -> None:
        """真实 EDA 4.1.78 的字段形态：centerX/defaultPad/STRING/LAYER_PHYS 数组 id，且空模板 PCB1 不能抢走选择。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "probe.eprj3"
            pcb_dir = Path(tmp) / "pcb"
            pcb_dir.mkdir(parents=True)
            (pcb_dir / "PCB1.epcb2").write_bytes(
                (format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}) + "\n").encode("utf-8")
            )
            records = [
                format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb2"}),
                format_log_line("LAYER_PHYS", '["LAYER_PHYS",1]', 2, {"thickness": 1.379}),
                format_log_line("LAYER_PHYS", '["LAYER_PHYS",2]', 3, {"thickness": 1.378}),
                format_log_line(
                    "PAD",
                    "pad1",
                    4,
                    {
                        "layerId": 1,
                        "num": "1",
                        "centerX": 300,
                        "centerY": 300,
                        "defaultPad": {"padType": "ELLIPSE", "width": 60, "height": 60},
                    },
                ),
                format_log_line(
                    "VIA", "via1", 5, {"centerX": 500, "centerY": 500, "viaDiameter": 40, "holeDiameter": 20}
                ),
                format_log_line(
                    "STRING", "txt1", 6, {"layerId": 3, "x": 300, "y": 900, "text": "R1", "fontSize": 45}
                ),
                format_log_line(
                    "LINE",
                    "trk1",
                    7,
                    {"layerId": 1, "startX": 300, "startY": 300, "endX": 700, "endY": 300, "width": 20},
                ),
            ]
            (pcb_dir / "PCB2.epcb2").write_bytes(("\n".join(records) + "\n").encode("utf-8"))
            proj.write_text(json.dumps({"name": "probe", "format": "folder"}), encoding="utf-8")

            snap = load_project_snapshot(proj)
            self.assertEqual(snap.pcb_file.name, "PCB2.epcb2")
            self.assertEqual(snap.layer_count, 2)
            self.assertEqual(len(snap.pads), 1)
            pad = snap.pads[0]
            self.assertAlmostEqual(pad.x_mm, mil_to_mm(300), places=6)
            self.assertAlmostEqual(pad.y_mm, mil_to_mm(300), places=6)
            self.assertAlmostEqual(pad.width_mm, mil_to_mm(60), places=6)
            self.assertEqual(pad.pad_number, "1")
            self.assertEqual(pad.shape, "ELLIPSE")
            self.assertEqual(len(snap.vias), 1)
            self.assertAlmostEqual(snap.vias[0].x_mm, mil_to_mm(500), places=6)
            self.assertAlmostEqual(snap.vias[0].diameter_mm, mil_to_mm(40), places=6)
            self.assertEqual(len(snap.silkscreens), 1)
            self.assertEqual(snap.silkscreens[0].text, "R1")
            self.assertEqual(len(snap.tracks), 1)
            self.assertEqual(snap.tracks[0].layer_id, 1)

    def test_real_pour_nested_path_is_parsed(self) -> None:
        """真实 EDA 覆铜边框的 path 是「源数组的数组」，必须能解析出面积多边形。"""
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "pour.eprj3"
            pcb_dir = Path(tmp) / "pcb"
            pcb_dir.mkdir(parents=True)
            records = [
                format_log_line("DOCHEAD", "", 1, {"docType": "PCB", "uuid": "pcb1"}),
                format_log_line(
                    "POUR",
                    "pour1",
                    2,
                    {
                        "netName": "GND",
                        "layerId": 1,
                        "name": "GND_TOP",
                        "path": [[15, 15, "L", 15, 1385, 1985, 1385, 1985, 15, 15, 15]],
                        "pourType": {"pourType": "SOLID"},
                    },
                ),
            ]
            (pcb_dir / "PCB1.epcb2").write_bytes(("\n".join(records) + "\n").encode("utf-8"))
            proj.write_text(json.dumps({"name": "pour", "format": "folder"}), encoding="utf-8")

            snap = load_project_snapshot(proj)
            self.assertEqual(len(snap.pours), 1)
            pour = snap.pours[0]
            self.assertEqual(pour.net_name, "GND")
            self.assertEqual(pour.layer_id, 1)
            self.assertGreaterEqual(len(pour.points_mm), 4)
            self.assertAlmostEqual(pour.points_mm[0][0], mil_to_mm(15), places=6)


if __name__ == "__main__":
    unittest.main()
