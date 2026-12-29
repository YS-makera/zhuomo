"""Dense header legends: the safe window falls between the eight legacy rays."""
import math
import unittest
from dataclasses import replace
from pathlib import Path

from shapely.geometry import Point

from zhuomo.fixer.engine import illustrate_silk
from zhuomo.models import BoardSnapshot, OutlineSegment, PadInfo, SilkscreenInfo, ViaInfo
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.manufacturing import pad_to_geometry, silkscreen_to_geometry as envelope

RULE = "MFG_SILKSCREEN_OVERLAP"


class SilkSearch(unittest.TestCase):
    def setUp(self):
        self.label = s = SilkscreenInfo("s", "", "P100", "P100", 0, 0, 3.9, 1.5, origin="LEFT_BOTTOM")
        self.board = BoardSnapshot(
            Path("."),
            silkscreens=[s, replace(s, id="left", x_mm=-3.55), replace(s, id="above", y_mm=2.55),
                         replace(s, id="below", y_mm=-2.55)],
            pads=[PadInfo("p", "h", "H1", "1", 5.73, .75, 1.8, 1.8)],
            vias=[ViaInfo("v", 1.08, .44, .61, .2)],
            outlines=[OutlineSegment("edge", [(-6,-4), (8,-4), (8,5), (-6,5), (-6,-4)])])

    def search(self, board, **opts):
        cfg = {"rules": {RULE: dict(auto_fixable=True, **opts)}}
        findings = RuleEngine(cfg).run(board, only_rules={RULE}).findings
        self.assertTrue(any(f.element_ids[0] == "s" for f in findings))
        return illustrate_silk(board, findings, cfg).get("s")

    def test_narrow_window_and_repeatability(self):
        pos = self.search(self.board)
        self.assertIsNotNone(pos)
        self.assertEqual(pos, self.search(self.board))
        x, y = pos
        self.assertTrue(.45 < x <= .83 and .845 <= y < .95, pos)
        self.assertLess(math.hypot(x, y), 1.2)
        geom = envelope(replace(self.label, x_mm=x, y_mm=y))
        self.assertGreaterEqual(geom.distance(Point(1.08, .44)) - .305, .1)
        self.assertGreaterEqual(geom.distance(pad_to_geometry(self.board.pads[0])), .1)
        for other in self.board.silkscreens[1:]:
            self.assertGreater(geom.distance(envelope(other)), .1)

    def test_rotated_bottom_layer_and_through_pad(self):
        b = self.board
        bottom = replace(b,
            silkscreens=[replace(s, x_mm=-s.y_mm, y_mm=s.x_mm, layer_id=4, angle=90)
                         for s in b.silkscreens],
            pads=[replace(b.pads[0], x_mm=-.75, y_mm=5.73, layer_id=12),
                  PadInfo("top", "h", "H1", "2", -1, 2, 8, 8, layer_id=1)],
            vias=[replace(b.vias[0], x_mm=-.44, y_mm=1.08)])
        pos = self.search(bottom)
        self.assertIsNotNone(pos)
        self.assertTrue(.45 < pos[1] <= .83 and .845 <= -pos[0] < .95)
        self.assertEqual(bottom.silkscreens[0].angle, 90)

    def test_no_escape_through_limits(self):
        self.assertIsNone(self.search(self.board, max_shift_mm=.9))
        self.assertIsNone(self.search(self.board, min_clearance_mm=.2))
        self.assertIsNone(self.search(self.board, shift_step_mm=0))
        edge = OutlineSegment("edge", [(-6,-4), (8,-4), (8,2.3), (-6,2.3), (-6,-4)])
        self.assertIsNone(self.search(replace(self.board, outlines=[edge])))
