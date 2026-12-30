import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zhuomo.cli import main, _make_drc_runner
from zhuomo.eda.cli_bridge import LcedaCliBridge
from zhuomo.first_run import sample


class LiveFixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolve: on Windows CI runners TEMP can carry an 8.3 short name
        # (RUNNER~1) while Path.resolve()/as_uri() report the long form.
        self.root = Path(tmp.name).resolve()
        self.project = sample(self.root)
        self.pcb = self.project / "demo.epcb2"
        self.original = self.pcb.read_bytes()
        self.html = self.root / "result.html"
        self.cmd = ["fix", str(self.project), "--apply", "--json", "--offline-supply",
                    "--html", str(self.html)]

    def test_single_command_keeps_document_checks_and_validates_result(self):
        response = dict(state="passed", totalCount=0, failedItems=0, violations=[])
        with patch.object(LcedaCliBridge,"doctor",return_value=dict(available=True,connected=True)), \
             patch.object(LcedaCliBridge,"list_sessions",return_value=[]), \
             patch.object(LcedaCliBridge,"open_project",return_value="s"), \
             patch.object(LcedaCliBridge,"close_session") as close, \
             patch.object(LcedaCliBridge,"invoke",return_value=response) as invoke:
            runner = _make_drc_runner(None)
            self.assertTrue(runner(self.project)["passed"])
            self.assertEqual(invoke.call_count, 1)
            code = invoke.call_args.args[1]
            for step in ("getReadyState", "waitForDocumentReady", "getCurrentDocumentInfo"):
                self.assertLess(code.index(step),code.index("checkDetailed"))
            invoke.return_value = "活动图页与目标 PCB 不一致"
            self.assertFalse(runner(self.project)["passed"])
            invoke.return_value = dict(response, failedItems=1)
            self.assertFalse(runner(self.project)["passed"])
            self.assertEqual(close.call_count,3)

    def test_stages_visible_before_and_after_write(self):
        pages = []
        def drc(_):
            pages.append((self.html.read_text(encoding="utf8"), self.pcb.read_bytes()==self.original))
            return dict(passed=True, violationCount=0)
        with patch("zhuomo.cli._make_drc_runner", return_value=drc), \
             redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(self.cmd),0)
        self.assertTrue(json.loads(out.getvalue())["applied"])
        self.assertEqual([before for _,before in pages],[True,False])
        for (page,_), msg in zip(pages,["写入前原生 DRC","写入后原生 DRC"]):
            self.assertIn(msg,page)
            self.assertIn("location.reload",page)
            self.assertIn(msg,err.getvalue())
        final = self.html.read_text(encoding="utf8")
        self.assertNotIn("location.reload",final)
        self.assertIn("已写入",final)

    def test_failure_does_not_leave_progress_or_success(self):
        def drc(_):
            return dict(passed=False, violationCount=-1,error="failure")
        with patch("zhuomo.cli._make_drc_runner",return_value=drc), \
             redirect_stdout(io.StringIO()) as out,redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(self.cmd),1)
        self.assertFalse(json.loads(out.getvalue())["applied"])
        self.assertIn("中止",err.getvalue())
        self.assertNotIn("location.reload",self.html.read_text(encoding="utf8"))
        self.assertEqual(self.pcb.read_bytes(),self.original)

    def test_preview_navigation(self):
        with redirect_stdout(io.StringIO()) as out:
            main(["check",str(self.project),"--quick","--preview","--json","--report-dir",str(self.root)])
        d=json.loads(out.getvalue())
        page=Path(d["html"]).read_text(encoding="utf8")
        preview=Path(d["preview"]["html"]).read_text(encoding="utf8")
        for token in ('id="nextItem"', 'id="prevItem"', 'id="previewLink"', 'id="compareItem"'):
            self.assertTrue(token in page,token)
        for token in ('id="findFix"', 'id="pickedOnly"', 'id="op-1"'):
            self.assertTrue(token in preview,token)

    def test_open_progress_is_opt_in_and_publishes_final_report(self):
        with patch("webbrowser.open",return_value=True) as browser, \
             redirect_stdout(io.StringIO()) as out,redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.cmd+["--no-drc","--open-progress"]),0)
        browser.assert_called_once_with(self.html.as_uri())
        self.assertTrue(json.loads(out.getvalue())["applied"])
        self.assertIn("耗时",self.html.read_text(encoding="utf8"))

    def test_progress_write_failure_cannot_prevent_rollback(self):
        def drc(_):
            if self.pcb.read_bytes()==self.original:
                return dict(passed=True, violationCount=0)
            return dict(passed=False,violationCount=-1,error="lost DRC")
        with patch("zhuomo.reporting.progress._replace_bytes",side_effect=OSError("busy")), \
             patch("zhuomo.cli._make_drc_runner",return_value=drc), \
             redirect_stdout(io.StringIO()) as out,redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(self.cmd),1)
        self.assertTrue(json.loads(out.getvalue())["rolled_back"])
        self.assertIn("已回滚",err.getvalue())
        self.assertEqual(self.pcb.read_bytes(),self.original)
        self.assertNotIn("location.reload",self.html.read_text(encoding="utf8"))
