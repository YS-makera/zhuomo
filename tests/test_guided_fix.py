import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zhuomo.cli import main
from zhuomo.first_run import sample
from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot


class GuidedFix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = sample(self.root)
        self.pcb = self.project / "demo.epcb2"
        self.page = self.project / "page.esch2"
        with self.pcb.open("a", encoding="utf8") as stream:
            stream.write(format_log_line("STRING", "free", 501, {
                "layerId": 3, "text": "P2", "x": 4/.0254, "y": 12/.0254, "fontSize": 28})+"\n")
        self.raw = self.pcb.read_bytes()
        self.pick = self.root / "pick.json"

    def damage(self):
        self.page.write_text(format_log_line("DOCHEAD","s",1,dict(docType="SCH_PAGE",uuid="s"))+"\n"
            +format_log_line("LINE","a",2,dict(lineGroup="lost",startX=1,startY=2,endX=4,endY=2))+"\n",
            encoding="utf8")

    def run_cli(self, cmd, *args, code=0):
        with redirect_stdout(io.StringIO()) as out:
            rc = main([cmd, str(self.project), "--json", *map(str,args)])
        self.assertEqual(rc, code, out.getvalue()[:400])
        return json.loads(out.getvalue())

    def choose(self, damaged=False):
        if damaged:
            self.damage()
        self.check = self.run_cli("check","--quick","--preview","--report-dir",self.root)
        preview = self.check["preview"]
        self.assertEqual(preview["planned"], 2)
        html = Path(preview["html"]).read_text(encoding="utf8")
        self.assertIn("导出所选", html)
        self.assertNotIn("--apply", html)
        self.selection = preview["selection"]
        self.selection["items"] = [item for item in self.selection["items"] if item["element_id"]=="free"]
        self.assertEqual(len(self.selection["items"]), 1)
        self.pick.write_text(json.dumps(self.selection), encoding="utf8")

    def fix(self, *args, code=0):
        return self.run_cli("fix","--selection",self.pick,"--offline-supply",*args,code=code)

    def test_export_apply_one_undo(self):
        self.choose()
        self.assertEqual([o["element_id"] for o in self.fix()["operations"]], ["free"])
        self.assertEqual(self.raw, self.pcb.read_bytes())
        result = self.fix("--apply","--no-drc")
        self.assertTrue(result["applied"])
        self.assertTrue(result["untouched_verified"])
        self.assertEqual(len(result["operations"]),1)
        changed = self.pcb.read_bytes()
        self.assertTrue(changed.startswith(self.raw))
        self.assertNotIn(b"R1-name", changed[len(self.raw):])
        undo = self.run_cli("undo")
        self.assertFalse(undo["applied"])
        self.assertEqual(self.pcb.read_bytes(), changed)
        self.assertTrue(self.run_cli("undo","--apply","--expect-source",undo["source_sha256"])["applied"])
        self.assertEqual(self.pcb.read_bytes(), self.raw)
        with self.assertRaises(SystemExit):
            self.run_cli("undo")

    def test_silk_restriction_preserves_schematic(self):
        self.choose(True)
        self.assertEqual(self.check["preview"]["scope"], "silkscreen")
        original = self.page.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_cli("fix","--no-drc","--apply")
        with self.assertRaises(SystemExit):
            self.fix("--no-drc","--apply")
        with self.assertRaises(SystemExit):
            self.fix("--rules","ELEC_DANGLING_NET")
        with patch("zhuomo.cli._make_drc_runner",return_value=lambda _: dict(passed=True,violationCount=0)):
            self.assertTrue(self.fix("--apply")["applied"])
        self.assertEqual(self.page.read_bytes(), original)
        self.assertEqual(len(load_project_snapshot(self.project).source["issues"]),1)

    def test_selection_is_bound(self):
        self.choose()
        self.selection["items"][0]["element_id"]="R1-name"
        self.pick.write_text(json.dumps(self.selection), encoding="utf8")
        self.assertTrue(self.fix("--apply","--no-drc",code=1)["rollback_reason"])
        self.assertEqual(self.raw,self.pcb.read_bytes())
        self.selection["items"]=[]
        self.pick.write_text(json.dumps(self.selection),encoding="utf8")
        with self.assertRaises(SystemExit):
            self.fix("--apply","--no-drc")
        self.choose()
        self.pcb.write_bytes(self.raw+b"\n")
        with self.assertRaises(SystemExit):
            self.fix("--apply","--no-drc")

    def test_undo_refuses_new_edits_and_modified_backup(self):
        self.choose()
        result = self.fix("--apply","--no-drc")
        post = self.pcb.read_bytes()
        self.pcb.write_bytes(post+b"\n")
        with self.assertRaises(SystemExit):
            self.run_cli("undo")
        self.assertEqual(self.pcb.read_bytes(),post+b"\n")
        self.pcb.write_bytes(post)
        (Path(result["backup_path"])/self.pcb.name).write_bytes(b"bad")
        with self.assertRaises(SystemExit):
            self.run_cli("undo")
        self.assertEqual(self.pcb.read_bytes(),post)

    def test_restrict_open_outline_and_missing_page(self):
        self.damage()
        self.pcb.write_bytes(b"".join(line for line in self.raw.splitlines(keepends=True) if b"edge-1" not in line))
        for page in (self.page.read_bytes(), b""):
            self.page.write_bytes(page)
            result = self.run_cli("check", "--quick", "--preview", "--report-dir", self.root)
            self.assertIn("blocked", result["preview"])
            self.pcb.write_bytes(self.raw)

    def test_locked_component_and_rounded_outline(self):
        self.damage()
        self.pcb.write_bytes(b"".join(line for line in self.raw.splitlines(keepends=True) if b"edge-" not in line))
        with self.pcb.open("a", encoding="utf8") as stream:
            stream.write(format_log_line("POLY", "outline", 600, {
                "layerId": 11, "path": ["R", 0, 20/.0254, 36/.0254, 20/.0254, 0, 30]})+"\n")
            stream.write(format_log_line("COMPONENT", "R1", 601, dict(
                x=12/.0254, y=4/.0254, angle=0, layerId=1, locked=True))+"\n")
        result = self.run_cli("check", "--quick", "--preview", "--report-dir", self.root)
        self.assertEqual(result["preview"]["scope"], "silkscreen")
        items = result["preview"]["selection"]["items"]
        self.assertEqual([i["element_id"] for i in items], ["free"])

    def test_undo_requires_fresh_binding_and_custom_log(self):
        self.choose()
        log = self.root / "saved.json"
        self.fix("--apply", "--no-drc", "--fix-log", log)
        post = self.pcb.read_bytes()
        for opts in ([], ["--expect-source", "wrong"]):
            with self.assertRaises(SystemExit):
                self.run_cli("undo", "--apply", "--fix-log", log, *opts)
            self.assertEqual(self.pcb.read_bytes(), post)
        result = self.run_cli("undo", "--fix-log", log)
        self.run_cli("undo", "--fix-log", log, "--apply", "--expect-source", result["source_sha256"])
        self.assertEqual(self.pcb.read_bytes(), self.raw)

    def test_duplicated_or_injected_edits_are_rejected(self):
        self.choose()
        item, = self.selection["items"]
        for bad in ([item, item], [dict(item, x_mm=1)]):
            self.selection["items"] = bad
            self.pick.write_text(json.dumps(self.selection), encoding="utf8")
            with self.assertRaises(SystemExit):
                self.fix("--apply", "--no-drc")
            self.assertEqual(self.pcb.read_bytes(), self.raw)

    def test_post_drc_schematic_drift_rolls_back_only_pcb(self):
        self.choose(True)
        def runner(_):
            if self.pcb.read_bytes() != self.raw:
                self.page.write_bytes(b"external change")
            return dict(passed=True, violationCount=0)
        with patch("zhuomo.cli._make_drc_runner",return_value=runner):
            result = self.fix("--apply", code=1)
        self.assertTrue(result["rolled_back"])
        self.assertEqual(self.pcb.read_bytes(), self.raw)
        self.assertEqual(self.page.read_bytes(), b"external change")

    def test_replay_all_five_types(self):
        from tests.golden.generator import GoldenSpec, create_synthetic_eprj3, default_test_supply_client
        from zhuomo.fixer.engine import FixEngine
        from zhuomo.rules.config import load_rules_config
        project = create_synthetic_eprj3(self.root, GoldenSpec(name="replay", defects=[
            {"type": "silkscreen_overlap"}, {"type": "via_to_edge", "clearance_mm": .20},
            {"type": "board_outline_open", "gap_mm": .5}, {"type": "missing_lcsc"}, {"type": "dangling_net"}]))
        engine = FixEngine(load_rules_config(), supply_client=default_test_supply_client())
        plan = engine.run(project).selection
        self.assertEqual(len(plan["items"]), 5)
        applied = engine.run(project, selection=json.loads(json.dumps(plan)), apply=True)
        self.assertTrue(applied.applied, applied.rollback_reason)
        self.assertEqual(len(applied.operations), 5)

    def test_reject_log_alias_and_keep_backup_receipt(self):
        self.choose()
        self.fix("--apply", "--no-drc", "--fix-log", self.pcb, code=1)
        self.assertEqual(self.pcb.read_bytes(), self.raw)
        result = self.fix("--apply", "--no-drc")
        receipt = Path(result["backup_path"]) / "fix_log.json"
        plan = self.run_cli("undo", "--fix-log", receipt)
        self.assertEqual(plan["source_sha256"], result["undo"]["after"])
