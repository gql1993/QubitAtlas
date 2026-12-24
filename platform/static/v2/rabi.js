'use strict';

// Keep the uploaded files in memory. The same authenticated request path serves
// JSON, multipart uploads and the downloadable review packages.
window.createRabiView = function ({ fetchResponse, esc, toast, traceObject }) {
  const $ = id => document.getElementById('rb-' + id);
  const api = async (path, options) => (await fetchResponse('/rabi/' + path, options)).json();
  const fmt = (n, digits = 4) => Number.isFinite(n) ? n.toFixed(digits) : '—';
  const row = (name, value) => `<div class="row"><span>${name}</span><strong>${value}</strong></div>`;
  const stat = (name, value, unit = '') => `<div><small>${name}</small><strong>${value} <small>${unit}</small></strong></div>`;
  const sha = hash => `<details><summary>SHA-256 · ${esc(hash.slice(0, 12))}…</summary><code>${esc(hash)}</code></details>`;
  const table = (head, rows) => `<table><thead><tr>${head.map(h => `<th>${h}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;

  let project, token, reference, result, model, device;
  let live = false, scan, check, pulse;
  let modelSeq = 0, deviceSeq = 0, analysisSeq = 0, refSeq = 0;
  let analyzing = false, exporting = false;
  let predicting = false, computingDevice = false;
  const curve = () => live ? result : reference?.traces[$('slice').selectedIndex];
  const points = () => curve()?.points || [];
  const maxTime = () => points().at(-1)?.duration_ns || 520;

  function error(message = '') {
    $('error').textContent = message;
    $('error').hidden = !message;
  }

  // Archive submission is explicit and separate from analysis. Keep the original
  // workbench stateless until the engineer chooses an archive action.
  function archivePane() {
    const field = (id,title,type='text',extra='') => '<label class="field">'+title+
      '<input id="rb-arc-'+id+'" name="'+id+'" type="'+type+'" required '+extra+'></label>';
    const number = (id,title,extra='') => field(id,title,'number','step="any" '+extra);
    const time = (id,title) => field(id,title,'text','placeholder="2026-01-01T09:30:00+08:00"');
    const file = (id,title) => field(id,title,'file');
    const select = (id,title) => '<label class="field">'+title+
      '<select id="rb-arc-'+id+'" name="'+id+'" required></select></label>';
    const arc = document.createElement('details');
    arc.id = 'rb-archive';
    arc.innerHTML = '<summary>归档原件与恢复测次</summary>'+
      '<p>仅点击下方归档按钮时写入工程库。保留原始文件和工作点，状态为待核查。普通分析及导出不入库。</p>'+
      '<div class="rb-actions"><button id="rb-arc-refresh" type="button">刷新归档</button>'+
      '<a href="#device/OBJ-Q1/readiness">核对资料 ↗</a></div>'+
      '<div id="rb-arc-history"></div><div id="rb-arc-status" role="status" class="rb-note"></div>'+
      '<div id="rb-arc-staged"></div><form id="rb-arc-form" hidden>'+
      '<fieldset id="rb-arc-fields"><div id="rb-arc-a">'+
      select('sample_id','在用芯片样品')+select('recipe_revision_id','Rabi 配方修订 · 含关联图纸')+
      time('calibration_at','独立读出标定时间（带时区）')+
      time('frozen_at','冻结波形与判据的时间（带时区）')+
      number('clock_ns','硬件采样步长 · ns','min="0"')+
      number('min_contrast','最小 X − I','min="0" max="1"')+
      number('max_return_error','最大 |XX − I|','min="0" max="1"')+
      number('max_other_fraction','最高未分类比例','min="0" max="1"')+
      field('decision_rule','区间、漂移和复验判据','text','maxlength="1200"')+
      file('waveform','冻结的实发波形原件')+file('calibration','独立读出标定原件')+
      file('classifier','分类器或仪器判别规则 JSON')+
      '<details><summary>判别规则 JSON 示例</summary><code>{"sample_serial":"实际序列号", "calibration_run_id":"读出标定批次号", "rule":"实际判别规则"}</code>'+
      '<p>线性 IQ 转换直接提交使用的分类器 JSON。标定、A 和 B 需使用不同的测次号。</p></details></div>'+
      '<div id="rb-arc-conditions">'+time('measured_at','该批采集时间（带时区）')+
      number('temperature_k','样品温度 · K','min="0"')+number('power_dbm','功率 · dBm')+
      field('reference_plane','功率参考面','text','maxlength="200"')+number('flux_phi0','归一化磁通 · Φ/Φ₀')+
      '<label class="field">计数来源<select id="rb-arc-mode"><option value="direct">原始计数 CSV</option>'+
      '<option value="converted">由单发 IQ 或 HDF5 转换</option></select></label>'+
      '<div id="rb-arc-extra" hidden>'+file('source','原始采集文件')+file('conversion','转换记录 JSON')+'</div></div>'+
      '<p>原件每份不超过 32 MiB，计数 CSV 2 MiB，JSON 1 MiB。计数、仪器附件及判据将随复算包导出。请按工程权限保存。</p>'+
      '<button type="submit" class="primary" id="rb-arc-submit"></button></fieldset></form>';
    $('import').appendChild(arc);
    const status = text => { $('arc-status').textContent = text; };
    const form = $('arc-form');
    let seq=0, loading=false, frozen=null, savedB=null, items=[];
    function changeMode(){
      const converted = $('arc-mode').value === 'converted';
      $('arc-extra').hidden = !converted;
      for(const input of $('arc-extra').querySelectorAll('input')) input.disabled = !converted;
    }
    function sync() {
      arc.hidden = project !== 'PRJ-SQ01';
      const stageB = !!frozen;
      const hasData = !!pulse && !!scan && !!result;
      const canPost = hasData && (!stageB || check && !savedB);
      form.hidden = !canPost;
      $('arc-submit').textContent = stageB ? '归档 B 与 A+B 复算包' : '归档 A 及冻结证据';
      $('arc-submit').disabled = !canPost || analyzing || loading;
      $('arc-fields').disabled = loading || analyzing;
      $('arc-a').hidden = stageB;
      for (const el of $('arc-a').querySelectorAll('input,select')) el.disabled = stageB;
      $('arc-history').inert = loading || analyzing;
      $('arc-refresh').disabled = loading || analyzing;
      $('arc-staged').textContent = !hasData ? '分析 A 并冻结脉宽即可登记，或从归档恢复。' :
        savedB ? '当前显示已归档的 A+B。' :
        stageB ? '已绑定冻结 A · '+frozen.run_id+(check ? '，请填写 B 的实际工况。' : '，可导入独立 B。') :
        '待归档 A · '+result.sample_serial+' / '+result.run_id+' · '+pulse+' ns';
      if (stageB) {
        $('arc-mode').value = frozen.files.scan_source ? 'converted':'direct';
      }
      $('arc-mode').disabled = stageB;
      changeMode();
    }
    function clear() {
      frozen=savedB=null;
      ++seq;
      loading=false;
      form.reset();
      status('');
      sync();
    }
    function reset() {
      clear();
      items=[];
      $('arc-history').replaceChildren();
      $('arc-sample_id').replaceChildren();
      $('arc-recipe_revision_id').replaceChildren();
      arc.open=false;
    }
    function populate(el, values, empty){
      const chosen=el.value;
      el.replaceChildren(new Option(values.length?'请选择':empty,''),
        ...values.map(([name,id])=>new Option(name,id)));
      if (values.some(([,id])=>id===chosen)) el.value=chosen;
    }
    async function refresh() {
      const id=++seq;
      if (project !== 'PRJ-SQ01') return;
      loading=true;
      sync();
      try {
        const data=await api('archives');
        if (id!==seq) return;
        items=data.items;
        populate($('arc-sample_id'),data.samples.map(s=>[s.serial_number,s.id]),'先在测次页登记样品');
        populate($('arc-recipe_revision_id'),data.recipes.map(r=>[
          r.name+' · v'+r.revision_no+' · '+r.number+(r.status==='current' && r.drawing_status==='verified'?'':' · 候选'),
          r.revision_id]),'缺有效配方或图纸');
        $('arc-history').innerHTML=items.map((r,i)=>r.error ? '<p class="notice">'+esc(r.error)+'</p>' :
          '<details><summary>'+esc(r.sample_serial)+' · '+r.stage+' · '+esc(r.run_id)+'</summary>'+
          '<p>'+esc(r.conditions.measured_at)+' · '+esc(r.recipe.revision_id)+' · '+esc(r.measurement_status)+'</p>'+
          '<div class="rb-actions"><button type="button" data-restore="'+i+'">复算并恢复</button>'+
          '<button type="button" data-package="'+i+'">↓ 含原件 ZIP</button></div>'+
          sha(r.zip_sha256)+r.warnings.map(w=>'<p>'+esc(w)+'</p>').join('')+'</details>'
        ).join('') || '<p>暂无归档记录。</p>';
        if (!data.samples.length || !data.recipes.length) status('请先登记在用芯片样品和关联图纸的 Rabi 配方修订。');
      } catch (err) {
        if (id===seq) status(err.message);
      } finally {
        if (id===seq) { loading=false; sync(); }
      }
    }
    function restore(doc) {
      clearScan();
      const card=doc.card;
      result=doc.result;
      pulse=card.freeze.pulse_ns;
      $('pulse').value=pulse;
      scan=new File([doc.scan],'scan.csv',{type:'text/csv'});
      check=doc.check ? new File([doc.check],'check.csv',{type:'text/csv'}) : null;
      frozen=card.stage==='A'?card:items.find(r=>r.id===card.parent_id);
      savedB=card.stage==='B'?card:null;
      $('a-status').innerHTML='原件复算 · '+esc(result.run_id)+sha(result.scan_sha256);
      $('frozen').textContent='冻结脉宽 '+pulse+' ns · '+esc(card.recipe.revision_id);
      $('warnings').innerHTML=result.warnings.map(w=>'<div class="notice">'+esc(w)+'</div>').join('');
      if(check) {
        $('b-status').innerHTML='原件复算 · '+esc(card.run_id)+sha(result.check_sha256);
        renderValidation(result.validation);
      }
      if(live) renderTrace();
      sync();
      status('原始计数、归档摘要和计算结果复核一致，待工程审查。');
    }
    $('arc-history').addEventListener('click',async e=>{
      const b=e.target.closest('button');
      if(!b || loading || analyzing) return;
      const selected=items[Number(b.dataset.restore??b.dataset.package)];
      const path='archives/'+encodeURIComponent(selected.id);
      if(b.dataset.package!=null) return download(path+'/package');
      const id=++seq;
      loading=true;
      sync();
      status('正在从原件复算…');
      try {
        const doc=await api(path+'/replay');
        if(id===seq) restore(doc);
      } catch(err) {
        if(id===seq) status(err.message);
      } finally {
        if (id===seq) {loading=false; sync();}
      }
    });
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if(!live || loading || analyzing || !result || !pulse || savedB || (frozen && !check)) return;
      const data=new FormData();
      const meta=frozen?{check_sha256:result.check_sha256,frozen_zip_sha256:frozen.zip_sha256}:
        {scan_sha256:result.scan_sha256,pulse_ns:pulse};
      data.set(frozen?'check':'scan',frozen?check:scan);
      for(const el of form.elements) {
        if (!el.name || el.disabled) continue;
        if(el.type==='file') data.set(el.name,el.files[0]);
        else meta[el.name]=el.type==='number'?el.valueAsNumber:el.value.trim();
      }
      data.set('metadata',JSON.stringify(meta));
      const id=++seq;
      loading=true;
      sync();
      status('正在核对原件和批次…');
      try {
        const path=frozen?'archives/'+encodeURIComponent(frozen.id)+'/check':'archives';
        const doc=await api(path,{method:'POST',body:data});
        if(id!==seq) return;
        if(frozen) savedB=doc;
        else frozen=doc;
        form.reset();
        status('已归档 '+doc.stage+' · '+doc.run_id+'，未签认。');
        await refresh();
      } catch(err) {
        if(id===seq) status(err.message);
      } finally {
        if(id===seq) {loading=false; sync();}
      }
    });
    $('arc-refresh').onclick=refresh;
    $('arc-mode').onchange=changeMode;
    arc.ontoggle=()=>{ if(arc.open) refresh(); };
    return {sync,clear,reset,refresh,opened:()=>arc.open};
  }
  const archive = archivePane();

  function controls() {
    archive.sync();
    $('export').disabled = exporting || predicting || computingDevice || (live ? analyzing || !result : !reference);
    $('export').textContent = exporting ? '正在打包…' : live
      ? (check ? '导出 A + B 复算包' : '导出 A 复算包') : '导出 Q3 复算包';
    $('pulse').disabled = $('freeze').disabled = !result || !!pulse || analyzing;
    $('check').disabled = !pulse || analyzing || !!check;
    $('scan').disabled = !!pulse || analyzing;
    $('chain').querySelectorAll('button').forEach(b => b.disabled = project !== 'PRJ-SQ01');
  }

  async function loadReference() {
    const id = ++refSeq;
    $('summary').textContent = '正在复算公开实验的 11 条曲线…';
    try {
      const data = await api('reference');
      if (id !== refSeq) return;
      reference = data;
      const { summary: s, traces } = data;
      const selected = $('slice').value || '5605';
      $('slice').replaceChildren(...traces.map(t => new Option(fmt(t.drive_mhz / 1000, 3) + ' GHz', t.drive_mhz)));
      $('slice').value = selected;
      $('slice').disabled = false;
      $('summary').innerHTML = [
        row('驱动频点 × 时长点', `${traces.length} × ${s.points / traces.length}`),
        row('联合 Rabi 频率 (MHz)', `${fmt(s.global_rate_MHz, 5)} ± ${fmt(s.rate_se_MHz, 5)}`),
        row('拟合驱动中心', fmt(s.drive_center_MHz / 1000, 6) + ' GHz'),
        row('共振半周期 (ns)', `${fmt(s.ideal_half_period_ns)} ± ${fmt(s.ideal_half_period_se_ns)}`),
        row('论文值 / 相对差', `${s.quoted_rate_MHz} MHz / ${fmt(s.relative_difference_pct, 3)}%`),
        row('频率残差 RMS', fmt(s.frequency_residual_rms_MHz, 5) + ' MHz'),
        '<p>± 为条件标准误。半周期仅对应理想共振方波，不能直接用作 SQ-01 的 X 脉宽。</p>',
        sha(s.source_sha256),
      ].join('');
      if (!live) renderTrace();
    } catch (e) {
      if (id === refSeq) {
        $('summary').textContent = '复算失败，请核对登录信息后刷新。';
        if (!live) error(e.message);
      }
    }
  }

  function renderTrace() {
    const current = curve();
    const fit = live ? current?.fit : current;
    $('title').textContent = live ? (current ? `${current.sample_serial} · ${current.run_id}` : '等待导入扫描 A') : 'Q3 · 单频切片';
    $('selector').hidden = live;
    $('guide').hidden = !live || !!current;
    $('stats').hidden = $('legend').hidden = $('points').hidden = !current;
    $('stats').innerHTML = current ? [
      stat('拟合振荡频率', fmt(fit.frequency_mhz, 5), 'MHz'),
      live ? stat('候选半周期', fmt(fit.pi_ns), 'ns') : stat('脉冲时长点', points().length),
      stat('拟合 R²', fmt(fit.r2, 5)),
    ].join('') : '';
    $('caption').textContent = !live
      ? 'Q3 读出是任意单位的模拟量，与预测概率分图显示。残差只比较实测和拟合。切换载频后请按需更新失谐。'
      : result
        ? `驱动 ${result.drive_hz / 1e6} MHz。原始判 1 比例包含读出误差。频率与候选半周期的条件标准误分别为 ${fmt(fit.frequency_se_mhz, 5)} MHz 和 ${fmt(fit.pi_se_ns, 5)} ns。`
        : '请导入实际样品的逐时长计数。每个 CSV 对应一次测次，n₀ + n₁ + n_other 应等于 shots。';
    $('points').open = false;
    $('points').querySelector('div').replaceChildren();
    $('validation').hidden = !live || !result?.validation;
    controls();
    draw();
  }

  $('points').addEventListener('toggle', () => {
    if (!$('points').open) return;
    const cols = live ? ['区组', 'n₀', 'n₁', '其他', 'shots'] : [];
    $('points').querySelector('div').innerHTML = table(
      [...cols, '时长 (ns)', live ? 'n₁ / shots' : '读出 (a.u.)', '拟合', '残差'],
      points().map(p => [...(live ? [p.block_id, p.n0, p.n1, p.n_other, p.shots] : []),
        p.duration_ns, ...[p.observed, p.fitted, p.residual].map(n => n.toPrecision(7))]));
  });

  function renderValidation(v) {
    const interval = x => `${fmt(x.p1 ?? x.value)} [${fmt(x.low)}, ${fmt(x.high)}]`;
    const rows = [v, ...v.blocks].map(b => [b.block_id ?? '合计',
      ...['I', 'X', 'XX'].map(k => interval(b.sequences[k])), interval(b.contrast), interval(b.return_error)]);
    $('validation').innerHTML = `
      <div class="panel-head"><h2>B · ${esc(v.run_id)} · 独立测次验证</h2><span>每个 X 脉宽 ${v.pulse_ns} ns</span></div>
      <div class="rb-scroll">${table(['区组', 'P₁(I)', 'P₁(X)', 'P₁(XX)', '对比度 X − I', '回返差 XX − I'], rows)}</div>
      <p>按全部 shots 计算判 1 比例。方括号内为 95% 区间，比例采用 Wilson 方法，差值采用 Newcombe 方法。请先审查区组漂移。仅凭 Z 基读出无法区分旋转轴或给出门保真度。</p>`;
  }

  function clearScan(keepPicker = false) {
    ++analysisSeq;
    scan = check = pulse = result = null;
    analyzing = false;
    archive.clear();
    if (keepPicker && archive.opened()) archive.refresh();
    if (!keepPicker) $('scan').value = '';
    $('check').value = $('pulse').value = '';
    resetModels();
    for (const id of ['a-status', 'b-status', 'validation', 'warnings']) $(id).replaceChildren();
    $('frozen').textContent = '先用 A 标定，核对实际硬件时钟后冻结脉宽，再采集 B。修改脉宽需清除并重新标定。';
    renderTrace();
  }

  function batch(fileA, fileB) {
    const data = new FormData();
    data.append('scan', fileA);
    if (pulse) {
      data.append('pulse_ns', pulse);
      data.append('scan_sha256', result.scan_sha256);
    }
    if (fileB) data.append('check', fileB);
    return { method: 'POST', body: data };
  }

  async function analyze(second) {
    const input = second ? $('check') : $('scan');
    const file = input.files[0];
    if (!file) return;
    if (!second) clearScan(true);
    const id = ++analysisSeq;
    const status = second ? $('b-status') : $('a-status');
    status.textContent = '正在分析 ' + file.name + '…';
    analyzing = true;
    controls();
    error();
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error('单个 CSV 文件请控制在 2 MiB 以内。');
      const data = await api('analyze', batch(second ? scan : file, second ? file : null));
      if (id !== analysisSeq) return;
      result = data;
      $('warnings').innerHTML = data.warnings.map(w => `<div class="notice">${esc(w)}</div>`).join('');
      if (second) {
        check = file;
        renderValidation(data.validation);
        status.innerHTML = `${esc(data.validation.run_id)} · 见下方验证区间 ${sha(data.check_sha256)}`;
      } else {
        scan = file;
        status.innerHTML = `${esc(file.name)} · ${esc(data.run_id)} ${sha(data.scan_sha256)}
          <details><summary>查看 A 各区组拟合</summary><div class="rb-scroll">${
            table(['区组', 'MHz', '半周期 ns', 'R²'], data.fit_blocks.map(b =>
              [b.block_id, b.error || fmt(b.fit.frequency_mhz), fmt(b.fit?.pi_ns), fmt(b.fit?.r2)]))
          }</div></details>`;
        $('pulse').value = Number(data.fit.pi_ns.toPrecision(8));
      }
      if (live) renderTrace();
    } catch (e) {
      if (id === analysisSeq) {
        input.value = '';
        status.textContent = e.message;
        if (live) error(e.message);
      }
    } finally {
      if (id === analysisSeq) {
        analyzing = false;
        controls();
      }
    }
  }

  $('scan').addEventListener('change', () => analyze(false));
  $('check').addEventListener('change', () => analyze(true));
  $('clear').addEventListener('click', () => { error(); clearScan(); });
  $('freeze-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!result || pulse || analyzing) return;
    pulse = $('pulse').valueAsNumber;
    $('frozen').textContent = `已冻结 ${pulse} ns，并绑定 A 的 SHA-256。建议先导出 A，再以同一样品、不同测次采集 B。I 的脉宽填 0。`;
    controls();
    if (archive.opened()) archive.refresh();
  });

  function resetPrediction() {
    ++modelSeq;
    predicting = false;
    model = null;
    $('model-info').replaceChildren();
    $('model-status').textContent = '更新后随包导出';
    controls();
    draw();
  }

  function resetModels() {
    $('model-form').reset();
    if (live) $('model-form').elements.drive_mhz.value = '';
    $('device-form').reset();
    resetDevice();
    resetPrediction();
  }

  async function predict() {
    resetPrediction();
    if (!$('model-form').checkValidity()) return;
    const id = modelSeq;
    predicting = true;
    controls();
    $('model-status').textContent = '正在求解…';
    const params = new URLSearchParams(new FormData($('model-form')));
    params.set('max_ns', maxTime());
    try {
      const data = await api('model?' + params);
      if (id !== modelSeq) return;
      model = data;
      $('model-status').textContent = '预测已更新 · 随包导出';
      $('model-info').innerHTML = row('振荡频率', fmt(model.generalized_mhz) + ' MHz')
        + row('P₁ 峰值', fmt(model.peak_p1))
        + (model.undersampled ? '<div class="notice">预测采样较稀，不能据图判定周期。请缩短时长范围或降低驱动频率。</div>' : '');
      draw();
    } catch (e) {
      if (id === modelSeq) $('model-status').textContent = '预测未生成 · ' + e.message;
    } finally {
      if (id === modelSeq) {
        predicting = false;
        controls();
      }
    }
  }

  $('model-form').addEventListener('input', resetPrediction);
  $('model-form').addEventListener('submit', e => { e.preventDefault(); predict(); });

  function resetDevice() {
    ++deviceSeq;
    device = null;
    computingDevice = false;
    $('device-info').replaceChildren();
    controls();
  }

  $('device-clear').addEventListener('click', resetDevice);
  $('device-form').addEventListener('input', resetDevice);
  $('device-form').addEventListener('submit', async e => {
    e.preventDefault();
    resetDevice();
    const id = deviceSeq;
    computingDevice = true;
    controls();
    const params = new URLSearchParams(new FormData(e.target));
    $('device-info').textContent = '正在求解…';
    try {
      const s = await api('transmon?' + params);
      if (id !== deviceSeq) return;
      device = Object.fromEntries(params);
      $('device-info').innerHTML = [
        row('E<sub>J1</sub> / h · E<sub>J2</sub> / h (GHz)', fmt(s.ej1_ghz) + ' · ' + fmt(s.ej2_ghz)),
        row('有效 E<sub>J</sub> / h', fmt(s.ej_eff_ghz) + ' GHz'),
        row('E<sub>C</sub> / h', fmt(s.ec_ghz) + ' GHz'),
        row('E<sub>J</sub> / E<sub>C</sub>', fmt(s.ej_over_ec, 2)),
        row('f₀₁', fmt(s.f01_ghz, 6) + ' GHz'),
        row('非谐性', fmt(s.anharmonicity_mhz, 3) + ' MHz'),
        '<p>结果随包导出。请按实际载频与 f₀₁ 之差设置失谐，检查两能级近似与电荷色散。</p>',
      ].join('');
    } catch (err) {
      if (id === deviceSeq) $('device-info').textContent = err.message;
    } finally {
      if (id === deviceSeq) {
        computingDevice = false;
        controls();
      }
    }
  });

  async function download(path, options) {
    error();
    try {
      const response = await fetchResponse('/rabi/' + path, options);
      const link = document.createElement('a');
      const filename = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/);
      link.download = filename?.[1] || path.split('?')[0].split('/').at(-1);
      link.href = URL.createObjectURL(await response.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch (e) {
      error(e.message);
      toast(e.message, true);
    }
  }

  document.querySelectorAll('[data-rb-download]').forEach(b =>
    b.addEventListener('click', () => download(b.dataset.rbDownload)));
  $('export').addEventListener('click', async () => {
    exporting = true;
    controls();
    const params = new URLSearchParams(device || {});
    if (model) {
      params.set('drive_mhz', model.drive_mhz);
      params.set('detuning_mhz', model.detuning_mhz);
    }
    try {
      await download((live ? 'review.zip?' : 'reference.zip?') + params, live ? batch(scan, check) : {});
    } finally {
      exporting = false;
      controls();
    }
  });

  $('chain').addEventListener('click', async e => {
    const id = e.target.closest('[data-rb-trace]')?.dataset.rbTrace;
    if (!id) return;
    try { await traceObject(id); } catch (err) { toast(err.message, true); }
  });

  // Each quantity has its own ordinate. All panels use the recorded ns scale,
  // including nonuniform timestamps and repeated blocks at the same duration.
  function draw() {
    const host = $('chart');
    $('prediction-key').hidden = !model;
    if (!host.clientWidth) return;
    const data = points();
    $('cursor').textContent = '';
    host.replaceChildren();
    if (!model && !data.length) return;
    const width = host.clientWidth;
    const left = width < 400 ? 46 : 60, right = width - 24, end = maxTime();
    const x = t => left + (right - left) * t / end;
    let top = 27, svg = '';
    const panels = [];

    function panel(label, height, min, max, decimals, ticks) {
      const topAtStart = top;
      const y = value => topAtStart + height * (max - value) / (max - min);
      panels.push([top, height]);
      svg += `<text x="${left}" y="${top - 10}" font-weight="600">${label}</text>`;
      for (let n = 0; n <= ticks; n++) {
        const v = min + (max - min) * n / ticks;
        const line = Math.round(y(v)) + .5;
        svg += `<path d="M${left} ${line}H${right}" stroke="${v === 0 ? '#c2cfdd' : '#e3eaf3'}"/>
          <text x="${left - 8}" y="${line + 4}" text-anchor="end">${fmt(v, decimals)}</text>`;
      }
      top += height + 40;
      return y;
    }

    function line(rows, value, color) {
      const d = rows.map(p => fmt(x(p.duration_ns), 2) + ',' + fmt(value(p), 2)).join(' ');
      svg += `<polyline points="${d}" stroke="var(--rb-${color})" stroke-width="1.8" fill="none"/>`;
    }
    function dots(value, color) {
      svg += `<g fill="var(--rb-${color})" opacity=".8">${data.map(p =>
        `<circle cx="${fmt(x(p.duration_ns), 2)}" cy="${fmt(value(p), 2)}" r="${data.length > 500 || width < 400 ? 1.4 : 2.2}"/>`
      ).join('')}</g>`;
    }

    if (data.length) {
      const factor = live ? 1 : 1000;
      const values = data.flatMap(p => [p.observed * factor, p.fitted * factor]);
      const lo = Math.min(...values), hi = Math.max(...values);
      const pad = (hi - lo) * 0.05;
      const signal = panel(live ? '判 1 比例 · n₁ / shots' : '模拟读出 · 10⁻³ a.u.', 155,
        live ? Math.min(lo, 0) : lo - pad, live ? Math.max(hi, 1) : hi + pad, live ? 2 : 3, 4);
      line(data, p => signal(p.fitted * factor), 'fit');
      dots(p => signal(p.observed * factor), 'measure');
      const bound = Math.max(0.001, ...data.map(p => Math.abs(p.residual * factor))) * 1.05;
      const residual = panel(live ? '残差' : '残差 · 10⁻³ a.u.', 68, -bound, bound, 3, 2);
      dots(p => residual(p.residual * factor), 'res');
    }
    if (model) {
      const y = panel('QuTiP · 理想激发态概率 P₁', 92, 0, 1, 1, 2);
      line(model.points, p => y(p.p1), 'model');
    }

    const nticks = Math.max(3, Math.floor((right - left) / 84));
    for (let n = 0; n <= nticks; n++) {
      const t = n * end / nticks, xx = x(t);
      svg += `<text x="${xx}" y="${top - 21}" text-anchor="middle">${Number(t.toPrecision(4))}</text>`;
      for (const [y, h] of panels) {
        svg += `<path d="M${xx} ${y}v${h}" stroke="#b0c2dc" stroke-opacity=".4" stroke-dasharray="2,4"/>`;
      }
    }
    host.innerHTML = `<svg role="img" width="${width}" height="${top + 4}" aria-label="脉冲时长扫描，纵向分图分别显示实测拟合、残差与模型概率">
      ${svg}<text x="${width / 2}" y="${top - 1}" text-anchor="middle">脉冲时长 (ns)</text>
      <path stroke="#88a0bb" stroke-dasharray="3,3" visibility="hidden" d="M0 27V${top - 40}"/></svg>`;
    if (!data.length) return;
    const chart = host.firstElementChild, rule = chart.lastElementChild;
    const reset = () => {
      $('cursor').textContent = '移动指针查看最邻近时长点，完整数据见逐点表。';
      rule.setAttribute('visibility', 'hidden');
    };
    reset();
    chart.onpointerleave = reset;
    chart.onpointermove = e => {
      const target = (e.clientX - chart.getBoundingClientRect().left - left) * end / (right - left);
      const nearest = data.reduce((a, b) => Math.abs(a.duration_ns - target) <= Math.abs(b.duration_ns - target) ? a : b);
      rule.setAttribute('transform', 'translate(' + x(nearest.duration_ns) + ')');
      rule.setAttribute('visibility', 'visible');
      const measurement = [nearest.observed, nearest.fitted, nearest.residual].map(n => n.toPrecision(5));
      $('cursor').textContent = (live ? nearest.block_id + ' · ' : '') +
        `${nearest.duration_ns} ns · 实测 ${measurement[0]} · 拟合 ${measurement[1]} · 残差 ${measurement[2]}${live ? '' : ' a.u.'}`;
    };
  }
  let lastWidth;
  new ResizeObserver(() => {
    if (lastWidth === $('chart').clientWidth) return;
    lastWidth = $('chart').clientWidth;
    draw();
  }).observe($('chart'));

  function show(isLive) {
    if (live !== isLive) {
      live = isLive;
      resetModels();
    }
    $('source').hidden = live;
    $('default-note').hidden = live;
    $('import').hidden = !live;
    $('reference').setAttribute('aria-pressed', !live);
    $('sq01').setAttribute('aria-pressed', live);
    error();
    renderTrace();
    if (!live && !reference) loadReference();
    if (!live && !model && !predicting) predict();
  }

  $('slice').addEventListener('change', renderTrace);
  $('sq01').addEventListener('click', () => show(true));
  $('reference').addEventListener('click', () => show(false));

  return (currentProject, currentToken, visible) => {
    if (project !== currentProject || token !== currentToken) {
      project = currentProject;
      token = currentToken;
      ++refSeq;
      archive.reset();
      reference = null;
      $('summary').replaceChildren();
      $('slice').replaceChildren();
      $('slice').disabled = true;
      error();
      clearScan();
    }
    if (visible) show(live);
  };
};
