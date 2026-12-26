"""Standalone board viewer. No source paths, external resources or remote requests."""
from __future__ import annotations

import json
from itertools import pairwise
from math import dist
from html import escape

from zhuomo.models import BoardSnapshot, CheckReport, track_points
from zhuomo.reporting import width_panel
from zhuomo.reporting.navigation import navigation
from zhuomo.reporting import board_panel


def _board_svg(board):
    points = [p for outline in board.outlines for p in outline.points_mm]
    shapes = []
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
    for pad in board.pads:
        points.append((pad.x_mm, pad.y_mm))
        radius = min(pad.width_mm, pad.height_mm) / 2 if pad.shape.upper() in ("CIRCLE", "ROUND") else .07
        shapes.append(f'<rect data-pad="{escape(pad.id)}" x="{pad.x_mm-pad.width_mm/2}" y="{-pad.y_mm-pad.height_mm/2}" '
                      f'width="{pad.width_mm}" height="{pad.height_mm}" rx="{radius}" fill="#f1ce84"/>')
    for v in board.vias:
        points.append((v.x_mm, v.y_mm))
        shapes.append(f'<circle data-via="{escape(v.id)}" cx="{v.x_mm}" cy="{-v.y_mm}" r="{(v.diameter_mm+v.drill_mm)/4}" '
                      f'stroke="#e8c787" stroke-width="{(v.diameter_mm-v.drill_mm)/2}" fill="#0a2123"/>')
    for outline in board.outlines:
        path = " ".join(f"{x},{-y}" for x, y in outline.points_mm)
        shapes.append(f'<polyline points="{path}" fill="none" stroke="#a8dacc" stroke-width=".12"/>')
    # 位号最后绘制，鼠标事件仍交给下方的定位点。
    shapes.append('<g id="trace" pointer-events="none"></g><g id="pins"></g><g id="designators" pointer-events="none">')
    for c in board.components:
        points.append((c.x_mm, c.y_mm))
        shapes.append(f'<text x="{c.x_mm}" y="{-c.y_mm}" text-anchor="middle" font-size=".84" '
                      f'fill="white" stroke="#10272b" stroke-width=".24" paint-order="stroke">'
                      f'{escape(c.designator)}</text>')
    shapes.append("</g>")
    xs, ys = zip(*(points or [(0, 0), (10, 10)]))
    w, h = max(1, max(xs)-min(xs)), max(1, max(ys)-min(ys))
    margin = max(w, h) * .065
    view = [min(xs)-margin, -max(ys)-margin, w+2*margin, h+2*margin]
    return " ".join(map(str, view)), "".join(shapes)


def render_html(board: BoardSnapshot, report: CheckReport, baseline: CheckReport | None, offline: bool,
                *, static_only: bool = False) -> str:
    priority, routes = navigation(board, report)

    def row(f, state):
        kind = ""
        if f.rule_id == "ELEC_POWER_TRACE_WIDTH":
            kind = {"ai": "AI 线宽建议", "host-agent": "宿主线宽建议",
                    "review": "人工复核", "static_fallback": "静态回退"}.get(f.metadata.get("eval_source"), "静态阈值")
        elif f.rule_id.startswith("MFG_"):
            kind = "制造规则"
        return dict(rule=f.rule_id, kind=kind, ids=f.element_ids, routes=routes.get(id(f), []), message=f.message, suggestion=f.suggestion, severity=f.severity,
                    state=state, fixable=f.fixable, points=[[p.x_mm, -p.y_mm] for p in f.coordinates_mm])

    rows = [row(f, state) for f, state in report.compared_findings(baseline)]
    rows.sort(key=lambda r: (r["state"] not in ("仅语义", "仅静态", "仅复核"),
                             {"error": 0, "warning": 1, "info": 2}.get(r["severity"], 3)))
    view, svg = _board_svg(board)
    data = dict(priority=priority, name=board.project_path.name, count=len(report.findings), parts=len(board.components),
                widthReview=report.width_review, layers=board.layer_count, mode=report.mode, offline=offline, rows=rows,
                degraded=report.semantic_degraded and not static_only,
                reason=report.semantic_degraded_reason, notes=report.semantic_context.notes or [],
                reviews=list(report.review_items or []), evidence=report.semantic_context.evidence_lines(),
                compared=baseline is not None, rules=report.stats.get("rules_executed", 0))
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    # 先替换占位符、最后才插入板图/数据，避免位号里出现 "@DATA@" 时被二次替换放大文件
    page = (_PAGE.replace("@VIEW@", view)
            .replace("@PANEL_STYLE@", board_panel.STYLE)
            .replace("@PANEL_SCRIPT@", board_panel.SCRIPT))
    if report.width_review:
        page = (page.replace("</style>", width_panel.STYLE + "</style>")
                .replace("<aside>", '<aside>' + width_panel.TABS + '<div id="records">')
                .replace("</aside>", "</div>" + width_panel.PANEL + "</aside>")
                .replace("</script>", width_panel.SCRIPT + "</script>"))
    head, tail = page.split("@BOARD@", 1)
    return head + svg + tail.replace("@DATA@", payload, 1)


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
</style>
<main>
<header><i></i><b>琢磨 Zhuomo</b> / 投板前检查 <small>离线报告　·　只读</small></header>
<h1 id="project"></h1><div class="bar"><strong id="count"></strong><span id="source" class="tag"></span><span id="meta" class="muted"></span></div>
<div id="degradation" role="status" hidden></div>
<details id="review" style="background:#fff5df;border:1px solid #edd7a7">
<summary id="reviewTitle"></summary><ul id="reviewList"></ul></details>
<section>
<article><nav><b>PCB 定位图</b><div><button id="zoom">聚焦选中</button> <button id="reset">全板</button></div></nav>
<div id="routeBar" hidden></div><div id="metrics" hidden><div>直线 / mm<b id="direct"></b></div><div>路径 / mm<b id="length"></b></div><div>路径 / 直线<b id="ratio"></b></div></div><div class="canvas"><svg id="pcb" viewBox="@VIEW@" xmlns="http://www.w3.org/2000/svg">@BOARD@</svg></div>
<footer><span>● 顶层走线　<span style="color:#92adff">● 其他层</span>　<span style="color:#f1ce84">■ 焊盘</span></span><em>● 选中走线</em>单位 mm</footer>
<div id="detail" aria-live="polite">
<div id="routeSummary"></div>

