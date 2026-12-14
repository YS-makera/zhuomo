"""Unit tests for `.eprj3` log parser, ticket precedence, deletions, and LF serialization."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from zhuomo.eda.eprj3_parser import format_log_line, parse_log_file, serialize_log_file, write_log_file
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


if __name__ == "__main__":
    unittest.main()
