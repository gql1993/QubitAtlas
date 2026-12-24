/* Revision-scoped material register. Catalogues are read-only. Corrections append events. */
'use strict';
window.createObjectMaterials = function createObjectMaterials({apiPost, api, esc, toast}) {
  const inspections = {unverified:'未核验', pending:'待检', received:'已收检验记录', failed:'检验异常'};
  const actions = {add:'登记', correct:'更正', withdraw:'撤回'};
  const states = {current:'现行', candidate:'候选 · 待核验', rejected:'已退回', superseded:'历史'};
  const names = {add:'登记材料', correct:'更正材料记录', withdraw:'撤回材料记录'};
  const operations = {add:'保存登记', correct:'保存更正', withdraw:'确认撤回'};
  const endpoint = c => `/objects/${encodeURIComponent(c.object.id)}/materials`;
  const list = values => Array.isArray(values) ? values : [];
  const val = (v, fallback='—') => esc(v == null || v === '' ? fallback : v);
  const options = (values, selected) => values.map(([value, label]) =>
    `<option value="${esc(value)}"${value === selected ? ' selected' : ''}>${esc(label)}</option>`).join('');
  const stamp = value => {
    const time = new Date(value);
    return Number.isFinite(time.getTime()) ? time.toLocaleString('zh-CN', {hour12:false}) : '时间未记录';
  };
  const revisionName = (c, id) => {
    const rev = c.revisions.find(r => r.id === id);
    return rev ? `修订 ${rev.revision_no} · ${states[rev.status] || rev.status}` : id || '暂无修订';
  };
  let current = null;
  let serial = 0;
  const root = () => document.getElementById('om-root');
  const live = c => c && c === current && root()?.dataset.omSession === c.session;
  const dialog = () => document.getElementById('om-dialog');
  const form = () => document.getElementById('om-form');
  const snapshot = node => JSON.stringify(Array.from(new FormData(node)));
  const dirty = c => live(c) && dialog()?.open && form() && c.initial !== snapshot(form());

  function reset() {
    if (live(current) && dialog()?.open) dialog().close();
    current = null;
  }

  function evidence(item) {
    const status = item.inspection_status;
    const tone = status === 'failed' ? 'danger' : status === 'pending' ? 'waiting' : 'neutral';
    return `<span class="om-badge ${tone}">${esc(inspections[status] || '未核验')}</span>`;
  }

  function facts(row) {
    const fields = [
      ['材料', row.material], ['规格号', row.spec_no], ['牌号 / 纯度',row.grade],
      ['层序',row.layer_order], ['使用部位',row.position], ['实际批号',row.batch_no],
      ['工艺号',row.process_no], ['工艺说明',row.process], ['见证片',row.witness],
      ['样品序列号',row.sample_serial], ['样品 ID',row.sample_id], ['检验状态',inspections[row.inspection_status]],
      ['来源 / 检验依据',row.source], ['备注',row.note], ['更正或撤回依据',row.reason],
      ['对象修订',row.revision_id], ['记录 ID',row.id], ['上一条记录',row.supersedes_id],
    ];
    return `<dl class="om-facts">${fields.filter(([,v]) => v != null && v !== '').map(([key,v]) =>
      `<div><dt>${esc(key)}</dt><dd>${val(v)}</dd></div>`).join('')}</dl>`;
  }

  function item(row, editable) {
    const layer = row.layer_order == null ? '' : `层序 ${row.layer_order}`;
    return `<article class="om-item">
      <div class="om-line">
        <div><strong>${val(row.material)}${row.grade ? ' · '+esc(row.grade) : ''}</strong>
          <small>${val(row.spec_no,'未编号')}</small></div>
        <div><span>${val([layer,row.position].filter(Boolean).join(' · '),'部位未填')}</span>
          <small class="om-clamp">${val(row.process_no || row.process,'工艺未填')}</small></div>
        <div><span>${row.batch_no ? '批号 '+esc(row.batch_no) : '批号未填'}</span>
          <small>${row.sample_serial ? '样品 '+esc(row.sample_serial) : '未关联样品'}</small></div>
        ${evidence(row)}
        ${editable ? `<div class="om-buttons">
          <button type="button" data-om-action="correct" data-id="${esc(row.id)}">更正</button>
          <button type="button" data-om-action="withdraw" data-id="${esc(row.id)}">撤回</button>
        </div>` : ''}
      </div>
      <details><summary>记录详情 · ${val(row.actor_id)} · ${stamp(row.created_at)}</summary>${facts(row)}</details>
    </article>`;
  }

  function history(c) {
    const events = list(c.data.history);
    if (!events.length) return '';
    return `<details id="om-history">
      <summary>全部修订的操作记录（${events.length}）</summary>
      ${events.map(row => `<details class="om-event">
        <summary>${esc(revisionName(c,row.revision_id))} · ${esc(actions[row.action])} · ${val(row.material)}
          ${row.status==='superseded' ? ' · 已被后续记录替代' : ''}
          <small>${val(row.actor_id)} · ${stamp(row.created_at)}</small></summary>
        ${row.reason ? `<p>${esc(row.reason)}</p>` : ''}${facts(row)}
      </details>`).join('')}
    </details>`;
  }

  function content(c) {
    const data = c.data;
    const rows = list(data.items);
    const revision = c.revisions.find(r => r.id === data.revision_id);
    const available = [...c.revisions].sort((a,b) => b.revision_no-a.revision_no);
    if (data.revision_id && !revision) available.unshift({id:data.revision_id});
    const editable = Boolean(data.can_edit && data.revision_id);
    const reason = !data.revision_id ? '当前对象还没有可绑定的修订。' :
      !editable ? '此修订或当前账号仅可查阅。' : revision?.status === 'candidate' ? '候选修订尚未核验。' : '';
    return `<div class="om-head"><div><h3>材料与工艺 <span>${rows.length} 条</span></h3></div>
      <div class="om-tools">
        ${available.length ? `<select id="om-revision" aria-label="材料所属对象修订">${
          options(available.map(r => [r.id,revisionName(c,r.id)]),data.revision_id)}</select>` : ''}
        ${editable ? '<button type="button" id="om-add" data-om-action="add" class="primary">＋ 登记材料</button>' : ''}
      </div></div>
      <p class="om-hint">${esc(reason)}材料登记和检验记录接收均不代表质量放行。</p>
      <p id="om-load-message" role="status" hidden></p>
      ${rows.length ? rows.map(row => item(row,editable)).join('') :
        `<div class="om-empty"><strong>本修订暂无有效材料记录</strong>
          ${editable ? '<small>可先登记材料及使用部位，到料后再补充批号、样品和检验依据。</small>' : ''}
        </div>`}
      ${history(c)}`;
  }

  function render({object, data, revisions, reload}) {
    reset();
    if (!data || !object || data.object_id !== object.id || !Array.isArray(data.items)) {
      return '<section id="om-root"><p role="status">材料记录暂不可用，请重新加载对象。</p></section>';
    }
    const c = current = {object, data, revisions:list(revisions), reload, session:String(++serial),
      ticket:0, loading:false, saving:false, initial:null};
    return `<section id="om-root" data-om-session="${c.session}" aria-label="材料与工艺">
      <div id="om-content">${content(c)}</div>
      <dialog id="om-dialog" aria-labelledby="om-dialog-heading"></dialog>
    </section>`;
  }

  async function changeRevision(c, id) {
    if (!live(c) || dialog().open || !id) return;
    const ticket = ++c.ticket;
    c.loading = true;
    const host = root().querySelector('#om-content');
    host.setAttribute('aria-busy','true');
    host.querySelectorAll('button').forEach(btn => {btn.disabled = true;});
    const msg = host.querySelector('#om-load-message');
    msg.hidden = false;
    msg.textContent = '正在读取所选修订…';
    try {
      const data = await api(`${endpoint(c)}?revision_id=${encodeURIComponent(id)}&project_id=${encodeURIComponent(c.data.project_id)}`);
      if (!live(c) || ticket !== c.ticket) return;
      if (data.object_id !== c.object.id || data.project_id !== c.data.project_id || data.revision_id !== id) {
        throw new Error('返回的对象与修订不匹配，请重新加载。');
      }
      c.data = data;
      host.innerHTML = content(c);
    } catch (error) {
      if (!live(c) || ticket !== c.ticket) return;
      host.querySelector('#om-revision').value = c.data.revision_id || '';
      msg.textContent = '修订读取失败，仍显示原记录。'+error.message;
      host.querySelectorAll('button').forEach(btn => {btn.disabled = false;});
    } finally {
      if (live(c) && ticket === c.ticket) {
        c.loading = false;
        host.removeAttribute('aria-busy');
      }
    }
  }

  function editor(c,row) {
    const data = c.data;
    const specs = list(data.specifications).filter(it => it.spec_no);
    const processes = list(data.processes).filter(it => it.process_no);
    const samples = list(data.samples);
    const sampleOptions = samples.map(s => [s.id,`${s.serial_number} · ${s.object_id}`]);
    if (row.sample_id && !samples.some(s=>s.id===row.sample_id)) {
      sampleOptions.push([row.sample_id, '原样品已不可用，请重新选择']);
    }
    const input = (name,title,max,extra='') => `<label>${title}
      <input name="${name}" value="${esc(row[name] ?? '')}" maxlength="${max}" ${extra}></label>`;
    const area = (name,title) => `<label>${title}
      <textarea rows="2" name="${name}" maxlength="2000">${esc(row[name] || '')}</textarea></label>`;
    return `<fieldset><legend>材料规格</legend>
      <label>复用项目规格
        <select id="om-spec-pick">${options([['','手动填写，或选择已有规格号'],
          ...specs.map(s => [s.spec_no,[s.spec_no,s.material,s.grade].filter(Boolean).join(' · ')])],row.spec_no)}</select>
      </label>
      <div class="om-grid">
        ${input('material','材料名称 *',200)}
        ${input('spec_no','规格号',120,'placeholder="可选，项目内复用"')}
        ${input('grade','牌号 / 纯度',200)}
      </div>
      <small>已有编号沿用原材料和牌号。如需更改规格，请填写新编号。</small>
    </fieldset>
    <fieldset><legend>使用部位与工艺</legend>
      <div class="om-grid">
        ${input('layer_order','层序',10,'type="number" min="0" max="2147483647" step="1" placeholder="非负整数"')}
        ${input('position','使用部位',200)}
        ${input('batch_no','实际批号',120,'list="om-lots"')}
      </div>
      <datalist id="om-lots"></datalist>
      <div class="om-grid">
        <label class="om-wide">复用项目工艺<select id="om-process-pick">${
          options([['','手动填写，或选择已有工艺号'],...processes.map(p => [p.process_no,
            p.process_no+' · '+p.process.slice(0,48)])],row.process_no)}</select></label>
        ${input('process_no','工艺号',120)}
      </div>
      ${area('process','工艺说明')}
    </fieldset>
    <fieldset><legend>样品与检验</legend>
      <div class="om-grid">
        <label>关联样品<select name="sample_id">${options([['',samples.length ? '不关联' : '暂无可用样品'],...sampleOptions],row.sample_id)}</select></label>
        ${input('witness','见证片编号',200)}
        <label>检验状态<select name="inspection_status">${
          options(Object.entries(inspections),row.inspection_status || 'unverified')}</select></label>
      </div>
      ${area('source','<span id="om-source-label">来源 / 检验依据</span>')}
      ${area('note','补充说明')}
    </fieldset>`;
  }

  function syncControls(c) {
    const f = form(), fields = f.elements;
    if (!fields.material) return;
    const spec = list(c.data.specifications).find(item => item.spec_no && item.spec_no === fields.spec_no.value.trim());
    const lots = list(c.data.batches).filter(b => spec && b.spec_id === spec.id);
    f.querySelector('#om-lots').innerHTML = lots.map(b => `<option value="${esc(b.batch_no)}"></option>`).join('');
    fields.material.required = !spec;
    fields.source.required = ['received','failed'].includes(fields.inspection_status.value);
    f.querySelector('#om-source-label').textContent = '来源 / 检验依据' + (fields.source.required ? ' *' : '');
  }

  function open(c,action,id) {
    if (!live(c) || c.loading || c.saving || dialog().open || !c.data.can_edit || !c.data.revision_id) return;
    const row = action === 'add' ? {} : c.data.items.find(item => item.id === id);
    if (!row || !Object.hasOwn(names,action)) return;
    const modal = dialog();
    const withdraw = action === 'withdraw';
    c.action = action;
    c.row = row;
    modal.innerHTML = `<form id="om-form" autocomplete="off">
      <header><h2 id="om-dialog-heading">${names[action]}</h2>
        <p>${val(c.object.name)} · ${esc(c.object.id)} · ${esc(revisionName(c,c.data.revision_id))}</p>
        <small>${val(c.data.revision_id)}</small></header>
      <div class="om-body">
        ${withdraw ? `<p class="om-warning">撤回后，本修订将不再列出这条材料记录。原值及来源保留在操作记录中。</p>
          ${facts(row)}` : editor(c,row)}
        ${action !== 'add' ? `<label>${actions[action]}原因 *
          <textarea name="reason" rows="2" required maxlength="2000" placeholder="请说明原因及依据"></textarea></label>` : ''}
      </div>
      <footer><div id="om-error" role="alert" hidden></div><div class="om-buttons">
        <button type="button" id="om-cancel" data-om-action="cancel">取消</button>
        <button type="submit" id="om-submit" class="${withdraw?'om-withdraw':'primary'}">${operations[action]}</button>
      </div></footer></form>`;
    syncControls(c);
    c.initial = snapshot(form());
    modal.oncancel = event => { event.preventDefault(); cancel(c); };
    modal.showModal();
    if (withdraw) form().elements.reason.focus();
  }

  function cancel(c) {
    if (!live(c) || c.saving || !dialog().open) return;
    if (dirty(c) && !window.confirm('材料记录尚未保存。放弃本次填写？')) return;
    dialog().close();
    dialog().replaceChildren();
    c.initial = null;
  }

  function changeField(c, node) {
    const fields = form().elements;
    if (node.id === 'om-spec-pick') {
      const s = list(c.data.specifications).find(it => it.spec_no === node.value);
      fields.spec_no.value = s?.spec_no || '';
      if (s) {
        fields.material.value = s.material;
        fields.grade.value = s.grade || '';
      }
    } else if (node.id === 'om-process-pick') {
      const p = list(c.data.processes).find(it => it.process_no === node.value);
      fields.process_no.value = p?.process_no || '';
      if (p) fields.process.value = p.process;
    } else if (node.name === 'spec_no') {
      const s = list(c.data.specifications).find(it => it.spec_no && it.spec_no === node.value.trim());
      form().querySelector('#om-spec-pick').value = s?.spec_no || '';
      if (s && !fields.material.value.trim()) {
        fields.material.value = s.material;
        if (!fields.grade.value.trim()) fields.grade.value = s.grade || '';
      }
    } else if (node.name === 'process_no') {
      const p = list(c.data.processes).find(it => it.process_no && it.process_no === node.value.trim());
      form().querySelector('#om-process-pick').value = p?.process_no || '';
      if (p && !fields.process.value.trim()) fields.process.value = p.process;
    }
    syncControls(c);
  }

  async function save(c, node) {
    if (!live(c) || c.saving || c.loading || node !== form() || !dialog().open) return;
    const error = node.querySelector('#om-error');
    const button = node.querySelector('#om-submit');
    const content = Object.fromEntries(new FormData(node));
    const problem = (text,name) => {
      error.hidden = false;
      error.textContent = text;
      if (name) node.elements[name].focus();
    };
    if (c.action !== 'add' && !content.reason.trim()) return problem('请填写变更原因。','reason');
    if (c.action !== 'withdraw') {
      if (!content.material.trim() && !content.spec_no.trim()) return problem('请填写材料名称或选择已有规格。','material');
      if (node.elements.source.required && !content.source.trim()) return problem('该状态需填写检验依据。','source');
      if (content.sample_id && !list(c.data.samples).some(s=>s.id===content.sample_id)) {
        return problem('原样品已不可用，请重新选择或明确取消关联。','sample_id');
      }
      content.layer_order = content.layer_order === '' ? null : Number(content.layer_order);
    }
    const payload = {...content, project_id:c.data.project_id, revision_id:c.data.revision_id, action:c.action};
    if (c.action !== 'add') payload.supersedes_id = c.row.id;
    error.hidden = true;
    c.saving = true;
    node.querySelector('.om-body').inert = true;
    button.disabled = true;
    button.textContent = '保存中…';
    node.querySelector('#om-cancel').disabled = true;
    try {
      await apiPost(endpoint(c),payload);
    } catch (err) {
      if (!live(c)) return;
      c.saving = false;
      node.querySelector('.om-body').inert = false;
      button.disabled = false;
      button.textContent = operations[c.action];
      node.querySelector('#om-cancel').disabled = false;
      problem(err.message || '保存失败，已保留填写内容。');
      return;
    }
    if (!live(c)) return;
    c.saving = false;
    dialog().close();
    dialog().replaceChildren();
    c.initial = null;
    toast(`材料记录已${actions[c.action]}。`);
    try {
      await c.reload();
      const next = current;
      if (live(next) && next.object.id === c.object.id && next.data.project_id === c.data.project_id &&
          next.data.revision_id !== payload.revision_id && !next.loading && !dialog().open) {
        await changeRevision(next,payload.revision_id);
      }
    } catch {
      if (live(c)) toast('记录已保存，页面刷新失败，请重新加载。',true);
    }
  }

  document.addEventListener('click', event => {
    const c = current;
    const btn = event.target.closest('#om-root [data-om-action]');
    if (!live(c) || !btn || btn.disabled) return;
    const action = btn.dataset.omAction;
    if (action === 'cancel') cancel(c);
    else open(c,action,btn.dataset.id);
  });
  document.addEventListener('change', event => {
    const c = current;
    if (!live(c) || !root().contains(event.target)) return;
    if (event.target.id === 'om-revision') changeRevision(c,event.target.value);
    else if (event.target.closest('#om-form')) changeField(c,event.target);
  });
  document.addEventListener('submit', event => {
    if (event.target.id !== 'om-form') return;
    event.preventDefault();
    save(current,event.target);
  });
  window.addEventListener('beforeunload', event => {
    if (dirty(current)) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  return {render, reset};
};
