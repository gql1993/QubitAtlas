'use strict';

// Only the backend assigns page references, after checking each file revision.
window.createDrawingSheets = function ({ state, api, fetchResponse, toast, esc, openTarget, deviceLinks }) {
  const $ = id => document.getElementById(id);
  const routedPage = () => Number(/^#sheets\/(\d+)$/.exec(location.hash)?.[1]) || 0;
  const clearRoute = () => {
    if (routedPage()) history.replaceState(null, '', location.pathname + location.search);
  };
  const reference = (s, showCode = false) => `
    <a href="#sheets/${s.page}" class="sheet-link" title="${esc(s.code)}">
      <b>${String(s.page).padStart(2, '0')}</b>
      <span>${esc(s.title)}${showCode ? `<small>${esc(s.code)}</small>` : ''}</span>
    </a>`;
  const drawing = d => `<button type="button" data-sheet-drawing="${esc(d.drawing_id)}"
    title="${esc(d.filename)} · ${esc(d.revision_id)}">${esc(d.title)}
    <small>${esc(d.filename.split('.').pop().toUpperCase())}</small></button>`;
  const warning = msg => `<div class="notice">${esc(msg)}</div>`;
  function conceptLink(page) {
    if (!index?.concept_pages?.includes(page)) return '';
    const [route, label] = page <= 2 ? ['OBJ-SQUID/layout-detail', '双结局部']
      : page === 3 ? ['OBJ-R1/layout', '读出谐振腔'] : ['OBJ-Q1/layout', '芯片总图'];
    return `<a class="device-link" href="#device/${route}">A01 补绘 · ${label} ↗</a>`;
  }
  let index, project, token, requestSeq = 0;

  function resetContext() {
    if (project === state.project && token === state.token) return;
    const first = project === undefined;
    project = state.project;
    token = state.token;
    ++requestSeq;
    index = null;
    if (first) return;
    for (const id of ['sheet-index', 'rb-sheet-links']) {
      $(id).hidden = true;
      $(id).replaceChildren();
    }
    for (const id of ['trace', 'recipe-detail', 'drawing-detail']) $(id).replaceChildren();
  }

  async function load() {
    const seq = ++requestSeq;
    let data;
    if (project === 'PRJ-SQ01') {
      try {
        data = await api(`/drawing-sheets?project_id=${encodeURIComponent(project)}`);
      } catch (err) {
        // Missing index should not prevent viewing the underlying drawing.
        data = { warnings: [`原理图索引暂不可用。${err.message}`] };
      }
    }
    if (seq !== requestSeq) return;
    index = data?.project_id === project && data?.book && data.sheets?.length ? data : null;
    renderIndex(data?.warnings || []);
    const rabi = index?.sheets.find(s => s.page === 4);
    const host = $('rb-sheet-links');
    host.hidden = !rabi;
    host.innerHTML = rabi ? `<div class="sheet-links">
      ${reference(rabi)} ${rabi.related.map(drawing).join('')}
      <span class="muted">图纸参考 · 实发参数另行标定</span>
    </div>` : '';
  }

  function renderIndex(warnings) {
    const host = $('sheet-index');
    host.hidden = !index && !warnings.length && !routedPage();
    if (!index) {
      host.innerHTML = warnings.length ? warnings.map(warning).join('') :
        (routedPage() ? warning('当前项目没有匹配的原理图修订。请核对项目、文件及版本。') : '');
      return;
    }
    const { book, sheets } = index;
    const status = book.status === 'candidate' ? '候选修订' : book.status === 'verified' ? '已核验' : book.status;
    host.innerHTML = `
      <div class="panel-head">
        <h2>原理图索引 <span class="badge blue">${sheets.length} 页</span></h2>
        <span class="muted">${esc(book.filename)} · ${esc(book.revision_id)} · ${esc(status)}</span>
        ${conceptLink(4)}
        <input id="sheet-filter" type="search" aria-label="查找原理图页" placeholder="查图号、主题、对象或信号">
      </div>
      <div class="sheet-grid">${sheets.map(s => reference(s, true)).join('')}</div>
      <p class="muted" id="sheet-no-results" hidden>没有匹配的图页。</p>
      ${warnings.length ? `<details class="sheet-alerts"><summary>需核对的来源信息 (${warnings.length})</summary>${warnings.map(warning).join('')}</details>` : ''}`;
    const anchors = host.querySelectorAll('.sheet-grid a');
    $('sheet-filter').addEventListener('input', event => {
      const term = event.target.value.trim().toLowerCase();
      anchors.forEach((anchor, i) => {
        const s = sheets[i];
        const fields = [s.page, s.code, s.title, s.summary, ...s.signals, ...s.equipment,
          ...s.objects.flatMap(o => [o.id, o.name]), ...s.related.map(d => d.filename)];
        anchor.hidden = !fields.join(' ').toLowerCase().includes(term);
      });
      $('sheet-no-results').hidden = Array.from(anchors).some(a => !a.hidden);
    });
  }

  function references(sheets) {
    return sheets?.length ? `<div class="sheet-links"><strong>参考图页</strong>
      ${sheets.map(s => reference(s)).join('')}</div>` : '';
  }

  function forDrawing(id, revision) {
    if (!index || !revision || id === index.book.drawing_id) return '';
    const match = item => item.drawing_id === id && item.revision_id === revision.id
      && item.sha256 === revision.artifact_sha;
    if (index.companions.some(match)) return references(index.sheets);
    const linked = index.sheets.filter(s => s.related.some(match));
    const conflict = linked.find(s => [8, 9].includes(s.page))?.notes[0];
    return references(linked) + (conflict && revision.filename.toLowerCase().endsWith('.dwg')
      ? warning(conflict) : '');
  }

  function info(s, figure) {
    const related = [...s.related, ...index.companions];
    return `<section id="sheet-info">
      <div class="sheet-spread">
        ${figure}
        <div class="sheet-facts">
          <div class="sheet-heading"><code>${esc(s.code)}</code>
            <span class="badge orange">关联待核</span>
          </div>
          <h2>${esc(s.title)}</h2>
          <p>${esc(s.summary)}</p>
          ${s.signals.length ? `<h3>图中信号与标注</h3><p>${s.signals.map(esc).join(' · ')}</p>` : ''}
          ${s.equipment.length ? `<h3>仪器与设备</h3><p>${s.equipment.map(esc).join(' · ')}</p>` : ''}
          ${s.notes.length ? `<details class="sheet-notes" open>
            <summary>核对要点 (${s.notes.length})</summary>
            ${s.notes.map(n => `<p>${esc(n)}</p>`).join('')}
          </details>` : ''}
        </div>
      </div>
      <div class="sheet-targets">
        ${s.objects.length ? `<div><h3>工程对象</h3><div class="sheet-links">
          ${s.objects.map(o => `<button type="button" data-sheet-object="${esc(o.id)}">
            ${esc(o.name)} <small>${esc(o.role)}</small></button>`).join('')}</div></div>` : ''}
        <div>
          ${deviceLinks(s.objects)}
          ${conceptLink(s.page)}
          ${related.length ? `<h3>相关图纸</h3><div class="sheet-links">${related.map(drawing).join('')}</div>` : ''}
          ${s.recipe_ids.length || s.page === 4 ? `<h3>试验</h3><div class="sheet-links">
            ${s.recipe_ids.map(id => `<button type="button" data-sheet-recipe="${esc(id)}">配方 · ${esc(id)}</button>`).join('')}
            ${s.page === 4 ? '<a href="#rabi">打开单比特 Rabi 工作台</a>' : ''}
          </div>` : ''}
        </div>
      </div>
      <p class="muted">按 PDF 页码定位。对象与图纸按主题关联，图中参数需另行标定。</p>
    </section>`;
  }

  function mountReader(drawingId, revision) {
    const host = $('sheet-reader');
    const book = index?.book;
    const indexed = book && drawingId === book.drawing_id && revision.id === book.revision_id
      && revision.artifact_sha === book.sha256;
    const count = revision.page_count || (indexed ? index.sheets.length : 1);
    const path = `/v1/drawings/${encodeURIComponent(drawingId)}/revisions/${encodeURIComponent(revision.id)}/preview`;
    const pages = indexed ? index.sheets : [];
    const pageTitle = n => pages.find(s => s.page === n)?.title || '';
    if (routedPage() && (!indexed || routedPage() > count)) {
      clearRoute();
      toast('原理图修订或页码不匹配，请核对图纸。', true);
    }
    function display(page, updateURL) {
      const sheet = pages.find(s => s.page === page);
      const url = `${path}?page=${page}`;
      if (updateURL && sheet) history.replaceState(null, '', `#sheets/${page}`);
      document.querySelectorAll('#sheet-index .sheet-link').forEach(a => {
        if (sheet && a.hash === `#sheets/${page}`) a.setAttribute('aria-current', 'page');
        else a.removeAttribute('aria-current');
      });
      const previousFocus = host.contains(document.activeElement) ? document.activeElement.id : '';
      const figure = `<figure class="drawing-preview">
        <a href="${url}" target="_blank" rel="noopener">
          <img src="${url}" alt="${esc(revision.filename)} 第 ${page} 页 ${esc(pageTitle(page))}" title="点击放大本页">
        </a>
        <figcaption>${esc(revision.filename)} · 第 ${page} 页 · ${esc(revision.id)}</figcaption>
      </figure>`;
      host.innerHTML = `
        <div class="sheet-nav">
          <button type="button" id="sheet-prev" ${page === 1 ? 'disabled' : ''}>上一页</button>
          ${count <= 500 ? `<select id="sheet-page" aria-label="选择 PDF 页码">
            ${Array.from({ length: count }, (_, i) => `<option value="${i+1}" ${page === i+1 ? 'selected' : ''}>
              ${i+1} / ${count} ${esc(pageTitle(i+1))}
            </option>`).join('')}
          </select>` : `<input id="sheet-page" aria-label="选择 PDF 页码" type="number" min="1" max="${count}" value="${page}"> / ${count}`}
          <button type="button" id="sheet-next" ${page === count ? 'disabled' : ''}>下一页</button>
          <a href="${url}" target="_blank" rel="noopener">放大本页 ↗</a>
        </div>
        ${sheet ? info(sheet, figure) : figure}`;
      $('sheet-prev').onclick = () => display(page - 1, true);
      $('sheet-next').onclick = () => display(page + 1, true);
      $('sheet-page').onchange = event => {
        const n = Number(event.target.value);
        if (Number.isInteger(n) && n > 0 && n <= count) display(n, true);
        else event.target.value = page;
      };
      const image = host.querySelector('img');
      image.onerror = () => {
        if (image.isConnected) host.querySelector('figcaption').textContent = '预览暂不可用，请下载原件核对。';
      };
      if (previousFocus) $(previousFocus)?.focus({ preventScroll: true });
    }
    display(indexed && routedPage() ? routedPage() : 1, false);
    if (indexed && routedPage()) host.scrollIntoView({ block: 'start' });
  }

  function dwgInspection(data) {
    return `<div class="sheet-dwg">
      <p>DWG · ${esc(data.source_version)} · ${esc(data.tool)} · 仅核对抽取文字，几何待核。</p>
      ${(data.warnings || []).map(warning).join('')}
      <details><summary>原图文字与实体句柄 (${data.texts.length})</summary>
        <dl>${data.texts.map(t => `<dt>${esc(t.handle)}</dt><dd>${esc(t.text)}</dd>`).join('')}</dl>
      </details></div>`;
  }

  async function download(button) {
    const response = await fetchResponse(`/artifacts/${encodeURIComponent(button.dataset.sheetSha)}/download`);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await response.blob());
    link.download = button.dataset.sheetFile;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }

  document.addEventListener('click', async event => {
    const link = event.target.closest('.sheet-link');
    if (link && link.hash === location.hash) $('sheet-reader')?.scrollIntoView();
    const button = event.target.closest('[data-sheet-object], [data-sheet-recipe], [data-sheet-drawing], [data-sheet-sha]');
    if (!button) return;
    try {
      if (button.hasAttribute('data-sheet-sha')) await download(button);
      else await openTarget(button.dataset);
    } catch (err) {
      toast(err.message, true);
    }
  });

  return {
    resetContext, load, routedPage, clearRoute, forDrawing, mountReader, dwgInspection,
    bookId: () => index?.book.drawing_id,
    book: () => index?.book,
    conceptPages: () => index?.concept_pages || [],
    pagesFor: id => index?.sheets.filter(s => s.objects.some(o => o.id === id)) || [],
    forObject: id => references(index?.sheets.filter(s => s.objects.some(o => o.id === id))),
    forRecipe: id => references(index?.sheets.filter(s => s.recipe_ids.includes(id))),
    downloadLink: revision => `<button type="button" class="sheet-download" data-sheet-sha="${esc(revision.artifact_sha)}"
      data-sheet-file="${esc(revision.filename || revision.id)}">下载原件</button>`,
  };
};
