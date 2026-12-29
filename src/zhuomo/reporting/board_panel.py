"""Offline evidence panel for the existing SVG viewer."""

STYLE = r"""
[hidden]{display:none!important}
main{max-width:1490px;padding:18px 3.5vw}
header{padding-bottom:11px}header i{margin-left:5px}
h1{font-size:23px;margin:15px 0 5px;overflow-wrap:anywhere}
.bar{margin-bottom:14px}.bar strong{font-size:16px}
aside,article,.canvas,#detail{min-width:0}article{background:#0d292c}
.canvas{position:relative;min-height:clamp(260px,36vh,480px);overflow:hidden}
#pcb{position:absolute;inset:0;max-height:none}
#pcb.focus [data-track]:not(.lit){opacity:.29}
#pcb.focus [data-pad]:not(.lit){opacity:.61}
#pcb [data-track].lit{stroke:#ffbd52;opacity:1}
#pcb [data-pad].lit,#pcb [data-via].lit{stroke:#ff985f;opacity:1}
#pcb [data-pad].lit{stroke-width:.055}
#pcb.silkFocus [data-silk]:not(.lit){opacity:.28}
#pcb.silkFocus [data-silk].lit{fill:#fff8d8}
#pcb.silkFocus [data-via].lit{stroke:#ffae81}
#silkInfo{color:#ffdb9c;font-size:13px;margin-bottom:7px}
#routeBar{display:flex;gap:8px;flex-wrap:wrap;padding:0 16px 10px}
#routeBar button{font-size:13px;border-radius:7px;padding:5px 12px}
#routeBar button[aria-pressed=true]{background:#b3efde;color:#0a403c;border-color:#b3efde}
#detail{min-height:111px;padding:13px 18px;overflow-wrap:anywhere}
#detail p{font-size:13px;margin:4px 0}
#detail #routeSummary{font-size:13px;color:#f4d290;margin:3px 0}
#detail details{background:transparent;padding:0;margin:7px 0 0;color:#c1ddd9;font:12px/1.65 Consolas,monospace}
#traceIds{max-height:122px;overflow:auto;white-space:pre-wrap}
#metrics{background:#163638;padding-inline:18px;display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:7px 18px;border-bottom:1px solid #345352}
#metrics div{display:grid;font-size:12px;color:#b6d1ce}
#metrics b{font:600 clamp(17px,1.6vw,24px) Consolas,monospace;color:white}
#metrics div:nth-child(2) b{color:#ffca76}
#priority{padding:18px 19px}
#priority h2{margin:0;font-size:18px}#priority p{color:#607875;font-size:12px;margin:5px 0 14px}
#topItems{display:grid;gap:10px}
#topItems button{display:grid;grid-template-columns:30px 1fr;gap:3px 8px;position:relative;padding:14px 12px;text-align:left;border-radius:11px;overflow-wrap:anywhere}
#topItems button.active{background:#e8f6f1;border-color:#14836d;box-shadow:inset 3px 0 #14836d}
#topItems b{font:600 15px/25px Consolas,monospace;color:#62857d;grid-row:1/4}
#topItems strong{font-size:16px}
#topItems small{grid-column:2;color:#42645e}#topItems .note{color:#9b5918}
#openAll{margin:16px 0 0;width:100%;color:white;background:#116c5f;border:0;padding:10px}
#backTop{color:#006b5c;margin:10px 12px 0;font-weight:bold}
article nav div{display:flex;gap:5px}article nav button{font-size:12px}
footer{padding:9px 16px}footer em{font-style:normal;color:#ffca76}
#review{margin:10px 0;padding:8px 14px}
@media(max-width:850px){#priority{padding:14px}section{gap:10px}.canvas{min-height:clamp(218px,35vh,315px)}article nav{padding:10px 12px}#detail{padding:11px 13px}#metrics b{font-size:18px}#routeBar{gap:5px;padding:0 10px 8px}#routeBar button{font-size:12px;padding:4px 8px}footer{gap:4px;padding:6px 12px}#list{height:330px}}
"""

