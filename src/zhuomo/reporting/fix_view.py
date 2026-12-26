"""Local repair evidence. Display the engine's plan and verified outcomes separately."""
from html import escape
from math import dist

from zhuomo.models import BoardSnapshot, FixReport
from zhuomo.reporting.html_report import _board_svg


_ACTIONS = {"move_silkscreen": "丝印移位", "move_via_inward": "过孔内移",
            "close_board_outline": "板框闭合", "delete_dangling_track": "删除悬空走线",
            "fill_lcsc_part": "补填料号"}
_STATES = {"planned": "预览", "applied": "已写入", "skipped": "已跳过",
           "rolled_back": "已回滚", "conflict": "冲突 · 请核对工程"}


def _status(report):
    if report.rolled_back:
        return "已回滚 · 修改未保留"
    if report.rollback_reason:
        return "冲突或中止 · 请查看终端记录并核对工程"
    if report.applied:
        return "已写入 · 已重读复检"
    if not report.apply_requested:
        return "仅预览 · 未写入工程"
    return "全部跳过 · 未修改工程" if report.operations else "无可执行操作 · 未修改工程"


def _comparison(op):
    before, after = op.before, op.after
    if op.action == "fill_lcsc_part":
        return before.get("lcsc") or "未填", after.get("lcsc") or "未确认", [], ""
    if op.action == "delete_dangling_track" and "start_mm" in before:
        return f"{before.get('net') or '空网'} · 走线存在", "删除", [
            before["start_mm"], before["end_mm"]], "删除段"
    if op.action == "close_board_outline" and after.get("closed_segment"):
        return f"缺口 {before['gap_mm']:.4f} mm", "补线闭合", after["closed_segment"], "补线段"
    if all("x_mm" in v and "y_mm" in v for v in (before, after)):
        points = [[v["x_mm"], v["y_mm"]] for v in (before, after)]
        labels = [f"({x:g}, {y:g}) mm" for x, y in points]
        return labels[0], labels[1], points, f"位移 {dist(*points):.3f} mm"
    return "原状态", "未执行", [], ""


def _drawing(points, caption, move):
    if not points:
        return ""
    (x, y), (u, v) = points
    y, v = -y, -v
    w = max(5, abs(x-u)*1.5, abs(y-v)*2.7)
    h = w * .55
    view = f"{(x+u-w)/2} {(y+v-h)/2} {w} {h}"
    legend = "橙圈为原位置，青点为目标位置" if move else "虚线标出本次涉及的线段"
    return f"""<figure><svg viewBox="{view}" aria-label="{legend}">
<use href="#base" opacity=".63"/>
<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="white" stroke-width="{w*.006}" stroke-dasharray="{w*.012}"/>
<circle cx="{x}" cy="{y}" r="{w*.037}" stroke="#ffaf60" stroke-width="{w*.009}" fill="none"/>
<circle cx="{u}" cy="{v}" r="{w*.021}" fill="#55f0ce" stroke="#003b36" stroke-width="{w*.005}"/>
</svg><figcaption>{caption} · {legend}</figcaption></figure>"""


def render_fix(board: BoardSnapshot, report: FixReport) -> str:
    """Use the original PCB as reference. No log paths or raw exceptions in HTML."""
    _, svg = _board_svg(board)
    before, after = report.drc_before, report.drc_after
    if before.get("source") == "internal_baseline":
        check = "内置错误数 · 未运行原生 DRC"
    elif before:
        check = "原生 DRC 违规数"
    else:
        check = "未取得原生 DRC 结果" if report.rollback_reason else "未运行原生 DRC"
    if before:
        check += f"　{before.get('violationCount', '—')} → {after.get('violationCount', '未完成')}"
    if report.rolled_back:
        check = "写入尝试时的复检数据（回滚前） · " + check
    verified = {True: "非目标记录一致", False: "非目标记录有差异", None: "未核对非目标记录"}
    cards = []
    for index, op in enumerate(report.operations, 1):
        old, new, points, caption = _comparison(op)
        state = _STATES.get(op.status, "待核")
        label = {"applied": "写后核验", "planned": "计划值", "skipped": "未执行",
                 "rolled_back": "已撤销的计划"}.get(op.status, "目标值 · 结果待核")
        detail = "重读与计划相符，目标告警已消除。" if op.status == "applied" else ""
        if op.status == "skipped":
            detail = op.reason if not op.after else "操作已中止，请核对终端记录。"
        tracks = op.after.get("followed_tracks", [])
        if tracks:
            detail += " 关联走线 " + "、".join(tracks)
        title = _ACTIONS.get(op.action, op.action)
        des = op.before.get("designator") or next(
            (s.designator for s in board.silkscreens if s.id == op.element_id), "")
        cards.append(f"""<article><div><small>{index:02}　{escape(op.rule_id)}</small>
<h2>{escape(title)}　{escape(des)} <span>{state}</span></h2>
<code>{escape(op.element_id)}</code>
<div class="diff"><div>修改前<b>{escape(old)}</b></div><strong>→</strong>
<div>{label}<b>{escape(new)}</b></div></div><p>{escape(detail)}</p></div>
{_drawing(points, caption, op.action.startswith("move_"))}</article>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>琢磨 · 修复对比</title>
<style>{_STYLE}</style><main>
<svg width="0" height="0" style="position:absolute"><defs><g id="base">{svg}</g></defs></svg>
<header>琢磨 Zhuomo　/　局部修复对比</header>
<h1>{_status(report)}</h1>
<p>{escape(check)}　·　{verified[report.untouched_verified]}</p>
<p>图中底图为操作前的 PCB，叠加位置仅供对照。非目标记录核验不覆盖目标记录内的其他字段。</p>
{''.join(cards) or '<article>无可展示的操作。</article>'}
</main></html>"""


_STYLE = """
*{box-sizing:border-box}body{background:#eff5f3;color:#143e3c;font:14px/1.6 "Microsoft YaHei",sans-serif;margin:0}
main{max-width:1070px;margin:auto;padding:24px}header{font-weight:bold;border-bottom:1px solid #ceded9;padding-bottom:14px}
h1{font-size:25px;margin:22px 0 4px}h2{margin:5px 0;font-size:19px}
p,code,small{color:#526f69;overflow-wrap:anywhere}p{margin:4px 0 12px}
article{background:white;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:22px;padding:22px;border:1px solid #d7e3df;border-radius:14px;margin-top:18px;overflow-wrap:anywhere}
span{background:#e2f4ee;font-size:13px;padding:5px 10px;color:#00695a;border-radius:6px}
.diff{display:flex;align-items:center;gap:12px;margin:20px 0}.diff div{flex:1;background:#f0f6f4;padding:12px;border-radius:9px;font-size:12px}
b{display:block;font:600 15px/1.6 Consolas,monospace;margin-top:5px}
figure{background:#0e302f;color:#d0eae3;border-radius:10px;margin:0;overflow:hidden;align-self:center}
figure svg{display:block;width:100%}figcaption{padding:9px 14px;font-size:12px;background:#173e3f}
@media(max-width:720px){article{grid-template-columns:100%;padding:15px;gap:6px}main{padding:12px}.diff{gap:6px}b{font-size:13px}}
"""
