'use strict';

window.createDrawingGuide = function ({ api, esc, fetchResponse, toast }) {
  const dialog = document.createElement('dialog');
  dialog.id = 'og-dialog';
  dialog.setAttribute('aria-label', '制图规范与参考资料');
  document.body.appendChild(dialog);
  const $ = sel => dialog.querySelector(sel);
  let pending, seq = 0, previewUrl, section = 'files', search = '', model = '', level = '';
  const load = () => pending ||= api('/drawing-guide').catch(error => {
    pending = null;
    throw error;
  });
  function clearPreview() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
  }
  function reset() {
    ++seq;
    pending = null;
    if (dialog.open) dialog.close();
    dialog.replaceChildren();
    clearPreview();
  }
  const fileButton = (id, label, mode = 'preview') =>
    `<button type="button" data-og-${mode}="${esc(id)}">${esc(label)}</button>`;
  async function readFile(file, mode) {
    if (!file?.[mode + '_url']) throw new Error('此文件当前不可用，请核对资料库。');
    const response = await fetchResponse('/drawing-guide/files/' + encodeURIComponent(file.id) + '/' + mode);
    return response.blob();
  }
  async function download(file) {
    const n = seq;
    const blob = await readFile(file, 'download');
    if (n !== seq) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = file.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  function atlas(g) {
    const hits = g.b2.filter(x => (!model || x.models.includes(model)) &&
      Object.values(x).join(' ').toLowerCase().includes(search.trim().toLowerCase()));
    $('#og-matches').textContent = `${hits.length} / ${g.b2.length} 张`;
    $('#og-pages').innerHTML = hits.map(x => `<details class="og-entry">
      <summary><span>${String(x.page).padStart(2,'0')}</span><strong>${esc(x.title)}</strong>
        <small>${esc(x.number)}　${esc(x.revision)}　${esc(x.models)}</small></summary>
      <dl>${[['所属硬件',x.owner_hardware],['相关硬件',x.related_hardware],['关联建议',x.association],
        ['本页复核',x.review],['配套资料',x.evidence],['建议专业',x.owner]].map(([k,v]) =>
        `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
      </details>`).join('') || '<p>没有匹配的图页。</p>';
  }
  function showList(g) {
    const host = $('#og-main');
    host.innerHTML = g.warnings.map(t => `<p class="notice">${esc(t)}</p>`).join('');
    if (section === 'atlas') {
      host.insertAdjacentHTML('beforeend', `<p>QSC.26 · B.2　仅作设计参考，图号与单图版次沿用原件。未计入本项目图纸。</p>
        <div class="og-filter"><input type="search" id="og-search" placeholder="查图号、图题、硬件编号或页码" aria-label="查询图页" value="${esc(search)}">
        <select aria-label="适用机型" id="og-model"><option value="">全部机型</option><option>L6200</option><option>S150</option></select>
        <span id="og-matches"></span></div><div id="og-pages"></div>
        ${g.b2_source ? `<p class="ob-sub">${esc(g.b2_source.filename)}　SHA-256　${esc(g.b2_source.sha256)}</p>` : ''}`);
      $('#og-model').value = model;
      $('#og-search').oninput = e => {search = e.target.value; atlas(g);};
      $('#og-model').onchange = e => {model = e.target.value; atlas(g);};
      atlas(g);
    } else if (section === 'levels') {
      host.insertAdjacentHTML('beforeend', `<p>按对象层级选用，具体交付范围由项目确定。</p>
        <div class="og-filter"><select id="og-level" aria-label="对象层级"><option value="">全部层级</option>
        ${[...new Set(g.deliverables.map(x=>x.level))].map(v=>`<option>${esc(v)}</option>`).join('')}</select></div>
        ${g.deliverables.filter(x => !level || x.level === level || x.level === '全层级').map(x =>
        `<div class="ob-line"><div><strong>${esc(x.level)}　${esc(x.object)} · ${esc(x.item)}</strong>
        <p>${esc(x.review)}</p><small>${esc(x.stage)}　/　${esc(x.owner)}　/　正文第 ${esc(x.page)} 页</small></div></div>`).join('')}`);
      $('#og-level').value = level;
      $('#og-level').onchange = e => {level = e.target.value; showList(g);};
    } else {
      host.insertAdjacentHTML('beforeend', `<p>${esc(g.notice)}</p>` + [['guide','制图与交付规范'],['cad','CAD 图框与样图'],['form','工程表单']].map(([key,title]) =>
        `<h3>${title}</h3>` + g.files.filter(f=>f.group===key).map(f =>
          `<div class="ob-line"><div><strong>${esc(f.title)}</strong><small>${esc(f.filename)}　${Math.ceil(f.bytes/1024)} KB</small></div>
            <div class="ob-tools">${f.preview_url ? fileButton(f.id,'预览') : ''}${f.download_url ? fileButton(f.id,'下载','download') : '不可用'}</div></div>`).join('')).join(''));
    }
  }
  async function open(tab, fileId, forLevel) {
    if (tab) section = tab;
    if (forLevel) level = forLevel;
    const n = ++seq;
    clearPreview();
    dialog.innerHTML = `<header><b>制图与交付</b><div class="ob-tools">
      ${[['files','规范与模板'],['levels','分层出图'],['atlas','B.2 索引']].map(([v,t])=>
        `<button type="button" data-guide="${v}" aria-pressed="${v===section && !fileId}">${t}</button>`).join('')}
      <button type="button" id="og-close">关闭</button></div></header><div id="og-main">正在读取资料…</div>`;
    $('#og-close').onclick = () => dialog.close();
    if (!dialog.open) dialog.showModal();
    try {
      const g = await load();
      if (n !== seq) return;
      if (!fileId) return showList(g);
      const f = g.files.find(x => x.id === fileId);
      const blob = await readFile(f,'preview');
      if (n !== seq) return;
      $('#og-main').innerHTML = `<div class="ob-line"><strong>${esc(f.filename)}</strong>${fileButton(f.id,'下载原件','download')}</div>
        <div id="og-preview"></div><small>原件 SHA-256　${esc(f.sha256)}</small>`;
      const target = $('#og-preview');
      if (/^(image\/png|application\/pdf)/.test(blob.type)) {
        previewUrl = URL.createObjectURL(blob);
        const node = document.createElement(blob.type.startsWith('image') ? 'img' : 'iframe');
        node.title = f.title;
        node.src = previewUrl;
        node.onclick = () => node.classList.toggle('og-large');
        target.append(node);
      } else {
        const pre = document.createElement('pre');
        pre.textContent = await blob.text();
        target.append(pre);
      }
    } catch (error) {
      if (n === seq) $('#og-main').textContent = error.message === 'Not Found' ?
        '当前服务尚未加载制图规范接口，请使用新版工程服务。' : error.message;
    }
  }
  dialog.addEventListener('close', () => {if (!dialog.open) {++seq; clearPreview();}});
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-guide],[data-og-preview],[data-og-download]');
    if (!b) return;
    const d = b.dataset;
    if (d.ogDownload) {
      try {await download((await load()).files.find(f=>f.id===d.ogDownload));}
      catch (err) {toast(err.message,true);}
    } else open(d.guide, d.ogPreview, d.level);
  });
  return {load, reset, readFile, fileButton};
};
