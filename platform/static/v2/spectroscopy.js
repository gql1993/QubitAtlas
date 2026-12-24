'use strict';

window.createSpectroscopyIntake = function ({ state, api, apiPost, apiUpload, esc, toast, imported }) {
  const host = document.getElementById('sp-intake');
  const project = 'PRJ-SQ01';
  const template = [
    '# object_id=OBJ-Q1', '# kind=spectroscopy', '# sample_serial=', '# measured_at=',
    '# temperature_k=', '# power_dbm=', '# reference_plane=', '# flux_phi0=',
    'frequency_ghz,amplitude', ''
  ].join('\r\n');
  const fileLimit = 8 * 1024 * 1024;
  const isDemo = item => item.raw_artifact_sha === 'a'.repeat(64) ||
    /synthetic|demo|合成|演示|样例/i.test([item.filename, item.notes].join(' '));
  const isQ1 = item => state.project === project && item.object_id === 'OBJ-Q1' && item.kind === 'spectroscopy';
  const trace = '<a href="#device/OBJ-Q1/trace">Q1 工程追溯 ↗</a>';
  let generation = 0;

  function reset() {
    generation++;
    host.inert = false;
    host.hidden = true;
    host.replaceChildren();
  }

  function downloadTemplate() {
    const a = document.createElement('a');
    a.download = 'SQ01-Q1-spectroscopy-template.csv';
    a.href = URL.createObjectURL(new Blob([template], { type: 'text/csv;charset=utf-8' }));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }

  function sampleOption(item) {
    const note = item.id === 'SMP-SQ01-A01' ? ' · 初始化样品' : '';
    return new Option(item.serial_number + note, item.id);
  }

  async function load(preferredRun) {
    reset();
    if (state.project !== project) return;
    const seq = generation;
    const token = state.token;
    const active = () => seq === generation && state.project === project &&
      token === state.token && state.view === 'measurements';
    host.hidden = false;
    host.textContent = '读取 Q1 频谱导入条件…';
    let runs;
    try {
      const data = await api('/device?project_id=PRJ-SQ01');
      if (!active()) return;
      runs = data.runs.filter(run => !run.stale && Number.isFinite(run.result?.f01_ghz));
    } catch (error) {
      if (active()) host.textContent = '暂时无法加载 Q1 器件仿真，请刷新。' + error.message;
      return;
    }
    const samples = state.samples.filter(item => item.project_id === project &&
      item.object_id === 'OBJ-CHIP' && item.status === 'active');
    host.innerHTML = `
      <div class="sp-line">
        <h2>Q1 真机频谱导入 <span class="badge blue">SQ-01</span></h2>
        <div class="sp-tools">${trace}<button type="button" id="sp-template">下载空模板</button></div>
      </div>
      <form id="sp-form" class="sp-fields">
        <label class="field">芯片样品
          <select name="sample_id" required><option value="">${samples.length ? '按实物序列号选择' : '请先登记样品'}</option></select>
        </label>
        <label class="field">器件仿真与磁通
          <select name="run_id" required><option value="">${runs.length ? '选择已保存的仿真' : '暂无可用仿真'}</option></select>
        </label>
        <label class="field">实测 CSV · UTF-8，最多 8 MiB
          <input type="file" name="file" accept=".csv" required>
        </label>
        <button type="submit" class="primary" disabled>登记测次</button>
      </form>
      <div class="sp-line sp-help">
        <button type="button" aria-controls="sp-new-sample" aria-expanded="${!samples.length}" id="sp-create">＋ 登记芯片样品</button>
        <span>${runs.length ? '仅列未过期的器件仿真。' : '请先在 ' + trace + ' 录入器件参数并保存仿真。'}</span>
        <details>
          <summary>CSV 填写要求</summary>
          <p>填写原始频谱和全部文件头。每个字段一行，样品序列号与所选实物一致。测量时间使用带时区的 ISO 8601 格式，包含 +08:00 或 Z 等时区标记。温度用 K，功率用 dBm，磁通填 Φ/Φ₀。请选择相同磁通工作点的仿真。</p>
          <p>每行填频率（GHz）及幅值，须含至少 3 个不同的正频率。只导入真机数据。实测拟合结果需另行登记与核验。</p>
          <pre>${esc(template)}</pre>
        </details>
      </div>
      <form id="sp-new-sample" ${samples.length ? 'hidden' : ''}>
        <label class="field">实物序列号
          <input required maxlength="120" name="serial_number" autocomplete="off" placeholder="与 CSV 中 sample_serial 一致">
        </label>
        <button type="submit">保存并选用</button>
      </form>
      <p id="sp-message" role="status"></p>`;
    const form = host.querySelector('#sp-form');
    const create = host.querySelector('#sp-new-sample');
    const toggle = host.querySelector('#sp-create');
    const message = host.querySelector('#sp-message');
    const { sample_id: sample, run_id: simulation, file } = form.elements;
    const submit = form.querySelector('[type=submit]');
    const notify = (text, error = false) => {
      message.textContent = text;
      message.classList.toggle('sp-error', error);
    };
    samples.forEach(item => sample.add(sampleOption(item)));
    runs.forEach(run => {
      const flux = run.inputs.flux_phi0;
      simulation.add(new Option(`${run.id} · ${flux} Φ₀ · ${run.result.f01_ghz.toFixed(6)} GHz`, run.id));
    });
    if (preferredRun) {
      simulation.value = preferredRun;
      if (!simulation.value) notify('指定仿真不可用，请返回器件页核对版本。', true);
    }
    function validate() {
      const upload = file.files[0];
      const invalid = upload && (!/\.csv$/i.test(upload.name) || !upload.size || upload.size > fileLimit);
      submit.disabled = !sample.value || !simulation.value || !upload || invalid;
      const seeded = sample.value === 'SMP-SQ01-A01';
      if (invalid) notify('请选择非空且不超过 8 MiB 的 CSV 文件。', true);
      else notify(seeded ? '此项是初始化样品。请确认实物序列号确为 SQ01-A01-001 后再登记。' : '');
    }
    form.addEventListener('change', validate);
    host.querySelector('#sp-template').addEventListener('click', downloadTemplate);
    toggle.addEventListener('click', () => {
      create.hidden = !create.hidden;
      toggle.setAttribute('aria-expanded', String(!create.hidden));
      if (!create.hidden) create.elements.serial_number.focus();
    });
    create.addEventListener('submit', async event => {
      event.preventDefault();
      if (!active() || host.inert) return;
      const serial = create.elements.serial_number.value.trim();
      if (!serial) return notify('请填写实物序列号。', true);
      host.inert = true;
      try {
        const item = await apiPost('/samples', {project_id: project, object_id: 'OBJ-CHIP', serial_number: serial});
        if (!active()) return;
        state.samples.push(item);
        sample.add(sampleOption(item));
        sample.value = item.id;
        create.reset();
        create.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        validate();
        notify('已登记并选用样品 ' + serial);
      } catch (error) {
        if (active()) notify(error.message, true);
      } finally {
        if (generation === seq) host.inert = false;
      }
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (!active() || host.inert || submit.disabled) return;
      const body = new FormData(form);
      body.set('project_id', project);
      host.inert = true;
      notify('正在核对样品、仿真和频谱文件…');
      let result;
      try {
        result = await apiUpload('/device/spectroscopy', body);
      } catch (error) {
        if (active()) notify(error.message, true);
        return;
      } finally {
        if (generation === seq) host.inert = false;
      }
      if (!active()) return;
      form.reset();
      validate();
      toast('测次已登记，请在详情中登记实测拟合结果。');
      try {
        await imported(result.measurement_id);
      } catch (error) {
        toast('测次已保存，刷新列表失败。' + error.message, true);
      }
    });
  }

  function fitForm(id) {
    return `<form class="form sp-fit" data-action="add-f01" data-measurement="${esc(id)}">
      <b>登记实测 f₀₁</b>
      <span>填写由原始扫频数据得到的拟合结果，提交后需核验。</span>
      <div class="sp-fields">
        <label class="field">拟合模型或方法<input name="model_kind" required maxlength="60"></label>
        <label class="field">拟合频率 f₀₁<input name="f01" type="number" min="0" step="any" required></label>
        <label class="field">频率单位<select name="unit" required>
          <option value="">选择单位</option><option>GHz</option><option>MHz</option><option>Hz</option>
        </select></label>
        <button type="submit">提交拟合</button>
      </div>
    </form>`;
  }

  function compareLink(item, fit) {
    if (!item.simulation_run_id || fit.status === 'rejected') return '';
    const query = new URLSearchParams({
      run_id: item.simulation_run_id, measurement_id: item.id, fit_id: fit.id
    });
    return `<a href="#device/OBJ-Q1/compare?${esc(query.toString())}">${fit.status === 'verified'
      ? '对照此拟合' : '查看对照条件'} ↗</a>`;
  }

  return { reset, load, isQ1, isDemo, fitForm, compareLink, trace };
};
