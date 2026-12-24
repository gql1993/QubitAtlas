'use strict';

// All curves are evaluated on the server. The cursor always points to an
// actual sample. In particular there is no interpolation across half-flux.
window.mountQubitDesign = function ({host, data, selections, fetchResponse, saveBlob, esc, active, fieldSeed, post, toast}) {
  const defaults = data.design_defaults;
  const axes = {
    ic1_na: {name: 'JJ-A 临界电流', short: 'Ic₁', unit: 'nA', min: .01, max: 500},
    ic2_na: {name: 'JJ-B 临界电流', short: 'Ic₂', unit: 'nA', min: .01, max: 500},
    flux_phi0: {name: 'SQUID 外磁通比', short: 'Φ/Φ₀', unit: 'Φ₀', min: -1, max: 1},
    capacitance_ff: {name: '总岛电容', short: 'CΣ', unit: 'fF', min: 1, max: 1000},
  };
  const keys = Object.keys(axes);
  const series = [
    ['f01_ghz', 'f₀₁', '#1e60b1'],
    ['f12_ghz', 'f₁₂', '#087f79'],
    ['e02_ghz', '(E₂ − E₀)/h', '#7950a2'],
    ['anharmonicity_mhz', 'α', '#a25715'],
  ];
  const labels = {current: '临界电流与能谱', flux: '磁通调谐', capacitance: '电容与非谐性', inverse: '敏感性与反向设计'};
  const modes = {example: '示例假设', manual: '手动假设', records: '器件记录'};
  const byId = name => host.querySelector('#qd-' + name);
  const fmt = (x, n = 6) => !Number.isFinite(x) ? '—' : Number(x.toPrecision(n)).toString();
  const unitLabel = k => k === 'flux_phi0' ? axes[k].short : axes[k].short + ' · ' + axes[k].unit;
  const visible = () => host.isConnected && active();
  const validRecord = r => !r.stale && ['confirmed','candidate'].includes(r.status)
    && !['conflict','retired'].includes(r.dictionary_status);
  let responseBlob, analysis, busy = false, serial = 0, tab = 'current', junction = 'ic1_na';
  let point = 0, locked = false, moveCursor;
  const axis = () => ({current: junction, flux: 'flux_phi0', capacitance: 'capacitance_ff'})[tab];

  function input(k, field, value) {
    const spec = axes[k], count = field === 'points';
    const label = spec.name + ' ' + ({input:'基线', start:'起点', stop:'终点', points:'点数'})[field];
    return `<input type="number" aria-label="${label}" required id="qd-${field}-${k}" value="${esc(value)}"
      min="${count ? 3 : spec.min}" max="${count ? 301 : spec.max}" step="${count ? 1 : 'any'}">`;
  }
  function baseRow(k) {
    const values = data.parameters.find(p => p.key === k)?.values.filter(validRecord) || [];
    const selected = selections?.[k] || '';
    return `<label class="qd-value"><span>${axes[k].name}<small>${unitLabel(k)}</small></span>
      ${input(k, 'input', defaults.inputs[k])}
      <select id="qd-record-${k}" aria-label="${axes[k].name} 记录" hidden disabled required>
      <option value="">${values.length ? '选择记录' : '暂无可用记录'}</option>
      ${values.map(v => `<option value="${esc(v.id)}" ${selected === v.id ? 'selected' : ''}>
         ${esc(v.value)} · ${v.status === 'confirmed' ? '已确认' : '候选'} · ${esc(v.source_ref)} · ${esc(v.id)}</option>`).join('')}
      </select></label>`;
  }
  function scanRow(k) {
    return `<div class="qd-range"><span>${unitLabel(k)}</span>
      ${['start','stop','points'].map(f => input(k, f, defaults.scans[k][f])).join('')}</div>`;
  }

  host.innerHTML = `<div class="qd-work">
    <header class="dv-bar dv-header">
      <div><div class="overview-eyebrow">SQ-01 / Q1 · SQUID TRANSMON</div>
        <h1>Q1 参数化设计 <span class="badge orange">条件预测 · 未标定</span></h1>
      </div>
      <div class="dv-actions"><a href="#device/OBJ-Q1/trace">← 器件追溯</a>
        <a href="#device/OBJ-Q1/field">版图场求解 ↗</a>
        <button type="button" id="qd-csv" disabled>↓ 扫描 CSV</button>
        <a href="#device/OBJ-Q1/studies">研究归档 ↗</a>
        <button type="button" id="qd-archive" disabled>重算并归档</button>
        <button type="button" id="qd-queue" disabled>加入归档队列</button>
        <button type="button" id="qd-json" disabled>↓ 复算 JSON</button></div>
    </header>
    ${fieldSeed === null ? '<div class="notice">上次场求解结果已不在当前会话中。请返回版图场求解重新计算。</div>' : ''}
    ${fieldSeed ? `<div class="notice">初始基线来自静电提取报告 ${esc(fieldSeed.sha256.slice(0,16))}…，CΣ = ${fmt(fieldSeed.inputs.capacitance_ff,8)} fF。反向搜索默认固定此电容，可在约束中解锁。更改基线会移除导出报告的来源引用，原版图保持不变。</div>` : ''}
    <nav class="qd-tabs" aria-label="设计分析类型">
      ${Object.entries(labels).map(([k,t], i) => `<button id="qd-tab-${k}" type="button" data-analysis="${k}"
         aria-pressed="${i === 0}"><span>0${i + 1}</span> ${t}</button>`).join('')}
    </nav>
    <div class="qd-body">
      <details open id="qd-setup" class="panel">
        <summary><b>基线与扫描设置</b><span id="qd-source"></span></summary>
        <form id="qd-form">
          <div class="qd-base">
            <div class="qd-pair"><label for="qd-mode">输入来源</label>
              <select id="qd-mode">${Object.entries(modes).map(([v,t]) => `<option value="${v}">${t}</option>`).join('')}</select></div>
            ${keys.map(baseRow).join('')}
            <p class="dv-note" id="qd-mode-note"></p>
          </div>
          <div class="qd-bounds">
            <h3>各轴独立扫描</h3>
            <div class="qd-range qd-labels"><span>参数</span><span>起点</span><span>终点</span><span>点数</span></div>
            ${keys.map(scanRow).join('')}
            <p class="dv-note">每次只改一项，其余固定于基线。每轴 3–301 点，含两端。</p>
          </div>
          <div class="qd-run">
            <div class="dv-actions">
              <button type="submit" class="primary" id="qd-submit">计算全部分析</button>
              <button type="button" id="qd-reset">重置输入与范围</button>
            </div>
          </div>
        </form>
      </details>
      <div class="qd-results">
        <div id="qd-status" role="status"></div>
        <section class="panel" id="qd-chart" hidden>
          <div class="dv-bar"><h2 id="qd-chart-name"></h2>
            <div id="qd-junction" aria-label="调整的结">
              <button type="button" data-junction="ic1_na" aria-pressed="true">JJ-A</button>
              <button type="button" data-junction="ic2_na" aria-pressed="false">JJ-B</button>
            </div>
          </div>
          <div id="qd-kpi"></div>
          <div class="qd-legends">
            ${series.map(([id,title,c],i) => `<label><i style="background:${c}"></i>${title}${i===2
              ? '<input id="qd-e02" type="checkbox" aria-label="显示第二激发能级相对基态能量">' : ''}</label>`).join('')}
            <span id="qd-weak" hidden></span>
          </div>
          <div id="qd-plot" tabindex="0" role="slider" aria-label="读取扫描点" aria-valuemin="1"></div>
          <div id="qd-inspector">
            <div class="dv-bar"><strong id="qd-coordinate"></strong>
              <div class="dv-actions">
                <button type="button" id="qd-pin">锁定读数</button>
                <button type="button" id="qd-use-point" title="将当前扫描点设为手动假设，重新计算全部分析">用此点重算</button>
              </div></div>
            <div id="qd-readout"></div>
            <div class="dv-note">悬停或用左右键逐点读取，点击曲线锁定。选点重算会将基线转为手动假设。</div>
          </div>
          <p id="qd-target"></p>
          <details id="qd-details">
            <summary id="qd-table-label"></summary><div id="qd-table"></div>
          </details>
        </section>
        <div id="qd-inverse" hidden></div>
        <div id="qd-provenance" hidden></div>
      </div>
    </div>
  </div>`;
  const work = host.querySelector('.qd-work');
  const setup = byId('setup'), form = byId('form'), mode = byId('mode'), plot = byId('plot');
  const inverse = window.mountQubitInverse({host:byId('inverse'), data, esc, adopt, change:invalidate, submit,
    fieldCap:fieldSeed?.inputs.capacitance_ff});
  function setMode(next, values) {
    mode.value = next;
    const records = next === 'records';
    for (const k of keys) {
      const entry = byId('input-' + k), selector = byId('record-' + k);
      entry.hidden = entry.disabled = records;
      selector.hidden = selector.disabled = !records;
      if (values) entry.value = values[k];
    }
    byId('source').textContent = modes[next];
    byId('mode-note').innerHTML = records ? '只列有效记录，假设标记保留。<a href="#device/OBJ-Q1">登记参数 ↗</a>'
      : next === 'example' ? '修改数值会切换到手动假设。' : '仅在本次分析使用，不会写入工程参数。';
  }
  function setStatus(text, kind = '') {
    byId('status').className = kind;
    byId('status').textContent = text;
  }
  function refreshButtons() {
    byId('queue').disabled = byId('archive').disabled = byId('json').disabled = byId('csv').disabled = !analysis;
    byId('submit').disabled = busy;
    inverse.busy?.(busy);
    byId('submit').textContent = busy ? '正在计算…' : '计算全部分析';
  }
  function invalidate() {
    ++serial;
    analysis = responseBlob = moveCursor = null;
    busy = false;
    byId('chart').hidden = byId('provenance').hidden = true;
    setStatus('设置已更改，请重新计算。', 'qd-notice');
    inverse.invalidate();
    refreshButtons();
  }
  function payload() {
    const body = {project_id:'PRJ-SQ01', mode:mode.value, scans:{}};
    const records = mode.value === 'records';
    if (records) body.value_ids = {};
    if (mode.value === 'manual') body.inputs = {};
    for (const k of keys) {
      if (records) body.value_ids[k] = byId('record-' + k).value;
      if (body.inputs) body.inputs[k] = byId('input-' + k).valueAsNumber;
      const scan = body.scans[k] = {};
      for (const f of ['start','stop','points']) scan[f] = byId(f+'-'+k).valueAsNumber;
      if (scan.stop <= scan.start) throw new Error(axes[k].name + '的扫描终点须大于起点。');
    }
    if (fieldSeed && body.inputs && keys.every(k => body.inputs[k] === fieldSeed.inputs[k])) {
      body.field_reference_sha256 = fieldSeed.sha256;
    }
    try {
      return {...body, ...inverse.read()};
    } catch (err) {
      if (tab !== 'inverse') switchTab('inverse');
      throw err;
    }
  }
  function adopt(values) {
    setMode('manual', values);
    invalidate();
    switchTab('current');
    submit();
    work.scrollIntoView({block:'start'});
  }
  function validateResult(r, request) {
    if (request.mode !== r.mode || !r.sha256 || !r.inputs || !r.baseline) throw new Error('分析来源不完整，请重新计算。');
    for (const k of keys) {
      const points = r.scans?.[k];
      if (!Number.isFinite(r.inputs[k]) || !Array.isArray(points) || points.length !== request.scans[k].points
        || points.some((p,i) => !Number.isFinite(p.x) || i && p.x <= points[i-1].x
        || !Number.isFinite(p.ej_over_ec) || series.some(([key]) => !Number.isFinite(p[key])))) {
        throw new Error(axes[k].name + '扫描点缺失或无效，请核对范围及采样精度。');
      }
    }
  }
  async function submit() {
    if (busy) return;
    invalidate();
    const attempt = serial;
    if (!form.checkValidity()) {
      setup.open = true;
      form.reportValidity();
      setStatus('请核对基线输入与各轴的扫描范围。', 'qd-error');
      return;
    }
    try {
      const request = payload();
      busy = true;
      refreshButtons();
      setStatus('正在计算双结能谱与设计候选…');
      const response = await fetchResponse('/device/design', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(request),
      });
      const blob = await response.blob(), result = JSON.parse(await blob.text());
      if (!visible() || attempt !== serial) return;
      validateResult(result, request);
      analysis = result;
      responseBlob = blob;
      setStatus('');
      inverse.render(result);
      render();
      byId('provenance').hidden = false;
      byId('provenance').innerHTML = `${(result.warnings || []).map(s => `<p>${esc(s)}</p>`).join('')}
        <details><summary>计算依据与摘要</summary>
          <p>${esc(modes[result.mode])} · ${keys.map(k => axes[k].short + ' = ' + esc(result.inputs[k])
            + (k === 'flux_phi0' ? '' : ' ' + axes[k].unit)).join(' / ')}</p>
          <p>双结可调 Transmon，偏置电荷 n<sub>g</sub> = 0，忽略回路电感。α = f₁₂ − f₀₁。浅橙色区表示 EJ/EC 小于 20 的采样点，需另行评估电荷色散。曲线未校准温度、测量功率和环境作用。</p>
          <code>SHA-256　${esc(result.sha256)}</code>
        </details>`;
    } catch (err) {
      if (!visible() || attempt !== serial) return;
      invalidate();
      setStatus(err.message, 'qd-error');
    } finally {
      if (visible() && attempt === serial) { busy = false; refreshButtons(); }
    }
  }

  function switchTab(next) {
    if (next !== tab) {
      const enteringDesign = next === 'inverse', leavingDesign = tab === 'inverse';
      if (enteringDesign || leavingDesign) setup.open = leavingDesign && work.clientWidth > 700;
      tab = next;
      work.classList.toggle('qd-full', enteringDesign);
      byId('inverse').hidden = !enteringDesign;
      work.querySelectorAll('[data-analysis]').forEach(b =>
        b.setAttribute('aria-pressed', String(b.dataset.analysis === tab)));
    }
    render();
  }

  function render() {
    const k = axis();
    byId('chart').hidden = !analysis || !k;
    if (!analysis || !k) return;
    const rows = analysis.scans[k];
    const min = Math.min(...rows.map(p => p.f01_ghz));
    const max = Math.max(...rows.map(p => p.f01_ghz));
    const alpha = rows.map(p => p.anharmonicity_mhz);
    const delta = max - min;
    byId('chart-name').textContent = axes[k].name + ' · ' + rows.length + ' 点';
    byId('junction').hidden = tab !== 'current';
    host.querySelectorAll('[data-junction]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.junction === junction)));
    const kpis = [['基线 f₀₁ · GHz', fmt(analysis.baseline.f01_ghz,7)],
      ['扫描 f₀₁ · GHz', fmt(min,5) + ' – ' + fmt(max,5)],
      [tab === 'flux' ? '调谐跨度 · MHz' : '频率跨度 · MHz', fmt(delta * 1000,6)],
      ['非谐性 α · MHz', fmt(Math.min(...alpha),5) + ' ~ ' + fmt(Math.max(...alpha),5)]];
    byId('kpi').innerHTML = kpis.map(([label,value]) => `<div>${label}<b>${value}</b></div>`).join('');
    const weak = rows.filter(r => r.ej_over_ec < 20).length;
    byId('weak').hidden = !weak;
    byId('weak').textContent = 'EJ/EC < 20 · ' + weak + ' 点';
    byId('target').textContent = goalNote(k);
    byId('details').open = false;
    byId('table').replaceChildren();
    byId('table-label').textContent = '逐点结果 · ' + rows.length + ' 行';
    const base = analysis.inputs[k];
    point = rows.reduce((best,r,i) => Math.abs(r.x-base) < Math.abs(rows[best].x-base) ? i : best,0);
    locked = false;
    chart();
  }

  function goalNote(k) {
    const {requirement:req, baseline, inputs} = analysis;
    if (!req) return '当前没有可直接用于频率对照的项目指标。';
    const flux = req.condition.flux_phi0;
    const applicable = Math.abs(inputs.flux_phi0 - flux) <= 1e-9;
    let note = `项目 f₀₁ 指标 ${req.min}–${req.max} GHz，条件为 ${flux} Φ₀` +
      (Number.isFinite(req.condition.temperature_k) ? `、${req.condition.temperature_k} K` : '') + '。';
    if (k === 'flux_phi0') {
      const sample = analysis.scans[k].find(r => Math.abs(r.x-flux) <= 1e-9);
      note += sample ? `此磁通处的预测为 ${fmt(sample.f01_ghz)} GHz。` : '本次扫点未命中指定磁通。';
    } else if (!applicable) note += `本次扫描固定在 ${inputs.flux_phi0} Φ₀，磁通条件不同。`;
    else note += `基线频率${baseline.f01_ghz >= req.min && baseline.f01_ghz <= req.max ? '落在' : '偏离'}该区间。`;
    return note + '温度未进入求解，不能据此验收。';
  }

  function populateTable() {
    if (!analysis || !axis() || !byId('details').open || byId('table').childElementCount) return;
    const headings = [unitLabel(axis()), 'f₀₁ · GHz','f₁₂ · GHz','(E₂−E₀)/h · GHz','α · MHz','EJ/h · GHz','EC/h · GHz','EJ/EC'];
    byId('table').innerHTML = `<table><thead><tr>${headings.map(h => '<th>'+h+'</th>').join('')}</tr></thead>
      <tbody>${analysis.scans[axis()].map(p => `<tr>${[p.x, ...series.map(([id]) => p[id]),p.ej_eff_ghz,p.ec_ghz,p.ej_over_ec]
        .map(x => `<td title="${x}">${fmt(x,9)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  }

  function chart() {
    const k = axis(), width = plot.clientWidth;
    if (!analysis || !k || !width || !visible()) return;
    const rows = analysis.scans[k], showE2 = byId('e02').checked;
    const count = rows.length, x0 = rows[0].x, x1 = rows[count-1].x;
    const compact = width < 500, height = compact ? 329 : 373;
    const left = compact ? 52 : 69, right = width - (compact ? 23 : 37);
    const span = right-left;
    const x = t => left + span * (t-x0)/(x1-x0);
    const upper = [23, Math.round(height * .51)], lower = [upper[1]+36, height-48];
    const lines = series.filter((s,i) => i !== 2 || showE2);
    const shapes = [];
    const line = (x0,y0,x1,y1,styles = '') =>
      `<line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}" ${styles}/>`;
    const text = (x,y,s,anchor='middle',style='') =>
      `<text x="${x}" y="${y}" text-anchor="${anchor}" ${style}>${s}</text>`;
    // One shared physical x scale. The two y scales use different, labelled units.
    function panel(indices, bounds, title, intervals) {
      const [top,bottom] = bounds;
      const values = rows.flatMap(p => indices.map(([key]) => p[key]));
      const lo = Math.min(...values), hi = Math.max(...values);
      const margin = Math.max((hi-lo) * .09, Math.max(1,Math.abs(lo)) * 1e-9);
      const low = lo-margin, high = hi+margin;
      const y = v => bottom - (bottom-top) * (v-low)/(high-low);
      shapes.push(text(left,top-8,title,'start','class="qd-axis"'));
      // Cell boundaries are halfway between neighbouring samples.
      let start = null;
      for (let i=0; i<=count; i++) {
        if (rows[i]?.ej_over_ec < 20) start ??= i;
        else if (start != null) {
          const l = start === 0 ? left : (x(rows[start].x)+x(rows[start-1].x))/2;
          const r = i === count ? right : (x(rows[i].x)+x(rows[i-1].x))/2;
          shapes.push(`<rect x="${l}" y="${top}" width="${r-l}" height="${bottom-top}" fill="#fff4df"/>`);
          start = null;
        }
      }
      // Rounded divisions, kept within the data bounds even on very narrow scans.
      const rawStep = (high-low) / intervals;
      const pow = 10**Math.floor(Math.log10(rawStep));
      const step = [1,1.5,2,2.5,3,4,5,6,8,10].find(v => v * pow >= rawStep) * pow;
      for (let i=0; i<intervals+1; i++) {
        const v = (Math.ceil(low/step)+i)*step;
        if (v > high) break;
        shapes.push(line(left,y(v),right,y(v),'stroke="#dce6ef" stroke-dasharray="3,3"'),
          text(left-7,y(v)+4,fmt(v,compact ? 5 : 7),'end'));
      }
      shapes.push(line(left,top,left,bottom,'stroke="#b6c6dc"'),line(left,bottom,right,bottom,'stroke="#b6c6dc"'));
      if (low < 0 && high > 0) shapes.push(line(left,y(0),right,y(0),'stroke="#a5b5c8"'));
      return y;
    }
    const y1 = panel(lines.slice(0,-1), upper, '能谱 · GHz', 5);
    const y2 = panel(lines.slice(-1), lower, '非谐性 α · MHz', 3);
    const yOf = (key, v) => (key === 'anharmonicity_mhz' ? y2 : y1)(v);
    const n = Math.max(2,Math.min(k === 'flux_phi0' ? 8 : 10, 2*Math.floor(span/132)));
    for (let i=0;i<=n;i++) {
      const v = x0 + (x1-x0)*i/n;
      const vLabel = Math.abs(v) < (x1-x0)*1e-13 ? 0 : v;
      for (const bounds of [upper,lower]) shapes.push(line(x(v),bounds[0],x(v),bounds[1],'stroke="#e2e9f3"'));
      shapes.push(text(x(v),lower[1]+16,fmt(vLabel,compact ? 4 : 6), i === n ? 'end' : i === 0 ? 'start' : 'middle'));
    }
    shapes.push(text((left+right)/2,height-6, axes[k].name + ' · ' + unitLabel(k),'middle','class="qd-axis"'));
    const base = analysis.inputs[k];
    if (x0 <= base && base <= x1) {
      for (const bounds of [upper,lower]) shapes.push(line(x(base),bounds[0],x(base),bounds[1],'stroke="#6f8298" stroke-dasharray="4 4"'));
      shapes.push(text(right,upper[0]-8,'┄ 基线 '+fmt(base),'end'));
    } else shapes.push(text(right,upper[0]-8,'基线在范围外','end'));
    for (const [key,_,color] of lines) {
      const points = rows.map(p => x(p.x).toFixed(3)+','+yOf(key,p[key]).toFixed(3)).join(' ');
      shapes.push(`<polyline points="${points}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linejoin="round"
        stroke-linecap="round" ${key === 'f12_ghz' ? 'stroke-dasharray="6 3"':''}/>`);
      if (rows.length <= 21) {
        for (const p of rows) shapes.push(`<circle cx="${x(p.x)}" cy="${yOf(key,p[key])}" r="2.6" fill="${color}"/>`);
      }
    }
    plot.innerHTML = `<svg viewBox="0 0 ${width} ${height}" aria-hidden="true">
      ${shapes.join('')}
      <g class="qd-cursor">
        ${[upper,lower].map(([t,b]) => line(0,t,0,b,'stroke="#35577a"')).join('')}
        ${lines.map(([,_,color]) => `<circle cx="0" r="4.3" fill="${color}" stroke="#fff" stroke-width="1.6"/>`).join('')}
      </g></svg>`;
    const cursor = plot.querySelector('.qd-cursor');
    const dots = cursor.querySelectorAll('circle');
    plot.setAttribute('aria-valuemax',count);
    moveCursor = (i, pin, fromMouse=false) => {
      if (fromMouse) i = Math.round((i - plot.getBoundingClientRect().left - left)/span * (count-1));
      point = Math.max(0,Math.min(i,count-1));
      locked = pin;
      const r = rows[point];
      cursor.setAttribute('transform',`translate(${x(r.x)},0)`);
      lines.forEach(([key],j) => dots[j].setAttribute('cy',yOf(key,r[key])));
      const label = `${axes[k].short} = ${fmt(r.x,10)}${k === 'flux_phi0' ? '' : ' ' + axes[k].unit}`;
      plot.setAttribute('aria-valuenow',point+1);
      plot.setAttribute('aria-valuetext',label + '，f01 ' + fmt(r.f01_ghz,8) + ' GHz，非谐性 ' + fmt(r.anharmonicity_mhz,8) + ' MHz');
      byId('coordinate').textContent = label + '　·　第 '+ (point+1) +' 点';
      byId('pin').textContent = locked ? '解除锁定' : '锁定读数';
      byId('readout').innerHTML = lines.map(([key,name,color]) =>
        `<div style="color:${color}">${name} · ${key === 'anharmonicity_mhz' ? 'MHz' : 'GHz'}<b>${fmt(r[key],8)}</b></div>`).join('') +
        `<div class="${r.ej_over_ec < 20 ? 'qd-warn':''}">EJ/EC<b>${fmt(r.ej_over_ec,7)}</b></div>`;
    };
    moveCursor(point,locked);
  }

  function csv() {
    const columns = ['f01_ghz','f12_ghz','e02_ghz','anharmonicity_mhz','ej_eff_ghz','ec_ghz','ej_over_ec'];
    const rows = [['axis','index',...keys,...columns,'source','report_sha256'].join(',')];
    for (const k of keys) analysis.scans[k].forEach((p,i) => {
      const actual = {...analysis.inputs,[k]:p.x};
      rows.push([k,i+1,...keys.map(a=>actual[a]),...columns.map(a=>p[a]),analysis.mode,analysis.sha256].join(','));
    });
    saveBlob(new Blob(['\uFEFF'+rows.join('\r\n')+'\r\n'], {type:'text/csv;charset=utf-8'}),
      'SQ01-Q1-scans-'+analysis.sha256.slice(0,10)+'.csv');
  }
  mode.onchange = () => {
    if (mode.value === 'manual' && analysis?.mode === 'records') setMode('manual', analysis.inputs);
    else setMode(mode.value, mode.value === 'example' ? defaults.inputs : null);
    invalidate();
  };
  form.oninput = e => {
    if (e.target === mode) return;
    if (e.target.id.startsWith('qd-input-') && mode.value === 'example') setMode('manual');
    invalidate();
  };
  form.onsubmit = e => { e.preventDefault(); submit(); };
  byId('reset').onclick = () => {
    form.reset();
    setMode('example', defaults.inputs);
    invalidate();
  };
  byId('json').onclick = () => analysis && saveBlob(responseBlob,'SQ01-Q1-design-'+analysis.sha256.slice(0,10)+'.json');
  byId('archive').onclick = () => analysis && window.archiveQubitStudy(byId('archive'), post, payload(),
    analysis.sha256, visible, toast);
  byId('queue').onclick = () => analysis && window.archiveQubitStudy(byId('queue'), post, payload(),
    analysis.sha256, visible, toast, true);
  byId('csv').onclick = () => analysis && csv();
  byId('e02').onchange = chart;
  byId('details').ontoggle = populateTable;
  byId('pin').onclick = () => moveCursor?.(point,!locked);
  byId('use-point').onclick = () => {
    if (!analysis || !axis() || busy) return;
    const key = axis();
    setMode('manual', {...analysis.inputs, [key]:analysis.scans[key][point].x});
    submit();
  };
  plot.onpointermove = e => {
    if (!locked && e.pointerType !== 'touch') moveCursor?.(e.clientX,false,true);
  };
  plot.onclick = e => moveCursor?.(e.clientX,true,true);
  plot.onkeydown = e => {
    if (!moveCursor) return;
    const next = {ArrowLeft:point-1,ArrowRight:point+1,Home:0,End:Infinity,Enter:point,Escape:point};
    if (!Object.hasOwn(next,e.key)) return;
    e.preventDefault();
    moveCursor(next[e.key], e.key === 'Enter' ? !locked : e.key !== 'Escape');
  };
  work.querySelectorAll('[data-analysis]').forEach(b => b.onclick = () => switchTab(b.dataset.analysis));
  work.querySelectorAll('[data-junction]').forEach(b => b.onclick = () => { junction = b.dataset.junction; render(); });
  let measured = 0;
  const observer = new ResizeObserver(() => {
    if (!visible()) return observer.disconnect();
    if (measured !== plot.clientWidth) { measured = plot.clientWidth; chart(); }
  });
  observer.observe(plot);
  if (fieldSeed) {
    setMode('manual', fieldSeed.inputs);
    for (const k of keys) {
      const input = fieldSeed.inputs[k], spec = axes[k];
      const lo = byId('start-' + k), hi = byId('stop-' + k);
      if (input < +lo.value || input > +hi.value) {
        const width = k === 'flux_phi0' ? .5 : input*.4;
        lo.value = Math.max(spec.min, input-width);
        hi.value = Math.min(spec.max, input+width);
      }
    }
  } else setMode('example', defaults.inputs);
  if (work.clientWidth <= 700) setup.open = false;
  if (fieldSeed === null) return;
  return submit();
};
