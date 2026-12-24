(() => {
  'use strict';

  const state = {
    view: 'objects',
    project: localStorage.getItem('v2.project') || 'PRJ-SQ01',
    token: localStorage.getItem('v2.token') || '',
    objects: [],
    interfaces: { ports: [], connections: [], transfers: [] },
    contracts: [],
    deliveryEdges: [],
    deliveryChains: [],
    drawings: [],
    recipes: [],
    deliveries: [],
    simulations: [],
    benchmarks: [],
    benchmarkResults: {},
    measurements: [],
    samples: [],
    parameters: [],
    comparison: null,
    requirements: [],
    configurations: [],
    definitions: [],
    changes: [],
    jobs: [],
    selectedObject: null,
    selectedPort: null,
    selectedContract: null,
    selectedDrawing: null,
    selectedRecipe: null,
    selectedDelivery: null,
    deliveryReport: null,
    selectedSimulation: null,
    selectedBenchmark: null,
    selectedMeasurement: null,
    selectedParameter: null,
    selectedRequirement: null,
    selectedConfiguration: null,
    selectedDefinition: null,
    selectedChange: null,
    selectedJob: null,
    releaseIds: {}
  };

  const KINDS = [
    ['chip_layout', '芯片版图'], ['junction_process', '结工艺图'],
    ['test_timing', '测试时序图'], ['measurement_diagram', '测量框图'],
    ['package', '封装与互联'], ['control', '测控链路'],
    ['facility', '设施工程图'], ['other', '其他图纸']
  ];
  const kindName = (code) => (KINDS.find(([key]) => key === code) || [code, code])[1];
  const configFor = (project) => `${project.replace(/^PRJ-/, 'CFG-')}-DESIGN`;

  async function activeDesign(project, configs) {
    const list = configs || (await api(`/configurations?project_id=${encodeURIComponent(project)}`)).items;
    const active = list.filter(c => c.status === 'active' && c.state === 'design');
    if (active.length === 1) return active[0];
    let current = list.find(c => c.id === configFor(project));
    const seen = new Set();
    while (current && current.status === 'frozen' && !seen.has(current.id)) {
      seen.add(current.id);
      const history = (await api(`/configurations/${encodeURIComponent(current.id)}/replacement`)).items;
      const successor = history.find(e => e.before.configuration_id === current.id);
      current = list.find(c => c.id === successor?.after.configuration_id);
    }
    return current?.status === 'active' ? current : active.find(c => c.id === state.selectedConfiguration);
  }

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);

  // Monotonic render tokens: an in-flight fetch must not repaint the detail
  // panel after a newer selection (or after the user started editing it).
  const renderSeq = { objects: 0, requirement: 0, configuration: 0, definition: 0, change: 0, simulation: 0, delivery: 0, port: 0, parameter: 0, benchmark: 0, contract: 0, recipe: 0, drawing: 0, drawings: 0 };

  let toastTimer;
  function toast(message, isError = false) {
    const node = $('toast');
    node.textContent = message;
    node.classList.toggle('error', isError);
    node.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove('show'), 4200);
  }

  async function parseError(response) {
    let detail = '';
    try {
      const data = await response.json();
      detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    } catch { detail = ''; }
    return detail || `HTTP ${response.status}`;
  }

  async function fetchResponse(path, options = {}) {
    const headers = options.headers || {};
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    const response = await fetch(`/v1${path}`, { ...options, headers });
    if (!response.ok) throw new Error(await parseError(response));
    return response;
  }

  async function request(path, options = {}) {
    const response = await fetchResponse(path, options);
    if (response.status === 204) return null;
    return response.json();
  }

  async function api(path) {
    return request(path);
  }

  async function apiPost(path, body) {
    return request(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {})
    });
  }

  async function apiUpload(path, formData) {
    return request(path, { method: 'POST', body: formData });
  }

  async function apiDelete(path) {
    return request(path, { method: 'DELETE' });
  }

  function setView(view) {
    if (view !== 'drawings') {
      drafts.reset();
      edits.reset();
      if (location.hash === '#drawings') history.replaceState(null, '', location.pathname + location.search);
    }
    if (view !== 'objects') {
      if (objectSpace.routed()) history.replaceState(null, '', location.pathname + location.search);
      if (state.view === 'objects') objectSpace.clear();
    }
    state.view = view;
    if (view !== 'drawings') sheets.clearRoute();
    device.route(view);
    if (view === 'rabi' || location.hash === '#rabi') {
      history.replaceState(null, '', view === 'rabi' ? '#rabi' : location.pathname + location.search);
    }
    document.querySelectorAll('.tabs button').forEach((button) => {
      button.classList.toggle('active', button.dataset.view === view);
    });
    document.querySelectorAll('.view').forEach((section) => {
      section.hidden = section.id !== `view-${view}`;
    });
  }

  async function refresh() {
    const previousProject = state.project;
    const previousToken = state.token;
    state.project = $('project').value.trim() || 'PRJ-SQ01';
    state.token = $('token').value.trim();
    if (previousProject !== state.project || previousToken !== state.token) {
      ++renderSeq.objects;
      state.objects = [];
      state.selectedObject = null;
      objectSpace.reset();
      drafts.reset();
      edits.reset();
      guide.reset();
      if (previousProject !== state.project && objectSpace.routed()) history.replaceState(null, '', '#objects');
    }
    localStorage.setItem('v2.project', state.project);
    localStorage.setItem('v2.token', state.token);
    try {
      sheets.resetContext();
      device.resetContext();
      refreshRabi(state.project, state.token, state.view === 'rabi');
      if (state.view === 'device') await device.load();
      if (state.view === 'rabi') await sheets.load();
      if (state.view === 'overview') await loadOverview();
      if (state.view === 'objects') {
        objectSpace.clear();
        if (await loadObjects()) await objectSpace.initial();
      }
      if (state.view === 'interfaces') await loadInterfaces();
      if (state.view === 'models') await loadModels();
      if (state.view === 'drawings') {
        await loadDrawings();
        if (state.view === 'drawings' && drafts.route() && !$('drawing-studio').open) {
          await showNewDrawingForm();
        }
        const edit = edits.route();
        if (state.view === 'drawings' && edit && !$('de-studio').open) await edits.open(null,null,edit[1]);
      }
      if (state.view === 'recipes') await loadRecipes();
      if (state.view === 'deliveries') await loadDeliveries();
      if (state.view === 'simulations') await loadSimulations();
      if (state.view === 'benchmarks') await loadBenchmarks();
      if (state.view === 'measurements') await loadMeasurements();
      if (state.view === 'parameters') await loadParameters();
      if (state.view === 'master') await loadMaster();
      if (state.view === 'impact') await loadImpact();
      if (state.view === 'jobs') await loadJobs();
      if (state.view === 'audit') await loadAudit();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function orderedObjectTree(items) {
    const byParent = new Map();
    const ids = new Set(items.map((item) => item.id));
    items.forEach((item) => {
      const parent = item.parent_id && ids.has(item.parent_id) ? item.parent_id : '';
      if (!byParent.has(parent)) byParent.set(parent, []);
      byParent.get(parent).push(item);
    });
    const ordered = [];
    const walk = (parent, depth) => {
      const children = (byParent.get(parent) || []).slice().sort(
        (a, b) => a.name.localeCompare(b.name, 'zh')
      );
      children.forEach((item) => {
        ordered.push({ ...item, depth });
        walk(item.id, depth + 1);
      });
    };
    walk('', 0);
    return ordered;
  }

  function renderOverviewTopology() {
    const host = $('overview-topology');
    if (!host) return;
    host.innerHTML = `
      <svg viewBox="0 0 900 430" role="img" aria-label="SQ-01 单比特芯片拓扑：Q1、SQUID、JJ-A/B、R1、XY/Z/Read 端口与测控采集">
        <defs>
          <marker id="topo-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0 0 L10 5 L0 10 Z" fill="#8eaed7"/>
          </marker>
        </defs>
        <rect class="topo-chip" x="24" y="24" width="852" height="310" rx="12"/>
        <g class="topo-node" data-object="OBJ-CHIP">
          <rect x="38" y="38" width="250" height="42" fill="transparent" pointer-events="all"/>
          <text x="44" y="52">SQ-01 单比特芯片</text>
          <text class="sub" x="44" y="68">芯片 · L2 · 点击查看追溯</text>
        </g>

        <g class="topo-node" data-object="OBJ-Q1">
          <rect class="shape" x="80" y="100" width="300" height="190" rx="10"/>
          <text x="230" y="126" text-anchor="middle">Q1 可调量子比特</text>
          <text class="sub" x="230" y="142" text-anchor="middle">Transmon 单比特 · L3</text>
          <path class="topo-wire" d="M120 200 H170"/>
          <path class="topo-wire" d="M120 180 V220"/>
          <path class="topo-wire" d="M132 180 V220"/>
          <text class="topo-label" x="126" y="238" text-anchor="middle">C</text>
          <path class="topo-wire" d="M170 200 H190"/>
          <g class="topo-node" data-object="OBJ-SQUID">
            <path class="shape" d="M190 160 H300 V230 H190 Z"/>
            <text class="sub" x="245" y="262" text-anchor="middle">双结 SQUID · L4</text>
          </g>
          <g class="topo-node topo-junction" data-object="OBJ-JJA">
            <rect class="shape" x="232" y="150" width="26" height="20"/>
            <path d="M232 150 L258 170 M258 150 L232 170" stroke="#9a6017" fill="none"/>
            <text x="268" y="160">JJ-A</text>
          </g>
          <g class="topo-node topo-junction" data-object="OBJ-JJB">
            <rect class="shape" x="232" y="220" width="26" height="20"/>
            <path d="M232 220 L258 240 M258 220 L232 240" stroke="#9a6017" fill="none"/>
            <text x="268" y="240">JJ-B</text>
          </g>
        </g>

        <g class="topo-node" data-object="OBJ-R1">
          <rect class="shape" x="520" y="120" width="230" height="140" rx="10"/>
          <text x="635" y="146" text-anchor="middle">R1 读出谐振腔</text>
          <text class="sub" x="635" y="162" text-anchor="middle">读出谐振腔 · L3</text>
          <path class="topo-wire" d="M555 210 H580 V180 H610 V240 H640 V180 H670 V210 H690"/>
        </g>
        <path class="topo-wire" d="M380 200 H520" marker-end="url(#topo-arrow)"/>
        <path class="topo-wire" d="M440 180 V220"/>
        <path class="topo-wire" d="M452 180 V220"/>
        <text class="topo-label" x="446" y="174" text-anchor="middle">g</text>

        <circle cx="130" cy="300" r="5" fill="#fff" stroke="#8eaed7"/>
        <circle cx="250" cy="300" r="5" fill="#fff" stroke="#8eaed7"/>
        <circle cx="560" cy="300" r="5" fill="#fff" stroke="#8eaed7"/>
        <circle cx="700" cy="300" r="5" fill="#fff" stroke="#8eaed7"/>
        <path class="topo-wire" d="M130 300 V270 H190"/>
        <path class="topo-wire" d="M250 300 V260"/>
        <path class="topo-wire" d="M560 300 V260 H600"/>
        <path class="topo-wire" d="M700 300 V260 H670"/>
        <text class="topo-label" x="120" y="322" text-anchor="end">XY 输入</text>
        <text class="topo-label" x="260" y="322" text-anchor="start">Z / 磁通</text>
        <text class="topo-label" x="550" y="322" text-anchor="end">读出输入</text>
        <text class="topo-label" x="710" y="322" text-anchor="start">读出输出</text>

        <g class="topo-node" data-object="OBJ-CONTROL">
          <rect class="shape" x="50" y="362" width="230" height="48" rx="8"/>
          <text x="165" y="384" text-anchor="middle">测控机架 XY / Z</text>
          <text class="sub" x="165" y="400" text-anchor="middle">测控分系统 · L1</text>
        </g>
        <g class="topo-node" data-object="OBJ-ACQ">
          <rect class="shape" x="520" y="362" width="330" height="48" rx="8"/>
          <text x="685" y="384" text-anchor="middle">采集与解调</text>
          <text class="sub" x="685" y="400" text-anchor="middle">采集分系统 · L2</text>
        </g>
        <path class="topo-wire" d="M130 362 V310" marker-end="url(#topo-arrow)"/>
        <path class="topo-wire" d="M250 362 V310" marker-end="url(#topo-arrow)"/>
        <path class="topo-wire" d="M560 362 V310" marker-end="url(#topo-arrow)"/>
        <path class="topo-wire" d="M700 362 V310" marker-end="url(#topo-arrow)"/>
        <text class="topo-label" x="40" y="426">点击对象查看追溯；右侧缩略图进入图纸详情</text>
      </svg>`;
  }

  function overviewKpi(label, value, sub) {
    return `<div class="kpi"><div class="k">${esc(value)}</div><div class="l">${esc(label)}</div><div class="s">${esc(sub)}</div></div>`;
  }

  const demoEvidence = item => ['placeholder', 'synthetic'].includes(item.evidence_kind);

  function renderOverviewKpis(data) {
    const realDrawings = data.drawings.filter(item => item.artifact_available).length;
    const pendingRequirements = data.requirements.filter(
      (item) => item.status !== 'active'
    ).length;
    const projectDeliveries = data.deliveries.filter(item => !demoEvidence(item)).length;
    $('overview-kpis').innerHTML = [
      overviewKpi('工程对象', data.objects.length, '六级分解'),
      overviewKpi('图纸', data.drawings.length, `${realDrawings} 张有源文件`),
      overviewKpi('试验配方', data.recipes.length, '关联图纸修订'),
      overviewKpi('BOM', data.bom.length, '设计态'),
      overviewKpi('需求', data.requirements.length, `${pendingRequirements} 条待核验`),
      overviewKpi('设计交付', data.deliveries.length, `${projectDeliveries} 个非占位记录`),
    ].join('');
    const project = data.project || {};
    $('overview-status').innerHTML = `
      <span class="badge green">${esc(project.id || state.project)}</span>
      <span>${data.objects.length} 对象 · ${data.drawings.length} 图纸</span>
      <span>${pendingRequirements} 条需求待核验</span>`;
  }

  function renderOverviewDrawings() {
    const host = $('overview-drawings');
    if (!host) return;
    const previewable = state.drawings
      .filter(isPreviewableDrawing)
      .sort((a, b) => a.number.localeCompare(b.number))
      .slice(0, 4);
    host.innerHTML = previewable.length ? previewable.map((item) => `
      <button type="button" class="mini-card" data-overview-drawing="${esc(item.id)}">
        <div class="thumb"><img src="/v1/drawings/${encodeURIComponent(item.id)}/revisions/${encodeURIComponent(item.preview_revision_id)}/preview" alt="${esc(item.title)} 预览" loading="lazy"></div>
        <strong>${esc(item.title)}</strong>
        <small>${esc(item.number)}</small>
      </button>`).join('') : '<p class="muted">暂无可渲染图纸。</p>';
  }

  function renderOverviewFlow(data) {
    const realCount = rows => rows.filter(row => !demoEvidence(row) && row.evidence_kind !== 'missing').length;
    const steps = [
      ['图纸', realCount(data.drawings), '有源文件，含待审候选', 'drawings'],
      ['设计交付', realCount(data.deliveries), '不含占位', 'deliveries'],
      ['仿真 / 基准', `${realCount(data.simulations)} / ${data.benchmarks.length}`, '仿真不含占位', 'simulations'],
      ['测次 / 标定', realCount(data.measurements), '有原件，排除已标记演示', 'measurements'],
    ];
    $('overview-flow').innerHTML = steps.map(([label, value, sub, view]) => `
      <button type="button" class="flow-step" data-overview-view="${view}">
        <div class="k">${esc(value)}</div>
        <div class="l">${esc(label)} · ${esc(sub)}</div>
      </button>`).join('');
  }

  async function loadOverview() {
    try {
      const [project, objects, drawings, requirements, recipes, deliveries, simulations, measurements, benchmarks, bom] = await Promise.all([
        api(`/projects/${encodeURIComponent(state.project)}`),
        api(`/objects?project_id=${encodeURIComponent(state.project)}`),
        api(`/drawings?project_id=${encodeURIComponent(state.project)}`),
        api(`/requirements?project_id=${encodeURIComponent(state.project)}`),
        api(`/test-recipes?project_id=${encodeURIComponent(state.project)}`),
        api(`/design-deliveries?project_id=${encodeURIComponent(state.project)}`),
        api(`/simulation-runs?project_id=${encodeURIComponent(state.project)}`),
        api(`/measurement-runs?project_id=${encodeURIComponent(state.project)}`),
        api(`/benchmark-cases?project_id=${encodeURIComponent(state.project)}`),
        activeDesign(state.project).then(c => c ? api(`/bom-items?configuration_id=${encodeURIComponent(c.id)}`) : {items: []}),
      ]);
      state.objects = objects.items || [];
      state.drawings = drawings.items || [];
      $('overview-eyebrow').textContent = `${project.code} · 项目总览`;
      $('overview-title').textContent = project.name;
      renderOverviewTopology();
      renderOverviewKpis({
        project,
        objects: state.objects,
        drawings: state.drawings,
        requirements: requirements.items || [],
        recipes: recipes.items || [],
        deliveries: deliveries.items || [],
        simulations: simulations.items || [],
        measurements: measurements.items || [],
        benchmarks: benchmarks.items || [],
        bom: bom.items || []
      });
      renderOverviewDrawings();
      renderOverviewFlow({
        drawings: state.drawings,
        deliveries: deliveries.items || [],
        simulations: simulations.items || [],
        benchmarks: benchmarks.items || [],
        measurements: measurements.items || []
      });
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function loadObjects() {
    const n = ++renderSeq.objects;
    const data = await api(`/objects?project_id=${encodeURIComponent(state.project)}`);
    if (n !== renderSeq.objects) return false;
    state.objects = data.items || [];
    objectSpace.tree();
    return true;
  }

  async function ensureObjects() {
    if (!state.objects.length) await loadObjects();
    return state.objects;
  }

  async function showTrace(id, tab) {
    await objectSpace.select(id, tab);
  }

  async function handleObjectDetailSubmit(event) {
    const form = event.target;
    const action = form.dataset.action;
    if (!['review-object-revision', 'add-object-revision'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    const objectId = form.dataset.object;
    try {
      if (action === 'review-object-revision') {
        await apiPost(`/object-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        toast('对象修订核验已提交。');
      } else {
        let attributes;
        try {
          attributes = JSON.parse(form.elements.attributes.value || '{}');
        } catch {
          throw new Error('对象属性必须是合法 JSON');
        }
        const payload = { summary: form.elements.summary.value, attributes };
        if (form.elements.name.value.trim()) payload.name = form.elements.name.value.trim();
        await apiPost(`/objects/${encodeURIComponent(objectId)}/revisions`, payload);
        toast('对象候选修订已创建。');
      }
      if (state.selectedObject === objectId && state.view === 'objects' && await loadObjects()) {
        await showTrace(objectId, 'revisions');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function showNewObjectForm() {
    await ensureObjects();
    try {
      const [definitions, configurations] = await Promise.all([
        api(`/object-definitions?project_id=${encodeURIComponent(state.project)}`),
        api(`/configurations?project_id=${encodeURIComponent(state.project)}`)
      ]);
      state.definitions = definitions.items || [];
      state.configurations = configurations.items || [];
      const configuration = await activeDesign(state.project, state.configurations)
        || state.configurations.find(c => c.status === 'active');
      if (!configuration) {
        toast('当前项目没有可用配置，请先在需求与BOM页创建配置。', true);
        return;
      }
      const definitionOptions = state.definitions.map((item) => (
        `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.kind)}</option>`
      )).join('');
      $('new-object-form').innerHTML = `
        <form class="form" id="create-object-form" data-configuration="${esc(configuration.id)}">
          <div class="field"><label>名称 *</label><input name="name" required maxlength="200"></div>
          <div class="field"><label>类别 *</label><input name="kind" required maxlength="80"></div>
          <div class="field"><label>父对象</label><select name="parent_id"><option value="">（无父对象，作为根节点）</option>${objectOptions()}</select></div>
          <div class="field"><label>定义模板</label><select name="definition_id"><option value="">（无）</option>${definitionOptions}</select></div>
          <div class="field"><label>摘要</label><textarea name="summary" maxlength="2000"></textarea></div>
          <div class="actions"><button type="submit" class="primary">创建对象</button><button type="button" data-cancel-object>取消</button></div>
        </form>`;
      const form = $('create-object-form');
      if (state.selectedObject) form.elements.parent_id.value = state.selectedObject;
      form.elements.definition_id.addEventListener('change', () => {
        const definition = state.definitions.find(
          (item) => item.id === form.elements.definition_id.value
        );
        if (definition) form.elements.kind.value = definition.kind;
      });
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function handleNewObject(event) {
    const form = event.target;
    if (!form || form.id !== 'create-object-form') return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const values = Object.fromEntries(new FormData(form).entries());
      if (!values.parent_id) delete values.parent_id;
      if (!values.definition_id) delete values.definition_id;
      const created = await apiPost('/objects', {
        ...values,
        project_id: state.project,
        configuration_id: form.dataset.configuration
      });
      $('new-object-form').innerHTML = '';
      await loadObjects();
      if (created.object?.id) await showTrace(created.object.id, 'revisions');
      toast('对象已创建。');
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function loadInterfaces() {
    const data = await api(`/interfaces?project_id=${encodeURIComponent(state.project)}`);
    state.interfaces = {
      ports: data.ports || [],
      connections: data.connections || [],
      transfers: data.transfers || []
    };
    $('port-count').textContent = `${state.interfaces.ports.length} 个`;
    if (!state.interfaces.ports.some((item) => item.id === state.selectedPort)) {
      state.selectedPort = state.interfaces.ports[0]?.id || null;
    }
    $('port-list').innerHTML = state.interfaces.ports.length
      ? state.interfaces.ports.map((item) => `
        <button type="button" class="item ${state.selectedPort === item.id ? 'selected' : ''}" data-port="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.object_name || item.object_id)} · ${esc(item.status)}</small>
        </button>`).join('')
      : '<p class="empty">暂无端口。</p>';
    if (state.selectedPort) {
      await showPort(state.selectedPort);
    } else {
      $('port-detail').innerHTML = '<p class="muted">选择端口查看修订、连接与内部传递。</p>';
    }
  }

  function portRevisionOptions(directions) {
    return state.interfaces.ports
      .filter((port) => port.current_revision_id)
      .filter((port) => directions.includes(port.revision?.direction))
      .map((port) => (
        `<option value="${esc(port.current_revision_id)}">${esc(port.object_name || port.object_id)} · ${esc(port.name)}</option>`
      )).join('');
  }

  async function showPort(id) {
    state.selectedPort = id;
    const seq = ++renderSeq.port;
    document.querySelectorAll('[data-port]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.port === id);
    });
    try {
      const detail = await api(`/ports/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.port) return;
      const port = detail.port;
      const revisions = detail.revisions || [];
      const candidate = revisions.find((item) => item.status === 'candidate');
      const current = revisions.find((item) => item.status === 'current');
      const shown = current || candidate;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(port.name)}</strong><span class="badge blue">${esc(port.status)}</span></div>`);
      parts.push(`<div class="row"><span>对象</span><span>${esc(port.object_id)}</span></div>`);
      parts.push(`<div class="row"><span>当前修订</span><code>${esc(port.current_revision_id || '无')}</code></div>`);
      parts.push(`<div class="row"><span>候选修订</span><code>${esc(port.candidate_revision_id || '无')}</code></div>`);
      if (shown) {
        parts.push(`<div class="row"><span>方向 / 介质</span><span>${esc(shown.direction)} · ${esc(shown.medium)}</span></div>`);
        parts.push(`<div class="row"><span>物理量 / 单位</span><span>${esc(shown.quantity)} · ${esc(shown.unit)}</span></div>`);
        parts.push(`<div class="row"><span>参考面</span><span>${esc(shown.reference_plane)}</span></div>`);
      }
      parts.push(`<h3>修订历史 (${revisions.length})</h3>`);
      parts.push(revisions.length ? `<ul>${revisions.map((item) => `
        <li><code>${esc(item.id)}</code> · ${esc(item.direction)} · ${esc(item.quantity)} ${esc(item.unit)} · <span class="badge ${item.status === 'current' ? 'green' : 'orange'}">${esc(item.status)}</span></li>`).join('')}</ul>` : '<p class="muted">暂无修订。</p>');

      if (candidate) {
        parts.push(`
          <form class="form" data-action="review-port" data-port="${esc(id)}" data-revision="${esc(candidate.id)}">
            <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
            <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
            <div class="actions"><button type="submit" class="primary">提交核验</button></div>
          </form>`);
      }

      parts.push(`
        <form class="form" data-action="add-port-revision" data-port="${esc(id)}">
          <div class="field"><label>方向</label><select name="direction"><option value="output">输出</option><option value="input">输入</option><option value="bidirectional">双向</option></select></div>
          <div class="field"><label>介质 *</label><input name="medium" required maxlength="80" value="${esc(shown?.medium || 'microwave')}"></div>
          <div class="field"><label>物理量 *</label><input name="quantity" required maxlength="80" value="${esc(shown?.quantity || 'voltage')}"></div>
          <div class="field"><label>单位 *</label><input name="unit" required maxlength="40" value="${esc(shown?.unit || 'V')}"></div>
          <div class="field"><label>参考面 *</label><input name="reference_plane" required maxlength="200" value="${esc(shown?.reference_plane || '')}"></div>
          <div class="field"><label>备注</label><input name="notes" maxlength="2000"></div>
          <div class="actions"><button type="submit">新增候选修订</button></div>
        </form>`);

      const links = state.interfaces.connections.filter(
        (item) => item.from?.port_id === id || item.to?.port_id === id
      );
      parts.push(`<h3>连接 (${links.length})</h3>`);
      parts.push(links.length ? `<ul>${links.map((item) => `
        <li>
          <code>${esc(item.from?.port_name || '—')}</code> · ${esc(item.from?.object_name || '')} →
          <code>${esc(item.to?.port_name || '—')}</code> · ${esc(item.to?.object_name || '')}
          <span class="badge ${item.status === 'verified' ? 'green' : item.status === 'stale' ? 'red' : 'orange'}">${esc(item.status)}</span>
          <div class="muted">${esc(item.note || '')}</div>
          ${item.status === 'recorded' || item.status === 'stale' ? `<div class="actions"><button type="button" data-action="verify-connection" data-connection="${esc(item.id)}">核验连接</button></div>` : ''}
        </li>`).join('')}</ul>` : '<p class="muted">暂无连接。</p>');

      const transfers = state.interfaces.transfers.filter(
        (item) => item.from?.port_id === id || item.to?.port_id === id
      );
      parts.push(`<h3>内部传递 (${transfers.length})</h3>`);
      parts.push(transfers.length ? `<ul>${transfers.map((item) => `
        <li>${esc(item.model_kind)} = ${esc(item.value)} ± ${esc(item.uncertainty)} · ${esc(item.from?.port_name || '')} → ${esc(item.to?.port_name || '')} <span class="badge ${item.status === 'verified' ? 'green' : 'orange'}">${esc(item.status)}</span></li>`).join('')}</ul>` : '<p class="muted">暂无内部传递。</p>');

      parts.push(`
        <h3>新建连接</h3>
        <form class="form" data-action="create-connection">
          <div class="field"><label>源端口（输出）</label><select name="from_port_revision_id">${portRevisionOptions(['output', 'bidirectional'])}</select></div>
          <div class="field"><label>目标端口（输入）</label><select name="to_port_revision_id">${portRevisionOptions(['input', 'bidirectional'])}</select></div>
          <div class="field"><label>备注</label><input name="note" maxlength="2000"></div>
          <div class="actions"><button type="submit" class="primary">建立连接</button></div>
        </form>`);
      $('port-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.port) return;
      $('port-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewPortForm() {
    await ensureObjects();
    $('new-port-form').innerHTML = `
      <form class="form" id="create-port-form">
        <div class="field"><label>对象</label><select name="object_id">${objectOptions()}</select></div>
        <div class="field"><label>端口名称 *</label><input name="name" required maxlength="120"></div>
        <div class="field"><label>方向</label><select name="direction"><option value="output">输出</option><option value="input">输入</option><option value="bidirectional">双向</option></select></div>
        <div class="field"><label>介质 *</label><input name="medium" required maxlength="80" value="microwave"></div>
        <div class="field"><label>物理量 *</label><input name="quantity" required maxlength="80" value="voltage"></div>
        <div class="field"><label>单位 *</label><input name="unit" required maxlength="40" value="V"></div>
        <div class="field"><label>参考面 *</label><input name="reference_plane" required maxlength="200"></div>
        <div class="field"><label>备注</label><input name="notes" maxlength="2000"></div>
        <div class="actions"><button type="submit" class="primary">创建端口</button><button type="button" data-cancel-port>取消</button></div>
      </form>`;
  }

  async function handleInterfaceSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-port-form', 'review-port', 'add-port-revision', 'create-connection'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-port-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        const created = await apiPost('/ports', values);
        $('new-port-form').innerHTML = '';
        state.selectedPort = created.id;
        await loadInterfaces();
        toast('端口已创建。');
      } else if (action === 'review-port') {
        await apiPost(`/port-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        await loadInterfaces();
        toast('端口核验已提交。');
      } else if (action === 'add-port-revision') {
        const values = Object.fromEntries(new FormData(form).entries());
        await apiPost(`/ports/${encodeURIComponent(form.dataset.port)}/revisions`, values);
        await loadInterfaces();
        toast('端口候选修订已创建。');
      } else if (action === 'create-connection') {
        const values = Object.fromEntries(new FormData(form).entries());
        if (!values.note) delete values.note;
        await apiPost('/connections', values);
        await loadInterfaces();
        toast('连接已建立。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleInterfaceClick(event) {
    const button = event.target.closest('[data-action="verify-connection"]');
    if (!button) return;
    try {
      await apiPost(`/connections/${encodeURIComponent(button.dataset.connection)}/verify`);
      await loadInterfaces();
      toast('连接已核验。');
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function loadModels() {
    const [contracts, edges, chains] = await Promise.all([
      api(`/model-contracts?project_id=${encodeURIComponent(state.project)}`),
      api(`/delivery-edges?project_id=${encodeURIComponent(state.project)}`),
      api(`/delivery-chains?project_id=${encodeURIComponent(state.project)}`)
    ]);
    state.contracts = contracts.items || [];
    state.deliveryEdges = edges.items || [];
    state.deliveryChains = chains.chains || [];
    $('contract-count').textContent = `${state.contracts.length} 个`;
    if (!state.contracts.some((item) => item.id === state.selectedContract)) {
      state.selectedContract = state.contracts[0]?.id || null;
    }
    $('contract-list').innerHTML = state.contracts.length
      ? state.contracts.map((item) => `
        <button type="button" class="item ${state.selectedContract === item.id ? 'selected' : ''}" data-contract="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.owner_object_name || item.owner_object_id)} · ${esc(item.status)}</small>
          ${item.requires_review ? '<span class="badge orange">BOM 换版 · 待复核</span>' : ''}
        </button>`).join('')
      : '<p class="empty">暂无模型合同。</p>';
    if (state.selectedContract) {
      await showContract(state.selectedContract);
    } else {
      $('contract-detail').innerHTML = '<p class="muted">选择合同查看输入输出、修订与交付边。</p>';
    }
  }

  function contractRevisionOptions() {
    return state.contracts
      .filter((contract) => contract.current_revision_id)
      .map((contract) => (
        `<option value="${esc(contract.current_revision_id)}">${esc(contract.owner_object_name || contract.owner_object_id)} · ${esc(contract.name)}</option>`
      )).join('');
  }

  async function showContract(id) {
    state.selectedContract = id;
    const seq = ++renderSeq.contract;
    document.querySelectorAll('[data-contract]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.contract === id);
    });
    try {
      const detail = await api(`/model-contracts/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.contract) return;
      const contract = detail.contract;
      const revisions = detail.revisions || [];
      const candidate = revisions.find((item) => item.status === 'candidate');
      const current = revisions.find((item) => item.status === 'current');
      const shown = current || candidate;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(contract.name)}</strong><span class="badge blue">${esc(contract.status)}</span></div>`);
      parts.push(`<div class="row"><span>归属对象</span><span>${esc(contract.owner_object_id)}</span></div>`);
      parts.push(device.link(contract.owner_object_id));
      parts.push(`<div class="row"><span>当前修订</span><code>${esc(contract.current_revision_id || '无')}</code></div>`);
      parts.push(`<div class="row"><span>候选修订</span><code>${esc(contract.candidate_revision_id || '无')}</code></div>`);
      if (shown) {
        parts.push(`<div class="row"><span>标定状态</span><span class="badge ${shown.calibration_status === 'calibrated' ? 'green' : 'orange'}">${esc(shown.calibration_status)}</span></div>`);
        parts.push(`<h3>输入</h3><pre>${esc(JSON.stringify(shown.inputs || [], null, 2))}</pre>`);
        parts.push(`<h3>输出</h3><pre>${esc(JSON.stringify(shown.outputs || [], null, 2))}</pre>`);
      }
      parts.push(`<h3>修订历史 (${revisions.length})</h3>`);
      parts.push(revisions.length ? `<ul>${revisions.map((item) => `
        <li><code>${esc(item.id)}</code> · #${esc(item.revision_no)} · <span class="badge ${item.status === 'current' ? 'green' : 'orange'}">${esc(item.status)}</span> · ${esc(item.calibration_status)}</li>`).join('')}</ul>` : '<p class="muted">暂无修订。</p>');

      if (candidate) {
        parts.push(`
          <form class="form" data-action="review-contract" data-contract="${esc(id)}" data-revision="${esc(candidate.id)}">
            <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
            <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
            <div class="actions"><button type="submit" class="primary">提交核验</button></div>
          </form>`);
      }

      const edges = state.deliveryEdges.filter(
        (item) => item.from?.contract_id === id || item.to?.contract_id === id
      );
      parts.push(`<h3>交付边 (${edges.length})</h3>`);
      parts.push(edges.length ? `<ul>${edges.map((item) => `
        <li>
          <code>${esc(item.from?.contract_name || '—')}</code> →
          <code>${esc(item.to?.contract_name || '—')}</code>
          <span class="badge ${item.status === 'verified' ? 'green' : item.status === 'stale' ? 'red' : 'orange'}">${esc(item.status)}</span>
          <div class="muted">${esc(item.from?.object_name || '')} → ${esc(item.to?.object_name || '')} · ${esc(item.from?.revision_id || '')} → ${esc(item.to?.revision_id || '')}</div>
          ${item.status === 'recorded' || item.status === 'stale' ? `<div class="actions"><button type="button" data-action="verify-delivery-edge" data-edge="${esc(item.id)}">核验交付边</button></div>` : ''}
        </li>`).join('')}</ul>` : '<p class="muted">暂无交付边。</p>');

      if (state.deliveryChains.length) {
        parts.push(`<h3>交付链 (${state.deliveryChains.length})</h3>`);
        parts.push(`<ul>${state.deliveryChains.map((chain) => `
          <li>${chain.map((node) => `${esc(node.object_name || '')} · ${esc(node.contract_name || node.contract_id)}`).join(' → ')}</li>`).join('')}</ul>`);
      }

      parts.push(`
        <h3>新建交付边</h3>
        <form class="form" data-action="create-delivery-edge">
          <div class="field"><label>源合同修订</label><select name="from_contract_revision_id">${contractRevisionOptions()}</select></div>
          <div class="field"><label>目标合同修订</label><select name="to_contract_revision_id">${contractRevisionOptions()}</select></div>
          <div class="field"><label>条件 JSON</label><textarea name="condition">{}</textarea></div>
          <div class="actions"><button type="submit" class="primary">建立交付边</button></div>
        </form>`);
      $('contract-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.contract) return;
      $('contract-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewContractForm() {
    await ensureObjects();
    $('new-contract-form').innerHTML = `
      <form class="form" id="create-contract-form">
        <div class="field"><label>名称 *</label><input name="name" required maxlength="200"></div>
        <div class="field"><label>归属对象</label><select name="owner_object_id">${objectOptions()}</select></div>
        <div class="field"><label>输入 JSON</label><textarea name="inputs">[{"name": "EJ_eff"}, {"name": "EC"}]</textarea></div>
        <div class="field"><label>输出 JSON</label><textarea name="outputs">[{"name": "f01"}]</textarea></div>
        <div class="field"><label>条件 JSON</label><textarea name="conditions">{}</textarea></div>
        <div class="field"><label>求解方法</label><input name="solver_method" maxlength="120"></div>
        <div class="field"><label>标定状态</label><select name="calibration_status">
          <option value="uncalibrated">未标定</option><option value="partial">部分标定</option><option value="calibrated">已标定</option>
        </select></div>
        <div class="actions"><button type="submit" class="primary">创建合同</button><button type="button" data-cancel-contract>取消</button></div>
      </form>`;
  }

  async function handleModelSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-contract-form', 'review-contract', 'create-delivery-edge'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-contract-form') {
        let inputs, outputs, conditions;
        try {
          inputs = JSON.parse(form.elements.inputs.value || '[]');
          outputs = JSON.parse(form.elements.outputs.value || '[]');
          conditions = JSON.parse(form.elements.conditions.value || '{}');
        } catch {
          throw new Error('输入、输出与条件必须是合法 JSON');
        }
        const payload = {
          owner_object_id: form.elements.owner_object_id.value,
          name: form.elements.name.value,
          inputs,
          outputs,
          conditions,
          calibration_status: form.elements.calibration_status.value
        };
        if (form.elements.solver_method.value.trim()) {
          payload.solver_method = form.elements.solver_method.value.trim();
        }
        const created = await apiPost('/model-contracts', payload);
        $('new-contract-form').innerHTML = '';
        state.selectedContract = created.id;
        await loadModels();
        toast('模型合同已创建。');
      } else if (action === 'review-contract') {
        await apiPost(`/model-contract-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        await loadModels();
        toast('模型合同核验已提交。');
      } else if (action === 'create-delivery-edge') {
        let condition;
        try {
          condition = JSON.parse(form.elements.condition.value || '{}');
        } catch {
          throw new Error('条件必须是合法 JSON');
        }
        await apiPost('/delivery-edges', {
          from_contract_revision_id: form.elements.from_contract_revision_id.value,
          to_contract_revision_id: form.elements.to_contract_revision_id.value,
          condition
        });
        await loadModels();
        toast('交付边已建立。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleModelClick(event) {
    const button = event.target.closest('[data-action="verify-delivery-edge"]');
    if (!button) return;
    try {
      await apiPost(`/delivery-edges/${encodeURIComponent(button.dataset.edge)}/verify`);
      await loadModels();
      toast('交付边已核验。');
    } catch (error) {
      toast(error.message, true);
    }
  }

  function isPreviewableDrawing(item) {
    const filename = (item.preview_filename || '').toLowerCase();
    return item.artifact_available !== false && Boolean(item.preview_revision_id) && (
      item.dwg_preview ||
      filename.endsWith('.dxf') || filename.endsWith('.pdf')
      || filename.endsWith('.png') || filename.endsWith('.jpg')
      || filename.endsWith('.jpeg')
    );
  }

  async function loadDrawings() {
    const seq = ++renderSeq.drawings;
    ++renderSeq.drawing;
    $('drawing-detail').innerHTML = '<p class="muted">正在读取图纸…</p>';
    const [data] = await Promise.all([
      api(`/drawings?project_id=${encodeURIComponent(state.project)}`),
      sheets.load()
    ]);
    if (seq !== renderSeq.drawings || state.view !== 'drawings') return;
    state.drawings = data.items || [];
    if (sheets.routedPage() && sheets.bookId()) state.selectedDrawing = sheets.bookId();
    if (!state.drawings.some(item => item.id === state.selectedDrawing)) state.selectedDrawing = null;
    $('drawing-count').textContent = `${state.drawings.length} 张`;
    $('drawing-list').innerHTML = state.drawings.length
      ? state.drawings.map((item) => `
        <button type="button" class="item ${state.selectedDrawing === item.id ? 'selected' : ''}" data-drawing="${esc(item.id)}">
          <strong>${esc(item.number)} · ${esc(item.title)}</strong>
          <small>${esc(kindName(item.kind))} · ${item.evidence_kind === 'generated' ? 'CAD 辅助绘制 · ' : ''}<span class="badge">${demoEvidence(item) ? '演示占位' : item.status === 'submitted' ? '待核验' : esc(item.status)}</span></small>
        </button>`).join('')
      : '<p class="empty">暂无图纸。</p>';

    const gallery = $('drawing-gallery');
    if (!gallery) return;
    const galleryItems = state.drawings.slice().sort((a, b) => {
      const left = isPreviewableDrawing(a) ? 0 : 1;
      const right = isPreviewableDrawing(b) ? 0 : 1;
      return left - right || a.number.localeCompare(b.number);
    });
    gallery.innerHTML = galleryItems.map((item) => {
      const filename = (item.preview_filename || '').toLowerCase();
      const revision = item.preview_revision_id;
      const thumb = isPreviewableDrawing(item)
        ? `<img src="/v1/drawings/${encodeURIComponent(item.id)}/revisions/${encodeURIComponent(revision)}/preview" alt="${esc(item.title)} 预览" loading="lazy">`
        : `<span class="ext">${esc((filename.split('.').pop() || 'FILE').toUpperCase())}</span>`;
      return `<button type="button" class="drawing-card ${state.selectedDrawing === item.id ? 'selected' : ''}" data-drawing="${esc(item.id)}">
        <div class="thumb">${thumb}</div>
        <strong>${esc(item.title)}</strong>
        <small>${esc(item.number)} · ${esc(item.kind)}</small>
      </button>`;
    }).join('');

    if (!state.selectedDrawing) {
      const preferred = galleryItems.find(isPreviewableDrawing)
        || state.drawings[0];
      state.selectedDrawing = preferred?.id || null;
    }
    if (state.selectedDrawing) {
      await showDrawing(state.selectedDrawing);
    } else {
      $('drawing-detail').innerHTML = '<p class="empty">暂无图纸。</p>';
    }
  }

  async function showNewDrawingForm(objectId, recipeId) {
    try {
      const project = state.project, token = state.token;
      const objects = (await ensureObjects()).filter(o => o.lifecycle_status !== 'deprecated');
      if (state.view !== 'drawings' || state.project !== project || state.token !== token || $('drawing-studio').open) return;
      const objectOptions = objects.map((item) => (
        `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.id)}</option>`
      )).join('');
      const kindOptions = KINDS.map(([code, label]) => (
        `<option value="${esc(code)}">${esc(label)}</option>`
      )).join('');
      $('new-drawing-form').innerHTML = `
        <p>先登记图纸，再在详情中上传源文件并填写来源修订号。</p>
        <p id="dd-manual-error" role="alert" hidden></p>
        <form class="form" id="create-drawing-form">
          <div class="field"><label>图纸名称 *</label><input name="title" required maxlength="200" placeholder="例如：XY 输入链连接图"></div>
          <div class="field"><label>图号</label><input name="number" maxlength="80" placeholder="留空自动生成"></div>
          <div class="field"><label>图纸类型 *</label><select name="kind">${kindOptions}</select></div>
          <div class="field"><label>所属对象 *</label><select name="object_id">${objectOptions || '<option value="">先建立工程对象</option>'}</select></div>
          <div class="actions"><button type="submit" class="primary">创建图纸</button><button type="button" data-cancel-drawing>取消</button></div>
        </form>`;
      const selected = objectId || state.selectedObject || 'OBJ-Q1';
      if (objects.some(o => o.id === selected)) $('create-drawing-form').elements.object_id.value = selected;
      else if (objectId) return toast('该对象已不可用，请刷新后再试。',true);
      await drafts.open(recipeId);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function reviewForm(drawing, candidate) {
    return `
      <form class="form" data-action="review" data-drawing="${esc(drawing.id)}" data-revision="${esc(candidate.id)}">
        <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
        <div class="checks">
          <label><input type="checkbox" name="source" checked> 来源与修订已核对</label>
          <label><input type="checkbox" name="units" checked> 单位与比例已核对</label>
          <label><input type="checkbox" name="geometry" checked> 图元、尺寸与图层已核对</label>
          <label><input type="checkbox" name="interfaces" checked> 端口与关联接口已核对</label>
        </div>
        <div class="field"><label>核验说明</label><input name="note" maxlength="2000"></div>
        <div class="actions"><button type="submit" class="primary">提交核验</button></div>
      </form>`;
  }

  function renderWorkflow(detail, release) {
    const drawing = detail.drawing;
    const revisions = detail.revisions || [];
    const current = revisions.find((item) => item.id === drawing.current_revision_id);
    const candidate = revisions.find((item) => item.id === drawing.candidate_revision_id);
    const activeChange = (detail.changes || []).find((item) => (
      ['awaiting_delivery', 'candidate_review'].includes(item.status)
    ));
    const parts = ['<div class="workflow"><h3>操作</h3>'];
    parts.push('<div class="notice">核验、发布动作在启用认证时需要 reviewer token。</div>');

    if (!current && !candidate && !activeChange) {
      parts.push(`
        <form class="form" data-action="upload-initial" data-drawing="${esc(drawing.id)}">
          <div class="field"><label>来源修订号 *</label><input name="source_revision" required maxlength="120" placeholder="例如 Rev A"></div>
          <div class="field"><label>原生文件 *</label><input name="file" type="file" required></div>
          <div class="field"><label>说明</label><textarea name="notes" maxlength="2000"></textarea></div>
          <div class="actions"><button type="submit" class="primary">上传初始源文件</button></div>
        </form>`);
    }

    if (candidate) {
      parts.push(reviewForm(drawing, candidate));
    }

    if (activeChange && activeChange.status === 'awaiting_delivery') {
      parts.push(`
        <form class="form" data-action="upload-delivery" data-drawing="${esc(drawing.id)}" data-change="${esc(activeChange.id)}">
          <div class="field"><label>回传来源修订号 *</label><input name="source_revision" required maxlength="120" placeholder="例如 Rev B"></div>
          <div class="field"><label>原生文件 *</label><input name="file" type="file" required></div>
          <div class="field"><label>说明</label><textarea name="notes" maxlength="2000"></textarea></div>
          <div class="actions"><button type="submit" class="primary">上传变更回传文件</button></div>
        </form>`);
    }

    if (current && !candidate && !activeChange) {
      parts.push(`
        <form class="form" data-action="create-change" data-drawing="${esc(drawing.id)}">
          <div class="field"><label>更改范围</label><select name="scope"><option value="timing">时序</option><option value="geometry">几何/版图</option><option value="parameter">参数</option><option value="annotation">标注</option><option value="titleblock">图签/版式</option><option value="other">其他</option></select></div>
          <div class="field"><label>原因与预期影响 *</label><textarea name="reason" required maxlength="4000"></textarea></div>
          <div class="actions"><button type="submit">创建变更单</button></div>
        </form>`);
      parts.push('<h3>发布</h3>');
      if (release) {
        const tone = release.status === 'published' ? 'green' : 'orange';
        parts.push(`<div class="row"><span>发布记录</span><span><code>${esc(release.id)}</code> <span class="badge ${tone}">${esc(release.status)}</span></span></div>`);
        if (release.status === 'published') {
          parts.push('<div class="notice">该修订已发布。</div>');
          parts.push(`
            <form class="form" data-action="withdraw-release" data-drawing="${esc(drawing.id)}" data-release="${esc(release.id)}">
              <div class="field"><label>撤回归因 *</label><input name="note" required maxlength="2000"></div>
              <div class="actions"><button type="submit">撤回发布</button></div>
            </form>`);
        } else if (release.status === 'withdrawn') {
          parts.push('<div class="notice">该发布已撤回；如需重新发布，请创建新的发布记录。</div>');
          parts.push(`<button type="button" class="primary" data-action="prepare-release" data-drawing="${esc(drawing.id)}" data-revision="${esc(current.id)}">创建新的发布记录</button>`);
        } else {
          parts.push(`
            <form class="form" data-action="upload-pdf" data-drawing="${esc(drawing.id)}" data-release="${esc(release.id)}">
              <div class="field"><label>外部 CAD 生成的 PDF *</label><input name="file" type="file" required></div>
              <div class="actions"><button type="submit">上传 PDF</button></div>
            </form>
            <button type="button" class="primary" data-action="publish-release" data-drawing="${esc(drawing.id)}" data-release="${esc(release.id)}">发布图纸</button>`);
        }
      } else {
        parts.push(`
          <div class="muted">当前修订：${esc(current.id)}</div>
          <button type="button" class="primary" data-action="prepare-release" data-drawing="${esc(drawing.id)}" data-revision="${esc(current.id)}">创建并冻结基线，生成发布记录</button>`);
      }
    }

    parts.push('</div>');
    return parts.join('');
  }

  async function reloadDrawing(id) {
    state.selectedDrawing = id;
    await loadDrawings();
  }

  async function handleDrawingSubmit(event) {
    const form = event.target;
    const action = form.dataset.action;
    if (!action) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    const drawingId = form.dataset.drawing;
    try {
      if (action === 'upload-initial' || action === 'upload-delivery') {
        const data = new FormData(form);
        const path = action === 'upload-initial'
          ? `/drawings/${encodeURIComponent(drawingId)}/revisions`
          : `/drawing-changes/${encodeURIComponent(form.dataset.change)}/deliveries`;
        await apiUpload(path, data);
        toast(action === 'upload-initial' ? '初始源文件已上传，等待核验。' : '变更回传已上传，等待核验。');
      } else if (action === 'review') {
        const checks = {};
        ['source', 'units', 'geometry', 'interfaces'].forEach((key) => {
          checks[key] = form.querySelector(`[name="${key}"]`).checked;
        });
        await apiPost(`/drawing-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          checks,
          note: form.elements.note?.value || ''
        });
        toast('核验已提交。');
      } else if (action === 'create-change') {
        await apiPost('/drawing-changes', {
          project_id: state.project,
          drawing_id: drawingId,
          scope: form.elements.scope.value,
          reason: form.elements.reason.value
        });
        toast('变更单已创建。');
      } else if (action === 'upload-pdf') {
        await apiUpload(
          `/drawing-releases/${encodeURIComponent(form.dataset.release)}/pdf`,
          new FormData(form)
        );
        toast('PDF 已上传。');
      } else if (action === 'withdraw-release') {
        await apiPost(
          `/drawing-releases/${encodeURIComponent(form.dataset.release)}/withdraw`,
          { note: form.elements.note.value }
        );
        toast('发布已撤回。');
      }
      await reloadDrawing(drawingId);
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleDrawingClick(event) {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    if (button.dataset.action === 'inspect-drawing') {
      const seq = renderSeq.drawing;
      try {
        const data = await api(
          `/drawings/${encodeURIComponent(button.dataset.drawing)}/revisions/${encodeURIComponent(button.dataset.revision)}/inspection`
        );
        if (seq !== renderSeq.drawing || state.view !== 'drawings') return;
        const inspection = data.inspection || {};
        const unsupported = inspection.status === 'unsupported'
          || inspection.format === 'dwg'
          || inspection.format === 'unknown';
        const body = inspection.format === 'dwg' && inspection.status === 'text_extracted'
          ? sheets.dwgInspection(inspection) : unsupported
          ? `<p class="muted">${esc(inspection.reason || '该格式需要授权 CAD 工具解析。')}</p>`
          : `<pre>${esc(JSON.stringify(inspection, null, 2))}</pre>`;
        $('drawing-inspection').innerHTML = `<h3>文件解析 · ${esc(data.filename || '')}</h3>${body}`;
        $('drawing-inspection').scrollIntoView({ block: 'nearest' });
      } catch (error) {
        toast(error.message, true);
      }
      return;
    }
    if (!['prepare-release', 'publish-release'].includes(button.dataset.action)) return;
    button.disabled = true;
    const drawingId = button.dataset.drawing;
    try {
      if (button.dataset.action === 'prepare-release') {
        const revisionId = button.dataset.revision;
        const configuration = await activeDesign(state.project);
        if (!configuration) throw new Error('请先在需求与 BOM 页选择活动设计配置。');
        const baseline = await apiPost('/input-baselines', {
          project_id: state.project,
          configuration_id: configuration.id,
          state: 'design',
          items: [{
            entity_type: 'drawing',
            entity_id: drawingId,
            revision_id: revisionId
          }]
        });
        await apiPost(`/input-baselines/${encodeURIComponent(baseline.id)}/freeze`, {});
        const release = await apiPost('/drawing-releases', {
          drawing_id: drawingId,
          source_revision_id: revisionId,
          input_baseline_id: baseline.id
        });
        state.releaseIds[drawingId] = release.id;
        toast('基线已冻结，发布记录已创建。');
      } else {
        await apiPost(`/drawing-releases/${encodeURIComponent(button.dataset.release)}/publish`, {});
        toast('图纸已发布。');
      }
      await reloadDrawing(drawingId);
    } catch (error) {
      button.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleNewDrawing(event) {
    event.preventDefault();
    const form = event.target;
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const values = Object.fromEntries(new FormData(form).entries());
      if (!values.number) delete values.number;
      const created = await apiPost('/drawings', {
        ...values,
        project_id: state.project
      });
      if (!form.isConnected) return;
      drafts.reset();
      state.selectedDrawing = created.id;
      sheets.clearRoute();
      await loadDrawings();
      $('drawing-detail').scrollIntoView({block:'start'});
      toast('图纸已创建。');
    } catch (error) {
      if (submit) submit.disabled = false;
      if (form.isConnected) {
        $('dd-manual-error').hidden = false;
        $('dd-manual-error').textContent = error.message;
      } else toast(error.message,true);
    }
  }

  function renderDrawingPreview(drawingId, revision) {
    if (!revision) {
      return '<div class="preview-empty">暂无可预览的修订。</div>';
    }
    const filename = revision.filename || '';
    const lower = filename.toLowerCase();
    const url = `/v1/drawings/${encodeURIComponent(drawingId)}/revisions/${encodeURIComponent(revision.id)}/preview`;
    if (revision.artifact_available === false) {
      return '<p class="preview-empty">未找到此修订的原件。</p>';
    }
    if (lower.endsWith('.dxf') || revision.dwg_preview) {
      const kind = revision.dwg_preview ? 'DWG 解析预览 · 原图几何待核' : 'DXF 服务端渲染';
      return `<figure class="drawing-preview">
        <a href="${url}" target="_blank" rel="noopener"><img src="${url}" alt="${esc(filename)} 预览" title="点击放大预览"></a>
        <figcaption>${esc(filename)} · ${esc(revision.id)} · ${kind} · <a href="${url}" target="_blank" rel="noopener">放大预览</a></figcaption>
      </figure>`;
    }
    if (lower.endsWith('.pdf')) {
      return '<div id="sheet-reader"></div>';
    }
    if (lower.endsWith('.png') || lower.endsWith('.jpg') || lower.endsWith('.jpeg')) {
      return `<figure class="drawing-preview">
        <img src="${url}" alt="${esc(filename)} 预览">
        <figcaption>${esc(filename)} · ${esc(revision.id)}</figcaption>
      </figure>`;
    }
    const hint = lower.endsWith('.dwg')
      ? '此修订暂无几何预览。点击下方「解析文件」查看可提取的图中文字，几何与尺寸须在 CAD 中核对。'
      : '请下载原件后使用 Visio 或相应专业工具打开。';
    return `<div class="preview-empty">
      <strong>${esc(filename || '无文件')}</strong>
      <p>${esc(hint)}</p>
    </div>`;
  }

  async function showDrawing(id) {
    const seq = ++renderSeq.drawing;
    $('drawing-detail').innerHTML = '<p class="muted">正在读取修订…</p>';
    if (id !== sheets.bookId()) {
      sheets.clearRoute();
      document.querySelectorAll('#sheet-index [aria-current]').forEach(a => a.removeAttribute('aria-current'));
    }
    state.selectedDrawing = id;
    document.querySelectorAll('[data-drawing]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.drawing === id);
    });
    try {
      const [detail, releaseData] = await Promise.all([
        api(`/drawings/${encodeURIComponent(id)}`),
        api(`/drawing-releases?project_id=${encodeURIComponent(state.project)}&drawing_id=${encodeURIComponent(id)}`).catch(() => ({ items: [] }))
      ]);
      if (seq !== renderSeq.drawing || state.view !== 'drawings') return;
      const releases = releaseData.items || [];
      const drawing = detail.drawing;
      const release = releases.find((item) => (
        item.source_revision_id === drawing.current_revision_id
        && ['draft', 'signed', 'published'].includes(item.status)
      )) || releases.find((item) => (
        item.source_revision_id === drawing.current_revision_id
        && item.status === 'withdrawn'
      )) || null;
      if (release) state.releaseIds[id] = release.id;
      else delete state.releaseIds[id];
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(drawing.number)} · ${esc(drawing.title)}</strong><span class="badge blue">${esc(drawing.status)}</span></div>`);
      parts.push(`<div class="row"><span>类型 / 对象</span><span>${esc(drawing.kind)} · ${esc(drawing.object_id)}</span></div>`);
      parts.push(`<div class="row"><span>当前修订</span><code>${esc(drawing.current_revision_id || '无')}</code></div>`);
      parts.push(`<div class="row"><span>候选修订</span><code>${esc(drawing.candidate_revision_id || '无')}</code></div>`);
      const previewRevision = (detail.revisions || []).find(
        (item) => item.id === drawing.current_revision_id
      ) || (detail.revisions || []).find(
        (item) => item.id === drawing.candidate_revision_id
      ) || (detail.revisions || []).slice(-1)[0];
      const editable = (detail.revisions || []).filter(r => r.artifact_available &&
        [drawing.current_revision_id, drawing.candidate_revision_id].includes(r.id) &&
        /\.(pdf|dwg|dxf|png|jpe?g)$/i.test(r.filename));
      if (editable.length) parts.push(`<div class="de-link">${editable.map(r =>
        `<button type="button" data-edit-source="${esc(r.id)}" ${r.id===previewRevision?.id?'data-edit-visible':''}>${editable.length===1?'识别本图':r.id===drawing.current_revision_id?'识别当前版':'识别候选版'} · 修改与仿真</button>`).join('')}
        <small>在副本上试改，保留源修订</small></div>`);
      const origin = drawing.tool_route === 'qubitatlas_cad' && detail.revisions.find(
        r => ['QA-CAD-EDIT/1','QA-CAD-DRAFT/1'].includes(r.source_revision));
      if (origin) parts.push('<div id="de-history"></div>');
      const assisted = drawing.tool_route === 'qubitatlas_cad' &&
        detail.revisions.find(r => r.source_revision === 'QA-CAD-DRAFT/1');
      if (assisted) {
        parts.push(`<div class="dd-origin"><strong>CAD 辅助绘制 · 初稿记录</strong>
          <button type="button" data-draft-reuse="${esc(assisted.id)}">沿用初稿参数另绘</button>
          <div id="dd-details"></div></div>`);
      }
      parts.push(sheets.forDrawing(id, previewRevision));
      parts.push(renderDrawingPreview(id, previewRevision));
      parts.push(`<h3>修订 (${(detail.revisions || []).length})</h3>`);
      parts.push((detail.revisions || []).length
        ? `<ul>${detail.revisions.map((item) => {
          const sha = item.artifact_sha || '';
          const available = item.artifact_available !== false && !!sha;
          const download = available ? sheets.downloadLink(item) : '';
          const action = available
            ? `<div class="actions"><button type="button" data-action="inspect-drawing" data-drawing="${esc(id)}" data-revision="${esc(item.id)}">解析文件</button></div>`
            : '<div class="muted">此修订没有可用的源文件。</div>';
          return `<li>
            #${esc(item.revision_no)} <code>${esc(item.id)}</code> · ${esc(item.source_revision)} ·
            <span class="badge ${item.status === 'verified' ? 'green' : 'orange'}">${esc(item.status)}</span>
            <div class="muted">${esc(item.filename || '无文件')} · SHA ${esc(sha.slice(0, 12) || '—')}…${download}</div>
            ${action}
          </li>`;
        }).join('')}</ul>`
        : '<p class="muted">无</p>');
      parts.push('<div id="drawing-inspection"></div>');
      parts.push(`<h3>变更 (${(detail.changes || []).length})</h3>`);
      parts.push((detail.changes || []).length
        ? `<ul>${detail.changes.map((item) => `<li><code>${esc(item.id)}</code> · ${esc(item.scope)} · ${esc(item.status)}</li>`).join('')}</ul>`
        : '<p class="muted">无</p>');
      parts.push(renderWorkflow(detail, release));
      $('drawing-detail').innerHTML = parts.join('');
      if (origin) edits.historyPanel(origin.id, $('de-history'));
      if (assisted) drafts.describe(assisted.id, $('dd-details'));
      if ($('sheet-reader')) sheets.mountReader(id, previewRevision);
    } catch (error) {
      if (seq !== renderSeq.drawing || state.view !== 'drawings') return;
      $('drawing-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function loadRecipes() {
    const data = await api(`/test-recipes?project_id=${encodeURIComponent(state.project)}`);
    state.recipes = data.items || [];
    $('recipe-count').textContent = `${state.recipes.length} 个`;
    if (!state.recipes.some((item) => item.id === state.selectedRecipe)) {
      state.selectedRecipe = state.recipes[0]?.id || null;
    }
    $('recipe-list').innerHTML = state.recipes.length
      ? state.recipes.map((item) => `
        <button type="button" class="item ${state.selectedRecipe === item.id ? 'selected' : ''}" data-recipe="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.kind)} · ${esc(item.object_id)} · ${esc(item.status)}</small>
        </button>`).join('')
      : '<p class="empty">暂无试验配方。</p>';
    if (state.selectedRecipe) {
      await showRecipe(state.selectedRecipe);
    } else {
      $('recipe-detail').innerHTML = '<p class="muted">选择配方查看步骤、图纸依据与修订。</p>';
    }
  }

  async function showRecipe(id) {
    state.selectedRecipe = id;
    const seq = ++renderSeq.recipe;
    document.querySelectorAll('[data-recipe]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.recipe === id);
    });
    try {
      const [detail] = await Promise.all([api(`/test-recipes/${encodeURIComponent(id)}`), sheets.load()]);
      if (seq !== renderSeq.recipe) return;
      const recipe = detail.recipe;
      const revisions = detail.revisions || [];
      const candidate = revisions.find((item) => item.status === 'candidate');
      const current = revisions.find((item) => item.status === 'current');
      const shown = current || candidate;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(recipe.name)}</strong><span class="badge blue">${esc(recipe.kind)}</span></div>`);
      parts.push(`<div class="row"><span>对象</span><span>${esc(recipe.object_id)}</span></div>`);
      parts.push(`<div class="row"><span>当前修订</span><code>${esc(recipe.current_revision_id || '无')}</code></div>`);
      parts.push(`<div class="row"><span>候选修订</span><code>${esc(recipe.candidate_revision_id || '无')}</code></div>`);
      if (shown?.drawing_revision_id) {
        parts.push(`<div class="row"><span>图纸依据</span><code>${esc(shown.drawing_revision_id)}</code></div>`);
      }
      parts.push(sheets.forRecipe(id));
      parts.push(`<h3>步骤内容</h3><pre>${esc(JSON.stringify(shown?.content || {}, null, 2))}</pre>`);
      parts.push(`<h3>修订历史 (${revisions.length})</h3>`);
      parts.push(revisions.length ? `<ul>${revisions.map((item) => `
        <li><code>${esc(item.id)}</code> · #${esc(item.revision_no)} · <span class="badge ${item.status === 'current' ? 'green' : 'orange'}">${esc(item.status)}</span>${item.drawing_revision_id ? ` · 图纸 ${esc(item.drawing_revision_id)}` : ''}</li>`).join('')}</ul>` : '<p class="muted">暂无修订。</p>');

      if (candidate) {
        parts.push(`
          <form class="form" data-action="review-recipe-revision" data-recipe="${esc(id)}" data-revision="${esc(candidate.id)}">
            <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
            <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
            <div class="actions"><button type="submit" class="primary">提交核验</button></div>
          </form>`);
      }

      parts.push(`
        <form class="form" data-action="add-recipe-revision" data-recipe="${esc(id)}">
          <div class="field"><label>内容 JSON</label><textarea name="content">${esc(JSON.stringify(shown?.content || {}, null, 2))}</textarea></div>
          <div class="field"><label>图纸修订 ID</label><input name="drawing_revision_id" maxlength="80" value="${esc(shown?.drawing_revision_id || '')}"></div>
          <div class="actions"><button type="submit">新增候选修订</button></div>
        </form>`);
      $('recipe-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.recipe) return;
      $('recipe-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewRecipeForm() {
    await ensureObjects();
    $('new-recipe-form').innerHTML = `
      <form class="form" id="create-recipe-form">
        <div class="field"><label>名称 *</label><input name="name" required maxlength="200"></div>
        <div class="field"><label>类型 *</label><input name="kind" required maxlength="60" placeholder="rabi / t1"></div>
        <div class="field"><label>对象</label><select name="object_id">${objectOptions()}</select></div>
        <div class="field"><label>内容 JSON</label><textarea name="content" placeholder='{"steps":[{"name":"drive","duration_ns":200}]}'></textarea></div>
        <div class="field"><label>图纸修订 ID</label><input name="drawing_revision_id" maxlength="80"></div>
        <div class="actions"><button type="submit" class="primary">创建配方</button><button type="button" data-cancel-recipe>取消</button></div>
      </form>`;
  }

  async function handleRecipeSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-recipe-form', 'review-recipe-revision', 'add-recipe-revision'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-recipe-form') {
        let content;
        try {
          content = JSON.parse(form.elements.content.value || '{}');
        } catch {
          throw new Error('配方内容必须是合法 JSON');
        }
        const payload = {
          project_id: state.project,
          object_id: form.elements.object_id.value,
          name: form.elements.name.value,
          kind: form.elements.kind.value,
          content
        };
        const drawingRevision = form.elements.drawing_revision_id.value.trim();
        if (drawingRevision) payload.drawing_revision_id = drawingRevision;
        const created = await apiPost('/test-recipes', payload);
        $('new-recipe-form').innerHTML = '';
        state.selectedRecipe = created.id;
        await loadRecipes();
        toast('试验配方已创建。');
      } else if (action === 'review-recipe-revision') {
        await apiPost(`/test-recipe-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        await loadRecipes();
        toast('配方修订核验已提交。');
      } else {
        let content;
        try {
          content = JSON.parse(form.elements.content.value || '{}');
        } catch {
          throw new Error('配方内容必须是合法 JSON');
        }
        const payload = { content };
        const drawingRevision = form.elements.drawing_revision_id.value.trim();
        if (drawingRevision) payload.drawing_revision_id = drawingRevision;
        await apiPost(`/test-recipes/${encodeURIComponent(form.dataset.recipe)}/revisions`, payload);
        await loadRecipes();
        toast('配方候选修订已创建。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  const DELIVERY_CHECK_LABEL = {
    source: '来源与文件', units: '单位', layers: '层表',
    topcell: 'TOPCELL', ports: '端口', diff: '差异说明'
  };

  async function loadDeliveries() {
    const data = await api(`/design-deliveries?project_id=${encodeURIComponent(state.project)}`);
    state.deliveries = data.items || [];
    $('delivery-count').textContent = `${state.deliveries.length} 项`;
    if (!state.deliveries.some((item) => item.id === state.selectedDelivery)) {
      state.selectedDelivery = state.deliveries[0]?.id || null;
    }
    $('delivery-list').innerHTML = state.deliveries.length
      ? state.deliveries.map((item) => `
        <button type="button" class="item ${state.selectedDelivery === item.id ? 'selected' : ''}" data-delivery="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.object_id)} · ${esc(item.status)} · ${esc(item.id)}</small>
        </button>`).join('')
      : '<p class="empty">暂无设计交付。</p>';
    if (state.selectedDelivery) {
      await showDelivery(state.selectedDelivery);
    } else {
      $('delivery-detail').innerHTML = '<p class="muted">选择交付查看修订、文件与核验。</p>';
    }
  }

  async function showDelivery(id) {
    state.selectedDelivery = id;
    const seq = ++renderSeq.delivery;
    document.querySelectorAll('[data-delivery]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.delivery === id);
    });
    try {
      const detail = await api(`/design-deliveries/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.delivery) return;
      const delivery = detail.delivery;
      const revisions = detail.revisions || [];
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(delivery.name)}</strong><span class="badge ${delivery.status === 'verified' ? 'green' : 'orange'}">${esc(delivery.status)}</span></div>`);
      parts.push(`<div class="row"><span>对象</span><code>${esc(delivery.object_id)}</code></div>`);
      parts.push(device.link(delivery.object_id));
      parts.push(`<div class="row"><span>当前版</span><code>${esc(delivery.current_revision_id || '无')}</code></div>`);
      parts.push(`<div class="row"><span>候选版</span><code>${esc(delivery.candidate_revision_id || '无')}</code></div>`);
      parts.push(`<h3>修订 (${revisions.length})</h3>`);
      parts.push(revisions.length ? `<ul>${revisions.map((revision) => `
        <li>
          <strong>${esc(revision.external_revision)}</strong> · <code>${esc(revision.id)}</code>
          <span class="badge ${revision.status === 'verified' ? 'green' : 'orange'}">${esc(revision.status)}</span>
          <div class="muted">${esc(revision.units || '单位未声明')} · ${esc(revision.topcell || 'TOPCELL 未声明')}</div>
          <div class="muted">${(revision.files || []).map((file) => (
            `<a href="/v1/artifacts/${encodeURIComponent(file.artifact_sha)}/download" target="_blank" rel="noopener">${esc(file.filename)}</a> (${esc(file.role)})`
          )).join('；') || '无文件'}</div>
          <div class="actions">
            <button type="button" data-action="inspect-delivery" data-revision="${esc(revision.id)}">解析文件</button>
            <button type="button" data-action="checks-delivery" data-revision="${esc(revision.id)}">核验记录</button>
            <button type="button" data-action="auto-check-delivery" data-revision="${esc(revision.id)}">自动核验</button>
            <button type="button" data-action="layer-check-delivery" data-revision="${esc(revision.id)}">层表比对</button>
            <button type="button" data-action="port-check-delivery" data-revision="${esc(revision.id)}">端口比对</button>
          </div>
        </li>`).join('')}</ul>` : '<p class="muted">暂无修订。</p>');

      const candidate = revisions.find((item) => item.id === delivery.candidate_revision_id);
      if (candidate) {
        parts.push(`<h3>核验候选 ${esc(candidate.external_revision)}</h3>`);
        parts.push(`<form class="form" data-action="validate-delivery" data-revision="${esc(candidate.id)}">
          ${['source', 'units', 'layers', 'topcell', 'ports', 'diff'].map((key) => `
            <div class="field"><label>${esc(DELIVERY_CHECK_LABEL[key])}</label><select name="${key}">
              <option value="pass">通过</option><option value="fail">不通过</option><option value="na">不适用</option>
            </select></div>`).join('')}
          <div class="field"><label>结论</label><select name="decision"><option value="accept">接收</option><option value="reject">退回</option></select></div>
          <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
          <div class="actions"><button type="submit" class="primary">提交核验</button></div>
        </form>`);
      }

      parts.push(`<h3>上传交付修订</h3>
        <form class="form" data-action="upload-delivery-revision" data-delivery="${esc(id)}">
          <div class="field"><label>外部修订号 *</label><input name="external_revision" required maxlength="120"></div>
          <div class="field"><label>单位</label><input name="units" maxlength="40" placeholder="mm / um"></div>
          <div class="field"><label>TOPCELL</label><input name="topcell" maxlength="120"></div>
          <div class="field"><label>层表 JSON</label><textarea name="layer_table">{}</textarea></div>
          <div class="field"><label>端口表 JSON</label><textarea name="port_list">{}</textarea></div>
          <div class="field"><label>差异说明</label><textarea name="diff_note" maxlength="2000"></textarea></div>
          <div class="field"><label>文件 *</label><input name="files" type="file" multiple required></div>
          <div class="actions"><button type="submit" class="primary">上传修订</button></div>
        </form>`);
      const latest = revisions[revisions.length - 1];
      if (latest) {
        parts.push(`<h3>DRC（GDS）</h3>
          <form class="form" data-action="drc-delivery" data-revision="${esc(latest.id)}">
            <div class="field"><label>规则 JSON</label><textarea name="rules">[{"type": "min_width", "value": 0.5, "layers": [[1, 0]]}]</textarea></div>
            <div class="actions"><button type="submit">运行 DRC</button></div>
          </form>`);
      }
      parts.push('<div id="inspection-result"></div>');
      $('delivery-detail').innerHTML = parts.join('');
      const candidateForm = document.querySelector(
        '#delivery-detail form[data-action="validate-delivery"]'
      );
      if (candidateForm) {
        candidateForm.elements.ports.value = 'na';
        candidateForm.elements.diff.value = 'na';
      }
      if (state.deliveryReport && state.deliveryReport.deliveryId === id) {
        renderDeliveryReport();
      }
    } catch (error) {
      if (seq !== renderSeq.delivery) return;
      $('delivery-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewDeliveryForm() {
    await ensureObjects();
    $('new-delivery-form').innerHTML = `
      <form class="form" id="create-delivery-form">
        <div class="field"><label>交付名称 *</label><input name="name" required maxlength="200"></div>
        <div class="field"><label>对象</label><select name="object_id">${objectOptions()}</select></div>
        <div class="field"><label>工具 ID</label><input name="tool_id" maxlength="80"></div>
        <div class="actions"><button type="submit" class="primary">创建交付</button><button type="button" data-cancel-delivery>取消</button></div>
      </form>`;
  }

  async function handleDeliverySubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-delivery-form', 'validate-delivery', 'upload-delivery-revision', 'drc-delivery'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-delivery-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        if (!values.tool_id) delete values.tool_id;
        const created = await apiPost('/design-deliveries', {
          ...values,
          project_id: state.project
        });
        $('new-delivery-form').innerHTML = '';
        state.selectedDelivery = created.id;
        await loadDeliveries();
        toast('设计交付已创建。');
      } else if (action === 'validate-delivery') {
        const checks = {};
        ['source', 'units', 'layers', 'topcell', 'ports', 'diff'].forEach((key) => {
          checks[key] = form.elements[key].value;
        });
        await apiPost(`/design-delivery-revisions/${encodeURIComponent(form.dataset.revision)}/validate`, {
          decision: form.elements.decision.value,
          checks,
          note: form.elements.note.value
        });
        await loadDeliveries();
        toast('交付核验已提交。');
      } else if (action === 'upload-delivery-revision') {
        await apiUpload(
          `/design-deliveries/${encodeURIComponent(form.dataset.delivery)}/revisions`,
          new FormData(form)
        );
        await loadDeliveries();
        toast('交付修订已上传，等待核验。');
      } else if (action === 'drc-delivery') {
        let rules;
        try {
          rules = JSON.parse(form.elements.rules.value || '[]');
        } catch {
          throw new Error('DRC 规则必须是合法 JSON 数组');
        }
        const result = await apiPost(
          `/design-delivery-revisions/${encodeURIComponent(form.dataset.revision)}/drc-check`,
          { rules }
        );
        state.deliveryReport = {
          deliveryId: state.selectedDelivery,
          title: 'DRC 结果',
          data: result
        };
        await loadDeliveries();
        renderDeliveryReport();
        toast(result.passed ? 'DRC 通过。' : 'DRC 未通过。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  const DELIVERY_ANALYSIS = {
    'inspect-delivery': { path: 'inspection', title: '文件解析', method: 'GET' },
    'auto-check-delivery': { path: 'auto-check', title: '自动核验建议', method: 'POST' },
    'layer-check-delivery': { path: 'layer-check', title: '层表比对', method: 'GET' },
    'port-check-delivery': { path: 'port-check', title: '端口比对', method: 'GET' },
    'checks-delivery': { path: 'checks', title: '核验记录', method: 'GET' }
  };

  function renderDeliveryReport() {
    const target = $('inspection-result');
    if (!target) return;
    const report = state.deliveryReport;
    if (!report || report.deliveryId !== state.selectedDelivery) {
      target.innerHTML = '';
      return;
    }
    target.innerHTML = `<h3>${esc(report.title)}</h3><pre>${esc(JSON.stringify(report.data, null, 2))}</pre>`;
  }

  async function handleDeliveryClick(event) {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const analysis = DELIVERY_ANALYSIS[button.dataset.action];
    if (!analysis) return;
    try {
      const path = `/design-delivery-revisions/${encodeURIComponent(button.dataset.revision)}/${analysis.path}`;
      const data = analysis.method === 'POST'
        ? await apiPost(path)
        : await api(path);
      state.deliveryReport = {
        deliveryId: state.selectedDelivery,
        title: analysis.title,
        data
      };
      renderDeliveryReport();
    } catch (error) {
      toast(error.message, true);
    }
  }

  const SIM_DEFAULTS = {
    transmon: { EJ_GHz: 15, EC_GHz: 0.25, ng: 0, ncut: 30, levels: 4 },
    rabi: { drive_MHz: 25, detuning_MHz: 0, duration_ns: 100, points: 201 }
  };

  async function loadSimulations() {
    const data = await api(`/simulation-runs?project_id=${encodeURIComponent(state.project)}`);
    state.simulations = data.items || [];
    $('simulation-count').textContent = `${state.simulations.length} 次`;
    if (!state.simulations.some((item) => item.id === state.selectedSimulation)) {
      state.selectedSimulation = state.simulations[0]?.id || null;
    }
    $('simulation-list').innerHTML = state.simulations.length
      ? state.simulations.map((item) => `
        <button type="button" class="item ${state.selectedSimulation === item.id ? 'selected' : ''}" data-simulation="${esc(item.id)}">
          <strong>${esc(item.object_id)} · ${esc(item.kind)}</strong>
          <small>${esc(item.solver)} · ${demoEvidence(item) ? '演示占位' : esc(item.status)} · ${esc(item.id)}</small>
        </button>`).join('')
      : '<p class="empty">暂无仿真运行。</p>';
    if (state.selectedSimulation) {
      await showSimulation(state.selectedSimulation);
    } else {
      $('simulation-detail').innerHTML = '<p class="muted">选择运行查看输入、结果与求解器版本。</p>';
    }
  }

  async function showSimulation(id) {
    state.selectedSimulation = id;
    const seq = ++renderSeq.simulation;
    document.querySelectorAll('[data-simulation]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.simulation === id);
    });
    try {
      const run = await api(`/simulation-runs/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.simulation) return;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(run.kind)}</strong><span class="badge ${run.status === 'completed' ? 'green' : 'orange'}">${esc(run.status)}</span></div>`);
        if (demoEvidence(run)) parts.push('<div class="notice">这是占位运行，不计入仿真证据或实测对照。</div>');
        parts.push(`<div class="row"><span>对象</span><code>${esc(run.object_id)}</code></div>`);
      parts.push(device.link(run.object_id));
      if (run.kind === 'device_chain') parts.push(device.runLinks(run));
      parts.push(`<div class="row"><span>求解器</span><span>${esc(run.solver)} ${esc(run.solver_version)}</span></div>`);
      parts.push(`<div class="row"><span>标定状态</span><span class="badge ${run.calibration_status === 'calibrated' ? 'green' : 'orange'}">${esc(run.calibration_status)}</span></div>`);
      parts.push(`<div class="row"><span>输入摘要</span><code>${esc((run.input_sha256 || '').slice(0, 16))}</code></div>`);
      parts.push(`<h3>输入参数</h3><pre>${esc(JSON.stringify(run.parameters || {}, null, 2))}</pre>`);
      parts.push(`<h3>标量输出</h3>`);
      parts.push((run.outputs || []).length
        ? `<ul>${run.outputs.map((item) => `<li><code>${esc(item.name)}</code> = ${esc(item.value)} ${esc(item.unit || '')}</li>`).join('')}</ul>`
        : '<p class="muted">无标量输出。</p>');
      if (run.result) {
        parts.push(`<h3>完整结果</h3><pre>${esc(JSON.stringify(run.result, null, 2))}</pre>`);
      }
      $('simulation-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.simulation) return;
      $('simulation-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewSimulationForm() {
    await ensureObjects();
    const defaults = JSON.stringify(SIM_DEFAULTS.transmon, null, 2);
    $('new-simulation-form').innerHTML = `
      <form class="form" id="create-simulation-form">
        <div class="field"><label>对象</label><select name="object_id">${objectOptions()}</select></div>
        <div class="field"><label>模型</label><select name="kind">
          <option value="transmon">固定 EJ Transmon（scqubits）</option>
          <option value="rabi">两能级 Rabi（QuTiP）</option>
        </select></div>
        <div class="field"><label>执行方式</label><select name="mode">
          <option value="sync">同步运行</option>
          <option value="job">排队异步运行</option>
        </select></div>
        <div class="field"><label>参数 JSON</label><textarea name="parameters">${esc(defaults)}</textarea></div>
        <div class="actions"><button type="submit" class="primary">运行仿真</button><button type="button" data-cancel-simulation>取消</button></div>
      </form>`;
    const form = $('create-simulation-form');
    form.elements.kind.addEventListener('change', () => {
      form.elements.parameters.value = JSON.stringify(
        SIM_DEFAULTS[form.elements.kind.value] || {}, null, 2
      );
    });
  }

  async function handleSimulationSubmit(event) {
    const form = event.target;
    if (!form || form.id !== 'create-simulation-form') return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const values = Object.fromEntries(new FormData(form).entries());
      let parameters;
      try {
        parameters = JSON.parse((values.parameters || '').trim() || '{}');
      } catch {
        throw new Error('仿真参数必须是合法 JSON');
      }
      const created = await apiPost('/simulation-runs', {
        project_id: state.project,
        object_id: values.object_id,
        kind: values.kind,
        parameters,
        mode: values.mode
      });
      $('new-simulation-form').innerHTML = '';
      if (values.mode === 'job') {
        toast('仿真作业已排队。');
        return;
      }
      state.selectedSimulation = created.id;
      await loadSimulations();
      toast('仿真运行完成。');
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function loadBenchmarks() {
    const data = await api(`/benchmark-cases?project_id=${encodeURIComponent(state.project)}`);
    state.benchmarks = data.items || [];
    $('benchmark-count').textContent = `${state.benchmarks.length} 个`;
    if (!state.benchmarks.some((item) => item.id === state.selectedBenchmark)) {
      state.selectedBenchmark = state.benchmarks[0]?.id || null;
    }
    $('benchmark-list').innerHTML = state.benchmarks.length
      ? state.benchmarks.map((item) => `
        <button type="button" class="item ${state.selectedBenchmark === item.id ? 'selected' : ''}" data-benchmark="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.model_kind)} · ${esc(item.status)} · ${esc(item.id)}</small>
        </button>`).join('')
      : '<p class="empty">暂无基准算例。</p>';
    if (state.selectedBenchmark) {
      await showBenchmark(state.selectedBenchmark);
    } else {
      $('benchmark-detail').innerHTML = '<p class="muted">选择算例查看参考值、容差与复算偏差。</p>';
    }
  }

  async function showBenchmark(id) {
    state.selectedBenchmark = id;
    const seq = ++renderSeq.benchmark;
    document.querySelectorAll('[data-benchmark]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.benchmark === id);
    });
    try {
      const item = await api(`/benchmark-cases/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.benchmark) return;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(item.name)}</strong><span class="badge ${item.status === 'approved' ? 'green' : 'orange'}">${esc(item.status)}</span></div>`);
      parts.push(`<div class="row"><span>对象 / 模型</span><span>${esc(item.object_id)} · ${esc(item.model_kind)}</span></div>`);
      parts.push(`<h3>输入</h3><pre>${esc(JSON.stringify(item.inputs || {}, null, 2))}</pre>`);
      parts.push(`<h3>参考输出</h3><pre>${esc(JSON.stringify(item.reference_outputs || {}, null, 2))}</pre>`);
      parts.push(`<h3>容差</h3><pre>${esc(JSON.stringify(item.tolerance || {}, null, 2))}</pre>`);
      if (item.status === 'draft') {
        parts.push(`<div class="actions"><button type="button" class="primary" data-action="approve-benchmark" data-case="${esc(id)}">批准基准</button></div>`);
      }
      if (item.status === 'approved') {
        parts.push(`
          <h3>复算</h3>
          <form class="form" data-action="run-benchmark" data-case="${esc(id)}">
            <div class="field"><label>既有仿真运行 ID（可选）</label><input name="simulation_run_id" maxlength="80"></div>
            <div class="actions"><button type="submit" class="primary">运行并计算偏差</button></div>
          </form>`);
      }
      const result = state.benchmarkResults[id];
      if (result) {
        parts.push(`<h3>最近复算</h3>`);
        parts.push(`<div class="row"><span>结论</span><span class="badge ${result.passed ? 'green' : 'red'}">${result.passed ? '通过' : '未通过'}</span></div>`);
        Object.entries(result.deviations || {}).forEach(([key, value]) => {
          parts.push(`<div class="row"><span>${esc(key)}</span><span>参考 ${esc(value.reference)} · 复算 ${esc(value.actual)} · 相对偏差 ${esc((value.relative_deviation * 100).toFixed(4))}% · 容差 ${esc((value.tolerance * 100).toFixed(4))}%</span></div>`);
        });
      }
      $('benchmark-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.benchmark) return;
      $('benchmark-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewBenchmarkForm() {
    await ensureObjects();
    const inputs = JSON.stringify(SIM_DEFAULTS.transmon, null, 2);
    $('new-benchmark-form').innerHTML = `
      <form class="form" id="create-benchmark-form">
        <div class="field"><label>名称 *</label><input name="name" required maxlength="200"></div>
        <div class="field"><label>对象</label><select name="object_id">${objectOptions()}</select></div>
        <div class="field"><label>模型</label><select name="kind">
          <option value="transmon">固定 EJ Transmon（scqubits）</option>
          <option value="rabi">两能级 Rabi（QuTiP）</option>
        </select></div>
        <div class="field"><label>输入 JSON</label><textarea name="inputs">${esc(inputs)}</textarea></div>
        <div class="field"><label>参考输出 JSON *</label><textarea name="reference_outputs" placeholder='{"f01_GHz": 5.0}'></textarea></div>
        <div class="field"><label>容差 JSON *</label><textarea name="tolerance" placeholder='{"f01_GHz": 0.01}'></textarea></div>
        <div class="actions"><button type="submit" class="primary">创建基准</button><button type="button" data-cancel-benchmark>取消</button></div>
      </form>`;
    const form = $('create-benchmark-form');
    form.elements.kind.addEventListener('change', () => {
      form.elements.inputs.value = JSON.stringify(
        SIM_DEFAULTS[form.elements.kind.value] || {}, null, 2
      );
    });
  }

  async function handleBenchmarkSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-benchmark-form', 'run-benchmark'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-benchmark-form') {
        let inputs, referenceOutputs, tolerance;
        try {
          inputs = JSON.parse(form.elements.inputs.value || '{}');
          referenceOutputs = JSON.parse(form.elements.reference_outputs.value || '{}');
          tolerance = JSON.parse(form.elements.tolerance.value || '{}');
        } catch {
          throw new Error('输入、参考输出与容差必须是合法 JSON');
        }
        const created = await apiPost('/benchmark-cases', {
          project_id: state.project,
          object_id: form.elements.object_id.value,
          name: form.elements.name.value,
          model_kind: form.elements.kind.value,
          inputs,
          reference_outputs: referenceOutputs,
          tolerance
        });
        $('new-benchmark-form').innerHTML = '';
        state.selectedBenchmark = created.id;
        await loadBenchmarks();
        toast('基准算例已创建。');
      } else if (action === 'run-benchmark') {
        const payload = {};
        const runId = (form.elements.simulation_run_id.value || '').trim();
        if (runId) payload.simulation_run_id = runId;
        const result = await apiPost(
          `/benchmark-cases/${encodeURIComponent(form.dataset.case)}/run`,
          payload
        );
        state.benchmarkResults[form.dataset.case] = result;
        await loadBenchmarks();
        toast(result.passed ? '基准复算通过。' : '基准复算未通过。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleBenchmarkClick(event) {
    const button = event.target.closest('[data-action="approve-benchmark"]');
    if (!button) return;
    try {
      await apiPost(`/benchmark-cases/${encodeURIComponent(button.dataset.case)}/approve`);
      await loadBenchmarks();
      toast('基准算例已批准。');
    } catch (error) {
      toast(error.message, true);
    }
  }

  let measurementListSeq = 0;
  let measurementDetailSeq = 0;
  async function loadMeasurements(preferredRun = '') {
    const seq = ++measurementListSeq;
    ++measurementDetailSeq;
    spectroscopy.reset();
    $('measurement-list').replaceChildren();
    $('measurement-detail').innerHTML = '<p class="muted">选择测次查看条件、拟合与核验记录。</p>';
    const [samples, measurements] = await Promise.all([
      api(`/samples?project_id=${encodeURIComponent(state.project)}`),
      api(`/measurement-runs?project_id=${encodeURIComponent(state.project)}`)
    ]);
    if (seq !== measurementListSeq || state.view !== 'measurements') return;
    state.samples = samples.items || [];
    const sampleById = Object.fromEntries(state.samples.map((item) => [item.id, item]));
    state.measurements = (measurements.items || []).filter(item => Object.hasOwn(sampleById, item.sample_id));
    $('measurement-count').textContent = `${state.measurements.length} 条`;
    $('measurement-list').innerHTML = state.measurements.length
      ? state.measurements.map((item) => {
        const sample = sampleById[item.sample_id];
        const power = item.power_dbm === null || item.power_dbm === undefined
          ? '功率未登记'
          : `${esc(item.power_dbm)} dBm`;
        return `
          <button type="button" class="item ${state.selectedMeasurement === item.id ? 'selected' : ''}" data-measurement="${esc(item.id)}">
            <strong>${esc(item.kind)} · ${esc(item.object_id)}</strong>
            <small>${esc(sample?.serial_number || item.sample_id)} · ${esc(item.temperature_k)} K · ${power}</small>
            <small>${esc(item.id)} ${item.evidence_kind === 'missing' ? ' · 缺原件' : demoEvidence(item) || spectroscopy.isDemo(item) ? ' · 演示记录' : ''}</small>
          </button>`;
      }).join('')
      : '<p class="empty">暂无测次。</p>';
    await spectroscopy.load(preferredRun);
  }

  function renderComparison(data) {
    const parts = [];
    parts.push(`<div class="row"><span>允许对照</span><span class="badge ${data.comparison_allowed ? 'green' : 'orange'}">${data.comparison_allowed ? '是' : '否'}</span></div>`);
    if ((data.mapping_required || []).length) {
      parts.push(`<div class="row"><span>待映射条件</span><span>${esc(data.mapping_required.join('、'))}</span></div>`);
    }
    Object.entries(data.condition_match || {}).forEach(([key, value]) => {
      const label = value === true ? '匹配' : value === false ? '不匹配' : '未提供';
      parts.push(`<div class="row"><span>${esc(key)}</span><span class="badge ${value === true ? 'green' : value === false ? 'red' : 'orange'}">${label}</span></div>`);
    });
    const prediction = data.prediction || {};
    if (Object.keys(prediction).length) {
      parts.push(`<div class="row"><span>模型预测</span><span>${esc(JSON.stringify(prediction))}</span></div>`);
    }
    if (data.note) {
      parts.push(`<div class="muted">${esc(data.note)}</div>`);
    }
    return parts.join('');
  }

  function renderMeasurement(detail, fits = []) {
    const parts = [];
    const example = demoEvidence(detail) || spectroscopy.isDemo(detail);
    const q1Spectrum = spectroscopy.isQ1(detail) && !example && detail.evidence_kind !== 'missing';
    parts.push(`<div class="row"><strong>${esc(detail.kind)} · <code>${esc(detail.id)}</code></strong><span class="badge ${detail.status === 'verified' ? 'green' : 'orange'}">${esc(detail.status)}</span></div>`);
    parts.push(`<div class="row"><span>样品 / 对象</span><span>${esc(detail.sample_id)} · ${esc(detail.object_id)}</span></div>`);
    parts.push(device.link(detail.object_id));
    if (detail.evidence_kind === 'missing') {
      parts.push('<div class="notice">未找到原始文件，实测对照已停用。</div>');
    } else if (example) {
      parts.push('<div class="notice">这条演示记录仅用于熟悉操作，不用于实测频率对照。</div>');
    } else if (q1Spectrum) {
      parts.push(`<p>登记并核验 f₀₁ 后，前往 ${spectroscopy.trace} 查看频率偏差。</p>`);
    }
    parts.push(`<div class="row"><span>测量时间</span><span>${esc(new Date(detail.measured_at).toLocaleString('zh-CN', { hour12: false }))}</span></div>`);
    parts.push(`<div class="row"><span>温度</span><span>${esc(detail.temperature_k)} K</span></div>`);
    parts.push(`<div class="row"><span>功率</span><span>${detail.power_dbm === null || detail.power_dbm === undefined ? '未登记' : `${esc(detail.power_dbm)} dBm`}</span></div>`);
    parts.push(`<div class="row"><span>参考面</span><span>${esc(detail.reference_plane)}</span></div>`);
    if (detail.drawing_revision_id) {
      parts.push(`<div class="row"><span>图纸修订</span><code>${esc(detail.drawing_revision_id)}</code></div>`);
    }
    if (detail.simulation_run_id) {
      parts.push(`<div class="row"><span>仿真运行</span><code>${esc(detail.simulation_run_id)}</code></div>`);
    }
    parts.push(`<div class="row"><span>原始文件</span><code>${esc(detail.raw_artifact_sha)}</code></div>`);

    const conditions = detail.conditions || [];
    parts.push(`<h3>条件 (${conditions.length})</h3>`);
    parts.push(conditions.length ? `<ul>${conditions.map((item) => `
      <li>${esc(item.name)} = ${esc(item.value)} ${esc(item.unit || '')}
        <button type="button" data-action="delete-condition" data-measurement="${esc(detail.id)}" data-name="${esc(item.name)}">删除</button>
      </li>`).join('')}</ul>` : '<p class="muted">暂无附加条件。</p>');

    parts.push(`
      <form class="form" data-action="add-condition" data-measurement="${esc(detail.id)}">
        <div class="field"><label>条件名</label><input name="name" required maxlength="120" placeholder="flux_phi0"></div>
        <div class="field"><label>数值 *</label><input name="value" type="number" step="any" required></div>
        <div class="field"><label>单位</label><input name="unit" maxlength="40" placeholder="Phi0"></div>
        <div class="field"><label>来源</label><input name="source" maxlength="120"></div>
        <div class="field"><label>备注</label><input name="note" maxlength="2000"></div>
        <div class="actions"><button type="submit" class="primary">保存条件</button></div>
      </form>`);

    parts.push(`<h3>拟合结果 (${fits.length})</h3>`);
    if (fits.length) {
      parts.push(`<ul>${fits.map((fit) => `
        <li>
          <strong>${esc(fit.model_kind)}</strong>
          <span class="badge ${fit.status === 'verified' ? 'green' : fit.status === 'rejected' ? 'red' : 'orange'}">${esc(fit.status)}</span>
          <div class="muted">${esc(JSON.stringify(fit.parameters || {}))}</div>
          <div class="muted">单位 ${esc(JSON.stringify(fit.units || {}))} · ${esc(fit.id)}</div>
          ${q1Spectrum ? spectroscopy.compareLink(detail, fit) : ''}
          ${fit.status === 'candidate' ? `
            <form class="form" data-action="review-fit" data-fit="${esc(fit.id)}" data-measurement="${esc(detail.id)}">
              <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
              <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
              <div class="actions"><button type="submit">提交核验</button></div>
            </form>` : ''}
        </li>`).join('')}</ul>`);
    } else {
      parts.push('<p class="muted">暂无拟合结果。</p>');
    }
    if (q1Spectrum) {
      parts.push(spectroscopy.fitForm(detail.id));
      parts.push('<details><summary>登记其他拟合参数</summary>');
    }
    parts.push(`
      <form class="form" data-action="add-fit" data-measurement="${esc(detail.id)}">
        <div class="field"><label>拟合模型 *</label><input name="model_kind" required maxlength="60" placeholder="resonator_fit"></div>
        <div class="field"><label>参数 JSON</label><textarea name="parameters" placeholder='{"linewidth": 1.2}'></textarea></div>
        <div class="field"><label>单位 JSON</label><textarea name="units" placeholder='{"linewidth": "MHz"}'></textarea></div>
        <div class="field"><label>不确定度 JSON</label><textarea name="uncertainty">{}</textarea></div>
        <div class="actions"><button type="submit">新增拟合</button></div>
      </form>`);

    if (q1Spectrum) parts.push('</details>');
    const comparison = state.comparison?.measurementId === detail.id
      ? state.comparison.data
      : null;
    parts.push(q1Spectrum ? '<h3>工况对照</h3>' : '<h3>预测—实测对照</h3>');
    parts.push(`<div class="actions"><button type="button" data-action="compare-measurement" data-measurement="${esc(detail.id)}">运行对照</button></div>`);
    parts.push(`
      <form class="form" data-action="map-comparison" data-measurement="${esc(detail.id)}">
        <div class="field"><label>温度偏移 (K)</label><input name="temperature_offset_k" type="number" step="any" value="0"></div>
        <div class="field"><label>功率偏移 (dB)</label><input name="power_offset_db" type="number" step="any" value="0"></div>
        <div class="field"><label>磁通偏移 (Φ0)</label><input name="flux_offset_phi0" type="number" step="any" value="0"></div>
        <div class="field"><label>参考面</label><input name="reference_plane" maxlength="200"></div>
        <div class="actions"><button type="submit">应用映射后对照</button></div>
      </form>`);
    parts.push(comparison ? renderComparison(comparison) : '<p class="muted">尚未运行对照。</p>');
    return parts.join('');
  }

  async function showMeasurement(id) {
    if (state.view !== 'measurements' || !state.measurements.some(item => item.id === id)) return;
    const seq = ++measurementDetailSeq;
    state.selectedMeasurement = id;
    $('measurement-detail').textContent = '正在读取测次…';
    $('measurement-list').querySelectorAll('[data-measurement]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.measurement === id);
    });
    try {
      const [detail, fits] = await Promise.all([
        api(`/measurement-runs/${encodeURIComponent(id)}`),
        api(`/measurement-runs/${encodeURIComponent(id)}/fits`)
      ]);
      if (seq !== measurementDetailSeq) return;
      $('measurement-detail').innerHTML = renderMeasurement(
        detail, fits.items || []
      );
    } catch (error) {
      if (seq !== measurementDetailSeq) return;
      $('measurement-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function handleMeasurementSubmit(event) {
    const form = event.target;
    const action = form.dataset.action;
    if (!['add-condition', 'map-comparison', 'add-fit', 'add-f01', 'review-fit'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    const measurementId = form.dataset.measurement;
    try {
      const values = Object.fromEntries(new FormData(form).entries());
      if (action === 'add-condition') {
        await apiPost(`/measurement-runs/${encodeURIComponent(measurementId)}/conditions`, {
          name: values.name,
          value: Number(values.value),
          unit: values.unit || null,
          source: values.source || null,
          note: values.note || null
        });
        toast('测次条件已保存。');
      } else if (action === 'map-comparison') {
        const payload = {
          temperature_offset_k: Number(values.temperature_offset_k || 0),
          power_offset_db: Number(values.power_offset_db || 0),
          flux_offset_phi0: Number(values.flux_offset_phi0 || 0)
        };
        if (values.reference_plane) payload.reference_plane = values.reference_plane;
        const data = await apiPost(
          `/measurement-runs/${encodeURIComponent(measurementId)}/comparison`,
          payload
        );
        state.comparison = { measurementId, data };
        toast('映射后的对照已更新。');
      } else if (action === 'add-f01') {
        const f01 = Number(values.f01);
        const method = values.model_kind.trim();
        if (!Number.isFinite(f01) || f01 <= 0 || !method || !['GHz', 'MHz', 'Hz'].includes(values.unit)) {
          throw new Error('请核对拟合方法、正频率及单位。');
        }
        await apiPost(`/measurement-runs/${encodeURIComponent(measurementId)}/fits`, {
          model_kind: method, parameters: { f01 }, units: { f01: values.unit }
        });
        toast('实测频率已登记，等待拟合核验。');
      } else if (action === 'add-fit') {
        let parameters, units, uncertainty;
        try {
          parameters = JSON.parse(form.elements.parameters.value || '{}');
          units = JSON.parse(form.elements.units.value || '{}');
          uncertainty = JSON.parse(form.elements.uncertainty.value || '{}');
        } catch {
          throw new Error('拟合参数、单位与不确定度必须是合法 JSON');
        }
        await apiPost(`/measurement-runs/${encodeURIComponent(measurementId)}/fits`, {
          model_kind: values.model_kind,
          parameters,
          units,
          uncertainty
        });
        toast('拟合结果已登记，等待核验。');
      } else if (action === 'review-fit') {
        await apiPost(`/fit-results/${encodeURIComponent(form.dataset.fit)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        toast('拟合核验已提交。');
      }
      if (form.isConnected) await showMeasurement(measurementId);
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleMeasurementClick(event) {
    const compareButton = event.target.closest('[data-action="compare-measurement"]');
    if (compareButton) {
      const measurementId = compareButton.dataset.measurement;
      try {
        const data = await api(
          `/measurement-runs/${encodeURIComponent(measurementId)}/comparison`
        );
        state.comparison = { measurementId, data };
        await showMeasurement(measurementId);
        toast('预测—实测对照已计算。');
      } catch (error) {
        toast(error.message, true);
      }
      return;
    }
    const button = event.target.closest('[data-action="delete-condition"]');
    if (!button) return;
    const measurementId = button.dataset.measurement;
    try {
      await apiDelete(
        `/measurement-runs/${encodeURIComponent(measurementId)}/conditions/${encodeURIComponent(button.dataset.name)}`
      );
      toast('测次条件已删除。');
      await showMeasurement(measurementId);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function objectOptions() {
    return state.objects.filter(item => item.lifecycle_status !== 'deprecated').map((item) => (
      `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.id)}</option>`
    )).join('');
  }

  const PARAMETER_STATUS_LABEL = {
    pending: '待裁决', confirmed: '已确认', conflict: '冲突', retired: '停用'
  };

  async function loadParameters() {
    await ensureObjects();
    const data = await api(`/parameters?project_id=${encodeURIComponent(state.project)}`);
    state.parameters = data.items || [];
    $('parameter-count').textContent = `${state.parameters.length} 个`;
    if (!state.parameters.some((item) => item.id === state.selectedParameter)) {
      state.selectedParameter = state.parameters[0]?.id || null;
    }
    $('parameter-list').innerHTML = state.parameters.length
      ? state.parameters.map((item) => `
        <button type="button" class="item ${state.selectedParameter === item.id ? 'selected' : ''}" data-parameter="${esc(item.id)}">
          <strong>${esc(item.symbol)} · ${esc(item.canonical_name)}</strong>
          <small>${esc(item.dimension)} · ${esc(item.adjudication_status)}</small>
        </button>`).join('')
      : '<p class="empty">暂无参数。</p>';
    if (state.selectedParameter) {
      await showParameter(state.selectedParameter);
    } else {
      $('parameter-detail').innerHTML = '<p class="muted">选择参数查看来源、量纲与裁决状态。</p>';
    }
  }

  async function showParameter(id) {
    state.selectedParameter = id;
    const seq = ++renderSeq.parameter;
    document.querySelectorAll('[data-parameter]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.parameter === id);
    });
    try {
      const [parameter, calibrations] = await Promise.all([
        api(`/parameters/${encodeURIComponent(id)}`),
        api(`/calibration-records?parameter_id=${encodeURIComponent(id)}`)
      ]);
      if (seq !== renderSeq.parameter) return;
      const records = calibrations.items || [];
      const statusLabels = PARAMETER_STATUS_LABEL;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(parameter.symbol)} · ${esc(parameter.canonical_name)}</strong><span class="badge ${parameter.adjudication_status === 'confirmed' ? 'green' : parameter.adjudication_status === 'conflict' ? 'red' : 'orange'}">${esc(statusLabels[parameter.adjudication_status] || parameter.adjudication_status)}</span></div>`);
      parts.push(`<div class="row"><span>量纲 / 规范单位</span><span>${esc(parameter.dimension)} · ${esc(parameter.canonical_unit)}</span></div>`);
      parts.push(device.parameterLinks(parameter));
      parts.push(`<div class="row"><span>来源</span><span>${esc(parameter.source_ref || '—')}</span></div>`);
      if (parameter.definition) {
        parts.push(`<div class="row"><span>定义</span><span>${esc(parameter.definition)}</span></div>`);
      }
      if (parameter.adjudicated_by) {
        parts.push(`<div class="row"><span>裁决人</span><code>${esc(parameter.adjudicated_by)}</code></div>`);
      }
      parts.push(`<h3>适用条件</h3><pre>${esc(JSON.stringify(parameter.applicable_condition || {}, null, 2))}</pre>`);
      parts.push(`
        <h3>裁决</h3>
        <form class="form" data-action="adjudicate-parameter" data-parameter="${esc(id)}">
          <div class="field"><label>裁决状态</label><select name="status">
            <option value="confirmed">确认</option><option value="conflict">冲突</option><option value="retired">停用</option>
          </select></div>
          <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
          <div class="actions"><button type="submit" class="primary">提交裁决</button></div>
        </form>`);

      parts.push(`<h3>标定记录 (${records.length})</h3>`);
      parts.push(records.length ? `<ul>${records.map((record) => `
        <li>
          <strong>${esc(record.target_object_id)}</strong> · ${esc(record.previous_value ?? '—')} → ${esc(record.new_value)} ${esc(record.unit)}
          <span class="badge ${record.status === 'approved' ? 'green' : 'orange'}">${esc(record.status)}</span>
          <div class="muted">${record.fit_id ? `拟合 ${esc(record.fit_id)}` : '未关联拟合'}${record.approved_by ? ` · 批准人 ${esc(record.approved_by)}` : ''}</div>
          ${record.status === 'draft' ? `<div class="actions"><button type="button" data-action="approve-calibration" data-calibration="${esc(record.id)}">批准标定</button></div>` : ''}
        </li>`).join('')}</ul>` : '<p class="muted">暂无标定记录。</p>');
      parts.push(`
        <form class="form" data-action="create-calibration" data-parameter="${esc(id)}">
          <div class="field"><label>目标对象</label><select name="target_object_id">${objectOptions()}</select></div>
          <div class="field"><label>拟合结果 ID</label><input name="fit_id" maxlength="80"></div>
          <div class="field"><label>原值</label><input name="previous_value" type="number" step="any"></div>
          <div class="field"><label>新值 *</label><input name="new_value" type="number" step="any" required></div>
          <div class="field"><label>单位 *</label><input name="unit" required maxlength="40" value="${esc(parameter.canonical_unit)}"></div>
          <div class="field"><label>条件 JSON</label><textarea name="condition">{}</textarea></div>
          <div class="actions"><button type="submit">登记标定</button></div>
        </form>`);
      $('parameter-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.parameter) return;
      $('parameter-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewParameterForm() {
    $('new-parameter-form').innerHTML = `
      <form class="form" id="create-parameter-form">
        <div class="field"><label>符号 *</label><input name="symbol" required maxlength="80" placeholder="EJ_eff"></div>
        <div class="field"><label>规范名称 *</label><input name="canonical_name" required maxlength="120" placeholder="等效约瑟夫森能"></div>
        <div class="field"><label>量纲 *</label><input name="dimension" required maxlength="40" placeholder="energy"></div>
        <div class="field"><label>规范单位 *</label><input name="canonical_unit" required maxlength="40" placeholder="GHz"></div>
        <div class="field"><label>定义</label><textarea name="definition" maxlength="4000"></textarea></div>
        <div class="field"><label>来源</label><input name="source_ref" maxlength="4000"></div>
        <div class="field"><label>适用条件 JSON</label><textarea name="applicable_condition">{}</textarea></div>
        <div class="actions"><button type="submit" class="primary">创建参数</button><button type="button" data-cancel-parameter>取消</button></div>
      </form>`;
  }

  async function handleParameterSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-parameter-form', 'adjudicate-parameter', 'create-calibration'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-parameter-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        const raw = (values.applicable_condition || '').trim();
        try {
          values.applicable_condition = raw ? JSON.parse(raw) : null;
        } catch {
          throw new Error('适用条件必须是合法 JSON');
        }
        if (!values.definition) delete values.definition;
        if (!values.source_ref) delete values.source_ref;
        const created = await apiPost('/parameters', {
          ...values,
          project_id: state.project
        });
        $('new-parameter-form').innerHTML = '';
        state.selectedParameter = created.id;
        await loadParameters();
        toast('参数已创建。');
      } else if (action === 'adjudicate-parameter') {
        await apiPost(`/parameters/${encodeURIComponent(form.dataset.parameter)}/adjudicate`, {
          status: form.elements.status.value,
          note: form.elements.note.value
        });
        await loadParameters();
        toast('参数裁决已提交。');
      } else if (action === 'create-calibration') {
        const values = Object.fromEntries(new FormData(form).entries());
        let condition;
        try {
          condition = JSON.parse(values.condition || '{}');
        } catch {
          throw new Error('标定条件必须是合法 JSON');
        }
        const payload = {
          target_object_id: values.target_object_id,
          parameter_id: form.dataset.parameter,
          new_value: Number(values.new_value),
          unit: values.unit,
          condition
        };
        if (values.fit_id) payload.fit_id = values.fit_id;
        if (values.previous_value !== '') payload.previous_value = Number(values.previous_value);
        await apiPost('/calibration-records', payload);
        await loadParameters();
        toast('标定记录已登记。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function handleParameterClick(event) {
    const button = event.target.closest('[data-action="approve-calibration"]');
    if (!button) return;
    try {
      await apiPost(`/calibration-records/${encodeURIComponent(button.dataset.calibration)}/approve`);
      await loadParameters();
      toast('标定记录已批准。');
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function loadMaster() {
    const [requirements, configurations, definitions] = await Promise.all([
      api(`/requirements?project_id=${encodeURIComponent(state.project)}`),
      api(`/configurations?project_id=${encodeURIComponent(state.project)}`),
      api(`/object-definitions?project_id=${encodeURIComponent(state.project)}`)
    ]);
    state.requirements = requirements.items || [];
    state.configurations = configurations.items || [];
    state.definitions = definitions.items || [];
    if (!state.requirements.some((item) => item.id === state.selectedRequirement)) {
      state.selectedRequirement = state.requirements[0]?.id || null;
    }
    if (!state.configurations.some((item) => item.id === state.selectedConfiguration)) {
      const preferred = await activeDesign(state.project, state.configurations);
      state.selectedConfiguration = preferred?.id
        || state.configurations[0]?.id
        || null;
    }
    if (!state.definitions.some((item) => item.id === state.selectedDefinition)) {
      state.selectedDefinition = state.definitions[0]?.id || null;
    }
    $('requirement-list').innerHTML = state.requirements.length
      ? state.requirements.map((item) => `
        <button type="button" class="item ${state.selectedRequirement === item.id ? 'selected' : ''}" data-requirement="${esc(item.id)}">
          <strong>${esc(item.title)}</strong>
          <small>${esc(item.id)} · ${esc(item.status)}</small>
        </button>`).join('')
      : '<p class="empty">暂无需求。</p>';
    $('configuration-list').innerHTML = state.configurations.length
      ? state.configurations.map((item) => `
        <button type="button" class="item ${state.selectedConfiguration === item.id ? 'selected' : ''}" data-configuration="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.id)} · ${esc(item.state)} · ${item.status === 'active' ? '可编辑' : '只读'}</small>
        </button>`).join('')
      : '<p class="empty">暂无配置。</p>';
    $('definition-count').textContent = `${state.definitions.length} 个`;
    $('definition-list').innerHTML = state.definitions.length
      ? state.definitions.map((item) => `
        <button type="button" class="item ${state.selectedDefinition === item.id ? 'selected' : ''}" data-definition="${esc(item.id)}">
          <strong>${esc(item.name)}</strong>
          <small>${esc(item.kind)} · ${esc(item.id)}</small>
        </button>`).join('')
      : '<p class="empty">暂无对象定义。</p>';
    if (state.selectedRequirement) await showRequirement(state.selectedRequirement);
    if (state.selectedConfiguration) await showConfiguration(state.selectedConfiguration);
    if (state.selectedDefinition) await showDefinition(state.selectedDefinition);
  }

  async function showDefinition(id) {
    state.selectedDefinition = id;
    const seq = ++renderSeq.definition;
    document.querySelectorAll('[data-definition]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.definition === id);
    });
    try {
      const detail = await api(`/object-definitions/${encodeURIComponent(id)}`);
      if (seq !== renderSeq.definition) return;
      const definition = detail.definition;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(definition.name)}</strong><span class="badge blue">${esc(definition.kind)}</span></div>`);
      parts.push(`<div class="row"><span>标识</span><code>${esc(definition.id)}</code></div>`);
      parts.push(`<div class="row"><span>状态</span><span>${esc(definition.status)}</span></div>`);
      parts.push(`<h3>模板属性</h3><pre>${esc(JSON.stringify(definition.attributes || {}, null, 2))}</pre>`);
      parts.push(`<h3>实例 (${(detail.instances || []).length})</h3>`);
      parts.push((detail.instances || []).length
        ? `<ul>${detail.instances.map((item) => `<li><strong>${esc(item.name)}</strong> · <code>${esc(item.id)}</code> · L${esc(item.level)}</li>`).join('')}</ul>`
        : '<p class="muted">暂无实例。</p>');
      $('definition-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.definition) return;
      $('definition-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewDefinitionForm() {
    $('new-definition-form').innerHTML = `
      <form class="form" id="create-definition-form">
        <div class="field"><label>定义名称 *</label><input name="name" required maxlength="200"></div>
        <div class="field"><label>类别 *</label><input name="kind" required maxlength="80" placeholder="器件 / 组件 / 模块 …"></div>
        <div class="field"><label>模板属性 JSON</label><textarea name="attributes" placeholder='{"EJ_GHz": 15}'>{}</textarea></div>
        <div class="actions"><button type="submit" class="primary">创建定义</button><button type="button" data-cancel-master>取消</button></div>
      </form>`;
  }

  async function showRequirement(id) {
    state.selectedRequirement = id;
    const seq = ++renderSeq.requirement;
    document.querySelectorAll('[data-requirement]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.requirement === id);
    });
    try {
      const [detail] = await Promise.all([
        api(`/requirements/${encodeURIComponent(id)}`),
        ensureObjects()
      ]);
      if (seq !== renderSeq.requirement) return;
      const requirement = detail.requirement;
      const revisions = detail.revisions || [];
      const candidate = revisions.find((item) => item.status === 'candidate');
      const current = revisions.find((item) => item.status === 'current');
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(requirement.title)}</strong><span class="badge ${requirement.status === 'active' ? 'green' : 'orange'}">${esc(requirement.status)}</span></div>`);
      parts.push(`<div class="row"><span>归属对象</span><span>${esc(requirement.owner_object_id || '—')}</span></div>`);
      parts.push(device.link(requirement.owner_object_id));
      parts.push(`<div class="row"><span>来源</span><span>${esc(requirement.source_ref || '—')}</span></div>`);

      parts.push(`<h3>修订 (${revisions.length})</h3>`);
      parts.push(revisions.length ? `<ul>${revisions.map((item) => {
        const target = item.target_value !== null
          ? `${item.target_value} ${item.unit}`
          : `${item.target_min ?? '—'}–${item.target_max ?? '—'} ${item.unit}`;
        return `<li><code>${esc(item.id)}</code> · ${esc(target)} · <span class="badge ${item.status === 'current' ? 'green' : 'orange'}">${esc(item.status)}</span></li>`;
      }).join('')}</ul>` : '<p class="muted">暂无修订。</p>');

      if (candidate) {
        parts.push(`
          <form class="form" data-action="review-requirement" data-requirement="${esc(id)}" data-revision="${esc(candidate.id)}">
            <div class="field"><label>核验结论</label><select name="decision"><option value="accept">通过</option><option value="reject">退回</option></select></div>
            <div class="field"><label>说明</label><input name="note" maxlength="2000"></div>
            <div class="actions"><button type="submit" class="primary">提交核验</button></div>
          </form>`);
      }

      if (current) {
        parts.push(`<h3>分配</h3>`);
        parts.push(detail.allocations?.length ? `<ul>${detail.allocations.map((item) => `<li>${esc(item.object_id)} · ${esc(item.allocation_type)}</li>`).join('')}</ul>` : '<p class="muted">暂无分配。</p>');
        parts.push(`
          <form class="form" data-action="allocate-requirement" data-requirement="${esc(id)}">
            <div class="field"><label>分配对象</label><select name="object_id">${objectOptions()}</select></div>
            <div class="field"><label>分配类型</label><select name="allocation_type"><option value="target">目标</option><option value="derived">派生</option><option value="verification">验证</option></select></div>
            <div class="actions"><button type="submit">保存分配</button></div>
          </form>`);
      }

      parts.push(`
        <form class="form" data-action="add-requirement-revision" data-requirement="${esc(id)}">
          <div class="field"><label>目标值</label><input name="target_value" type="number" step="any"></div>
          <div class="field"><label>目标下限</label><input name="target_min" type="number" step="any"></div>
          <div class="field"><label>目标上限</label><input name="target_max" type="number" step="any"></div>
          <div class="field"><label>单位 *</label><input name="unit" required maxlength="40"></div>
          <div class="field"><label>来源页</label><input name="source_page" maxlength="120"></div>
          <div class="actions"><button type="submit" class="primary">新增候选修订</button></div>
        </form>`);
      $('requirement-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.requirement) return;
      $('requirement-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  function affectedReferences(refs) {
    const types = {requirements: '需求', requirement_allocations: '需求分配', ports: '端口', drawings: '图纸',
      design_deliveries: '设计交付', test_recipes: '测量配方', simulation_runs: '仿真', benchmark_cases: '基准',
      samples: '样品', measurement_runs: '测次', calibration_records: '标定', baselines: '基线', bom: 'BOM', models: '模型修订'};
    const rows = Object.entries(refs).filter(([, ids]) => ids.length).map(([key, ids]) => {
      const labels = ids.map(v => key === 'models' ? `${v.revision_id}（${v.depth ? '下游' : '直接'}）`
        : key === 'bom' ? `${v.configuration_id} · ${v.id}` : v);
      return `<li>${esc(types[key] || key)} · ${esc(labels.join('、'))}</li>`;
    });
    return `<strong>待复核的模型修订 ${refs.models.length} 项</strong><ul>${rows.join('')}</ul>`;
  }

  async function previewReplacement(button) {
    const seq = renderSeq.configuration;
    const old = state.objects.find(o => o.id === button.dataset.retire);
    try {
      const preview = await api(`/objects/${encodeURIComponent(old.id)}/retirement-impact`);
      if (seq !== renderSeq.configuration) return;
      const members = new Set([...$('bom-detail').querySelectorAll('[data-bom-child]')].flatMap(row =>
        [row.dataset.bomChild, row.dataset.bomParent]));
      const candidates = state.objects.filter(o => o.lifecycle_status === 'active' && o.current_revision_id
        && o.kind === old.kind && o.level === old.level && o.parent_id === old.parent_id && !members.has(o.id));
      const options = candidates.map(o => `<option value="${esc(o.id)}" data-revision="${esc(o.current_revision_id)}">${esc(o.name)} · ${esc(o.current_revision_id)}</option>`).join('');
      const panel = $('bom-preview');
      panel.innerHTML = `<h3>换版评审 · ${esc(old.name)}</h3>
        <p>${esc(preview.current_revision_id)} 生效至本次换版。原配置将冻结，新配置保留用量和单位，不继承原件序列号。</p>
        ${affectedReferences(preview.affected)}
        <p class="muted">图纸、测次和模型继续引用原件。请重新核对版图、参数和模型绑定，旧绑定可能阻止再次归档。</p>
        ${options ? `<form class="form" data-action="replace-bom" data-old="${esc(old.id)}" data-revision="${esc(preview.current_revision_id)}">
          <div class="field"><label>替换件</label><select name="replacement_id" required><option value="">请选择同类已核准对象</option>${options}</select></div>
          <div class="field"><label>新配置名称</label><input name="new_name" required maxlength="120"></div>
          <div class="field"><label>替换件序列号（可选）</label><input name="new_serial_number" maxlength="120"></div>
          <div class="field"><label>换版依据</label><textarea name="reason" required maxlength="2000"></textarea></div>
          <label><input type="checkbox" required> 已核对引用，确认废止 ${esc(old.id)} 并冻结原配置</label>
          <div class="actions"><button type="submit" class="primary">批准并换版</button></div>
        </form>` : '<p>请先在工程对象页创建并审核同一父对象下尚未装入本配置的同类替换件。</p>'}
        <button type="button" data-close-preview>关闭评审</button>`;
      panel.scrollIntoView({block: 'nearest'});
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function showConfiguration(id) {
    state.selectedConfiguration = id;
    const seq = ++renderSeq.configuration;
    document.querySelectorAll('[data-configuration]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.configuration === id);
    });
    try {
      const [items, history] = await Promise.all([
        api(`/bom-items?configuration_id=${encodeURIComponent(id)}`),
        api(`/configurations/${encodeURIComponent(id)}/replacement`),
        ensureObjects()
      ]);
      if (seq !== renderSeq.configuration) return;
      const configuration = state.configurations.find((item) => item.id === id);
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(configuration?.name || id)}</strong><span class="badge blue">${esc(configuration?.state || '')}</span></div>`);
      const editable = configuration?.status === 'active';
      if (!editable) parts.push('<p class="badge orange">历史配置 · 只读</p>');
      for (const entry of history.items) {
        const other = id === entry.before.configuration_id ? entry.after : entry.before;
        const change = entry.changes[0];
        parts.push(`<details class="card" open><summary>换版记录 · ${esc(entry.before.name)} → ${esc(entry.after.name)}</summary>
          <p>${esc(change.old_object_id)} → ${esc(change.new_object_id)} · ${esc(entry.reason)}</p>
          <small>${esc(entry.actor_id)} · ${esc(entry.effective_at)}</small>
          <p>${esc(entry.before.object_revisions[change.old_object_id])} → ${esc(entry.after.object_revisions[change.new_object_id])}</p>
          <button type="button" data-related-configuration="${esc(other.configuration_id)}">查看 ${esc(other.name)}</button>
          <details><summary>换版时的引用明细（模型修订 ${entry.affected.models.length} 项）</summary>
            ${affectedReferences(entry.affected)}</details></details>`);
      }
      const rows = items.items || [];
      parts.push(`<h3>BOM (${rows.length})</h3>`);
      parts.push(rows.length ? `<ul>${rows.map(item => {
        const leaf = !rows.some(r => r.parent_object_id === item.child_object_id && r.status === 'active');
        return `<li data-bom-child="${esc(item.child_object_id)}" data-bom-parent="${esc(item.parent_object_id)}">
          ${esc(item.parent_object_id)} → ${esc(item.child_object_id)} · ${esc(item.quantity)} ${esc(item.unit)}
          ${item.serial_number ? ' · ' + esc(item.serial_number) : ''}
          ${editable && leaf && item.status === 'active' ? `<button type="button" data-retire="${esc(item.child_object_id)}">换版评审</button>` : ''}</li>`;
      }).join('')}</ul>` : '<p class="muted">暂无 BOM 项。</p>');
      if (editable) parts.push(`<div id="bom-preview" style="overflow-wrap:anywhere"></div>
        <form class="form" data-action="add-bom" data-configuration="${esc(id)}">
          <div class="field"><label>父对象</label><select name="parent_object_id">${objectOptions()}</select></div>
          <div class="field"><label>子对象</label><select name="child_object_id">${objectOptions()}</select></div>
          <div class="field"><label>数量</label><input name="quantity" type="number" min="0" step="any" value="1"></div>
          <div class="field"><label>单位</label><input name="unit" maxlength="40" value="ea"></div>
          <div class="field"><label>序列号</label><input name="serial_number" maxlength="120"></div>
          <div class="actions"><button type="submit" class="primary">保存 BOM 项</button></div>
        </form>`);
      $('bom-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.configuration) return;
      $('bom-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewRequirementForm() {
    await ensureObjects();
    $('new-requirement-form').innerHTML = `
      <form class="form" id="create-requirement-form">
        <div class="field"><label>需求标题 *</label><input name="title" required maxlength="200"></div>
        <div class="field"><label>归属对象</label><select name="owner_object_id">${objectOptions()}</select></div>
        <div class="field"><label>来源</label><input name="source_ref" maxlength="4000"></div>
        <div class="actions"><button type="submit" class="primary">创建需求</button><button type="button" data-cancel-master>取消</button></div>
      </form>`;
  }

  async function showNewConfigurationForm() {
    $('new-configuration-form').innerHTML = `
      <form class="form" id="create-configuration-form">
        <div class="field"><label>配置名称 *</label><input name="name" required maxlength="120"></div>
        <div class="field"><label>状态</label><select name="state"><option value="design">设计态</option><option value="manufacturing">制造态</option><option value="test">测试态</option></select></div>
        <div class="actions"><button type="submit" class="primary">创建配置</button><button type="button" data-cancel-master>取消</button></div>
      </form>`;
  }

  async function handleMasterSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (![
      'create-requirement-form', 'create-configuration-form',
      'create-definition-form',
      'add-requirement-revision', 'review-requirement',
      'allocate-requirement', 'add-bom', 'replace-bom'
    ].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-requirement-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        if (!values.owner_object_id) delete values.owner_object_id;
        const created = await apiPost('/requirements', { ...values, project_id: state.project });
        $('new-requirement-form').innerHTML = '';
        state.selectedRequirement = created.id;
        await loadMaster();
        toast('需求已创建。');
      } else if (action === 'create-configuration-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        const created = await apiPost('/configurations', { ...values, project_id: state.project });
        $('new-configuration-form').innerHTML = '';
        state.selectedConfiguration = created.id;
        await loadMaster();
        toast('配置已创建。');
      } else if (action === 'create-definition-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        const raw = (values.attributes || '').trim();
        try {
          values.attributes = raw ? JSON.parse(raw) : {};
        } catch {
          throw new Error('模板属性必须是合法 JSON');
        }
        const created = await apiPost('/object-definitions', {
          ...values,
          project_id: state.project
        });
        $('new-definition-form').innerHTML = '';
        state.selectedDefinition = created.id;
        await loadMaster();
        toast('对象定义已创建。');
      } else if (action === 'add-requirement-revision') {
        const values = Object.fromEntries(new FormData(form).entries());
        for (const key of ['target_value', 'target_min', 'target_max']) {
          if (values[key] === '') delete values[key]; else values[key] = Number(values[key]);
        }
        await apiPost(`/requirements/${encodeURIComponent(form.dataset.requirement)}/revisions`, values);
        await loadMaster();
        toast('需求候选修订已创建。');
      } else if (action === 'review-requirement') {
        await apiPost(`/requirement-revisions/${encodeURIComponent(form.dataset.revision)}/review`, {
          decision: form.elements.decision.value,
          note: form.elements.note.value
        });
        await loadMaster();
        toast('需求核验已提交。');
      } else if (action === 'allocate-requirement') {
        const values = Object.fromEntries(new FormData(form).entries());
        await apiPost(`/requirement-revisions/${encodeURIComponent(
          state.requirements.find((item) => item.id === form.dataset.requirement)?.current_revision_id
          || ''
        )}/allocations`, values);
        await loadMaster();
        toast('需求分配已保存。');
      } else if (action === 'replace-bom') {
        const values = Object.fromEntries(new FormData(form).entries());
        if (!values.new_serial_number.trim()) delete values.new_serial_number;
        const result = await apiPost(`/objects/${encodeURIComponent(form.dataset.old)}/retire`, {
          ...values, configuration_id: state.selectedConfiguration, expected_revision_id: form.dataset.revision,
          replacement_revision_id: form.elements.replacement_id.selectedOptions[0].dataset.revision
        });
        state.selectedConfiguration = result.after.configuration_id;
        state.objects = [];
        await loadMaster();
        toast('新配置已生效。相关模型请复核。');
      } else if (action === 'add-bom') {
        const values = Object.fromEntries(new FormData(form).entries());
        values.quantity = Number(values.quantity);
        if (!values.serial_number) delete values.serial_number;
        await apiPost('/bom-items', {
          ...values,
          configuration_id: form.dataset.configuration
        });
        await loadMaster();
        toast('BOM 项已保存。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  const CLASS_LABEL = { recompute: '需重算', review: '需复核', valid: '仍有效' };
  const CLASS_BADGE = { recompute: 'red', review: 'orange', valid: 'green' };

  async function loadImpact() {
    const data = await api(`/change-requests?project_id=${encodeURIComponent(state.project)}`);
    state.changes = data.items || [];
    $('change-count').textContent = `${state.changes.length} 个`;
    if (!state.changes.some((item) => item.id === state.selectedChange)) {
      state.selectedChange = state.changes[0]?.id || null;
    }
    $('change-list').innerHTML = state.changes.length
      ? state.changes.map((item) => `
        <button type="button" class="item ${state.selectedChange === item.id ? 'selected' : ''}" data-change="${esc(item.id)}">
          <strong>${esc(item.entity_id)}</strong>
          <small>${esc(item.change_type)} · ${esc(item.scope)} · ${esc(item.status)}</small>
        </button>`).join('')
      : '<p class="empty">暂无变更单。</p>';
    if (state.selectedChange) {
      await showChange(state.selectedChange);
    } else {
      $('change-detail').innerHTML = '<p class="muted">选择变更单查看影响。</p>';
    }
  }

  async function showChange(id) {
    state.selectedChange = id;
    const seq = ++renderSeq.change;
    document.querySelectorAll('[data-change]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.change === id);
    });
    try {
      const [change, assessments] = await Promise.all([
        api(`/change-requests/${encodeURIComponent(id)}`),
        api(`/impact-assessments?change_id=${encodeURIComponent(id)}`)
      ]);
      if (seq !== renderSeq.change) return;
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(change.id)}</strong><span class="badge blue">${esc(change.change_type)}</span></div>`);
      parts.push(`<div class="row"><span>对象</span><span>${esc(change.entity_type)} · ${esc(change.entity_id)}</span></div>`);
      parts.push(`<div class="row"><span>范围</span><span>${esc(change.scope)}</span></div>`);
      parts.push(`<div class="row"><span>原因</span><span>${esc(change.reason)}</span></div>`);
      parts.push(`<div class="row"><span>状态</span><span>${esc(change.status)}</span></div>`);
      const latest = (assessments.items || [])[0];
      if (latest) {
        parts.push(`<h3>影响清单 · ${esc(latest.status)}</h3>`);
        parts.push(`<div class="row"><span>评估</span><code>${esc(latest.id)}</code></div>`);
        parts.push(latest.items.length ? `<ul>${latest.items.map((item) => `
          <li>
            <span class="badge ${CLASS_BADGE[item.classification] || 'blue'}">${esc(CLASS_LABEL[item.classification] || item.classification)}</span>
            <strong>${esc(item.target_id)}</strong> <small>${esc(item.target_type)}</small>
            <div class="muted">${esc(item.causal_path.join(' → '))}</div>
            <div class="muted">${esc(item.reason)}</div>
            ${item.overridden_by ? `<div class="muted">人工改判：原 ${esc(item.original_classification || '—')} · ${esc(item.override_note || '')}（${esc(item.overridden_by)}）</div>` : ''}
          </li>`).join('')}</ul>` : '<p class="muted">无受影响条目。</p>');
        if (latest.status === 'calculated') {
          parts.push(`
            <form class="form" data-action="confirm-impact" data-assessment="${esc(latest.id)}">
              <div class="field"><label>确认说明</label><input name="note" maxlength="2000"></div>
              <div class="actions"><button type="submit" class="primary">确认影响清单</button></div>
            </form>`);
        }
        if (latest.items.length) {
          parts.push(`
            <h3>人工改判</h3>
            <form class="form" data-action="override-impact" data-assessment="${esc(latest.id)}">
              <div class="field"><label>条目</label><select name="item_id">${latest.items.map((item) => `<option value="${esc(item.id)}">${esc(item.target_type)} · ${esc(item.target_id)}（${esc(CLASS_LABEL[item.classification] || item.classification)}）</option>`).join('')}</select></div>
              <div class="field"><label>改判为</label><select name="classification"><option value="recompute">需重算</option><option value="review">需复核</option><option value="valid">仍有效</option></select></div>
              <div class="field"><label>说明 *</label><input name="note" required maxlength="2000"></div>
              <div class="actions"><button type="submit">提交改判</button></div>
            </form>`);
        }
      }
      parts.push(`
        <h3>计算影响</h3>
        <form class="form" data-action="compute-impact" data-change="${esc(id)}">
          <div class="field"><label>字段差异 JSON</label><textarea name="field_diff" placeholder='{"target_min":{"old":4.0,"new":4.5,"unit":"GHz"}}'></textarea></div>
          <div class="actions"><button type="submit" class="primary">计算影响</button></div>
        </form>`);
      $('change-detail').innerHTML = parts.join('');
    } catch (error) {
      if (seq !== renderSeq.change) return;
      $('change-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function showNewChangeForm() {
    $('new-change-form').innerHTML = `
      <form class="form" id="create-change-form">
        <div class="field"><label>变更类型 *</label><select name="change_type">
          <option value="requirement">需求</option><option value="drawing">图纸</option>
          <option value="design_delivery">设计交付</option><option value="parameter">参数</option>
          <option value="test_timing">测试时序</option><option value="other">其他</option>
        </select></div>
        <div class="field"><label>实体类型 *</label><select name="entity_type">
          <option value="requirement">需求</option><option value="drawing">图纸</option>
          <option value="design_delivery">设计交付</option><option value="parameter">参数</option>
          <option value="model_contract">模型合同</option><option value="test_recipe">测试配方</option>
          <option value="measurement_run">测次</option><option value="object">工程对象</option>
        </select></div>
        <div class="field"><label>实体 ID *</label><input name="entity_id" required maxlength="80"></div>
        <div class="field"><label>基线修订</label><input name="base_revision_id" maxlength="80"></div>
        <div class="field"><label>范围 *</label><input name="scope" required maxlength="120" value="*"></div>
        <div class="field"><label>原因 *</label><textarea name="reason" required maxlength="4000"></textarea></div>
        <div class="actions"><button type="submit" class="primary">创建变更单</button><button type="button" data-cancel-impact>取消</button></div>
      </form>`;
  }

  async function handleImpactSubmit(event) {
    const form = event.target;
    const action = form.dataset.action || form.id;
    if (!['create-change-form', 'compute-impact', 'confirm-impact', 'override-impact'].includes(action)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      if (action === 'create-change-form') {
        const values = Object.fromEntries(new FormData(form).entries());
        if (!values.base_revision_id) delete values.base_revision_id;
        const created = await apiPost('/change-requests', { ...values, project_id: state.project });
        $('new-change-form').innerHTML = '';
        state.selectedChange = created.id;
        await loadImpact();
        toast('变更单已创建。');
      } else if (action === 'compute-impact') {
        const raw = form.elements.field_diff.value.trim();
        let fieldDiff;
        try {
          fieldDiff = raw ? JSON.parse(raw) : {};
        } catch {
          throw new Error('字段差异必须是合法 JSON');
        }
        await apiPost(`/change-requests/${encodeURIComponent(form.dataset.change)}/impact`, { field_diff: fieldDiff });
        await loadImpact();
        toast('影响清单已计算。');
      } else if (action === 'confirm-impact') {
        await apiPost(`/impact-assessments/${encodeURIComponent(form.dataset.assessment)}/confirm`, {
          note: form.elements.note.value
        });
        await loadImpact();
        toast('影响清单已确认。');
      } else if (action === 'override-impact') {
        await apiPost(
          `/impact-items/${encodeURIComponent(form.elements.item_id.value)}/override`,
          {
            classification: form.elements.classification.value,
            note: form.elements.note.value
          }
        );
        await loadImpact();
        toast('影响条目已改判。');
      }
    } catch (error) {
      if (submit) submit.disabled = false;
      toast(error.message, true);
    }
  }

  async function loadAudit() {
    $('coverage-result').replaceChildren();
    const form = $('audit-filter-form');
    const params = new URLSearchParams();
    ['action', 'entity_type', 'entity_id', 'limit'].forEach((key) => {
      const value = (form.elements[key]?.value || '').trim();
      if (value) params.set(key, value);
    });
    const query = params.toString();
    const data = await api(`/audit-events${query ? `?${query}` : ''}`);
    const events = data.items || [];
    $('audit-count').textContent = `${events.length} 条`;
    $('audit-list').innerHTML = events.length
      ? events.map((item) => `
        <div class="item">
          <strong>${esc(item.action)}</strong>
          <small>${esc(item.occurred_at)} · ${esc(item.entity_type || '—')}/${esc(item.entity_id || '—')} · ${esc(item.actor_id || '—')} · ${esc(item.result)}</small>
          ${item.reason ? `<div class="muted">${esc(item.reason)}</div>` : ''}
        </div>`).join('')
      : '<p class="empty">暂无审计事件。</p>';
  }

  async function loadJobs() {
    const data = await api('/jobs');
    state.jobs = data.items || [];
    $('job-count').textContent = `${state.jobs.length} 个`;
    $('job-list').innerHTML = state.jobs.length
      ? state.jobs.map((item) => `
        <button type="button" class="item ${state.selectedJob === item.id ? 'selected' : ''}" data-job="${esc(item.id)}">
          <strong>${esc(item.type)} · <code>${esc(item.id)}</code></strong>
          <small><span class="badge ${item.status === 'completed' ? 'green' : item.status === 'failed' ? 'red' : 'orange'}">${esc(item.status)}</span> ${esc(item.created_at)}</small>
        </button>`).join('')
      : '<p class="empty">暂无作业。</p>';
  }

  async function showJob(id) {
    state.selectedJob = id;
    document.querySelectorAll('[data-job]').forEach((node) => {
      node.classList.toggle('selected', node.dataset.job === id);
    });
    try {
      const [job, events] = await Promise.all([
        api(`/jobs/${encodeURIComponent(id)}`),
        api(`/jobs/${encodeURIComponent(id)}/events`)
      ]);
      const eventItems = events.items || [];
      const parts = [];
      parts.push(`<div class="row"><strong>${esc(job.type)} · <code>${esc(job.id)}</code></strong><span class="badge ${job.status === 'completed' ? 'green' : job.status === 'failed' ? 'red' : 'orange'}">${esc(job.status)}</span></div>`);
      parts.push(`<div class="row"><span>项目 / 工具</span><span>${esc(job.project_id)} · ${esc(job.tool_id || '—')}</span></div>`);
      parts.push(`<div class="row"><span>输入摘要</span><code>${esc(job.input_sha256 || '—')}</code></div>`);
      parts.push(`<div class="row"><span>错误</span><span>${esc(job.error_code || '—')} ${esc(job.error_message || '')}</span></div>`);
      parts.push(`<div class="row"><span>创建 / 开始 / 完成</span><span>${esc(job.created_at)} · ${esc(job.started_at || '—')} · ${esc(job.finished_at || '—')}</span></div>`);
      const actions = [];
      if (['queued', 'running', 'blocked'].includes(job.status)) {
        actions.push(`<button type="button" data-action="cancel-job" data-job="${esc(job.id)}">取消作业</button>`);
      }
      if (['failed', 'blocked'].includes(job.status)) {
        actions.push(`<button type="button" data-action="retry-job" data-job="${esc(job.id)}">重试作业</button>`);
      }
      if (actions.length) {
        parts.push(`<div class="actions">${actions.join('')}</div>`);
      }
      parts.push(`<h3>事件 (${eventItems.length})</h3>`);
      parts.push(eventItems.length
        ? `<ul>${eventItems.map((item) => `
          <li><code>${esc(item.action)}</code> · ${esc(item.occurred_at)} · ${esc(item.actor_id || '—')}${item.reason ? ` · ${esc(item.reason)}` : ''}</li>`).join('')}</ul>`
        : '<p class="muted">暂无事件。</p>');
      parts.push(`<h3>参数</h3><pre>${esc(JSON.stringify(job.parameters || {}, null, 2))}</pre>`);
      $('job-detail').innerHTML = parts.join('');
    } catch (error) {
      $('job-detail').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      toast(error.message, true);
    }
  }

  async function handleJobClick(event) {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (!['cancel-job', 'retry-job'].includes(action)) return;
    try {
      if (action === 'cancel-job') {
        await apiPost(`/jobs/${encodeURIComponent(button.dataset.job)}/cancel`);
        state.selectedJob = button.dataset.job;
        await loadJobs();
        await showJob(button.dataset.job);
        toast('作业已取消。');
      } else {
        const created = await apiPost(`/jobs/${encodeURIComponent(button.dataset.job)}/retry`);
        state.selectedJob = created.id;
        await loadJobs();
        await showJob(created.id);
        toast('已创建重试作业。');
      }
    } catch (error) {
      toast(error.message, true);
    }
  }

  document.querySelector('.tabs').addEventListener('click', async (event) => {
    const button = event.target.closest('[data-view]');
    if (!button) return;
    setView(button.dataset.view);
    await refresh();
  });

  $('overview-topology').addEventListener('click', async (event) => {
    const node = event.target.closest('[data-object]');
    if (!node) return;
    setView('objects');
    await loadObjects();
    await showTrace(node.dataset.object);
  });
  $('overview-drawings').addEventListener('click', async (event) => {
    const card = event.target.closest('[data-overview-drawing]');
    if (!card) return;
    state.selectedDrawing = card.dataset.overviewDrawing;
    setView('drawings');
    await loadDrawings();
    document.getElementById('drawing-detail').scrollIntoView({
      block: 'start',
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'auto'
        : 'smooth'
    });
  });
  $('overview-flow').addEventListener('click', async (event) => {
    const step = event.target.closest('[data-overview-view]');
    if (!step) return;
    setView(step.dataset.overviewView);
    await refresh();
  });

  document.getElementById('object-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-object]');
    if (button) showTrace(button.dataset.object);
  });
  $('trace').addEventListener('submit', handleObjectDetailSubmit);
  document.getElementById('drawing-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-drawing]');
    if (button) showDrawing(button.dataset.drawing);
  });
  document.getElementById('drawing-gallery').addEventListener('click', (event) => {
    const card = event.target.closest('[data-drawing]');
    if (!card) return;
    showDrawing(card.dataset.drawing);
    document.getElementById('drawing-detail').scrollIntoView({
      block: 'start',
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'auto'
        : 'smooth'
    });
  });
  document.getElementById('measurement-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-measurement]');
    if (button) showMeasurement(button.dataset.measurement);
  });
  $('new-object').addEventListener('click', () => {
    if ($('new-object-form').innerHTML.trim()) {
      $('new-object-form').innerHTML = '';
    } else {
      showNewObjectForm();
    }
  });
  $('new-object-form').addEventListener('submit', handleNewObject);
  $('new-object-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-object]')) $('new-object-form').innerHTML = '';
  });
  $('new-definition').addEventListener('click', () => {
    if ($('new-definition-form').innerHTML.trim()) {
      $('new-definition-form').innerHTML = '';
    } else {
      showNewDefinitionForm();
    }
  });
  $('new-definition-form').addEventListener('submit', handleMasterSubmit);
  $('definition-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-definition]');
    if (button) showDefinition(button.dataset.definition);
  });
  document.getElementById('requirement-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-requirement]');
    if (button) showRequirement(button.dataset.requirement);
  });
  document.getElementById('configuration-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-configuration]');
    if (button) showConfiguration(button.dataset.configuration);
  });
  $('new-requirement').addEventListener('click', () => {
    if ($('new-requirement-form').innerHTML.trim()) {
      $('new-requirement-form').innerHTML = '';
    } else {
      showNewRequirementForm();
    }
  });
  $('new-configuration').addEventListener('click', () => {
    if ($('new-configuration-form').innerHTML.trim()) {
      $('new-configuration-form').innerHTML = '';
    } else {
      showNewConfigurationForm();
    }
  });
  $('new-requirement-form').addEventListener('submit', handleMasterSubmit);
  $('new-configuration-form').addEventListener('submit', handleMasterSubmit);
  $('requirement-detail').addEventListener('submit', handleMasterSubmit);
  $('bom-detail').addEventListener('submit', handleMasterSubmit);
  $('bom-detail').addEventListener('click', event => {
    const review = event.target.closest('[data-retire]');
    const link = event.target.closest('[data-related-configuration]');
    if (review) previewReplacement(review);
    if (link) showConfiguration(link.dataset.relatedConfiguration);
    if (event.target.closest('[data-close-preview]')) $('bom-preview').innerHTML = '';
  });
  document.querySelectorAll('#new-requirement-form, #new-configuration-form, #new-definition-form').forEach((node) => {
    node.addEventListener('click', (event) => {
      if (event.target.closest('[data-cancel-master]')) node.innerHTML = '';
    });
  });
  document.getElementById('change-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-change]');
    if (button) showChange(button.dataset.change);
  });
  $('new-change').addEventListener('click', () => {
    if ($('new-change-form').innerHTML.trim()) {
      $('new-change-form').innerHTML = '';
    } else {
      showNewChangeForm();
    }
  });
  $('new-change-form').addEventListener('submit', handleImpactSubmit);
  $('new-change-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-impact]')) $('new-change-form').innerHTML = '';
  });
  $('change-detail').addEventListener('submit', handleImpactSubmit);
  document.getElementById('benchmark-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-benchmark]');
    if (button) showBenchmark(button.dataset.benchmark);
  });
  $('new-benchmark').addEventListener('click', () => {
    if ($('new-benchmark-form').innerHTML.trim()) {
      $('new-benchmark-form').innerHTML = '';
    } else {
      showNewBenchmarkForm();
    }
  });
  $('new-benchmark-form').addEventListener('submit', handleBenchmarkSubmit);
  $('new-benchmark-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-benchmark]')) $('new-benchmark-form').innerHTML = '';
  });
  $('benchmark-detail').addEventListener('submit', handleBenchmarkSubmit);
  $('benchmark-detail').addEventListener('click', handleBenchmarkClick);

  document.getElementById('parameter-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-parameter]');
    if (button) showParameter(button.dataset.parameter);
  });
  $('new-parameter').addEventListener('click', () => {
    if ($('new-parameter-form').innerHTML.trim()) {
      $('new-parameter-form').innerHTML = '';
    } else {
      showNewParameterForm();
    }
  });
  $('new-parameter-form').addEventListener('submit', handleParameterSubmit);
  $('new-parameter-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-parameter]')) $('new-parameter-form').innerHTML = '';
  });
  $('parameter-detail').addEventListener('submit', handleParameterSubmit);
  $('parameter-detail').addEventListener('click', handleParameterClick);

  document.getElementById('measurement-detail').addEventListener('submit', handleMeasurementSubmit);
  document.getElementById('measurement-detail').addEventListener('click', handleMeasurementClick);
  document.getElementById('job-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-job]');
    if (button) showJob(button.dataset.job);
  });
  $('job-detail').addEventListener('click', handleJobClick);
  $('recover-jobs').addEventListener('click', async () => {
    try {
      const result = await apiPost('/jobs/recover-stale');
      await loadJobs();
      toast(`已恢复 ${result.count} 个超时作业。`);
    } catch (error) {
      toast(error.message, true);
    }
  });

  document.getElementById('port-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-port]');
    if (button) showPort(button.dataset.port);
  });
  $('new-port').addEventListener('click', () => {
    if ($('new-port-form').innerHTML.trim()) {
      $('new-port-form').innerHTML = '';
    } else {
      showNewPortForm();
    }
  });
  $('new-port-form').addEventListener('submit', handleInterfaceSubmit);
  $('new-port-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-port]')) $('new-port-form').innerHTML = '';
  });
  $('port-detail').addEventListener('submit', handleInterfaceSubmit);
  $('port-detail').addEventListener('click', handleInterfaceClick);

  document.getElementById('contract-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-contract]');
    if (button) showContract(button.dataset.contract);
  });
  $('new-contract').addEventListener('click', () => {
    if ($('new-contract-form').innerHTML.trim()) {
      $('new-contract-form').innerHTML = '';
    } else {
      showNewContractForm();
    }
  });
  $('new-contract-form').addEventListener('submit', handleModelSubmit);
  $('new-contract-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-contract]')) $('new-contract-form').innerHTML = '';
  });
  $('contract-detail').addEventListener('submit', handleModelSubmit);
  $('contract-detail').addEventListener('click', handleModelClick);

  $('edit-entry').onclick = () => edits.open();
  $('dd-edit').onclick = () => {
    drafts.reset();
    edits.open();
  };
  for (const id of ['new-drawing','draft-entry']) {
    $(id).addEventListener('click', () => showNewDrawingForm());
  }
  $('new-drawing-form').addEventListener('submit', handleNewDrawing);
  $('new-drawing-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-drawing]')) {
      drafts.reset();
    }
  });
  $('drawing-detail').addEventListener('submit', handleDrawingSubmit);
  $('drawing-detail').addEventListener('click', handleDrawingClick);
  $('drawing-detail').addEventListener('click', event => {
    const source = event.target.closest('[data-edit-source]');
    if (source) return edits.open(source.dataset.editSource, source.hasAttribute('data-edit-visible') ? Number($('sheet-page')?.value) || null : null);
    const button = event.target.closest('[data-draft-reuse]');
    if (button) showNewDrawingForm(null, button.dataset.draftReuse);
  });

  document.getElementById('recipe-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-recipe]');
    if (button) showRecipe(button.dataset.recipe);
  });
  $('new-recipe').addEventListener('click', () => {
    if ($('new-recipe-form').innerHTML.trim()) {
      $('new-recipe-form').innerHTML = '';
    } else {
      showNewRecipeForm();
    }
  });
  $('new-recipe-form').addEventListener('submit', handleRecipeSubmit);
  $('new-recipe-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-recipe]')) $('new-recipe-form').innerHTML = '';
  });
  $('recipe-detail').addEventListener('submit', handleRecipeSubmit);

  document.getElementById('delivery-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-delivery]');
    if (button) showDelivery(button.dataset.delivery);
  });
  $('new-delivery').addEventListener('click', () => {
    if ($('new-delivery-form').innerHTML.trim()) {
      $('new-delivery-form').innerHTML = '';
    } else {
      showNewDeliveryForm();
    }
  });
  $('new-delivery-form').addEventListener('submit', handleDeliverySubmit);
  $('new-delivery-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-delivery]')) $('new-delivery-form').innerHTML = '';
  });
  $('delivery-detail').addEventListener('submit', handleDeliverySubmit);
  $('delivery-detail').addEventListener('click', handleDeliveryClick);

  document.getElementById('simulation-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-simulation]');
    if (button) showSimulation(button.dataset.simulation);
  });
  $('new-simulation').addEventListener('click', () => {
    if ($('new-simulation-form').innerHTML.trim()) {
      $('new-simulation-form').innerHTML = '';
    } else {
      showNewSimulationForm();
    }
  });
  $('new-simulation-form').addEventListener('submit', handleSimulationSubmit);
  $('new-simulation-form').addEventListener('click', (event) => {
    if (event.target.closest('[data-cancel-simulation]')) $('new-simulation-form').innerHTML = '';
  });

  $('audit-filter-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      await loadAudit();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $('coverage-check').addEventListener('click', async () => {
    try {
      const project = state.project;
      $('coverage-result').textContent = '正在核对图纸与仿真运行…';
      const data = await api(`/provenance/coverage?project_id=${encodeURIComponent(project)}`);
      if (project !== state.project || state.view !== 'audit') return;
      const missing = (data.items || []).filter((item) => !item.complete);
      const drawings = data.total > 0 && Number.isFinite(data.coverage)
        ? `${data.covered}/${data.total} 完整 · 覆盖 ${(data.coverage * 100).toFixed(1)}%`
        : '暂无发布 · N/A';
      const runs = data.simulation_runs || {};
      const labels = {source_file:'图源文件或摘要', pdf_file:'PDF 文件或摘要', approval:'签认',
        baseline_source:'基线对应修订', input_snapshot:'输入快照', solver_version:'求解器版本', result:'计算结果'};
      const omissions = items => items.length
        ? `<ul>${items.map(item => `<li><code>${esc(item.release_id || item.run_id)}</code> 缺 ${esc(item.missing.map(k => labels[k] || k).join('、'))}</li>`).join('')}</ul>` : '';
      $('coverage-result').innerHTML = `
        <div class="row"><span>已发布图纸</span><span>${esc(drawings)}</span></div>
        ${omissions(missing)}
        <div class="row"><span>已发布场报告</span><span>${runs.publication_total && Number.isFinite(runs.publication_coverage)
          ? esc(runs.publication_covered+'/'+runs.publication_total+' 完整 · 覆盖 '+(100*runs.publication_coverage).toFixed(1)+'%')
          : '暂无发布 · N/A'}</span></div>
        ${(runs.publication_issues||[]).map(r=>'<div>'+esc(r.id)+' · '+esc(r.reason)+'</div>').join('')}
        <div class="muted">已完成仿真 ${esc(runs.total ?? 0)} 条，缺少运行证据 ${esc(runs.missing ?? 0)} 条。已排除演示发布 ${esc(data.excluded?.length ?? 0)} 条、占位仿真 ${esc(runs.excluded ?? 0)} 条。</div>
        ${omissions(runs.issues || [])}`;
    } catch (error) {
      $('coverage-result').textContent = '未能核对来源，请检查权限或稍后重试。';
      toast(error.message, true);
    }
  });

  $('login-toggle').addEventListener('click', () => {
    $('login-form').hidden = !$('login-form').hidden;
    if (!$('login-form').hidden) $('login-username').focus();
  });
  $('login-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const username = $('login-username').value.trim();
    const password = $('login-password').value;
    if (!username || !password) {
      toast('请输入用户名和密码。', true);
      return;
    }
    try {
      const data = await apiPost('/auth/login', { username, password });
      $('token').value = data.access_token;
      $('login-form').hidden = true;
      $('login-password').value = '';
      toast(`已登录：${data.principal_id}（${data.roles.join('、') || '无角色'}）`);
      await refresh();
    } catch (error) {
      toast(error.message, true);
    }
  });

  $('refresh').addEventListener('click', refresh);
  $('project').addEventListener('change', refresh);
  $('token').addEventListener('change', refresh);

  $('project').value = state.project;
  $('token').value = state.token;
  const spectroscopy = window.createSpectroscopyIntake({
    state, api, apiPost, apiUpload, esc, toast,
    async imported(id) {
      state.selectedMeasurement = id;
      await loadMeasurements();
      await showMeasurement(id);
      if (state.view === 'measurements') $('measurement-detail').scrollIntoView({ block: 'start' });
    }
  });
  async function openEngineeringTarget(kind, id) {
      if (kind === 'newDrawing' || kind === 'newDelivery') {
        const drawing = kind === 'newDrawing';
        const view = drawing ? 'drawings' : 'deliveries';
        setView(view);
        await (drawing ? loadDrawings() : loadDeliveries());
        if (state.view !== view) return;
        if (drawing) return showNewDrawingForm(id);
        const formId = 'create-delivery-form';
        if (!$(formId)) {
          await showNewDeliveryForm();
          if (state.view !== view || !$(formId)) return;
          $(formId).elements.object_id.value = id;
        } else if ($(formId).elements.object_id.value !== id) {
          toast('已有其他对象的未提交表单，请核对所属对象。', true);
        }
        $(formId).scrollIntoView({block: 'center'});
        return;
      }
      if (kind === 'measurements') {
        setView(kind);
        await loadMeasurements();
        return;
      }
      if (kind === 'drawing') {
        sheets.clearRoute();
        state.selectedDrawing = id;
        setView('drawings');
        await loadDrawings();
        if (state.view === 'drawings') $('drawing-detail').scrollIntoView({ block: 'start' });
        return;
      }
      if (kind === 'recipe') {
        state.selectedRecipe = id;
        setView('recipes');
        await loadRecipes();
        if (state.view === 'recipes') $('recipe-detail').scrollIntoView({ block: 'start' });
        return;
      }
      if (kind === 'interfaces') {
        setView('interfaces');
        await loadInterfaces();
        return;
      }
      if (kind === 'intake') {
        setView('measurements');
        await loadMeasurements(id);
        if (state.view === 'measurements') $('sp-intake').scrollIntoView({ block: 'start' });
        return;
      }
      const targets = {
        change: ['impact', 'selectedChange', loadImpact, 'change-detail'],
        port: ['interfaces', 'selectedPort', loadInterfaces, 'port-detail'],
        contract: ['models', 'selectedContract', loadModels, 'contract-detail'],
        delivery: ['deliveries', 'selectedDelivery', loadDeliveries, 'delivery-detail'],
        simulation: ['simulations', 'selectedSimulation', loadSimulations, 'simulation-detail'],
        requirement: ['master', 'selectedRequirement', loadMaster, 'requirement-detail'],
        parameter: ['parameters', 'selectedParameter', loadParameters, 'parameter-detail'],
        measurement: ['measurements', 'selectedMeasurement', loadMeasurements, 'measurement-detail'],
      };
      if (kind === 'upload') {
        setView('deliveries');
        await Promise.all([loadDeliveries(), loadObjects()]);
        if (state.view !== 'deliveries') return;
        if (!$('create-delivery-form')) {
          await showNewDeliveryForm();
          $('create-delivery-form').elements.object_id.value = 'OBJ-CHIP';
        }
        $('create-delivery-form').elements.name.focus();
        return;
      }
      if (!Object.hasOwn(targets, kind)) return;
      const [view, selection, load, detail] = targets[kind];
      state[selection] = id;
      setView(view);
      await load();
      if (kind === 'measurement') await showMeasurement(id);
      if (state.view === view) $(detail)?.scrollIntoView({ block: 'start' });
  }
  const device = window.createDeviceView({
    state, api, apiPost, apiDelete, fetchResponse, esc, toast, openTarget: openEngineeringTarget
  });
  const sheets = window.createDrawingSheets({
    state, api, fetchResponse, esc, toast, deviceLinks: device.links,
    async openTarget({ sheetObject, sheetDrawing, sheetRecipe }) {
      if (sheetObject) {
        setView('objects');
        await loadObjects();
        await showTrace(sheetObject);
        $('trace').scrollIntoView({ block: 'start' });
      } else if (sheetDrawing) {
        sheets.clearRoute();
        state.selectedDrawing = sheetDrawing;
        setView('drawings');
        await loadDrawings();
        $('drawing-detail').scrollIntoView({ block: 'start' });
      } else if (sheetRecipe) {
        state.selectedRecipe = sheetRecipe;
        setView('recipes');
        await loadRecipes();
        $('recipe-detail').scrollIntoView({ block: 'start' });
      }
    }
  });
  const guide = window.createDrawingGuide({api,fetchResponse,esc,toast});
  const drawingTools = {
    state, api, apiPost, apiUpload, fetchResponse, esc, toast,
    async saved(id) {
      sheets.clearRoute();
      await reloadDrawing(id);
      if (state.view !== 'drawings' || state.selectedDrawing !== id) return;
      $('drawing-detail').scrollIntoView({block:'start'});
      toast('已保存 CAD 候选修订，等待人工核验。');
    }
  };
  const drafts = window.createDrawingDrafts(drawingTools);
  const edits = window.createDrawingEdits(drawingTools);
  const objectSpace = window.createObjectSpace({
    state, api, apiPost, fetchResponse, esc, toast, device, sheets, guide, orderedObjectTree,
    openTarget: openEngineeringTarget,
  });
  const refreshRabi = window.createRabiView({
    fetchResponse, esc, toast,
    async traceObject(id) {
      setView('objects');
      await loadObjects();
      await showTrace(id);
    },
  });
  function route() {
    const next = objectSpace.routed() ? 'objects' : device.routed() ? 'device' :
      sheets.routedPage() || location.hash === '#drawings' || drafts.route() || edits.route() ? 'drawings' :
      location.hash === '#rabi' ? 'rabi' : 'overview';
    if ($('drawing-studio').open) drafts.reset(true);
    if ($('de-studio').open) edits.reset(true);
    setView(next);
    refresh();
    if (next === 'rabi' || next === 'device') window.scrollTo(0, 0);
  }
  window.addEventListener('hashchange', route);
  api('/health').then(info => {
    state.previewCopy = !!info.preview_copy;
    $('preview-scope').hidden = !state.previewCopy;
  }).catch(() => {});
  route();
})();
