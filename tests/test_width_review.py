"""Offline review integration: real CLI, temp boards, no model or EDA needed."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.golden.generator import GoldenSpec, create_synthetic_eprj3
from zhuomo.cli import main


class WidthReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.board = create_synthetic_eprj3(self.root, GoldenSpec("review"))
        self.pcb = self.board / "pcb/PCB1.epcb2"
        self.labels = self.root / "labels.json"
        self.file = self.root / "review.json"
        self.html = self.root / "report.html"
        self.payload = dict(critical_nets=[], decoupling_pairs=[], power_rail_min_width_mm={"VCC": 0.8},
                            notes=["VCC <script>test</script>"])
        self.labels.write_text(json.dumps(self.payload), encoding="utf8")
        self.host = ("--semantic", str(self.labels))

    def invoke(self, *args, valid=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("socket.socket.connect",
                side_effect=AssertionError("unexpected network")):
            try:
                code = main(["check", str(self.board), "--offline-supply", "--no-doctor", "--json", *args])
            except SystemExit as exc:
                code = exc.code
        if valid:
            self.assertEqual(code, 0, err.getvalue())
            return json.loads(out.getvalue())
        self.assertNotEqual(code, 0)
        self.assertNotIn("Traceback", err.getvalue())

    def export(self, *args):
        report = self.invoke(*(args or self.host))
        self.assertIn("width_review", report)
        review = report["width_review"]
        return {"schema": review["schema"], "binding": review["binding"],
                "decisions": [{"net": n["net"], "action": "pending"} for n in review["networks"]]}

    def replay(self, data, *args, valid=True):
        self.file.write_text(json.dumps(data), encoding="utf8")
        return self.invoke(*(args or self.host), "--review", str(self.file), valid=valid)

    def test_unflagged_tracks_are_available_for_preview(self):
        self.payload["power_rail_min_width_mm"]["VCC"] = 0.5
        self.labels.write_text(json.dumps(self.payload), encoding="utf8")
        result = self.invoke(*self.host, "--html", str(self.html))
        self.assertIn("width_review", result)
        network, = result["width_review"]["networks"]
        self.assertEqual(network["net"], "VCC")
        self.assertEqual(network["original_count"], 0)
        self.assertEqual(network["segments"][0][3], "trk_vcc_1")
        self.assertAlmostEqual(network["segments"][0][2], 0.6, places=4)
        page = self.html.read_text(encoding="utf8")
        self.assertIn("导出复核", page)
        self.assertNotIn("<script>test</script>", page)
        self.assertNotIn(str(self.root), page)

    def test_four_decisions_recompute_without_touching_inputs(self):
        paths = [self.pcb, self.labels]
        before = [p.read_bytes() for p in paths]
        data = self.export()
        for action, threshold, count in [("pending", .8, 1), ("accept", .8, 1),
                                         ("static", .5, 0), ("custom", .75, 1)]:
            with self.subTest(action=action):
                decision = dict(net="VCC", action=action)
                if action == "custom":
                    decision["width_mm"] = threshold
                data["decisions"] = [decision]
                result = self.replay(data)
                self.assertEqual(result["semantic_context"]["power_rail_min_width_mm"]["VCC"], .8)
                net, = result["width_review"]["networks"]
                self.assertEqual(net["action"], action)
                self.assertEqual(net["effective_mm"], threshold)
                self.assertEqual(net["original_count"], 1)
                hits = [f for f in result["findings"] if f["rule_id"] == "ELEC_POWER_TRACE_WIDTH"]
                self.assertEqual(len(hits), count)
                if hits:
                    self.assertEqual(hits[0]["metadata"]["required_mm"], threshold)
                    self.assertEqual(hits[0]["metadata"]["eval_source"],
                                     "host-agent" if action == "pending" else "review")
        self.assertEqual(before, [p.read_bytes() for p in paths])

    def test_static_mode_has_no_model_advice_and_honors_tolerance(self):
        data = self.export("--static-only")
        data["decisions"] = [dict(net="VCC", action="accept")]
        self.replay(data, "--static-only", valid=False)
        for delta, expected in [(0.00009, 0), (0.00011, 1)]:
            data["decisions"] = [dict(net="VCC", action="custom", width_mm=.6 + delta)]
            result = self.replay(data, "--static-only")
            net, = result["width_review"]["networks"]
            self.assertIsNone(net["suggested_mm"])
            self.assertEqual(net["count"], expected)
            self.assertEqual(result["stats"]["total_findings"], expected)

    def test_project_config_and_semantic_changes_require_new_review(self):
        data = self.export()
        config = self.root / "changed.yaml"
        config.write_text("rules:\n  ELEC_POWER_TRACE_WIDTH:\n    default_min_width_mm: 0.4\n")
        self.replay(data, *self.host, "--config", str(config), valid=False)
        self.replay(data, "--static-only", valid=False)
        for path in (self.labels, self.pcb, next(self.board.rglob("*.esch2")), next(self.board.glob("*.eprj3"))):
            with self.subTest(file=path.name):
                before = path.read_bytes()
                try:
                    if path == self.labels:
                        path.write_text(json.dumps(dict(self.payload, notes=["changed"])))
                    else:
                        path.write_bytes(before + b"\n")
                    self.replay(data, valid=False)
                finally:
                    path.write_bytes(before)

    def test_rejects_invalid_or_extra_decisions_and_unknown_schema(self):
        data = self.export()
        d, = data["decisions"]
        cases = [[], [d, d], [dict(d, net="GND")], [dict(d, action="write")],
                 [dict(d, width_mm=.7)], [dict(d, action="custom")]]
        cases.extend([[dict(d, action="custom", width_mm=w)] for w in
                      (None, True, 0, 10.1, "0.8", float("inf"), float("nan"))])
        for decisions in cases:
            with self.subTest(decisions=decisions):
                self.replay(dict(data, decisions=decisions), valid=False)
        self.replay(dict(data, schema="other"), valid=False)
        self.replay(dict(data, command="fix"), valid=False)

    def test_review_never_calls_live_model_or_overwrites_inputs(self):
        data = self.export()
        with patch("urllib.request.urlopen", side_effect=AssertionError("live")):
            self.replay(data, "--provider", "moonshot", valid=False)
            self.replay(data, *self.host, "--rules", "MFG_VIA_TO_EDGE", valid=False)
        for path in (self.pcb, self.labels, self.file):
            before = path.read_bytes()
            self.invoke(*self.host, "--review", str(self.file), "--output", str(path), valid=False)
            self.assertEqual(path.read_bytes(), before)

    def test_review_cannot_overwrite_initial_reports(self):
        data = self.export()
        self.file.write_text(json.dumps(data), encoding="utf8")
        for option, name in (("--html", "first.html"), ("--output", "first.json")):
            original = self.root / name
            original.write_bytes(b"original")
            self.invoke(*self.host, "--review", str(self.file), option, str(original), valid=False)
            self.assertEqual(original.read_bytes(), b"original")

    def test_nested_project_descriptor_is_bound(self):
        self.board = self.root
        data = self.export()
        next(self.board.rglob("*.eprj3")).write_text("changed")
        self.replay(data, valid=False)

    def test_duplicate_fields_rejected_and_review_attribution_kept(self):
        data = self.export()
        data["decisions"][0]["action"] = "accept"
        result = self.replay(data)
        self.assertTrue(any(s.startswith("仅复核") for s in result["review_items"]))
        self.file.write_text(json.dumps(data).replace('"action":', '"action":"pending","action":'))
        self.invoke(*self.host, "--review", str(self.file), valid=False)

    def test_multiple_rails_recompute_independently_including_fallback(self):
        lines = self.pcb.read_text(encoding="utf8").splitlines(keepends=True)
        idx = next(i for i, line in enumerate(lines) if "trk_vcc_1" in line)
        second = lines[idx].replace("trk_vcc_1", "trk_vbat_1").replace("VCC", "VBAT")
        header, body = second.split("||", 1)
        lines.insert(idx + 1, json.dumps(dict(json.loads(header), ticket=999)) + "||" + body)
        self.pcb.write_text("".join(lines), encoding="utf8")
        data = self.export()
        decisions = {d["net"]: d for d in data["decisions"]}
        self.assertEqual(set(decisions), {"VCC", "VBAT"})
        for vcc, vbat in [(False, False), (True, False), (False, True), (True, True)]:
            decisions["VCC"]["action"] = "accept" if vcc else "static"
            decisions["VBAT"].update(action="custom", width_mm=.8 if vbat else .5)
            result = self.replay(data)
            rails = {n["net"]: n for n in result["width_review"]["networks"]}
            self.assertEqual(rails["VBAT"]["original_source"], "static_fallback")
            self.assertIsNone(rails["VBAT"]["suggested_mm"])
            hits = {f["metadata"]["net"] for f in result["findings"] if f["rule_id"] == "ELEC_POWER_TRACE_WIDTH"}
            self.assertEqual(hits, {net for net, flag in (("VCC", vcc), ("VBAT", vbat)) if flag})
            self.assertEqual({name for name, n in rails.items() if n["count"]}, hits)

    def test_rule_filter_omits_width_review(self):
        report = self.invoke(*self.host, "--rules", "MFG_VIA_TO_EDGE")
        self.assertFalse(report.get("width_review"))

    def test_live_source_displays_provenance_but_has_no_replay_binding(self):
        body = {"model": "returned", "choices": [{"message": {"content": json.dumps(self.payload)}}]}
        with patch.dict(os.environ, MOONSHOT_API_KEY="secret-for-test"), \
                patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())):
            report = self.invoke("--provider", "moonshot", "--model", "requested", "--html", str(self.html))
        self.assertIn("width_review", report)
        wr = report["width_review"]
        self.assertIsNone(wr["binding"])
        self.assertEqual((wr["provider"], wr["model"], wr["returned_model"]),
                         ("月之暗面", "requested", "returned"))
        self.assertNotIn("secret-for-test", self.html.read_text(encoding="utf8"))