<small id="rule"></small><div id="msg"></div><p id="tip"></p>
<details id="traceLog" hidden><summary id="traceCount"></summary><div id="traceIds"></div></details></div></article>
<aside><div id="priority" hidden><h2>优先复核</h2>
<p>错误优先，其次看电气告警、线宽相对缺口与去耦距离。仅列当前结果中的前三项。</p>
<div id="topItems"></div><button id="openAll"></button></div>
<div id="recordList"><button id="backTop">← 优先复核</button><nav><b id="title"></b><span class="muted" id="delta"></span></nav>
<nav><input type="search" id="search" placeholder="搜索位号、网络或规则" aria-label="搜索告警">
<select id="filter" aria-label="筛选"><option value="">全部记录</option><option>差异</option><option>仅语义</option><option>仅静态</option><option>可预览修复</option><option>错误</option><option>警告</option><option>提示</option></select></nav>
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
put('project',data.name);put('count',data.count+' 条当前告警');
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
if(data.reviews.length>3)el('review').open=false;
put('reviewTitle','需人工复核 · '+data.reviews.length+' 项（不计入告警）');
for(const item of data.reviews){
 const li=document.createElement('li');li.textContent=item;el('reviewList').append(li);
}
put('notes',[...new Set([data.reason,...data.evidence,...data.notes].filter(Boolean))].join('\n')||'本次检查没有额外备注。');
let selected,visible=[],zoom=false;
const emptyMessage=data.rows.length?'没有匹配的记录':'本次检查未发现告警';
const refs=Array.from(el('designators').children,node=>({node,bounds:node.getBBox()}));
function placeLabels(points,radius,top){
 for(const {node,bounds:b} of refs){
   const hit=points.find(([x,y])=>x>=b.x-radius&&x<=b.x+b.width+radius&&y>=b.y-radius&&y<=b.y+b.height+radius);
   if(!hit){node.removeAttribute('transform');continue}
   const above=hit[1]-radius-b.height;
   const y=above>top?above:hit[1]+radius;
   node.setAttribute('transform','translate(0 '+(y-b.y)+')');
 }
}
@PANEL_SCRIPT@
function select(r,scroll=false){
 if(selected!==r)activeRoute=r?.rule==='ELEC_DECOUPLING_DISTANCE'?r.routes?.[0]||null:null;
 const region=drawTrace(r);
 selected=r;
 const p=r?.points[0], view=zoom&&region?region:zoom&&p?[p[0]-size*.15,p[1]-size*.15,size*.3,size*.3]:box;
 el('pcb').setAttribute('viewBox',view.join(' '));el('pins').replaceChildren();
 el('zoom').disabled=!p&&!region;
 const selectedRadius=Math.max(view[2],view[3])*.018;
 placeLabels(r?.points||[],selectedRadius*1.25+.5,view[1]);
 for(const [i,v] of visible.entries()){
   const btn=v.button||el('list').children[i];btn.classList.toggle('active',r===v);btn.setAttribute('aria-pressed',String(r===v));
   if(scroll&&r===v)btn.scrollIntoView({block:'nearest'});
   if(activeRoute?.ok || (v!==r&&v.button&&v.title))continue;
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
 put('tip',r?(r.state==='仅静态'?'仅静态检查提示，需人工核对。':'')+r.suggestion:'');
}
function refresh(){
 el('priority').hidden=true;el('recordList').hidden=false;
 const f=el('filter').value,q=el('search').value.toLowerCase();
 visible=data.rows.filter(r=>(r.rule+r.message).toLowerCase().includes(q)&&(!f||f===r.state||f===labelOf(r.severity)||
  (f==='差异'&&diff(r))||(f==='可预览修复'&&r.fixable)));
 put('title','检查记录 · '+visible.length);el('list').replaceChildren();
 el('list').hidden=!visible.length;
 el('empty').hidden=!!visible.length;
 if(!visible.length){
   zoom=false;
   put('empty',emptyMessage);
   if(data.rows.length){
     const clear=document.createElement('button');
     clear.textContent='清除搜索和筛选';
     clear.onclick=()=>{el('search').value='';el('filter').value='';refresh();el('search').focus()};
     el('empty').append(clear);
   }
 }
 el('search').disabled=el('filter').disabled=!data.rows.length;
 for(const [i,r] of visible.entries()){
   const b=document.createElement('button'), badge=document.createElement('span');
    b.className='item '+r.severity;badge.textContent=String(i+1).padStart(2,'0')+'　'+labelOf(r.severity)+'　'+r.state+(r.kind?'　'+r.kind:'')+(r.fixable?'　可预览修复':'');
   b.append(badge,document.createElement('br'),r.message);
   b.onclick=()=>{zoom=true;select(r);if(innerWidth<=850)el('pcb').scrollIntoView({block:'center'})};el('list').append(b);
 }
 select(visible[0]);
}
el('search').oninput=el('filter').onchange=refresh;
el('zoom').onclick=()=>{zoom=true;select(selected)};el('reset').onclick=()=>{zoom=false;select(selected)};
if(data.priority.length)showTop();else refresh();
</script></html>"""
