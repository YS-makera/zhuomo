"""Standalone board viewer. No source paths, external resources or remote requests."""
from __future__ import annotations

import json
from itertools import pairwise
from math import dist
from html import escape

from zhuomo.models import BoardSnapshot, CheckReport, track_points
from zhuomo.reporting import width_panel
from zhuomo.reporting.formatter import action_groups
from zhuomo.reporting.navigation import navigation
from zhuomo.reporting import board_panel, silk_view
from zhuomo.rules.manufacturing import silkscreen_to_geometry


def _board_svg(board, findings=(), *, labels=True):
    points = [p for outline in board.outlines for p in outline.points_mm]
    shapes = ['<g id="copper">']
    for tr in board.tracks:
        tid = escape(tr.id, quote=True)
        pts = track_points(tr)
        length = sum(dist(a, b) for a, b in pairwise(pts))
        attrs = f'data-track="{tid}" data-length="{length:.5f}" data-layer="{tr.layer_id}"'
        points.extend(pts)
        color = "#49ad99" if tr.layer_id == 1 else "#6384db"
        if len(pts) > 2:
            path = " ".join(f"{x},{-y}" for x, y in pts)
            shapes.append(f'<polyline {attrs} points="{path}" fill="none" stroke="{color}" '
                          f'stroke-width="{tr.width_mm}" opacity=".66"/>')
        else:
            shapes.append(f'<line {attrs} x1="{pts[0][0]}" y1="{-pts[0][1]}" x2="{pts[-1][0]}" '
                          f'y2="{-pts[-1][1]}" stroke="{color}" stroke-width="{tr.width_mm}" opacity=".66"/>')
    evidence_pads = {pid for f in findings if f.rule_id == "ELEC_PASSIVE_SAME_NET" for pid in f.element_ids}
    for pad in board.pads:
        points.append((pad.x_mm, pad.y_mm))
        is_round = pad.shape.upper() in ("CIRCLE", "ROUND") and abs(pad.width_mm-pad.height_mm) < 1e-4
        radius = pad.width_mm / 2 if is_round else 0
        evidence = (f' data-number="{escape(pad.pad_number)}" data-net="{escape(pad.net_name)}"'
                    if pad.id in evidence_pads else "")
        shapes.append(f'<rect data-pad="{escape(pad.id)}" x="{pad.x_mm-pad.width_mm/2}" y="{-pad.y_mm-pad.height_mm/2}" '
                      f'width="{pad.width_mm}" height="{pad.height_mm}" rx="{radius}" fill="#f1ce84"{evidence}/>')
    for v in board.vias:
        points.append((v.x_mm, v.y_mm))
        shapes.append(f'<circle data-via="{escape(v.id)}" cx="{v.x_mm}" cy="{-v.y_mm}" r="{(v.diameter_mm+v.drill_mm)/4}" '
                      f'stroke="#e8c787" stroke-width="{(v.diameter_mm-v.drill_mm)/2}" fill="#0a2123"/>')
    for outline in board.outlines:
        path = " ".join(f"{x},{-y}" for x, y in outline.points_mm)
        shapes.append(f'<polyline points="{path}" fill="none" stroke="#a8dacc" stroke-width=".12"/>')
    shapes.append('</g><g id="trace" pointer-events="none"></g><g id="pins"></g>')
    shapes.append('<g id="designators" pointer-events="none">')
    for silk in board.silkscreens:
        x, y, u, v = silkscreen_to_geometry(silk).bounds
        points.extend([(x, y), (u, v)])
        if labels:
            shapes.append(silk_view.label(silk))
    shapes.append('</g><g id="conflicts" pointer-events="none">')
    shapes.append(silk_view.conflicts(board, findings))
    shapes.append("</g>")
    xs, ys = zip(*(points or [(0, 0), (10, 10)]))
    w, h = max(1, max(xs)-min(xs)), max(1, max(ys)-min(ys))
    margin = max(w, h) * .065
    view = [min(xs)-margin, -max(ys)-margin, w+2*margin, h+2*margin]
    return " ".join(map(str, view)), "".join(shapes)