SCRIPT = r"""
const tracks=new Map(), pads=new Map();
for(const node of el('pcb').querySelectorAll('[data-track]'))tracks.set(node.dataset.track,node);
for(const node of el('pcb').querySelectorAll('[data-pad],[data-via]'))pads.set(node.dataset.pad??node.dataset.via,node);
const examples=new Map(Array.from(el('silkExamples').children,n=>[n.dataset.example,n]));
const silkMarks=new Map(Array.from(el('conflicts').children,n=>[n.dataset.conflict,n]));
const silkTexts=new Map(Array.from(el('designators').children,n=>[n.dataset.silk,n]));
let activeRoute=null,currentSilk=null;
function drawTrace(r){
 const svg=el('pcb'),bar=el('routeBar'),trace=el('trace');
 trace.replaceChildren();bar.replaceChildren();
 svg.querySelectorAll('.lit').forEach(n=>n.classList.remove('lit'));
 const routes=r?.routes||[],width=r?.rule==='ELEC_POWER_TRACE_WIDTH';
 const options=width&&routes.length?[null,...routes]:routes;
 bar.hidden=!options.length;
 for(const route of options){
   const b=document.createElement('button');
   b.textContent=route?route.label:'告警线段 · '+r.ids.length;
   b.setAttribute('aria-pressed',String(activeRoute===route));
   b.onclick=()=>{activeRoute=route;zoom=true;select(r)};
   bar.append(b);
 }
 const a=activeRoute,ids=a?a.ids:r?.ids||[],points=[],group=!!a||width;
 if(currentSilk)currentSilk.setAttribute('display','none');
 currentSilk=r?.rule==='MFG_SILKSCREEN_OVERLAP'?silkMarks.get(ids[0]):null;
 svg.classList.toggle('silkFocus',!!currentSilk);
 el('silkInfo').hidden=!currentSilk;
 for(const n of el('silkExamples').children)n.hidden=!currentSilk||n.dataset.example!==ids[0];
 if(currentSilk){
   currentSilk.removeAttribute('display');
   silkTexts.get(ids[0])?.classList.add('lit');
   put('silkLayer',currentSilk.dataset.info);
   const b=currentSilk.getBBox();
   points.push([b.x,b.y],[b.x+b.width,b.y+b.height]);
 }
 const lines=[];
 for(const id of ids){
   const n=tracks.get(id)||pads.get(id);
   if(!n)continue;
   n.classList.add('lit');
   const b=n.getBBox();points.push([b.x,b.y],[b.x+b.width,b.y+b.height]);
   if(zoom&&r?.rule==='ELEC_PASSIVE_SAME_NET'&&n.dataset.number){
     const labels=[n.dataset.number,n.dataset.net],size=Math.min(b.height*.29,b.width*.31);
     for(const [i,value] of labels.entries()){
       const t=document.createElementNS('http://www.w3.org/2000/svg','text');
       t.textContent=value.length>6?value.slice(0,5)+'…':value;
       t.setAttribute('x',b.x+b.width/2);t.setAttribute('y',b.y+b.height/2+(i-.5)*size*1.16);
       t.setAttribute('text-anchor','middle');t.setAttribute('dominant-baseline','central');
       t.setAttribute('font-size',Math.min(size,b.width*1.1/t.textContent.length));
       t.setAttribute('fill','#1a3432');t.setAttribute('font-weight','bold');trace.append(t);
     }
   }
   if(tracks.has(id)){
     const len=Number(n.dataset.length);
     lines.push(id+'  ·  层 '+n.dataset.layer+'  ·  '+len.toFixed(3)+' mm  ·  宽 '+Number(n.getAttribute('stroke-width')).toFixed(4)+' mm');
   }
 }
 svg.classList.toggle('focus',!!points.length);
 el('traceLog').hidden=!lines.length;
 el('traceLog').open=false;
 put('traceCount','查看图元明细 · '+lines.length+' 段');put('traceIds',lines.join('\n'));
 const metrics=el('metrics');
 metrics.hidden=!a?.ok;
 if(a?.ok){
   put('direct',a.direct_mm.toFixed(2));put('length',a.length_mm.toFixed(2));
   put('ratio',a.ratio?a.ratio.toFixed(2)+'×':'—');
 }
 put('routeSummary',a?(a.ok?a.start+' → '+a.end+'　·　顶层 '+ids.length+' 段　·　虚线为直线距离':(a.start?a.start+' → '+a.end+'　':'')+'待核 · '+a.reason):'');
 if(a?.endpoints&&a.ok){
   points.push(...a.endpoints);
   const [[x,y],[u,v]]=a.endpoints;
   function mark(type,attrs){
     const node=document.createElementNS('http://www.w3.org/2000/svg',type);
     for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
     trace.append(node);
   }
   mark('line',{x1:x,y1:y,x2:u,y2:v,stroke:'#f7fcfd','stroke-width':.075,'stroke-dasharray':'.28 .22'});
   for(const [cx,cy] of a.endpoints)mark('circle',{cx,cy,r:.49,fill:'none',stroke:'#fff','stroke-width':.12});
 }
 if(!points.length||!(group||currentSilk||r?.rule==='ELEC_CAP_POLARITY'||r?.rule==='ELEC_PASSIVE_SAME_NET'))return null;
 let x=Infinity,y=Infinity,u=-Infinity,v=-Infinity;
 for(const [a,b] of points){x=Math.min(x,a);u=Math.max(u,a);y=Math.min(y,b);v=Math.max(v,b)}
 const gap=Math.max(2,(u-x)*.12,(v-y)*.12);
 return [x-gap,y-gap,u-x+2*gap,v-y+2*gap];
}
function showTop(){
 el('priority').hidden=false;el('recordList').hidden=true;
 visible=data.priority;zoom=true;el('topItems').replaceChildren();
 for(const [i,v] of visible.entries()){
   const btn=document.createElement('button'),num=document.createElement('b');
   const heading=document.createElement('strong'),desc=document.createElement('small'),note=document.createElement('small');
   num.textContent='0'+(i+1);heading.textContent=v.title;
   desc.textContent=v.routes[0]?.ok&&v.rule==='ELEC_DECOUPLING_DISTANCE'?
      '直线 '+v.routes[0].direct_mm.toFixed(2)+' mm　/　走线 '+v.routes[0].length_mm.toFixed(2)+' mm':
      (v.title===v.message?v.suggestion:v.message);
   note.className='note';note.textContent=labelOf(v.severity)+'　·　'+(v.fixable?fixLabel(v):v.rule==='ELEC_POWER_TRACE_WIDTH'?'核对负载与铜厚':v.routes.length?'核对供电与接地':'查看依据');
   btn.append(num,heading,desc,note);
   btn.onclick=()=>{zoom=true;select(v);if(innerWidth<=850)el('pcb').scrollIntoView({block:'center'})};
   v.button=btn;el('topItems').append(btn);
 }
 put('openAll','查看全部记录 · '+data.rows.length+' 条　→');
 select(visible[0]);
}
el('backTop').hidden=!data.priority.length;
el('backTop').onclick=showTop;
el('openAll').onclick=()=>{zoom=false;refresh()};
"""
