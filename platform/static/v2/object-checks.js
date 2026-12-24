/* Object prechecks are revision-specific annotations. The API never publishes a drawing. */
'use strict';
window.createObjectChecks = function createObjectChecks({state, api, apiPost, esc, toast}) {
  const outcomes = {pass: '符合', fail: '不符合', missing: '缺依据', na: '不适用'};
  const revisionStatus = {current:'当前', superseded:'历史', candidate:'候选', rejected:'已退回'};
  const $ = id => document.getElementById('oc-' + id);
  const rows = list => Array.isArray(list) ? list : [];
  const option = (id, label, selected) =>
    '<option value="' + esc(id) + '"' + (selected === id ? ' selected' : '') + '>' + esc(label) + '</option>';
  const stamp = value => {
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN', {hour12:false}) : '时间未记录';
  };
  const endpoint = c => '/objects/' + encodeURIComponent(c.object.id) + '/drawing-checks';
  const live = c => c && current === c && c.project === state.project &&
    c.token === state.token && $('root')?.dataset.ocSession === c.session;
  let current, seq = 0;

  function reset() {
    if ($('dialog')?.open) $('dialog').close();
    current = null;
  }

  function revisionLabel(c, id) {
    const r = c.revisions.find(v => v.id === id);
    return r ? '修订 ' + r.revision_no + ' · ' + (revisionStatus[r.status] || r.status) : id || '暂无修订';
  }

  function definitions(c) {
    const list = new Map(c.checks.map(d => [d.id, d]));
    for (const item of rows(c.data?.items)) {
      if (!list.has(item.check_id)) list.set(item.check_id, item.definition || {
        id: item.check_id, item: '原检查项未收录', category:'历史', use:'历史'
      });
    }
    return Array.from(list.values());
  }

  function canEdit(c) {
    return !!c.data?.can_edit && c.data.revision_id === c.object.current_revision_id &&
      c.data.checklist_available !== false && c.checks.length > 0;
  }

  function badge(item) {
    return '<span class="oc-badge" data-result="' + esc(item?.result || 'pending') + '">' +
      esc(outcomes[item?.result] || '未检查') + '</span>';
  }

  function listHTML(c) {
    const items = new Map(rows(c.data?.items).map(entry => [entry.check_id, entry]));
    const scope = definitions(c).filter(d => !c.use || c.use === d.use);
    const remaining = scope.filter(d => !items.has(d.id) || ['fail','missing'].includes(items.get(d.id).result));
    const shown = c.outstanding ? remaining : scope;
    const complete = scope.filter(d => items.has(d.id)).length;
    return '<div class="oc-counts" aria-live="polite"><span>已记录 <b>' + complete + ' / ' + scope.length +
      '</b></span><span>待处理 <b>' + remaining.length + '</b></span></div>' +
      (shown.length ? '<div class="oc-list" id="oc-list">' + shown.map(d => {
        const entry = items.get(d.id);
        const editable = canEdit(c) && c.checks.some(k => k.id === d.id);
        const id = esc(d.id);
        return '<div class="oc-row" data-oc-row="' + id + '">' +
          '<div class="oc-key"><b>' + id + '</b><small>' + esc(d.use) + '</small></div>' +
          '<div class="oc-item"><strong>' + esc(d.category) + '</strong> ' + esc(d.item) +
          (entry ? '<small title="' + esc(entry.note) + '">' + esc(entry.note) + ' · ' +
                    esc(entry.actor_id) + ' · ' + esc(stamp(entry.created_at)) + '</small>' : '') +
          '</div><div class="oc-ops">' + badge(entry) +
          (editable ? '<button type="button" data-oc-edit="' + id + '" aria-label="' + id + ' 记录预审">' +
                      (entry ? '追加' : '记录') + '</button>' :
           entry ? '<button type="button" data-oc-log="' + id + '">详情</button>' : '') +
          '</div></div>';
      }).join('') + '</div>' : '<p class="oc-empty">' +
      (c.outstanding && scope.length ? '该用途下暂无待处理项。' : '当前修订暂无可显示的检查项。') + '</p>');
  }

  function content(c) {
    const uses = Array.from(new Set(definitions(c).map(d => d.use)));
    if (!uses.includes(c.use)) c.use = '';
    const choices = c.revisions.slice();
    if (c.data?.revision_id && !choices.some(r => r.id === c.data.revision_id)) {
      choices.unshift({id: c.data.revision_id});
    }
    const available = c.checks.length && c.data?.checklist_available !== false;
    const hint = !c.data ? '预审记录暂不可用，请刷新或核对项目权限。' :
      !available ? '规范表单 08 暂不可用，已存记录可查阅。' :
      !c.data.revision_id ? '当前对象尚无生效修订。' :
      !canEdit(c) ? '该修订为只读，或当前账号没有登记权限。' : '';
    return '<div class="oc-tools"><h3>出图预审</h3>' +
      '<select id="oc-revision" aria-label="预审对象修订">' +
      (!c.data?.revision_id ? option('', '暂无当前修订', '') : '') +
      choices.map(r => option(r.id, r.revision_no ? revisionLabel(c,r.id) : r.id, c.data?.revision_id)).join('') +
      '</select><button type="button" id="oc-history">历史记录 (' + rows(c.data?.history).length + ')</button>' +
      '<button type="button" id="oc-refresh">刷新</button></div>' +
      '<p class="oc-tip">表单 08 · 按对象修订留存依据。预审记录不构成签发或放行。</p>' +
      (hint ? '<p class="oc-alert">' + esc(hint) + '</p>' : '') +
      '<div class="oc-tools"><label for="oc-use">用途</label><select id="oc-use">' +
      option('', '全部用途', c.use) + uses.map(use => option(use,use,c.use)).join('') +
      '</select><label class="oc-pending"><input id="oc-outstanding" type="checkbox"' +
      (c.outstanding ? ' checked' : '') + '>只看未检查、缺依据和不符合</label></div>' +
      '<div id="oc-results">' + listHTML(c) + '</div>';
  }

  function render({object, revisions, guide, data, reload}) {
    reset();
    current = {object, revisions: rows(revisions), checks: rows(guide?.checks), data, reload,
      project:state.project, token:state.token, session:String(++seq), use:'', outstanding:false};
    return '<section id="oc-root" aria-label="出图预审" data-oc-session="' + current.session + '">' +
      '<div id="oc-content">' + content(current) + '</div>' +
      '<p id="oc-status" role="status" hidden></p>' +
      '<dialog id="oc-dialog" aria-labelledby="oc-heading"></dialog></section>';
  }

  function history(c, code) {
    const records = rows(c.data?.history).filter(r => !code || r.check_id === code);
    if (!records.length) return '<p class="oc-empty">该修订暂无预审记录。</p>';
    return records.map(r =>
      '<article class="oc-record"><div class="oc-tools"><strong>' + esc(r.check_id) + ' · ' +
      esc(r.definition?.category || '预审') + '</strong>' + badge(r) + '<small>' +
      esc(r.actor_id) + ' · ' + esc(stamp(r.created_at)) + '</small></div>' +
      '<p class="oc-note">' + esc(r.note) + '</p>' +
      '<details><summary>登记时的检查依据</summary><p>' + esc(r.definition?.item || '未记录') + '</p>' +
      '<small>配置 ' + esc(r.configuration_id) + ' · 表单 08 ' + esc(r.guide_version) +
      '<br>SHA-256 ' + esc(r.checklist_sha256) + '<br>记录 ' + esc(r.id) + '</small></details></article>'
    ).join('');
  }

  function show(c, code, editing) {
    const def = definitions(c).find(d => d.id === code);
    const existing = rows(c.data?.items).find(r => r.check_id === code);
    if (editing && (!def || !canEdit(c))) return;
    const modal = $('dialog');
    c.edit = editing ? {code, previous: existing?.id || null} : null;
    modal.innerHTML = '<div class="oc-tools"><h3 id="oc-heading">' +
      (def ? esc(def.id) + ' · ' + esc(def.category) : '预审历史') + '</h3>' +
      '<button type="button" id="oc-close">关闭</button></div>' +
      '<p class="oc-tip">' + esc(c.object.name) + ' · ' + esc(revisionLabel(c,c.data?.revision_id)) + '</p>' +
      (def ? '<p class="oc-question">' + esc(def.item) + '</p>' : '') +
      (editing ? '<form id="oc-form"><label for="oc-result">预审结果</label>' +
        '<select id="oc-result" required><option value="">请选择结果</option>' +
        Object.entries(outcomes).map(([v,label]) => option(v,label)).join('') + '</select>' +
        '<label for="oc-note">依据或原因（必填）</label>' +
        '<textarea id="oc-note" rows="3" maxlength="2000" required placeholder="写明图号与修订、证据编号，或缺项及不适用原因"></textarea>' +
        '<p id="oc-error" role="alert" hidden></p><div class="oc-tools">' +
        '<small>逐条追加，保留旧记录。此处不签发图纸。</small>' +
        '<button type="submit" id="oc-save" class="primary">保存预审</button></div></form>' : '') +
      (!editing || existing ? '<div class="oc-log">' + history(c, code) + '</div>' : '');
    modal.oncancel = e => { e.preventDefault(); close(c); };
    modal.showModal();
    if (editing) $('result').focus();
  }

  function dirty(c) {
    return live(c) && c.edit && $('dialog')?.open && ($('note')?.value || $('result')?.value);
  }

  function close(c) {
    if (c.saving || (dirty(c) && !window.confirm('放弃未保存的预审内容？'))) return;
    $('dialog').close();
    $('dialog').replaceChildren();
    c.edit = null;
  }

  async function load(c, id) {
    if (!live(c) || c.loading || c.saving) return;
    c.loading = true;
    $('content').inert = true;
    $('status').hidden = false;
    $('status').textContent = '正在读取修订记录…';
    try {
      const query = new URLSearchParams({project_id:c.project});
      if (id) query.set('revision_id', id);
      const data = await api(endpoint(c) + '?' + query);
      if (!live(c)) return;
      c.data = data;
      $('content').innerHTML = content(c);
      $('status').hidden = true;
    } catch (err) {
      if (!live(c)) return;
      $('revision').value = c.data?.revision_id || '';
      $('status').textContent = err.message || '读取失败，请重试。';
    } finally {
      c.loading = false;
      if (live(c)) $('content').inert = false;
    }
  }

  async function save(c) {
    if (!live(c) || !c.edit || !canEdit(c) || c.saving || c.loading) return;
    const note = $('note').value.trim();
    const err = $('error');
    if (!note) {
      err.hidden = false;
      err.textContent = '请填写可核查的依据或原因。';
      $('note').focus();
      return;
    }
    const payload = {project_id:c.project, revision_id:c.data.revision_id, check_id:c.edit.code,
                     previous_id:c.edit.previous, result:$('result').value, note};
    c.saving = true;
    err.hidden = true;
    $('form').inert = true;
    $('close').disabled = true;
    $('save').textContent = '保存中…';
    try {
      const added = await apiPost(endpoint(c), payload);
      if (!live(c)) return;
      c.data = {...c.data, items:[added, ...rows(c.data.items).filter(i => i.check_id !== added.check_id)],
                history:[added, ...rows(c.data.history)]};
    } catch (e) {
      if (!live(c)) return;
      err.textContent = e.message || '保存失败，已保留填写内容。';
      err.hidden = false;
      return;
    } finally {
      c.saving = false;
      if (live(c)) {
        $('form').inert = false;
        $('close').disabled = false;
        $('save').textContent = '保存预审';
      }
    }
    c.edit = null;
    close(c);
    const offset = $('list')?.scrollTop || 0;
    $('content').innerHTML = content(c);
    toast('已保存 ' + payload.check_id + ' 预审记录。');
    try {
      await c.reload();
      if (live(current) && current.object.id === c.object.id && current.project === c.project &&
          current.token === c.token && current.data?.revision_id === payload.revision_id && !$('dialog').open) {
        current.use = c.use;
        current.outstanding = c.outstanding;
        $('content').innerHTML = content(current);
        if ($('list')) $('list').scrollTop = offset;
      }
    } catch {
      if (live(c)) toast('已保存预审，请刷新对象资料。', true);
    }
  }

  document.addEventListener('click', e => {
    const c = current;
    const b = e.target.closest('#oc-root button');
    if (!live(c) || !b || b.disabled) return;
    if (b.id === 'oc-close') close(c);
    else if (b.id === 'oc-history') show(c);
    else if (b.id === 'oc-refresh') load(c, c.data?.revision_id);
    else if (b.dataset.ocEdit) show(c, b.dataset.ocEdit, true);
    else if (b.dataset.ocLog) show(c, b.dataset.ocLog);
  });
  document.addEventListener('change', e => {
    const c = current;
    if (!live(c) || !e.target.closest('#oc-root')) return;
    if (e.target.id === 'oc-revision') load(c,e.target.value);
    if (['oc-use','oc-outstanding'].includes(e.target.id)) {
      c.use = $('use').value;
      c.outstanding = $('outstanding').checked;
      $('results').innerHTML = listHTML(c);
    }
  });
  document.addEventListener('submit', e => {
    if (e.target.id !== 'oc-form') return;
    e.preventDefault();
    save(current);
  });
  window.addEventListener('beforeunload', e => {
    if (dirty(current)) { e.preventDefault(); e.returnValue = ''; }
  });
  return {render,reset};
};