def render_html(board: BoardSnapshot, report: CheckReport, baseline: CheckReport | None, offline: bool,
                *, static_only: bool = False, illustrations=None) -> str:
    priority, routes = navigation(board, report)

    def row(f, state):
        kind = ""
        if f.rule_id == "ELEC_POWER_TRACE_WIDTH":
            kind = {"ai": "AI 线宽建议", "host-agent": "宿主线宽建议",
                    "review": "人工复核", "static_fallback": "静态回退"}.get(f.metadata.get("eval_source"), "静态阈值")
        elif f.rule_id.startswith("MFG_"):
            kind = "制造规则"
        return dict(rule=f.rule_id, net=f.metadata.get("net"), kind=kind, ids=f.element_ids, routes=routes.get(id(f), []), message=f.message, suggestion=f.suggestion, severity=f.severity,
                    state=state, fixable=f.fixable, points=[[p.x_mm, -p.y_mm] for p in f.coordinates_mm])

    rows = [row(f, state) for f, state in report.compared_findings(baseline)]
    rows.sort(key=lambda r: (r["state"] not in ("仅语义", "仅静态", "仅复核"),
                             {"error": 0, "warning": 1, "info": 2}.get(r["severity"], 3)))
    view, svg = _board_svg(board, report.findings)
    data = dict(priority=priority, name=board.project_path.name, count=len(report.findings), parts=len(board.components),
                groups=action_groups(report), topology=report.topology, candidates=report.stats.get("fixable_findings", 0),
                origin={k: v for k, v in board.source.items() if k != "input"},
                preview={k: v for k, v in (report.preview or {}).items() if k not in ("html", "selection")},
                widthReview=report.width_review, layers=board.layer_count, mode=report.mode, offline=offline, rows=rows,
                degraded=report.semantic_degraded and not static_only,
                reason=report.semantic_degraded_reason, notes=report.semantic_context.notes or [],
                reviews=list(report.review_items or []), evidence=report.semantic_context.evidence_lines(),
                compared=baseline is not None, rules=report.stats.get("rules_executed", 0))
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    # 先替换占位符、最后才插入板图/数据，避免位号里出现 "@DATA@" 时被二次替换放大文件
    page = (_PAGE.replace("@VIEW@", view)
            .replace("@PANEL_STYLE@", board_panel.STYLE + silk_view.PAIR_STYLE)
            .replace("@PANEL_SCRIPT@", board_panel.SCRIPT))
    if report.width_review:
        page = (page.replace("</style>", width_panel.STYLE + "</style>")
                .replace("<aside>", '<aside>' + width_panel.TABS + '<div id="records">')
                .replace("</aside>", "</div>" + width_panel.PANEL + "</aside>")
                .replace("</script>", width_panel.SCRIPT + "</script>"))
    panels = []
    for silk in board.silkscreens if illustrations else ():
        if silk.id in illustrations:
            pair = silk_view.comparison(silk, illustrations[silk.id], "移位模拟", "copper", board.silkscreens)
            panels.append(f'<div hidden data-example="{escape(silk.id)}">{pair}'
                          '<p>只读几何示意 · 未生成写入计划。须在完整工程核实锁定、封装图形及 DRC。</p></div>')
    head, tail = page.split("@BOARD@", 1)
    left, right = tail.split("@EXAMPLES@", 1)
    return head + svg + left + "".join(panels) + right.replace("@DATA@", payload, 1)


