"""Self-contained power-width review controls for the offline board report."""

STYLE = r"""
aside,article{min-width:0}
#widthTabs{padding:7px;gap:5px;background:#edf4f2}
#widthTabs button{flex:1;border:0;background:none;color:#47625c;font-weight:600}
#widthTabs [aria-pressed=true]{color:#006855;background:white;box-shadow:0 1px 3px #17473920}
#widthPanel{padding:14px 16px;overflow-wrap:anywhere}
#widthPanel select,#widthPanel input{min-width:0;max-width:100%;width:100%;padding:6px}
#widthPanel label{display:block;color:#47635d;font-size:12px}
#widthPanel label select,#widthPanel label input{font-size:14px;margin-top:3px;color:#173637}
#widthPanel [hidden],#widthTabs[hidden]{display:none}
.wFlex{display:flex;align-items:center;justify-content:space-between;gap:10px}
.wFlex label{flex:1;min-width:0}
.wSummary{background:#103a37;color:#fff;border-radius:11px;padding:12px 14px;margin-bottom:12px}
.wSummary small{color:#afdfd4}.wSummary strong{display:block;font-size:20px;line-height:1.4}
#exportWidth{border:0;background:#b9f0d9;color:#094a3b;font-weight:bold}
.wValues{display:grid;grid-template-columns:repeat(3,1fr);margin:10px 0;background:#eff6f3;border-radius:9px;padding:9px 10px;gap:6px}
.wValues strong{display:block;font-size:16px}
#widthNotes{margin:8px 0;padding:0;font-size:12px;color:#49665f}
#widthNotes p{margin:6px 0;white-space:pre-wrap}
#widthResult{padding:9px 0;color:#07614e;font-weight:bold}
#widthResult.invalid{color:#a23422}
#widthTracks{max-height:215px;overflow:auto;border-top:1px solid #e1eae7;margin-top:5px}
#widthTracks button{display:grid;grid-template-columns:1fr auto;gap:8px;width:100%;border:1px solid transparent;
 border-bottom-color:#e4edea;border-radius:5px;text-align:left;font-size:12px;padding:8px}
#widthTracks button.active{background:#dcf3ea;border-color:#419e87}
#widthTracks button.warn b{color:#a64318}#widthTracks button small{display:block}
#widthInfo,#widthHint{font-size:12px;color:#52685f;margin-top:7px}
@media(max-width:480px){#widthPanel{padding:11px}.wSummary{padding:10px}.wSummary strong{font-size:17px}
.wFlex{gap:6px}.wValues small{font-size:11px}#widthTabs button{padding:7px 2px}}
"""

TABS = """
<nav id="widthTabs" hidden aria-label="报告视图">
<button id="showRecords" aria-pressed="true">检查记录</button>
<button id="showWidths" aria-pressed="false">线宽复核</button>
</nav>
"""

PANEL = """
<div id="widthPanel" hidden>
 <div class="wSummary">
  <div class="wFlex">
   <div><small>总告警 · 原始 → 预计</small><strong id="widthTotal" aria-live="polite"></strong></div>
   <div><small>线宽告警</small><strong id="widthCount"></strong></div>
   <button id="exportWidth">导出复核</button>
  </div>
  <small id="widthStatus"></small>
 </div>
 <div class="wFlex"><label>电源网络<select id="widthNet"></select></label>
  <label>复核决定<select id="widthAction">
   <option value="pending">待复核</option><option value="accept">采纳 AI 建议</option>
   <option value="static">使用静态配置值</option><option value="custom">自定义阈值</option>
  </select></label>
 </div>
 <label id="widthInput" hidden>自定义阈值（0.1–10 mm）
  <input type="number" id="customWidth" min="0.1" max="10" step="any" required>
 </label>
 <div class="wValues">
  <div><small>静态配置 / mm</small><strong id="widthStatic"></strong></div>
  <div><small>AI 建议 / mm</small><strong id="widthAI"></strong></div>
  <div><small>本次检查 / mm</small><strong id="widthCurrent"></strong></div>
 </div>
 <div id="widthInfo"></div>
 <details id="widthNotes"><summary>查看建议依据与缺失信息</summary><p id="widthEvidence"></p></details>
 <div id="widthResult" role="status"></div>
 <div class="wFlex"><b id="widthTrackTitle"></b><small>选择一段定位到板图</small></div>
 <div id="widthTracks"></div>
 <div id="widthHint"></div>
</div>
"""

