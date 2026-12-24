'use strict';

window.createObjectSpace = function ({state, api, apiPost, fetchResponse, esc, toast, device, sheets, guide, orderedObjectTree, openTarget}) {
  const $ = id => document.getElementById(id);
  const host = $('trace');
  const materials = window.createObjectMaterials({api,apiPost,esc,toast});
  const checks = window.createObjectChecks({state,api,apiPost,esc,toast});
  const sections = {
    overview:'对象概览', materials:'材料与工艺', drawings:'图纸与模型', layout:'版图几何',
    parameters:'参数与指标', simulation:'仿真', interfaces:'接口', evidence:'实测与验收', revisions:'修订与影响',
  };
  const names = {active:'在用',draft:'草稿',candidate:'候选',verified:'已核验',current:'当前',
    rejected:'已退回', completed:'已完成', stale:'已过期',pending:'待核',retired:'已停用',
    partial:'部分标定', uncalibrated:'未标定',drafting:'草拟中',unknown:'待核实', superseded:'已替代',
    approved:'已批准', confirmed:'已确认', failed:'失败',published:'已发布'};
  const text = s => esc(Object.hasOwn(names,s) ? names[s] : s || '未登记');
  const encode = encodeURIComponent;
  const badge = (s,c='') => `<span class="badge ${c}">${esc(s)}</span>`;
  const tools = (...content) => `<div class="ob-tools">${content.join('')}</div>`;
  const target = (type,id,label) => `<button type="button" data-ob-open="${type}" data-ob-id="${esc(id)}">${esc(label)} ↗</button>`;
  const jump = (id,label,tab="overview") => `<button data-ob-section="${esc(tab)}" type="button" class="ob-link" data-ob-jump="${esc(id)}">${esc(label)}</button>`;
  const deviceLink = (id,path,label) => `<a class="device-link" href="#device/${encode(id)}${path}">${esc(label)} ↗</a>`;
  const panel = (title,body,action='') => `<section class="ob-box"><header><h3>${title}</h3>${action}</header>${body}</section>`;
  const quiet = s => `<p class="ob-sub">${esc(s)}</p>`;
  const fallback = (list,message,renderer) => list?.length ? list.map(renderer).join('') : quiet(message);
  const row = (title,detail='',other='') => `<div class="ob-line"><div><strong>${title}</strong>${detail}</div>${other}</div>`;
  const plain = v => v === null || v === undefined || v === '' ? '—' : esc(typeof v === 'object' ? JSON.stringify(v) : v);
  const line = (a,b) => `<div class="row"><span>${a}</span><span>${b}</span></div>`;
  const historySection = (title,body) => `<details class="ob-more"><summary>${title}</summary>${body}</details>`;
  const demo = r => ['demo','placeholder','public'].includes(r.evidence_kind);
  const live = list => list.filter(x=>!demo(x) && !['missing','unknown','assumption'].includes(x.evidence_kind) &&
    !x.stale && !x.revision_changed && !['rejected','retired','stale','superseded'].includes(x.status));
  const nav = (id,tab='overview') => '#objects/'+encode(id)+'/'+tab;
  const routed = () => /^#objects(?:\/|$)/.test(location.hash);
  function routeInfo() {
    if (!routed()) return {};
    const [,id='',tab] = location.hash.split('/');
    try {return {id:decodeURIComponent(id),tab:Object.hasOwn(sections,tab)?tab:'overview'};}
    catch {return {};}
  }
  let seq=0, ctx, currentTab, url;
  const folded = new Set();
  function clear() {
    ++seq;
    materials.reset();
    checks.reset();
    ctx=null;
    if (url) URL.revokeObjectURL(url);
    url=null;
    host.replaceChildren();
  }
  function reset() {
    clear();
    folded.clear();
    $('ob-find').value='';
    $('object-list').replaceChildren();
    $('new-object-form').replaceChildren();
  }
  function tree(reveal=false) {
    const index=new Map(state.objects.map(o=>[o.id,o]));
    const parents=new Set(state.objects.map(o=>o.parent_id));
    const all=orderedObjectTree(state.objects);
    const q=$('ob-find').value.trim().toLowerCase();
    const include=new Set();
    for (const item of all) {
      let parent=index.get(item.parent_id);
      if (reveal && item.id===state.selectedObject) {
        for (let i=0;parent && i<index.size;i++,parent=index.get(parent.parent_id)) folded.delete(parent.id);
      }
      if (!q || ![item.id,item.name,item.kind,'L'+item.level].join(' ').toLowerCase().includes(q)) continue;
      for (let o=item;o && !include.has(o.id);o=index.get(o.parent_id)) include.add(o.id);
    }
    let omitBelow=Infinity;
    const rows=all.filter(item=>{
      if(q) return include.has(item.id);
      if(item.depth>omitBelow) return false;
      omitBelow=folded.has(item.id)?item.depth:Infinity;
      return true;
    });
    $('object-count').textContent=`${state.objects.length} 个`;
    $('object-list').innerHTML=rows.map(item=>{
      const selected=item.id===state.selectedObject;
      const expandable=parents.has(item.id) && !q;
      return `<div class="ob-node ${selected?'selected':''}" style="--depth:${item.depth}">
        ${expandable ? `<button type="button" data-ob-fold="${esc(item.id)}" aria-label="展开或折叠 ${esc(item.name)}" aria-expanded="${!folded.has(item.id)}">${folded.has(item.id)?'▸':'▾'}</button>` : '<i></i>'}
        <button type="button" data-object="${esc(item.id)}" aria-current="${selected}"><span>L${item.level}</span>${esc(item.name)}
        <small>${esc(item.id)} · ${esc(item.kind)}</small></button></div>`;
    }).join('') || quiet(q?'没有匹配对象。':'暂无对象，可在此新增。');
    const active=$('object-list').querySelector('.selected');
    const list=$('object-list');
    if (reveal && active) {
      const a=active.getBoundingClientRect(),box=list.getBoundingClientRect();
      if (a.top<box.top || a.bottom>box.bottom) list.scrollTop+=a.top-box.top-box.height/3;
    }
  }
  $('ob-find').oninput=()=>tree();
  $('object-list').addEventListener('click',e=>{
    const id=e.target.closest('[data-ob-fold]')?.dataset.obFold;
    if (id) {folded.has(id)?folded.delete(id):folded.add(id);tree();}
  });

  function statusSummary(c) {
    const {t,d,mat,pages,check,guide:g}=c;
    const status = (items,label) => !items.length ? '待补充' : live(items).length ? live(items).length+' '+label+'登记' :
      items.every(demo) ? '仅演示' : '来源待核';
    return {
      materials: [c.legacy?'需更新服务':!mat?'读取失败':mat.items.length ? mat.items.length+' 项用料':'待登记',mat?.items.length ?
        mat.items.filter(x=>x.batch_no).length+' 项有批号':'材料规格、层序及批号'],
      drawings: [!d?'读取失败':pages.length ? pages.length+' 页参考' : status(d.drawings,'张'),d ? d.drawings.length+' 张归属图纸 · '+d.deliveries.length+' 项交付':''],
      layout: [!d?'读取失败':!d.geometry.length&&c.concept?'仅补绘':status(d.geometry,'项'),'导体、坐标与层映射'],
      parameters: [c.legacy?'见指标':!d?'读取失败':status(d.parameters,'项'), d ? d.requirements.length+' 项指标 · 含待核记录':''],
      simulation: [!d?'读取失败':status(d.simulations,'次'),t.model_contracts.length+' 份模型合同'],
      interfaces: [t.ports.length ? t.ports.length+' 个端口':'未设端口','物理接口与上下游'],
      evidence: [!d?'读取失败':status(d.measurements,'次'),check&&g?.checks.length ? `预审已记录 ${check.items.length} / ${g.checks.length} 项`:'样品、测次及出图预审'],
      revisions: [c.revs.length+' 版',d ? d.changes.length+' 项关联变更':'变更读取失败'],
    };
  }
  function overview(c) {
    const {t,o,guide,d,pages,q1}=c;
    const states=statusSummary(c);
    const index=Object.entries(states).map(([key,[count,note]],i)=>
      `<button class="ob-summary" type="button" data-ob-tab="${key}"><i>0${i+1}</i><b>${sections[key]}</b>
        <small>${esc(note)}</small><span class="${/待|演示|失败/.test(count)?'ob-gap':''}">${esc(count)}</span><em>›</em></button>`).join('');
    let preview='';
    const sample=q1&&guide?.files.some(x=>x.id==='q1-png'&&x.preview_url);
    if (sample) {
      preview=panel('单比特等效原理图',`<button type="button" data-og-preview="q1-png" class="ob-fig">
        <img id="ob-figure" alt="Q1 双结回路与读出耦合示意"></button>
        <div class="ob-caption"><span>SQ01-Q1-SCH-001　A01</span>${guideLink('q1-dxf','DXF','download')}</div>`,
        badge('评审样图','orange'));
    } else if (pages.length) {
      preview=panel('关联图页',`<a class="ob-fig" href="#sheets/${pages[0].page}"><img id="ob-figure" alt="${esc(pages[0].title)}"></a>
        <div class="ob-caption">第 ${pages[0].page} 页 · ${esc(pages[0].title)}</div>`,badge('参考','blue'));
    }
    const childRows=fallback(t.children,'当前对象没有下级组成。',item=>row(jump(item.id,item.name),`<small>${esc(item.id)}</small>`,badge('L'+item.level)));
    const attrs=c.revs.find(v=>v.status==='current')?.attributes || {};
    const attrText=Object.entries(attrs).map(([k,v])=>line(esc(k),plain(v))).join('');
    const parts=panel('组成关系',childRows+(attrText?historySection('对象属性',attrText):''),
      badge(t.children.length+' 个下级'));
    const applicable=guide?.deliverables.filter(x=>x.level==='L'+o.level)||[];
    const hint=applicable.length?panel('本层交付参考',applicable.map(x=>row(esc(x.item),`<small>${esc(x.stage)} · ${esc(x.object)}</small>`)).join(''),
      `<button data-guide="levels" data-level="L${o.level}">查看要求</button>`):'';
    return `<div class="ob-grid"><div>${panel('资料索引',index,`<button data-ob-tab="evidence" data-ob-checks>出图预审 ↗</button>`)}
      ${q1?panel('设计与验证',tools(deviceLink(o.id,'/layout','核对几何'),deviceLink(o.id,'/field','电场与电容'),deviceLink(o.id,'/design','能谱与反向设计'),'<a class="device-link" href="#rabi">Rabi 复算 ↗</a>')):''}
      ${quiet(d?.notice || '部分资料未能读取，请核对权限或刷新。')}</div><aside>${preview}${parts}${hint}</aside></div>`;
  }
  const guideLink=guide.fileButton;

  function recordList(c,key,kind,missing) {
    if (!c.d) return quiet('档案未能读取，请核对当前权限后刷新。');
    return fallback(c.d[key],missing,r=>{
      let id=r.id;
      if (key==='geometry') id=r.delivery_id;
      if (key==='parameters') id=r.parameter_id;
      if (key==='impacts') id=r.change_id;
      const details=[...(r.outputs||[]).map(v=>line(esc(v.name),plain(v.value)+' '+esc(v.unit))),
        ...(r.evidence||[]).map(v=>line(esc(v.id),demo(v)?'演示记录':text(v.status))),
        ...(r.files||[]).map(v=>line(esc(v.filename),esc(v.role))),
        ...(r.items||[]).map(v=>line(esc(v.target_id||v.id),plain(v.classification||v.reason)))].join('');
      const status=demo(r)?badge('演示','orange'):r.stale||r.evidence_kind==='missing'?badge('待复核','orange'):badge(text(r.status));
      const control=kind && id?target(kind,id,'查看'):'';
      return row(esc(r.title),`<p>${esc(r.detail)}</p><small>${esc(r.id)}${r.revision_id?'　·　'+esc(r.revision_id):''}</small>
        ${details ? historySection('展开关联明细',details):''}`,tools(status,control));
    });
  }
  function interfaces(c) {
    const ports=c.t.ports;
    const direct=new Set(ports.map(p=>p.id));
    const endpoints=x=>[x.from,x.to];
    const segments=(c.links?.connections||[]).filter(x=>endpoints(x).some(v=>direct.has(v?.port_id)));
    const portDescription=p=>row(esc(p.name),`<p>${esc([p.direction,p.medium,p.unit,p.reference_plane].filter(Boolean).join(' · '))}</p><small>${esc(p.id)}</small>`, target('port',p.id,'端口'));
    const parent=[...c.t.ancestors].reverse().find(a=>c.links?.ports.some(p=>p.object_id===a.id));
    const endpoint=v=>v ? jump(v.object_id,v.object_name+' / '+v.port_name) : '端点待核';
    return panel('直属端口',fallback(ports,'未登记直属端口。',portDescription) +
      (!ports.length&&parent?`<p>上级接口在 ${jump(parent.id,parent.name,'interfaces')} 下管理。</p>`:''),
      target('interfaces','','接口管理')) +
      panel('跨对象连接', !c.links?quiet('接口清单未能读取。'):fallback(segments,'没有本对象端口参与的跨对象连接。',x=>
        row(endpoint(x.from)+' → '+endpoint(x.to),`<small>${esc(x.id)} · ${esc(x.note)}</small>`,badge(text(x.status))))) +
      panel('对象依赖',fallback(c.t.dependencies,'无直接依赖记录。',x=>row(esc(x.source_id)+' → '+esc(x.target_id),quiet(x.edge_type),badge(text(x.status)))));
  }
  function revisionPanel(c) {
    const candidate=c.revs.find(v=>v.status==='candidate');
    const active=c.revs.find(v=>v.status==='current');
    const id=esc(c.o.id);
    const trail=fallback(c.revs,'暂无修订。',r=>row(`#${esc(r.revision_no)}　${esc(r.name)}`,
      `<p>${esc(r.summary)}</p><small>${esc(r.id)} · ${esc(r.status)}</small>` +
      (Object.keys(r.attributes||{}).length?historySection('属性',`<pre>${esc(JSON.stringify(r.attributes,null,2))}</pre>`):''),badge(text(r.status),r.status==='current'?'green':'orange')));
    const form=candidate?`<form class="form" data-action="review-object-revision" data-object="${id}" data-revision="${esc(candidate.id)}">
        <label class="field">核验结论<select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></label>
        <label class="field">说明<input name="note" maxlength="2000"></label>
        <div class="actions"><button type="submit" class="primary">提交核验</button></div>
      </form>`:`<form class="form" data-action="add-object-revision" data-object="${id}">
        <label class="field">名称<input name="name" maxlength="200" placeholder="沿用当前名称"></label>
        <label class="field">摘要<textarea name="summary" maxlength="2000"></textarea></label>
        <label class="field">属性 JSON<textarea name="attributes">${esc(JSON.stringify(active?.attributes||{},null,2))}</textarea></label>
        <div class="actions"><button type="submit">新增候选修订</button></div>
      </form>`;
    return `<div class="ob-grid"><div>${panel('修订历史',trail)}
      ${panel('相关变更',recordList(c,'changes','change','未找到与本对象关联的变更。'))}
      ${panel('影响评估',recordList(c,'impacts','change','无对象影响记录。'))}</div>
      <aside>${panel(candidate?'核验候选版':'提出修订',form)}</aside></div>`;
  }
  function layoutReference(c) {
    const art=c.concept;
    const focus=art?.groups.find(g=>g.object_id===c.o.id);
    if (!focus) return '';
    const [[x,y],[x1,y1]]=focus.bbox;
    const props=art.parameters_um;
    const detail=['squid','jja','jjb'].includes(focus.key);
    const fields=[
      ['单元',esc(focus.cell)],['图层 / 数据类型',esc(focus.layer)+' / '+esc(focus.datatype)],
      ['图形包围盒',esc(x1-x)+' × '+esc(y1-y)+' µm'],
      ['左下角坐标',esc(x)+'，'+esc(y)+' µm'],
    ];
    if (c.q1) fields.push(['XY 与 Q1 间隙',esc(props.xy_q1_gap_um)+' µm'],['R1 与 Q1 间隙',esc(props.r1_q1_gap_um)+' µm']);
    const pages=focus.pages.filter(n=>sheets.conceptPages().includes(n));
    const refs=pages.map(n=>`<a class="device-link" href="#sheets/${n}">原理图第 ${n} 页 ↗</a>`).join('');
    const note=detail?'结图形用于标记位置，包围盒尺寸不能用于提取结面积或临界电流。':'图中尺寸取自补绘假设。正式尺寸请核对工艺文件及交付版图。';
    return panel('补绘版图 · '+esc(art.revision),
      `<div class="ob-grid"><div class="dv-cad-board">${device.conceptSvg(art,focus,detail,'ob-geometry')}</div>
      <div><h4>${esc(art.topcell)}</h4>${fields.map(([k,v])=>line(k,v)).join('')}
      ${quiet(note)}${tools(refs)}</div></div>`,badge('概念参考 · 不可制版','orange'));
  }
  function showSection(c,tab) {
    const {o,t,d,guide:g,mat,canDevice,q1}=c;
    const params={object:o,revisions:c.revs,guide:g,reload:()=>ctx===c?select(o.id,currentTab):undefined};
    const matOwner=[...t.ancestors].reverse().find(a=>a.level===2);
    const rec=(...args)=>recordList(c,...args);
    const study=canDevice?deviceLink(o.id,'/trace','器件追溯'):'';
    const requirements=()=>panel('设计指标与证据',rec('requirements','requirement','尚未分配需求。'));
    switch(tab) {
    case 'overview':return overview(c);
    case 'materials':return c.legacy?quiet('当前服务尚未加载材料接口。'):mat?materials.render({...params,data:mat})+
      (matOwner?`<p class="ob-sub">模块用料单独登记　${jump(matOwner.id,matOwner.name+' · 查看用料','materials')}</p>`:''):quiet('无法读取用料与工艺记录。');
    case 'drawings':return panel('对象图纸',rec('drawings','drawing','暂无直接归属图纸。可登记已确认对象归属的图纸。'),
      tools(target('newDrawing',o.id,'新增图纸'),'<button data-guide="files">规范与模板</button>')) +
      panel('原理与测量图页',sheets.forObject(o.id)||quiet('暂无已核对原件的参考图页。'))+
      panel('设计交付与三维文件',rec('deliveries','delivery','尚无对象交付记录。'),target('newDelivery',o.id,'新增交付'))+
      (q1&&g?.files.some(x=>x.id==='q1-png')?panel('Q1 评审样图',quiet('与受控图纸分开管理，不作制版或接线依据。'),
        tools(guideLink('q1-png','查看样图'),guideLink('q1-dxf','下载 DXF','download'))):'');
    case 'layout':return panel('版图文件与几何定位',rec('geometry','delivery','未登记本对象的正式几何或定位。概念补绘单独查阅。'),
      tools(canDevice?deviceLink(o.id,'/layout','查看版图与定位'):'',target('newDelivery',o.id,'登记交付')))+layoutReference(c)+
      (q1?panel('几何到能谱',tools(deviceLink(o.id,'/layout-check','CAD 复核'),deviceLink(o.id,'/field','电场与电容提取'),deviceLink(o.id,'/design','能谱预测'))):'');
    case 'parameters':return panel('对象参数',rec('parameters','parameter','暂无该对象的参数记录。登记时注明单位、来源和工作点。'),
      canDevice?deviceLink(o.id,'/parameters','器件参数'):target('parameter','','参数字典')) + requirements()+
      panel('当前修订属性',fallback(Object.entries(c.revs.find(x=>x.status==='current')?.attributes||{}),'暂无自定义属性。',([k,v])=>line(esc(k),plain(v))));
    case 'simulation':return panel('模型合同',fallback(t.model_contracts,'尚未登记模型合同。',v=>row(esc(v.name),
      `<p>${esc(v.outputs.map(x=>x.name).join(' · '))}</p><small>${esc(v.id)} · ${text(v.calibration_status)}</small>`,target('contract',v.id,'查看合同'))),study)+
      panel('仿真运行',rec('simulations','simulation','尚无直属仿真运行。'),
      q1?tools(deviceLink(o.id,'/field','场求解'),deviceLink(o.id,'/studies','场报告'),deviceLink(o.id,'/design','扫描与反向设计')):'');
    case 'interfaces':return interfaces(c);
    case 'evidence':return panel('测次与样品',rec('measurements','measurement','暂无本对象测次。')+
      historySection('关联样品',rec('samples',null,'无关联样品。')),
      tools(q1?'<a class="device-link" href="#rabi">Rabi 复算与导入 ↗</a>':'',q1?target('intake','','导入 Q1 频谱'):target('measurements','','测次管理'))) +
      requirements() + (c.check ? checks.render({...params,data:c.check}) : quiet('预审记录暂不可用。'));
    case 'revisions':return revisionPanel(c);
    }
  }

  async function picture(c) {
    const img=$('ob-figure');
    if (!img) return;
    try {
      const sample=c.q1 && c.guide?.files.find(x=>x.id==='q1-png' && x.preview_url);
      const book=sheets.book();
      const blob=sample?await guide.readFile(sample,'preview'):
        await (await fetchResponse('/drawings/'+encode(book.drawing_id)+'/revisions/'+encode(book.revision_id)+'/preview?page='+c.pages[0].page)).blob();
      if(ctx!==c || !img.isConnected) return;
      url=URL.createObjectURL(blob);
      img.src=url;
    } catch {
      if (img.isConnected) img.replaceWith('预览不可用，点击查看图页');
    }
  }
  function paint(c,tab) {
    materials.reset();
    checks.reset();
    if (url) URL.revokeObjectURL(url);
    url=null;
    currentTab=tab;
    const {o,t}=c;
    const rev=o.current_revision_id;
    const crumb=t.ancestors.map(a=>jump(a.id,a.name)).concat(esc(o.name)).join(' <span> / </span> ');
    const level='L'+o.level;
    const preview=c.preview;
    const scope=preview?'<div class="ob-banner">本机预览 · 当前使用独立数据库副本。填写和修改的内容不会同步至原服务。</div>':
      c.legacy?'<div class="ob-banner">当前服务使用旧版接口。材料、出图预审及规范库需加载新版工程服务后使用。</div>':'';
    const files=c.legacy?'':`<button type="button" data-guide="levels" data-level="${level}">出图要求</button>`;
    const tabBar=Object.entries(sections).map(([key,label])=>
      `<button type="button" data-ob-tab="${key}" aria-pressed="${key===tab}">${label}</button>`).join('');
    host.innerHTML=`${scope}<section class="ob-head"><div class="ob-path">${crumb}</div>
      <div class="ob-heading"><div><h1>${esc(o.name)}</h1>${badge(level+' · '+o.kind,'blue')} ${badge(text(o.lifecycle_status))}</div>
        ${tools(files,'<button type="button" id="ob-export">导出档案</button>',device.link(o.id))}</div>
      <div class="ob-meta row"><b>${esc(o.id)}</b><span>当前修订　${esc(rev||'暂无')}</span>
        <span>配置　${esc(o.configuration_id||'待登记')}</span>
        ${o.definition_id ? `<span>定义　${esc(o.definition_id)}</span>`:''}
        <span title="仅检查已登记的图纸当前版及测次原件索引">来源链　${!t.provenance.complete?`缺 ${t.provenance.missing.length} 项`:t.measurements.length||t.drawings.some(x=>x.current_revision_id)?'索引未见缺件':'尚无直接依据'}</span></div>
      <nav aria-label="对象档案分区">${tabBar}</nav></section>
      ${c.errors.map(x=>`<div class="notice">${esc(x)}</div>`).join('')}
      <div id="ob-body"></div>`;
    $('ob-body').innerHTML=showSection(c,tab);
    if (location.hash!==nav(o.id,tab)) history.replaceState(null,'',nav(o.id,tab));
    picture(c);
  }
  function exportCurrent(c) {
    const {t,revs,d,pages,mat,check,links,errors}=c;
    const ids=new Set(t.ports.map(p=>p.id));
    const payload={preview_database:c.preview, legacy_view:c.legacy, schema:'qubitatlas.object-dossier/1',project_id:state.project,exported_at:new Date().toISOString(),
      scope:'对象关联记录。演示、参考和候选项均保留原标记。此导出不构成验收或放行。', errors,
      concept_reference:c.concept?{status:'concept',revision:c.concept.revision,topcell:c.concept.topcell,
        unit:c.concept.unit,groups:c.concept.groups.filter(v=>v.object_id===t.object.id)}:null,
      object:t.object, ancestors:t.ancestors,children:t.children,revisions:revs,ports:t.ports,contracts:t.model_contracts,
      dependencies:t.dependencies,connections:links?.connections.filter(x=>[x.from,x.to].some(p=>ids.has(p?.port_id))),
      drawings_reference:pages.length?{book:sheets.book(),pages}:null,dossier:d,
      material_records:mat?{revision_id:mat.revision_id,items:mat.items,history:mat.history}:null,prechecks:check};
    const a=document.createElement('a');
    a.download=t.object.id+'-工程档案.json';
    a.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}));
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  // Static files can update before a running API worker is restarted. Keep
  // previously available trace data accessible without inventing new records.
  let capabilities;
  function hasDossier() {
    return capabilities ||= fetch('/openapi.json').then(r=>r.ok?r.json():null)
      .then(spec=>!spec || Boolean(spec.paths?.['/v1/objects/{object_id}/dossier'])).catch(()=>true);
  }
  async function oldTrace(t,query) {
    const [deliveries,requirements]=await Promise.all([api('/design-deliveries'+query),api('/requirements'+query)]);
    const local=v=>v.object_id===t.object.id;
    const render=(r,title,detail)=>({id:r.id,status:r.status,evidence_kind:r.evidence_kind||'unknown',title,detail});
    return {
      drawings:t.drawings.map(x=>render(x,x.title,x.number)),
      deliveries:deliveries.items.filter(local).map(x=>render(x,x.name,x.current_revision_id||'无当前修订')),
      requirements:requirements.items.filter(x=>x.owner_object_id===t.object.id).map(x=>render(x,x.title,x.source_ref)),
      measurements:t.measurements.map(x=>render(x,x.kind,[x.sample_id,x.measured_at,x.reference_plane].join(' · '))),
      simulations:t.simulations.map(x=>render(x,x.kind,x.solver+' '+x.solver_version)),
      geometry:[],parameters:[],changes:[],impacts:[],samples:[],
      notice:'当前为兼容视图，未加载的参数与变更请在对应工作台查看。'
    };
  }
  async function select(id,tab='overview') {
    clear();
    if(state.view!=='objects') return;
    if(!state.objects.some(a=>a.id===id)) {
      state.selectedObject=null;
      tree();
      host.innerHTML=quiet(id?'本项目没有该对象，请从产品结构重新选择。':'暂无工程对象。');
      return;
    }
    const n=seq;
    state.selectedObject=id;
    tree(true);
    host.innerHTML='<div class="ob-wait">正在核对对象资料…</div>';
    try {
      const path='/objects/'+encode(id), query='?project_id='+encode(state.project);
      const errors=[];
      const optional=(name,promise)=>promise.catch(e=>{errors.push(name+'读取失败 · '+e.message);return null;});
      const [t,rev,links]=await Promise.all([
        api(path+'/trace'),api(path+'/revisions'),optional('接口',api('/interfaces'+query)),sheets.load()
      ]);
      if (n!==seq || state.view!=='objects') return;
      const legacy=!t.object.configuration_id && !(await hasDossier());
      const preview=state.previewCopy || (!legacy && !t.object.configuration_id && location.hostname==='127.0.0.1' && location.port==='8788');
      if (!t.object.configuration_id) {
        const detail=await api(path);
        t.object.configuration_id=detail.object.configuration_id;
      }
      if (n!==seq || state.view!=='objects') return;
      const [d,mat,check,refs]=legacy ? [await oldTrace(t,query),null,null,null] : await Promise.all([
        api(path+'/dossier'+query),optional('材料',api(path+'/materials'+query)),
        optional('预审',api(path+'/drawing-checks'+query)),optional('规范库',guide.load())
      ]);
      if (n!==seq || state.view!=='objects') return;
      // Older previews also listed measurement CAD alongside actual geometry.
      d.geometry=d.geometry.filter(file=>!['dxf','dwg'].includes(file.role));
      const validDevice=Boolean(device.link(id));
      let concept=null;
      if (validDevice && sheets.conceptPages().length) {
        const a=await optional('概念版图',api('/device/concept/manifest'+query));
        if (n!==seq || state.view!=='objects') return;
        if (a?.status==='concept' && a.revision==='A01' && a.unit==='µm' &&
            a.sources?.pdf?.sha256===sheets.book()?.sha256 && Array.isArray(a.groups)) concept=a;
      }
      ctx={o:t.object,t,d,preview,legacy,revs:rev.items,mat,check,concept,links,errors,guide:refs,pages:sheets.pagesFor(id),canDevice:validDevice,
        q1:validDevice && id==='OBJ-Q1'};
      paint(ctx,tab);
    } catch (err) {
      if(n!==seq) return;
      host.innerHTML=quiet('无法读取工程对象 · '+err.message);
      toast(err.message,true);
    }
  }
  function initial() {
    const route=routeInfo();
    const fallbackId=[state.selectedObject,'OBJ-Q1'].find(id=>state.objects.some(x=>x.id===id))||state.objects[0]?.id;
    return select(route.id||fallbackId,route.tab||'overview');
  }
  host.addEventListener('click',async e=>{
    const b=e.target.closest('button');
    if(!ctx||!b)return;
    const v=b.dataset;
    try {
      if (v.obTab) {
        paint(ctx,v.obTab);
        if (b.hasAttribute('data-ob-checks') && $('oc-root')) $('oc-root').scrollIntoView({block:'start'});
        else if (host.getBoundingClientRect().top<0) host.scrollIntoView({block:'start'});
      } else if (v.obJump) {
        $('ob-find').value='';
        await select(v.obJump, b.dataset.obSection || 'overview');
      }
      else if (v.obOpen) await openTarget(v.obOpen,v.obId);
      else if (b.id==='ob-export') exportCurrent(ctx);
    } catch (err) {toast(err.message,true);}
  });
  return {select,initial,clear,tree,reset,routed};
};
