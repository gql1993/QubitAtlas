'use strict';

// Preserve the exact source view (including uncommitted CAD inputs) while the
// review is open. Each request belongs to one mounted review, never a later one.
window.openCircuitBridge=function({sheet,api,apiPost,apiUpload,fetchResponse,esc,graph,message,
                                  source,body,reset,restore},options){
  const base='/drawing-edits/';
  const $=id=>sheet.querySelector('#cb-'+id);
  const da=id=>sheet.querySelector('#da-'+id);
  const modeName={source:'登记原图',preview:'图元试改',station:'AutoCAD 回传'};
  const short=s=>esc(s?.slice(0,12));
  const lines=items=>items?.length?'<ul>'+items.map(v=>'<li>'+esc(v)+'</li>').join('')+'</ul>':'';
  const saved=Array.from(sheet.childNodes),trigger=document.activeElement,scroll=sheet.scrollTop;
  let review,simulation,simulationBlob,highlight,showingBefore=false,history=false,busy=false;
  sheet.innerHTML=`<header><button id="cb-back">← 返回</button><div><b id="da-title">拓扑复核与建模</b>
    <small>${esc(source.filename)}　·　第 ${esc(source.page)} 页　·　${short(source.sha256)}</small></div>
    <button id="cb-history">模型档案</button><button id="cb-export" disabled>导出复核报告</button><button id="da-close">关闭</button></header>
    <div id="cb-main" class="da-grid"></div><div id="cb-library" hidden></div>
    <footer><span id="da-status" role="status"></span><small>当前图纸与参数不会自动改写</small></footer>`;
  sheet.scrollTop=0;
  const root=$('main');
  function back(){
    if(history&&!options.history&&!busy)return showHistory(false);
    sheet.replaceChildren(...saved);
    restore();
    trigger?.focus({preventScroll:true});
    sheet.scrollTop=scroll;
  }
  $('back').onclick=back;
  $('back').focus({preventScroll:true});
  da('close').onclick=reset;
  $('history').onclick=()=>showHistory(!history);
  $('export').onclick=()=>{
    const output=simulation||review;
    // Re-encoding a simulated model can change 20.0 to 20 and break replay.
    const blob=simulationBlob||new Blob([JSON.stringify(review,null,2)],{type:'application/json'});
    download(blob,(simulation?'model-':'review-')+short(output.model_sha256||output.vector_sha256)+'.json');
  };
  const download=(blob,name)=>{
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download='QA-'+name;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  };
  async function verify(blob,expected){
    if(!window.crypto?.subtle)return false;
    const hash=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
    const digest=Array.from(new Uint8Array(hash),v=>v.toString(16).padStart(2,'0')).join('');
    if(digest!==expected)throw new Error('文件 SHA-256 与记录不符，已停止下载。');
    return true;
  }
  async function run(status,operation,accept,locking=false){
    if(busy)return;
    message(status);
    busy=true;
    root.inert=$('library').inert=$('history').disabled=true;
    if(locking)$('back').disabled=da('close').disabled=true;
    try{
      const data=await operation();
      if(root.isConnected)accept(data);
    }catch(error){
      if(root.isConnected)message(error.message,true);
    }finally{
      busy=false;
      if(root.isConnected){
        root.inert=$('library').inert=$('history').disabled=false;
        if(locking)$('back').disabled=da('close').disabled=false;
      }
    }
  }
  function checkSource(value){
    if(value.source?.sha256!==source.sha256||value.source?.revision_id!==body.revision_id||
       value.source?.page!==body.page||value.fingerprint!==body.fingerprint)
      throw new Error('复核结果与当前修订、页码或设计条件不符，请重新识别。');
  }
  function station(){
    da('title').textContent='AutoCAD 工作站回传';
    const files=[
      ['task','改图任务','job-句柄.json','.json',16384,'16 KiB'],
      ['candidate','工作副本','candidate.dwg','.dwg',64*1024**2,'64 MiB'],
      ['review','回读凭据','candidate.dwg.review.json','.json',16*1024**2,'16 MiB']
    ];
    root.innerHTML=`<div class="cb-importer"><div><b>从可信工作站取回修改结果</b>
      <ol><li>导出图元清单，在图元编辑页载入清单，选取句柄并导出任务。</li>
      <li>在工作站复核任务，用原件执行任务并生成工作副本及回读凭据。</li>
      <li>在此选择同一次任务的三个文件。平台会核对原图及副本摘要、任务与图元，再比较端口连接。</li></ol>
      <details><summary>工作站命令示例</summary><pre>python scripts/dwg_station.py inspect --source trusted.dwg --output objects.json
python scripts/dwg_station.py apply --source trusted.dwg --task job-3E3.json --output candidate.dwg</pre>
      <small>请使用实际文件名和句柄。仅在已安装相应依赖且已启动 AutoCAD 的可信工作站运行。</small></details>
      <p class="cb-warn">回读凭据来自工作站。摘要和内容核对不能证明凭据来源，也不能代替原生 CAD 审图。</p>
      </div><form id="cb-files">${files.map(([key,title,name,ext,,limit])=>`
        <label>${title}<small>${name}　·　最大 ${limit}</small>
        <input id="cb-${key}" type="file" required accept="${ext}"></label>`).join('')}
        <button class="primary" id="cb-import">上传并核对拓扑</button>
        <small>提交至当前平台服务，不发送给云端模型。</small></form></div>`;
    message('请从同一工作站任务中选择三个文件。');
    $('files').onsubmit=e=>{
      e.preventDefault();
      const data=new FormData();
      for(const [k,v] of Object.entries(body))data.append(k,v);
      for(const [key,title,,ext,max,limit] of files){
        const file=$(key).files[0];
        if(!file?.size||file.size>max||!file.name.toLowerCase().endsWith(ext))
          return message(title+' 需要非空 '+ext+' 文件，最大 '+limit+'。',true);
        data.append(key,file);
      }
      run('正在核对工作站回传文件并重建连接…',()=>apiUpload(base+'station-return',data),mount);
    };
  }
  function delta(value){
    const d=value.diff,r=value.station_report;
    if(!d)return '';
    const task=value.intent,p=task?.parameters;
    const action=!p?'':task.action==='move'?'平移 ΔX '+p.dx+'、ΔY '+p.dy:
      task.action==='text'?'改为“'+p.text+'”':'半径改为 '+p.radius;
    const target=task?'句柄 '+task.handle+'　'+action:'';
    const check=!r?'':`<div class="cb-station">
      <strong>工作站回传自述 · ${esc(r.engine)} ${esc(r.version)}</strong>
      <div>投影 ${esc(r.projected_count)} / ${esc(r.entity_count)} 个图元　·　未覆盖 ${esc(r.omitted_count)}</div>
      <b>${r.trust==='dwg_crosscheck'?'已独立核对前后 DWG 的投影几何。':'未完整独立回读前后 DWG。'}
      ${r.simulation_ready?'仅供探索性试算。':'投影不完整，已停用建模。'}</b>
      ${r.omitted?.length?'<details><summary>查看未覆盖图元</summary>'+lines(r.omitted.map(x=>x.handle+' · '+x.type+' · '+x.reason))+'</details>':''}
      </div>`;
    const group=rows=>{
      const counts=new Map();
      for(const row of rows)counts.set(row,(counts.get(row)||0)+1);
      return lines([...counts].map(([label,n])=>n>1?label+'　× '+n:label));
    };
    return check+`<div class="cb-delta ${d.changed?'cb-warn':''}"><strong>${esc(target)}</strong><div>${esc(d.summary)}</div>
      ${d.added.length||d.removed.length?`<div class="cb-changes">
        ${d.removed.length?'<div><b>改前连接</b>'+group(d.removed)+'</div>':''}
        ${d.added.length?'<div><b>改后连接</b>'+group(d.added)+'</div>':''}</div>`:''}</div>`;
  }
  function mount(value){
    checkSource(value);
    review=value;
    $('export').disabled=false;
    da('title').textContent=modeName[value.mode]+' · 拓扑复核与建模';
    root.innerHTML=`<section><div id="da-toolbar"></div><div id="da-viewport"><div id="da-board"></div></div>
      <div id="cb-proof">${delta(value)}<div id="da-caption"></div>
      <small>${value.candidate_sha256?'副本 '+short(value.candidate_sha256)+'　·　':''}当前建模依据 ${short(value.vector_sha256)}</small>
      ${lines(value.warnings)}</div></section>
      <div id="cb-pane"><div class="cb-tabs"><button id="cb-ports">端口与连线</button>
      <button id="cb-build">电路建模 · ${value.discovery.candidates.length}</button></div>
      <aside id="da-aside"></aside><div id="cb-model"></div></div>`;
    $('ports').onclick=()=>tab(false);
    $('build').onclick=()=>{if(showingBefore)draw(false);tab(true);focusCandidate();};
    draw(false);
    setup();
    tab(true);
  }
  function tab(model){
    if(!model&&$('joint')?.parentElement.classList.contains('cb-exploring'))
      $('joint').querySelector('[data-view="diagram"]').click();
    $('ports').setAttribute('aria-pressed',String(!model));
    $('build').setAttribute('aria-pressed',String(model));
    da('aside').hidden=model;
    $('model').hidden=!model;
  }
  function draw(before){
    showingBefore=before;
    da('board').replaceChildren();
    da('board').removeAttribute('style');
    highlight=graph(before?review.before:review.result,true);
    const bar=da('toolbar');
    if(review.before){
      bar.insertAdjacentHTML('afterbegin',`<div class="cb-tabs">
        <button id="cb-before" aria-pressed="${before}">改前</button>
        <button id="cb-after" aria-pressed="${!before}">改后</button></div>`);
      $('before').onclick=()=>{draw(true);tab(false);};
      $('after').onclick=()=>{draw(false);tab(true);focusCandidate();};
    }
    bar.insertAdjacentHTML('beforeend','<span>'+esc(before?'原图':modeName[review.mode])+'</span>');
    da('network').addEventListener('click',e=>{
      if(e.target.closest('[data-net],[data-block]'))tab(false);
    });
    message(before?'正在查看改前拓扑。切换至改后拓扑可核对建模依据。':'选择子电路后核对橙色高亮的器件和网络。点击连线或器件查看端口。');
  }
  function chosen(){return review.discovery.candidates[Number($('choose')?.value)];}
  function focusCandidate(){if(chosen())highlight(chosen());}
  function setup(){
    const {candidates,warnings}=review.discovery;
    if(!candidates.length){
      $('model').innerHTML=`<b>未识别到支持的子电路</b>${lines(warnings)}
        <p>请检查电感与电容、两只结与电容是否分别共用两个端点。流程框图或端口不完整的图形不能直接建模。</p>
        <button id="cb-check">查看端口与待核项</button>`;
      $('check').onclick=()=>tab(false);
      return message('仍可比对拓扑或导出复核报告。请核实原图后重新分析。',true);
    }
    $('model').innerHTML=`<div id="cb-inputs"><label>子电路
      <select id="cb-choose">${candidates.map((c,i)=>`<option value="${i}">${esc(c.title)}</option>`).join('')}</select>
      </label><div id="cb-editor"></div></div><div id="cb-output" hidden></div>`;
    const pair=options.pair;
    const selected=pair?candidates.findIndex(c=>pair.components.length===c.components.length&&
      c.components.every(x=>pair.components.includes(x))):-1;
    const joint=candidates.findIndex(c=>c.kind==='coupled');
    $('choose').selectedIndex=selected>=0?selected:Math.max(0,joint);
    $('choose').onchange=edit;
    edit();
  }
  function edit(){
    const c=chosen(),warn=[...review.discovery.warnings,...c.warnings];
    const joint=c.kind==='coupled',boundary=joint?`<label>边界条件
      <select id="cb-boundary" required aria-describedby="cb-boundary-note">
        <option value="">请按实际电路选择边界</option>
        ${c.boundaries.map(b=>`<option value="${esc(b.key)}">${esc(b.label)}</option>`).join('')}
      </select>
      <small id="cb-boundary-note">仅凭连线无法确定外部负载。请核对示意图与工作条件。</small>
      </label>`:'';
    if(review.station_report?.trust==='inventory_only')
      warn.unshift('仅依工作站回读凭据建模，平台未能独立核对全部投影几何。请在原生 CAD 复核。');
    focusCandidate();
    $('editor').innerHTML=`<div class="cb-caption"><b>${esc(c.labels.join(' / '))}</b>
      ${joint?roleMap(c.roles):`<small>${esc(c.components.join(' · '))}　共接 ${esc(c.nets.join(' 和 '))}</small>`}</div>
      ${boundary}
      <div class="cb-row"><strong>${joint?'联合模型':c.kind==='squid'?'SQUID 单模':'并联 LC'}参数</strong>
      <button id="cb-example">填入示例值</button></div>
      <div id="cb-fields">${c.fields.map(f=>`<label>${esc(f.label)} / ${esc(f.unit)}
        <input type="number" step="any" min="${esc(f.min)}" max="${esc(f.max)}" id="cb-param-${esc(f.key)}"
          placeholder="${esc(f.min)} … ${esc(f.max)}" required></label>`).join('')}</div>
      ${joint?'<small>量子比特对地等效电容 Cq 不含 Crq。若已知的是总岛电容，请先确认其中包含的耦合项。</small>':''}
      <small id="cb-origin">请填写设计参数，或显式选择示例值。</small>
      <div class="cb-warn">${lines(warn)}</div>
      <label class="cb-consent"><input type="checkbox" id="cb-accept" ${joint?'disabled':''}>
        ${joint?'我已核对器件、耦合节点、参考地与端口边界，同意按上述条件试算。':'我已核对器件、两个端点及模型简化条件，同意按此子电路试算。'}</label>
      <button id="cb-simulate" class="primary" disabled>${joint?'生成矩阵并求联合能谱':'生成网表并试算'}</button>`;
    let example=false;
    const field=f=>$('param-'+f.key);
    const changed=()=>{
      $('accept').checked=false;
      $('simulate').disabled=true;
      $('origin').textContent=example?'示例参数，仅用于验证流程。':'手工输入，数值和来源需复核。';
    };
    $('fields').oninput=()=>{example=false;changed();};
    if(joint)$('boundary').onchange=()=>{
      const selected=c.boundaries.find(b=>b.key===$('boundary').value);
      $('boundary-note').textContent=selected?.description||'请根据端口与返回端的实际连接选择边界。';
      $('accept').disabled=!selected;
      $('accept').checked=false;
      $('simulate').disabled=true;
    };
    $('example').onclick=()=>{
      c.fields.forEach(f=>field(f).value=f.example);
      example=true;
      changed();
    };
    $('accept').onchange=()=>{$('simulate').disabled=!$('accept').checked;};
    $('simulate').onclick=()=>{
      if(!$('accept').checked||showingBefore)return;
      if(joint&&!$('boundary').reportValidity())return;
      for(const f of c.fields)if(!field(f).reportValidity())return;
      const parameters=Object.fromEntries(c.fields.map(f=>[f.key,field(f).valueAsNumber]));
      const selection={candidate_id:c.id,confirmed:true,origin:example?'example':'manual',parameters};
      if(joint)selection.boundary=$('boundary').value;
      const payload={...body,review_id:review.review_id,reviewed:true,selection};
      run(joint?'正在组装电容矩阵、对角化联合哈密顿量并核对收敛性…':'正在校核拓扑、建立等效网表并求解…',async()=>{
        const response=await fetchResponse(base+'circuit-simulate',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
        });
        const blob=await response.blob();
        return {blob,value:JSON.parse(await blob.text())};
      },({blob,value})=>{
        checkSource(value);
        if(value.review_id!==review.review_id||value.model?.candidate?.id!==c.id||!value.model_sha256)
          throw new Error('当前子电路与试算报告不匹配，请重新复核。');
        simulationBlob=blob;
        results(value);
      });
    };
  }
  const num=v=>Number.isFinite(v)?Number(v.toPrecision(6)):'—';
  function curve({points,x_label,y_label,x_unit,y_unit}){
    if(!points.length)return '';
    const x=points.map(p=>p.x),y=points.map(p=>p.y);
    const xmin=Math.min(...x),xmax=Math.max(...x),ymin=Math.min(...y),ymax=Math.max(...y);
    const X=v=>62+258*(v-xmin)/(xmax-xmin||1),Y=v=>144-122*(v-ymin)/(ymax-ymin||1);
    const label=x_label+' / '+x_unit+' → '+y_label+' / '+y_unit;
    const path=points.map(p=>X(p.x).toFixed(2)+','+Y(p.y).toFixed(2)).join(' ');
    return `<figure><figcaption>${esc(label)}</figcaption>
      <svg viewBox="0 0 340 172" role="img" aria-label="${esc(label)}">
        ${[0,.5,1].map(t=>{
          const a=xmin+t*(xmax-xmin),b=ymin+t*(ymax-ymin);
          return `<path d="M62 ${Y(b)}H320" stroke="#dce6ef"/>
            <text x="56" y="${Y(b)+4}" text-anchor="end">${num(b)}</text>
            <text x="${X(a)}" y="162" text-anchor="${t===1?'end':t===0?'start':'middle'}">${num(a)}</text>`;
        }).join('')}
        <polyline points="${path}" stroke="#047467" stroke-width="2.4" fill="none"/>
      </svg></figure>`;
  }
  // The current results and historical reports use the same calculation views.
  function roleMap({q,a,b,ground,port}){
    return `<small>量子比特 q · ${esc(q)}　谐振腔 r · ${esc(a)} − ${esc(b)}</small>
      <small>参考地 · ${esc(ground)}${port?'　外部端口 · '+esc(port):''}</small>`;
  }
  const weight=x=>Number.isFinite(x)?(x*100).toFixed(1)+'%':'—';
  function csv(name,rows){
    const quote=v=>{
      if(typeof v==='number')return String(v);
      const text=String(v??'');
      return '"'+(/^[\s]*[=+\-@]/.test(text)?"'":'')+text.replaceAll('"','""')+'"';
    };
    const bytes=rows.map(r=>r.map(quote).join(',')).join('\r\n');
    download(new Blob(['\ufeff',bytes,'\r\n'],{type:'text/csv;charset=utf-8'}),name+'.csv');
  }
  function matrixTable([key,title,names,values]){
    const max=Math.max(...values.flat().map(Math.abs))||1;
    return `<div class="cb-table"><table data-matrix="${key}">
      <caption>${esc(title)}</caption><thead><tr><th scope="col">节点</th>${names.map(n=>`<th scope="col">${esc(n)}</th>`).join('')}</tr></thead>
      <tbody>${values.map((row,i)=>`<tr><th scope="row">${esc(names[i])}</th>${row.map((n,j)=>{
        const color=n<0?'194,83,13':'5,126,114';
        return `<td title="${esc(names[i])} × ${esc(names[j])} = ${esc(n)}" style="background-color:rgba(${color},${n===0?0:.08+.17*Math.abs(n)/max})">${num(n)}</td>`;
      }).join('')}</tr>`).join('')}</tbody></table></div>`;
  }
  function capacitanceView(el,value){
    const {capacitance:c,roles}=value.model.model;
    const groups=[
      ['node','节点电容矩阵 C / fF',c.nodes,c.matrix_ff],
      ['effective','降阶矩阵 Cₑ / fF',c.effective_nodes,c.effective_ff],
      ['inverse','Cₑ⁻¹ / fF⁻¹',c.effective_nodes,c.inverse_per_ff],
    ];
    el.innerHTML=`<div class="cb-row"><h3>电容矩阵</h3><button data-csv="matrix">导出矩阵 CSV</button></div>
      <div>${roleMap(roles)}
      <small>矩阵省略参考节点 ${esc(c.reference)}。降阶时固定 ${esc(c.fixed_nodes.join('、'))}。${c.free_nodes.length?'零电荷约束节点 '+esc(c.free_nodes.join('、'))+'。':''}</small></div>
      ${matrixTable(groups[0])}
      <details><summary>查看各电容的节点贡献</summary>
        <div class="cb-table"><table><thead><tr><th>器件</th><th>端点</th><th>电容 / fF</th><th>关联向量</th></tr></thead>
        <tbody>${c.stamps.map(s=>`<tr><th scope="row">${esc(s.component)} · ${esc(s.parameter)}</th><td>${esc(s.nets.join(' ↔ '))}</td>
          <td>${num(s.value_ff)}</td><td>[${esc(s.incidence.join(', '))}]</td></tr>`).join('')}</tbody></table></div>
        <small>关联向量按矩阵中的节点顺序排列。将各电容乘以其关联向量的外积并求和得到节点矩阵。</small>
      </details>
      <div class="cb-caption"><strong>等效耦合电容　${num(c.coupling_ff)} fF</strong>
      <small>${esc(c.reduction)}</small></div>
      <div class="cb-reduced">${groups.slice(1).map(matrixTable).join('')}</div>
      <small>降阶矩阵行列式 ${num(c.determinant_ff2)} fF²　·　降阶核对最大残差 ${num(c.max_residual_ff)} fF</small>
      <small>单位按各表标题标注。正值为青色，负值为橙色，零值留白。可悬停查看原始精度。</small>`;
    el.querySelector('[data-csv]').onclick=()=>{
      const rows=[['model_sha256','boundary','matrix','unit','row','column','value']];
      for(const [key,,names,values] of groups){
        values.forEach((row,i)=>row.forEach((n,j)=>rows.push([value.model_sha256,value.selection.boundary,
          key,key==='inverse'?'1/fF':'fF',names[i],names[j],n])));
      }
      csv('capacitance-'+short(value.model_sha256),rows);
    };
  }
  function hamiltonianView(el,value){
    const {hamiltonian:h,result:r,convergence:k}=value.model.model;
    const coeffs=[
      ['充电能 EC / h',h.ec_ghz,'GHz'],['有效约瑟夫森能量 EJ / h',h.ej_eff_ghz,'GHz'],
      ['裸谐振频率',h.fr_ghz,'GHz'],['零点电荷',h.q_zpf_c,'C'],
      ['电荷耦合系数',h.coupling_ghz*1000,'MHz'],['跃迁矩阵元 |n₀₁|',h.n01,'']
    ];
    const basis=b=>`电荷截断 ±${esc(b.charge_cutoff)} · 量子比特 ${esc(b.transmon_levels)} 态 · 腔 ${esc(b.fock_levels)} 态`;
    const matrix=h.matrix;
    el.innerHTML=`<div class="cb-row"><h3>耦合哈密顿量 · Φ / Φ₀ = ${num(r.flux_phi0)}</h3>
      ${matrix?'<button data-csv="hamiltonian">导出哈密顿量 CSV</button>':''}</div>
      <pre>${h.equations.map(esc).join('\n')}</pre>
      ${matrix?`<small>工作点 H/h · ${esc(matrix.dimension)} × ${esc(matrix.dimension)} · ${esc(matrix.unit)}。CSV 仅列非零上三角项，行列从 0 起，按实对称关系补全下三角。${esc(matrix.reference)}</small>`:''}
      <dl>${coeffs.map(([name,n,unit])=>`<div><dt>${name}</dt><dd>${num(n)} ${unit}</dd></div>`).join('')}</dl>
      <div class="${k.passed?'cb-caption':'cb-warn'}"><strong>${k.passed?'截断收敛检查通过':'请检查基底截断'}
      · 最大偏差 ${num(k.max_delta_mhz)} MHz</strong>
      <small>容差 ${num(k.tolerance_mhz)} MHz · ${esc(k.points)} 个校核点</small>
      <small>计算　${basis(k.base)}</small><small>复算　${basis(k.expanded)}</small></div>
      <div class="cb-table"><table><caption>工作点联合能级与裸态权重</caption>
      <thead><tr><th>序号</th><th>宇称</th><th>相对基态 / GHz</th><th>|1,0⟩</th><th>|0,1⟩</th></tr></thead>
      <tbody>${r.levels.map(row=>`<tr><th scope="row">${esc(row.index)}</th>
        <td>${row.parity==='even'?'偶':row.parity==='odd'?'奇':'—'}</td>
        <td>${num(row.ghz)}</td><td>${weight(row.qubit_weight)}</td><td>${weight(row.resonator_weight)}</td></tr>`).join('')}</tbody>
      </table></div><small>两列权重为各本征态在量子比特与谐振腔单激发裸态上的投影概率。其他成分未列出，两列之和可能小于 100%。</small>
      <small>${esc(h.assignment)} ${esc(h.basis)}</small>`;
    if(matrix)el.querySelector('[data-csv]').onclick=()=>csv('hamiltonian-'+short(value.model_sha256),[
      ['model_sha256','i','j','basis_i','basis_j','h_over_h_ghz'],
      ...matrix.upper.map(([i,j,v])=>[value.model_sha256,i,j,matrix.basis[i],matrix.basis[j],v])]);
  }
  function spectrumView(el,value){
    const points=value.model.curve.points;
    const work=value.model.model.result.flux_phi0;
    const current=points.findIndex(p=>p.x===work);
    const closest=points.reduce((best,p,i)=>p.split_mhz<points[best].split_mhz?i:best,0);
    const branches=[['y','下支','#027467'],['upper','上支','#285fc0'],
      ['bare_q','裸量子比特','#b54f0f'],['bare_r','裸谐振腔','#8753a4']];
    const hasLevels=points.every(p=>p.levels_ghz?.length===8);
    const levels=['#596780','#027467','#285fc0','#b54f0f','#8753a4','#b43568','#218588','#936915']
      .map((color,i)=>[i,'E'+'₀₁₂₃₄₅₆₇'[i],color]);
    let series=branches;
    const frequency=(p,k)=>series===levels?p.levels_ghz[k]:p[k];
    el.innerHTML=`<div class="cb-row"><h3>联合跃迁频率 / GHz</h3>
      ${hasLevels?'<button data-action="levels" aria-pressed="false">查看最低 8 级</button>':''}
      <button data-csv="spectrum">导出能谱 CSV</button></div>
      <div class="cb-legend"></div>
      <svg class="cb-chart" role="img" aria-label="联合上下支与两条裸频率随磁通的变化"></svg>
      <input type="range" min="0" max="${points.length-1}" step="1" aria-label="选择扫描磁通点">
      <div class="cb-row"><strong>外磁通 Φ / Φ₀　<output></output></strong><div class="cb-chart-tools">
        <button data-action="work">工作点</button><button data-action="min">扫描最小频差</button>
        <button data-action="zoom">局部放大</button></div></div>
      <div class="cb-readout"></div><small>按磁通取样，共 ${points.length} 点。移动指针或拖动滑块查看相邻采样值，不会修改模型工作点。扫描最小频差取自离散样点。</small>`;
    const svg=el.querySelector('svg'),slider=el.querySelector('[type="range"]');
    const tool=action=>el.querySelector('[data-action="'+action+'"]');
    let index=current,subset,offset,X,Y,zoom=false;
    function plot(){
      const dashed=i=>series===branches&&i>1;
      el.querySelector('.cb-legend').innerHTML=series.map(([,name,color],i)=>
        `<span style="--series:${color}" class="${dashed(i)?'cb-dashed':''}">${name}</span>`).join('');
      const W=Math.max(320,Math.round(svg.clientWidth)),H=Math.min(274,Math.max(215,W*.36));
      svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
      svg.style.aspectRatio=W+' / '+H;
      offset=zoom?Math.max(0,Math.min(index-15,points.length-31)):0;
      subset=zoom?points.slice(offset,offset+31):points;
      const ys=subset.flatMap(p=>series.map(([k])=>frequency(p,k)));
      const lo=Math.min(...ys),hi=Math.max(...ys),margin=Math.max((hi-lo)*.08,.001);
      const low=Math.max(0,lo-margin),high=hi+margin;
      const first=subset[0].x,last=subset.at(-1).x;
      X=x=>54+(x-first)/(last-first)*(W-74);
      Y=y=>H-31-(y-low)/(high-low)*(H-45);
      const ticks=[0,.25,.5,.75,1].map(t=>{
        const x=first+t*(last-first),y=lo+t*(hi-lo);
        return `<path d="M54 ${Y(y)}H${W-20}" stroke="#dfe7ed"/>
          <text x="47" y="${Y(y)+4}" text-anchor="end">${Number(y.toFixed(3))}</text>
          <text x="${X(x)}" y="${H-10}" text-anchor="${t===1?'end':t===0?'start':'middle'}">${Number(x.toFixed(4))}</text>`;
      });
      const plots=series.map(([k,,color],i)=>{
        const path=subset.map(p=>X(p.x).toFixed(2)+','+Y(frequency(p,k)).toFixed(2)).join(' ');
        return `<polyline points="${path}" stroke="${color}" stroke-width="${series===levels?2:i<2?2.7:1.5}" fill="none" ${dashed(i)?'stroke-dasharray="5 4"':''}/>`;
      });
      svg.innerHTML=ticks.join('')+plots.join('')+'<g class="cb-marker"></g>';
    }
    function inspect(i){
      index=i;
      const p=points[i];
      slider.value=String(i);
      slider.setAttribute('aria-valuetext',num(p.x)+' Φ₀');
      if(!subset||index<offset||index>=offset+subset.length)plot();
      svg.querySelector('g').innerHTML=`<path d="M${X(p.x)} 12V${svg.viewBox.baseVal.height-31}" stroke="#596e80" stroke-dasharray="3 3"/>`+
        series.slice(0,series===levels?8:2).map(([k,,color])=>`<circle cx="${X(p.x)}" cy="${Y(frequency(p,k))}" r="4" stroke="white" stroke-width="1.5" fill="${color}"/>`).join('');
      el.querySelector('output').textContent=num(p.x)+(i===current?' · 工作点':'');
      if(series===levels){
        el.querySelector('.cb-readout').innerHTML=`<div class="cb-lowest">${levels.map(([k,name,color])=>
          `<div><b style="color:${color}">${name}</b>　${num(p.levels_ghz[k])}</div>`).join('')}</div>
          <small>各磁通点按能量升序排列。E₀ 取零，数值为 (Eₙ − E₀) / h，单位 GHz。与单激发裸态投影选出的两条分支可能不同。</small>`;
        return;
      }
      el.querySelector('.cb-readout').innerHTML=`<div class="cb-row"><strong>频差 ${num(p.split_mhz)} MHz</strong>
        <span>g₀₁　${num(p.g_mhz)} MHz</span></div>
        <div class="cb-table"><table><thead><tr><th>分支</th><th>跃迁 / GHz</th><th>|1,0⟩ 权重</th><th>|0,1⟩ 权重</th></tr></thead>
        <tbody><tr><th scope="row">下支</th><td>${num(p.y)}</td><td>${weight(p.lower_q_weight)}</td><td>${weight(p.lower_r_weight)}</td></tr>
        <tr><th scope="row">上支</th><td>${num(p.upper)}</td><td>${weight(p.upper_q_weight)}</td><td>${weight(p.upper_r_weight)}</td></tr>
        </tbody></table></div>
        <small>裸量子比特 ${num(p.bare_q)} GHz　·　裸谐振腔 ${num(p.bare_r)} GHz</small>
        ${p.ambiguous?'<div class="cb-warn">此点存在混合或简并，单一裸态归属不确定。上、下支按频率排序。</div>':''}`;
    }
    function pick(event){
      const x=(event.clientX-svg.getBoundingClientRect().left)*svg.viewBox.baseVal.width/svg.getBoundingClientRect().width;
      const nearest=subset.reduce((best,p,j)=>Math.abs(x-X(p.x))<Math.abs(x-X(subset[best].x))?j:best,0);
      if(offset+nearest!==index)inspect(offset+nearest);
    }
    svg.onpointermove=e=>{if(e.pointerType==='mouse')pick(e);};
    svg.onclick=pick;
    slider.oninput=()=>inspect(+slider.value);
    if(hasLevels)tool('levels').onclick=()=>{
      const low=series!==levels;
      series=low?levels:branches;
      tool('levels').setAttribute('aria-pressed',String(low));
      tool('levels').textContent=low?'查看投影分支':'查看最低 8 级';
      tool('min').hidden=low;
      el.querySelector('h3').textContent=low?'最低 8 级相对能谱 / GHz':'联合跃迁频率 / GHz';
      svg.setAttribute('aria-label',low?'最低八级相对能谱随磁通的变化':'联合上下支与两条裸频率随磁通的变化');
      plot();
      inspect(index);
    };
    tool('min').onclick=()=>inspect(closest);
    tool('work').onclick=()=>inspect(current);
    tool('zoom').onclick=()=>{
      zoom=!zoom;
      tool('zoom').textContent=zoom?'查看全谱':'局部放大';
      plot();
      inspect(index);
    };
    el.querySelector('[data-csv]').onclick=()=>csv('spectrum-'+short(value.model_sha256),[
      ['model_sha256','boundary','flux_phi0','lower_ghz','upper_ghz','bare_q_ghz','bare_r_ghz','g_mhz','split_mhz',
        'lower_q_weight','lower_r_weight','upper_q_weight','upper_r_weight','ambiguous','working_point',
        ...(hasLevels?levels.map(([k])=>'level'+k+'_ghz'):[])],
      ...points.map(p=>[value.model_sha256,value.selection.boundary,p.x,p.y,p.upper,p.bare_q,p.bare_r,p.g_mhz,p.split_mhz,
        p.lower_q_weight,p.lower_r_weight,p.upper_q_weight,p.upper_r_weight,Number(p.ambiguous),Number(p.x===work),
        ...(hasLevels?p.levels_ghz:[])])]);
    inspect(index);
  }
  function jointViews(parent,value,withDiagram){
    const joint=document.createElement('div');
    joint.className='cb-joint';
    const panels={spectrum:['联合能谱',spectrumView],capacitance:['电容矩阵',capacitanceView],hamiltonian:['哈密顿量',hamiltonianView]};
    if(withDiagram){
      panels.diagram=['对照原图'];
      joint.id='cb-joint';
      parent.prepend(joint);
    }else parent.append(joint);
    joint.innerHTML=`<div class="cb-tabs">${Object.entries(panels).map(([view,[label]])=>
      `<button data-view="${view}">${label}</button>`).join('')}</div><div class="cb-detail"></div>`;
    const buttons=[...joint.querySelectorAll('button')],detail=joint.querySelector('.cb-detail');
    function select(view){
      const diagram=view==='diagram';
      for(const b of buttons)b.setAttribute('aria-pressed',String(b.dataset.view===view));
      if(withDiagram){
        parent.classList.toggle('cb-exploring',!diagram);
        if(diagram){
          if(showingBefore)draw(false);
          focusCandidate();
        }else if(!da('aside').hidden)tab(true);
      }
      detail.hidden=diagram;
      if(!diagram){
        panels[view][1](detail,value);
        detail.scrollTop=0;
      }
    }
    for(const b of buttons)b.onclick=()=>select(b.dataset.view);
    select('spectrum');
    return joint;
  }
  function jointMetrics(model){
    const {capacitance:c,convergence:k,result:r}=model;
    return `<div class="cb-caption"><strong>等效耦合电容 ${num(c.coupling_ff)} fF</strong>
      <small>工作点 Φ / Φ₀ = ${num(r.flux_phi0)}　·　${r.ambiguous?'裸态归属不确定':'按投影识别分支'}</small>
      <small>基底截断${k.passed?'检查通过':'需复核'}　·　最大偏差 ${num(k.max_delta_mhz)} MHz</small></div>`;
  }
  function summary(value){
    const m=value.model,c=m.candidate;
    const joint=c.kind==='coupled';
    return `<div class="cb-caption"><strong>${esc(c.title)}</strong>
      <small>${value.selection.origin==='example'?'示例参数':'手工参数'}　·　模型 ${short(value.model_sha256)}</small>
      ${joint?`<small><strong>${esc(m.model.boundary.label)}</strong>　${esc(m.model.boundary.description)}</small>`:''}
      <small>${c.fields.map(f=>esc(f.label+' '+value.selection.parameters[f.key]+' '+f.unit)).join('　')}</small></div>
      <dl>${m.metrics.map(v=>`<div><dt>${esc(v.label)}</dt><dd>${num(v.value)} ${v.unit==='1'?'':esc(v.unit)}</dd></div>`).join('')}</dl>
      ${joint?jointMetrics(m.model):curve(m.curve)}
      <details><summary>等效网表 · ${esc(m.model.netlist_format)}</summary><pre>${esc(m.netlist)}</pre></details>
      <div class="cb-warn">${lines(m.warnings)}</div>`;
  }
  function results(value){
    simulation=value;
    const targets=value.targets||review.targets||[];
    $('inputs').hidden=true;
    $('output').hidden=false;
    $('output').innerHTML=`${targets.length?`<label>仿真归属对象
      <select id="cb-target">${targets.map(t=>`<option value="${esc(t.id)}">${esc(t.name+' · '+t.id+(t.id===value.source.object_id?'（图纸所属）':''))}</option>`).join('')}</select>
      </label>`:''}<div class="cb-row">
        <button id="cb-revise">调整参数</button><button id="cb-dxf">等效图 DXF</button>
        <button id="cb-archive" class="primary">归档模型</button></div>
      ${summary(value)}
      <small id="cb-receipt">归档将模型报告与当前图纸修订、工程对象关联。等效图仅供复核与继续编辑。${value.selection.boundary?'再次导入等效图时请重新核对端口与边界条件。':''}</small>`;
    const joint=value.model.candidate.kind==='coupled'?jointViews(root.querySelector('section'),value,true):null;
    if(joint&&matchMedia('(max-width:780px)').matches)sheet.scrollTop=0;
    $('model').scrollTop=0;
    $('export').textContent='导出仿真报告';
    message('试算已完成。请核对参数来源与模型假设。');
    $('revise').onclick=()=>{
      if(joint){
        joint.parentElement.classList.remove('cb-exploring');
        joint.remove();
        if(showingBefore)draw(false);
        focusCandidate();
      }
      simulation=simulationBlob=null;
      $('export').textContent='导出复核报告';
      $('output').replaceChildren();
      $('output').hidden=true;
      $('inputs').hidden=false;
      $('accept').checked=false;
      $('simulate').disabled=true;
      $('model').scrollTop=0;
      message('请重新核对参数与端点，再进行试算。');
    };
    const payload={...body,review_id:review.review_id,reviewed:true,selection:value.selection,model_sha256:value.model_sha256};
    $('archive').onclick=()=>run('正在核验并归档模型…',()=>{
      const target=$('target')?.value;
      return apiPost(base+'circuit-archive',target?{...payload,target_object_id:target}:payload);
    },item=>{
      if($('target'))$('target').disabled=true;
      $('archive').disabled=true;
      $('archive').textContent='已归档';
      $('receipt').textContent='对象 '+item.object_id+' · 档案 '+item.id+' · SHA-256 '+item.sha256;
      message('已关联工程对象及原图修订。可在“模型档案”中查看和下载。');
    },true);
    $('dxf').onclick=()=>run('正在生成等效图并回读 DXF…',async()=>{
      const response=await fetchResponse(base+'circuit-dxf',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      const blob=await response.blob(),expected=response.headers.get('X-DXF-SHA256');
      return {blob,verified:expected&&await verify(blob,expected)};
    },({blob,verified})=>{
      download(blob,'equivalent-'+short(value.model_sha256)+'.dxf');
      message(verified?'等效图摘要核对通过。可作为独立 DXF 导入并核对端口。':'已导出 DXF。当前浏览器未核对 SHA-256，请另行复核。',!verified);
    });
  }
  function showHistory(show){
    history=show;
    $('history').hidden=options.history===true;
    $('history').textContent=show?'返回复核':'模型档案';
    root.hidden=show;
    $('library').hidden=!show;
    $('export').hidden=show;
    if(!show)return message('已返回当前复核。');
    const {project_id,revision_id,page}=body;
    const params=new URLSearchParams({project_id,revision_id,page});
    $('library').innerHTML=`<b>本修订 · 第 ${esc(page)} 页的模型档案</b><div id="cb-archives"></div><article id="cb-stored"></article>`;
    run('正在读取归档索引…',()=>api(base+'circuit-archives?'+params),({items})=>{
      $('archives').innerHTML=items.map((item,i)=>`<button data-archive="${i}">
        <strong>${esc(modeName[item.mode])} · ${esc(item.title||item.kind.toUpperCase())}</strong>
        <small>${item.origin==='example'?'示例参数':'手工参数'} · ${esc(item.object_id)}${item.boundary?' · '+esc(item.boundary):''}</small>
        <small>${esc(item.created_at)} · ${short(item.sha256)}</small></button>`).join('');
      $('archives').onclick=e=>{
        const b=e.target.closest('[data-archive]');
        if(b)readArchive(items[+b.dataset.archive],b);
      };
      message(items.length?'选择档案，查阅当时的参数及模型结果。':'本修订的当前页还没有已归档的模型。');
    });
  }
  function readArchive(item,button){
    $('stored').replaceChildren();
    for(const b of $('archives').children)b.setAttribute('aria-pressed',String(b===button));
    const path=base+'circuit-archives/'+encodeURIComponent(item.id);
    const query='?'+new URLSearchParams({project_id:body.project_id});
    run('正在读取档案并核对原图…',async()=>{
      const blob=await (await fetchResponse(path+query)).blob();
      await verify(blob,item.sha256);
      return {blob,value:JSON.parse(await blob.text())};
    },({blob,value})=>{
      if(value.source?.sha256!==source.sha256||value.source?.revision_id!==body.revision_id||value.source?.page!==body.page)
        throw new Error('档案与当前图纸修订或页码不符。');
      const pdf=value.result.kind==='pdf';
      const target=value.model_target;
      $('stored').innerHTML=`<b>仿真归属对象 · ${esc(target?.name||'')} ${esc(target?.id||item.object_id)}</b>
        <small>图纸所属对象　${esc(value.source.object_id)}${target?.revision_id?'　·　仿真对象修订 '+esc(target.revision_id):''}</small>
        <div class="cb-row"><button id="cb-download">下载归档原文</button>
        <button id="cb-vector">下载复算底图（${pdf?'整册 PDF':'DXF'}）</button></div>
        <small>${pdf?'底图包含整册 PDF 的所有页面，复算时选择第 '+esc(body.page)+' 页。':'底图为本次建模使用的 DXF。'}</small>
        <small>档案 SHA-256　${esc(item.sha256)}<br>底图 SHA-256　${esc(value.vector_sha256)}</small>
        ${delta(value)}${summary(value)}`;
      if(value.model.candidate.kind==='coupled'){
        const report=jointViews($('stored'),value,false);
        $('stored').querySelector('dl').after(report);
      }
      $('stored').scrollTop=0;
      $('download').onclick=()=>download(blob,'archive-'+short(item.sha256)+'.json');
      $('vector').onclick=()=>run('正在核对复算底图原始字节…',async()=>{
        const data=await (await fetchResponse(path+'/vector'+query)).blob();
        const verified=await verify(data,value.vector_sha256);
        return {data,verified};
      },({data,verified})=>{
        download(data,'vector-'+short(value.vector_sha256)+(pdf?'.pdf':'.dxf'));
        message(verified?'复算底图摘要核对通过。':'已导出底图。当前浏览器无法核算摘要，请另行核对 SHA-256。',!verified);
      });
      message(window.crypto?.subtle?'已核对归档摘要和关联图纸。历史结果只读。':'当前浏览器不支持摘要核算，请下载原文核对 SHA-256。',!window.crypto?.subtle);
    });
  }
  if(options.history)showHistory(true);
  else if(options.station)station();
  else{
    root.innerHTML='<p class="da-loading">正在按修订和页码校核建模依据…</p>';
    run('正在核对原件与候选拓扑…',()=>apiPost(base+'circuit-review',
      options.previewId?{...body,preview_id:options.previewId}:body),mount);
  }
};
