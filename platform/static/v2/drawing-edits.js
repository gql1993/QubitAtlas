'use strict';

// The displayed plan ID ties execution to the original file and object revision.
// An edited control invalidates everything that depends on it.
window.createDrawingEdits = function({state,api,apiPost,apiUpload,fetchResponse,esc,toast,saved}) {
  const $ = id => document.getElementById(id);
  const dialog = document.createElement('dialog');
  dialog.id='de-studio';
  dialog.setAttribute('aria-label','识图改图与仿真');
  document.body.append(dialog);
  const endpoint='/drawing-edits';
  const num=(x,d=3)=> Number.isFinite(x)? x.toFixed(d):'—';
  const signed=(x,d=3)=> Number.isFinite(x)? (x>0?'+':'')+num(x,d):'—';
  const lists=values=>'<ul>'+values.map(v=>'<li>'+esc(v)+'</li>').join('')+'</ul>';
  const smallHash=s=>esc(s?.slice(0,12));
  let seq=0, ctx, intent, result, caps, shortlist, enableGoals=false,goalMode=false,saving=false;
  const route=()=>/^#drawings\/edit(?:\/(rabi|layout|readout|goal|design))?$/.exec(location.hash);
  const markups=window.createDrawingMarkups({api,apiPost,esc});
  const lab=window.createDrawingAnalysis({api,apiPost,apiUpload,fetchResponse,esc,adopt:adoptEntity,
    original:()=>originalURL,markup:area=>markups.open(ctx,originalURL,area),apply:command=>{
      switchMode(false);
      $('de-engine').value='offline';
      $('de-prompt').value=command;
      $('de-prompt').focus();
      status('已填入模型建议。请核对文字与原始要求，再点击解析修改意图。');
    }});
  let originalURL,located;
  function clearOriginal(){
    lab.reset();
    markups.reset();
    located=null;
    if(originalURL)URL.revokeObjectURL(originalURL);
    originalURL=null;
  }
  function reset(keepRoute=false) {
    clearOriginal();
    ++seq;
    if (dialog.open) dialog.close();
    if (keepRoute!==true && route()) history.replaceState(null,'','#drawings');
    dialog.replaceChildren();
    ctx=intent=result=caps=shortlist=null;
    saving=false;
  }
  dialog.oncancel=e=>{ e.preventDefault(); if(!saving) reset(); };
  function status(msg='',error=false) {
    $('de-status').textContent=msg;
    $('de-status').classList.toggle('de-error',error);
  }
  function lock(v) {
    $('de-controls').disabled=v;
    $('de-save').disabled=v || !result;
    for(const b of dialog.querySelectorAll('[data-de-trial]'))b.disabled=v;
    $('de-close').disabled=saving;
    $('de-studio').setAttribute('aria-busy',String(v));
  }
  function invalidate(all=true) {
    result=null;
    $('de-files').innerHTML='';
    $('de-save').disabled=true;
    $('de-result').innerHTML='';
    if(all) {
      shortlist=null;
      $('de-study').innerHTML='';
      intent=null;
      $('de-plan').innerHTML='';
      $('de-run').hidden=true;
    }
    if(ctx) status(all?'请重新解析指令。':'条件已变化，请重新执行 CAD 与仿真。');
  }
  function source() {
    return {project_id:state.project,revision_id:$('de-src').value||null,page:Number($('de-page').value)||1};
  }
  function pageOptions(count,current) {
    $('de-paging').hidden=count<2;
    $('de-page').innerHTML=Array.from({length:count},(_,i)=>'<option value="'+(i+1)+'" '+(i+1===current?'selected':'')+'>第 '+(i+1)+' 页</option>').join('');
  }
  function picked() {
    const item=state.drawings.find(d=>d.edit_sources?.some(s=>s.revision_id===$('de-src').value));
    const page=item?.number==='SQ01-MEAS-PDF'?4:1;
    pageOptions(page,page);
    recognize();
  }
  function visual(url,caption) {
    return `<figure><button type="button" class="de-magnify" title="点击放大或还原" aria-label="${esc(caption)}，点击放大或还原"><span class="de-canvas"><img alt="${esc(caption)}" src="${esc(url)}"></span></button><figcaption>${esc(caption)}</figcaption></figure>`;
  }

  async function loadOriginal(rec,host){
    const path='/drawings/'+encodeURIComponent(rec.drawing_id)+'/revisions/'+encodeURIComponent(rec.revision_id)+'/preview?page='+rec.page;
    try{
      const response=await fetchResponse(path);
      if(response.headers.get('X-QA-Placeholder'))throw new Error('请在原 CAD 中核对图元。');
      const blob=await response.blob();
      if(!host.isConnected)return;
      originalURL=URL.createObjectURL(blob);
      $('de-markup').disabled=false;
      host.outerHTML=visual(originalURL,rec.filename+(rec.format==='pdf'?' · 第 '+rec.page+' 页':' · 参考预览'));
      if(rec.format==='pdf')for(const b of dialog.querySelectorAll('[data-de-locate]'))b.disabled=false;
    }catch(e){
      if(host.isConnected)host.textContent='原图预览暂不可用。'+e.message;
    }
  }
  function locate(index) {
    const fact=ctx?.record?.semantics?.facts?.[index];
    const canvas=dialog.querySelector('#de-origin .de-canvas');
    if(!canvas||!fact?.bbox)return;
    const img=canvas.closest('button');
    if(!img.classList.contains('de-zoom'))img.click();
    canvas.querySelector('.de-mark')?.remove();
    const [x,y,w,h]=fact.bbox;
    located=fact.bbox;
    $('de-markup').textContent='圈注此处';
    const mark=document.createElement('span');
    mark.className='de-mark';
    Object.assign(mark.style,{left:100*x+'%',top:100*y+'%',width:100*w+'%',height:100*h+'%'});
    canvas.appendChild(mark);
    img.focus({preventScroll:true});
    mark.scrollIntoView({block:'center',inline:'center'});
    status('已定位第 '+ctx.record.page+' 页 · '+fact.label+'　'+fact.value+'。点击原图还原。');
  }
  function semanticPanel(s,canLocate=false){
    if(!s?.facts?.length)return '';
    const labels={explicit:'图中标注',curated:'登记依据',inferred:'推断待核'};
    const row=f=>`<div class="de-fact"><span class="de-basis">${esc(labels[f.basis]||'待核')}</span>
       <span><strong>${esc(f.label)}</strong>　${esc(f.value)}
       <small>${esc(f.evidence)}${f.object_ids?.length?' · '+esc(f.object_ids.join(' / ')):''}</small></span>
       ${canLocate&&f.bbox?'<button type="button" disabled data-de-locate="'+s.facts.indexOf(f)+'">定位原图</button>':''}</div>`;
    return `<section class="de-sem"><div class="de-line"><b>图纸识别依据</b><span class="de-muted">${esc(s.summary)}</span></div>
       ${s.facts.slice(0,2).map(row).join('')}
       <details><summary>全部 ${s.facts.length} 条工程信息与限制</summary>${s.facts.slice(2).map(row).join('')}
       ${lists(s.warnings||[])}</details></section>`;
  }
  function studyPanel(s,active=false,chosen=null) {
    if(!s)return '';
    const g=s.goal, pulse=s.mode==='pulse', digits=pulse?5:g.metric==='f01_ghz'?6:3;
    const metric=v=>Number.isFinite(v)?num(v*(pulse?100:1),digits)+(pulse?'%':''):'—';
    const units=pulse?'':(' / '+esc(g.unit));
    const row=(p,index)=>{
      const original=index<0, selected=!original&&chosen===p.parameter;
      const tag=original?'原图':p.parameter===s.selected?'建议':!pulse&&p.parameter===s.closest?'偏差最小':'试算';
      const reason=original?p.reason:pulse?p.reason:p.status==='unresolved'?'未分辨':p.status==='mesh_sensitive'?'网格敏感':'趋势一致';
      const state=pulse?(p.in_band?'容差内':'范围外'):(p.both?'两档在范围内':p.in_band?'仅细网格在内':'容差外');
      return `<tr class="${selected?'de-selected':''}"><th>${p.parameter} <span>${tag}</span></th>
        <td>${metric(p.value)}</td>${pulse?'':'<td>'+metric(p.coarse)+'</td>'}
        <td>${metric(pulse?Math.abs(p.error):p.worst)}</td>
        <td>${esc(reason)}<small>${state}</small></td>
        ${active?'<td>'+(original?'—':'<button type="button" data-de-trial="'+index+'">'+(selected?'重绘':'试绘')+'</button>')+'</td>':''}</tr>`;
    };
    const details=pulse?s.grid_count.toLocaleString('zh-CN')+' 个脉宽 · 步长 '+s.step_ns+' ns':s.candidates.length+' 个 CAD 变体 · '+s.settings.grid+'² / '+s.settings.grid/2+'²';
    return `<section class="de-report de-study">
      <div class="de-line"><b>目标反推 · ${esc(g.label)}</b><span class="de-muted">${esc(details)}</span></div>
      <div class="de-goalline">${esc(g.prompt)}　·　${s.bounds[0]}–${s.bounds[1]} ${pulse?'ns':'µm'}</div>
      <p class="de-verdict ${['feasible','predicted','already_met'].includes(s.status)?'':'de-warn'}">${esc(s.summary)}</p>
      <div class="de-scroll"><table><thead><tr><th>${pulse?'脉宽 / ns':'间隙 / µm'}</th><th>${pulse?'末态 P₁':'细网格'+units}</th>
        ${pulse?'':'<th>粗网格'+units+'</th>'}<th>${pulse?'绝对偏差':'最大偏差'+units}</th><th>判断依据</th>${active?'<th>对照</th>':''}</tr></thead>
        <tbody>${row(s.baseline,-1)}${s.candidates.map(row).join('')}</tbody></table></div>
      <details><summary>搜索过程与模型限制</summary><p>${esc(s.method)}</p>
        ${pulse?'':lists(s.candidates.map(v=>v.parameter+' µm · '+v.reason))}${lists(s.warnings)}
        <small>方案摘要　${smallHash(s.sha256)}</small></details></section>`;
  }
  function nativePanel(n){
    return n?`<div class="de-native"><strong>${esc(n.engine)} · ${esc(n.version)}</strong>
      <span>OASIS 回读通过 · ${n.verified_layers} 层</span>
      <span class="de-plus">新增 ${num(n.added_um2,1)} µm²</span>
      <span class="de-minus">移除 ${num(n.removed_um2,1)} µm²</span>
      <small>在 KLayout 中打开 comparison.oas，加载 comparison.lyp 查看增减区域。完整候选为 candidate.oas。</small></div>`:'';
  }
  function switchMode(goal) {
    invalidate();
    $('de-direct').hidden=goal;
    $('de-goal').hidden=!goal;
    $('de-optimize').hidden=!goal;
    goalMode=goal;
    for(const b of dialog.querySelectorAll('[data-de-mode]'))b.setAttribute('aria-pressed',String(goal===(b.dataset.deMode==='goal')));
    status(goal?'设置物理目标、绝对容差与可改范围。只生成试算副本。':'已核对底图。先确认改图意图，再执行。');
  }
  function solverInputs(){
    return ctx.mode==='template'?{}:ctx.mode==='pulse'?{drive_mhz:$('de-drive').valueAsNumber,detuning_mhz:$('de-detune').valueAsNumber}:{grid:Number($('de-grid').value)};
  }
  function validInputs(){
    for(const field of dialog.querySelectorAll('input'))if(!field.closest('[hidden]')&&!field.reportValidity())return false;
    return true;
  }
  async function optimize(){
    if(!validInputs())return;
    const n=++seq;
    invalidate();
    const prompt=$('de-objective').value.trim();
    if(!prompt)return status('请输入目标和绝对容差。',true);
    lock(true);
    const pulse=ctx.mode==='pulse';
    status(pulse?'正在按脉宽范围初筛并用 QuTiP 复核候选…':'正在逐项生成 DXF 和 GDS，回读间隙并求解两档网格…');
    try{
      const body={...source(),fingerprint:ctx.fingerprint,prompt,use_model:$('de-engine').value==='model',
        lower:$('de-lower').valueAsNumber,upper:$('de-upper').valueAsNumber,...solverInputs()};
      if(!pulse)body.budget=Number($('de-budget').value);
      const data=await apiPost(endpoint+'/optimize',body);
      if(n!==seq)return;
      shortlist=data;
      $('de-study').innerHTML=studyPanel(data.study,true);
      $('de-right').scrollTop=0;
      const index=data.study.candidates.findIndex(r=>r.parameter===data.study.selected);
      if(index>=0)await trial(index);
      else{
        status('试算结束，未自动选用修改。可点“试绘”检查个别方案。');
        if(matchMedia('(max-width:780px)').matches)$('de-study').scrollIntoView({block:'start'});
      }
    }catch(e){if(n===seq)status(e.message.startsWith('[')?'请核对目标、范围及求解设置。':e.message,true);}
    finally{if(n===seq)lock(false);}
  }
  async function trial(index){
    if(!shortlist?.plans?.[index])return;
    $('de-study').innerHTML=studyPanel(shortlist.study,true);
    intent=shortlist.plans[index];
    const t=intent.intent;
    $('de-plan').innerHTML=`${t.changed?t.changed.map(row=>'<strong>'+esc(row.label)+'　'+esc(row.before)+' → '+esc(row.after)+'</strong>').join(''):
          '<strong>'+esc(t.label)+'　'+esc(t.before)+' → '+esc(t.target)+' '+esc(t.unit)+'</strong>'}${esc(t.fixed)}`;
    await run();
  }
  function sourcePanel() {
    const rec=ctx.record, sheet=rec?.sheet, t=ctx.timing;
    const rev=rec?' / '+rec.revision_id:'';
    let tags='';
    if(rec?.format==='dxf') tags=`${rec.structure.entity_count} 个图元 · ${rec.structure.layer_count} 层 · CAD 单位 ${esc(rec.structure.units)}`;
    if(t) tags+=`<div>断轴前刻度 ${esc(t.time_scale.ticks.map(k=>k.ns).join(' / '))} ns　·　XY ${esc(t.pulses.map(p=>p.width_ns+' ns').join(' + '))}　·　读出起点 ${esc(t.read_start_ns)} ns</div>`;
    if(sheet?.page===6&&sheet.notes?.some(s=>s.includes('π/2')))tags+='<p class="de-verdict de-warn">待核对　'+esc(sheet.notes.find(s=>s.includes('π/2')))+'</p>';
    if(ctx.mode==='layout') tags+=`<div>几何依据 ${esc(ctx.basis)}　·　当前间隙 ${ctx.value} µm　·　概念补绘</div>`;
    const showOriginal=rec && (['pdf','jpeg','png'].includes(rec.format)||rec.structure?.preview);
    const canMarkup=showOriginal||rec?.format==='dxf';
    const img=showOriginal?'<p id="de-original" class="de-muted">正在加载原图…</p>':
      canMarkup&&!ctx.image?'<p id="de-original"><button id="de-load" type="button">载入 DXF 预览并启用圈注</button></p>':'';
    const layers=rec?.format==='dxf'?`<details><summary>图层、图块与图元类型</summary>
        <p>图层　${esc(rec.structure.layers.join(' / '))}</p>
        <p>引用块　${esc(rec.structure.blocks.join(' / ')||'无')}</p>
        <p>${esc(Object.entries(rec.structure.entity_types).map(([k,n])=>k+' × '+n).join(' · '))}</p></details>`:'';
    if(ctx.mode==='pulse'&&rec?.format!=='dxf')tags+='<div class="de-target">修改对象为 '+esc(ctx.basis)+' 副本。'+esc(rec.filename)+' 仅作参考。</div>';
    const detail=rec?`<details><summary>查看文字与识别依据</summary>
      <p>${esc(rec.annotations.join(' · '))}</p><small>原件 SHA-256　${esc(rec.sha256)}</small>
      ${sheet?.summary?'<p>'+esc(sheet.summary)+'</p>':''}</details>`:'';
    $('de-origin').innerHTML=`<div class="de-line"><b>${esc(sheet?.title || rec?.title || 'SQ-01 芯片平面补绘')}</b>
        <div class="de-row"><span class="de-pill">${rec?.status==='candidate'?'候选原图':rec?'当前修订':'A01 参考底稿'}</span>
        ${canMarkup?'<button type="button" id="de-markup" '+(img?'disabled':'')+'>圈注原图</button>':''}</div></div>
      <div class="de-muted">${esc((rec?.number || 'SQ-01 / A01')+rev)}</div>
      <div class="de-params">${tags}</div>
      <div id="de-lab"></div>
      <div class="de-images">${img}${ctx.image?visual(ctx.image,ctx.basis+' · '+smallHash(ctx.dxf_sha256)):''}</div>
      ${semanticPanel(rec?.semantics,rec?.format==='pdf')}${layers}${detail}
      ${ctx.alerts.length?`<details ${ctx.mode==='read_only'?'open':''}><summary>来源与使用限制（${ctx.alerts.length}）</summary>${lists(ctx.alerts)}</details>`:''}`;
    lab.mount(ctx,$('de-lab'));
    if(showOriginal)loadOriginal(rec,$('de-original'));
    if($('de-load'))$('de-load').onclick=()=>{
      $('de-original').textContent='正在加载原图…';
      loadOriginal(rec,$('de-original'));
    };
    if(canMarkup)$('de-markup').onclick=()=>markups.open(ctx,originalURL||ctx.image,located);
  }
  async function recognize(){
    const n=++seq;
    ctx=null;
    invalidate();
    clearOriginal();
    $('de-origin').innerHTML='';
    $('de-request').hidden=true;
    lock(true);
    status('正在核对原件摘要、修订和 CAD 结构…');
    try{
      const data=await apiPost(endpoint+'/recognize',source());
      if(n!==seq)return;
      ctx=data;
      pageOptions(ctx.record?.page_count||1,ctx.record?.page||1);
      sourcePanel();
      $('de-right').scrollTop=0;
      if(ctx.mode==='read_only') {
        status(['dxf','dwg'].includes(ctx.record.format)?'可在图元编辑中核对可改范围。':'可识别并圈注原页，原件保持不变。');
        return;
      }
      const pulse=ctx.mode==='pulse';
      $('de-request').hidden=false;
      const template=ctx.mode==='template';
      const tabs=dialog.querySelector('.de-switch');
      if(tabs)tabs.hidden=template;
      $('de-action-label').textContent=template?'重绘与核验':'CAD 修改与仿真';
      $('de-run').textContent=template?'按方案重绘并核验':'按方案改图并仿真';
      $('de-number').value='';
      if(template){
        const spec=ctx.record.spec;
        const examples={
          chain:spec.nodes.length===8?'删除'+spec.nodes[0]:'在 '+spec.nodes[0]+' 后添加隔离器',
          plate:'孔径改成 '+(spec.parameters.hole_mm===3.2?3:3.2)+' mm',
          timing:'脉宽改成 '+(spec.parameters.pulse_ns===64?56:64)+' ns'
        };
        $('de-prompt').value=examples[spec.kind];
        $('de-limit').textContent='可修改图名、节点顺序或本图种的尺寸与时长。';
        $('de-solver').innerHTML='<small>采用登记的模板重绘，并回读检查改动。此次不计算器件性能。</small>';
        $('de-goal').replaceChildren();
        switchMode(false);
        return;
      }
      $('de-prompt').value=pulse?'把 XY 脉宽改成 '+(ctx.value===32?35:32)+' ns，比较激发概率':
          '把 R1 与 Q1 的间隙改成 '+(ctx.value===160?175:160)+' µm，核对互电容和频率';
      $('de-limit').textContent=pulse?'图示高斯包络 · 可改 '+ctx.limits.join(' 至 ')+' ns。固定读出起点。':'间隙可改 50 至 250 µm，整数且不重复基线 130 µm。';
      $('de-solver').innerHTML=pulse?
        `<div class="de-pair"><label>峰值驱动 · MHz<input type="number" id="de-drive" value="30" min="0.001" max="1000" step="any" required></label>
        <label>失谐 · MHz<input id="de-detune" type="number" value="0" min="-1000" max="1000" step="any" required></label></div>
        <small>按归一化高斯包络演化。驱动和失谐是试算假设，需另行标定。</small>`:
        `<label>静电场网格<select id="de-grid"><option value="512">512² 与 256²</option><option value="768">768² 与 384²</option></select></label>
        <small>εᵣ ${ctx.design?.epsilon_r??11.7} · 衬底 ${ctx.design?.substrate_um??430} µm · 结电流 ${ctx.design?.ic1_na??20} / ${ctx.design?.ic2_na??18} nA · 磁通 ${ctx.design?.flux_phi0??0.1} Φ₀<br>${ctx.design?'采用该项目当前设计参数。':'采用示例参数，仅用于对照试算。'}</small>`;
      $('de-number').value='';
      const choices=pulse?['末态激发概率 95% ± 0.1%','末态激发概率 99% ± 0.2%','P₁ 50% ± 0.5%']:
        ['互电容 46 fF ± 2 fF','工作频率 1.230 GHz ± 1 MHz','总岛电容 1805 fF ± 5 fF'];
      const unit=pulse?'ns':'µm', [min,max]=ctx.limits;
      $('de-goal').innerHTML=`<label>目标值与绝对容差<textarea id="de-objective" maxlength="200" rows="2">${esc(choices[0])}</textarea></label>
        <div class="de-examples">${choices.map((v,i)=>'<button type="button" data-de-example="'+i+'">'+(pulse?['95%','99%','50%'][i]:['互电容','工作频率','总岛电容'][i])+'</button>').join('')}</div>
        <div class="de-pair">${['lower','upper'].map((k,i)=>'<label>'+(pulse?'脉宽':'间隙')+(i?'上':'下')+'限 · '+unit+'<input id="de-'+k+'" type="number" required min="'+min+'" max="'+max+'" step="'+(pulse?'.001':'1')+'" value="'+(pulse?(i?max:min):(i?210:100))+'"></label>').join('')}</div>
        ${pulse?'':'<label>试算数量<select id="de-budget"><option value="2">2 个 · 只试边界</option><option value="4" selected>4 个 · 迭代搜索</option><option value="6">6 个 · 加密搜索</option></select></label>'}
        <small>${pulse?'改变 XY 脉宽，固定读出起点。容差内优先最小改动。':'只改 R1–Q1 间隙。逐版求电容矩阵与能谱，比较两档网格下的偏差。'}</small>`;
      for(const btn of dialog.querySelectorAll('[data-de-example]'))btn.onclick=()=>{
        $('de-objective').value=choices[Number(btn.dataset.deExample)];invalidate();
      };
      switchMode(enableGoals&&goalMode);
    } catch(e){if(n===seq)status(e.message,true);}
    finally{if(n===seq)lock(false);}
  }
  async function plan(){
    const n=++seq;
    invalidate();
    if(!$('de-prompt').value.trim())return status('请输入修改要求。',true);
    status('正在核对工程对象、参数和单位…');
    lock(true);
    try {
      const data=await apiPost(endpoint+'/plan',{...source(),fingerprint:ctx.fingerprint,
        prompt:$('de-prompt').value.trim(),use_model:$('de-engine').value==='model'});
      if(n!==seq)return;
      intent=data;
      const t=intent.intent;
      $('de-plan').innerHTML=`<div class="de-muted">${esc(t.model||'离线分类与单位核对')} · ${esc(ctx.object_id)}</div>
        ${t.changed?t.changed.map(row=>'<strong>'+esc(row.label)+'　'+esc(row.before)+' → '+esc(row.after)+'</strong>').join(''):
          '<strong>'+esc(t.label)+'　'+esc(t.before)+' → '+esc(t.target)+' '+esc(t.unit)+'</strong>'}
        <div>${esc(t.fixed)}</div><div>${esc(t.validation)}</div>`;
      $('de-run').hidden=false;
      status('方案已生成。执行将创建临时副本，不会修改原图。');
      $('de-run').scrollIntoView({block:'nearest'});
    } catch(e){if(n===seq)status(e.message,true);}
    finally{if(n===seq)lock(false);}
  }
  function timingDetail(readback){
    if(!readback?.before?.pulses||!readback.after?.pulses)return '';
    const segments=[readback.before,readback.after];
    const read=segments[0].read_start_ns;
    const pos=t=>66+345*t/read;
    const rows=segments.map(({pulses,read_start_ns},i)=>{
      const p=pulses[0],y=i?67:34, start=pos(p.start_ns), end=pos(p.end_ns);
      const space=Number((read_start_ns-p.end_ns).toFixed(8));
      return `<text x="9" y="${y+5}">${i?'改后':'原图'}</text>
        <rect x="66" y="${y-9}" width="345" height="18" fill="#edf2f8" rx="3"/>
        <rect x="${start}" y="${y-9}" width="${end-start}" height="18" fill="${i?'#017d80':'#7788a5'}" rx="2"/>
        <text x="426" y="${y+5}">XY ${p.width_ns} ns</text><text x="549" y="${y+5}">空档 ${space} ns</text>`;
    }).join('');
    return `<svg class="de-delta" viewBox="0 0 670 90" role="img" aria-label="回读 DXF，比较 XY 脉冲和读出前空档">
      <text x="8" y="13" class="de-chart-label">DXF 回读 · 起点 0 ns</text>
      <text x="411" y="13" text-anchor="middle" class="de-chart-label">读出 ${read} ns</text>
      ${rows}<path d="M411 18v64" stroke="#ae5706" stroke-dasharray="4 2" stroke-width="1.6"/></svg>`;
  }
  function curve(f) {
    const w=Math.max(f.before.pulse_ns,f.after.pulse_ns);
    const line=(p,color)=>`<polyline stroke="${color}" stroke-width="2.6" fill="none" points="${p.trace.map(([x,y])=>(38+474*x/w)+','+(145-124*y)).join(' ')}"/>`;
    return `<svg class="de-curve" viewBox="0 0 540 180" role="img" aria-label="两种脉宽内激发态概率随时间的变化">
      ${[0,.5,1].map(y=>`<path d="M38 ${145-y*124}h474" stroke="#dae4f0"/><text x="9" y="${150-y*124}">${y}</text>`).join('')}
      ${line(f.before,'#7d8ca7')}${line(f.after,'#017d80')}
      <text x="36" y="165">0</text><text x="230" y="165">脉冲内时间 / ns</text><text x="490" y="165">${w}</text>
      <text x="52" y="14" fill="#697890">原图 P₁</text><text x="130" y="14" fill="#017d80">改后 P₁</text></svg>`;
  }
  const matrix=m=>`<table class="de-matrix"><tbody>${m.map(row=>'<tr>'+row.map(x=>'<td>'+num(x)+'</td>').join('')+'</tr>').join('')}</tbody></table>`;
  function gapDetail(sections){
    if (!sections?.length) return '';
    return '<div class="de-gaps">'+sections.map((s,i)=>{
      const [a,b]=s.edge_y;
      const polygons=(key,color)=>s[key].map(points=>`<polygon fill="${color}" points="${esc(points.map(p=>p.join(',')).join(' '))}"/>`).join('');
      return `<figure><figcaption>${i?'改后':'原图'} GDS · R1–Q1 局部 · ${num(s.gap_um,0)} µm</figcaption>
        <svg role="img" aria-label="从 GDS 读取的金属轮廓" viewBox="0 0 ${s.width} ${s.height}">
          ${polygons('r1','#117a78')}${polygons('q1','#416ca4')}
          <g fill="white" font-size="72"><text x="266" y="${a-43}">R1</text><text x="560" y="${b+95}">Q1</text></g>
          <path d="M1080 ${a}h350M1080 ${b}h350M1380 ${a}V${b}" stroke="#ac510b" stroke-width="6" fill="none"/>
          <text x="1440" y="${(a+b)/2+24}" font-size="69" fill="#8e4100">${num(s.gap_um,0)} µm</text>
        </svg></figure>`;
    }).join('')+'</div>';
  }
  function adoptEntity(item){
    ++seq;
    invalidate();
    result=item;
    $('de-result').innerHTML=feedback(item.edit);
    $('de-files').innerHTML=item.files.map(k=>'<button type="button" data-de-file="'+k+'">'+({dxf:'下载 DXF',dwg:'DWG 复核副本',json:'复核报告'})[k]+'</button>').join('');
    $('de-right').scrollTop=0;
    lock(false);
    status(item.number+' · '+item.primary.toUpperCase()+' 将作为新候选，原件保持不变。');
    $('de-result').scrollIntoView({block:'nearest'});
  }
  function feedback(edit) {
    if(edit.feedback.kind==='entity')return '<div class="de-report"><b>图元回读 · '+esc(edit.number)+'</b>'+lab.receipt(edit.feedback.report)+
        '<small>'+(edit.revision_format==='dwg'?'DWG 候选附 DXF 交换件。':'本次只输出 DXF。')+'原件 '+smallHash(edit.before_sha256)+' · 候选 '+smallHash(edit.after_sha256)+'</small></div>';
    const f=edit.feedback,pulse=f.kind==='pulse', a=f.before,b=f.after,d=f.delta;
    const row=(key,v1,v2,diff)=>`<tr><th>${key}</th><td>${v1}</td><td>${v2}</td><td>${diff}</td></tr>`;
    if(f.kind==='template')return `<div class="de-report"><b>重绘核对 · ${esc(edit.number)}</b>
      <p class="de-verdict">已回读 DXF，${f.changes.length} 项改动待核验</p>
      <table><thead><tr><th>修改项</th><th>原图</th><th>改后</th></tr></thead>
      <tbody>${f.changes.map(v=>'<tr><th>'+esc(v.label)+'</th><td>'+esc(v.before)+'</td><td>'+esc(v.after)+'</td></tr>').join('')}</tbody></table>
      ${lists([...edit.checks,...f.warnings])}
      <small>原图 ${smallHash(edit.before_sha256)} · 改后 ${smallHash(edit.after_sha256)}</small></div>`;
    const rows=pulse?
      row('XY 脉宽 · ns',a.pulse_ns,b.pulse_ns,signed(d.pulse_ns))+
      row('结束时 P₁',num(a.p1,6),num(b.p1,6),signed(d.p1,6)):
      row('R1–Q1 间隙 · µm',a.gap_um,b.gap_um,signed(d.gap_um,0))+
      row('互电容 · fF',num(a.mutual_ff),num(b.mutual_ff),signed(d.mutual_ff))+
      row('总电容 · fF',num(a.capacitance_ff),num(b.capacitance_ff),signed(d.capacitance_ff))+
      row('f₀₁ · GHz',num(a.f01_ghz,6),num(b.f01_ghz,6),signed(d.f01_mhz)+' MHz')+
      row('非谐性 · MHz',num(a.anharmonicity_mhz),num(b.anharmonicity_mhz),signed(d.anharmonicity_mhz));
    return `<div class="de-report"><div class="de-line"><b>仿真反馈</b><span class="de-muted">${pulse?'QuTiP · 峰值 '+f.drive_mhz+' MHz · 失谐 '+f.detuning_mhz+' MHz':'KLayout · 静电场 · scqubits　'+f.grid+'²'}</span></div>
      <p class="de-verdict ${pulse||f.status==='consistent_trend'?'':'de-warn'}">${esc(f.summary)}</p>
      <table><thead><tr><th>指标</th><th>原图</th><th>改后</th><th>差值</th></tr></thead><tbody>${rows}</tbody></table>
      ${pulse?timingDetail(edit.readback)+curve(f):`<p class="de-muted">粗网格频移 ${signed(f.coarse_delta?.f01_mhz)} MHz　·　细网格频移 ${signed(d.f01_mhz)} MHz</p>
        ${gapDetail(edit.readback.sections)}${nativePanel(edit.readback.native)}
        <details><summary>两版 Maxwell 电容矩阵 · fF</summary><p>行列顺序　${esc(f.solver.terminal_order.join(' / '))}</p>原图${matrix(a.matrix_ff)}改后${matrix(b.matrix_ff)}</details>`}
      <details><summary>修改范围、回读和仿真假设</summary>${lists([...edit.changes,...edit.checks,...f.warnings])}
      <div class="de-muted">改前 DXF　${smallHash(edit.before_sha256)}　改后 DXF　${smallHash(edit.after_sha256)}　仿真　${smallHash(f.sha256)}</div></details>
      </div>`;
  }

  async function run(){
    if(!intent)return;
    if(!validInputs())return;
    const n=++seq;
    invalidate(false);
    lock(true);
    status(ctx.mode==='template'?'正在按参数重绘副本并回读图元…':'正在生成 CAD 副本、回读图元并求解两版模型…');
    try {
      const settings=solverInputs();
      const response=await apiPost(endpoint+'/execute',{project_id:state.project,plan_id:intent.plan_id,number:$('de-number').value,...settings});
      if(n!==seq)return;
      result=response;
      const x=result.edit;
      if(x.study)$('de-study').innerHTML=studyPanel(x.study,true,x.intent.target);
      const suffix=x.intent.mode==='template'?['','']:[' · '+x.intent.before+' '+x.intent.unit,' · '+x.intent.target+' '+x.intent.unit];
      $('de-result').innerHTML=feedback(x)+`<div class="de-images">${visual(ctx.image,'原图'+suffix[0])}
        ${visual(result.image,'改后'+suffix[1])}</div>
        <small>${esc(x.changes.join(' · '))}</small><hr>`;
      $('de-files').innerHTML=result.files.map(ext=>`<button type="button" data-de-file="${ext}">${{dxf:'下载 DXF',zip:'GDS 图包',json:'复核报告'}[ext]}</button>`).join('');
      if(x.readback.native)$('de-files').insertAdjacentHTML('beforeend','<button type="button" data-de-file="native">KLayout 复核包</button>');
      $('de-right').scrollTop=0;
      status(result.number+' · 仅生成副本，等待人工核验。');
      if(matchMedia('(max-width:780px)').matches)$('de-result').scrollIntoView({block:'start'});
    } catch(e){if(n===seq)status(e.message.startsWith('[')?'请核对网格与仿真输入。':e.message,true);}
    finally{if(n===seq)lock(false);}
  }
  async function download(ext){
    const item=result;
    if(!item)return;
    try{
      const response=await fetchResponse(ext==='native'?endpoint+'/'+item.preview_id+'/native':'/drawing-drafts/'+item.preview_id+'/files/'+ext);
      const blob=await response.blob();
      if(item!==result)return;
      const a=document.createElement('a');
      a.href=URL.createObjectURL(blob);
      a.download=ext==='native'?'KLayout-'+item.sha256.slice(0,12)+'.zip':'QA-EDIT-'+item.sha256.slice(0,12)+'.'+ext;
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }catch(e){if(item===result)status(e.message,true);}
  }
  async function save(){
    if(!result||saving)return;
    const n=++seq;
    saving=true;lock(true);
    status('正在重新核对源修订和摘要…');
    try {
      const item=await apiPost('/drawing-drafts/save',{project_id:state.project,object_id:result.object_id,preview_id:result.preview_id});
      if(n!==seq)return;
      reset();
      await saved(item.id);
    } catch(e){
      if(n===seq){saving=false;lock(false);status(e.message,true);}
      else toast('请刷新图纸台账核对保存结果。',true);
    }
  }
  async function open(revisionId,requestedPage,route=''){
    const n=++seq;
    ctx=intent=result=shortlist=null;saving=false;
    goalMode=route==='goal'||route==='design';
    dialog.innerHTML=`<header class="de-line"><div><b>识图改图与仿真</b><span id="de-copy" class="de-muted"></span></div>
      <button id="de-close" aria-label="关闭改图">×</button></header>
      <div id="de-body"><p class="de-wait">正在核对当前项目的图纸…</p></div>`;
    $('de-close').onclick=()=>reset();
    if(!dialog.open)dialog.showModal();
    try {
      const info=await api('/drawing-drafts/capabilities');
      if(n!==seq)return;
      caps=info;
      enableGoals=!!caps.drawing_edits;
      $('de-copy').textContent=caps.preview_copy?'预览数据库 · 不同步到正式服务':'保留原件 · 派生候选';
      const items=state.drawings.flatMap(d=>(d.edit_sources||[]).map(s=>({
        ...d,preview_revision_id:s.revision_id,preview_filename:s.filename,
        preview_status:s.status,dwg_preview:s.dwg_preview
      })));
      if(revisionId&&!items.some(d=>d.preview_revision_id===revisionId)){
        $('de-body').innerHTML='<p class="de-wait">原图修订已不可用，请刷新图纸台账重新选择。</p>';
        return;
      }
      const pdf=items.find(d=>d.number==='SQ01-MEAS-PDF');
      const preferred=items.find(d=>d.number==='SQ01-RABI-TIMING');
      const start=items.find(d=>d.preview_revision_id===revisionId)||pdf||preferred||items[0];
      const opts=items.map(d=>`<option value="${esc(d.preview_revision_id)}">${esc(d.title+' · '+(d.preview_status==='candidate'?'候选':'当前')+' · '+d.preview_filename)}</option>`).join('');
      const base=state.project==='PRJ-SQ01'?'<option value="">A01 芯片版图 · 补绘底稿</option>':'';
      if(!opts&&!base){$('de-body').innerHTML='<p class="de-wait">请先登记 PDF、PNG、JPEG、DWG 或 DXF，或从单比特项目保存候选版图。</p>';return;}
      $('de-body').innerHTML=`<main class="de-layout">
       <fieldset id="de-controls">
        <h3><span>1</span>选择工程图纸</h3>
        <label>图纸修订<select id="de-src">${opts+base}</select></label>
        <div class="de-row"><label id="de-paging">原图页码<select id="de-page"></select></label>
          ${pdf?'<button type="button" data-de-page="4">Rabi 时序</button> <button type="button" data-de-page="11">读出耦合</button>':''}</div>
        <section id="de-request" hidden>
          <div class="de-line"><h3><span>2</span>修改意图</h3>
            <select aria-label="识别引擎" id="de-engine"><option value="offline">离线识别</option>
              <option value="model" ${caps.model_available?'':'disabled'}>本机大模型${caps.model_available?' · '+esc(caps.model_name):' · 未配置'}</option></select></div>
          ${enableGoals?'<div class="de-switch"><button type="button" data-de-mode="direct">按参数改图</button><button type="button" data-de-mode="goal">按目标反推</button></div>':''}
          <div id="de-goal" hidden></div>
          <div id="de-direct"><textarea id="de-prompt" maxlength="500" rows="2" aria-label="改图指令"></textarea>
          <small id="de-limit"></small>
          <button id="de-parse" type="button">解析修改意图</button></div>
          <div id="de-plan"></div>
          <h3><span>3</span><b id="de-action-label">CAD 修改与仿真</b></h3>
          <div id="de-solver"></div>
          <label>派生图号<input type="text" id="de-number" maxlength="24" placeholder="留空自动生成"></label>
          <button id="de-optimize" type="button" class="primary" hidden>搜索目标并试绘</button>
          <button id="de-run" type="button" class="primary" hidden>按方案改图并仿真</button>
        </section>
       </fieldset>
       <section id="de-right"><div id="de-study"></div><div id="de-result"></div><div id="de-origin"></div></section>
      </main>
      <footer><div role="status" id="de-status"></div><div class="de-row"><div id="de-files"></div><button type="button" id="de-save" class="primary" disabled>保存派生候选</button></div></footer>`;
      $('de-src').value=(route==='layout'||(!pdf&&['design','readout'].includes(route)))&&base?'':start?.preview_revision_id||'';
      const p=route==='layout'?1:Number(requestedPage)||(start===pdf&&pdf?((route==='readout'||route==='design')?11:4):1);
      pageOptions(p,p);
      $('de-src').onchange=picked;
      $('de-page').onchange=recognize;
      for(const btn of dialog.querySelectorAll('[data-de-page]'))btn.onclick=()=>{
        $('de-src').value=pdf.preview_revision_id;
        pageOptions(11,Number(btn.dataset.dePage));
        recognize();
      };
      $('de-prompt').oninput=()=>invalidate();
      $('de-engine').onchange=()=>{invalidate();if($('de-engine').value==='model')status('仅把文字指令和当前可改参数传给已配置的本机模型。');};
      $('de-solver').oninput=()=>invalidate(goalMode);
      $('de-number').oninput=()=>invalidate(false);
      for(const b of dialog.querySelectorAll('[data-de-mode]'))b.onclick=()=>{
        goalMode=b.dataset.deMode==='goal';switchMode(goalMode);
      };
      $('de-optimize').onclick=optimize;
      $('de-goal').oninput=()=>invalidate();
      $('de-parse').onclick=plan;
      $('de-run').onclick=run;
      $('de-save').onclick=save;
      await recognize();
    } catch(e){if(n===seq)$('de-body').innerHTML='<p class="de-wait">'+esc(e.message)+'</p>';}
  }
  dialog.addEventListener('click',e=>{
    const locator=e.target.closest('[data-de-locate]');
    if(locator)return locate(Number(locator.dataset.deLocate));
    const option=e.target.closest('[data-de-trial]');
    if(option&&!option.disabled)trial(Number(option.dataset.deTrial));
    const file=e.target.closest('[data-de-file]');
    if(file)download(file.dataset.deFile);
    const img=e.target.closest('.de-magnify');
    if(img){
      const group=img.closest('.de-images');
      const expand=!img.classList.contains('de-zoom');
      if(group.querySelector('.de-mark')){
        group.querySelector('.de-mark').remove();
        located=null;
        $('de-markup').textContent='圈注原图';
      }
      for(const item of group.querySelectorAll('.de-magnify'))item.classList.remove('de-zoom');
      group.classList.toggle('de-wide',expand);
      img.classList.toggle('de-zoom',expand);
      img.scrollIntoView({block:'nearest'});
    }
  });
  async function historyPanel(revision,host){
    try {
      const data=await api('/drawing-drafts/revisions/'+encodeURIComponent(revision)+'?project_id='+encodeURIComponent(state.project));
      if(!host.isConnected||!data.edit)return;
      const edit=data.edit;
      host.innerHTML=`<div class="de-line"><strong>派生自 ${esc(edit.basis)}</strong>
        <button data-sheet-sha="${esc(data.report_sha256)}" data-sheet-file="QA-EDIT-${smallHash(data.sha256)}.json">下载复核报告</button></div>
        <p class="de-muted">${esc(edit.inputs.map(x=>x.filename+(x.filename.toLowerCase().endsWith('.pdf')?' 第 '+x.page+' 页':'')+' / '+x.revision_id).join(' → '))}</p>
        ${studyPanel(edit.study,false,edit.intent.target)}${feedback(edit)}
        ${data.exchange_sha256?'<button type="button" data-sheet-sha="'+esc(data.exchange_sha256)+'" data-sheet-file="QA-EXCHANGE-'+smallHash(data.exchange_sha256)+'.dxf">下载 DXF 交换件</button>':''}
        ${edit.readback.native&&data.package_sha256?'<button type="button" data-sheet-sha="'+esc(data.package_sha256)+'" data-sheet-file="QA-CAD-'+smallHash(data.sha256)+'.zip">下载 GDS 和 KLayout 复核包</button>':''}
        ${semanticPanel(edit.semantics)}`;
    } catch { if(host.isConnected)host.textContent='未能读取改图依据，请检查服务版本和项目权限。'; }
  }
  return {open,reset,historyPanel,route};
};
