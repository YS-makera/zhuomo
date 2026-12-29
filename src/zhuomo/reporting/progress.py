"""Live CLI and local file feedback. Progress failures must never interrupt rollback."""
from __future__ import annotations

import sys
import threading
import time
import webbrowser
from html import escape
from pathlib import Path

from zhuomo.fixer.engine import _replace_bytes


class FixProgress:
    def __init__(self, path: Path | None, show=False):
        self.path = path
        self.show = show
        self.start = time.monotonic()
        self.wall_ms = int(time.time() * 1000)
        self.stop = threading.Event()
        self.message = ""
        self.thread = threading.Thread(target=self._pulse, daemon=True)

    @property
    def elapsed(self):
        return time.monotonic() - self.start

    def _print(self, message):
        try:
            print(f"[琢磨 {self.elapsed:5.1f}s] {message}", file=sys.stderr, flush=True)
        except (ValueError, OSError):
            pass

    def _pulse(self):
        while not self.stop.wait(5):
            self._print(self.message + " · 仍在处理")

    def update(self, message):
        self.message = message
        self._print(message)
        if self.path:
            try:
                _replace_bytes(self.path, _page(message, self.wall_ms).encode("utf8"))
            except OSError:
                self._print("进度页暂时不可用，请以终端结果为准")

    def __enter__(self):
        self.update("核对工程版本与所选方案")
        if self.path:
            self._print(f"实时进度与最终报告  {self.path.resolve()}")
            if self.show:
                try:
                    webbrowser.open(self.path.resolve().as_uri())
                except (OSError, webbrowser.Error):
                    self._print("请手动打开进度页")
        self.thread.start()
        return self

    def __exit__(self, typ, value, traceback):
        self.stop.set()
        self.thread.join()
        if typ:
            self._print("流程中断，请核对工程、备份和修复日志")
            if self.path:
                try:
                    _replace_bytes(self.path, _page("流程中断，请核对工程与修复日志", None).encode("utf8"))
                except OSError:
                    pass

    def finish(self, report):
        result = ("已回滚" if report.rolled_back else "流程中止，请核对日志" if report.rollback_reason
                  else "已写入并完成复检" if report.applied else "无可执行操作，未写入")
        self._print(result)


def _page(message, start_ms):
    script = "" if start_ms is None else """
<script>
const start=%d;
function tick(){
 const seconds=Math.max(0,Math.floor((Date.now()-start)/1000));
 document.getElementById('time').textContent='已用 '+seconds+' 秒';
}
tick();setInterval(tick,1000);
if(Date.now()-start<300000)setTimeout(()=>location.reload(),2000);
else document.getElementById('hint').textContent='等待超过 5 分钟，请检查终端并手动刷新。';
</script>""" % start_ms
    hint = "请保持目标工程关闭。页面会自动刷新，结束后显示修复结果。" if script else "请以终端、修复日志与备份为准。"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>琢磨 · 修复进度</title><style>
body{{margin:0;background:#eff5f3;color:#123936;font:15px/1.65 'Microsoft YaHei',sans-serif}}
main{{max-width:540px;background:white;margin:15vh auto;border-radius:20px;padding:32px;box-shadow:0 12px 50px #1039340e}}
b{{color:#007962}}h1{{font-size:23px;margin:24px 0 14px}}span{{float:right;color:#42716a}}
progress{{width:100%;accent-color:#007962}}p{{color:#526f69}}
</style><main><span id="time"></span><b>琢磨 Zhuomo　/　局部修复</b>
<h1>{escape(message)}</h1>{'<progress></progress>' if script else ''}<p id="hint">{hint}</p></main>{script}</html>"""
