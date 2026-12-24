'use strict';

window.createDrawingDrafts = function ({state, api, apiPost, fetchResponse, esc, toast, saved}) {
  const $ = id => document.getElementById(id);
  const dialog = $('drawing-studio');
  const root = $('dd-work');
  const path = '/drawing-drafts';
  const names = {chain:'测量链路', timing:'Rabi 时序', plate:'封装底板', layout:'A01 版图'};
  const prompts = {
    chain:'画测量链路：微波源 → 衰减器 → Q1 → 放大器 → 采集卡',
    timing:'画 Rabi 时序图，脉宽 40 ns，延迟 100 ns，读出 0.5 μs',
    plate:'画 40×30 mm 四孔封装底板，孔径 4 mm，孔中心距边 5 mm',
    layout:'基于 A01 补绘版图，把 R1 与 Q1 的间隙改成 160 微米'
  };
  const edits = {chain:'在 Q1 后添加隔离器', timing:'脉宽改成 64 ns', plate:'把孔径改成 3.2 mm', layout:'间距改成 175 µm'};
  const labels = {pulse_ns:'驱动脉宽', delay_ns:'延迟', readout_ns:'读出时长',
    width_mm:'长',height_mm:'宽', hole_mm:'孔径',edge_mm:'孔中心距边',gap_um:'R1 与 Q1 间隙'};
  const engines = {local_classifier:'离线分类与规则提取',local_model:'本机大模型',parameters:'指定参数'};
  const route = () => /^#drawings\/new(?:\/([a-f0-9]{32}))?$/.exec(location.hash);
  let turn = 0, preview, busy = false, dirty = false, zoom = 1, apiReady = false;
  let hasKLayout = false, native = null;
  const previous = [];
  const current = n => n === turn && dialog.open;

  function reset(keepRoute = false) {
    ++turn;
    if (dialog.open) dialog.close();
    if (keepRoute !== true && route()) history.replaceState(null,'','#drawings');
    dialog.classList.remove('dd-inspect','dd-file');
    $('new-drawing-form').replaceChildren();
    root.replaceChildren();
    preview = native = null;
    previous.length = 0;
    busy = dirty = apiReady = false;
  }
  dialog.addEventListener('cancel', e => { e.preventDefault(); if (!dialog.hasAttribute('data-saving')) reset(); });
  $('dd-close').onclick = () => reset();
  function mode(ai) {
    if (!ai && zoom > 1) magnify(1);
    if (ai && !$('dd-work').hidden && root.children.length) return;
    dialog.classList.toggle('dd-file', !ai);
    $('dd-work').hidden = !ai;
    $('new-drawing-form').hidden = ai;
    $('dd-assist').setAttribute('aria-pressed', String(ai));
    $('dd-manual').setAttribute('aria-pressed', String(!ai));
    const manual = $('create-drawing-form')?.elements.object_id;
    if (manual && $('dd-object')) {
      if (ai && manual.value !== $('dd-object').value) {
        $('dd-object').value = manual.value;
        markChanged();
      } else if (!ai) manual.value = $('dd-object').value;
    }
  }
  $('dd-manual').onclick = () => mode(false);
  $('dd-assist').onclick = () => mode(true);
  function notice(message) {
    $('dd-notice').textContent = message || '';
    $('dd-notice').hidden = !message;
  }
  function message(msg = '', error = false) {
    const el = $('dd-message');
    el.textContent = msg;
    el.classList.toggle('dd-bad', error);
    el.hidden = !msg;
  }
  function updateActions() {
    const stale = !preview || dirty || !!$('dd-prompt').value.trim();
    $('dd-save').disabled = busy || stale;
    $('dd-undo').disabled = busy || !(preview && (stale || previous.length));
    $('dd-klayout').hidden = !hasKLayout || preview?.spec.kind !== 'layout';
    $('dd-klayout').disabled = busy || stale;
    $('dd-oas').hidden = !native;
    $('dd-oas').disabled = busy || stale;
    $('dd-dxf').disabled = busy || stale;
    $('dd-zip').hidden = !preview?.files.includes('zip');
    $('dd-zip').disabled = busy || stale;
    $('dd-zoom').disabled = busy || !preview;
    $('dd-status').textContent = busy ? '处理中…' : !preview ? '等待绘图' : stale ? '预览待更新' : '候选草图 · 未保存';
    $('dd-generate').textContent = busy ? '处理中…' : preview ? '更新草图' : '生成草图';
  }
  function setBusy(value, saving = false) {
    busy = value;
    dialog.toggleAttribute('data-saving', saving);
    $('dd-close').disabled = saving;
    $('dd-edit').disabled = saving;
    $('dd-controls').disabled = busy;
    $('dd-manual').disabled = busy;
    updateActions();
  }
  function markChanged() {
    dirty = true;
    updateActions();
    message('参数已修改。请更新草图后再下载或保存。');
  }
  function readSpec() {
    if (!preview) return null;
    const kind = preview.spec.kind;
    const nodes = kind === 'chain' ? $('dd-nodes').value.split(/(?:→|->|、|\n)/).map(x => x.trim()).filter(Boolean) : [];
    const parameters = Object.fromEntries(Array.from(root.querySelectorAll('[data-param]:enabled'), e => [e.dataset.param, e.valueAsNumber]));
    return {kind, title:$('dd-title').value.trim(), nodes, parameters};
  }
  function fields(spec) {
    const inputs = Object.entries(spec.parameters).map(([key, value]) => {
      const unit = key === 'gap_um' ? 'µm' : key.endsWith('_ns') ? 'ns' : 'mm';
      return `<label>${esc(labels[key])} · ${unit}<input type="number" step="any" required data-param="${esc(key)}" value="${esc(value)}"></label>`;
    }).join('');
    return `<label>图纸名称<input id="dd-title" value="${esc(spec.title)}" maxlength="40" required></label>
      ${spec.kind === 'chain' ? `<label>信号方向 · 用箭头分隔 2 至 8 个节点<textarea rows="2" id="dd-nodes" required maxlength="220">${esc(spec.nodes.join(' → '))}</textarea></label>` :
        `<div class="dd-grid">${inputs}</div>`}
      ${spec.kind === 'layout' ? '<small>基线 130 µm · 试改范围 50 至 250 µm，整数且与基线不同。</small>' : ''}`;
  }
  function show(data, prompt) {
    preview = data;
    dirty = false;
    $('dd-prompt').value = '';
    $('dd-prompt').placeholder = '继续修改，例如“' + edits[data.spec.kind] + '”';
    $('dd-spec').innerHTML = fields(data.spec);
    native = null;
    $('dd-object').value = data.object_id;
    $('dd-klayout').textContent = '调用 KLayout 转绘';
    $('dd-native-summary').hidden = true;
    $('dd-number').value = data.number;
    for (const button of root.querySelectorAll('[data-template]')) {
      button.setAttribute('aria-pressed',String(button.dataset.template === data.spec.kind));
    }
    const info = [engines[data.engine],data.model,...Object.entries(data.tools).map(([k,v])=>k+' '+v)];
    $('dd-source').textContent = info.filter(Boolean).join('  ·  ');
    $('dd-last').textContent = prompt || '按表单中的参数绘制';
    $('dd-last').title = $('dd-last').textContent;
    $('dd-info').innerHTML = data.checks.map(t=>`<span>${esc(t)}</span>`).join('');
    $('dd-notes').textContent = data.notes.join(' ');
    $('dd-example').textContent = prompts[data.spec.kind];
    $('dd-edit-example').textContent = edits[data.spec.kind];
    $('dd-visual').src = data.image;
    $('dd-visual').alt = data.spec.title + ' 的 DXF 回读预览';
    $('dd-visual').hidden = false;
    $('dd-place').hidden = true;
    $('dd-caption').textContent = data.number + '  /  ' + names[data.spec.kind] + '  ·  ' + data.sha256.slice(0,12);
    $('dd-caption').title = 'DXF SHA-256 ' + data.sha256;
    magnify(1);
  }
  async function generate(example, fromRecipe) {
    if (busy || !apiReady) return;
    const n = turn;
    const prompt = example || $('dd-prompt').value.trim();
    if (!$('dd-object').value) return message('请先选择所属对象。',true);
    if (!example && !fromRecipe && !$('dd-form').reportValidity()) return;
    if (!prompt && !preview && !fromRecipe) return message('请描述需求或选择一种图纸。',true);
    const use_model = !!prompt && !example && $('dd-engine').value === 'model';
    // A new drafting request must not inherit the example's title, nodes or dimensions.
    const fresh = example || /^(?:(?:请|帮我|给我|再|重新|新|\s))*(?:画|绘制|生成|新建|起草)/.test(prompt);
    const body = {project_id:state.project,object_id:$('dd-object').value,number:$('dd-number').value.trim(),
      spec:fromRecipe || (fresh ? null : readSpec()), prompt, use_model};
    if (example) $('dd-prompt').value = example;
    setBusy(true);
    message(use_model ? '正在请求本机大模型，再由 CAD 校验和绘制…' : '正在本机绘制 DXF 并回读图元…');
    try {
      const result = await apiPost(path + '/preview', body);
      if (!current(n)) return;
      if (preview) {
        previous.push([preview, $('dd-last').textContent]);
        if (previous.length > 6) previous.shift();
      }
      show(result, prompt);
      message();
    } catch (e) {
      if (!current(n)) return;
      message(e.message.startsWith('[') ? '请检查各项输入的长度、数量和单位。' : e.message,true);
    } finally {
      if (current(n)) setBusy(false);
    }
  }
  function displayNative(on) {
    $('dd-visual').src = on ? native.image : preview.image;
    $('dd-visual').alt = on ? 'KLayout 回读的 OASIS 图层轮廓' : preview.spec.title + ' 的 DXF 回读预览';
    $('dd-klayout').textContent = on ? '返回 DXF' : '查看 KLayout';
    $('dd-native-summary').hidden = !on;
    $('dd-native-summary').textContent = native.version + ' · GDS 与 OASIS 的 ' + native.layers +
      ' 个轮廓层一致。OASIS 单独下载，台账保留 DXF 和 GDS 图包。';
    const digest = on ? native.sha256 : preview.sha256;
    $('dd-caption').textContent = preview.number + (on ? ' / OASIS · R1 橙色 · Q1 青色 · ' : ' / A01 版图 · ') + digest.slice(0,12);
    $('dd-caption').title = (on ? 'OASIS' : 'DXF') + ' SHA-256 ' + digest;
    magnify(1);
  }
  async function runKLayout() {
    if (native) return displayNative($('dd-native-summary').hidden);
    const n = turn;
    setBusy(true);
    message('正在调用本机 KLayout 并复核图层轮廓…');
    try {
      const data = await apiPost(path + '/klayout', {
        project_id:state.project, object_id:preview.object_id, preview_id:preview.preview_id
      });
      if (!current(n)) return;
      native = data;
      displayNative(true);
      message();
    } catch (e) {
      if (current(n)) message(e.message,true);
    } finally {
      if (current(n)) setBusy(false);
    }
  }

  function magnify(factor) {
    zoom = factor;
    dialog.classList.toggle('dd-inspect', zoom > 1);
    $('dd-zoom').textContent = zoom > 1 ? '返回编辑' : '放大查看';
    $('dd-canvas').scrollTo(0,0);
  }
  async function download(ext) {
    const n = turn;
    const item = preview;
    try {
      const response = await fetchResponse(path + '/' + item.preview_id + '/files/' + ext);
      const blob = await response.blob();
      if (!current(n) || item !== preview || dirty || $('dd-prompt').value.trim()) return;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'QA-DRAFT-' + item.sha256.slice(0,12) + '.' + ext;
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    } catch (e) { if (current(n)) message(e.message,true); }
  }
  async function save() {
    if (!preview || $('dd-save').disabled) return;
    const n = turn;
    setBusy(true,true);
    message('正在写入候选修订…');
    try {
      const result = await apiPost(path + '/save', {project_id:state.project,object_id:preview.object_id,preview_id:preview.preview_id});
      if (!current(n)) return;
      reset();
      await saved(result.id);
    } catch (e) {
      if (current(n)) {
        setBusy(false);
        message(e.message,true);
      } else toast('请刷新图纸台账核对保存结果。',true);
    }
  }

  async function open(recipeId) {
    const n = ++turn;
    busy = dirty = apiReady = false;
    preview = native = null;
    previous.length = 0;
    dialog.removeAttribute('data-saving');
    $('dd-close').disabled = false;
    $('dd-edit').disabled = false;
    $('dd-manual').disabled = true;
    dialog.classList.remove('dd-inspect');
    mode(true);
    notice('');
    root.innerHTML = '<p class="dd-wait">正在检查本机绘图工具…</p>';
    if (!dialog.open) dialog.showModal();
    let info;
    try {
      info = await api(path + '/capabilities');
    } catch (e) {
      if (!current(n)) return;
      root.innerHTML = `<div class="dd-wait"><b>未能加载绘图接口</b>
        <p>${e.message === 'Not Found' ? '可在更新服务后使用辅助绘图，也可以先登记已有图纸。' : esc(e.message)}</p></div>`;
      $('dd-manual').disabled = false;
      return;
    }
    if (!current(n)) return;
    hasKLayout = !!info.klayout_app;
    if (info.preview_copy) notice('本机预览 · 保存到数据库副本，不会同步至正式服务。');
    apiReady = true;
    const manual = $('create-drawing-form').elements.object_id;
    root.innerHTML = `<form id="dd-form">
      <fieldset id="dd-controls">
        <div class="dd-row"><b>绘图需求</b>
          <select id="dd-engine" aria-label="指令处理方式">
            <option value="offline">本机离线识别</option>
            <option value="model" ${info.model_available ? '' : 'disabled'}>本机大模型${info.model_available ? ' · '+esc(info.model_name) : ' · 未配置'}</option>
          </select>
        </div>
        <div class="dd-request">
          <textarea id="dd-prompt" rows="3" aria-label="绘图需求或修改指令" maxlength="1000" placeholder="描述要画的图纸，或选下方样例开始"></textarea>
          <div class="dd-row"><button type="button" id="dd-undo">撤销修改</button>
            <button id="dd-generate" type="submit" class="primary" title="Ctrl + Enter">生成草图</button></div>
        </div>
        <small id="dd-privacy">离线识别图种与参数，调用 ezdxf 绘图。选择样例将替换草图。</small>
        <div class="dd-types">${Object.entries(names).map(([key,label]) =>
          `<button type="button" data-template="${key}" title="${esc(prompts[key])}" aria-pressed="false">${label}</button>`).join('')}</div>
        <details class="dd-help">
          <summary>怎么提要求、接入模型或智能体？</summary>
          <p>从头起稿可输入“<span id="dd-example">${esc(prompts.chain)}</span>”，按 Ctrl + Enter 绘图。再输入“<span id="dd-edit-example">${esc(edits.chain)}</span>”继续修改。</p>
          <p>本机模型须先在服务端设置 QUBITATLAS_DRAFT_MODEL 和 QUBITATLAS_DRAFT_MODEL_URL。选择本机大模型后，只有提交文字才调用它。</p>
          <p>已连接平台 MCP 的智能体可用 sq01_cad_draft 起稿。用同一账号打开它返回的链接，即可在此继续绘图。</p>
        </details>
        <div class="dd-sep"></div>
        <b>工程信息与参数</b>
        <div class="dd-pair">
          <label>所属对象<select id="dd-object" required>${manual.innerHTML}</select></label>
          <label>图号<input id="dd-number" maxlength="24" placeholder="自动生成"></label>
        </div>
        <div id="dd-spec"></div>
        <div id="dd-notes"></div>
      </fieldset>
    </form>
    <section class="dd-board">
      <div class="dd-row dd-cap"><div><b>草图预览</b><span id="dd-status"></span></div>
        <div class="dd-buttons"><button id="dd-klayout" type="button" hidden>调用 KLayout 转绘</button>
        <button id="dd-oas" type="button" hidden>下载 OASIS</button>
        <button id="dd-zoom" type="button">放大查看</button></div></div>
      <div id="dd-canvas">
        <span id="dd-place">选择图纸类型，生成可编辑 DXF</span>
        <img id="dd-visual" hidden alt="DXF 预览">
      </div>
      <div id="dd-caption"></div>
      <div class="dd-summary">
        <div id="dd-last"></div>
        <div id="dd-source"></div>
        <div id="dd-info"></div><div id="dd-native-summary" hidden></div>
      </div>
    </section>
    <footer class="dd-foot"><div>
      <div id="dd-message" role="status" hidden></div>
      <small>草图须经人工核验，不能直接投产。预览最长保留 ${esc(info.ttl_minutes)} 分钟。</small></div>
      <div class="dd-buttons">
        <button type="button" id="dd-zip" hidden>下载 GDS 图包</button>
        <button type="button" id="dd-dxf">下载 DXF</button>
        <button type="button" id="dd-save" class="primary">保存为候选修订</button>
      </div>
    </footer>`;
    $('dd-object').value = manual.value;
    $('dd-manual').disabled = false;
    $('dd-zoom').onclick = () => magnify(zoom > 1 ? 1 : 2);
    $('dd-visual').onclick = () => $('dd-zoom').click();
    $('dd-form').onsubmit = e => {e.preventDefault(); generate();};
    $('dd-prompt').onkeydown = e => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        $('dd-form').requestSubmit();
      }
    };
    $('dd-controls').oninput = e => {
      if (e.target.id === 'dd-engine') {
        $('dd-privacy').textContent = e.target.value === 'model' ?
          '仅在提交文字时把指令和参数交给本机模型解析。草图由脚本生成，样例离线运行。' :
          '离线识别图种与参数，调用 ezdxf 绘图。选择样例将替换草图。';
      } else if (e.target.id === 'dd-prompt') {
        updateActions();
        message(e.target.value.trim() ? '请更新草图以应用指令。' : dirty ? '参数已修改，请更新草图。' : '');
      } else markChanged();
    };
    for (const btn of root.querySelectorAll('[data-template]')) {
      btn.onclick = () => generate(prompts[btn.dataset.template]);
    }
    $('dd-dxf').onclick = () => download('dxf');
    $('dd-zip').onclick = () => download('zip');
    $('dd-klayout').onclick = runKLayout;
    $('dd-oas').onclick = () => {
      const a = document.createElement('a');
      a.href = 'data:application/octet-stream;base64,' + native.oas;
      a.download = 'QA-A01-' + native.sha256.slice(0,12) + '.oas';
      a.click();
    };
    $('dd-undo').onclick = () => {
      if (dirty || $('dd-prompt').value.trim()) show(preview, $('dd-last').textContent);
      else if (previous.length) show(...previous.pop());
      message('已恢复上一次预览，请核对参数。');
      updateActions();
    };
    $('dd-save').onclick = save;
    updateActions();
    if (!manual.value) return message('当前项目没有可用的所属对象，请先建立工程对象。',true);
    const handoff = route()?.[1];
    if (handoff && !recipeId) {
      setBusy(true);
      try {
        const data = await api(path + '/resume/' + handoff + '?project_id=' + encodeURIComponent(state.project));
        if (!current(n)) return;
        show(data, '从预览链接打开 · 请核对后保存');
      } catch (e) {
        if (current(n)) message(e.message, true);
      } finally {
        if (current(n)) setBusy(false);
      }
    } else if (recipeId) {
      setBusy(true);
      try {
        const recipe = await api(path + '/revisions/' + encodeURIComponent(recipeId) + '?project_id=' + encodeURIComponent(state.project));
        if (!current(n)) return;
        $('dd-object').value = recipe.object_id;
        setBusy(false);
        await generate('',recipe.spec);
        if (current(n) && preview) message('沿用初稿参数，另建图号。原修订不会被修改。');
      } catch (e) { if (current(n)) {setBusy(false);message(e.message,true);} }
    } else {
      const first =
        {'OBJ-WAVE':'timing','OBJ-PACKAGE':'plate'}[manual.value] || 'chain';
      await generate(prompts[first]);
    }
    if (current(n) && matchMedia('(pointer:fine)').matches) $('dd-prompt').focus({preventScroll:true});
  }
  async function describe(revisionId, host) {
    try {
      const data = await api(path + '/revisions/' + encodeURIComponent(revisionId) + '?project_id=' + encodeURIComponent(state.project));
      if (!host.isConnected) return;
      const params = data.spec.kind === 'chain' ? data.spec.nodes.join(' → ') :
        Object.entries(data.spec.parameters).map(([key,v])=>labels[key]+' '+v+' '+(key.endsWith('_um')?'µm':key.endsWith('_pct')?'%':key.split('_').pop())).join(' · ');
      host.innerHTML = `<div>${esc([engines[data.engine],data.model,data.object_revision_id].filter(Boolean).join(' · '))}</div>
        <div>${esc(params)}</div>${data.package_sha256 ?
          `<button type="button" class="sheet-download" data-sheet-sha="${esc(data.package_sha256)}" data-sheet-file="${esc('QA-A01-' + data.spec.parameters.gap_um + 'um.zip')}">下载初稿 GDS 与核对报告</button>` : ''}`;
    } catch { host.textContent = '无法读取初稿参数，请核对项目和权限。'; }
  }
  return {open,reset,describe,route};
};
