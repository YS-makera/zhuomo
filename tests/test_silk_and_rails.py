from pathlib import Path
import unittest

from zhuomo.models import (BoardSnapshot, ComponentInfo, PadInfo, SilkscreenInfo,
                           TrackInfo, ViaInfo)
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.electrical import power_tracks
from zhuomo.ai.semantic import validate_semantic_payload
from zhuomo.reporting.html_report import render_html


class EvidenceTests(unittest.TestCase):
    def test_real_labels_and_gap(self):
        b = BoardSnapshot(Path('test'), components=[ComponentInfo('a', 'C13', '', 20, 5)],
                          silkscreens=[SilkscreenInfo('s', 'a', 'C13', 'C13', 2, 4, 2, 1,
                                                     origin='LEFT_BOTTOM', angle=90),
                                       SilkscreenInfo('t', '', '', 'P<&', 8, 7, 2, 1, 4)],
                          vias=[ViaInfo('v', 1.5, 5, .6, .2), ViaInfo('w', 9.35, 7, .6, .2)])
        r = RuleEngine({}).run(b, only_rules={'MFG_SILKSCREEN_OVERLAP'})
        self.assertEqual(len(r.findings), 2)
        page = render_html(b, r, None, True)
        self.assertIn('data-silk="s"', page)
        self.assertIn('rotate(-90', page)
        self.assertIn('>P&lt;&amp;</text>', page)
        self.assertIn('data-conflict="t"', page)
        self.assertIn('净距 0.050', page)
        self.assertIn('包络重叠', page)
        self.assertNotIn('placeLabels(', page)

    def test_case_collision(self):
        nets = {'VCC', 'vcc'}
        payload = dict(critical_nets=[], decoupling_pairs=[], power_rail_min_width_mm={'VCC': .8})
        sem = validate_semantic_payload(payload, nets, set())
        self.assertEqual(sem.power_rail_min_width_mm, {'VCC': .8})
        b = BoardSnapshot(Path('.'), nets=list(nets), tracks=[
            TrackInfo(n, 0, 0, 1, 1, .2, net_name=n) for n in sorted(nets)])
        self.assertEqual([n for _, n, *_ in power_tracks(b, {}, sem)], ['VCC'])
        self.assertIn('大小写', str(sem.review_items))
        payload['power_rail_min_width_mm'] = {'Vcc': 1}
        self.assertFalse(validate_semantic_payload(payload, nets, set()).power_rail_min_width_mm)
        self.assertEqual(validate_semantic_payload(payload, {'VCC'}, set()).power_rail_min_width_mm, {'VCC': 1})

    def test_polarity_requires_evidence(self):
        c = ComponentInfo('a', 'C1', '', 1, 2)
        p = PadInfo('p', 'a', 'C1', '1', 0, 2, 1, 1, net_name='GND')
        n = PadInfo('n', 'a', 'C1', '2', 2, 2, 1, 1, net_name='5V in')
        b = BoardSnapshot(Path('.'), components=[c], pads=[p, n])
        def findings():
            return RuleEngine({}).run(b, only_rules={'ELEC_CAP_POLARITY'}).findings
        self.assertFalse(findings())
        c.positive_pad = '1'
        self.assertEqual(len(findings()), 1)
        self.assertFalse(findings()[0].fixable)
        n.net_name = '-5V'
        self.assertFalse(findings())
        n.net_name, p.net_name = 'GND', '+3V3'
        self.assertFalse(findings())

    def test_signed_footprint_requires_matched_plus_and_minus(self):
        from zhuomo.eda.polarity import positive_pad
        pads = [dict(num='2', centerX=-60, centerY=0), dict(num='1', centerX=60, centerY=0)]

        def bar(x, y, w, h):
            return dict(layerId=3, fillStyle="SOLID", path=[
                [x, y, "L", x+w, y, x+w, y+h, x, y+h, x, y]])

        signs = [bar(-70, 27, 20, 6), bar(-63, 15, 6, 30), bar(50, 27, 20, 6)]
        self.assertEqual(positive_pad(pads, signs), '2')
        self.assertFalse(positive_pad(pads, signs[:2]))
        self.assertFalse(positive_pad(pads, signs+[signs[0]]))
        signs[1]['layerId'] = 13
        self.assertFalse(positive_pad(pads, signs))

    def test_simulation_avoids_neighbors_without_altering_input(self):
        from zhuomo.fixer.engine import illustrate_silk
        from zhuomo.models import OutlineSegment
        from zhuomo.rules.manufacturing import silkscreen_to_geometry
        from dataclasses import replace
        a = SilkscreenInfo('a', '', '', 'A', 5, 5, .8, .8)
        b = replace(a, id='b', text='B', y_mm=6.1)
        board = BoardSnapshot(Path('.'), silkscreens=[a,b], vias=[ViaInfo('via',5,5,.5,.2)])
        cfg = {'rules': {'MFG_SILKSCREEN_OVERLAP': {'auto_fixable': True}}}
        r = RuleEngine(cfg).run(board, only_rules={'MFG_SILKSCREEN_OVERLAP'})
        self.assertFalse(illustrate_silk(board, r.findings, cfg))
        board.outlines = [OutlineSegment(id="o", points_mm=[(0,0),(10,0),(10,10),(0,10),(0,0)])]
        moves = illustrate_silk(board, r.findings, cfg)
        x, y = moves['a']
        moved = replace(a, x_mm=x, y_mm=y)
        self.assertGreater(silkscreen_to_geometry(moved).distance(silkscreen_to_geometry(b)), .1)
        self.assertEqual((a.x_mm, a.y_mm), (5,5))
        self.assertFalse(RuleEngine(cfg).run(replace(board, silkscreens=[moved, b]),
                         only_rules={'MFG_SILKSCREEN_OVERLAP'}).findings)
        r.preview = dict(blocked='只读', illustration_count=1)
        page = render_html(board, r, None, True, illustrations=moves)
        self.assertIn('data-example="a"', page)
        self.assertIn('只读几何示意', page)
        self.assertNotIn('@EXAMPLES@', page)

    def test_two_distinct_thresholds_and_static_warning(self):
        nets = ['5V in', '5V IN']
        b = BoardSnapshot(Path('.'), nets=nets, tracks=[
            TrackInfo(n, 0, 0, 1, 1, .2, net_name=n) for n in nets])
        payload = dict(critical_nets=[], decoupling_pairs=[],
                       power_rail_min_width_mm={'5V in': .8, '5V IN': 1})
        sem = validate_semantic_payload(payload, set(nets), set())
        self.assertEqual([(n, w) for _, n, w, _ in power_tracks(b, {}, sem)], [('5V in', .8), ('5V IN', 1)])
        for context in (None, sem):
            report = RuleEngine({}).run(b, semantic=context, only_rules={'ELEC_POWER_TRACE_WIDTH'})
            self.assertEqual(sum('大小写' in s for s in report.review_items), 1)

    def test_scoped_repair_on_synthetic_copy(self):
        import tempfile
        from tests.golden.generator import GoldenSpec, create_synthetic_eprj3
        from zhuomo.eda.eprj3_parser import load_project_snapshot
        from zhuomo.fixer.engine import FixEngine
        from zhuomo.reporting.fix_view import render_fix
        from zhuomo.rules.config import load_rules_config

        with tempfile.TemporaryDirectory() as tmp:
            board = create_synthetic_eprj3(Path(tmp), GoldenSpec('limited', defects=[
                {'type': 'silkscreen_overlap'}, {'type': 'dangling_net'}]))
            before = load_project_snapshot(board)
            raw = before.pcb_file.read_bytes()
            cfg = load_rules_config()
            engine = FixEngine(cfg)
            opts = dict(only_rules={'MFG_SILKSCREEN_OVERLAP'}, expected_source=before.source['sha256'])
            plan = engine.run(board, apply=False, **opts)
            self.assertEqual(raw, before.pcb_file.read_bytes())
            self.assertEqual([o.status for o in plan.operations], ['planned'])
            html = render_fix(before, plan)
            self.assertIn('class="silkPair"', html)
            self.assertIn('原始位置', html)
            self.assertIn('计划值', html)
            self.assertIn('八向搜索', html)
            op, = plan.operations
            self.assertLess(op.before['clearance_mm'], .1)
            self.assertGreaterEqual(op.after['clearance_mm'], .1)
            self.assertIn(f"估算净距 {op.after['clearance_mm']:.3f} mm", html)
            result = engine.run(board, apply=True, **opts)
            self.assertTrue(result.untouched_verified)
            self.assertEqual([o.status for o in result.operations], ['applied'])
            after = load_project_snapshot(board)
            report = RuleEngine(cfg).run(after, only_rules={'MFG_SILKSCREEN_OVERLAP', 'ELEC_DANGLING_NET'})
            self.assertEqual({f.rule_id for f in report.findings}, {'ELEC_DANGLING_NET'})
            self.assertIn('工程已变化', engine.run(board, apply=True, **opts).rollback_reason)
