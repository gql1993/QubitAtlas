'use strict';

// All quantities except differences and probe coordinates are solver outputs.
// The field samples arrive in ascending physical y, opposite browser canvas rows.
window.mountQubitField = function ({host, data, fetchResponse, esc, saveBlob, active, toDesign, initialGap, toReview, post, toast}) {
  const $ = id => host.querySelector('#qf-' + id);
  const fmt = (v, digits = 6) => Number.isFinite(v) ? String(+v.toPrecision(digits)) : '—';
  const pct = v => Number.isFinite(v) ? fmt(v, 4) + '%' : '—';
  const signed = n => (n > 0 ? '+' : '') + fmt(n, 4);
  const names = ['Q1','R1','XY'];
  const colors = ['#152644','#174d80','#088c9d','#52b9ac','#f1da79','#ff9f49','#f25637'];
  const channels = colors.map(c => [1,3,5].map(i => parseInt(c.slice(i,i+2),16)));
  const inputs = {
    r1_q1_gap_um: ['R1–Q1 间隙', 'µm', 50, 250, 1],
    xy_q1_gap_um: ['XY–Q1 间隙', 'µm', 50, 250, 1],
    q1_arm_pct: ['Q1 岛臂宽度比例', '%', 20, 140, 1],
    r1_width_um: ['R1 线宽', 'µm', 30, 180, 1],
    epsilon_r: ['基片相对介电常数 εᵣ', '', 1, 30],
    substrate_um: ['基片厚度', 'µm', 20, 3000],
    lid_um: ['真空顶盖高度', 'µm', 50, 20000],
    ic1_na: ['JJ-A 临界电流', 'nA', .01, 500],
    ic2_na: ['JJ-B 临界电流', 'nA', .01, 500],
    flux_phi0: ['外磁通比 Φ/Φ₀', '', -1, 1],
    junction_ff: ['两结附加电容总和', 'fF', 0, 1000],
  };
  const terms = {grounded:'R1、XY 均接地', floating_r1:'R1 浮置 · XY 接地', floating_both:'R1、XY 均浮置'};
  const maps = {potential: ['电势','potential_v','V'], field: ['场强','field_kv_m','kV/m']};
  const layers = {q1:'Q1 岛', r1:'R1 读出', xy:'XY 驱动', ground:'同层接地金属'};
  const layouts = (data.layouts || []).filter(d => !['superseded','rejected'].includes(d.status));
  const hasA01 = data.concept?.files?.some(f => f.key === 'gds');
  const defaults = data.field_defaults;
  const geometryKeys = ['r1_q1_gap_um','xy_q1_gap_um','r1_width_um','q1_arm_pct'];
  const mediumKeys = ['epsilon_r','substrate_um','lid_um'];
  const circuitKeys = ['ic1_na','ic2_na','flux_phi0','junction_ff'];
  const live = () => host.isConnected && active();
  const fields = keys => keys.map(key => {
    const [label, unit, min, max, step] = inputs[key];
    return `<label><span>${label}${unit ? ' · ' + unit : ''}</span>
      <input id="qf-${key}" type="number" required min="${min}" max="${max}" step="${step || 'any'}"
        title="${min} 至 ${max} ${unit}"></label>`;
  }).join('');
  const choices = (set, label, attr) => Object.entries(set).map(([key, title], i) =>
    `<button type="button" data-${attr}="${key}" aria-pressed="${i === 0}" title="${label} · ${title}">${title}</button>`).join('');
  let sequence = 0, result, previous, blob;
  let map = 'potential', port = 'Q1', locked = false, px, py;
  host.innerHTML = `<div class="qf-work">
    <header class="dv-bar dv-header">
      <div><div class="overview-eyebrow">SQ-01 / Q1 · ELECTROSTATICS</div>
        <h1>版图电场与能谱 <span class="badge orange">准静态 · 未标定</span></h1></div>
      <div class="dv-actions"><a href="#device/OBJ-Q1/trace">← 器件追溯</a>
        <a href="#device/OBJ-Q1/studies">研究归档 ↗</a>
        <button type="button" id="qf-review" disabled>网格与边界复核</button>
        <button type="button" id="qf-archive" disabled>重算并归档</button>
        <button type="button" id="qf-queue" disabled>加入归档队列</button>
        <button type="button" id="qf-csv" disabled>↓ 电容矩阵 CSV</button>
        <button type="button" id="qf-json" disabled>↓ 复算 JSON</button></div>
    </header>
    ${hasA01 && initialGap ? `<p class="qf-note">初始 R1–Q1 间隙取链接中的 ${initialGap} µm。以 A01 重建几何，其他参数取默认值。重置恢复基线。</p>` : ''}
    <div class="qf-body">
      <details class="panel" id="qf-setup" open>
        <summary><b>版图与求解设置</b><span id="qf-label"></span></summary>
        <form id="qf-form">
          <div class="qf-group">
            <label><span>几何来源</span>
              <select id="qf-source"><option value="a01" ${hasA01 ? '' : 'disabled'}>A01 补绘</option>
                <option value="gds">交付 GDS</option></select></label>
            <fieldset id="qf-draft">${fields(geometryKeys)}
              <div class="qf-note">间隙 50–250 µm，线宽 30–180 µm。臂宽可取 20–140%，100% 对应 840 / 720 µm，改变比例时保留四端位置。<a href="#device/OBJ-Q1/layout">查看底图 ↗</a></div>
              <button type="button" id="qf-narrow">试算 25% 臂宽</button>
            </fieldset>
            <fieldset id="qf-gds">
              <div id="qf-delivery" hidden>
                <label><span>交付文件</span><select required id="qf-file"><option value="">选择 GDS</option>
                  ${layouts.map(d => `<option value="${esc(d.file_id)}">${esc(d.filename)} · ${esc(d.external_revision)}</option>`).join('')}
                </select></label>
                <div id="qf-file-info" class="qf-note"></div>
                ${Object.entries(layers).map(([k,v]) => `<label><span>${v}</span>
                  <select id="qf-layer-${k}" ${k === 'ground' ? '' : 'required'}></select></label>`).join('')}
                <div class="qf-note">按同一 TOP 的图层 / 数据类型指定各导体，地层可不选。仅将所选图形视作同平面金属。每层应为单一连通、无孔的导体。</div>
              </div>
              <p class="qf-note" id="qf-none">缺少可用交付 GDS。<a href="#device/OBJ-Q1">返回器件</a>核对设计交付，或部署 A01 补绘资料。</p>
            </fieldset>
            <button type="button" id="qf-upload" data-dv-open="upload" data-record="">新增 GDS 交付 ↗</button>
          </div>
          <div class="qf-group">
            <b>材料与边界假设</b>
            ${fields(mediumKeys)}
            <label><span>细网格</span><select id="qf-grid">
              ${[256,384,512,768].map(n => `<option value="${n}">${n} × ${n}</option>`).join('')}</select></label>
            <div class="qf-note">金属零厚，上方真空。顶盖和基片背面接地，侧面周期延拓。另算粗网格评估离散误差。</div>
          </div>
          <div class="qf-group">
            <b>等效电路与能谱假设</b>
            <label><span>外部导体</span><select id="qf-termination">
              ${Object.entries(terms).map(([k,v]) => `<option value="${k}">${v}</option>`).join('')}</select></label>
            ${fields(circuitKeys)}
            <div class="qf-note">临界电流、磁通与结电容须独立给出。填 0 fF 表示忽略附加结电容。</div>
          </div>
          <div class="dv-actions">
            <button type="submit" class="primary" id="qf-submit">求解电场与能谱</button>
            <button type="button" id="qf-reset">恢复默认</button></div>
        </form>
      </details>
      <div class="qf-results">
        <div class="dv-bar qf-summary"><div id="qf-state" role="status"></div>
          <div id="qf-check" hidden></div></div>
        <section id="qf-output" hidden>
          <div id="qf-stats"></div>
          <details class="qf-changes" id="qf-changes" hidden></details>
          <div class="qf-panels">
            <section class="panel qf-field">
              <div class="dv-bar"><h2>平面场分布</h2>
                <div class="qf-pick" role="group" aria-label="场类型">${choices({potential:'电势',field:'场强'},'场类型','map')}</div></div>
              <div class="dv-bar"><div><b>1 V 激励</b> · 其余导体 0 V</div>
                <div class="qf-pick" role="group" aria-label="激励端">${choices({Q1:'Q1',R1:'R1',XY:'XY'},'激励端','port')}</div></div>
              <div class="qf-contour">
                <div class="qf-square">
                  <canvas id="qf-canvas" tabindex="0" aria-label="场分布。方向键移动探针，回车锁定，Esc 解锁"></canvas>
                  <div class="qf-crosshair" id="qf-cross"></div>
                </div>
                <div id="qf-xaxis"></div><div id="qf-yaxis"></div>
              </div>
              <div id="qf-gradient" style="background:linear-gradient(90deg,${colors.join(',')})"></div>
              <div id="qf-scale"></div><div id="qf-plane" class="qf-note"></div>
              <div id="qf-probe">
                <div class="dv-bar"><strong id="qf-coordinate"></strong><button type="button" id="qf-pin">锁定读数</button></div>
                <div id="qf-reading" aria-live="polite"></div>
                <div class="qf-note">悬停或用方向键读点，点击图面锁定。白线为版图轮廓。导体名称取该块内占比最高的金属。</div>
              </div>
              <div class="dv-bar"><div id="qf-size" class="qf-note"></div><button type="button" id="qf-samples">↓ 当前激励采样 CSV</button></div>
              <div id="qf-readback" class="qf-note"></div>
            </section>
            <div class="qf-side">
              <section class="panel">
                <div class="dv-bar"><h2>Maxwell 电容矩阵</h2><span class="qf-note">单位 fF</span></div>
                <div id="qf-matrix"></div>
                <div class="qf-note">列为激励端，行为电荷响应端。正互电容取非对角元的相反数。点击列头切换激励。</div>
                <div id="qf-links"></div>
              </section>
              <section class="panel">
                <div class="dv-bar"><h2>等效电容与能谱</h2><span id="qf-term" class="qf-note"></span></div>
                <div id="qf-energy"></div>
                <button id="qf-design" class="primary" type="button" disabled>带入参数化设计 →</button>
                <div id="qf-handoff" class="qf-note"></div>
              </section>
              <section class="panel"><h2>网格复核</h2><div id="qf-mesh"></div></section>
            </div>
          </div>
          <div id="qf-warnings"></div>
          <details class="panel" id="qf-audit"><summary>几何、求解依据与文件摘要</summary><div id="qf-audit-detail"></div></details>
        </section>
      </div>
    </div>
  </div>`;
  const setup = $('setup'), form = $('form'), source = $('source'), canvas = $('canvas');
  const choice = () => layouts.find(l => l.file_id === $('file').value);
  const a01 = () => source.value === 'a01';
  const canRun = () => a01() ? hasA01 : layouts.length > 0;
  function sourceChanged() {
    $('draft').hidden = $('draft').disabled = !a01();
    $('gds').disabled = a01() || !layouts.length;
    $('gds').hidden = a01();
    $('upload').hidden = a01();
    $('delivery').hidden = !layouts.length;
    $('none').hidden = !!layouts.length;
    $('label').textContent = a01() ? 'A01 · 补绘' : '交付 GDS';
    $('submit').disabled = !canRun();
  }
  function fileChanged() {
    const file = choice();
    $('file-info').textContent = file ? file.topcell + ' · ' + (file.status === 'verified' ? '已核验' : '候选') +
      ' · ' + file.sha256.slice(0,12) + '…' : '';
    for (const k of Object.keys(layers)) {
      const select = $('layer-'+k);
      select.replaceChildren(new Option(k === 'ground' ? '无同平面地' : '选择图层', ''));
      for (const layer of file?.layers || []) {
        const val = [layer.layer, layer.datatype];
        select.add(new Option(val.join(' / '),val.join(',')));
      }
    }
  }
  function reset() {
    source.value = hasA01 ? 'a01' : 'gds';
    for (const section of ['geometry','medium','circuit']) {
      for (const [k,v] of Object.entries(defaults[section])) if (k !== 'source') $(k).value = v;
    }
    $('file').value = '';
    $('grid').value = defaults.grid;
    fileChanged();
    sourceChanged();
  }
  const numeric = keys => Object.fromEntries(keys.map(k => [k, $(k).valueAsNumber]));
  function payload() {
    let geometry;
    if (a01()) geometry = {source:'a01', ...numeric(geometryKeys)};
    else {
      const file = choice(), chosen = new Set(), mapping = {};
      if (!file) throw new Error('请选择本项目有效的 GDS 交付。');
      for (const k of Object.keys(layers)) {
        const v = $('layer-'+k).value;
        if (v && chosen.has(v)) throw new Error('同一图层不能同时代表多个导体。');
        if (!v && k !== 'ground') throw new Error('请分别选择三个独立的导体图层。');
        chosen.add(v);
        mapping[k] = v ? v.split(',').map(Number) : null;
      }
      geometry = {source:'gds', file_id:file.file_id, sha256:file.sha256, layers:mapping};
    }
    return {project_id:'PRJ-SQ01', geometry, medium:numeric(mediumKeys), grid:Number($('grid').value),
      circuit:{...numeric(circuitKeys),termination:$('termination').value}};
  }

  // Heat map drawn one tile per reported block average. Scale field magnitudes
  // by their square root so that low fields remain visible. No interpolation.
  const sample = () => result.field.excitations.find(s => s.terminal === port);
  const coordinate = (index, axis, center = .5) => result.geometry.origin_um[axis] +
    (index + center) * result.geometry.side_um / result.field.size;
  function draw() {
    const {field:f} = result, n = f.size;
    const [, key, unit] = maps[map];
    const values = sample()[key], potential = map === 'potential';
    const max = potential ? 1 : Math.max(...values.map(row => Math.max(...row)));
    const d = 6;
    canvas.width = canvas.height = n*d;
    const ctx = canvas.getContext('2d');
    ctx.beginPath();
    for (let y=0; y<n; y++) for (let x=0; x<n; x++) {
      let p = Math.max(0, Math.min(1, values[y][x] / (max || 1)));
      if (!potential) p = Math.sqrt(p);
      const t = p * (channels.length-1), i = Math.min(channels.length-2, Math.floor(t));
      const rgb = channels[i].map((v,j) => Math.round(v + (channels[i+1][j]-v)*(t-i)));
      ctx.fillStyle = 'rgb(' + rgb.join(',') + ')';
      const l = x*d, b = (n-y)*d;
      ctx.fillRect(l,b-d,d,d);
    }
    // Draw the validated metal outlines at physical coordinates, not the display tile edges.
    const g = result.geometry, [x0,y0] = g.origin_um;
    for (const rings of Object.values(g.polygons_um)) for (const ring of rings) {
      ring.forEach(([x,y],i) => {
        const u = (x-x0)*n*d/g.side_um, v = (1-(y-y0)/g.side_um)*n*d;
        if (i) ctx.lineTo(u,v); else ctx.moveTo(u,v);
      });
      ctx.closePath();
    }
    ctx.strokeStyle = '#ffffffe0'; ctx.lineWidth = 1.8; ctx.stroke();
    $('scale').innerHTML = [0,.25,.5,.75,1].map(v =>
      '<span>'+fmt(max * (potential ? v : v*v), 4) + (v === 1 ? ' '+unit : '') + '</span>').join('');
    const axis = (axis,label) => [0,.5,1].map(t => '<span>' + (t===.5 ? label+' · µm' :
      fmt(coordinate(n * t, axis, 0),6)) + '</span>').join('');
    $('xaxis').innerHTML = axis(0,'X');
    $('yaxis').innerHTML = axis(1,'Y');
    $('plane').textContent = (potential ? '金属界面电势 · 线性刻度' :
      '真空侧 |E| · 高度 ' + fmt(f.z_um,5) + ' µm · 平方根色阶') + ' · ' + n + ' × ' + n + ' 分块均值';
    $('size').textContent = '求解区域 ' + fmt(result.geometry.side_um) + ' µm 见方';
    host.querySelectorAll('[data-map]').forEach(b => b.setAttribute('aria-pressed', b.dataset.map === map));
    host.querySelectorAll('[data-port]').forEach(b => b.setAttribute('aria-pressed', b.dataset.port === port));
    $('matrix').querySelectorAll('[data-col]').forEach(el => el.classList.toggle('qf-excited', el.dataset.col === port));
    probe(px,py,locked);
  }

  function probe(x, y, pin) {
    const f = result.field, s = sample(), n = f.size;
    locked = pin;
    px = Math.max(0,Math.min(n-1,x));
    py = Math.max(0,Math.min(n-1,y));
    $('cross').style.left = (px+.5)/n*100 + '%';
    $('cross').style.top = (n-py-.5)/n*100 + '%';
    $('pin').textContent = locked ? '解锁读数' : '锁定读数';
    const label = ['无金属','Q1','R1','XY','地'][f.mask[py][px]];
    $('coordinate').textContent = label + ' · (' + fmt(coordinate(px,0),6) + ', ' + fmt(coordinate(py,1),6) + ') µm';
    $('reading').textContent = '电势 ' + fmt(s.potential_v[py][px]) + ' V　|E| ' +
      fmt(s.field_kv_m[py][px]) + ' kV/m';
  }
  function move(event, click) {
    if (!result || (!click && locked)) return;
    const box = canvas.getBoundingClientRect(), n = result.field.size;
    probe(Math.floor(n*(event.clientX-box.left)/box.width), n-1-Math.floor(n*(event.clientY-box.top)/box.height), click);
  }
  canvas.onpointermove = e => { if (e.pointerType !== 'touch') move(e,false); };
  canvas.onclick = e => move(e,true);
  canvas.onkeydown = e => {
    if (!result) return;
    const shifts = {ArrowUp:[0,1],ArrowDown:[0,-1],ArrowLeft:[-1,0],ArrowRight:[1,0],Enter:[0,0],Escape:[0,0]};
    if (!Object.hasOwn(shifts, e.key)) return;
    e.preventDefault();
    const [dx,dy] = shifts[e.key];
    probe(px+dx,py+dy,e.key === 'Enter' ? !locked : e.key !== 'Escape');
  };
  $('pin').onclick = () => { if (result) probe(px,py,!locked); };
  $('output').addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!result || !b) return;
    if (b.dataset.port || b.dataset.qfSwitch) port = b.dataset.port || b.dataset.qfSwitch;
    else if (b.dataset.map) map = b.dataset.map;
    else return;
    draw();
  });

  function matrixTable(matrix, interactive) {
    return `<table class="qf-table"><thead><tr><th scope="col">端口</th>
      ${names.map(t => `<th data-col="${t}" scope="col">${interactive ?
        `<button type="button" title="将 ${t} 设为 1 V 激励端" data-qf-switch="${t}">${t}</button>` : t}</th>`).join('')}
      </tr></thead><tbody>${matrix.map((row,i) => `<tr><th scope="row">${names[i]}</th>
        ${row.map((v,j) => `<td title="${v} fF" data-col="${names[j]}" class="${i===j?'qf-diag':''}">${fmt(v,5)}</td>`).join('')}
        </tr>`).join('')}</tbody></table>`;
  }

  function observables(r) {
    const en = r.energy;
    return [
      ['Q1–R1 互电容', en.mutual_ff.q1_r1, 'fF'],
      ['总岛电容 CΣ', en.capacitance_ff, 'fF'],
      ['频率 f₀₁', en.spectrum?.f01_ghz, 'GHz'],
      ['非谐性 α', en.spectrum?.anharmonicity_mhz, 'MHz'],
    ];
  }

  function renderDiff() {
    const prior = previous && observables(previous);
    $('stats').innerHTML = observables(result).map(([name, value, unit],i) => {
      const diff = prior && Number.isFinite(prior[i][1]) && Number.isFinite(value) ?
        `<span class="qf-delta">较上次 ${signed(value - prior[i][1])} ${unit}</span>` : '';
      return `<div>${name}<b>${fmt(value,7)} <small>${unit}</small></b>${diff}</div>`;
    }).join('');
    $('changes').hidden = !prior;
    if (!prior) return;
    function conditions(r) {
      const {geometry:g, medium:m, grid, circuit:c} = r.request;
      const items = {'版图来源':g.source==='a01'?'A01 补绘':g.file_id, '网格':grid};
      if (g.source === 'gds') for (const [k,label] of Object.entries(layers)) {
        items[label+' 层'] = g.layers[k]?.join('/') || '无';
      }
      for (const [k,[label,unit]] of Object.entries(inputs)) {
        const value = g[k] ?? m[k] ?? c[k];
        if (value != null) items[label] = fmt(value,9) + ' ' + unit;
      }
      items['终接条件'] = terms[c.termination];
      return items;
    }
    const a = conditions(previous), b = conditions(result);
    const changed = [...new Set([...Object.keys(b),...Object.keys(a)])].filter(k => a[k] !== b[k]);
    $('changes').innerHTML = `<summary>${changed.length ? '查看与上次求解的 ' + changed.length + ' 处条件变化' :
      '上次求解采用相同设置'} · ${esc(previous.sha256.slice(0,12))}…</summary>
      <div class="qf-change-list">${changed.map(k => `<span>${esc(k)}　${esc(a[k] || '—')} → ${esc(b[k] || '—')}</span>`).join('')}
      </div><div class="qf-note">上次结果　${prior.map(([name,v,u]) => name + ' ' + fmt(v,7) + ' ' + u).join(' · ')}</div>`;
  }

  const pair = (name,value) => `<div class="qf-pair"><span>${name}</span><b>${value}</b></div>`;
  function render() {
    const {geometry:g, energy:en, mesh:m, field:f, matrix_ff:matrix} = result;
    const spec = en.spectrum;
    renderDiff();
    $('matrix').innerHTML = matrixTable(matrix,true);
    $('links').innerHTML = [
      pair('Q1–XY 互电容', fmt(en.mutual_ff.q1_xy)+' fF'),
      pair('R1–XY 互电容', fmt(en.mutual_ff.r1_xy)+' fF'),
      pair('Q1 对地电容', fmt(en.ground_ff.Q1)+' fF')
    ].join('');
    $('term').textContent = terms[en.termination];
    $('energy').innerHTML = `
      <div class="qf-formula">CΣ = 几何等效 + 结电容<br>
        <b>${fmt(en.capacitance_ff,7)}</b> = ${fmt(en.geometry_ff,7)} + ${fmt(en.junction_ff)}　fF</div>
      <div class="qf-note">${en.termination === 'grounded' ? '外部端口均固定为零电势，几何等效电容取矩阵 Q1 对角项。'
          : '浮置端净电荷为零。消去浮置端后取 Q1 等效电容。'}</div>
      ${spec ? pair('f₀₁ / f₁₂',fmt(spec.f01_ghz)+' / '+fmt(spec.f12_ghz)+' GHz') +
      pair('非谐性 α', fmt(spec.anharmonicity_mhz)+' MHz') +
      pair('EJ,eff / h 与 EC / h', fmt(spec.ej_eff_ghz,5)+' 与 '+fmt(spec.ec_ghz,5)+' GHz') +
      pair('EJ,eff / EC', fmt(spec.ej_over_ec)) : `<div class="qf-warn">${esc(en.reason || '当前条件无法给出能谱。')}</div>`}`;
    $('design').disabled = !(spec && en.can_transfer);
    $('handoff').textContent = en.can_transfer
      ? '将提取值与电路假设带入试算，不登记正式参数。'
      : !spec ? '能谱复核未通过，暂不能带入。' : '参数化设计接受 1–1000 fF。当前电容超出范围，保留原值。';
    $('mesh').innerHTML = [
      pair('粗网格 → 细网格',m.coarse_grid+'² → '+m.grid+'²'),
      pair('细网格间距', fmt(m.pitch_um,5)+' µm'),
      pair('总电容相对差', pct(m.delta_c_percent)),
      pair('Q1–R1 互电容相对差', pct(m.delta_mutual_percent)),
      pair('f₀₁ 绝对差', fmt(m.delta_f_mhz,5)+' MHz'),
      '<div class="qf-note">两次离散结果之差以细网格为参照，不能替代精度证明。</div>',
      '<details><summary>粗网格矩阵与残差</summary>'+(m.coarse_matrix_ff ? matrixTable(m.coarse_matrix_ff,false) : '<p>粗网格复核失败，见下方提示。</p>') +
      pair('细网格最大电势残差',fmt(m.max_residual,4)+' V') +
      pair('互易偏差',fmt(m.reciprocity_ff,4)+' fF') + '</details>'
    ].join('');
    const warnings = result.warnings;
    $('warnings').innerHTML = warnings.length ? `<div class="qf-warn">${warnings.map(w => '<div>'+esc(w)+'</div>').join('')}</div>` : '';
    const conv = en.convergence, gaps = g.gaps_um;
    $('readback').textContent = '版图读回 · Q1 面积 ' + fmt(g.area_um2.q1,7) + ' µm² · 间隙 R1–Q1 ' +
      fmt(gaps.r1_q1) + ' µm / XY–Q1 ' + fmt(gaps.xy_q1) + ' µm';
    $('check').textContent = m.coarse_matrix_ff ?
      '粗细网格差 · CΣ ' + pct(m.delta_c_percent) + ' / Q1–R1 ' + pct(m.delta_mutual_percent) :
      '粗网格复核失败，请加密网格';
    $('check').hidden = false;
    $('audit-detail').innerHTML = `
      <p>几何来源　${g.source==='gds' ? '交付 GDS · ' + esc(choice()?.filename || g.file_id) :
        'A01 补绘 · Q1 臂宽 ' + fmt(result.request.geometry.q1_arm_pct) + '%'}</p>
      <p>Q1 面积　版图 ${fmt(g.area_um2.q1,7)} µm² · 网格 ${fmt(m.areas_um2.Q1,7)} µm²</p>
      <p>导体最小间隙　R1–Q1　${fmt(gaps.r1_q1)} µm · XY–Q1　${fmt(gaps.xy_q1)} µm</p>
      <p>计算域左下角　(${g.origin_um.map(v => fmt(v)).join(', ')}) µm</p>
      <p>图层映射　<code>${esc(JSON.stringify(g.layers))}</code></p>
      <p>静电求解　${esc(result.solver.version)} · 能谱模型　${esc(en.solver.name)} ${esc(en.solver.version)} · ng = ${fmt(en.solver.ng)}</p>
      <p>几何 SHA-256　<code>${esc(g.gds_sha256)}</code></p>
      ${conv ? `<p>能谱截断复核　ncut = ${fmt(conv.ncut)} / ${fmt(conv.check_ncut)} · 最大偏差 ${fmt(conv.max_delta_mhz)} MHz</p>` : ''}
      <p>分析 SHA-256　<code>${esc(result.sha256)}</code></p>`;
    locked = false;
    px = py = Math.floor(f.size/2);
    $('output').hidden = false;
    draw();
  }

  function status(state, message) {
    $('state').dataset.state = state;
    $('state').textContent = message;
    const busy = state === 'running';
    $('submit').disabled = busy || !canRun();
    $('narrow').disabled = busy;
    $('submit').textContent = busy ? '求解中…' : '求解电场与能谱';
  }

  // Changing any assumption invalidates all export and hand-off actions, even
  // while a solve is still running. Keep just one prior result for comparison.
  function invalidate() {
    sequence++;
    if (result) previous = result;
    result = blob = null;
    $('output').hidden = true;
    $('check').hidden = true;
    for (const key of ['json','csv','samples','design','review','archive','queue']) $(key).disabled = true;
    status('pending', canRun() ? '设置已变更，请重新求解。' : '请先部署 A01 补绘资料或导入交付 GDS。');
  }

  async function submit() {
    if (!live() || !canRun()) return;
    invalidate();
    if (!form.reportValidity()) return;
    const seq = sequence;
    try {
      const request = payload();
      status('running', '正在逐端求解电势、提取电容矩阵并复核两档网格…');
      const response = await fetchResponse('/device/field', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(request)
      });
      const raw = await response.blob(), report = JSON.parse(await raw.text());
      if (!live() || seq !== sequence) return;
      const matches = (a,b) => a && typeof a === 'object' ?
        b && Object.keys(a).every(k => matches(a[k],b[k])) : a === b;
      if (!matches(request, report.request) || !/^[a-f0-9]{64}$/.test(report.sha256) ||
          (request.geometry.source === 'gds' && request.geometry.sha256 !== report.geometry.gds_sha256)) {
        throw new Error('结果与输入或文件版本不匹配，请刷新核对。');
      }
      result = report;
      blob = raw;
      render();
      for (const key of ['json','csv','samples','review','archive','queue']) $(key).disabled = false;
      const g = request.geometry;
      const label = a01() ? 'A01 补绘 · 臂宽 ' + g.q1_arm_pct + '%' : '交付 GDS · ' + choice().filename;
      status('done', label + '　/　' + request.grid + '² 网格　/　' +
        (result.energy.status === 'predicted' ? '条件预测' : '能谱未通过复核') + ' · 仅供试算');
    } catch (err) {
      if (!live() || seq !== sequence) return;
      result = null;
      invalidate();
      status('error', '求解未完成。' + err.message);
    }
  }

  form.oninput = event => {
    if (event.target === source) sourceChanged();
    if (event.target === $('file')) fileChanged();
    invalidate();
  };
  form.onsubmit = event => { event.preventDefault(); submit(); };
  $('reset').onclick = () => { reset(); invalidate(); if (hasA01) submit(); };
  $('narrow').onclick = () => { $('q1_arm_pct').value = 25; submit(); };
  $('design').onclick = () => { if (live() && result?.energy.can_transfer) toDesign(result); };
  $('review').onclick = () => { if (live() && result) toReview(result.request); };
  $('archive').onclick = () => result && window.archiveQubitStudy($('archive'), post, result.request,
    result.sha256, live, toast);
  $('queue').onclick = () => result && window.archiveQubitStudy($('queue'), post, result.request,
    result.sha256, live, toast, true);
  const base = () => 'SQ01-field-' + result.sha256.slice(0,12);
  $('json').onclick = () => { if (result) saveBlob(blob, base() + '.json'); };
  function download(rows, suffix) {
    const csv = rows.map(row => row.join(',')).join('\r\n') + '\r\n';
    saveBlob(new Blob(['\ufeff', csv], {type:'text/csv;charset=utf-8'}), base() + suffix + '.csv');
  }
  $('csv').onclick = () => {
    if (!result) return;
    const {mesh:m} = result;
    const rows = [['grid','row_terminal','Q1_ff','R1_ff','XY_ff','report_sha256']];
    for (const [grid, matrix] of [[m.grid,result.matrix_ff],[m.coarse_grid,m.coarse_matrix_ff]]) {
      matrix?.forEach((row,i) => rows.push([grid, names[i], ...row, result.sha256]));
    }
    download(rows, '-matrix');
  };
  $('samples').onclick = () => {
    if (!result) return;
    const {field:f} = result, s = sample();
    const rows = [['excited_1v','x_um','y_um','metal','potential_z0_v','field_z_um','field_kv_m']];
    for (let y=0; y<f.size; y++) for (let x=0; x<f.size; x++) {
      rows.push([port, coordinate(x,0), coordinate(y,1), ['none',...names,'ground'][f.mask[y][x]],
        s.potential_v[y][x], f.z_um, s.field_kv_m[y][x]]);
    }
    download(rows, '-' + port + '-samples');
  };

  reset();
  if (hasA01) {
    if (initialGap) $('r1_q1_gap_um').value = initialGap;
    if (host.clientWidth < 1020) setup.open = false;
    return submit();
  }
  status('pending', canRun() ? '请选择交付 GDS 及各电极对应图层。' : '请先部署 A01 补绘资料或导入交付 GDS。');
};