_PAGE = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>琢磨 · 投板前检查</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f4;color:#173637;font:14px/1.6 "Microsoft YaHei",sans-serif}
main{max-width:1480px;margin:auto;padding:24px 4vw}header,.bar,nav,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{border-bottom:1px solid #ccd8d6;padding-bottom:15px}header b{font-size:19px}header i{width:25px;height:25px;background:#007663;transform:rotate(45deg);border:5px double white;border-radius:5px}
small,footer,.muted{color:#5a7372}small{font-size:12px}header small{margin-left:auto}h1{font-size:clamp(19px,2vw,28px);margin:22px 0 4px}
.bar{margin-bottom:18px}.bar strong{font-size:21px}.tag{background:#d8eee7;color:#065e50;border-radius:6px;padding:3px 9px}
#degradation{margin:0 0 16px;padding:10px 14px;border-left:4px solid #b26013;background:#fff2dc;color:#80440b;overflow-wrap:anywhere}
#scope{margin:0 0 14px;overflow-wrap:anywhere}
#scope summary{font-weight:600}
#gate{margin:0 0 12px;background:#fff2dc;padding:10px 14px;color:#80440b;overflow-wrap:anywhere}
#groups{display:flex;gap:7px;flex-wrap:wrap;margin:0 0 14px}
#groups button{background:white;color:#21494a;border:1px solid #c7d9d5;max-width:100%;overflow-wrap:anywhere}
#groups button[aria-pressed=true]{background:#075f54;color:white}
#groups button:hover{border-color:#007663}
#source.warn{background:#ffebca;color:#80440b}
#empty{text-align:center;padding:34px 15px;color:#45645e}#empty button{display:block;margin:12px auto;color:#006652}
button:disabled{cursor:default;opacity:.55}
section{display:grid;grid-template-columns:1.55fr 1fr;gap:16px}
article,aside{border-radius:16px;overflow:hidden;background:white;border:1px solid #dbe3e0}
article{background:#10282a;color:white;display:flex;flex-direction:column}
nav,footer{padding:13px 18px}nav{justify-content:space-between}
button,input,select{font:inherit;border:1px solid #cbd9d6;border-radius:7px;padding:6px 10px;background:white;color:inherit;cursor:pointer}
button:hover{border-color:#14a285}article button{background:#203e40;border:1px solid #446162}
.canvas{background:radial-gradient(#284345 1px,transparent 1px) 0 0/16px 16px;flex:1;display:grid;min-height:300px}
svg{width:100%;height:100%;max-height:55vh;align-self:center;stroke-linecap:round}
footer{font-size:12px;color:#b7ceca;justify-content:space-between}#detail{padding:15px 20px 21px;background:#193537;min-height:120px}
#detail p{margin:6px 0;color:#c7dfda}#detail small{color:#84ddc4;font-family:Consolas,monospace}
aside nav{border-bottom:1px solid #dbe3e0}input{width:46%;cursor:text}select{max-width:50%}
#list{overflow:auto;height:clamp(400px,66vh,760px);padding:6px}
.item{display:block;width:100%;border:1px solid transparent;border-bottom-color:#e6ece9;text-align:left;padding:12px;overflow-wrap:anywhere}
.item.active{background:#e8f6f0;border-color:#379c83}.item span{font-size:12px;color:#986018}.item.info span{color:#2f6199}.item.error span{color:#ae3333}
.item small{display:block;color:#14705d}.pin{cursor:pointer}details{margin:16px 0;background:white;border-radius:12px;padding:14px 18px}
summary{cursor:pointer;font-weight:bold}#notes{white-space:pre-wrap}#notes,#reviewList{overflow-wrap:anywhere}
@media(max-width:850px){section{grid-template-columns:1fr}#list{height:340px}main{padding:14px}.canvas{min-height:230px}}
@PANEL_STYLE@
body{background:#f1f5f4}
header{border:0}header small{font-size:13px}
.headline{display:flex;align-items:center;gap:16px;justify-content:space-between;flex-wrap:wrap;margin:4px 0 12px}
.headline h1{margin:0 0 5px;font-size:clamp(21px,2vw,28px);letter-spacing:-.03em}
.headline .bar{margin:0;gap:10px}.headline>div{min-width:0}
#previewLink,#compareItem{font-weight:600;border-radius:9px;padding:11px 17px;text-decoration:none;display:inline-block}
#previewLink{background:#006b59;color:#fff;box-shadow:0 3px 8px #0d4d3920}
#previewLink:hover{background:#005348}#compareItem{background:#a0efd4;color:#0c3832;padding:6px 11px}
#gate{margin:0 0 10px;border:1px solid #eddbb4;padding:8px 14px;border-radius:9px}
#groups{margin:12px 0;gap:6px}#groups button{border-radius:18px;padding:6px 13px;font-size:13px}
#groups button[aria-pressed=true]{border-color:#075f54}
#groups button[data-rule=MFG_SILKSCREEN_OVERLAP]:not([aria-pressed=true]){border-color:#65ad9f;color:#056450}
.infoRow{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.infoRow details{flex:1;margin:0!important;padding:9px 14px;border-radius:9px;border:1px solid #dae5e2}
.infoRow details[open]{flex-basis:100%}#origin{margin:10px 0 3px;font-family:Consolas,monospace;font-size:13px}
section{box-shadow:0 6px 26px #103c3609;border-radius:16px;grid-template-columns:minmax(0,1.5fr) minmax(370px,1fr)}
#stepper{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:13px}
#stepper button{min-width:32px;padding:5px 8px}#position{font-variant-numeric:tabular-nums;color:#b9e2db}
#stepper button:disabled{cursor:default;opacity:.45}
#list{height:clamp(310px,48vh,600px)}
#pcbBar{padding:12px 16px;gap:8px}
#detail{border-top:1px solid #305453}
@media(max-width:850px){section{grid-template-columns:100%}#list{height:320px}.infoRow details{flex-basis:100%}.headline{gap:10px}.headline .bar{font-size:12px}.headline .bar strong{font-size:14px}main{padding:14px}#pcbBar{padding:12px}#stepper{width:100%}#previewLink{padding:8px 12px}#groups{flex-wrap:nowrap;overflow:auto;padding-bottom:4px}#groups button{flex:none}header small{font-size:11px}}
</style>
<main>
<header><i></i><b>琢磨 Zhuomo</b> / 投板前检查 <small>离线报告　·　只读</small></header>
<div class="headline"><div><h1 id="project"></h1><div class="bar"><strong id="count"></strong><span id="source" class="tag"></span><span id="meta" class="muted"></span></div></div><a hidden id="previewLink" href="preview.html">查看修复对比</a></div>
<div id="gate" role="status" hidden></div>
<div id="groups" aria-label="按问题分组"></div>
<div class="infoRow"><details id="scope"><summary>检查范围　·　<span id="plan"></span></summary>
<div id="origin"></div><div>仅供初筛，未运行原生 DRC。线宽阈值需按负载核实，修复需另行确认。</div></details>
<div id="degradation" role="status" hidden></div>
<details id="review" style="background:#fff5df;border:1px solid #edd7a7">
<summary id="reviewTitle"></summary><ul id="reviewList"></ul></details></div>
<section>
<article><nav id="pcbBar"><b>PCB 定位图</b><a id="compareItem" hidden>查看此项移位 →</a>
<div id="stepper"><button id="prevItem" title="上一条（←）" aria-label="上一条">←</button>
<span id="position"></span><button id="nextItem" title="下一条（→）" aria-label="下一条">→</button>
<button id="zoom">聚焦选中</button><button id="reset">全板</button></div></nav>
<div id="routeBar" hidden></div><div id="metrics" hidden><div>直线 / mm<b id="direct"></b></div><div>路径 / mm<b id="length"></b></div><div>路径 / 直线<b id="ratio"></b></div></div><div class="canvas"><svg id="pcb" viewBox="@VIEW@" xmlns="http://www.w3.org/2000/svg">@BOARD@</svg></div>
<footer><span>● 顶层走线　<span style="color:#92adff">● 其他层</span>　<span style="color:#f1ce84">■ 焊盘</span></span><em>● 选中走线</em>单位 mm</footer>
<div id="detail" aria-live="polite">
<div id="silkInfo" hidden><b id="silkLayer"></b><br>黄框为估算文字边界，橙色为间距不足，红色为边界重叠。实际字形以 EDA 为准。</div>
<div id="silkExamples">@EXAMPLES@</div><div id="routeSummary"></div>

<small id="rule"></small><div id="msg"></div><p id="tip"></p>
<details id="traceLog" hidden><summary id="traceCount"></summary><div id="traceIds"></div></details></div></article>
<aside><div id="priority" hidden><h2>优先复核</h2>
<p>错误优先，其次看电气告警、线宽相对缺口与去耦距离。仅列当前结果中的前三项。</p>
<div id="topItems"></div><button id="openAll"></button></div>
<div id="recordList"><button id="backTop">← 优先复核</button><nav><b id="title"></b><span class="muted" id="delta"></span></nav>
<nav><input type="search" id="search" placeholder="搜索位号、网络或规则" aria-label="搜索告警">
<select id="filter" aria-label="筛选"><option value="">全部记录</option><option>差异</option><option>仅语义</option><option>仅静态</option><option>修复候选</option><option>错误</option><option>警告</option><option>提示</option></select></nav>
<div id="empty" role="status" hidden></div><div id="list"></div></div></aside></section>
<details open><summary>检查依据与限制</summary><b>语义识别与备注</b> · 仅供核对，备注可能包含未经验证的模型推测。<p id="notes"></p>
<span class="muted">路径仅计算顶层端点相连的直线段。端点示例不代表实际电流方向，地线长度不等于高频回流。未找到路径不能证明断路。板图省略覆铜与部分图元，坐标以 EDA 为准。修复需另行预览和确认。告警差异未经人工判定，不能据此计算准确率。本报告未运行原生 DRC。</span></details>
</main>
<script>
const data=@DATA@;
const el=id=>document.getElementById(id), put=(id,s)=>el(id).textContent=s;
const box=el('pcb').getAttribute('viewBox').split(' ').map(Number), size=Math.max(box[2],box[3]);
const labels={warning:'警告',info:'提示',error:'错误'}, labelOf=s=>labels[s]||s, diff=r=>r.state.startsWith('仅');
const total=state=>data.rows.filter(r=>r.state===state).length;
put('project',data.name);put('count',data.groups.length+' 组 · '+data.count+' 条检查记录');
const src=data.origin, plan=data.preview;
const silkOnly=plan.scope==="silkscreen" && !plan.blocked && !src.read_only;
put('origin',[src.pcb,src.pages!=null?src.pages+' 页原理图':'',src.read_only?'导出包只读':'',
              src.sha256?'SHA-256 '+src.sha256:''].filter(Boolean).join('　'));
el('scope').open=!!plan.blocked;
put('plan',plan.blocked??(plan.planned!=null?'预览计划 '+plan.planned+' 项，跳过 '+plan.skipped+' 项，未写入':
   (src.read_only?'导出包只读，未预览修复':'修复候选 '+data.candidates+' 项，尚未预览')));
if(plan.illustration_count)el('plan').append(' · '+plan.illustration_count+' 项只读移位示意，点击丝印记录查看');
if(plan.planned!=null){
 el('previewLink').hidden=false;
 put('previewLink',plan.planned?'查看修复对比 · '+plan.planned+' 项 →':'查看预览结果 →');
}
if(src.issues?.length){
 el('gate').hidden=false;
 put('gate',silkOnly?'原理图连接待核 · 仅允许丝印移位，写入需选择并运行原生 DRC。':'原理图连接待核 · 暂停修复。');
 const gateLink=document.createElement('button');
 gateLink.textContent='查看依据';gateLink.style.cssText='background:none;border:0;padding:0 4px;text-decoration:underline';
 gateLink.onclick=()=>{el('scope').open=true;el('scope').scrollIntoView({block:'nearest'})};
 el('gate').append(gateLink);
 for(const issue of src.issues){const line=document.createElement('div');line.textContent=issue;el('scope').append(line)}

}
function fixLabel(r){
 if(!r.fixable)return '';
 if(silkOnly && r.rule==='MFG_SILKSCREEN_OVERLAP')return '仅限丝印移位';
 if(src.read_only||src.issues?.length||plan.blocked){
   if(r.rule==='MFG_SILKSCREEN_OVERLAP'&&plan.illustration_count!=null){
     return examples.has(r.ids[0])?'只读移位示意':'需人工调整';
   }
   return '暂停修复';
 }
 return '修复候选';
}
let group=null;
function choose(g,button){
 group=g;
 for(const b of el('groups').children)b.setAttribute('aria-pressed',String(b===button));
 if(button){
   el('showRecords')?.click();el('search').value='';el('filter').value='';zoom=false;refresh();
 }
}
for(const g of [null,...data.groups]){
 const b=document.createElement('button');
 b.textContent=g?g.title+'　'+g.count:'全部';
 b.setAttribute('aria-pressed','false');
 if(g)b.dataset.rule=g.rule;
 b.onclick=()=>choose(g,b);el('groups').append(b);
}
const source=({static:'静态规则',ai:'模型接口','host-agent':'宿主 Agent'})[data.mode]||data.mode;
put('source',source+(data.widthReview?.reviewed?' · 已导入复核':'')+(data.degraded?' · 语义降级':''));
if(data.degraded){
 el('source').classList.add('warn');
 el('degradation').hidden=false;
 put('degradation',data.reason);
}
put('meta',data.parts+' 颗器件　/　'+data.layers+' 层　/　'+data.rules+' 条规则　/　'+(data.offline?'未联网查料':'已启用联网查料'));
put('delta',data.compared?'电气对照　仅语义 '+total('仅语义')+(total('仅复核')?'　仅复核 '+total('仅复核'):'')+'　仅静态 '+total('仅静态'):'无语义对照');
if(total('仅复核'))el('filter').add(new Option('仅复核'));
el('review').hidden=!data.reviews.length;
el('review').open=false;
if(data.topology.length && !src.issues?.length){
 const refs=data.topology.slice(0,4).map(t=>(t.endpoint||t.net)+(t.pin?.no_connect?'（明确 NC）':''));
 el('gate').hidden=false;put('gate','接口待核　'+refs.join('、')+'。展开人工复核查看依据。');
}
put('reviewTitle','需人工复核 · '+data.reviews.length+' 项（不计入告警）');
for(const item of data.reviews){
 const li=document.createElement('li');li.textContent=item;el('reviewList').append(li);
}
put('notes',[...new Set([data.reason,...data.evidence,...data.notes].filter(Boolean))].join('\n')||'本次检查没有额外备注。');
let selected,visible=[],zoom=false;
const emptyMessage=data.rows.length?'没有匹配的记录':'本次检查未发现告警';
@PANEL_SCRIPT@
function select(r,scroll=false){
 if(selected!==r)activeRoute=r?.rule==='ELEC_DECOUPLING_DISTANCE'?r.routes?.[0]||null:null;
 const region=drawTrace(r);
 selected=r;
 const idx=visible.indexOf(r);
 put('position',idx<0?'0 / 0':(idx+1)+' / '+visible.length);
 el('prevItem').disabled=idx<=0;
 el('nextItem').disabled=idx<0||idx+1>=visible.length;
 const card=r?.rule==='MFG_SILKSCREEN_OVERLAP'?plan.silk_cards?.[r.ids[0]]:null;
 el('compareItem').hidden=!Number.isInteger(card);
 if(Number.isInteger(card))el('compareItem').href='preview.html#op-'+card;
 const p=r?.points[0], view=zoom&&region?region:zoom&&p?[p[0]-size*.15,p[1]-size*.15,size*.3,size*.3]:box;
 el('pcb').setAttribute('viewBox',view.join(' '));el('pins').replaceChildren();
 el('zoom').disabled=!p&&!region;
 const selectedRadius=Math.max(view[2],view[3])*.018;

 for(const [i,v] of visible.entries()){
   const btn=v.button||el('list').children[i];btn.classList.toggle('active',r===v);btn.setAttribute('aria-pressed',String(r===v));
   if(scroll&&r===v)btn.scrollIntoView({block:'nearest'});
   if((zoom&&(currentSilk||r?.rule==='ELEC_PASSIVE_SAME_NET')) || activeRoute?.ok || (v!==r&&v.button&&v.title))continue;
   for(const [x,y] of v.points){
     const pin=document.createElementNS('http://www.w3.org/2000/svg','circle');
     const radius=v===r?selectedRadius:selectedRadius/2;
     for(const [key,value] of Object.entries({cx:x,cy:y,r:radius,stroke:v===r?'#ff7959':'#ffc581',
       fill:v===r?'#ff6549':'#faad52','fill-opacity':v===r ? 0.16:.35,'stroke-width':radius*.24,class:'pin'}))pin.setAttribute(key,value);
     pin.onclick=()=>{
       if(!v.button||v.title){select(v,true);return}
       v.button.click();
       if(innerWidth>850){v.button.scrollIntoView({block:'nearest'});return}
       // 只滚动走线列表，避免把窄屏上刚居中的板图滚出视口。
       const list=v.button.parentElement, bounds=list.getBoundingClientRect(), row=v.button.getBoundingClientRect();
       if(row.top<bounds.top)list.scrollTop+=row.top-bounds.top;
       else if(row.bottom>bounds.bottom)list.scrollTop+=row.bottom-bounds.bottom;
     };
     el('pins').append(pin);
   }
 }
 put('rule',r?r.rule+(p?'　X '+p[0].toFixed(2)+'　Y '+(-p[1]).toFixed(2)+' mm':''):'');
 put('msg',r?r.message:emptyMessage);
 const manual=currentSilk&&fixLabel(r)==='需人工调整';
 put('tip',manual?'未找到可展示的安全空位，请在 EDA 内人工调整并复检。':r?(r.state==='仅静态'?'仅静态检查提示，需人工核对。':'')+r.suggestion:'');
}
function refresh(){
 el('priority').hidden=true;el('recordList').hidden=false;
 const f=el('filter').value,q=el('search').value.toLowerCase();
 visible=data.rows.filter(r=>(!group||(r.state!=='仅静态'&&r.rule===group.rule&&
  (group.net==null||r.net===group.net)))&&(r.rule+r.message).toLowerCase().includes(q)&&(!f||f===r.state||f===labelOf(r.severity)||
  (f==='差异'&&diff(r))||(f==='修复候选'&&r.fixable)));
 put('title','检查记录 · '+visible.length);el('list').replaceChildren();
 el('list').hidden=!visible.length;
 el('empty').hidden=!!visible.length;
 if(!visible.length){
   zoom=false;
   put('empty',emptyMessage);
   if(data.rows.length){
     const clear=document.createElement('button');
     clear.textContent='清除搜索和筛选';
     clear.onclick=()=>{choose(null,null);el('search').value='';el('filter').value='';refresh();el('search').focus()};
     el('empty').append(clear);
   }
 }
 el('search').disabled=el('filter').disabled=!data.rows.length;
 for(const [i,r] of visible.entries()){
   const b=document.createElement('button'), badge=document.createElement('span');
    b.className='item '+r.severity;badge.textContent=String(i+1).padStart(2,'0')+'　'+labelOf(r.severity)+'　'+r.state+(r.kind?'　'+r.kind:'')+(r.fixable?'　'+fixLabel(r):'');
   b.append(badge,document.createElement('br'),r.message);
   b.onclick=()=>{zoom=true;select(r);if(innerWidth<=850)el('pcb').scrollIntoView({block:'center'})};el('list').append(b);
 }
 if(['MFG_SILKSCREEN_OVERLAP','ELEC_PASSIVE_SAME_NET'].includes(visible[0]?.rule))zoom=true;
 select(visible[0]);
}
function stepItem(delta){
 if(!selected)return;
 const r=visible[visible.indexOf(selected)+delta];
 if(!r)return;
 zoom=true;select(r);
 const row=r.button||el('list').children[visible.indexOf(r)];
 if(row?.parentElement===el('list')){
  const box=row.getBoundingClientRect(),list=el('list'),rect=list.getBoundingClientRect();
  if(box.top<rect.top)list.scrollTop+=box.top-rect.top;
  else if(box.bottom>rect.bottom)list.scrollTop+=box.bottom-rect.bottom;
 }
}
el('prevItem').onclick=()=>stepItem(-1);
el('nextItem').onclick=()=>stepItem(1);
document.addEventListener('keydown',e=>{
 if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||e.target.closest('input,textarea,select,[contenteditable]')||el('records')?.hidden)return;
 if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
   e.preventDefault();stepItem(e.key==='ArrowRight'?1:-1);
 }
});
el('search').oninput=el('filter').onchange=refresh;
el('zoom').onclick=()=>{zoom=true;select(selected)};el('reset').onclick=()=>{zoom=false;select(selected)};
el('backTop').onclick=()=>{choose(null,null);showTop()};
if(data.priority.length)showTop();else refresh();
if(location.hash==='#silk'){
 const tab=el('groups').querySelector('[data-rule="MFG_SILKSCREEN_OVERLAP"]');
 if(tab){tab.click();document.querySelector('article').scrollIntoView({block:'start'})}
}
</script></html>"""