SCRIPT = r"""
function initWidths(w){
 const nets=w.networks;
 const draft=nets.map(n=>({net:n.net,action:n.action,width_mm:n.action==='custom'?n.effective_mm:null}));
 const netSelect=el('widthNet'), action=el('widthAction'), input=el('customWidth');
 const sum=fn=>nets.reduce((s,n,i)=>s+fn(n,i),0);
 const original=sum(n=>n.original_count), checked=sum(n=>n.count);
 const other=data.count-checked;
 const fmt=v=>v==null?'未提供':String(v);
 const threshold=(n,d)=>({pending:n.original_mm,accept:n.suggested_mm,static:n.static_mm,custom:d.width_mm})[d.action];
 const valid=v=>Number.isFinite(v)&&v>=0.1&&v<=10;
 const below=(v,limit)=>v<limit-w.tolerance_mm;
 let index=0, segment=0;
 el('widthTabs').hidden=false;
 put('showWidths','线宽复核 · '+nets.length+' 网');
 nets.forEach(n=>netSelect.add(new Option(n.net,n.net)));
 el('exportWidth').hidden=!w.binding;
 const hint=w.binding?'待复核保留原值。导出后用 check --review 重新计算。预览不修改 PCB。':
     '本次仅支持预览。请用原始 --semantic 输入或 --static-only 生成可导出的报告。';
 put('widthHint',hint);
 function switchView(widths){
   el('widthPanel').hidden=!widths;el('records').hidden=widths;
   el('showRecords').setAttribute('aria-pressed',String(!widths));
   el('showWidths').setAttribute('aria-pressed',String(widths));
   zoom=false;
   if(widths)loadNet();else if(data.priority.length)showTop();else refresh();
 }
 el('showWidths').onclick=()=>switchView(true);
 el('showRecords').onclick=()=>switchView(false);
 function loadNet(){
   index=netSelect.selectedIndex;segment=0;zoom=false;
   const n=nets[index],d=draft[index];
   action.value=d.action;
   action.querySelector('[value=accept]').disabled=n.suggested_mm==null;
   input.value=d.width_mm??'';
   put('widthStatic',fmt(n.static_mm));put('widthAI',fmt(n.suggested_mm));put('widthCurrent',fmt(n.effective_mm));
   const origin=({ai:'模型接口', 'host-agent':'宿主 Agent',static:'静态配置',static_fallback:'静态回退'})[n.original_source];
   put('widthInfo',origin+' · 原始阈值 '+fmt(n.original_mm)+' mm'+(n.effective_source==='review'?' · 已人工复核':'')+
       (w.provider?' · '+w.provider+' · 请求 '+(w.model||'未提供')+' · 返回 '+(w.returned_model||'未提供'):
        w.source==='host-agent'?' · 型号未提供':''));
   const notes=w.source==='static'?[]:data.notes;
   const missing=n.original_source==='static_fallback'?'该网络缺少有效建议，使用静态配置。\n':'';
   put('widthEvidence',missing+(notes.length?'整板语义备注 · 自由文本，未经校验，未必对应此网络\n'+notes.join('\n'):
       '未提供可核实的逐网估算依据。')+'\n请核实实际负载、铜厚、长度和允许温升。'+
       '\n判定使用原始宽度。低于阈值超过 '+w.tolerance_mm+' mm 才告警。'+
       (data.offline?'':'\n本次已启用联网查料，复检固定离线，其他告警可能变化。'));
   update();
 }
 function update(changed=false){
   if(changed)put('widthHint',hint);
   const n=nets[index],d=draft[index];
   el('widthInput').hidden=d.action!=='custom';
   const bad=draft.some(v=>v.action==='custom'&&!valid(v.width_mm));
   const limit=threshold(n,d), invalid=d.action==='custom'&&!valid(limit);
   const predicted=bad?null:sum((net,i)=>net.segments.reduce((c,s)=>c+Number(below(s[2],threshold(net,draft[i]))),0));
   put('widthTotal',(original+other)+' → '+(bad?'—':predicted+other));
   put('widthCount',original+' → '+(bad?'—':predicted));
   put('widthStatus','待复核 '+draft.filter(v=>v.action==='pending').length+' / '+nets.length+
       ' 网 · 其他告警 '+other+' 条'+(w.reviewed?' · 已导入决定':''));
   el('exportWidth').disabled=bad;
   for(const [i,net] of nets.entries()){
     const item=draft[i],error=item.action==='custom'&&!valid(item.width_mm);
     netSelect.options[i].textContent=net.net+(error?' · 输入无效':item.action==='pending'?'':' · 已选');
   }
   let hits=0;
   const holder=el('widthTracks'),scroll=holder.scrollTop;
   holder.replaceChildren();
   visible=n.segments.map(([x,y,width,id],i)=>{
     const warn=!invalid&&below(width,limit);
     if(warn)hits++;
     const b=document.createElement('button'),label=document.createElement('span'),coords=document.createElement('small');
     coords.textContent='X '+x.toFixed(2)+'　Y '+y.toFixed(2)+' mm';
     label.append(id,coords);
     const score=document.createElement('b');
     score.textContent=fmt(width)+' mm'+(warn?' · 偏窄':'');
     b.classList.toggle('warn',warn);b.append(label,score);holder.append(b);
     const row={rule:n.net,ids:[id],points:[[x,-y]],message:'走线 '+id+' · 实际 '+fmt(width)+' mm',
       suggestion:invalid?'请填写有效阈值':('预览阈值 '+fmt(limit)+' mm · '+(warn?'低于阈值':'未低于阈值')),button:b};
     b.onclick=()=>{segment=i;zoom=true;select(row);if(innerWidth<=850)el('pcb').scrollIntoView({block:'center'})};
     return row;
   });
   const values=new Set(n.segments.map(s=>s[2]));
   put('widthTrackTitle',n.segments.length+' 段 · '+(values.size===1?fmt(n.segments[0][2])+' mm':values.size+' 种宽度'));
   el('widthResult').classList.toggle('invalid',bad);
   put('widthResult',bad?(invalid?'请输入 0.1 至 10 mm 的有效数值':'其他网络存在无效阈值，请先修正'):
       '预览 '+fmt(limit)+' mm　·　本网告警 '+n.original_count+' → '+hits+' 条');
   holder.scrollTop=scroll;
   select(visible[segment]);
 }
 netSelect.onchange=()=>{el('widthTracks').scrollTop=0;loadNet()};
 action.onchange=()=>{draft[index].action=action.value;update(true);if(action.value==='custom')input.focus()};
 input.oninput=()=>{draft[index].width_mm=input.valueAsNumber;update(true)};
 el('exportWidth').onclick=()=>{
   const decisions=draft.map(({net,action,width_mm})=>action==='custom'?{net,action,width_mm}:{net,action});
   const text=JSON.stringify({schema:w.schema,binding:w.binding,decisions},null,2);
   const url=URL.createObjectURL(new Blob([text],{type:'application/json'}));
   const a=document.createElement('a');a.href=url;a.download='review.json';a.click();
   setTimeout(()=>URL.revokeObjectURL(url),1000);
   put('widthHint','已生成 review.json。请保留原输入和配置，用 check --review 导入复检。');
 };
 if(w.reviewed)switchView(true);
}
initWidths(data.widthReview);
"""
