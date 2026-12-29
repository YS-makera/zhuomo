"""Local repair evidence. Display the engine's plan and verified outcomes separately."""
import json
from html import escape
from math import dist

from zhuomo.models import BoardSnapshot, FixReport
from zhuomo.reporting.html_report import _board_svg
from zhuomo.reporting import silk_view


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


def render_fix(board: BoardSnapshot, report: FixReport, *, linked=False, elapsed=None) -> str:
    """Use the original PCB as reference. No log paths or raw exceptions in HTML."""
    _, svg = _board_svg(board, labels=False)
    silks = {s.id: s for s in board.silkscreens}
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
    back = '<a href="report.html">← 返回检查报告</a>' if linked else ""
    timing = f"　·　耗时 {elapsed:.1f} 秒" if elapsed is not None else ""
    cards = []
    pickable = bool(report.selection.get("items")) and not report.apply_requested
    notice = ""
    if board.source.get("issues"):
        notice = "<p class='notice'>原理图连接待核 · 仅允许丝印移位。写入需要选择文件、本人确认和原生 DRC。</p>"
    if report.applied and report.undo:
        notice += "<p>需要撤销时，请让 Agent 先运行 undo 预览。工程变化后将停止自动撤销。</p>"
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
        drawing = _drawing(points, caption, op.action.startswith("move_"))
        if op.action == "move_silkscreen" and points and op.element_id in silks:
            gaps = (op.before.get("clearance_mm"), op.after.get("clearance_mm"))
            if op.status in ("planned", "applied"):
                detail += " " + op.reason
            drawing = "<div>" + silk_view.comparison(
                silks[op.element_id], points[1], label, "base", board.silkscreens, gaps=gaps) + "</div>"
        pick = ""
        if pickable and op.status == "planned":
            pick = f'<label><input type="checkbox" autocomplete="off" name="pick"> 选择第 {index} 项</label>'
        cards.append(f"""<article id="op-{index}"><div>{pick}<small>{index:02}　{escape(op.rule_id)}</small>
<h2>{escape(title)}　{escape(des)} <span>{state}</span></h2>
<code>{escape(op.element_id)}</code>
<div class="diff"><div>修改前<b>{escape(old)}</b></div><strong>→</strong>
<div>{label}<b>{escape(new)}</b></div></div><p>{escape(detail)}</p></div>
{drawing}</article>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>琢磨 · 修复对比</title>
<style>{_STYLE}{silk_view.PAIR_STYLE}</style><main>
<svg width="0" height="0" style="position:absolute"><defs><g id="base">{svg}</g></defs></svg>
<header>琢磨 Zhuomo　/　局部修复对比 {back}</header>
<h1>{_status(report)}</h1>{notice}
<p class="totals">计划 {sum(o.status == 'planned' for o in report.operations)} 项　·　跳过 {sum(o.status == 'skipped' for o in report.operations)} 项　·　实际写入 {sum(o.status == 'applied' for o in report.operations)} 项{timing}</p>
<p>{escape(check)}　·　{verified[report.untouched_verified]}</p>
<details><summary>如何看图与核验结果</summary><p>底图为操作前的 PCB，叠加位置仅供对照。非目标记录核验不覆盖目标记录内的其他字段。</p></details>
{_PICKER if pickable else ""}
{''.join(cards) or '<article>无可展示的操作。</article>'}
</main>{_selection_script(report.selection) if pickable else ""}</html>"""


_PICKER = """
<p>勾选后导出 JSON 交给 Agent 复核。导出不会写入工程。</p>
<nav aria-label="选择修复项"><strong id="count" aria-live="polite">尚未选择</strong>
<input type="search" id="findFix" aria-label="搜索修复项" placeholder="查找位号、图元或规则">
<button id="pickedOnly" aria-pressed="false">只看已选</button>
<button id="all">选中可见项</button><button id="clear">清空全部</button>
<button id="export" disabled>导出所选 JSON</button><small hidden id="hiddenPicks"></small></nav>
<div id="selectionInfo" aria-live="polite"></div>
<p id="noMatch" hidden>当前没有匹配的项目。 <button id="resetFilter">显示全部</button></p>"""


def _selection_script(selection):
    payload = json.dumps(selection, ensure_ascii=False).replace("<", r"\u003c")
    return "<script>const plan=" + payload + """;
const boxes=Array.from(document.querySelectorAll('input[name=pick]'));
const el=id=>document.getElementById(id);
const cards=Array.from(document.querySelectorAll('article')).map(node=>({
 node, box:node.querySelector('input[name=pick]'),
 term:['small','h2','code'].map(s=>node.querySelector(s).textContent).join(' ').toLowerCase()
}));
function selected(){return plan.items.filter((item,i)=>boxes[i].checked)}
function update(){
 const q=el('findFix').value.trim().toLowerCase();
 const only=el('pickedOnly').getAttribute('aria-pressed')==='true';
 let visible=0,hiddenPicks=0,available=0;
 for(const {node,box,term} of cards){
   node.hidden=!term.includes(q)||(only&&!box?.checked);
   if(!node.hidden){visible++;if(box&&!box.checked)available++}
   else if(box?.checked)hiddenPicks++;
 }
 const n=selected().length;
 el('noMatch').hidden=!!visible;
 el('count').textContent='已选 '+n+' / '+boxes.length+' 项';
 el('export').disabled=!n;
 el('export').textContent=n?'导出所选 JSON · '+n+' 项':'导出所选 JSON';
 el('all').disabled=!available;
 el('clear').disabled=!n;
 el('selectionInfo').textContent='显示 '+visible+' / '+cards.length+' 项';
 el('hiddenPicks').hidden=!hiddenPicks;
 el('hiddenPicks').textContent='另有 '+hiddenPicks+' 项已选但未显示，仍会导出';
}
for(const b of boxes)b.onchange=update;
el('findFix').oninput=update;
el('pickedOnly').onclick=()=>{
 const b=el('pickedOnly');
 b.setAttribute('aria-pressed',String(b.getAttribute('aria-pressed')!=='true'));
 update();
};
el('resetFilter').onclick=()=>{
 el('findFix').value='';el('pickedOnly').setAttribute('aria-pressed','false');update();
};
el('all').onclick=()=>{for(const {node,box} of cards)if(box&&!node.hidden)box.checked=true;update()};
el('clear').onclick=()=>{for(const b of boxes)b.checked=false;update()};
el('export').onclick=()=>{
 const items=selected();
 if(!items.length)return;
 const file=new Blob([JSON.stringify({...plan,items},null,2)],{type:'application/json'});
 const a=document.createElement('a');
 a.href=URL.createObjectURL(file);
 a.download='zhuomo-'+plan.source_sha256.slice(0,10)+'.json';
 a.click();
 setTimeout(()=>URL.revokeObjectURL(a.href),10000);
};
update();
</script>"""


_STYLE = """
header a{float:right;color:#006659}details{color:#486761;font-size:13px;margin-bottom:10px}summary{cursor:pointer}
p.totals{color:#174b42;font-weight:600;margin-bottom:3px}#hiddenPicks{display:block;width:100%;color:#ffd590}
[hidden]{display:none!important}#findFix{height:36px;width:clamp(130px,22vw,270px);margin:0;font:inherit;border:0;border-radius:7px;padding:8px 12px}
#selectionInfo{color:#526f69;margin:10px 0;font-size:13px}#pickedOnly[aria-pressed=true]{background:#d0fced;color:#153e36}
article{scroll-margin-top:100px}article:target{box-shadow:0 0 0 3px #d79b34}
@media(max-width:900px){article{scroll-margin-top:165px}nav button{font-size:12px;padding:6px 8px}#findFix{flex:1;min-width:120px}}
@media(max-width:480px){nav[aria-label]{padding:9px;gap:6px}nav strong{font-size:12px}nav #export{flex:auto}}
nav{position:sticky;top:0;z-index:2;background:#103934;color:white;padding:12px 16px;display:flex;align-items:center;gap:8px;flex-wrap:wrap;border-radius:12px}
nav strong{margin-right:auto}button,label{cursor:pointer;font:inherit;border:none;border-radius:7px;padding:7px 12px}
button{background:#245650;color:white}#export{background:#9af1c4;color:#123b31;font-weight:bold}button:disabled{opacity:.55;cursor:default}
label{display:inline-flex;background:#e4f3ee;align-items:center;margin:0 12px 6px 0;color:#025448}
input{accent-color:#007362;width:17px;height:17px;margin-right:8px}article:has(:checked){outline:2px solid #00846c}
p.notice{padding:12px 16px;color:#84430b;background:#fff1d4;border-radius:8px}
*{box-sizing:border-box}body{background:#eff5f3;color:#143e3c;font:14px/1.6 "Microsoft YaHei",sans-serif;margin:0}
main{max-width:1220px;margin:auto;padding:24px}header{font-weight:bold;border-bottom:1px solid #ceded9;padding-bottom:14px}
h1{font-size:25px;margin:22px 0 4px}h2{margin:5px 0;font-size:19px}
p,code,small{color:#526f69;overflow-wrap:anywhere}p{margin:4px 0 12px}
article{background:white;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:22px;padding:22px;border:1px solid #d7e3df;border-radius:14px;margin-top:18px;overflow-wrap:anywhere}
span{background:#e2f4ee;font-size:13px;padding:5px 10px;color:#00695a;border-radius:6px}
.diff{display:flex;align-items:center;gap:12px;margin:20px 0}.diff div{flex:1;background:#f0f6f4;padding:12px;border-radius:9px;font-size:12px}
b{display:block;font:600 15px/1.6 Consolas,monospace;margin-top:5px}
figure{background:#0e302f;color:#d0eae3;border-radius:10px;margin:0;overflow:hidden;align-self:center}
figure svg{display:block;width:100%}figcaption{padding:9px 14px;font-size:12px;background:#173e3f}
@media(min-width:961px){article:has(.silkPair){grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);align-items:center}}
@media(max-width:960px){article{grid-template-columns:100%;padding:15px;gap:6px}main{padding:12px}.diff{gap:6px}b{font-size:13px}}
"""
