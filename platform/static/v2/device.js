'use strict';

// Navigation and read-only references work without a GDS or parameter records.
window.createDeviceView = function ({ state, api, apiPost, apiDelete, fetchResponse, esc, toast, openTarget }) {
  const host = document.getElementById('dv-content');
  const dialog = document.getElementById('dv-dialog');
  const $ = id => document.getElementById('dv-' + id);
  const names = {
    'OBJ-CHIP': 'SQ-01', 'OBJ-Q1': 'Q1', 'OBJ-R1': 'R1',
    'OBJ-SQUID': 'SQUID', 'OBJ-JJA': 'JJ-A', 'OBJ-JJB': 'JJ-B',
  };
  const inputs = {
    ic1_na: 'A 结临界电流', ic2_na: 'B 结临界电流',
    capacitance_ff: '总岛电容', flux_phi0: '外磁通',
    fr_ghz: '谐振腔频率', g_mhz: '耦合 g/2π',
  };
  const keys = Object.keys(inputs);
  const sourceKinds = { assumption: '设计假设', drawing: '图纸', layout: '版图提取', measurement: '测次', field: '场提取' };
  const statuses = {
    candidate: '候选', confirmed: '已确认', rejected: '已拒绝',
    verified: '已核验', conflict: '字典冲突', retired: '已停用', current: '当前版', pending: '待确认',
  };
  let data, current, project, token, selections = {}, generation = 0, plotSeq = 0;
  let layoutReady = false, busy = false;
  let fieldSeed = null;
  let reviewSeed = null;
  const endpoint = path => '/device' + path;
  const get = (path, params = {}) => api(endpoint(path) + '?' + new URLSearchParams({ project_id: project, ...params }));
  const post = (path, body) => apiPost(endpoint(path), { project_id: project, ...body });
  const fmt = (n, places = 5) => Number.isFinite(n) ? Number(n.toFixed(places)).toString() : '—';
  const tag = (s, color = 'blue') => `<span class="badge ${color}">${esc(s)}</span>`;
  // SQLite returns the project's UTC timestamps without an offset.
  const time = t => t ? new Date(/(Z|[+-]\d\d:\d\d)$/i.test(t) ? t : t + 'Z')
    .toLocaleString('zh-CN', { hour12: false }) : '';
  const option = (v, label, selected, disabled) =>
    `<option value="${esc(v)}"${selected ? ' selected' : ''}${disabled ? ' disabled' : ''}>${esc(label)}</option>`;
  const go = (target, id, label) =>
    `<button type="button" data-dv-open="${target}" data-record="${esc(id)}">${esc(label)} ↗</button>`;
  const notes = items => (items || []).map(s => `<div class="notice">${esc(s)}</div>`).join('');
  const hash = sha => sha ? `<details class="dv-sha"><summary>SHA-256 · ${esc(sha.slice(0, 12))}…</summary><code>${esc(sha)}</code></details>` : '';
  const routed = () => /^#device(?:\/|$)/.test(location.hash);
  const routeId = () => location.hash.split('/')[1] || 'OBJ-Q1';
  const objectLink = (id, label) => state.project === 'PRJ-SQ01' && Object.hasOwn(names, id)
    ? `<a class="device-link" href="#device/${id}">${esc(label || names[id] + ' · 器件关联')}</a>` : '';
  const links = objects => {
    const list = objects.filter(o => Object.hasOwn(names, o.id)).map(o => objectLink(o.id, names[o.id])).join('');
    return list ? `<h3>器件关联</h3><div class="sheet-links">${list}</div>` : '';
  };
  function parameterLinks(p) {
    const known = {
      Ic1: ['OBJ-JJA'], Ic2: ['OBJ-JJB'], 'CΣ': ['OBJ-Q1'], 'Φ/Φ0': ['OBJ-SQUID'],
      f01: ['OBJ-Q1'], f_r: ['OBJ-R1'], g: ['OBJ-Q1', 'OBJ-R1'],
      R_n: ['OBJ-JJA', 'OBJ-JJB'], W_chip: ['OBJ-CHIP'], t_chip: ['OBJ-CHIP'],
    };
    const ids = data?.parameters.filter(item => item.parameter_id === p.id).map(item => item.object_id);
    return links((ids?.length ? ids : Object.hasOwn(known, p.symbol) ? known[p.symbol] : []).map(id => ({ id })));
  }
  function runLinks(run) {
    const f01 = run.result?.f01_ghz;
    return `<p>${Number.isFinite(f01) ? '预测 f₀₁ 为 ' + fmt(f01, 6) + ' GHz。' : ''}
      <a href="#rabi">进入 Rabi 工作台</a>，失谐按载频减 f₀₁ 手工换算为 MHz，驱动强度需独立标定。</p>`;
  }

  function route(view) {
    if (view === 'device') {
      if (!routed() || !Object.hasOwn(names, routeId()) || location.hash === '#device') {
        history.replaceState(null, '', '#device/OBJ-Q1');
      }
      return;
    }
    if (routed()) history.replaceState(null, '', location.pathname + location.search);
    ++generation;
    ++plotSeq;
    busy = host.inert = dialog.inert = false;
    $('cad-check')?.remove();
    dialog.close();
  }

  function resetContext() {
    if (state.project === project && state.token === token) return;
    fieldSeed = null;
    reviewSeed = null;
    project = state.project;
    token = state.token;
    ++generation;
    ++plotSeq;
    data = current = null;
    selections = {};
    busy = host.inert = dialog.inert = false;
    dialog.close();
    dialog.replaceChildren();
    host.replaceChildren();
    document.querySelectorAll('a.device-link').forEach(a => { a.hidden = project !== 'PRJ-SQ01'; });
  }

  const binding = id => data.bindings.find(b => b.object_id === id);
  const param = key => data.parameters.find(p => p.key === key);
  const relevant = () => data.sheets.filter(s => s.objects.some(o => o.id === current.id));
  const rejected = v => v.stale || v.status === 'rejected' || ['conflict', 'retired'].includes(v.dictionary_status);

  // Each stage points to this object's records. A concept layer is a reference only.
  const traceStates = {
    available: '有记录', pending: '待补充', partial: '待核对', stale: '已过期', concept: '仅参考',
  };
  const selectedTrace = () => data.trace?.[current.id];
  const q1 = () => current.id === 'OBJ-Q1';
  const relatedRuns = () => data.runs.filter(run => !run.object_ids || run.object_ids.includes(current.id));

  function tracePanel() {
    const trace = selectedTrace();
    if (!trace?.stages?.length) return '';
    const destinations = {
      drawings: 'drawings', layout: 'layout', parameters: 'parameters',
      simulation: trace.run_ids.length ? 'history' : 'parameters',
      measurements: q1() ? 'compare' : 'records',
    };
    const labels = {
      drawings: '查看图页', layout: '查看版图', parameters: '核对参数',
      simulation: trace.run_ids.length ? '查看仿真' : '准备计算',
      measurements: q1() ? '测次对照' : '查看测次',
    };
    const tiles = trace.stages.map((s, i) =>
      `<button type="button" data-dv-scroll="${esc(destinations[s.key])}" class="dv-stage" data-state="${esc(s.state)}"
        title="${esc(s.detail)}">
        <span class="dv-stage-top"><span><i>0${i + 1}</i>${esc(s.title)}</span>
          <span class="dv-stage-status">${esc(traceStates[s.state])}</span></span>
        <strong>${esc(s.summary)}</strong>
      </button>`);
    const next = trace.next_stage;
    return `<section class="panel" id="dv-trace" aria-labelledby="dv-trace-title">
      <div class="panel-head">
        <h2 id="dv-trace-title">工程追溯 <small>${names[current.id]} · 当前修订</small></h2>
        <div class="dv-actions">
          ${q1() ? '<button type="button" data-dv-scroll="compare">f₀₁ 仿真与实测 ↓</button>'
            : '<a href="#device/OBJ-Q1/compare">Q1 频率对照 ↗</a>'}
          <button type="button" id="dv-trace-download">↓ 导出追溯 JSON</button>
        </div>
      </div>
      <div class="dv-stages">${tiles.join('')}</div>
      <div class="dv-next">
        <b>下一步</b><span>${esc(trace.next_action)}</span>
        ${Object.hasOwn(destinations, next)
          ? `<button type="button" data-dv-scroll="${destinations[next]}">${labels[next]} →</button>` : ''}
      </div>
      <details class="dv-trace-detail" ${location.hash.endsWith('/trace') ? 'open' : ''}>
        <summary>关联明细与缺口</summary>
        ${trace.stages.map(s => `<div class="dv-stage-row">
          <b>${esc(s.title)}</b>
          <div>${esc(s.detail)}<div class="dv-actions">${traceLinks(s.key, trace)}</div></div>
        </div>`).join('')}
      </details>
    </section>`;
  }

  function traceLinks(key, trace) {
    switch (key) {
      case 'drawings':
        return relevant().filter(s => trace.pages.includes(s.page)).map(s =>
          `<a href="#sheets/${s.page}">第 ${s.page} 页 · ${esc(s.title)}</a>`).join('');
      case 'layout': {
        const b = binding(current.id);
        const layout = b ? go('delivery', b.delivery_id, b.filename + ' · ' + b.layer + '/' + b.datatype) : '';
        const draft = data.concept?.status === 'concept' && trace.layers.length
          ? `<a href="${cadLink(current.id, false)}">补绘参考 · ${esc(trace.layers.join('、'))}</a>
            <span class="dv-note">补绘图层仅供讨论，不作为实物定位或参数来源。</span>` : '';
        return layout + draft;
      }
      case 'parameters':
        return data.parameters.filter(p => q1() || current.id === 'OBJ-CHIP' || p.object_id === current.id).map(p =>
          `<button type="button" data-dv-parameter="${esc(p.key)}">${esc(p.label)} · ${p.values.length} 条</button>`).join('');
      case 'simulation':
        return relatedRuns().map(r =>
          `<button type="button" data-dv-snapshot="${esc(r.id)}">${r.stale ? '过期' : '快照'} · ${time(r.created_at)} · ${fmt(r.result.f01_ghz, 6)} GHz</button>`).join('');
      case 'measurements':
        return data.measurements.filter(m => trace.measurement_ids.includes(m.id))
          .map(m => go('measurement', m.id, m.sample_serial + ' · ' + m.filename)).join('');
      default: return '';
    }
  }

  function diagram() {
    const positions = [
      ['OBJ-CHIP', '单比特芯片', 50, 14],
      ['OBJ-Q1', '可调比特', 31, 39], ['OBJ-R1', '读出谐振腔', 76, 39],
      ['OBJ-SQUID', '双结回路', 31, 63],
      ['OBJ-JJA', '结 A', 17, 87], ['OBJ-JJB', '结 B', 47, 87],
    ];
    const buttons = positions.map(([id, subtitle, x, y]) => {
      const b = binding(id);
      const exists = data.objects.some(o => o.id === id);
      const label = b?.stale ? '版图关联过期' : b ? '已关联版图' : '未关联版图';
      return `<a class="dv-node" ${exists ? `href="#device/${id}"` : 'aria-disabled="true"'}
        style="left:${x}%;top:${y}%" title="${label}" ${current.id === id ? 'aria-current="page"' : ''}>
        <b>${names[id]}</b><span>${subtitle}</span>${b ? `<i class="${b.stale ? 'expired' : ''}"></i>` : ''}</a>`;
    }).join('');
    return `<section class="panel dv-structure">
      <div class="panel-head"><h2>器件关系</h2>${tag('结构示意 · 无几何比例')}</div>
      <div class="dv-network">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <path d="M50 14V26H31V63 M50 26H76V39 M31 63V75H17V87 M31 75H47V87"/>
          <path class="dv-coupling" d="M31 39H76"/>
        </svg>
        <span class="dv-coupling-text">耦合 g</span>
        ${buttons}
        <div class="dv-net-hint"><span>实线 · 组成关系</span><span>虚线 · 色散读取</span></div>
      </div>
    </section>`;
  }

  function bookPage(book, page) {
    return `/v1/drawings/${encodeURIComponent(book.drawing_id)}/revisions/${encodeURIComponent(book.revision_id)}/preview?page=${encodeURIComponent(page)}`;
  }

  function references() {
    const sheets = relevant();
    const priority = { 'OBJ-Q1': 4, 'OBJ-R1': 3, 'OBJ-SQUID': 11, 'OBJ-JJA': 1, 'OBJ-JJB': 1, 'OBJ-CHIP': 3 };
    const s = sheets.find(item => item.page === priority[current.id]) || sheets[0];
    const book = data.book;
    if (!book || !s) {
      return '<section id="dv-drawings" class="panel"><h2>测量原理图</h2><p>没有与当前修订匹配的图页。请核对图纸原件及文件摘要。</p></section>';
    }
    const src = bookPage(book, s.page);
    const related = s.related.map(d =>
      `<button type="button" data-sheet-drawing="${esc(d.drawing_id)}">${esc(d.title)} · ${esc(d.filename.split('.').pop().toUpperCase())}</button>`);
    const recipes = s.recipe_ids.map(id => `<button type="button" data-sheet-recipe="${esc(id)}">配方 · ${esc(id)}</button>`);
    return `<section id="dv-drawings" class="panel dv-references">
      <div class="panel-head"><h2>测量原理与图纸 <small>${sheets.length} 页关联</small></h2>
        ${tag('图页关联待核', 'orange')}</div>
      <div class="dv-book">
        <a class="dv-page" href="#sheets/${s.page}"><img src="${src}" alt="${esc(s.title)}"/>
          <span>${esc(s.code)} · 第 ${s.page} 页 ↗</span></a>
        <div class="dv-page-list">${sheets.map(item => `<a href="#sheets/${item.page}" class="${item === s ? 'dv-current' : ''}">
          <b>${String(item.page).padStart(2, '0')}</b>${esc(item.title)} <span>↗</span></a>`).join('')}
        </div>
      </div>
      <div class="dv-actions">${[...related, ...recipes].join('')}</div>
      <p class="dv-note">${esc(book.filename)} · ${esc(book.revision_id)} · 图中示例值不会自动填入模型。</p>
      ${['OBJ-JJA', 'OBJ-JJB', 'OBJ-SQUID'].includes(current.id)
        ? '<p class="dv-note">原图未明确 J1/J2 与 JJ-A/JJ-B 的对应关系。第 1 页为低温测量，第 2 页为室温测量，需另核样品和支路。</p>' : ''}
    </section>`;
  }

  function valueStatus(v) {
    return [statuses[v.status] || v.status, v.stale && '已过期',
      ['retired', 'conflict'].includes(v.dictionary_status) && statuses[v.dictionary_status]].filter(Boolean).join(' · ');
  }

  function picker(key, index) {
    const p = param(key), optional = index >= 4;
    const valid = p.values.filter(v => !rejected(v));
    if (!Object.hasOwn(selections, key)) {
      const preferred = valid.find(v => v.status === 'confirmed') || valid.find(v => v.source_kind !== 'field');
      selections[key] = !optional && preferred ? preferred.id : '';
    }
    if (!valid.some(v => v.id === selections[key])) selections[key] = '';
    const choices = p.values.map(v => option(v.id,
      `${v.value} ${v.unit} · ${valueStatus(v)} · ${sourceKinds[v.source_kind]} · ${v.source_ref}`,
      selections[key] === v.id, rejected(v)));
    return `<div class="dv-input ${p.object_id === current.id ? 'dv-active' : ''}">
      <div>${objectLink(p.object_id, names[p.object_id])}<span>${optional ? '读出选填' : '能谱必填'}</span></div>
      <label class="field"><b>${esc(inputs[key])} · ${esc(p.unit)}</b>
        <select id="dv-param-${key}" data-dv-key="${key}" ${valid.length ? '' : 'disabled'}>
          ${option('', valid.length ? optional ? '不使用' : '选择记录' : '暂无可用记录', !selections[key])}${choices.join('')}
        </select>
      </label>
      <div><button type="button" data-dv-add="${key}">＋ 录入</button>
        <button type="button" data-dv-values="${key}">记录与复核 (${p.values.length})</button></div>
    </div>`;
  }

  function parameters() {
    return `<section class="panel" id="dv-parameters">
      <div class="panel-head"><h2>Q1 能谱与读出 <small>双结 SQUID → Transmon → R1</small></h2>${tag('模型预测 · 未标定', 'orange')}</div>
      <div class="dv-inputs">${keys.map(picker).join('')}</div>
      <div class="dv-bar"><div><b id="dv-progress" aria-live="polite"></b>
        <div class="dv-note">首次优先选择已确认值，其次为最新候选。确认仅指复核记录，未做测次标定。</div>
      </div><div class="dv-actions">
        <a class="device-link" href="#device/OBJ-Q1/design">参数扫描与反向设计 ↗</a>
        <button type="button" id="dv-preview" data-dv-mode="preview">试算所选参数</button>
        <button type="button" id="dv-save" class="primary" data-dv-mode="save">计算并保存快照</button>
      </div></div>
      <div id="dv-result" aria-live="polite"></div>
    </section>`;
  }

  function updateProgress() {
    const missing = keys.slice(0, 4).filter(k => !selections[k]).map(k => inputs[k]);
    const readout = keys.slice(4).filter(k => selections[k]).length;
    const info = [missing.length ? '待补齐 ' + missing.join('、') : '能谱参数已齐全',
      ['可成对选填读出参数', '读出频率与耦合强度须成对选择', '包含读出计算'][readout]];
    $('progress').textContent = info.join(' · ');
    $('preview').disabled = $('save').disabled = busy || !!missing.length || readout === 1;
  }

  function sources(p, kind) {
    switch (kind) {
      case 'drawing':
        return data.drawings.map(d => [d.revision_id, `${d.filename} · ${d.revision_id} · ${statuses[d.status] || d.status}`]);
      case 'layout':
        return data.bindings.filter(b => b.object_id === p.object_id && !b.stale)
          .map(b => [b.edge_id, `${b.filename} · ${b.cell} · ${b.layer}/${b.datatype}`]);
      case 'measurement':
        return data.measurements.filter(m => m.object_id === p.object_id && m.status !== 'rejected')
          .map(m => [m.id, `${m.sample_serial} · ${m.filename} · ${m.id}`]);
      default: return [];
    }
  }

  function updateSource(changeFile = false) {
    const form = $('entry'), kind = form.elements.source_kind.value;
    const files = sources(param(form.dataset.key), kind), required = kind !== 'assumption';
    if (!changeFile) {
      $('source').innerHTML = required ? `<label class="field">来源记录<select required name="source_id">
        ${files.length ? files.map(([id, text]) => option(id, text)).join('') : option('', '无可用来源，请先登记原件或关联版图', true, true)}
        </select></label>` : '';
      form.elements.source_ref.placeholder = {
        assumption: '说明假设依据、工作点与适用条件',
        drawing: '标注图号、标注位置或计算依据',
        layout: '标明几何区域、提取方法和计算依据',
        measurement: '标明数据列、拟合方法及测量条件',
      }[kind];
    }
    $('submit').disabled = required && !files.length;
    const d = kind === 'drawing' && data.drawings.find(item => item.revision_id === form.elements.source_id.value);
    $('page').innerHTML = d && /\.pdf$/i.test(d.filename)
      ? `<label class="field">PDF 页码${d.page_count ? '（共 ' + d.page_count + ' 页）' : ''}
        <input name="page" type="number" min="1" ${d.page_count ? 'max="' + d.page_count + '"' : ''} required></label>` : '';
  }

  function valueRecord(v, frozen = false) {
    let source = '';
    if (!frozen && !v.stale) {
      if (v.source_kind === 'measurement') source = go('measurement', v.source_id, '查看测次');
      if (v.source_kind === 'field') source = '<a href="#device/OBJ-Q1/studies">回查场提取与复核 ↗</a>';
      if (v.source_kind === 'layout') {
        const b = binding(v.object_id);
        if (b?.edge_id === v.source_id) source = go('delivery', b.delivery_id, '查看版图交付');
      }
      if (v.source_kind === 'drawing') {
        const d = data.drawings.find(d => d.revision_id === v.source_id && d.sha256 === v.sha256);
        if (d && d.revision_id === data.book?.revision_id && data.sheets.some(s => s.page === v.page)) {
          source = `<a href="#sheets/${v.page}">查看原图 ↗</a>`;
        } else if (d) {
          source = `<button type="button" data-sheet-drawing="${esc(d.drawing_id)}">查看图纸修订 ↗</button>`;
        }
      }
    }
    return `<article class="dv-value">
      <div class="dv-bar"><b>${frozen ? esc(v.label) + ' · ' : ''}${esc(v.value)} ${esc(v.unit)} <small>原值 ${esc(v.original_value)} ${esc(v.original_unit)}</small></b>
      ${tag(valueStatus(v), rejected(v) ? 'red' : v.status === 'confirmed' ? 'green' : 'orange')}</div>
      <p>${esc(sourceKinds[v.source_kind])} · ${esc(v.source_label)} ${source}</p>
      <p class="dv-reference">${esc(v.source_ref)}</p>
      <div class="dv-note">${esc(v.created_by)} · ${time(v.created_at)} · ${esc(v.revision_id)} · ${esc(v.id)}</div>
      ${frozen ? `<div class="dv-note">参数字典 · ${esc(v.parameter_id)} · ${esc(statuses[v.dictionary_status] || v.dictionary_status)}</div>` : ''}
      ${v.source_id ? `<div class="dv-note">来源 ${esc(v.source_id)} · ${esc(statuses[v.source_status] || v.source_status)}</div>` : ''}
      ${hash(v.sha256)}${notes(v.stale_reasons)}${notes(v.field_blockers)}
      ${v.status === 'candidate' ? frozen || v.source_kind === 'field' ? '<span class="dv-note">待复核</span>' : `<form data-dv-review="${esc(v.id)}">
        <label class="field">复核说明<input name="note" required maxlength="1200" placeholder="说明核对的出处和结论"></label>
        <div class="dv-actions"><button value="confirmed" ${rejected(v) ? 'disabled' : ''}>确认参数</button><button value="rejected">拒绝</button></div>
      </form>` : `<p>复核人 ${esc(v.reviewed_by)} · ${time(v.reviewed_at)} · ${esc(v.review_note)}</p>`}
    </article>`;
  }

  function showParameter(key, add) {
    const p = param(key);
    const range = key === 'fr_ghz' ? `大于 0，最高 ${p.maximum}` : [p.minimum, p.maximum ?? '∞'].join(' 至 ');
    dialog.innerHTML = `<div class="panel-head"><h2 id="dv-dialog-title">${esc(p.label)} · ${add ? '新增候选值' : '记录与复核'}</h2>
      <button id="dv-close" type="button">关闭</button></div>
      <div class="dv-note">${names[p.object_id]} · ${key === 'g_mhz' ? '按 g/2π 录入，归一到 MHz · ' : ''}模型范围 ${esc(range)} ${esc(p.unit)}
        ${p.dictionary_status ? go('parameter', p.parameter_id, '参数字典 · ' + (statuses[p.dictionary_status] || p.dictionary_status)) : ''}</div>
      <div id="dv-error" role="alert"></div>
      ${add ? `<form id="dv-entry" data-key="${key}">
        <div class="dv-fields">
          <label class="field">原始数值<input type="number" name="value" step="any" required autofocus></label>
          <label class="field">原始单位<select name="unit">${p.units.map(u => option(u, u, u === p.unit)).join('')}</select></label>
          <label class="field">来源类型<select name="source_kind">${Object.entries(sourceKinds).filter(([id]) => id !== 'field').map(([id, text]) => option(id, text)).join('')}</select></label>
        </div>
        <div id="dv-source"></div><div id="dv-page"></div>
        <label class="field">出处与定位说明<textarea name="source_ref" required maxlength="1200"></textarea></label>
        <div class="dv-note">保存原始单位和换算值。版图仅用于定位，电学参数需另有依据。</div>
        <button type="submit" class="primary" id="dv-submit">保存候选值</button>
      </form>` : `<p>确认记录不代表实测标定。复核后如需改动，请新增候选值。</p>
        <button type="button" data-dv-add="${key}">＋ 录入新值</button>
        ${p.values.map(v => valueRecord(v)).join('') || '<p class="dv-note">暂无参数记录。</p>'}`}`;
    if (add) updateSource();
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    if (add) $('entry').elements.value.focus();
  }


  // Concept artwork is a read-only reference. Keep these groups and downloads
  // separate from delivery revisions, electrical inputs and GDS bindings.
  const cadView = () => location.hash.match(/\/(layout(?:-detail|-check)?)$/)?.[1];
  const cadLink = (id, detail) => `#device/${encodeURIComponent(id)}/layout${detail ? '-detail' : ''}`;
  const cadColor = g => /^#[0-9a-f]{6}$/i.test(g.color) ? g.color : '#d1ecff';
  const cadBookMatches = art => data.book?.sha256 && data.book.sha256 === art.sources?.pdf?.sha256;
  const cadObjects = art => ['die', 'q1', 'r1', 'squid', 'jja', 'jjb'].map(k => art.groups.find(g => g.key === k));

  function conceptSvg(art, focus, detail, instance = 'dv-cad-svg') {
    const junctions = ['squid', 'jja', 'jjb'];
    const atJunction = detail && junctions.includes(focus.key);
    const keys = atJunction ? junctions : focus.key === 'die' ? ['q1', 'r1', 'squid'] : [focus.key];
    const boxes = detail ? art.groups.filter(g => keys.includes(g.key)).map(g => g.bbox) : [art.bbox];
    const x0 = Math.min(...boxes.map(b => b[0][0])), y0 = Math.min(...boxes.map(b => b[0][1]));
    const x1 = Math.max(...boxes.map(b => b[1][0])), y1 = Math.max(...boxes.map(b => b[1][1]));
    // Transform the chip's lower-left origin into SVG coordinates, preserving aspect ratio.
    const scale = (atJunction ? 230 : detail ? 280 : 344) / Math.max(x1 - x0, y1 - y0);
    const dx = 200 - (x0 + x1) * scale / 2, dy = 190 + (y0 + y1) * scale / 2;
    const shapes = [], labels = [];
    const visible = atJunction ? junctions : ['read', 'xy', 'z', 'r1', 'q1', 'squid'];
    for (const g of art.groups) {
      const color = cadColor(g);
      const link = `href="${cadLink(g.object_id, detail)}" aria-label="${esc(g.title)}"
        data-group="${esc(g.key)}" ${g.key === focus.key ? 'aria-current="true"' : ''}`;
      shapes.push(`<a ${link} tabindex="-1" fill="${color}" stroke="${color}"><title>${esc(g.title)} · ${esc(g.cell)}</title>
        ${g.polygons.map(p => `<polygon points="${esc(p.join(' '))}"/>`).join('')}</a>`);
      if (!visible.includes(g.key)) continue;
      let x = dx + g.label[0] * scale, y = dy - g.label[1] * scale, leader = '';
      // The CAD labels use the full drawing. Reposition callouts outside the cropped loop.
      if (atJunction && ['jja', 'jjb'].includes(g.key)) {
        const left = g.key === 'jja';
        const anchorX = dx + g.bbox[left ? 0 : 1][0] * scale;
        const anchorY = dy - (g.bbox[0][1] + g.bbox[1][1]) * scale / 2;
        x = left ? 52 : 348;
        y = anchorY - 32;
        leader = `<path d="M${anchorX} ${anchorY}L${left ? 92 : 308} ${y}H${left ? 75 : 325}"
          stroke="${color}" stroke-dasharray="3 2" fill="none"/>`;
      }
      if (atJunction && g.key === 'squid') { x = 135; y = 99; }
      if (g !== focus && (x < 4 || x > 396 || y < 8 || y > 355)) continue;
      x = Math.max(32, Math.min(368, x));
      const half = Math.max(g.short.length * 5, 16);
      labels.push(`${leader}<a ${link} tabindex="-1">
        <rect x="${x - half}" y="${y - 12}" width="${2 * half}" height="24" fill="transparent"/>
        <text fill="${color}" x="${x}" y="${y}">${esc(g.short)}</text></a>`);
    }
    const base = 10 ** Math.floor(Math.log10(85 / scale));
    const bar = base * [5, 2, 1].find(m => m * base * scale <= 85);
    return `<svg id="${esc(instance)}" viewBox="0 0 400 400" role="group" aria-label="${esc(art.title)} · ${detail ? '局部' : '全图'}">
      <g class="dv-cad-shapes" transform="translate(${dx} ${dy}) scale(${scale} ${-scale})">${shapes.join('')}</g>
      <g class="dv-cad-labels">${labels.join('')}</g>
      <g class="dv-cad-scale"><rect x="0" y="368" width="400" height="32" fill="#0d1c2d"/>
        <path d="M28 380v6m0-3h${bar * scale}m0-3v6" stroke="currentColor"/>
        <text x="${37 + bar * scale}" y="387">${bar >= 1000 ? fmt(bar / 1000) + ' mm' : fmt(bar) + ' µm'}</text>
        <text x="372" y="387" text-anchor="end">${detail ? 'DETAIL' : 'TOP'} / ${esc(art.revision)}</text></g>
    </svg>`;
  }

  function cadCheckPanel(art) {
    if (!art.files.some(f => f.key === 'dxf')) return '';
    const base = art.parameters_um?.r1_q1_gap_um;
    return `<details id="dv-cad-check" ${cadView() === 'layout-check' ? 'open' : ''}>
      <summary><b>CAD 联调 · 另存 DXF 核对</b></summary>
      <p><button type="button" id="dv-cad-base">下载 ${esc(art.revision)} DXF</button>，在其他 CAD 中打开并另存为 DXF。选择副本在本地临时核对，文件不入库。</p>
      <form class="dv-actions" id="dv-cad-verify">
        <input type="file" id="dv-cad-file" name="file" accept=".dxf" required aria-label="另存的 DXF 文件，最大 2 MiB">
        <button id="dv-cad-compare" type="submit" class="primary">核对 DXF</button>
        <button id="dv-cad-self" type="button">基线自检</button>
      </form>
      <p class="dv-note">副本上限 2 MiB。基线自检用 ezdxf 读写原图，无需上传。</p>
      <div id="dv-cad-report" role="status"></div>
      ${Number.isFinite(base) ? `<form class="dv-actions" id="dv-cad-variant">
        <label for="dv-cad-gap"><b>试改 R1–Q1 间隙</b></label>
        <span class="field"><input id="dv-cad-gap" type="number" min="50" max="250" step="1" required
          value="160" aria-describedby="dv-cad-hint"></span> µm
        <button id="dv-cad-trial" type="submit">生成变体</button>
      </form>
      <p id="dv-cad-hint" class="dv-note">输入 50–250 的整数，原值 ${fmt(base)} µm。也可用项目 MCP 试算，${esc(art.revision)} 保持不变。</p>
      <div id="dv-cad-result" role="status"></div>` : ''}
    </details>`;
  }

  function cadReport(r, file) {
    const status = r.status === 'match' ? tag('核对通过', 'green') :
      r.status === 'changed' ? tag('与 ' + data.concept.revision + ' 有差异', 'orange') : tag('无法核对', 'red');
    const checks = [['几何', r.geometry_match], ['图块', r.blocks_preserved],
      ['尺寸标注', r.dimensions_preserved], ['端口', r.ports_preserved]];
    const compared = r.status === 'match' || r.status === 'changed';
    const layers = compared ? r.layers : [];
    return `<div class="dv-actions">${status}<b>${file ? esc(file.name) : '本地基线自检'}</b></div>
      ${compared ? `<p>单位 ${esc(r.unit)} · ${fmt(r.contours, 0)} 个轮廓</p>
        <div class="dv-actions">${checks.map(([k, ok]) => tag(k + (ok ? ' ✓' : ' 有差异'), ok ? 'green' : 'orange')).join('')}</div>` : ''}
      ${notes(r.issues)}
      ${layers.length ? `<details><summary>逐层异或面积 · ${layers.filter(l => l.match).length} / ${layers.length} 层一致</summary>
        ${layers.map(l => `<div class="dv-bar${l.match ? '' : ' dv-cad-diff'}"><code>${esc(l.layer)}</code>
          <span>${l.match ? '一致' : '有差异'} · ${Number.isFinite(l.xor_um2) ? esc(l.xor_um2) + ' µm²' : '无法计算'}</span></div>`).join('')}
      </details>` : ''}
      <details class="dv-sha"><summary>文件摘要 · SHA-256</summary>
        <p>基线 <code>${esc(r.reference_sha256)}</code></p>
        <p>${file ? '副本' : '自检回读'} <code>${esc(r.returned_sha256)}</code></p></details>`;
  }

  function cadTrial(r) {
    const { checked_layers: count, different_layers: diff } = r.checks;
    const ok = count > 0 && diff === 0;
    const changes = r.changed_layers.map(name => {
      const area = r.layer_differences?.find(l => l.layer === name)?.xor_um2;
      return Number.isFinite(area) ? `${name}（异或面积 ${area} µm²）` : name;
    });
    return `<div class="dv-bar"><b>R1–Q1 · ${fmt(r.base_um)} → ${fmt(r.gap_um)} µm</b>
      ${ok ? tag('变体 DXF / GDS 几何一致', 'green') : tag('变体待核', 'orange')}</div>
      <p>相对基线变化的图层 · ${esc(changes.join('、') || '无')}</p>
      <div class="dv-bar"><span>变体 DXF 与 GDS 共核对 ${fmt(count)} 层，${fmt(diff)} 层有差异。</span>
        <button type="button" id="dv-cad-zip" data-trial="${esc(r.trial_id)}" data-filename="${esc(r.filename)}">↓ 试算 ZIP</button>
        ${ok ? `<a id="dv-cad-field" href="#device/OBJ-Q1/field?gap_um=${Number(r.gap_um)}">将此间隙带入场求解 ↗</a>` : ''}
      </div>
      <p class="dv-note">仅核对图形，未计算耦合强度或验证工艺规则。</p>`;
  }

  async function runCad(action, active) {
    const trial = action === 'trial';
    const output = $(trial ? 'cad-result' : 'cad-report');
    output.textContent = trial ? '正在生成变体…' : '正在核对 DXF…';
    try {
      let result, file;
      if (trial) {
        const gap = $('cad-gap').valueAsNumber;
        if (gap === data.concept.parameters_um.r1_q1_gap_um) throw new Error('间隙与基线相同，请输入其他值。');
        result = await post('/cad/trial', { gap_um: gap });
      } else if (action === 'compare') {
        file = $('cad-file').files[0];
        if (!file || !/\.dxf$/i.test(file.name) || !file.size || file.size > 2 * 1024 * 1024) {
          throw new Error('请选择非空的 DXF 文件，最大 2 MiB。');
        }
        const response = await fetchResponse(endpoint('/cad/compare') + '?' + new URLSearchParams({ project_id: project }),
          { method: 'POST', body: new FormData($('cad-verify')) });
        result = await response.json();
      } else result = await get('/cad/check');
      if (!active()) return;
      const ref = data.concept.files.find(f => f.key === 'dxf');
      if (ref.sha256 && result.reference_sha256 !== ref.sha256) throw new Error('基线摘要已变，请刷新后重新下载 DXF。');
      output.innerHTML = trial ? cadTrial(result) : cadReport(result, file);
    } catch (err) {
      if (active()) output.innerHTML = notes([err.message]);
    }
  }

  function conceptPanel() {
    const art = data.concept;
    if (!art || art.status !== 'concept') return '';
    const detail = cadView() === 'layout-detail';
    const objects = cadObjects(art);
    const focus = objects.find(g => g?.object_id === current.id);
    if (!focus || objects.some(g => !g)) return '';
    const pages = cadBookMatches(art) ? data.sheets.filter(s => focus.pages.includes(s.page)) : [];
    const types = { pdf: 'PDF 图纸', dxf: 'DXF', dwg: 'DWG', gds: 'GDS', manifest: '清单', zip: '完整 ZIP' };
    const [[x, y], [x2, y2]] = focus.bbox;
    const letters = ['芯片', '量子比特', '谐振腔', '双结回路', '结 A', '结 B'];
    return `<details id="dv-concept" ${!data.layouts.length || cadView() ? 'open' : ''}>
      <summary><b>补绘方案 ${esc(art.revision)}</b> ${tag('概念版图 · 不可制版', 'orange')}</summary>
      <div class="dv-cad-board">
        <div class="dv-bar"><span>${esc(art.topcell)}</span>
          <div class="dv-cad-toggle" role="group" aria-label="查看范围">
            <button type="button" data-dv-cad-view="all" aria-pressed="${!detail}">全图</button>
            <button type="button" data-dv-cad-view="detail" aria-pressed="${detail}">局部</button>
          </div>
        </div>
        <div class="dv-cad-body">
          ${conceptSvg(art, focus, detail)}
          <div class="dv-cad-legend">
            ${objects.map((g, i) => `<a href="${cadLink(g.object_id, detail)}" data-cad-object="${esc(g.object_id)}"
              ${g === focus ? 'aria-current="page"' : ''} style="--cad:${cadColor(g)}">
              <i></i><b>${esc(names[g.object_id])}</b><span>${letters[i]}</span></a>`).join('')}
          </div>
        </div>
        <div class="dv-cad-traces">${art.groups.filter(g => !objects.includes(g)).map(g =>
          `<span style="--cad:${cadColor(g)}" title="${esc(g.title)}"><i></i>${esc(g.short)}</span>`).join('')}
        </div>
      </div>
      <div class="dv-bar dv-cad-info">
        <b>${esc(focus.cell)} · ${esc(focus.layer)}/${esc(focus.datatype)}</b>
        <span>方案包围盒 ${fmt(x2 - x)} × ${fmt(y2 - y)} ${esc(art.unit)}</span>
      </div>
      ${pages.length ? `<div class="dv-actions dv-cad-pages"><span>原理图</span>${pages.map(s =>
        `<a href="#sheets/${s.page}" title="${esc(s.title)}">第 ${s.page} 页 ↗</a>`).join('')}</div>` : ''}
      <p class="dv-note">${data.layouts.length ? '' : '暂无可用的 GDS 交付。'}方案仅作评审，几何与层号待核，不参与参数提取。</p>
      ${notes(art.warnings)}
      <div class="dv-actions dv-cad-files">${art.files.filter(f => Object.hasOwn(types, f.key)).map(f =>
        `<button type="button" data-dv-cad-file="${f.key}" title="${esc(f.filename)}">↓ ${types[f.key]}</button>`).join('')}</div>
      ${art.limitations?.length ? `<details class="dv-cad-warnings"><summary>方案假设与待核项</summary>${notes(art.limitations)}</details>` : ''}
      ${cadCheckPanel(art)}
    </details>`;
  }

  function conceptBasis() {
    const art = data.concept;
    if (art?.status !== 'concept' || !art.parameters_um) return '';
    const focus = cadObjects(art).find(g => g?.object_id === current.id);
    if (!focus) return '';
    const metrics = {
      die: [['die_height_um', 'Y 向外形'], ['read_width_um', '读出线宽'], ['xy_width_um', 'XY 线宽'], ['z_width_um', 'Z 线宽']],
      q1: [['r1_q1_gap_um', 'R1 与 Q1 间隙'], ['xy_q1_gap_um', 'XY 与 Q1 间隙']],
      r1: [['r1_width_um', 'R1 线宽'], ['read_r1_gap_um', '读出线与 R1 间隙'], ['r1_q1_gap_um', 'R1 与 Q1 间隙']],
      squid: [['loop_half_span_um', '回路半跨'], ['loop_rail_um', '回路线宽'], ['z_loop_offset_um', 'Z 线偏移']],
      junction: [['junction_symbol_um', '定位符边长'], ['loop_rail_um', '回路线宽']],
    };
    const category = ['jja', 'jjb'].includes(focus.key) ? 'junction' : focus.key;
    const evidence = {
      die: 'X 向取指标表名义值。端口位置需与封装、键合图核对。',
      q1: '总岛电容和耦合强度需单独登记提取或标定依据。',
      r1: '蛇形走线用来预留空间。谐振频率需结合材料、工艺叠层及测次核对。',
      squid: 'Z 线位置为预留设计，外磁通比需依据偏置标定记录。',
      junction: '定位符只标示支路位置。实际结尺寸、临界电流及 J1/J2 对应关系待核。',
    };
    const book = art.sources?.pdf;
    return `<div class="dv-cad-basis">
      <h3>${esc(focus.title)} · ${esc(art.revision)} 补绘依据</h3>
      ${cadBookMatches(art) ? focus.pages.filter(Number.isSafeInteger).map(n => `<div class="dv-cad-source"><a href="#sheets/${n}">第 ${n} 页 ↗</a>
        <span>${esc(book.pages?.[n])}</span></div>`).join('') : '<p class="dv-note">当前图册未匹配补绘依据，原图链接已停用。</p>'}
      <div class="dv-cad-dims">${metrics[category].map(([key, title]) => `<div>${title}
        <b>${fmt(art.parameters_um[key])} ${esc(art.unit)}</b></div>`).join('')}</div>
      <p class="dv-note">上列尺寸均为绘图假设。${evidence[category]}</p>
    </div>`;
  }

  function layoutPanel() {
    const b = binding(current.id), files = data.layouts;
    const concept = conceptPanel();
    return `<section class="panel" id="dv-layout">
      <div class="panel-head"><h2>${names[current.id]} · 芯片版图</h2>${go('upload', '', '新增 GDS 交付')}</div>
      ${b ? `<div class="dv-binding"><div class="dv-bar">
          <b>${esc(b.filename)} · ${esc(b.cell)} · ${b.layer}/${b.datatype}</b>
          <button type="button" id="dv-unbind">解除关联</button></div>
        ${b.stale ? notes(['关联已过期 · ' + b.reason]) : tag('已关联', 'green')}
        ${go('delivery', b.delivery_id, '交付 ' + b.external_revision)} · ${esc(b.revision_id)} ${hash(b.sha256)}</div>` : ''}
      ${files.length ? `<label class="field">GDS 文件与交付修订
        <select id="dv-file">${files.map(f => option(f.file_id,
            `${f.filename} · ${f.external_revision} · ${statuses[f.status] || f.status} · ${f.revision_id}`, f.file_id === b?.file_id)).join('')}</select>
        </label><div class="dv-fields">
          <label class="field">单元 Cell<select id="dv-cell"></select></label>
          <label class="field">图层 Layer / Datatype<select id="dv-layer"></select></label>
        </div>
        <div id="dv-plot" aria-live="polite"></div>
        <div class="dv-actions"><button type="button" class="primary" id="dv-bind" disabled>
          ${b ? '更新' : '关联到'} ${names[current.id]}</button><span class="dv-note">关联单元定义、图层与修订。重复实例需另行定位。</span></div>`
        : concept ? '' : `<div class="dv-empty"><b>暂无可用的 GDS 文件</b>
          <p>请在设计交付中上传版图原件，注明顶层单元。随后可逐一选择器件、单元和图层，核对几何后建立关联。</p>
          <span class="dv-note">PDF 原理图、DXF 时序图不能提供芯片几何。</span></div>`}
      ${concept}
    </section>`;
  }

  function region() {
    const [layer, datatype] = $('layer').value.split('/').map(Number);
    return { file_id: $('file').value, cell: $('cell').value, layer, datatype };
  }

  async function previewLayout(changed) {
    const request = ++plotSeq;
    const f = data.layouts.find(item => item.file_id === $('file').value);
    const b = binding(current.id), match = b?.file_id === f.file_id;
    layoutReady = false;
    $('bind').disabled = true;
    if (changed === 'file') {
      $('cell').innerHTML = f.cells.map(cell => option(cell, cell + (cell === f.topcell ? ' · 顶层' : ''), match && b.cell === cell)).join('');
    }
    if (changed !== 'layer') {
      const cell = $('cell').value;
      $('layer').innerHTML = f.cell_layers[cell].map(({ layer, datatype }) => {
        const value = layer + '/' + datatype;
        return option(value, value, match && b.cell === cell && b.layer === layer && b.datatype === datatype);
      }).join('');
    }
    $('plot').innerHTML = '<p class="dv-note">正在核对版图原件…</p>';
    try {
      const area = region();
      const preview = await get('/layout-preview', area);
      if (request !== plotSeq) return;
      if (preview.sha256 !== f.sha256) throw new Error('版图原件已变更，请刷新后重新核对。');
      const [[x, y], [x2, y2]] = preview.bbox, w = x2 - x, h = y2 - y;
      const pad = Math.max(w, h) * 0.04;
      const shapes = preview.polygons.map(poly => `<polygon points="${esc(poly.join(' '))}"/>`).join('');
      $('plot').innerHTML = `<svg role="img" aria-label="${esc(f.filename)} 几何图形"
          viewBox="${x - pad} ${-y2 - pad} ${w + 2 * pad} ${h + 2 * pad}"><g transform="scale(1,-1)">${shapes}</g></svg>
        <div>包围盒 ${fmt(w)} × ${fmt(h)} µm · 已显示 ${preview.polygons.length} / ${preview.polygon_count} 个图形</div>
        <div class="dv-note">单元局部坐标 [${fmt(x)}, ${fmt(y)}] 至 [${fmt(x2)}, ${fmt(y2)}] µm，包含子单元投影。</div>
        ${preview.truncated ? notes(['预览仅绘制部分几何，完整范围请以 GDS 原件为准。']) : ''}
        ${go('delivery', f.delivery_id, f.delivery_name)} ${hash(f.sha256)}`;
      layoutReady = !match || b.stale || !Object.keys(area).every(k => b[k] === area[k]);
      $('bind').disabled = busy || !layoutReady;
    } catch (err) {
      if (request === plotSeq) $('plot').innerHTML = notes([err.message]);
    }
  }

  function conditions(r) {
    const c = r.condition || {};
    if (typeof c !== 'object') return [c, r.source].filter(Boolean).join(' · ');
    const fields = [
      c.temperature_k != null && `温度 ${c.temperature_k} K`,
      c.flux_phi0 != null && `外磁通 ${c.flux_phi0} Φ₀`,
      r.source || [c.source, c.status].filter(Boolean).join(' · '),
    ];
    for (const [key, value] of Object.entries(c)) {
      if (!['temperature_k', 'flux_phi0', 'source', 'status'].includes(key)) {
        fields.push(key + ' ' + JSON.stringify(value));
      }
    }
    return fields.filter(Boolean).join(' · ');
  }

  function requirement(r, frozen = false) {
    const range = [r.min != null && '≥ ' + r.min, r.max != null && '≤ ' + r.max, r.value != null && '目标 ' + r.value].filter(Boolean);
    const link = frozen ? esc(r.title + ' · ' + r.revision_id) : go('requirement', r.id, r.title);
    return `<div class="dv-row">${link} ${tag(statuses[r.status] || r.status)}
        <b>${esc(range.join('，'))} ${esc(r.unit)}</b> <span class="dv-note">${esc(conditions(r))}</span>
        ${r.acceptance ? `<div class="dv-note">核对依据 · ${esc(r.acceptance)}</div>` : ''}</div>`;
  }

  function models() {
    const contracts = current.contracts.map(c => `<div class="dv-row">
      ${go('contract', c.id, c.name)} <small>${esc(c.revision_id)}</small>
      <p>${esc(c.inputs.join('、') || '暂无输入')} → ${esc(c.outputs.join('、') || '暂无输出')}</p>
    </div>`);
    const specs = current.requirements.map(r => requirement(r));
    const records = data.measurements.filter(m => m.object_id === current.id).map(m =>
      go('measurement', m.id, m.kind + ' · ' + m.sample_serial + ' · ' + m.filename));
    return `<section class="panel dv-models"><div class="panel-head"><h2>${names[current.id]} · 模型契约与指标</h2>
        <button type="button" data-sheet-object="${current.id}">对象详情 ↗</button></div>
      ${contracts.join('') || '<p class="dv-note">该对象暂无生效的独立模型契约。</p>'}
      ${specs.length ? `<h3>设计要求 · 仅作对照</h3>${specs.join('')}` : ''}
      <h3 id="dv-records">测次原件</h3>
      <div class="dv-actions">${records.join('') || '<span class="dv-note">该对象暂无可引用的测次原件。</span>'}</div>
      ${conceptBasis()}
    </section>`;
  }


  function showResult(run) {
    const r = run.result, readout = r.readout;
    const values = [
      ['f₀₁', r.f01_ghz, 'GHz'], ['f₁₂', r.f12_ghz, 'GHz'],
      ['α', r.anharmonicity_mhz, 'MHz'], ['EJ,eff / h', r.ej_eff_ghz, 'GHz'],
      ['EC / h', r.ec_ghz, 'GHz'], ['EJ,eff / EC', r.ej_over_ec, ''],
    ];
    if (readout) {
      values.push(['Δ = f₀₁ − fᵣ', readout.detuning_mhz, 'MHz']);
      if (readout.chi_mhz != null) {
        values.push(['χ / 2π', readout.chi_mhz, 'MHz'], ['读出峰间距', readout.separation_mhz, 'MHz']);
      }
    }
    const title = run.mode === 'demo' ? '示例试算 · 不保存' : run.id ? '已保存仿真 · ' + run.id : '参数试算 · 未保存';
    const inputList = keys.filter(key => key in run.inputs).map(key =>
      `${inputs[key]} ${esc(run.inputs[key])} ${esc(param(key).unit)}`).join('，');
    const target = $('result');
    const req = data.objects.find(o => o.id === 'OBJ-Q1')?.requirements.find(item => item.id === 'REQ-SQ01-F01');
    const condition = req && conditions(req);
    target.innerHTML = `<div class="dv-bar"><h2>${esc(title)}</h2>${tag(run.stale ? '过期 · 未标定' : '预测 · 未标定', run.stale ? 'red' : 'orange')}</div>
      ${notes(run.stale_reasons)}
      <p>${inputList}</p>
      <div class="dv-metrics">${values.map(([label, n, unit]) =>
        `<div><span>${label}</span><b>${fmt(n, 6)} <small>${unit}</small></b></div>`).join('')}</div>
      ${notes(run.warnings || r.warnings)}
      ${condition ? `<p class="dv-note">当前频率指标工作点为 ${esc(condition)}。试算未核验完整工作点，不能作为验收结论。</p>` : ''}
      <details><summary>计算依据 · ${esc(r.solver)} ${esc(r.solver_version)}</summary>
        <p>两结 EJ/h 分别为 ${fmt(r.ej1_ghz)}、${fmt(r.ej2_ghz)} GHz。</p>
        ${(r.assumptions || []).map(t => `<p>${esc(t)}</p>`).join('')}
        ${hash(run.input_sha256)}
      </details>
      ${runLinks(run)}
      ${run.id ? go('simulation', run.id, '仿真详情') : ''}`;
    target.scrollIntoView({ block: 'nearest' });
  }

  const spectra = () => data.measurements.filter(m => m.object_id === 'OBJ-Q1' && m.kind === 'spectroscopy');

  function comparisonPanel() {
    if (!q1() || !selectedTrace()) return '';
    const available = spectra();
    const runs = relatedRuns();
    const run = runs.find(r => !r.stale && available.some(m => m.simulation_run_id === r.id))
      || runs.find(r => !r.stale) || runs[0];
    return `<section class="panel" id="dv-compare" aria-labelledby="dv-compare-title">
      <div class="panel-head">
        <h2 id="dv-compare-title">Q1 · f₀₁ 仿真与实测对照</h2>
        <div class="dv-actions">
          ${tag('仅作分析 · 未标定', 'orange')}
          <button type="button" id="dv-intake" data-dv-open="intake">导入 Q1 频谱 ↗</button>
        </div>
      </div>
      <form id="dv-compare-form">
        <label class="field">① 仿真快照
          <select id="dv-compare-run" required ${runs.length ? '' : 'disabled'}>
            ${runs.map(r => option(r.id,
              `${r.stale ? '已过期' : '预测'} · ${fmt(r.result.f01_ghz, 6)} GHz · ${time(r.created_at)} · ${r.id}`,
              r === run)).join('') || option('', '暂无保存的仿真')}
          </select>
        </label>
        <label class="field">② 频谱测次<select id="dv-compare-measurement" required></select></label>
        <label class="field">③ 频率拟合<select id="dv-compare-fit" required></select></label>
        <button type="submit" class="primary" id="dv-compare-submit" disabled>核对并计算偏差</button>
      </form>
      <div id="dv-compare-hint" class="dv-actions"></div>
      <div class="dv-note">按实测减预测计算偏差。仅使用 SQ-01 的 Q1 频谱测次与已核验的 f₀₁ 拟合。示例试算和公开 Q3 数据不参与对照。</div>
      <div id="dv-compare-report" role="status"></div>
    </section>`;
  }

  function updateComparison(changed, initial) {
    if (!$('compare-form')) return;
    $('compare-report').replaceChildren();
    // Never replace an explicitly linked, unavailable record with a different one.
    const missing = [];
    const preselect = (id, label) => {
      const value = initial?.get(id + '_id');
      if (!value) return;
      const field = $('compare-' + id);
      field.value = value;
      if (field.value === value) return;
      missing.push(label);
      field.add(new Option('当前记录不可用，请重新选择', '', true, true), 0);
    };
    preselect('run', '仿真');
    const run = relatedRuns().find(r => r.id === $('compare-run').value);
    const list = spectra();
    const selector = $('compare-measurement');
    const fit = $('compare-fit');
    if (changed === 'run') {
      const linked = run && list.find(m => m.simulation_run_id === run.id);
      selector.innerHTML = list.map(m => {
        const label = !m.simulation_run_id ? '未关联' : m.simulation_run_id === run?.id ? '同次仿真' : '其他仿真';
        return option(m.id, `${label} · ${m.sample_serial} · ${m.filename} · ${m.id}`, m === linked);
      }).join('') || option('', '暂无 Q1 频谱原件');
      selector.disabled = !list.length;
      preselect('measurement', '测次');
    }
    const measurement = list.find(m => m.id === selector.value);
    if (changed !== 'fit') {
      const fits = measurement?.fits || [];
      const reviewed = fits.filter(f => f.status === 'verified');
      const choice = reviewed.length === 1 ? reviewed[0] : fits.length === 1 ? fits[0] : null;
      fit.innerHTML = fits.length ? (choice ? '' : option('', '请选择拟合记录')) + fits.map(f =>
        option(f.id, `${statuses[f.status] || f.status} · ${f.model_kind} · ${f.id}`, f === choice)).join('')
        : option('', '暂无拟合记录');
      fit.disabled = !fits.length;
      preselect('fit', '拟合');
    }
    $('intake').dataset.record = run && !run.stale ? run.id : '';
    $('compare-submit').disabled = !(run && measurement && fit.value);
    const hints = [];
    if (missing.length) hints.push(notes(['链接中的' + missing.join('、') + '记录不可用，请核对项目和修订。']));
    if (!run || run.stale) {
      hints.push(run ? '快照已过期，请核查输入后重新计算。' : '请先选齐两结临界电流、总电容和磁通，计算并保存快照。',
        '<button type="button" data-dv-scroll="parameters">准备仿真 ↑</button>');
    }
    if (!measurement) hints.push('请导入带样品编号及磁通条件的 Q1 频谱，并关联仿真快照。');
    else {
      if (run && measurement.simulation_run_id !== run.id) hints.push('所选测次未关联这次仿真，请核对关联。');
      if (!measurement.fits?.length) hints.push('请在测次详情登记 f₀₁ 拟合结果与单位，完成核验。');
      else if (fit.value && !measurement.fits.some(f => f.id === fit.value && f.status === 'verified')) {
        hints.push('此拟合尚未通过核验，当前只能查看阻断原因。');
      }
      hints.push(go('measurement', measurement.id, '查看测次与拟合'));
    }
    $('compare-hint').innerHTML = hints.join('');
  }

  async function compareFrequency(active) {
    const params = { project_id: project, run_id: $('compare-run').value,
      measurement_id: $('compare-measurement').value, fit_id: $('compare-fit').value };
    const report = $('compare-report');
    report.textContent = '正在复核原件、仿真输入与工况…';
    try {
      const response = await fetchResponse(endpoint('/comparison') + '?' + new URLSearchParams(params));
      const blob = await response.blob();
      const result = JSON.parse(await blob.text());
      if (!active()) return;
      if (Object.entries(params).some(([k, v]) => result[k] !== v) || result.object_id !== current.id ||
          !['exploratory', 'blocked'].includes(result.status)) throw new Error('对照对象或记录不符，请刷新后重试。');
      const ready = result.status === 'exploratory';
      if (ready && (!result.replay_verified || ![result.delta_mhz, result.predicted_ghz, result.measured_ghz].every(Number.isFinite)
          || result.input_sha256 !== data.runs.find(r => r.id === params.run_id)?.input_sha256
          || result.raw_sha256 !== data.measurements.find(m => m.id === params.measurement_id)?.sha256)) {
        throw new Error('复算或原件摘要未能与当前记录相互印证，请刷新后重试。');
      }
      report.innerHTML = comparisonResult(result);
      $('compare-download').onclick = () => saveBlob(blob, `SQ01-Q1-f01-${params.fit_id}.json`);
    } catch (e) {
      if (active()) report.innerHTML = notes([e.message]);
    }
  }

  function comparisonResult(r) {
    const links = { same_sample: '同一样品', prediction_only: '条件预测 · 仿真未绑定样品', mismatch: '样品不符' };
    const ready = r.status === 'exploratory';
    return `<div class="dv-bar">
        <span>${tag(ready ? '探索性对照' : '暂不可对照', ready ? 'blue' : 'orange')}
          <b>${esc(r.sample_serial)} · ${esc(links[r.sample_link] || '样品待核')}</b></span>
        <button type="button" id="dv-compare-download">↓ 导出对照 JSON</button>
      </div>
      ${notes(r.reasons)}
      ${ready ? `<div class="dv-metrics">
        <div><span>实测 − 预测</span><b>${r.delta_mhz > 0 ? '+' : ''}${fmt(r.delta_mhz, 9)} <small>MHz</small></b></div>
        <div><span>预测 f₀₁</span><b>${fmt(r.predicted_ghz, 9)} <small>GHz</small></b></div>
        <div><span>实测拟合 f₀₁</span><b>${fmt(r.measured_ghz, 9)} <small>GHz</small></b></div>
      </div>` : ''}
      <p>仿真磁通 ${fmt(r.simulation_flux_phi0, 8)} Φ₀ · 测次磁通 ${fmt(r.measured_flux_phi0, 8)} Φ₀ ·
        温度 ${fmt(r.temperature_k)} K · 功率 ${fmt(r.power_dbm)} dBm · 参考面 ${esc(r.reference_plane || '未记录')}</p>
      ${notes(r.warnings)}
      <details><summary>对照依据与文件摘要</summary>
        <p>仿真 ${esc(r.run_id)} · ${esc(r.model_version)} · ${r.replay_verified ? '复算一致' : '未验证复算'}</p>
        ${hash(r.input_sha256)}
        <p>测次 ${esc(r.measurement_id)} · ${time(r.measured_at)}</p>
        ${r.sweep_points ? `<p>扫频 ${fmt(r.sweep_min_ghz, 9)} 至 ${fmt(r.sweep_max_ghz, 9)} GHz · ${esc(r.sweep_points)} 点</p>` : ''}
        ${hash(r.raw_sha256)}
        <p>拟合 ${esc(r.fit_id)} · ${esc(r.fit_model)} · ${esc(statuses[r.fit_status] || r.fit_status)}</p>
        ${ready ? `<p>原始拟合值 ${esc(r.fit_parameter)} = ${esc(r.fit_value)} ${esc(r.fit_unit)}</p>` : ''}
        ${hash(r.fit_artifact_sha256)}
      </details>`;
  }

  function historyPanel() {
    const runs = relatedRuns();
    return `<section class="panel" id="dv-history">
      <div class="panel-head"><h2>器件仿真记录 <small>${names[current.id]} · ${runs.length} 次</small></h2>${tag('未标定', 'orange')}</div>
      ${runs.length < data.runs.length ? '<p class="dv-note">仅列含本器件的快照。<a href="#device/OBJ-Q1/trace">查看 Q1 全部记录 ↗</a></p>' : ''}
      ${runs.map(run => `<article class="dv-row">
        <div class="dv-bar"><span>${tag(run.stale ? '已过期' : '输入有效', run.stale ? 'red' : 'green')}
          <b>f₀₁ ${fmt(run.result.f01_ghz, 6)} GHz</b> · ${time(run.created_at)} · ${esc(run.id)}</span>
          <div class="dv-actions"><button type="button" data-dv-result="${esc(run.id)}">回看结果</button>
            <button type="button" data-dv-snapshot="${esc(run.id)}">查看依据</button>
            ${selectedTrace() ? `<a href="#device/OBJ-Q1/compare?run_id=${encodeURIComponent(run.id)}">对照此仿真 ↗</a>` : ''}
            ${go('simulation', run.id, '仿真详情')}
            <button type="button" data-dv-download="${esc(run.id)}">下载快照 JSON</button>
          </div>
        </div>${hash(run.input_sha256)}${notes(run.stale_reasons)}
      </article>`).join('') || '<p class="dv-note">尚无保存记录。保存后可下载输入快照，复算能谱并审查来源。</p>'}
    </section>`;
  }

  async function showSnapshot(id, active) {
    const [run, live] = await Promise.all([
      get('/runs/' + encodeURIComponent(id)),
      api('/drawing-sheets?' + new URLSearchParams({ project_id: project })).catch(() => null),
    ]);
    if (!active()) return;
    const s = run.snapshot;
    const sameBook = s?.book && live?.book && ['drawing_id', 'revision_id', 'sha256']
      .every(k => s.book[k] && s.book[k] === live.book[k]);
    const pages = (s?.sheets || []).map(item => {
      const title = `第 ${esc(item.page)} 页 · ${esc(item.title)}`;
      const link = sameBook ? `<a target="_blank" rel="noopener" href="${bookPage(s.book, item.page)}">${title} ↗</a>` : title;
      const related = (item.related || []).map(d => `<div class="dv-note">${esc(d.filename)} · ${esc(d.revision_id)}
        · ${esc(statuses[d.status] || d.status)} ${hash(d.sha256)}</div>`);
      return `<div class="dv-row">${link} <small>${esc(item.code)}</small>
        ${related.join('')}${(item.notes || []).length ? `<details><summary>图页核对要点</summary>${notes(item.notes)}</details>` : ''}</div>`;
    });
    dialog.innerHTML = `<div class="panel-head"><h2 id="dv-dialog-title">仿真依据 · 历史快照</h2>
      <button type="button" id="dv-close">关闭</button></div>
      <div id="dv-snapshot">
        <div class="dv-bar"><b>${esc(run.id)} · ${time(run.created_at)}</b>${tag(run.stale ? '已过期' : '输入有效', run.stale ? 'red' : 'green')}</div>
        ${notes(run.stale_reasons)}
        <p>以下为计算时的只读记录。参数复核状态与图纸版本均保留当时的值。</p>
        ${hash(run.input_sha256)}
        ${s ? `<p>模型版本 ${esc(s.model_version)} · ${esc(s.solver)} ${esc(s.solver_version)} · 未标定</p>
        <h3>计算输入及来源</h3>
        ${s.parameters.map(v => valueRecord(v, true)).join('')}
        <h3>版图关联</h3>
        ${s.layouts.map(b => `<div class="dv-row">${esc(b.object_id)} · ${esc(b.filename)} · ${esc(b.revision_id)}
          <p>单元 ${esc(b.cell)} · 图层 ${b.layer}/${b.datatype} · ${esc(statuses[b.status] || b.status)}</p>${hash(b.sha256)}</div>`).join('')
          || '<p class="dv-note">计算时没有关联版图。</p>'}
        <h3>参考图纸</h3>
        ${s.book ? `<p>${esc(s.book.filename)} · ${esc(s.book.revision_id)}</p>${hash(s.book.sha256)}
          ${pages.join('')}
          ${sameBook ? '' : '<p class="dv-note">无法匹配当前图册与历史原件，仅保留当时的页码。</p>'}`
          : '<p class="dv-note">计算时没有匹配的原理图。</p>'}
        <h3>器件修订、模型契约与设计条件</h3>
        ${s.objects.map(o => `<div class="dv-row"><b>${esc(o.name)}</b> · ${esc(o.revision_id)}
          ${o.contracts.map(c => `<p>${esc(c.name)} · ${esc(c.revision_id)}</p>`).join('')}
          ${(o.requirements || []).map(r => requirement(r, true)).join('')}</div>`).join('')}`
          : '<p class="notice">该记录缺少输入快照。</p>'}
      </div>`;
    dialog.inert = false;
    dialog.showModal();
    dialog.scrollTop = 0;
  }

  async function download(path, filename, active, sha, params = {}) {
    // Keep the original bytes even for JSON so the input digest can be checked independently.
    const response = await fetchResponse(endpoint(path) + '?' + new URLSearchParams({ project_id: project, ...params }));
    const blob = await response.blob();
    if (path === '/trace') {
      const report = JSON.parse(await blob.text());
      if (!active()) return;
      if (report.project_id !== project || report.trace?.object_id !== current.id ||
          report.object?.id !== current.id || report.object.revision_id !== current.revision_id) {
        throw new Error('追溯记录与所选器件修订不符，请刷新后核对。');
      }
    }
    if (sha && window.crypto?.subtle) {
      const digest = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
      const hex = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
      if (hex !== sha) throw new Error('补绘文件摘要与当前预览不符，请刷新后核对版本。');
    }
    if (!active()) return;
    saveBlob(blob, filename);
  }

  function saveBlob(blob, filename) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }

  async function load() {
    const seq = ++generation;
    ++plotSeq;
    busy = host.inert = dialog.inert = layoutReady = false;
    dialog.close();
    if (project !== 'PRJ-SQ01') {
      host.innerHTML = '<section class="panel">器件关联工作台当前支持 PRJ-SQ01。请切换项目后刷新。</section>';
      return;
    }
    host.innerHTML = '<div class="panel">读取器件版本与资料来源…</div>';
    try {
      const result = await get('');
      if (seq !== generation) return;
      data = result;
      current = data.objects.find(o => o.id === routeId());
      if (!current) throw new Error('该项目尚未登记所选器件，请先核对工程对象。');
      const section = location.hash.split('?')[0].split('/')[2];
      const extra = new Map([['readiness', window.mountQubitReadiness], ['field-review', window.mountQubitFieldReview],
        ['studies', window.mountQubitStudies]]);
      const toReview = request => {
        if (seq !== generation) return;
        reviewSeed = request;
        location.hash = '#device/OBJ-Q1/field-review?from=field';
      };
      if (extra.has(section) && current.id === 'OBJ-Q1') {
        const container = document.createElement('div');
        container.id = 'dv-' + section;
        host.replaceChildren(container);
        const active = () => seq === generation && container.isConnected;
        await extra.get(section)({host:container, data, get, post, api, apiPost, fetchResponse, esc, saveBlob, active,
          toast, toReview, useValue:id => {
            if (active()) {
              selections.capacitance_ff = id;
              location.hash = '#device/OBJ-Q1';
            }
          }, fieldRequest:location.hash.endsWith('?from=field') ? reviewSeed : null});
        return seq;
      }
      if (location.hash.split('?')[0] === '#device/OBJ-Q1/field') {
        const container = document.createElement('div');
        container.id = 'dv-field';
        host.replaceChildren(container);
        const active = () => seq === generation && container.isConnected;
        if (!window.mountQubitField || !data.field_defaults) {
          host.innerHTML = notes(['未加载版图场求解工作台，请核对服务与前端版本。']);
          return;
        }
        const toDesign = result => {
          if (!active() || !result?.energy?.can_transfer || result.energy.status !== 'predicted') return;
          fieldSeed = {inputs: {...result.energy.inputs}, sha256: result.sha256};
          location.hash = '#device/OBJ-Q1/design?from=field';
        };
        const gap = new URLSearchParams(location.hash.split('?')[1]).get('gap_um');
        const initialGap = gap !== null && /^\d{2,3}$/.test(gap) && +gap >= 50 && +gap <= 250 ? +gap : null;
        await window.mountQubitField({host:container, data, fetchResponse, esc, saveBlob, active, toast, toDesign, initialGap, toReview, post});
        return seq;
      }
      if (location.hash.split('?')[0] === '#device/OBJ-Q1/design') {
        const container = document.createElement('div');
        container.id = 'dv-design';
        host.replaceChildren(container);
        const active = () => seq === generation && container.isConnected;
        if (!window.mountQubitDesign || !data.design_defaults) {
          host.innerHTML = notes(['当前服务未加载参数设计工具，请刷新或检查服务版本。']);
          return;
        }
        await window.mountQubitDesign({
          host: container, data, selections: {...selections}, post, esc, fetchResponse, saveBlob, active, toast,
          fieldSeed: location.hash.endsWith('?from=field') ? fieldSeed : undefined
        });
        return seq;
      }
      const b = binding(current.id);
      const draftOnly = data.concept?.status === 'concept' && !data.layouts.length;
      const layoutStatus = b?.stale ? '版图过期' : b ? '已关联版图' : draftOnly ? '仅有补绘方案' : '待关联版图';
      host.innerHTML = `<div class="dv-bar dv-header">
        <div><div class="overview-eyebrow">SQ-01 / ${esc(current.id)} · ${esc(current.revision_id)}</div>
          <h1>${esc(current.name)} ${tag(layoutStatus, b?.stale ? 'red' : b ? 'green' : 'orange')}</h1>
        </div>
        <div class="dv-actions">
          <button type="button" data-sheet-object="${current.id}">工程对象 ↗</button>
          <button type="button" data-dv-scroll="layout">${draftOnly ? '补绘方案' : '版图'}与契约 ↓</button>
          <button type="button" data-dv-scroll="history">仿真记录 (${relatedRuns().length})</button>
          <a class="device-link" id="dv-open-field" href="#device/OBJ-Q1/field">版图场求解与电容提取 ↗</a>
          <a class="device-link" id="dv-open-readiness" href="#device/OBJ-Q1/readiness">资料与验收缺项 ↗</a>
          <a class="device-link" id="dv-open-studies" href="#device/OBJ-Q1/studies">研究归档与版本对比 ↗</a>
          <a class="device-link" id="dv-open-review" href="#device/OBJ-Q1/field-review">场精度与读出分析 ↗</a>
          <a class="device-link" id="dv-open-design" href="#device/OBJ-Q1/design">能谱扫描与反向设计 ↗</a>
          <button type="button" id="dv-demo" class="primary" data-dv-mode="demo">示例试算 · 不保存</button>
        </div></div>
        ${notes(data.warnings)}
        ${tracePanel()}
        <div class="dv-grid">${diagram()}${references()}</div>
        ${parameters()}
        <div class="dv-grid">${layoutPanel()}${models()}</div>
        ${comparisonPanel()}
        ${historyPanel()}`;
      updateProgress();
      const compareRoute = /^#device\/OBJ-Q1\/compare(?:\?|$)/.test(location.hash);
      updateComparison('run', compareRoute ? new URLSearchParams(location.hash.split('?')[1]) : null);
      if (data.layouts.length) previewLayout('file');
      if (cadView()) {
        const check = cadView() === 'layout-check' && $('cad-check');
        (check || $('concept') || $('layout')).scrollIntoView({ block: 'start' });
      } else if (location.hash.endsWith('/trace')) $('trace')?.scrollIntoView({ block: 'start' });
      else if (location.hash.endsWith('/parameters')) $('parameters')?.scrollIntoView({ block: 'start' });
      else if (compareRoute) $('compare')?.scrollIntoView({ block: 'start' });
      return seq;
    } catch (err) {
      if (seq === generation) host.innerHTML = notes([err.message]);
    }
  }

  async function execute(action) {
    if (busy) return;
    const seq = generation;
    busy = true;
    host.inert = true;
    dialog.inert = true;
    const active = () => seq === generation;
    try {
      await action(active);
    } catch (err) {
      if (active()) {
        if (dialog.open) {
          $('error').textContent = err.message;
          $('error').scrollIntoView({ block: 'nearest' });
        } else toast(err.message, true);
      }
    } finally {
      if (active()) {
        busy = false;
        if ($('bind')) $('bind').disabled = !layoutReady;
      }
      if (!busy) host.inert = dialog.inert = false;
    }
  }

  async function saveForm(form, submitter, active) {
    const body = Object.fromEntries(new FormData(form));
    if (form.id === 'dv-entry') {
      body.key = form.dataset.key;
      if (body.page) body.page = Number(body.page);
      const saved = await post('/parameters', body);
      if (!active()) return;
      selections[body.key] = saved.id;
      toast('候选值已保存，已选为试算输入');
    } else {
      body.status = submitter?.value;
      if (!body.status) return;
      await post('/parameters/' + encodeURIComponent(form.dataset.dvReview) + '/review', body);
      if (!active()) return;
      toast('复核记录已保存');
    }
    if (await load()) $('parameters').scrollIntoView({ block: 'nearest' });
  }

  async function click(button, active) {
    const d = button.dataset;
    if (d.dvOpen) return openTarget(d.dvOpen, d.record);
    if (button.id === 'dv-trace-download') {
      return download('/trace', 'SQ01-' + current.id + '-trace.json', active, null, { object_id: current.id });
    }
    if (d.dvSnapshot) return showSnapshot(d.dvSnapshot, active);
    if (d.dvDownload) return download('/runs/' + encodeURIComponent(d.dvDownload), d.dvDownload + '.json', active);
    if (button.id === 'dv-cad-self') return runCad('self', active);
    if (button.id === 'dv-cad-zip') return download('/cad/trial/' + encodeURIComponent(d.trial), d.filename, active, d.trial);
    if (d.dvCadFile || button.id === 'dv-cad-base') {
      const file = data.concept.files.find(f => f.key === (d.dvCadFile || 'dxf'));
      return download('/concept/' + encodeURIComponent(file.key), file.filename, active, file.sha256);
    }
    if (d.dvMode) {
      const body = { mode: d.dvMode };
      if (d.dvMode !== 'demo') body.value_ids = Object.fromEntries(Object.entries(selections).filter(([, id]) => !!id));
      const run = await post('/simulate', body);
      if (!active()) return;
      if (run.id && !(await load())) return;
      showResult(run);
    } else if (button.id === 'dv-bind' || button.id === 'dv-unbind') {
      const selected = names[current.id];
      if (button.id === 'dv-bind') {
        if (!layoutReady || (binding(current.id) && !confirm('更新 ' + selected + ' 的版图关联会使依赖旧关联的记录过期，是否继续？'))) return;
        await post('/bindings', { object_id: current.id, ...region() });
      } else {
        if (!confirm('解除 ' + selected + ' 的版图关联会使依赖记录过期，是否继续？')) return;
        await apiDelete(endpoint('/bindings/' + current.id) + '?' + new URLSearchParams({ project_id: project }));
      }
      if (active() && await load()) $('layout').scrollIntoView({ block: 'nearest' });
    }
  }

  function handleClick(event) {
    const b = event.target.closest('button');
    if (!b || b.type !== 'button') return;
    const d = b.dataset;
    if (d.dvCadView) {
      history.replaceState(null, '', cadLink(current.id, d.dvCadView === 'detail'));
      const check = $('cad-check');
      $('concept').outerHTML = conceptPanel();
      if (check) $('cad-check').replaceWith(check);
      $('concept').querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
    } else if (d.dvAdd || d.dvValues || d.dvParameter) showParameter(d.dvAdd || d.dvValues || d.dvParameter, !!d.dvAdd);
    else if (d.dvScroll) {
      if (d.dvScroll === 'layout' && !data.layouts.length && $('concept')) $('concept').open = true;
      $(d.dvScroll).scrollIntoView({ block: 'start' });
    }
    else if (d.dvResult) showResult(data.runs.find(r => r.id === d.dvResult));
    else if (b.id === 'dv-close') dialog.close();
    else if (d.dvOpen || d.dvSnapshot || d.dvDownload || d.dvCadFile || d.dvMode ||
             ['dv-bind', 'dv-unbind', 'dv-cad-base', 'dv-cad-self', 'dv-cad-zip', 'dv-trace-download'].includes(b.id)) {
      execute(active => click(b, active));
    }
  }
  host.addEventListener('click', handleClick);
  host.addEventListener('submit', event => {
    if (event.target.id === 'dv-compare-form') {
      event.preventDefault();
      execute(compareFrequency);
      return;
    }
    if (!['dv-cad-verify', 'dv-cad-variant'].includes(event.target.id)) return;
    event.preventDefault();
    execute(active => runCad(event.target.id === 'dv-cad-verify' ? 'compare' : 'trial', active));
  });
  host.addEventListener('input', ({ target }) => {
    if (target.id === 'dv-cad-file') $('cad-report').replaceChildren();
    if (target.id === 'dv-cad-gap') $('cad-result').replaceChildren();
  });
  dialog.addEventListener('click', handleClick);
  host.addEventListener('change', ({ target }) => {
    if (target.id.startsWith('dv-compare-')) updateComparison(target.id.slice('dv-compare-'.length));
    if (target.dataset.dvKey) {
      selections[target.dataset.dvKey] = target.value;
      $('result').replaceChildren();
      updateProgress();
    } else if (['dv-file', 'dv-cell', 'dv-layer'].includes(target.id)) {
      previewLayout(target.id.slice(3));
    }
  });
  dialog.addEventListener('change', ({ target }) => {
    if (target.name === 'source_kind') updateSource();
    if (target.name === 'source_id') updateSource(true);
  });
  dialog.addEventListener('submit', event => {
    event.preventDefault();
    execute(active => saveForm(event.target, event.submitter, active));
  });

  return { route, routed, resetContext, load, link: objectLink, links, parameterLinks, runLinks, conceptSvg };

};
