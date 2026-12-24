'use strict';

// Keep review and readout as independent trials. Never infer a coupling branch
// from the electrostatic off-diagonal, even if a study has been supplied.
window.mountQubitFieldReview = async function ({host, data, fetchResponse, saveBlob, esc, active, fieldRequest}) {
  const live = () => host.isConnected && active();
  const $ = id => host.querySelector('#qr-' + id);
  const fmt = (x, digits=6) => Number.isFinite(x) ? String(+x.toPrecision(digits)) : '—';
  const defaults = await (await fetchResponse('/device/readout')).json();
  if (!live()) return;
  const lost = !fieldRequest && location.hash.endsWith('?from=field');
  const request = fieldRequest || {project_id:'PRJ-SQ01', ...data.field_defaults};
  const available = fieldRequest || data.concept?.files?.some(f => f.key === 'gds');
  const source = request.geometry.source === 'a01' ? 'A01 补绘 · 岛臂 ' + request.geometry.q1_arm_pct + '% · R1 间隙 ' +
    request.geometry.r1_q1_gap_um + ' µm' : '交付 GDS · ' + request.geometry.sha256.slice(0,12);
  const labels = {
    total_percent:'CΣ 变化 (%)', mutual_percent:'Q1–R1 变化 (%)', frequency_mhz:'频率变化 (MHz)',
    ic1_na:'JJ-A 临界电流 (nA)', ic2_na:'JJ-B 临界电流 (nA)', flux_phi0:'磁通比 Φ/Φ₀',
    capacitance_ff:'总岛电容 (fF)', length_mm:'有效线长 (mm)', epsilon_eff:'有效介电常数',
    impedance_ohm:'特性阻抗 (Ω)', position:'耦合位置 x/L', coupling_ff:'耦合支路 (fF)',
    q_internal:'内品质因数 Qᵢ', q_external:'外品质因数 Qc',
  };
  const inputs = fields => Object.entries(fields).filter(([k]) => labels[k]).map(([k,v]) =>
    '<label>' + labels[k] + '<input id="qr-' + k + '" type="number" step="any" value="' + v + '" required></label>').join('');
  const note = items => '<div class="qr-note">' + items.map(v => '<div>'+esc(v)+'</div>').join('')+'</div>';
  const testName = {baseline:'基准',mesh:'网格减半',edge_x:'横向移半格',edge_y:'纵向移半格',edge_xy:'双向移半格',
    period_125:'周期 × 1.25',period_150:'周期 × 1.5',dual:'对偶复算',uniform_plate:'平行板'};
  const four = ['ic1_na','ic2_na','flux_phi0','capacitance_ff'];
  let baseline = null;
  host.innerHTML = '<div class="qr-wrap">' +
    '<header class="dv-bar dv-header"><div><div class="overview-eyebrow">SQ-01 / Q1 · MODEL REVIEW</div>' +
    '<h1>场精度复核与读出模型</h1></div><div class="dv-actions"><a href="#device/OBJ-Q1/field">← 版图场求解</a>' +
    '<a href="#device/OBJ-Q1/design">参数化设计 ↗</a></div></header>' +
    '<div class="dv-actions"><button type="button" id="qr-show-field">场精度复核</button>' +
    '<button type="button" id="qr-show-box">金属厚度与盒体</button>' +
    '<button type="button" id="qr-show-line">读出谐振器与腔比特</button><span class="badge orange">试算 · 未标定</span></div>'+
    '<section class="qr-body" id="qr-field"><form class="panel" id="qr-gridform"><h2>精度预算</h2>' +
    (lost ? '<p class="qr-bad">上一份场输入已不在本页。请返回场工作台重算后再次带入。</p>':'') +
    '<p>' + esc(source) + '</p><p class="qr-sub">' + (fieldRequest ? '沿用场工作台本次输入' : '当前使用 A01 默认条件') +
    ' · ' + request.grid + '² 网格</p><div class="qr-controls">' + inputs(defaults.budget) + '</div>' +
    '<details><summary>查看全部输入</summary><pre>' + esc(JSON.stringify(request,null,2)) + '</pre></details>'+
    '<div class="dv-actions"><button type="submit" class="primary" id="qr-check">运行七项对照</button>' +
    '<button type="button" id="qr-field-json" disabled>↓ 复核 JSON</button></div>' +
    '<p class="qr-sub">暂用阈值按基准网格归一。比较半格平移、横向扩域、对偶求解与平行板解析解。计算可能需要数十秒。</p></form>'+
    '<div class="panel"><div id="qr-field-status" role="status"></div><div id="qr-field-content"></div></div></section>'+
    '<section class="qr-body" id="qr-box" hidden><form class="panel" id="qr-boxform"><h2>三维静电条件</h2>'+
    '<p>'+esc(source)+' · '+request.grid+'² 网格</p>'+
    '<p class="qr-sub">保持底面和顶盖位置，所有金属从基片表面向上延伸。固定电路、材料和网格，依次比较侧壁和厚度。</p>'+
    '<div class="qr-controls"><label>金属厚度 (µm)<input type="number" min=".001" max="10" step="any" id="qr-metal" value="0.2" required></label>'+
    '<label>侧壁<select id="qr-wall"><option value="grounded">接地金属壁</option><option value="insulated">绝缘壁</option></select></label></div>'+
    '<details><summary>查看原始场输入</summary><pre>'+esc(JSON.stringify(request,null,2))+'</pre></details>'+
    '<div class="dv-actions"><button id="qr-box-run" class="primary">运行三组对照</button>'+
    '<button id="qr-box-json" type="button" disabled>↓ 报告 JSON</button></div></form>'+
    '<div class="panel"><div id="qr-box-status" role="status"></div><div id="qr-box-content"></div></div></section>'+
    '<section class="qr-body" id="qr-line"><form class="panel" id="qr-lineform"><h2>电路输入</h2><p id="qr-origin" class="qr-sub"></p>' +
    '<div class="qr-controls"><label>谐振器<select id="qr-resonator"><option value="quarter">λ/4 · 左短右开</option>'+
    '<option value="half">λ/2 · 两端开路</option></select></label>' + inputs(defaults.readout) + '</div>'+
    '<p class="qr-sub">x 从左端起。耦合支路已含在总岛电容内，需独立给定。线长和有效介电常数按均匀传输线估计。</p>' +
    '<div class="dv-actions"><button type="submit" class="primary" id="qr-compute">计算读出</button>'+
    '<button type="button" id="qr-reset">恢复示例</button><button type="button" id="qr-line-json" disabled>↓ 报告 JSON</button></div></form>' +
    '<div class="panel"><div role="status" id="qr-line-status"></div><div id="qr-line-content"></div></div></section></div>';

  function show(isField) {
    $('box').hidden = true;
    $('show-box').classList.remove('primary');
    $('field').hidden = !isField;
    $('line').hidden = isField;
    $('show-field').classList.toggle('primary',isField);
    $('show-line').classList.toggle('primary',!isField);
  }
  $('show-field').onclick = () => show(true);
  $('show-box').onclick = () => {
    for(const key of ['field','line','box']){
      $(key).hidden=key!=='box';
      $('show-'+key).classList.toggle('primary',key==='box');
    }
  };
  $('show-line').onclick = () => show(false);
  const pair = (k,v) => '<div class="qr-pair"><span>'+k+'</span><b>'+v+'</b></div>';
  const cards = rows => '<div class="qr-cards">'+rows.map(([name,value])=>
    '<div><span>'+name+'</span><b>'+value+'</b></div>').join('')+'</div>';
  const digest = r => '<p class="qr-sub">SHA-256　<code>'+esc(r.sha256)+'</code></p>';
  function renderGrid(r) {
    const rows = [{...r.baseline,test:'baseline'},...r.tests];
    const delta = (row,key) => '<td class="'+(row.flags?.includes(key) ? 'qr-bad':'')+'">'+fmt(row.delta?.[key],4)+'</td>';
    const table = rows.map(t => '<tr><th>'+testName[t.test]+'</th>' + (t.reason ?
      '<td colspan="7" class="qr-bad">'+esc(t.reason)+'</td>' :
      '<td>'+t.grid+'²</td><td>'+fmt(t.capacitance_ff)+'</td><td>'+fmt(t.q1_r1_ff)+'</td><td>'+fmt(t.f01_ghz,7)+'</td>'+
      delta(t,'total_percent')+delta(t,'mutual_percent')+delta(t,'frequency_mhz')) + '</tr>').join('');
    const reasons = r.reasons.map(t => testName[t.test]+' · '+t.flags.map(f=>labels[f] ||
      ({analytic_reference:'解析解差异',reference_matrix:'对偶矩阵差异',reference_frequency:'对偶频率差异'})[f] ||
      '无法计算').join('、')).join('　/　');
    $('field-content').innerHTML = '<h2>'+ (r.status === 'exploratory' ? '未通过试算预算 · 仅探索' : '在试算预算内 · 仍需外部验证')+'</h2>' +
      (reasons ? '<p class="qr-bad">'+esc(reasons)+'</p>' : '') +
      '<div class="qr-scroll"><table><thead><tr><th>试算</th><th>网格</th><th>CΣ / fF</th><th>Cₘ / fF</th>'+
      '<th>f₀₁ / GHz</th><th>ΔCΣ %</th><th>ΔCₘ %</th><th>|Δf| MHz</th></tr></thead><tbody>'+table+'</tbody></table></div>' +
      pair('平行板解析解 / 数值解 (fF)',fmt(r.plate.analytic_ff,8)+' / '+fmt(r.plate.computed_ff,8)) +
      pair('原始金属掩码节距 (µm)',fmt(r.baseline.pitch_um)) +
      (r.baseline.capacitance_ff >= 1 && r.baseline.capacitance_ff <= 1000 ?
       '<button class="primary" type="button" id="qr-adopt">将基准四参数带到读出试算 →</button>' :
       '<p class="qr-sub">总岛电容超出读出模型的 1–1000 fF 输入范围，保留原值。</p>') +
      note(r.warnings) + digest(r);
    if ($('adopt')) $('adopt').onclick = () => {
      const values = {...r.request.circuit, capacitance_ff:r.baseline.capacitance_ff};
      for (const k of four) $(k).value = values[k];
      baseline = {values, hash:r.sha256, status:r.status};
      show(false);
      runLine();
    };
  }
  function plot(report) {
    const colors = {bare:'#718197',ground:'#057a81',excited:'#c05e22'};
    const curves = Object.entries(report.s21), fr = report.line.fr_ghz;
    const values = curves.flatMap(([,row])=>row.frequency_ghz.map(f=>(f-fr)*1000));
    const lo = Math.min(...values), hi = Math.max(...values);
    const x = f => 44+(f-lo)/(hi-lo)*572;
    const y = p => 15+145*(1-p);
    const track = curves.map(([k,s]) => '<polyline fill="none" stroke-width="2.5" stroke="'+colors[k]+
      '" points="'+s.frequency_ghz.map((f,i)=>x((f-fr)*1000).toFixed(2)+','+y(s.power[i]).toFixed(2)).join(' ')+'"/>').join('');
    const ticks = [0,.25,.5,.75,1].map(t=>'<path stroke="#dfe6ed" d="M44 '+y(t)+'h572"/>'+
      '<text x="36" y="'+(y(t)+4)+'" text-anchor="end">'+t+'</text><text x="'+x(lo+(hi-lo)*t)+
      '" text-anchor="middle" y="179">'+fmt(lo+(hi-lo)*t,4)+'</text>').join('');
    return '<h2>透射功率 |S₂₁|² · 弱探测预测</h2><svg viewBox="0 0 648 192" role="img" aria-label="相对裸腔频率的归一化透射功率">'+ticks+track+
      '</svg><div class="qr-sub">横轴为相对裸腔的频移 (MHz)　'+curves.map(([key])=>'<b style="color:'+colors[key]+'">'+
      ({bare:'裸腔',ground:'基态',excited:'激发态'})[key]+'</b>').join('　')+'</div>';
  }
  function renderLine(r) {
    const l = r.line, d = r.dressed, p = r.purcell;
    $('line-content').innerHTML = cards([['裸腔 fᵣ (GHz)',fmt(l.fr_ghz)],['g/2π (MHz)',fmt(d.g_mhz)],
      ['腔线宽 κ/2π (MHz)',fmt(l.linewidth_mhz)],['负载 Q',fmt(l.q_loaded)]]) +
      plot(r) + '<div class="qr-columns"><div><h2>分布线与独立 LC 链</h2>'+
      pair('模态电容 (fF)',fmt(l.mode_cap_ff)) + pair('电压零点涨落 (µV)',fmt(l.vzpf_uv)) +
      pair('内 / 外线宽 (MHz)',fmt(l.internal_mhz)+' / '+fmt(l.external_mhz)) +
      l.ladder.map(v=>pair(v.sections+' 段 LC (GHz)',fmt(v.fr_ghz,8))).join('') +
      pair('128 段与解析值差 (MHz)',fmt(l.last_delta_mhz)) +
      pair('裸比特 f₀₁ (GHz)',fmt(r.qubit.f01_ghz)) + pair('失谐 Δ/2π (MHz)',fmt(r.detuning_mhz)) +
      '</div><div><h2>'+ (r.status==='mixed' ? '模式混合 · 暂不归属' : '多能级耦合与腔损耗')+'</h2>' +
      pair('混合模 (GHz)',r.mixed_modes.map(v=>fmt(v.frequency_mhz/1000)).join(' / ')) +
      pair('最小重叠概率',fmt(d.min_overlap)) + pair('两档截断最大差 (MHz)',fmt(r.max_cutoff_delta_mhz)) +
      pair('χ/2π · 多能级 / 近似 (MHz)',fmt(d.chi_mhz)+' / '+fmt(r.chi_approx_mhz)) +
      pair('高能级权重 |1,1〉',fmt(d.higher_level_weight_11,4)) +
      pair('Purcell 时间 · 缀饰态 (µs)',fmt(p.dressed_us)) +
      pair('单激发极点 / 远失谐 (µs)',fmt(p.pole_us)+' / '+fmt(p.far_us)) +
      '</div></div>'+note(r.warnings)+digest(r);
  }
  function values(defaults) {
    return Object.fromEntries(Object.keys(defaults).filter(k=>labels[k]).map(k=>[k,$(k).valueAsNumber]));
  }
  function runner(kind,form,endpoint,make,draw) {
    let serial=0;
    const clear = () => {
      ++serial;
      $(kind+'-content').replaceChildren();
      $(kind+'-json').disabled = true;
      $(kind+'-json').onclick = null;
      $(kind+'-status').textContent = '输入已修改，请重新计算。';
    };
    const submit = async () => {
      clear();
      if (!form.reportValidity()) return;
      const seq=serial;
      $(kind+'-status').textContent = '正在计算，请稍候…';
      try {
        const response = await fetchResponse('/device/'+endpoint, {
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(make())
        });
        const raw=await response.blob(), result=JSON.parse(await raw.text());
        if (!live() || seq!==serial) return;
        if (!result.sha256) throw new Error('模型报告不完整。');
        draw(result);
        $(kind+'-status').textContent = '';
        $(kind+'-json').disabled=false;
        $(kind+'-json').onclick=()=>saveBlob(raw,'SQ01-'+endpoint+'-'+result.sha256.slice(0,12)+'.json');
      } catch(err) {
        if (live() && seq===serial) $(kind+'-status').textContent = err.message;
      }
    };
    form.onsubmit=e=>{e.preventDefault();submit();};
    form.oninput=clear;
    return submit;
  }
  function origin() {
    if (baseline && four.some(k=>$(k).valueAsNumber!==baseline.values[k])) baseline=null;
    $('origin').textContent=baseline ? '四项基线来自复核 '+baseline.hash.slice(0,12)+'…'+
      (baseline.status==='exploratory'?' · 预算未通过，仅供试算':' · 未标定') : '示例或手填条件 · 未关联复核';
  }
  const runLine = runner('line',$('lineform'),'readout',()=>{
    origin();
    return {...defaults.readout,...values(defaults.readout),resonator:$('resonator').value,
      source:baseline?'review_baseline':'trial',review_sha256:baseline?.hash || null};
  },renderLine);
  $('lineform').addEventListener('input',origin);
  $('reset').onclick=()=>{
    baseline=null;
    for (const [k,v] of Object.entries(defaults.readout)) if (labels[k] || k==='resonator') $(k).value=v;
    runLine();
  };
  runner('field',$('gridform'),'field-review',()=>({field:request,budget:values(defaults.budget)}),renderGrid);
  runner('box',$('boxform'),'box-field',()=>({
    field:request,thickness_um:$('metal').valueAsNumber,wall:$('wall').value
  }),r=>{
    const f=i=>r.rows[i].energy.spectrum?.f01_ghz;
    const shift=(a,b)=>fmt((f(a)-f(b))*1000,5)+' MHz';
    const wall={grounded:'接地',insulated:'绝缘',periodic:'周期'};
    const rows=r.rows.map(row=>'<tr><th>'+wall[row.wall]+'</th><td>'+fmt(row.metal_um)+'</td>'+
      '<td>'+fmt(row.energy.capacitance_ff,8)+'</td><td>'+fmt(-row.matrix_ff[0][1],7)+'</td>'+
      '<td>'+fmt(row.energy.spectrum?.f01_ghz,9)+'</td><td>'+fmt(row.energy.spectrum?.anharmonicity_mhz,7)+'</td></tr>').join('');
    $('box-content').innerHTML='<h2>盒体与有限厚度对照</h2>'+
      cards([['仅改侧壁的频移',shift(1,0)],['再改厚度的频移',shift(2,1)],['平面网格间距',fmt(r.rows[0].pitch_um)+' µm']])+
      '<div class="qr-scroll"><table><thead><tr><th>侧壁</th><th>厚度 µm</th><th>CΣ fF</th><th>Q1–R1 fF</th><th>f₀₁ GHz</th><th>α MHz</th></tr></thead>'+
      '<tbody>'+rows+'</tbody></table></div>'+note(r.warnings)+
      '<details><summary>三组矩阵与电荷、储能校验</summary><pre>'+esc(JSON.stringify(r.rows.map(v=>({
        wall:v.wall,metal_um:v.metal_um,matrix_ff:v.matrix_ff,reciprocity_ff:v.reciprocity_ff,
        charge_order:v.charge_order,excitations:v.excitations})),null,2))+'</pre></details>'+digest(r);
  });
  $('box-run').disabled=!available||lost;
  $('box-status').textContent=lost||!available?'请从版图场求解页重新带入有效输入。':'厚度为假设值。计算可能需要数十秒，结果仅供探索。';
  $('check').disabled=!available || lost;
  $('field-status').textContent = lost ? '场输入已失效。' :
    available ? '核对输入后运行对照。' : '缺少 A01 资料，请从场求解页带入交付 GDS 设置。';
  origin();
  show(!!fieldRequest || lost);
  return runLine();
};
