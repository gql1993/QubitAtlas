'use strict';

// The search domain is independent of the forward sweeps. Only the perturbation
// half-widths are shared by the sensitivity calculation and the corner checks.
window.mountQubitInverse = function ({host, data, esc, change, submit, adopt, fieldCap}) {
  const defaults = data.design_defaults.design;
  const requirement = data.design_defaults.requirement;
  const parameters = [
    {key: 'ic1_na', label: 'JJ-A · Ic₁', unit: 'nA', lo: .01, hi: 500},
    {key: 'ic2_na', label: 'JJ-B · Ic₂', unit: 'nA', lo: .01, hi: 500},
    {key: 'capacitance_ff', label: '总电容 CΣ', unit: 'fF', lo: 1, hi: 1000},
    {key: 'flux_phi0', label: '磁通 Φ/Φ₀', unit: 'Φ₀', lo: -1, hi: 1},
  ];
  const projectEnabled = defaults.source === 'project' && !!requirement &&
    !!defaults.requirement_revision_id;
  const $ = id => host.querySelector('#qi-' + id);
  const fmt = (n, d = 5) => {
    if (!Number.isFinite(n)) return '—';
    const x = Math.abs(n);
    if (x && (x < 10 ** -d || x >= 1e6)) return n.toExponential(3);
    return String(Number(n.toFixed(d)));
  };
  const signed = n => (n > 0 ? '+' : '') + fmt(n);
  const interval = (values, decimals) => {
    if (values?.length !== 2) return '—';
    if (values[0] === values[1]) return fmt(values[0], decimals);
    return values.map(x => fmt(x, decimals)).join(' 至 ');
  };
  const num = (id, label) =>
    '<input id="qi-' + id + '" type="number" step="any" aria-label="' + label + '" required>';
  let last = null;
  let custom = null;
  let pending = false;

  host.innerHTML = `
    <div class="qi-app">
      <div class="qi-columns">
        <section class="qi-box qi-controls" aria-labelledby="qi-controls-title">
          <div class="qi-head">
            <h2 id="qi-controls-title">反向设计约束</h2>
            <button type="button" id="qi-reset">恢复默认约束</button>
          </div>
          <label class="qi-source">频率目标
            <select id="qi-source">
              <option value="project" ${projectEnabled ? '' : 'disabled'}>项目指标 · 单比特频率</option>
              <option value="custom">自定义目标</option>
            </select>
          </label>
          <div class="qi-note" id="qi-conditions"></div>
          <div class="qi-targets">
            <label for="qi-fmin">f₀₁ <span>GHz</span></label>
            ${num('fmin', '工作频率下限 GHz')}<span>至</span>${num('fmax', '工作频率上限 GHz')}
            <label class="qi-alpha-label"><input type="checkbox" id="qi-enable-alpha" aria-label="约束非谐性">
              α <span>MHz</span></label>
            ${num('amin', '非谐性下限 MHz')}<span>至</span>${num('amax', '非谐性上限 MHz')}
            <label for="qi-ejmin">EJ,eff / EC ≥</label>
            ${num('ejmin', '有效约瑟夫森能与充电能之比下限')}<span class="qi-sign">α = f₁₂ − f₀₁</span>
          </div>
          <div class="qi-note">非谐性和能量比为试算条件，不属于项目频率要求。</div>
          <div class="qi-variables">
            <div class="qi-bounds qi-cols" aria-hidden="true">
              <b>搜索参数</b><span>固定</span><span>下限</span><span>上限</span><span>± 扰动</span>
            </div>
            ${parameters.map(({key, label, unit}) => `
              <div class="qi-bounds">
                <label for="qi-${key}-min">${label} <span>${key === 'flux_phi0' ? '' : unit}</span></label>
                <input type="checkbox" id="qi-${key}-lock" data-lock="${key}" aria-label="固定${label}">
                ${num(key + '-min', label + ' 下限或固定值 ' + unit)}
                ${num(key + '-max', label + ' 上限 ' + unit)}
                ${num(key + '-tol', label + ' 绝对扰动半宽 ' + unit)}
              </div>`).join('')}
          </div>
          <div class="qi-note">勾选固定采用下限值，上下限相同也会固定。扰动为各行单位下的绝对值，固定参数也参与检验。</div>
          <div class="qi-error" id="qi-error" role="alert" hidden></div>
          <div class="qi-actions">
            <span class="qi-note">仅做条件预测，未标定</span>
            <button type="button" class="primary" id="qi-submit">按约束搜索</button>
          </div>
        </section>
        <section class="qi-box" id="qi-sensitivity" aria-label="参数敏感性"></section>
      </div>
      <section class="qi-box" id="qi-candidates" aria-label="反向设计候选" aria-live="polite"></section>
    </div>`;

  function lock(key) {
    const locked = $(key + '-lock').checked;
    const upper = $(key + '-max');
    if (locked) upper.value = $(key + '-min').value;
    upper.disabled = locked;
  }

  function switchSource() {
    const linked = $('source').value === 'project';
    const current = ['fmin', 'fmax', 'flux_phi0-min', 'flux_phi0-max'];
    if (linked) {
      custom = {values: current.map(id => $(id).value), locked: $('flux_phi0-lock').checked};
      const values = [...defaults.targets.f01_ghz, ...defaults.bounds.flux_phi0];
      current.forEach((id, i) => { $(id).value = values[i]; });
      $('flux_phi0-lock').checked = true;
    } else if (custom) {
      current.forEach((id, i) => { $(id).value = custom.values[i]; });
      $('flux_phi0-lock').checked = custom.locked;
    }
    for (const id of ['fmin', 'fmax', 'flux_phi0-min', 'flux_phi0-lock']) $(id).disabled = linked;
    lock('flux_phi0');
    const kelvin = requirement?.condition?.temperature_k;
    const temperature = Number.isFinite(kelvin) ? `，${fmt(kelvin*1000)} mK` : '';
    $('conditions').textContent = linked
      ? `${requirement.id} · ${defaults.requirement_revision_id}　锁定 Φ/Φ₀ = ${fmt(defaults.bounds.flux_phi0[0])}${temperature}。温度未进入能谱求解。`
      : '自定义频率和磁通范围仅用于本次搜索。';
  }

  function alphaEnabled() {
    $('amin').disabled = $('amax').disabled = !$('enable-alpha').checked;
  }

  function reset() {
    const targets = defaults.targets;
    custom = null;
    $('source').value = projectEnabled ? 'project' : 'custom';
    [$('fmin').value, $('fmax').value] = targets.f01_ghz;
    $('enable-alpha').checked = !!targets.anharmonicity_mhz;
    [$('amin').value, $('amax').value] = targets.anharmonicity_mhz || ['', ''];
    $('ejmin').value = targets.min_ej_over_ec;
    for (const {key} of parameters) {
      const [lo, hi] = key === 'capacitance_ff' && Number.isFinite(fieldCap)
        ? [fieldCap, fieldCap] : defaults.bounds[key];
      $(key + '-min').value = lo;
      $(key + '-max').value = hi;
      delete $(key + '-max').dataset.prior;
      $(key + '-lock').checked = lo === hi;
      $(key + '-tol').value = defaults.tolerances[key];
      lock(key);
    }
    switchSource();
    alphaEnabled();
  }

  function invalid(id, text) {
    $('error').textContent = text;
    $('error').hidden = false;
    $(id).setAttribute('aria-invalid', 'true');
    if ($(id).getClientRects().length) $(id).focus();
    throw new Error('请在“敏感性与反向设计”核对设置。' + text);
  }

  function numeric(id, low, high, positive = false) {
    const input = $(id);
    const x = input.valueAsNumber;
    if (!Number.isFinite(x) || x < low || x > high || (positive && x <= 0)) {
      const rule = positive ? `须大于 0 且不超过 ${high}` : `须在 ${low} 至 ${high} 之间`;
      invalid(id, input.getAttribute('aria-label') + ' ' + rule);
    }
    return x;
  }
  function range(id, low, high, positive = false) {
    const values = ['min', 'max'].map(side => numeric(id + side, low, high, positive));
    if (values[1] <= values[0]) invalid(id + 'max', (id === 'f' ? '频率' : '非谐性') + '上限须大于下限');
    return values;
  }

  function read() {
    const design = {
      source: $('source').value,
      requirement_revision_id: $('source').value === 'project' ? defaults.requirement_revision_id : null,
      targets: {
        f01_ghz: range('f', 0, 1e9, true),
        anharmonicity_mhz: $('enable-alpha').checked ? range('a', -1e9, 1e9) : null,
        min_ej_over_ec: numeric('ejmin', 0, 1e9),
      },
      bounds: {}, tolerances: {},
    };
    for (const {key, lo, hi, label} of parameters) {
      const a = numeric(key + '-min', lo, hi);
      const b = $(key + '-lock').checked ? a : numeric(key + '-max', lo, hi);
      if (a > b) invalid(key + '-max', label + ' 的下限不能高于上限');
      design.bounds[key] = [a, b];
      design.tolerances[key] = numeric(key + '-tol', 1e-12, hi - lo);
    }
    return {design};
  }

  function sensitivity(report) {
    const {sensitivity: rows, inputs, baseline} = report;
    const maxF = Math.max(...rows.map(x => x.max_df01_mhz));
    const maxA = Math.max(...rows.map(x => x.max_dalpha_mhz));
    const meter = (value, max, color) => `<div class="qi-meter ${color}">
      <b>${fmt(value)}</b><div aria-hidden="true"><span style="width:${max > 0 ? value / max * 100 : 0}%"></span></div>
    </div>`;
    const mode = {central: '中心差分', forward: '前向差分', backward: '后向差分'};
    const named = row => parameters.find(p => p.key === row.key);
    const label = (title, v, unit) => `<span>${title} <b>${fmt(v)}</b> ${unit}</span>`;
    const maxName = (field, max) => max > 0 ?
      rows.filter(row => row[field] === max).map(row => named(row).label).join('、') : '无明显变化';
    const topF = maxName('max_df01_mhz', maxF), topA = maxName('max_dalpha_mhz', maxA);
    const differentFlux = report.design?.source === 'project' &&
      Math.abs(inputs.flux_phi0 - report.design.bounds.flux_phi0[0]) > 1e-12;
    $('sensitivity').innerHTML = `
      <div class="qi-head"><h2>基线敏感性</h2><span>工作点 Φ/Φ₀ = ${fmt(inputs.flux_phi0, 7)} · 逐项扰动</span></div>
      <div class="qi-base">
        ${label('f₀₁', baseline.f01_ghz, 'GHz')}
        ${label('α', baseline.anharmonicity_mhz, 'MHz')}
        ${label('EJ,eff / EC', baseline.ej_over_ec, '')}
      </div>
      <div class="qi-shift qi-cols"><b>基线 ± 扰动</b>
        <span>最大 |Δf₀₁| <em>MHz</em></span><span>最大 |Δα| <em>MHz</em></span>
      </div>
      ${rows.map(row => `
        <div class="qi-shift" data-sensitivity="${row.key}">
          <div><b>${named(row).label}</b>
            <div>${fmt(inputs[row.key])} ${row.scheme === 'central' ? '±' : row.plus ? '+' : '−'} ${fmt(row.step)} ${named(row).unit}</div>
          </div>
          ${meter(row.max_df01_mhz, maxF, 'qi-f')}
          ${meter(row.max_dalpha_mhz, maxA, 'qi-a')}
        </div>`).join('')}
      <div class="qi-which">${topF === topA
        ? `给定扰动下，<b>${topF}</b> 引起的频率和非谐性变化均最大。`
        : `给定扰动下，频率变化最大项为 <b>${topF}</b>，非谐性变化最大项为 <b>${topA}</b>。`}</div>
      ${differentFlux ? '<div class="qi-warn">基线与项目磁通不同。请将候选带回试算，再查看项目工作点的敏感性。</div>' : ''}
      <div class="qi-note">两列各按本列最大值缩放。条长表示相对基线的最大绝对变化。边界点只取有效方向。</div>
      <details class="qi-differentials">
        <summary>查看带符号斜率与差分方式</summary>
        <div class="qi-deriv qi-cols"><b>参数</b><span>∂f₀₁ / ∂x</span><span>∂α / ∂x</span><span>方法</span></div>
        ${rows.map(row => `
          <div class="qi-deriv">
            <div><b>${named(row).label}</b><div class="qi-note">MHz / ${named(row).unit}</div></div>
            <span>${signed(row.df01_mhz_per_unit)}</span>
            <span>${signed(row.dalpha_mhz_per_unit)}</span>
            <span>${mode[row.scheme] || '不可用'}</span>
          </div>`).join('')}
        <div class="qi-note">斜率接近 0 时，有限扰动仍可能带来频率变化。</div>
      </details>`;
  }

  function candidateCard(candidate, index) {
    const {inputs: x, result: y, corners: c, feasible, verified, robust, violations} = candidate;
    const tag = robust ? '角点全通过' : feasible ? '标称可行' : '仅供排查';
    const badge = robust ? 'green' : feasible ? 'blue' : 'orange';
    const pair = (name, primary, secondary) =>
      `<div><span>${name}</span><b>${primary}</b>${secondary ? `<div class="qi-note">${secondary}</div>` : ''}</div>`;
    const ordered = verified && feasible;
    return `<article class="qi-card">
      <div class="qi-result">
        <div class="qi-index">
          <span>方案 ${index+1}</span>
          <b class="qi-pill qi-${badge}">${tag}</b>
        </div>
        ${pair('Ic₁ / Ic₂ · nA', fmt(x.ic1_na, 6) + ' / ' + fmt(x.ic2_na, 6))}
        ${pair('CΣ · fF', fmt(x.capacitance_ff, 6), 'Φ/Φ₀ = ' + fmt(x.flux_phi0, 7))}
        ${pair('f₀₁ · GHz', fmt(y.f01_ghz, 7))}
        ${pair('α · MHz', fmt(y.anharmonicity_mhz, 5))}
        ${pair('EJ,eff / EC', fmt(y.ej_over_ec, 4))}
        <div class="qi-passed"><span>通过角点</span><b>${c.passed} / ${c.count}</b></div>
        <div class="qi-try">
          ${ordered ? `<button type="button" data-adopt="${index}">带回试算</button>` :
            `<span>${verified ? '未满足约束' : '待复算'}</span>`}
        </div>
      </div>
      ${!feasible ? `<p class="qi-warn">${esc(violations.join(' · ') || '部分目标未满足')}</p>` : ''}
      <div class="qi-spans">
        <b>角点范围</b>
        <span>f₀₁　${interval(c.f01_ghz, 6)} GHz</span>
        <span>α　${interval(c.anharmonicity_mhz, 4)} MHz</span>
        <span>最低 EJ,eff / EC　${fmt(c.min_ej_over_ec, 4)}</span>
        ${c.invalid ? `<span class="qi-warn">无效角点 ${c.invalid} 个</span>` : ''}
        <span class="qi-verified">${verified ? '标称值已复算' : '标称值未验证'}</span>
      </div>
    </article>`;
  }

  function orderCards() {
    const {design, inverse} = last;
    const center = (design.targets.f01_ghz[0] + design.targets.f01_ghz[1]) / 2;
    const compare = {
      default: (a, b) => a.index - b.index,
      frequency: (a, b) => Math.abs(a.result.f01_ghz - center) - Math.abs(b.result.f01_ghz - center),
      alpha: (a, b) => Math.abs(b.result.anharmonicity_mhz) - Math.abs(a.result.anharmonicity_mhz),
      ratio: (a, b) => (b.corners.min_ej_over_ec ?? -Infinity) - (a.corners.min_ej_over_ec ?? -Infinity),
    };
    const list = inverse.candidates.map((item, index) => ({...item, index}));
    list.sort(compare[$('sort').value]);
    $('cards').innerHTML = list.map(item => candidateCard(item, item.index)).join('');
  }

  function candidates(report) {
    const {inverse, design} = report;
    if (!inverse) {
      $('candidates').innerHTML = '<h2>反向设计</h2><p>填写约束，点击“按约束搜索”查看候选方案。</p>';
      return;
    }
    const {candidates: list} = inverse;
    const feasible = list.filter(x => x.feasible).length;
    const robust = list.filter(x => x.robust).length;
    const t = design.targets;
    const hasTargets = t.anharmonicity_mhz;
    const [phiMin, phiMax] = design.bounds.flux_phi0;
    const halfFlux = phiMin === phiMax && Math.abs(phiMin) === .5;
    const statusText = feasible ? `标称可行 ${feasible} 组 · 全部角点通过 ${robust} 组`
      : '本次未找到满足全部约束的候选。请核对搜索范围、固定值与目标区间。';
    $('candidates').innerHTML = `
      <div class="qi-head">
        <h2>反向设计候选</h2>
        <span class="${feasible ? 'qi-good' : 'qi-warn'}">${statusText}</span>
        <label ${list.length < 2 ? 'hidden' : ''}>排序
          <select id="qi-sort">
            <option value="default">建议顺序</option>
            <option value="frequency">最接近频率区间中心</option>
            <option value="alpha">标称 |α| 从大到小</option>
            <option value="ratio">最低 EJ,eff / EC 从大到小</option>
          </select>
        </label>
      </div>
      <div class="qi-criteria">
        <b>${design.source === 'project' ? '项目频率目标' : '自定义目标'}</b>
        <span>f₀₁　${interval(t.f01_ghz, 7)} GHz</span>
        <span>α　${hasTargets ? interval(t.anharmonicity_mhz, 5) + ' MHz' : '不限'}</span>
        <span>EJ,eff / EC ≥ ${fmt(t.min_ej_over_ec, 5)}</span>
        <span>Φ/Φ₀　${interval(design.bounds.flux_phi0, 7)}</span>
      </div>
      ${halfFlux ? '<div class="qi-symmetry">半磁通量子处，有效约瑟夫森能取决于 |Ic₁ − Ic₂|。在相同总电容下，多组结电流可以给出相同的标称能谱。</div>' : ''}
      <div id="qi-cards"></div>
      <div class="qi-footer">
        <div>评估 ${fmt(inverse.evaluations, 0)} 次。${esc(inverse.method)}</div>
        <div>角点检验组合四个参数的正负扰动。越界点计入总数，范围仅统计有效角点。通过角点不保证区间内部处处满足约束。</div>
        <div>带回试算仅替换本页手动基线，不写入器件参数。所有结果均为未标定预测。</div>
      </div>`;
    orderCards();
  }

  function render(report) {
    last = report;
    sensitivity(report);
    candidates(report);
  }

  function invalidate() {
    last = null;
    $('sensitivity').innerHTML = `<h2>基线敏感性</h2>
      <p class="qi-note">按给定幅度逐项扰动基线，比较工作频率与非谐性的变化。</p>`;
    $('candidates').innerHTML = '<p>请重新计算以更新敏感性和候选。</p>';
  }

  function busy(state) {
    pending = state;
    host.querySelector('.qi-app').inert = state;
    $('submit').disabled = state;
    $('submit').textContent = state ? '计算中…' : '按约束搜索';
  }

  function changed() {
    $('error').hidden = true;
    host.querySelectorAll('[aria-invalid]').forEach(x => x.removeAttribute('aria-invalid'));
    change();
  }
  host.addEventListener('input', event => {
    if (event.target.type !== 'number') return;
    event.stopPropagation();
    for (const {key} of parameters) {
      if (event.target === $(key + '-min')) lock(key);
    }
    changed();
  });
  host.addEventListener('change', event => {
    event.stopPropagation();
    const target = event.target;
    if (target === $('sort')) return orderCards();
    if (target === $('source')) switchSource();
    else if (target === $('enable-alpha')) alphaEnabled();
    else if (target.dataset.lock) {
      const key = target.dataset.lock;
      const upper = $(key + '-max');
      if (target.checked) upper.dataset.prior = upper.value;
      else if (upper.dataset.prior && Number(upper.dataset.prior) >= $(key + '-min').valueAsNumber) {
        upper.value = upper.dataset.prior;
      }
      lock(key);
    }
    else return;
    changed();
  });
  host.addEventListener('click', event => {
    if (pending) return;
    const button = event.target.closest('button');
    if (!button) return;
    if (button === $('submit')) submit();
    if (button === $('reset')) {
      reset();
      changed();
    }
    if (button.dataset.adopt != null && last) {
      const candidate = last.inverse.candidates[Number(button.dataset.adopt)];
      if (candidate?.verified && candidate.feasible) adopt({...candidate.inputs});
    }
  });
  reset();
  invalidate();

  return {read, busy, render, invalidate};
};
