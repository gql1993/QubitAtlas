(() => {
  'use strict';

  const main = document.getElementById('app-main');
  const toastNode = document.getElementById('toast');
  const statusNode = document.getElementById('server-status');
  const sectionNode = document.getElementById('topbar-section');
  const API = '/api';
  const VIEWS = {structure:'整机结构',interfaces:'接口合同',drawings:'图纸中心',simulation:'仿真工作台',measurements:'样品与测次',integrations:'工具与出图'};
  const KINDS = [
    ['chip_layout','芯片版图'],['junction_process','结工艺图'],
    ['test_timing','测试时序图'],['measurement_diagram','测量框图'],
    ['package','封装与互联'],['control','测控链路'],
    ['facility','设施工程图'],['other','其他图纸']
  ];
  const KIND_NAME = Object.fromEntries(KINDS);
  const STATE_NAME = {
    draft:'草稿',source_unverified:'源文件待核验',candidate_review:'候选版待核验',
    candidate_unverified:'候选版待核验',awaiting_delivery:'等待工具回传',rejected:'已退回',
    reviewed:'已审核',released:'已发布',completed:'已完成',
    failed:'失败',queued:'排队中',running:'运行中'
  };
  const state = {
    view:Object.keys(VIEWS).includes(location.hash.slice(1))?location.hash.slice(1):'structure',
    structure:null,selectedNode:'qc',structureTab:'children',
    interfaces:null,
    drawings:[],selectedDrawing:null,drawingDetail:null,drawingMode:'view',
    drawingSearch:'',drawingKind:'all',
    simKind:'transmon',simItems:[],simResult:null,
    samples:[],measurements:[],selectedSample:null,
    loading:true,error:'',health:false
  };

  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  })[ch]);
  const dateText = value => value ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '—';
  const kindText = code => KIND_NAME[code] || code || '未分类';
  const stateText = code => STATE_NAME[code] || code || '待确定';
  const badge = (label, tone='gray') => `<span class="badge ${tone}">${esc(label)}</span>`;
  const iconFor = level => ['L0','L1','L2','L3','L4','L5'][level] || 'L?';
  const dataUrl = sha => `${API}/artifacts/${encodeURIComponent(sha)}/download`;
  let toastTimer;

  function toast(message, isError=false) {
    toastNode.textContent = message;
    toastNode.classList.toggle('error',isError);
    toastNode.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastNode.classList.remove('show'), 4600);
  }
  function errorMessage(data, fallback) {
    const detail = data?.detail;
    if(typeof detail === 'string') return detail;
    if(Array.isArray(detail)) return detail.map(x=>x.msg||'输入错误').join('；');
    return data?.message || fallback;
  }
  async function api(path, options={}) {
    const response = await fetch(API + path, options);
    if(!response.ok) {
      let data;
      try { data=await response.json(); } catch { data=null; }
      throw new Error(errorMessage(data,`请求失败（HTTP ${response.status}）`));
    }
    if(response.status===204) return null;
    return response.json();
  }
  function jsonOptions(body) {
    return {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
  }
  function pageHead(eyebrow,title,desc,actions='') {
    return `<div class="page-head"><div><span class="page-eyebrow">${eyebrow}</span><h1>${title}</h1><p>${desc}</p></div><div class="page-actions">${actions}</div></div>`;
  }
  function metric(label,value,detail) {
    return `<section class="metric"><small>${label}</small><strong>${value}</strong><span>${detail}</span></section>`;
  }
  function empty(message) { return `<div class="empty">${message}</div>`; }

  async function checkHealth() {
    try {
      await api('/health');
      state.health=true;statusNode.textContent='本地服务可用';
      statusNode.classList.remove('offline');
    } catch {
      state.health=false;statusNode.textContent='服务未连接';
      statusNode.classList.add('offline');
    }
  }
  async function loadView(view) {
    state.view=view;state.loading=true;state.error='';
    location.hash=view;
    render();
    try {
      if(view==='structure') await loadStructure();
      if(view==='interfaces') await loadInterfaces();
      if(view==='drawings') await loadDrawings();
      if(view==='simulation') await loadSimulations();
      if(view==='measurements') await loadMeasurements();
      if(view==='integrations') await checkHealth();
    } catch(err) {
      state.error=err.message || String(err);
    } finally {
      state.loading=false;render();
    }
  }
  async function loadStructure() {
    state.structure=await api('/structure');
    if(!state.structure.nodes?.some(n=>n.id===state.selectedNode))
      state.selectedNode=state.structure.nodes?.[0]?.id || null;
  }
  async function loadInterfaces() {
    const [contracts,structure]=await Promise.all([
      api('/interfaces'),state.structure?Promise.resolve(state.structure):api('/structure')
    ]);
    state.interfaces=contracts;state.structure=structure;
  }
  async function loadDrawings() {
    const [drawingData,structureData]=await Promise.all([
      api('/drawings'),
      state.structure?Promise.resolve(state.structure):api('/structure').catch(()=>null)
    ]);
    state.drawings=drawingData.items || [];
    if(structureData) state.structure=structureData;
    if(!state.drawings.some(d=>d.id===state.selectedDrawing))
      state.selectedDrawing=state.drawings[0]?.id || null;
    state.drawingDetail=state.selectedDrawing
      ? await api(`/drawings/${encodeURIComponent(state.selectedDrawing)}`) : null;
  }
  async function openDrawing(id,mode='view') {
    state.selectedDrawing=id;state.drawingMode=mode;
    state.drawingDetail=await api(`/drawings/${encodeURIComponent(id)}`);
    render();
  }
  async function loadSimulations() {
    const data=await api('/simulations');
    state.simItems=data.items || [];
    if(state.simResult) {
      const updated=state.simItems.find(x=>x.id===state.simResult.id);
      if(updated) state.simResult=updated;
    }
  }
  async function loadMeasurements() {
    const [samples,measurements,structure]=await Promise.all([
      api('/samples'),api('/measurements'),state.structure?Promise.resolve(state.structure):api('/structure')
    ]);
    state.samples=samples.items||[];state.measurements=measurements.items||[];state.structure=structure;
    if(!state.samples.some(x=>x.id===state.selectedSample)) state.selectedSample=state.samples[0]?.id||null;
  }
  function render() {
    document.querySelectorAll('[data-view]').forEach(button=>{
      const active=button.dataset.view===state.view;
      button.classList.toggle('active',active);
      if(active) button.setAttribute('aria-current','page');
      else button.removeAttribute('aria-current');
    });
    sectionNode.textContent=VIEWS[state.view];
    if(state.loading) {
      main.innerHTML='<div class="loading"><span class="spinner"></span>正在读取工程数据…</div>';
      return;
    }
    if(state.error) {
      main.innerHTML=pageHead('连接状态','暂时无法读取数据','请检查本地服务，或稍后重试。')+
        `<section class="panel"><div class="notice danger">${esc(state.error)}</div><button type="button" class="btn primary" data-retry>重试</button></section>`;
      return;
    }
    if(state.view==='structure') main.innerHTML=renderStructure();
    if(state.view==='interfaces') main.innerHTML=renderInterfaces();
    if(state.view==='drawings') main.innerHTML=renderDrawings();
    if(state.view==='simulation') main.innerHTML=renderSimulation();
    if(state.view==='measurements') main.innerHTML=renderMeasurements();
    if(state.view==='integrations') main.innerHTML=renderIntegrations();
  }

  function renderStructure() {
    const graph=state.structure || {nodes:[],connections:[],deliveries:[]};
    const nodes=graph.nodes||[];
    const byId=Object.fromEntries(nodes.map(n=>[n.id,n]));
    const selected=byId[state.selectedNode] || nodes[0];
    const roots=nodes.filter(n=>!n.parent_id||!byId[n.parent_id]);
    function tree(id) {
      const node=byId[id];
      if(!node) return '';
      return `<button type="button" class="tree-row ${selected?.id===id?'selected':''}" data-node="${esc(id)}" style="padding-left:${8+node.level*13}px" title="${esc(node.name)}"><span class="tree-caret">${nodes.some(n=>n.parent_id===id)?'⌄':'·'}</span><span class="tree-level">${iconFor(node.level)}</span><span>${esc(node.name)}</span></button>`+
        nodes.filter(n=>n.parent_id===id).map(n=>tree(n.id)).join('');
    }
    const treeHtml=roots.map(n=>tree(n.id)).join('') || empty('暂无对象结构。');
    if(!selected)
      return pageHead('系统工程','整机结构','六级对象、接口连接和模型交付分别管理。')+empty('尚未登记任何工程对象。');
    const children=nodes.filter(n=>n.parent_id===selected.id);
    const path=[];let current=selected;
    while(current){path.unshift(current.name);current=byId[current.parent_id];}
    const connections=(graph.connections||[]).filter(c=>c.from_object_id===selected.id||c.to_object_id===selected.id);
    const deliveries=(graph.deliveries||[]).filter(d=>d.from_object_id===selected.id||d.to_object_id===selected.id);
    let content='';
    if(state.structureTab==='children') {
      content=children.length
        ? `<div class="child-grid">${children.map(n=>`<button type="button" class="child-card" data-node="${esc(n.id)}"><strong>${esc(n.name)}</strong><small>${iconFor(n.level)} · ${esc(n.kind)} · ${esc(n.status)}</small></button>`).join('')}</div>`
        : empty('这是当前分解路径的末级对象。');
    } else if(state.structureTab==='connections') {
      content=connections.length
        ? `<div class="relation-list">${connections.map(c=>`<article class="relation-item"><strong>${esc(byId[c.from_object_id]?.name||c.from_object_id)} · ${esc(c.from_port)} → ${esc(byId[c.to_object_id]?.name||c.to_object_id)} · ${esc(c.to_port)}</strong><p>介质：${esc(c.medium||'待定义')}；${esc(c.status||'待核验')}</p><small>连接 ID：${esc(c.id)}</small></article>`).join('')}</div>`
        : empty('当前对象没有直接端口连接。连接独立于包含树管理。');
    } else {
      content=deliveries.length
        ? `<div class="relation-list">${deliveries.map(d=>`<article class="relation-item"><strong>${esc(byId[d.from_object_id]?.name||d.from_object_id)} → ${esc(byId[d.to_object_id]?.name||d.to_object_id)}</strong><p>交付输出：${esc(d.output)}<br>接收输入：${esc(d.input)}<br>适用条件：${esc(d.condition||'待定义')}</p><small>${esc(d.status||'待验证')} · ${esc(d.id)}</small></article>`).join('')}</div>`
        : empty('当前对象没有直接模型交付。上层只消费经审核的等效输出。');
    }
    if(state.structureTab==='children'&&selected.level<5) content+=`<details class="node-create"><summary>＋ 新增下一级${esc(['整机','分系统','模块','器件','组件','元件'][selected.level+1])}</summary><form id="create-object" data-parent-id="${esc(selected.id)}"><div class="form-grid"><div class="field"><label>对象 ID *</label><input name="id" required pattern="[A-Za-z][A-Za-z0-9_-]+" maxlength="80" placeholder="例如 filter_xy_01"></div><div class="field"><label>名称 *</label><input name="name" required maxlength="200" placeholder="工程对象名称"></div><div class="field wide"><label>说明</label><textarea name="summary" maxlength="2000"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">登记对象草稿</button></div></form></details>`;
    return pageHead('系统工程','整机结构分解','整机 → 分系统 → 模块 → 器件 → 组件 → 元件。结构归属、跨分支连接与模型交付分别记录。')+
      `<div class="grid metrics">${metric('工程对象',nodes.length,'已登记的整机结构节点')}${metric('端口连接',(graph.connections||[]).length,'跨对象连接合同')}${metric('模型交付',(graph.deliveries||[]).length,'下层到上层的输入/输出')}</div><div class="structure-layout"><aside class="panel tree-panel"><div class="tree-title">对象分解树</div><div class="tree-list">${treeHtml}</div></aside><div class="structure-main"><section class="panel"><div class="object-path">${esc(path.join(' / '))}</div><div class="object-title"><div><h2>${esc(selected.name)}</h2><p>${esc(selected.summary||'')}</p></div>${badge(selected.status||'待定义',selected.status?.includes('待')?'orange':'blue')}</div><div class="object-meta"><span class="badge gray">${iconFor(selected.level)} · ${esc(selected.kind)}</span><span class="badge gray">ID ${esc(selected.id)}</span></div><nav class="subnav" aria-label="对象关系"><button type="button" data-structure-tab="children" class="${state.structureTab==='children'?'active':''}">下一级组成</button><button type="button" data-structure-tab="connections" class="${state.structureTab==='connections'?'active':''}">端口连接</button><button type="button" data-structure-tab="deliveries" class="${state.structureTab==='deliveries'?'active':''}">模型交付</button></nav>${content}</section><div class="notice">包含树只回答“属于谁”。端口连接和模型交付都有独立的方向、条件与版本合同。</div></div></div>`;
  }

  function drawingSummary(d) {
    const changeButton=d.candidate_revision?'':`<button type="button" class="link-btn" data-change-drawing="${esc(d.id)}">更改</button>`;
    return `<tr><td class="nowrap"><button type="button" class="link-btn" data-open-drawing="${esc(d.id)}">${esc(d.number||d.id)}</button></td><td><strong>${esc(d.title)}</strong><small>对象 ${esc(d.object_id)}</small></td><td>${esc(kindText(d.kind))}</td><td>${badge(stateText(d.status),d.status?.includes('candidate')?'orange':'gray')}</td><td>${esc(d.tool_route||'待配置')}</td><td class="table-actions"><button type="button" class="link-btn" data-open-drawing="${esc(d.id)}">查看</button>${changeButton}</td></tr>`;
  }
  function renderInterfaces() {
    const data=state.interfaces||{ports:[],revisions:[],connections:[]};
    const nodes=state.structure?.nodes||[];
    const byRev=Object.fromEntries(data.revisions.map(x=>[x.id,x]));
    const byPort=Object.fromEntries(data.ports.map(x=>[x.id,x]));
    const reviewsByRevision=Object.fromEntries((data.reviews||[]).map(x=>[x.revision_id,x]));
    const current=data.ports.map(p=>byRev[p.current_revision_id]).filter(Boolean);
    const candidates=data.ports.map(p=>byRev[p.candidate_revision_id]).filter(Boolean);
    const returned=data.ports.filter(p=>!p.current_revision_id&&!p.candidate_revision_id).map(p=>data.revisions.filter(r=>r.port_id===p.id).at(-1)).filter(Boolean);
    const optionNodes=nodes.map(n=>`<option value="${esc(n.id)}">${esc(n.name)} · ${esc(n.id)}</option>`).join('');
    const portFields=(rev=null)=>`<div class="form-grid"><div class="field"><label>方向 *</label><select name="direction" required><option value="output" ${rev?.direction==='output'?'selected':''}>输出</option><option value="input" ${rev?.direction==='input'?'selected':''}>输入</option><option value="bidirectional" ${rev?.direction==='bidirectional'?'selected':''}>双向</option></select></div><div class="field"><label>介质 / 信号类型 *</label><input name="medium" required maxlength="80" value="${esc(rev?.medium||'microwave')}"></div><div class="field"><label>物理量 *</label><input name="quantity" required maxlength="80" value="${esc(rev?.quantity||'voltage')}"></div><div class="field"><label>单位 *</label><input name="unit" required maxlength="40" value="${esc(rev?.unit||'V')}"></div><div class="field wide"><label>参考面 *</label><input name="reference_plane" required maxlength="200" value="${esc(rev?.reference_plane||'')}"></div><div class="field"><label>最低温度 K</label><input name="temperature_min_k" type="number" min="0" step="any" value="${esc(rev?.temperature_min_k??'')}"></div><div class="field"><label>最高温度 K</label><input name="temperature_max_k" type="number" min="0" step="any" value="${esc(rev?.temperature_max_k??'')}"></div><div class="field wide"><label>说明</label><textarea name="notes" maxlength="2000">${esc(rev?.notes||'')}</textarea></div></div>`;
    const portForm=`<section class="panel"><h2>登记新端口</h2><form id="create-port"><div class="form-grid"><div class="field"><label>稳定端口 ID *</label><input name="id" required maxlength="120" placeholder="例如 CHIP.XY_IN"></div><div class="field"><label>所属对象 *</label><select name="object_id">${optionNodes}</select></div></div>${portFields()}<div class="form-actions"><button type="submit" class="btn primary">保存候选合同</button></div></form></section>`;
    const candidatesHtml=candidates.length?`<div class="revision-list">${candidates.map(r=>`<article class="revision-card"><header><strong>${esc(r.port_id)} · 候选合同</strong>${badge('待核验','orange')}</header><small>${esc(r.direction)} · ${esc(r.medium)} · ${esc(r.quantity)} [${esc(r.unit)}] · ${esc(r.reference_plane)}</small><form class="review-port" data-port-id="${esc(r.port_id)}" data-revision-id="${esc(r.id)}"><div class="form-grid"><div class="field"><label>核验记录人 *</label><input name="reviewer" required maxlength="120"></div><div class="field"><label>说明</label><input name="note" maxlength="2000"></div></div><div class="form-actions"><button type="submit" class="btn primary" name="decision" value="accept">登记核验通过</button><button type="submit" class="btn" name="decision" value="reject">退回</button></div></form></article>`).join('')}</div>`:empty('暂无待核验的端口合同。');
    const currentHtml=current.length?`<div class="revision-list">${current.map(r=>`<article class="revision-card"><header><strong>${esc(r.port_id)}</strong>${badge('当前已核验','green')}</header><small>${esc(byPort[r.port_id]?.object_id)} · ${esc(r.direction)} · ${esc(r.medium)} · ${esc(r.quantity)} [${esc(r.unit)}]</small><small>参考面：${esc(r.reference_plane)} · 精确修订 ${esc(r.id)}</small><small>核验记录：${esc(reviewsByRevision[r.id]?.reviewer||'未登记')} · ${dateText(reviewsByRevision[r.id]?.created_at)}</small><details class="node-create"><summary>创建下一候选修订</summary><form class="revise-port" data-port-id="${esc(r.port_id)}">${portFields(r)}<div class="form-actions"><button type="submit" class="btn primary">保存候选修订</button></div></form></details></article>`).join('')}</div>`:empty('暂无已核验端口。');
    const returnedHtml=returned.length?`<section class="panel"><h2>已退回的端口</h2><div class="revision-list">${returned.map(r=>`<article class="revision-card"><header><strong>${esc(r.port_id)}</strong>${badge('已退回','orange')}</header><small>上一修订 ${esc(r.id)}，保留原记录。</small><details class="node-create"><summary>重新提交候选合同</summary><form class="revise-port" data-port-id="${esc(r.port_id)}">${portFields(r)}<div class="form-actions"><button type="submit" class="btn primary">保存新候选修订</button></div></form></details></article>`).join('')}</div></section>`:'';
    const portOptions=current.map(r=>`<option value="${esc(r.id)}">${esc(r.port_id)} · ${esc(r.direction)} · ${esc(r.unit)}</option>`).join('');
    const connectionForm=`<section class="panel"><h2>建立跨对象连接</h2><div class="notice">连接固定引用两端已核验的精确端口修订。任一端口修订更新后，旧连接标为版本过期，需重新核对。</div><form id="create-interface-connection"><div class="form-grid"><div class="field"><label>连接 ID *</label><input name="id" required maxlength="80" placeholder="例如 XY-04"></div><div class="field"><label>输出端口修订 *</label><select name="from_port_revision_id" required>${portOptions}</select></div><div class="field"><label>输入端口修订 *</label><select name="to_port_revision_id" required>${portOptions}</select></div><div class="field wide"><label>说明</label><textarea name="note" maxlength="2000"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">登记连接</button></div></form></section>`;
    const connections=data.connections.length?`<div class="revision-list">${data.connections.map(c=>`<article class="revision-card"><header><strong>${esc(c.id)}</strong>${badge(c.stale?'端口版本已过期':'待工程核验',c.stale?'orange':'gray')}</header><small>${esc(byRev[c.from_port_revision_id]?.port_id)} → ${esc(byRev[c.to_port_revision_id]?.port_id)}</small><small>源修订 ${esc(c.from_port_revision_id)} · 目标修订 ${esc(c.to_port_revision_id)}</small></article>`).join('')}</div>`:empty('暂无新版端口合同连接；整机结构页仍展示原始参考连接。');
    const transferForm=`<section class="panel"><h2>登记模块内部传递</h2><form id="create-internal-transfer"><div class="form-grid"><div class="field"><label>传递 ID *</label><input name="id" required maxlength="80" placeholder="例如 CIN-ATTEN-01"></div><div class="field"><label>输入端口修订 *</label><select name="from_port_revision_id" required>${portOptions}</select></div><div class="field"><label>输出端口修订 *</label><select name="to_port_revision_id" required>${portOptions}</select></div><div class="field"><label>模型类型 *</label><select name="model_kind"><option value="attenuation_db">衰减 dB</option><option value="gain_db">增益 dB</option><option value="delay_ns">延迟 ns</option><option value="mapping">映射说明</option></select></div><div class="field"><label>数值</label><input name="value" type="number" step="any"></div><div class="field"><label>不确定度</label><input name="uncertainty" type="number" min="0" step="any"></div><div class="field wide"><label>说明</label><textarea name="note" maxlength="2000"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">登记内部传递</button></div></form></section>`;
    const transfers=(data.transfers||[]).length?`<div class="revision-list">${data.transfers.map(x=>`<article class="revision-card"><header><strong>${esc(x.id)}</strong>${badge(x.stale?'端口版本已过期':'待工程核验',x.stale?'orange':'gray')}</header><small>${esc(byRev[x.from_port_revision_id]?.port_id)} → ${esc(byRev[x.to_port_revision_id]?.port_id)}</small><small>${esc(x.model_kind)}：${x.value===null?'按说明映射':esc(x.value)}${x.uncertainty===null?'':' ± '+esc(x.uncertainty)}</small></article>`).join('')}</div>`:empty('暂无模块内部传递合同。');
    return pageHead('系统工程','接口合同','端口合同独立于包含树；连接锁定精确修订，并在端口更新后提示版本过期。')+
      `<div class="grid metrics interface-metrics">${metric('端口',data.ports.length,'稳定端口 ID')}${metric('待核验',candidates.length,'候选合同')}${metric('新版连接',data.connections.length,'精确端口修订')}${metric('内部传递',(data.transfers||[]).length,'模块输入到输出')}</div><div class="two-col"><div>${portForm}<section class="panel"><h2>待核验合同</h2><div class="notice warn">核验记录人由操作者填写；正式签发需接入身份认证。</div>${candidatesHtml}</section>${returnedHtml}</div><div><section class="panel"><h2>当前端口合同</h2>${currentHtml}</section>${connectionForm}<section class="panel"><h2>连接记录</h2>${connections}</section>${transferForm}<section class="panel"><h2>内部传递记录</h2>${transfers}</section></div></div>`;
  }
  function renderDrawings() {
    const list=state.drawings||[];
    const filtered=list.filter(d=>(state.drawingKind==='all'||d.kind===state.drawingKind)&&
      (`${d.number||''} ${d.title||''} ${d.object_id||''}`).toLowerCase().includes(state.drawingSearch.toLowerCase()));
    const candidateCount=list.filter(d=>!!d.candidate_revision).length;
    const selected=list.find(d=>d.id===state.selectedDrawing);
    let body=pageHead('工程图纸','图纸中心','持续新增图纸、登记原生文件和变更单；芯片版图修改在专用工具中完成，修订回传后才进入核验。',`<button type="button" class="btn primary" data-new-drawing>＋ 新增图纸</button>`)+
      `<div class="grid metrics">${metric('图纸总数',list.length,'来自平台数据库')}${metric('候选修订',candidateCount,'原版本保持不变，候选版待核验')}${metric('外部工具边界','按类型路由','版图、CAD、测控图纸分别处理')}</div>`;
    if(state.drawingMode==='create') body+=renderCreateDrawing();
    body+=`<section class="panel"><div class="panel-head"><h2>图纸台账</h2><button type="button" class="link-btn" data-refresh-drawings>刷新</button></div><div class="toolbar"><input id="drawing-search" type="search" placeholder="搜索图号、图名或工程对象" value="${esc(state.drawingSearch)}" aria-label="搜索图纸"><select id="drawing-kind" aria-label="按图纸类型筛选"><option value="all">全部类型</option>${KINDS.map(([code,label])=>`<option value="${code}" ${state.drawingKind===code?'selected':''}>${label}</option>`).join('')}</select></div>${filtered.length?`<div class="table-wrap"><table class="table"><thead><tr><th>图号</th><th>图名与对象</th><th>类型</th><th>状态</th><th>编辑路由</th><th>操作</th></tr></thead><tbody>${filtered.map(drawingSummary).join('')}</tbody></table></div>`:empty('暂无符合条件的图纸。可以新增一张图纸。')}</section>`;
    if(state.drawingMode!=='create'&&selected) body+=renderDrawingDetail();
    return body;
  }
  function renderCreateDrawing() {
    const nodes=state.structure?.nodes||[];
    const objectOptions=nodes.map(n=>`<option value="${esc(n.id)}">${esc(n.name)} · ${esc(n.id)}</option>`).join('');
    return `<section class="panel"><div class="panel-head"><h2>新增图纸</h2><button type="button" class="btn" data-cancel-drawing>取消</button></div><div class="notice">先登记图纸对象与编辑路由。原生文件稍后上传，新图在核验和签认前仅为草稿。</div><form id="create-drawing"><div class="form-grid"><div class="field"><label for="drawing-title">图纸名称 *</label><input id="drawing-title" name="title" required maxlength="120" placeholder="例如：XY 输入链连接图"></div><div class="field"><label for="drawing-number">图号</label><input id="drawing-number" name="number" maxlength="80" placeholder="留空由系统生成"></div><div class="field"><label for="drawing-kind-new">图纸类型 *</label><select id="drawing-kind-new" name="kind" required>${KINDS.map(([code,label])=>`<option value="${code}">${label}</option>`).join('')}</select></div><div class="field"><label for="drawing-object">所属工程对象 *</label><select id="drawing-object" name="object_id" required>${objectOptions||'<option value="">先建立工程对象</option>'}</select></div></div><div class="form-actions"><button type="submit" class="btn primary">登记草稿</button></div></form></section>`;
  }
  function renderDrawingDetail() {
    const detail=state.drawingDetail;
    if(!detail || detail.drawing.id!==state.selectedDrawing) return '';
    const d=detail.drawing;
    const revisions=detail.revisions||[];
    const changes=detail.changes||[];
    const byRev=Object.fromEntries(revisions.map(r=>[r.id,r]));
    const current=byRev[d.current_revision];
    const candidate=byRev[d.candidate_revision];
    let html=`<section class="panel"><div class="panel-head"><h2>${esc(d.title)} · 图纸详情</h2><div class="page-actions"><button type="button" class="btn" data-change-drawing="${esc(d.id)}">申请更改</button><button type="button" class="btn" data-source-upload="${esc(d.id)}">导入原生文件</button><button type="button" class="btn" data-summary-pdf="${esc(d.id)}">下载版本摘要 PDF</button>${(candidate||current)?.filename?.toLowerCase().endsWith('.dxf')?`<button type="button" class="btn" data-dxf-pdf="${esc(d.id)}">下载 DXF 草案 PDF</button>`:''}</div></div><div class="detail-grid"><dl><div class="kv"><dt>图号</dt><dd>${esc(d.number)}</dd></div><div class="kv"><dt>图纸类型</dt><dd>${esc(kindText(d.kind))}</dd></div><div class="kv"><dt>所属对象</dt><dd>${esc(d.object_id)}</dd></div><div class="kv"><dt>编辑工具</dt><dd>${esc(d.tool_route)}</dd></div></dl><dl><div class="kv"><dt>当前修订</dt><dd>${current?esc(current.source_revision||current.id):'尚无已确认版本'}</dd></div><div class="kv"><dt>候选修订</dt><dd>${candidate?esc(candidate.source_revision||candidate.id):'暂无'}</dd></div><div class="kv"><dt>来源线索</dt><dd>${esc(d.source_hint||'未登记')}</dd></div><div class="kv"><dt>状态</dt><dd>${badge(stateText(d.status),d.status==='candidate_review'?'orange':'gray')}</dd></div></dl></div><div class="notice warn">版本摘要 PDF 仅记录图纸与修订信息。DXF 草案 PDF 带未核验标识；正式几何出图需要专业 CAD 执行器和审核。</div></section>`;
    if(current||candidate) html=html.replace(`<button type="button" class="btn" data-source-upload="${esc(d.id)}">导入原生文件</button>`,'');
    if(candidate||changes.some(c=>['awaiting_delivery','candidate_review'].includes(c.status))) html=html.replace(`<button type="button" class="btn" data-change-drawing="${esc(d.id)}">申请更改</button>`,'');
    if(state.drawingMode==='change') html+=renderChangeForm(d);
    if(state.drawingMode==='source') html+=renderUploadForm(`/drawings/${encodeURIComponent(d.id)}/revisions`,'导入原生文件',null);
    if(state.drawingMode.startsWith('delivery:')) {
      const id=state.drawingMode.slice('delivery:'.length);
      html+=renderUploadForm(`/changes/${encodeURIComponent(id)}/deliveries`,'登记工具回传的候选版',id);
    }
    if(candidate) html+=`<section class="panel"><h2>候选版人工核验登记</h2><div class="notice warn">记录人由当前操作者填写，系统尚未接入身份认证或正式签发。核验通过只将候选源文件设为当前已核验版。</div><form id="review-revision" data-drawing-id="${esc(d.id)}" data-revision-id="${esc(candidate.id)}"><div class="form-grid"><div class="field"><label>核验记录人 *</label><input name="reviewer" required maxlength="120" placeholder="姓名或工号"></div><div class="field wide"><label>核验说明</label><textarea name="note" maxlength="2000" placeholder="记录依据、适用范围和待办事项"></textarea></div></div><div class="review-checks"><label><input type="checkbox" name="source"> 来源与修订已核对</label><label><input type="checkbox" name="units"> 单位与比例已核对</label><label><input type="checkbox" name="geometry"> 图元、尺寸与图层已核对</label><label><input type="checkbox" name="interfaces"> 端口与关联接口已核对</label></div><div class="form-actions"><button type="submit" class="btn primary" name="decision" value="accept">登记核验通过</button><button type="submit" class="btn" name="decision" value="reject">退回候选版</button></div></form></section>`;
    if((detail.reviews||[]).length) html+=`<section class="panel"><h2>核验历史</h2><div class="revision-list">${detail.reviews.map(r=>`<article class="revision-card"><header><strong>${r.decision==='accept'?'核验通过':'退回'} · ${esc(r.reviewer)}</strong><small>${dateText(r.created_at)}</small></header><small>修订 ${esc(r.revision_id)} · ${esc(r.note||'无补充说明')}</small></article>`).join('')}</div></section>`;
    html+=`<div class="two-col"><section class="panel"><h2>原生文件与修订</h2>${revisions.length?`<div class="revision-list">${revisions.map(r=>`<article class="revision-card"><header><strong>${esc(r.source_revision||r.id)}</strong>${badge(stateText(r.status),'orange')}</header><small>${esc(r.filename)} · ${dateText(r.created_at)}</small><small>SHA-256：${esc(r.artifact_sha||'—')}</small><div class="form-actions"><a class="link-btn" href="${dataUrl(r.artifact_sha)}">下载原生文件</a></div></article>`).join('')}</div>`:empty('尚未导入原生文件。台账中的来源线索不代表文件已上传。')}</section><section class="panel"><h2>变更单</h2>${changes.length?`<div class="revision-list">${changes.map(c=>`<article class="revision-card"><header><strong>${esc(c.id)} · ${esc(c.scope)}</strong>${badge(stateText(c.status),c.status==='awaiting_delivery'?'orange':'blue')}</header><small>原因：${esc(c.reason)}</small><small>路由：${esc(c.route)} · ${dateText(c.created_at)}</small>${c.status==='awaiting_delivery'?`<div class="form-actions"><button type="button" class="link-btn" data-delivery="${esc(c.id)}">登记回传文件 →</button></div>`:''}</article>`).join('')}</div>`:empty('暂无变更单。更改现有图纸会保留旧修订。')}</section></div>`;
    return html;
  }
  function renderChangeForm(d) {
    return `<section class="panel"><div class="panel-head"><h2>申请图纸更改</h2><button type="button" class="btn" data-cancel-drawing>取消</button></div><div class="notice">当前来源保持不变。提交变更单后，${esc(d.tool_route)} 生成新修订，再回传平台核验。</div><form id="create-change" data-drawing-id="${esc(d.id)}"><div class="form-grid"><div class="field"><label for="change-scope">更改范围 *</label><select id="change-scope" name="scope" required><option value="geometry">几何 / 版图</option><option value="parameter">参数</option><option value="annotation">标注</option><option value="titleblock">图签 / 版式</option><option value="other">其他</option></select></div><div class="field wide"><label for="change-reason">原因与预期影响 *</label><textarea id="change-reason" name="reason" required maxlength="1000" placeholder="描述拟修改内容、涉及端口或模型及原因"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">创建变更单</button></div></form></section>`;
  }
  function renderUploadForm(path,title,changeId) {
    const isChip=state.drawingDetail?.drawing?.kind==='chip_layout';
    return `<section class="panel"><div class="panel-head"><h2>${title}</h2><button type="button" class="btn" data-cancel-drawing>取消</button></div><div class="notice ${isChip?'warn':''}">${isChip?'芯片版图由外部专用工具修改。这里只接收其交付文件与来源修订。':'上传原生文件作为候选修订；当前版本不被覆盖。'} 文件将按 SHA-256 保存，上传后仍须工程核验。</div><form id="upload-revision" data-upload-path="${esc(path)}"><div class="form-grid"><div class="field"><label for="source-revision">来源修订号 *</label><input id="source-revision" name="source_revision" required maxlength="100" placeholder="例如 外部工具 Rev B"></div><div class="field"><label for="native-file">原生文件 *</label><input id="native-file" name="file" type="file" required></div><div class="field wide"><label for="revision-notes">说明</label><textarea id="revision-notes" name="notes" maxlength="1000" placeholder="来源、层表/单位、端口或变更内容"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">上传候选文件</button></div></form></section>`;
  }

  function simForm() {
    if(state.simKind==='transmon') {
      return `<div class="form-grid"><div class="field"><label>EJ（GHz）*</label><input name="EJ_GHz" type="number" required min="0.001" step="any" value="15"></div><div class="field"><label>EC（GHz）*</label><input name="EC_GHz" type="number" required min="0.001" step="any" value="0.25"></div><div class="field"><label>偏置电荷 ng</label><input name="ng" type="number" step="any" value="0"></div><div class="field"><label>截断 ncut</label><input name="ncut" type="number" min="5" max="80" step="1" value="30"></div><div class="field"><label>能级数</label><input name="levels" type="number" min="3" max="12" step="1" value="4"></div></div>`;
    }
    return `<div class="form-grid"><div class="field"><label>驱动强度（MHz）*</label><input name="drive_MHz" type="number" required min="0.001" step="any" value="20"></div><div class="field"><label>总时长（ns）*</label><input name="duration_ns" type="number" required min="1" step="any" value="200"></div><div class="field"><label>采样点数</label><input name="points" type="number" min="20" max="2000" step="1" value="201"></div><div class="field"><label>失谐（MHz）</label><input name="detuning_MHz" type="number" step="any" value="0"></div><div class="field"><label>T1（μs，可选）</label><input name="T1_us" type="number" min="0.001" step="any" placeholder="未知则留空"></div><div class="field"><label>纯退相干时间 Tφ（μs，可选）</label><input name="Tphi_us" type="number" min="0.001" step="any" placeholder="未知则留空"></div></div>`;
  }
  function chart(valuesX,valuesY) {
    const xs=valuesX.map(Number), ys=valuesY.map(Number);
    if(xs.length<2||xs.length!==ys.length||xs.some(x=>!Number.isFinite(x))||ys.some(y=>!Number.isFinite(y))) return '';
    const w=760,h=260,l=48,r=18,t=17,b=36;
    const xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(0,...ys),ymax=Math.max(1,...ys);
    const px=x=>l+(x-xmin)/((xmax-xmin)||1)*(w-l-r);
    const py=y=>t+(ymax-y)/((ymax-ymin)||1)*(h-t-b);
    const path=xs.map((x,i)=>(i?'L':'M')+px(x).toFixed(2)+' '+py(ys[i]).toFixed(2)).join(' ');
    const grid=[0,.25,.5,.75,1].map(y=>`<line class="chart-grid" x1="${l}" x2="${w-r}" y1="${py(y)}" y2="${py(y)}"></line><text class="chart-label" x="8" y="${py(y)+3}">${y.toFixed(2)}</text>`).join('');
    return `<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="激发态概率随时间变化">${grid}<path class="chart-line" d="${path}"></path><text class="chart-label" x="${l}" y="${h-10}">${xmin.toFixed(0)} ns</text><text class="chart-label" x="${w-r-45}" y="${h-10}">${xmax.toFixed(0)} ns</text></svg>`;
  }
  function resultView(run) {
    if(!run) return '';
    const result=run.result||{};
    if(run.kind==='transmon'&&result.f01_GHz!==undefined) {
      return `<section class="sim-result"><h3>Transmon 能谱结果</h3><div class="grid metrics">${metric('f01',Number(result.f01_GHz).toFixed(4)+' GHz','基于本次输入参数')}${metric('f12',Number(result.f12_GHz).toFixed(4)+' GHz','第二跃迁')}${metric('非谐性',Number(result.anharmonicity_MHz).toFixed(2)+' MHz','由能级差计算')}</div><p>能级（GHz）：${(result.energy_levels_GHz||[]).map(v=>Number(v).toFixed(4)).join('，')}</p><small>运行 ID ${esc(run.id)} · 输入摘要 ${esc(run.input_sha256||'—')}</small></section>`;
    }
    if(run.kind==='rabi'&&Array.isArray(result.time_ns)) {
      return `<section class="sim-result"><h3>Rabi 动力学结果</h3>${chart(result.time_ns,result.p_excited||[])}<p>曲线来自本次显式输入的哈密顿量和耗散参数；不能视为 SQ-01 实测预测。</p><small>运行 ID ${esc(run.id)} · 输入摘要 ${esc(run.input_sha256||'—')}</small></section>`;
    }
    return `<section class="sim-result"><h3>运行记录</h3><p>状态：${esc(stateText(run.status))}</p><pre>${esc(JSON.stringify(result,null,2))}</pre><small>运行 ID ${esc(run.id)} · 输入摘要 ${esc(run.input_sha256||'—')}</small></section>`;
  }
  function renderSimulation() {
    return pageHead('计算与验证','仿真工作台','使用明确给定的物理参数运行真实求解器。示例输入仅用于验证计算链，不代表当前 SQ-01 器件标定值。',`<button type="button" class="btn" data-refresh-sims>刷新运行记录</button>`)+
      `<div class="two-col"><section class="panel"><h2>新建计算任务</h2><nav class="subnav" aria-label="仿真类型"><button type="button" data-sim-kind="transmon" class="${state.simKind==='transmon'?'active':''}">Q1 能谱 · scqubits</button><button type="button" data-sim-kind="rabi" class="${state.simKind==='rabi'?'active':''}">Rabi 动力学 · QuTiP</button></nav><div class="notice warn">EJ/EC、脉冲和退相干参数需由已核验设计交付或样品标定提供。页面默认值是可运行示例。</div><form id="run-simulation"><input type="hidden" name="kind" value="${state.simKind}">${simForm()}<div class="form-actions"><button type="submit" class="btn primary">运行计算</button></div></form>${resultView(state.simResult)}</section><section class="panel"><h2>运行记录</h2>${state.simItems.length?`<div class="revision-list">${state.simItems.map(run=>`<article class="revision-card"><header><strong>${run.kind==='transmon'?'Q1 能谱':'Rabi 动力学'}</strong>${badge(stateText(run.status),run.status==='completed'?'green':run.status==='failed'?'red':'orange')}</header><small>${dateText(run.created_at)} · 输入 ${esc((run.input_sha256||'').slice(0,12))}…</small><div class="form-actions"><button type="button" class="link-btn" data-sim-result="${esc(run.id)}">查看结果 →</button></div></article>`).join('')}</div>`:empty('尚无运行记录。填写左侧显式参数后开始计算。')}</section></div>`;
  }
  function renderMeasurements() {
    const sample=state.samples.find(x=>x.id===state.selectedSample);
    const nodes=state.structure?.nodes||[];
    const byId=Object.fromEntries(nodes.map(x=>[x.id,x]));
    const belongsToSample=node=>{
      let current=node;
      while(current){if(current.id===sample?.object_id) return true;current=byId[current.parent_id];}
      return false;
    };
    const objects=nodes.filter(belongsToSample);
    const records=state.measurements.filter(x=>x.sample_id===sample?.id);
    const sampleForm=`<section class="panel"><h2>登记样品</h2><form id="create-sample"><div class="form-grid"><div class="field"><label>样品 ID *</label><input name="id" required pattern="[A-Za-z][A-Za-z0-9_-]+" maxlength="80" placeholder="例如 SQ01-A01"></div><div class="field"><label>样品序列号 *</label><input name="serial_number" required maxlength="120" placeholder="晶圆、芯片或封装编号"></div><div class="field"><label>所属工程模块 *</label><select name="object_id" required>${nodes.filter(x=>x.level===2).sort((a,b)=>(a.id==='chip'?-1:0)-(b.id==='chip'?-1:0)).map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select></div><div class="field wide"><label>说明</label><textarea name="notes" maxlength="2000"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">保存样品</button></div></form></section>`;
    const measurementForm=sample?`<section class="panel"><h2>导入原始测次</h2><div class="notice warn">只保存实测原件与条件，不自动把数据当作器件验收结论。时间按浏览器本地时区录入并保存为带时区时间。</div><form id="create-measurement"><div class="form-grid"><div class="field"><label>测试对象 *</label><select name="object_id" required>${objects.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select></div><div class="field"><label>测量类型 *</label><select name="kind"><option value="spectroscopy">能谱</option><option value="s21">S21</option><option value="rabi">Rabi</option><option value="t1">T1</option><option value="t2">T2</option><option value="other">其他</option></select></div><div class="field"><label>测量时间 *</label><input name="measured_at" type="datetime-local" required></div><div class="field"><label>温度 K *</label><input name="temperature_k" type="number" step="any" min="0.000001" required></div><div class="field"><label>输入功率 dBm</label><input name="power_dbm" type="number" step="any"></div><div class="field"><label>参考面 *</label><input name="reference_plane" required maxlength="200" placeholder="例如 封装输入端"></div><div class="field"><label>已核验图纸修订 ID</label><input name="drawing_revision_id" placeholder="可选"></div><div class="field"><label>关联仿真运行 ID</label><input name="simulation_run_id" placeholder="可选"></div><div class="field wide"><label>原始测量文件 *</label><input name="file" type="file" required></div><div class="field wide"><label>说明</label><textarea name="notes" maxlength="2000"></textarea></div></div><div class="form-actions"><button type="submit" class="btn primary">导入测次原件</button></div></form></section>`:'';
    return pageHead('测试与标定','样品与测次','按样品登记原始轨迹、测量条件及来源版本，保留真实数据与模型预测的界限。')+
      `<div class="two-col"><div>${sampleForm}<section class="panel"><h2>样品列表</h2>${state.samples.length?`<div class="revision-list">${state.samples.map(x=>`<button type="button" class="child-card" data-sample="${esc(x.id)}"><strong>${esc(x.id)}</strong><small>${esc(x.serial_number)} · ${esc(x.object_id)}</small></button>`).join('')}</div>`:empty('尚无样品。')}</section></div><div>${measurementForm}<section class="panel"><h2>${sample?esc(sample.id)+' · ':''}原始测次</h2>${records.length?`<div class="revision-list">${records.map(x=>`<article class="revision-card"><header><strong>${esc(x.kind)} · ${esc(x.object_id)}</strong><small>${dateText(x.measured_at)}</small></header><small>${esc(x.filename)} · ${esc(x.temperature_k)} K · ${x.power_dbm===null?'功率未登记':esc(x.power_dbm)+' dBm'}</small><small>参考面：${esc(x.reference_plane)} · SHA-256：${esc(x.artifact_sha)}</small><div class="form-actions"><a class="link-btn" href="${dataUrl(x.artifact_sha)}">下载原始文件</a></div></article>`).join('')}</div>`:empty('当前样品尚无测次原件。')}</section></div></div>`;
  }
  function renderIntegrations() {
    const items=[
      ['外部芯片设计工具','版图与器件几何的权威源；平台接收交付文件、层表、端口和来源修订。','外部接入'],
      ['CAD / 图纸工具','非芯片图纸由相应专业工具编辑；正式 DWG 几何 PDF 依赖授权 CAD 执行节点。','待配置'],
      ['仿真适配器','scqubits 与 QuTiP 的小规模算例可在仿真工作台使用。','可在工作台验证'],
      ['版本摘要 PDF','提供图纸和候选修订的可追溯目录；不包含 DWG/GDS 几何。','可从图纸详情请求']
    ];
    return pageHead('外部能力','工具与出图','平台保存工程对象、交付版本和作业记录；专业设计、正式 CAD 出图与仪器执行由外部工具负责。')+
      `<section class="panel"><h2>当前接入边界</h2><div class="relation-list">${items.map(([name,desc,status])=>`<article class="relation-item"><strong>${name} ${badge(status,status.includes('待')?'orange':'blue')}</strong><p>${desc}</p></article>`).join('')}</div></section><section class="panel"><h2>完整图纸发布路径</h2><div class="flow"><div class="flow-step"><b>登记图纸</b><small>图号、类型、所属对象</small></div><div class="flow-step"><b>专业工具修订</b><small>芯片设计或 CAD/测控绘图</small></div><div class="flow-step"><b>回传源文件</b><small>文件摘要和来源修订</small></div><div class="flow-step"><b>核验与影响分析</b><small>单位、图层、端口、模型依赖</small></div><div class="flow-step"><b>签认与正式出图</b><small>授权执行节点输出几何 PDF</small></div></div><div class="notice warn">当前版本未连接授权 CAD 执行节点。摘要 PDF 不能代替正式几何图纸。</div></section>`;
  }

  document.querySelector('.nav-list').addEventListener('click', e=>{
    const button=e.target.closest('[data-view]');
    if(button) loadView(button.dataset.view);
  });
  main.addEventListener('click', async e=>{
    const target=e.target.closest('button,a');
    if(!target) return;
    try {
      if(target.hasAttribute('data-retry')) return await loadView(state.view);
      if(target.hasAttribute('data-node')) {
        state.selectedNode=target.dataset.node;render();return;
      }
      if(target.hasAttribute('data-structure-tab')) {
        state.structureTab=target.dataset.structureTab;render();return;
      }
      if(target.hasAttribute('data-new-drawing')) {
        state.drawingMode='create';render();return;
      }
      if(target.hasAttribute('data-cancel-drawing')) {
        state.drawingMode='view';render();return;
      }
      if(target.hasAttribute('data-refresh-drawings')) {
        await loadDrawings();render();return;
      }
      if(target.hasAttribute('data-open-drawing')) {
        await openDrawing(target.dataset.openDrawing);return;
      }
      if(target.hasAttribute('data-change-drawing')) {
        await openDrawing(target.dataset.changeDrawing,'change');return;
      }
      if(target.hasAttribute('data-source-upload')) {
        await openDrawing(target.dataset.sourceUpload,'source');return;
      }
      if(target.hasAttribute('data-delivery')) {
        state.drawingMode='delivery:'+target.dataset.delivery;render();return;
      }
      if(target.hasAttribute('data-summary-pdf')) {
        target.disabled=true;
        const response=await fetch(API+`/drawings/${encodeURIComponent(target.dataset.summaryPdf)}/summary-pdf`,{method:'POST'});
        if(!response.ok) {
          let data;try{data=await response.json();}catch{data=null;}
          throw new Error(errorMessage(data,`PDF 请求失败（HTTP ${response.status}）`));
        }
        const blob=await response.blob(),url=URL.createObjectURL(blob);
        const anchor=document.createElement('a');anchor.href=url;
        anchor.download='图纸版本摘要.pdf';document.body.appendChild(anchor);anchor.click();
        anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);
        target.disabled=false;toast('已下载版本摘要 PDF。正式几何图纸需 CAD 执行器。');return;
      }
      if(target.hasAttribute('data-dxf-pdf')) {
        target.disabled=true;
        const response=await fetch(API+`/drawings/${encodeURIComponent(target.dataset.dxfPdf)}/dxf-draft-pdf`,{method:'POST'});
        if(!response.ok) {
          let data;try{data=await response.json();}catch{data=null;}
          throw new Error(errorMessage(data,`DXF 草案请求失败（HTTP ${response.status}）`));
        }
        const blob=await response.blob(),url=URL.createObjectURL(blob);
        const anchor=document.createElement('a');anchor.href=url;
        anchor.download='DXF-未核验草案.pdf';document.body.appendChild(anchor);anchor.click();
        anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);
        target.disabled=false;toast('已下载未核验的 DXF 草案 PDF。');return;
      }
      if(target.hasAttribute('data-sim-kind')) {
        state.simKind=target.dataset.simKind;state.simResult=null;render();return;
      }
      if(target.hasAttribute('data-refresh-sims')) {
        await loadSimulations();render();return;
      }
      if(target.hasAttribute('data-sim-result')) {
        state.simResult=state.simItems.find(x=>x.id===target.dataset.simResult)||null;render();return;
      }
      if(target.hasAttribute('data-sample')) {
        state.selectedSample=target.dataset.sample;render();return;
      }
    } catch(err) {
      target.disabled=false;toast(err.message||String(err),true);
    }
  });
  main.addEventListener('input', e=>{
    if(e.target.id==='drawing-search') {
      state.drawingSearch=e.target.value;
      document.querySelectorAll('[data-open-drawing]').forEach(()=>{});
      const oldFocus=e.target.selectionStart;
      render();
      const next=document.getElementById('drawing-search');
      next?.focus();next?.setSelectionRange(oldFocus,oldFocus);
    }
  });
  main.addEventListener('change', e=>{
    if(e.target.id==='drawing-kind') {
      state.drawingKind=e.target.value;render();
    }
  });
  main.addEventListener('submit', async e=>{
    const form=e.target;
    if(!['create-object','create-drawing','create-change','upload-revision','review-revision','run-simulation','create-sample','create-measurement','create-port','create-interface-connection','create-internal-transfer'].includes(form.id)&&!form.matches('.review-port,.revise-port')) return;
    e.preventDefault();
    const submit=form.querySelector('[type="submit"]');
    if(submit) submit.disabled=true;
    try {
      if(form.id==='create-port'||form.matches('.revise-port')) {
        const data=Object.fromEntries(new FormData(form).entries());
        for(const key of ['temperature_min_k','temperature_max_k']) {
          if(data[key]==='') delete data[key];else data[key]=Number(data[key]);
        }
        const path=form.id==='create-port'?'/ports':`/ports/${encodeURIComponent(form.dataset.portId)}/revisions`;
        await api(path,jsonOptions(data));await loadInterfaces();toast('端口候选合同已保存。');
      } else if(form.matches('.review-port')) {
        const decision=e.submitter?.value||'accept';
        await api(`/ports/${encodeURIComponent(form.dataset.portId)}/revisions/${encodeURIComponent(form.dataset.revisionId)}/review`,jsonOptions({decision,reviewer:form.elements.reviewer.value,note:form.elements.note.value}));
        await loadInterfaces();toast(decision==='accept'?'端口修订已登记为当前合同。':'端口候选修订已退回。');
      } else if(form.id==='create-interface-connection') {
        await api('/interface-connections',jsonOptions(Object.fromEntries(new FormData(form).entries())));
        await loadInterfaces();toast('连接已锁定两端端口修订。');
      } else if(form.id==='create-internal-transfer') {
        const data=Object.fromEntries(new FormData(form).entries());
        for(const key of ['value','uncertainty']) {
          if(data[key]==='') delete data[key];else data[key]=Number(data[key]);
        }
        await api('/internal-transfers',jsonOptions(data));
        await loadInterfaces();toast('模块内部传递合同已登记。');
      } else if(form.id==='create-sample') {
        const data=Object.fromEntries(new FormData(form).entries());
        const created=await api('/samples',jsonOptions(data));
        await loadMeasurements();state.selectedSample=created.id;
        toast('样品已登记。');
      } else if(form.id==='create-measurement') {
        const data=new FormData(form);
        data.set('sample_id',state.selectedSample);
        data.set('measured_at',new Date(data.get('measured_at')).toISOString());
        for(const key of ['power_dbm','drawing_revision_id','simulation_run_id']) if(!data.get(key)) data.delete(key);
        await api('/measurements',{method:'POST',body:data});
        await loadMeasurements();toast('原始测次和测量条件已保存。');
      } else if(form.id==='create-object') {
        const data=Object.fromEntries(new FormData(form).entries());
        data.parent_id=form.dataset.parentId;
        const created=await api('/objects',jsonOptions(data));
        await loadStructure();state.selectedNode=created.id;
        toast('下一级工程对象草稿已登记。');
      } else if(form.id==='create-drawing') {
        const data=Object.fromEntries(new FormData(form).entries());
        const created=await api('/drawings',jsonOptions(data));
        state.selectedDrawing=created.id;state.drawingMode='view';
        await loadDrawings();toast('图纸草稿已登记，可继续导入原生文件。');
      } else if(form.id==='create-change') {
        const data=Object.fromEntries(new FormData(form).entries());
        await api(`/drawings/${encodeURIComponent(form.dataset.drawingId)}/changes`,jsonOptions(data));
        state.drawingMode='view';await loadDrawings();
        toast('变更单已创建，等待专业工具回传修订。');
      } else if(form.id==='upload-revision') {
        const file=form.querySelector('[name="file"]').files[0];
        if(!file) throw new Error('请先选择原生文件。');
        const data=new FormData(form);
        await api(form.dataset.uploadPath,{method:'POST',body:data});
        state.drawingMode='view';await loadDrawings();
        toast('文件已登记为候选修订，尚待工程核验。');
      } else if(form.id==='review-revision') {
        const decision=e.submitter?.value||'accept';
        const checks=Object.fromEntries(['source','units','geometry','interfaces'].map(k=>[k,form.querySelector(`[name="${k}"]`).checked]));
        const payload={decision,reviewer:form.elements.reviewer.value,note:form.elements.note.value,checks};
        await api(`/drawings/${encodeURIComponent(form.dataset.drawingId)}/revisions/${encodeURIComponent(form.dataset.revisionId)}/review`,jsonOptions(payload));
        await loadDrawings();toast(decision==='accept'?'候选源文件已登记为当前已核验版。':'候选版已退回，历史文件仍可追溯。');
      } else {
        const values=Object.fromEntries(new FormData(form).entries());
        const kind=values.kind;delete values.kind;
        const parameters={};
        for(const [key,value] of Object.entries(values)) {
          if(value==='') continue;
          const n=Number(value);
          if(!Number.isFinite(n)) throw new Error(`${key} 必须是有效数值。`);
          parameters[key]=n;
        }
        const run=await api('/simulations',jsonOptions({kind,object_id:'q1',parameters}));
        state.simResult=run;await loadSimulations();
        toast('计算已完成并保存输入摘要。');
      }
      render();
    } catch(err) {
      if(submit) submit.disabled=false;
      toast(err.message||String(err),true);
    }
  });

  checkHealth();
  loadView(state.view);
})();
