'use strict';

window.archiveQubitStudy = async (button, post, request, sha256, live, toast, queue=false) => {
  if (!live() || button.disabled || button.dataset.running) return;
  const label = button.textContent;
  button.dataset.running = '1';
  button.disabled = true;
  button.textContent = queue ? '提交中…' : '重算核对中…';
  try {
    const saved = await post(queue ? '/study-jobs' : '/studies', {request, sha256});
    if (queue) {
      if (live()) toast('任务 ' + saved.id + '，可在研究归档中执行或查看进度。');
      return;
    }
    if (live()) toast((saved.created ? '已归档 ' : '已有相同归档 ') + sha256.slice(0,12) + '，可在研究归档中查看。');
  } catch (err) {
    if (live()) toast('归档未完成。' + err.message, true);
  } finally {
    delete button.dataset.running;
    button.textContent = label;
    button.disabled = button.parentElement.querySelector('[id$="-json"]').disabled;
  }
};

window.mountQubitStudies = async function ({host, get, post, api, apiPost, esc, fetchResponse, saveBlob, active, useValue, toReview}) {
  const fmt = (n, i=5) => Number.isFinite(n) ? String(+n.toFixed(i)) : '—';
  const id = key => host.querySelector('#qs-' + key);
  const anchor = '#device/OBJ-Q1/';
  let records, fields, selected, seq=0, ticket=0, currentValue;
  const terms = {grounded:'两端接地', floating_r1:'R1 浮置', floating_both:'两端浮置'};
  const keys = {r1_q1_gap_um:'R1–Q1 间隙 (µm)', xy_q1_gap_um:'XY–Q1 间隙 (µm)',
    q1_arm_pct:'岛臂宽度 (%)', r1_width_um:'R1 线宽 (µm)', grid:'网格', epsilon_r:'相对介电常数',
    lid_um:'顶盖高度 (µm)', substrate_um:'基片厚度 (µm)', ic1_na:'JJ-A (nA)',ic2_na:'JJ-B (nA)',
    flux_phi0:'外磁通比',junction_ff:'两结附加电容 (fF)',termination:'端接',source:'几何来源',
    gds_sha256:'GDS 摘要',sha256:'文件摘要',file_id:'文件号',layers:'图层',solver:'求解器'};
  const desc = item => item.kind === 'field'
    ? (item.geometry?.source === 'a01' ? 'A01 补绘 · 臂宽 ' + item.geometry.q1_arm_pct + '%' :
        item.geometry?.filename || '场报告') + ' · ' + (item.mesh?.grid || '—') + '²'
    : '参数设计 · ' + ({example:'示例',manual:'手填',records:'记录'}[item.request?.mode] || '历史');
  const brief = r => desc(r) + ' · ' + fmt(r.inputs?.capacitance_ff,3)+' fF · ' + (r.report_sha256||r.id).slice(0,10);
  const text = v => esc(typeof v==='object' ? JSON.stringify(v) : (terms[v]||v|| (v===0?'0':'—')));
  const circuitKeys=['ic1_na','ic2_na','flux_phi0','junction_ff'];
  function circuitForm(c) {
    return `<details id="qs-circuit"><summary>沿用场解，调整端接、结参数或磁通</summary>
      <p>锁定原版图、叠层和粗细网格，只重算电容折算与能谱。保存前将独立重算场解，核对预览摘要。</p>
      <form><div class="qs-inputs">${circuitKeys.map(k=>'<label>'+esc(keys[k])+
        '<input type="number" step="any" required name="'+k+'" value="'+esc(c[k])+'"></label>').join('')}
      <label>端接<select name="termination">${Object.entries(terms).map(([k,name])=>
        '<option value="'+k+'" '+(k===c.termination?'selected':'')+'>'+name+'</option>').join('')}</select></label></div>
      <button id="qs-calculate">用已存矩阵试算</button></form><div id="qs-preview"></div></details>`;
  }
  host.innerHTML = `<div class="qs-view">
    <header class="dv-bar dv-header"><div><div class="overview-eyebrow">SQ-01 / Q1</div>
    <h1>研究归档与版本对比</h1></div><div class="dv-actions">
    <a href="#device/OBJ-Q1">器件参数</a><a href="${anchor}field">版图场求解</a>
    <a href="${anchor}design">参数设计</a><a href="${anchor}readiness">资料核查</a>
    <button id="qs-refresh">刷新</button></div></header>
    <p class="dv-note">可以直接归档，也可加入队列后由工作进程或在此页执行。确认提取值需要独立审核，不能代替实测标定。</p>
    <p role="status" id="qs-state"></p>
    <section class="panel" id="qs-queue" hidden></section>
    <section class="qs-grid"><section class="panel" id="qs-list"></section>
    <section class="panel" id="qs-detail"></section></section>
    <section class="panel" id="qs-compare" hidden></section>
    <section class="panel" id="qs-releases"></section></div>`;

  async function releases(n, user) {
    const box=id('releases');
    const eligible=fields.filter(r=>r.adoption?.active && r.adoption.status==='confirmed' &&
      !r.stale_reasons.length && !r.blockers?.length);
    try {
      const [list, drawings]=await Promise.all([get('/study-releases'),
        eligible.length ? api('/drawing-releases?project_id=PRJ-SQ01&status=published') : {items:[]}]);
      if(!active()||n!==seq)return;
      const status={pending_sign:'待签发',published:'已发布',withdrawn:'已撤回或退回'};
      box.innerHTML='<h2>场报告发布清单</h2>'+
        '<p class="dv-note">需要独立复核的交付版图电容、已签发的图纸及其冻结输入基线。送审、签发和取包需项目授权。报告仅说明计算条件下的结果。</p>'+
        (eligible.length && drawings.items.length ?
        '<form id="qs-submit"><label>已复核的场报告<select name="study">'+
          eligible.map((r,i)=>'<option value="'+i+'">'+esc(brief(r))+'</option>').join('')+
        '</select></label><label>图纸 · 精确修订 · 基线<select name="drawing">'+
          drawings.items.map(r=>'<option value="'+esc(r.id)+'">'+esc([r.drawing_id,r.source_revision_id,r.input_baseline_id].join(' · '))+'</option>').join('')+
        '</select></label><label>适用范围与送审依据<input required name="note" maxlength="1200"></label>'+
        '<button type="submit">提交独立审核</button></form>':
        '<p>当前缺少'+(eligible.length?'已发布的图纸':'已确认可用的交付版图电容')+'。</p>')+
        list.items.map((row,i)=>{
          const pending=row.status==='pending_sign';
          const independent=![row.submitted_by,row.evidence?.field_owner,row.evidence?.adopted_by].includes(user.principal);
          return '<details><summary>'+esc(status[row.status])+'　'+esc(row.id)+'　'+esc(row.evidence?.drawing_number||'')+'</summary>'+
          (row.problem?'<div class="notice">'+esc(row.problem)+'</div>':'')+
          '<pre>'+esc(JSON.stringify(row,null,2))+'</pre>'+
          (row.approved_by?'<button data-package="'+i+'">下载复算包</button>':'')+
          (user.reviewer && row.status!=='withdrawn'?
          '<form data-row="'+i+'"><label>复核结论或处置原因<input required name="note" maxlength="1200"></label>'+
          (pending && independent && !row.problem?'<button value="publish">签发报告</button>':'')+
          (pending?'<button value="return">退回</button>':'<button value="withdraw">撤回发布</button>')+'</form>':'')+'</details>';
        }).join('');
      box.onsubmit=e=>{
        e.preventDefault();
        const form=e.target, note=form.elements.note.value;
        perform(async()=>{
          if(form.id==='qs-submit'){
            const r=eligible[form.elements.study.value];
            await post('/study-releases',{study_id:r.id,drawing_release_id:form.elements.drawing.value,sha256:r.report_sha256,note});
          }else{
            const r=list.items[form.dataset.row];
            await post('/study-releases/'+r.id+'/'+e.submitter.value,{sha256:r.sha256,note});
          }
          await load(selected?.id);
        });
      };
      box.onclick=e=>{
        const b=e.target.closest('button[data-package]');
        if(!b)return;
        perform(async()=>{
          const r=list.items[b.dataset.package];
          const response=await fetchResponse('/device/study-releases/'+encodeURIComponent(r.id)+'/package?project_id=PRJ-SQ01');
          if(active())saveBlob(await response.blob(),r.id+'-'+r.status+'.zip');
        });
      };
    }catch(err){if(active()&&n===seq)box.textContent='发布清单暂不可用。'+err.message;}
  }

  async function queue(n) {
    const box=id('queue');
    try {
      const jobs=(await api('/jobs?project_id=PRJ-SQ01')).items.filter(j=>j.type==='study_archive');
      if(!active()||n!==seq)return;
      const labels={queued:'排队中',running:'运行中',completed:'已完成',failed:'失败',cancelled:'已取消',blocked:'受阻'};
      box.hidden=!jobs.length;
      box.innerHTML='<h2>归档队列</h2>'+jobs.map((j,i)=>{
        const button=(action,title)=>'<button data-index="'+i+'" data-action="'+action+'">'+title+'</button>';
        return '<div class="dv-actions"><b>'+esc(labels[j.status]||j.status)+'</b><code>'+esc(j.id)+'</code>'+
        '<span>'+esc((j.input_sha256||'').slice(0,12))+'</span>'+
        (j.status==='queued'?button('run','立即执行'):'')+
        (['queued','running','blocked'].includes(j.status)?button('cancel','取消'):'')+
        (['failed','blocked'].includes(j.status)?button('retry','重试'):'')+
        (j.parameters?.study_id?button('show','查看报告'):'')+
        (j.error_message?'<span>'+esc(j.error_message)+'</span>':'')+'</div>';
      }).join('');
      box.onclick=async e=>{
        const button=e.target.closest('[data-action]');
        if(!button||button.disabled||n!==seq)return;
        button.disabled=true;
        const job=jobs[button.dataset.index], action=button.dataset.action;
        const path='/jobs/'+encodeURIComponent(job.id)+'/';
        id('state').textContent='';
        try {
          if(action==='show') return await load(job.parameters.study_id);
          if(action==='run') {
            await apiPost(path+'claim');
            if(active()) queue(n);
            await apiPost(path+'execute-study');
          } else await apiPost(path+action);
          if(active()) await load(selected?.id);
        } catch(err) {
          if(active()) {id('state').textContent=err.message; await queue(seq);}
        }
      };
    } catch(err) {
      if(active()&&n===seq){box.hidden=false;box.textContent='队列暂不可用。'+err.message;}
    }
  }

  async function load(focus) {
    const n=++seq;
    queue(n);
    const data=await get('/studies');
    if (!active() || n!==seq) return;
    records=data.items;
    fields=records.filter(r=>r.kind==='field' && r.report_sha256);
    releases(n,data);
    currentValue=fields.find(r=>r.adoption?.status==='confirmed' && r.adoption.active)?.adoption.id;
    id('list').innerHTML='<h2>已归档 · '+records.length+'</h2>'+records.map((r,i)=>
      `<button type="button" data-qs-item="${i}"><b>${esc(desc(r))}</b>
      <span>${fmt(r.inputs?.capacitance_ff,3)} fF　${fmt(r.spectrum?.f01_ghz,5)} GHz</span>
      <small>${esc((r.report_sha256||r.id).slice(0,12))} · ${r.stale_reasons.length?'来源变化':r.adoption?.withdrawal?'已撤销':r.adoption?.active===false?'已替换':r.adoption?({candidate:'待复核',confirmed:'已确认',rejected:'已拒绝'}[r.adoption.status]):'已存档'}</small></button>`).join('');
    function detail(r) {
      selected=r;
      id('list').querySelectorAll('button').forEach((b,i)=>b.setAttribute('aria-pressed',records[i]===r));
      const g=r.geometry, c=r.request?.circuit, m=r.mesh, med=r.request?.medium;
      const a=r.adoption, valid=!r.stale_reasons.length, blockers=r.blockers || [];
      const canReview=a && a.status==='candidate' && data.reviewer;
      const canApprove=canReview && valid && !blockers.length && ![a.created_by,r.created_by].includes(data.principal);
      id('detail').innerHTML=`<h2>${esc(desc(r))}</h2>
        <div class="dv-note">${esc(r.created_at)} · ${esc(r.created_by)} · 未标定</div>
        <div class="qs-metrics"><span>总电容 <b>${fmt(r.inputs?.capacitance_ff)} fF</b></span>
        <span>f₀₁ <b>${fmt(r.spectrum?.f01_ghz,7)} GHz</b></span>
        <span>非谐性 <b>${fmt(r.spectrum?.anharmonicity_mhz,4)} MHz</b></span></div>
        ${g?`<p>${esc(g.external_revision||g.revision)} · ${esc(g.topcell)} · ${esc(terms[c.termination])} · 结电容 ${fmt(c.junction_ff)} fF</p>
        <p>εᵣ ${fmt(med.epsilon_r)}　基片 ${fmt(med.substrate_um)} µm　顶盖 ${fmt(med.lid_um)} µm</p>
        <p>粗细网格差　CΣ ${fmt(m.delta_c_percent,3)}%　Q1–R1 ${fmt(m.delta_mutual_percent,3)}%　f₀₁ ${fmt(m.delta_f_mhz,3)} MHz</p>
        <table class="qs-table"><caption>Maxwell 电容矩阵 (fF)</caption><thead><tr><th></th><th>Q1</th><th>R1</th><th>XY</th></tr></thead>
        <tbody>${r.matrix_ff.map((row,i)=>'<tr><th>'+['Q1','R1','XY'][i]+'</th>'+row.map(x=>'<td>'+fmt(x,5)+'</td>').join('')+'</tr>').join('')}</tbody></table>`:
        r.field_id?`<button id="qs-parent">查看关联场报告</button>`:''}
        ${g&&valid&&m.delta_c_percent!=null?circuitForm(c):''}
        <details><summary>输入、修订与摘要</summary><pre>${esc(JSON.stringify({id:r.id,sha256:r.report_sha256,artifact:r.artifact_sha256,
          objects:r.objects,solver:r.solver_version,geometry:g,request:r.request,adoption:a},null,2))}</pre></details>
        ${[...r.stale_reasons,...blockers].map(x=>'<div class="notice">'+esc(x)+'</div>').join('')}
        <div class="dv-actions">
        <button id="qs-report">下载原始报告</button>
        ${g&&valid?'<button id="qs-review">复核网格与边界</button>':''}
        ${g&&valid&&r.can_transfer&&!a?'<button class="primary" id="qs-adopt">登记为候选 CΣ</button>':''}
        ${a&&valid&&a.active&&a.status!=='rejected'?'<button id="qs-use">选入 Q1 试算</button>':''}
        </div>
        ${a?`<p>参数 ${esc(a.id)} · ${esc(a.active?({confirmed:'已确认',candidate:'待复核',rejected:'已拒绝'}[a.status]):a.withdrawal?'已撤销 · '+a.withdrawal.note:'已替换')}${a.note?' · '+esc(a.note):''}</p>`:''}
        ${a?.active && a.status==='confirmed' && data.reviewer && ![a.created_by,r.created_by].includes(data.principal)?
          '<form id="qs-retire"><label>撤销原因，关联仿真将标记过期<input required maxlength="1200" name="note"></label><button>撤销采纳</button></form>':''}
        ${canReview?`<form id="qs-form"><label>复核依据<input name="note" maxlength="1200" required></label>
        ${canApprove&&currentValue?`<label><input type="checkbox" id="qs-replace"> 确认替换 ${esc(currentValue)}，旧值及其仿真将标记过期</label>`:''}
        <div class="dv-actions"><button id="qs-approve" value="confirmed" ${canApprove?'':'disabled'}>确认提取值</button>
        <button value="rejected">拒绝</button></div></form>`:''}`;
      if(id('use')) id('use').onclick=()=>useValue(a.id);
      if(id('circuit')) {
        const form=id('circuit').querySelector('form');
        form.oninput=()=>id('preview').replaceChildren();
        form.onsubmit=e=>{
          e.preventDefault();
          perform(async()=>{
            const circuit=Object.fromEntries(circuitKeys.map(k=>[k,form.elements[k].valueAsNumber]));
            circuit.termination=form.elements.termination.value;
            const prev=await post('/studies/'+r.id+'/circuit',{sha256:r.report_sha256,circuit});
            if(!active()||selected!==r)return;
            const en=prev.energy, sp=en.spectrum, f0=r.spectrum?.f01_ghz;
            id('preview').innerHTML='<p>CΣ '+fmt(en.capacitance_ff)+' fF　f₀₁ '+fmt(sp?.f01_ghz,7)+
              ' GHz　α '+fmt(sp?.anharmonicity_mhz)+' MHz　频移 '+fmt(sp&&f0?(sp.f01_ghz-f0)*1000:null,4)+
              ' MHz　粗细网格差 '+fmt(prev.delta_f_mhz,4)+' MHz</p>'+
              prev.warnings.map(x=>'<p class="dv-note">'+esc(x)+'</p>').join('')+
              (prev.sha256!==r.report_sha256?'<button id="qs-resolve">重算核对并另存</button>':'<p>输入未改变。</p>');
            if(id('resolve')) id('resolve').onclick=()=>perform(async()=>{
              const saved=await post('/studies',{request:prev.request,sha256:prev.sha256});
              if(active())await load(saved.id);
            });
          });
        };
      }
      if(id('retire')) id('retire').onsubmit=e=>{
        e.preventDefault();
        perform(async()=>{
          await post('/studies/'+r.id+'/withdraw',{sha256:r.report_sha256,note:e.target.elements.note.value});
          await load(r.id);
        });
      };
      if(id('review')) id('review').onclick=()=>toReview(r.request);
      if(id('parent')) id('parent').onclick=()=>{
        const parent=records.find(i=>i.id===r.field_id);
        if(parent)detail(parent);
        else id('state').textContent='关联场报告不可用，请核对归档。';
      };
      id('report').onclick=()=>perform(async()=>{
        const res=await fetchResponse('/device/studies/'+encodeURIComponent(r.id)+'?project_id=PRJ-SQ01');
        if(active()) saveBlob(await res.blob(),r.id+'.json');
      });
      if(id('adopt')) id('adopt').onclick=()=>perform(async()=>{
        await post('/studies/'+r.id+'/adopt',{sha256:r.report_sha256});
        await load(r.id);
        id('state').textContent='已登记未标定的候选电容，可选入 Q1 试算。';
      });
      if(id('form')) id('form').onsubmit=event=>{
        event.preventDefault();
        const status=event.submitter?.value;
        if(!status) return;
        perform(async()=>{
          if(status==='confirmed' && currentValue && !id('replace').checked) throw new Error('请核对将被替换的电容记录。');
          await post('/parameters/'+a.id+'/review',{status,note:id('form').elements.note.value,
            replaces:status==='confirmed'?currentValue:undefined});
          await load(r.id);
          id('state').textContent='复核结果已登记。';
        });
      };
    }
    id('list').onclick=event=>{
      const b=event.target.closest('[data-qs-item]');
      if(b)detail(records[Number(b.dataset.qsItem)]);
    };
    if(records.length)detail(records.find(r=>r.id===focus)||records[0]);
    else id('detail').innerHTML=`<h2>尚无研究归档</h2><p>在<a href="${anchor}field">版图场求解</a>完成试算后点击“重算并归档”。需要关联设计时，先保存作为基线的场报告。</p>`;
    const box=id('compare');
    box.hidden=fields.length<2;
    if(box.hidden)return;
    const selector=(name,choice)=>'<select id="qs-'+name+'">'+fields.map((r,i)=>
        '<option value="'+esc(r.id)+'" '+(i===choice?'selected':'')+'>'+esc(brief(r))+'</option>').join('')+'</select>';
    box.innerHTML='<h2>比较两份场报告</h2><div class="dv-actions"><label>基准 '+selector('before',1)+
      '</label><label>对照 '+selector('after',0)+'</label><button id="qs-diff">对比输入与结果</button></div><div id="qs-change"></div>';
    const clean=()=>{ticket++;id('change').replaceChildren();};
    id('before').onchange=id('after').onchange=clean;
    id('diff').onclick=()=>perform(async()=>{
      clean();
      const t=ticket;
      const diff=await get('/studies/diff',{before:id('before').value,after:id('after').value});
      if(!active()||n!==seq||t!==ticket)return;
      id('change').innerHTML=`<p>按输入变化需重算　<b>${esc(diff.recompute.join('、')||'无')}</b>　可沿用　${esc(diff.reuse.join('、')||'无')}</p>
        <p class="dv-note">比较仅说明已归档输入的差异。是否仍有效请核对各自的修订状态。</p>
        ${diff.changes.map(c=>'<div>'+esc(keys[c.key]||c.key)+'　'+text(c.old)+' → '+text(c.new)+'</div>').join('')}
        <table class="qs-table"><thead><tr><th>指标</th><th>基准</th><th>对照</th><th>变化</th></tr></thead><tbody>
        ${Object.entries(diff.before).map(([k,v])=>'<tr><th>'+esc(k)+'</th><td>'+fmt(v,7)+'</td><td>'+fmt(diff.after[k],7)+'</td><td>'+
          (v==null||diff.after[k]==null?'—':fmt(diff.after[k]-v,7))+'</td></tr>').join('')}</tbody></table>`;
    });
  }
  async function perform(fn) {
    if(!active()||host.inert)return;
    host.inert=true;
    id('state').textContent='';
    try{await fn();}catch(err){if(active())id('state').textContent=err.message;}
    finally{host.inert=false;}
  }
  id('refresh').onclick=()=>perform(()=>load(selected?.id));
  await perform(()=>load());
};
