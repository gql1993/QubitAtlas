'use strict';

// Render one immutable report at a time. No acknowledgement, signing or data mutation.
window.mountQubitReadiness = async function ({host, esc, fetchResponse, saveBlob, active}) {
  const states = {blocked:'需排查', missing:'缺资料', review:'待核对', recorded:'有记录'};
  const labels = {
    drawing:'图纸修订', recipe:'试验配方', interfaces:'接口链路', intake:'样品与测次',
    contract:'模型合同', delivery:'设计交付', requirement:'设计指标', parameter:'字典裁决',
    measurement:'测次详情', upload:'新建交付',
  };
  const descriptions = {
    T04:'以登记图号、文件摘要和精确修订核对。下列页码来自初始图册，图册换版后要重新建立映射。',
    T05:'核对字典、指标和各项输入。模型输入中的手填假设继续标为假设，不能替代测次。',
    T06:'只列顶层可读的交付 GDS 和失效定位。候选、合成试件及补绘不能证明实物来源。',
    T07:'只统计本项目有效芯片样品和原件摘要可核对的 Q1 测次。样品登记不能代替实物鉴定。',
    T08:'先冻结 A 再核查独立 B。计数试算在 Rabi 工作台按次处理，需单独核验原始证据。',
    T12:'按 XY、Z、READ 端口名检查已核验的现行修订。初始化示例可辅助定位，接线和损耗仍须现场确认。',
    T26:'从经批准的标定查找同一样品的独立频谱。此处只做引用和条件预检，偏差请到仿真与实测对照复算。',
    T28:'按原始采集、转换、冻结与复算顺序核对。仪器导出文件和外部记录可能尚未登记。',
  };
  const $ = id => host.querySelector('#qr-' + id);
  const isLive = () => host.isConnected && active();
  let code = 'T04', filter = '', query = '', report, blob;
  const field = (key, label) => '<span>' + label + ' <strong>' + report.inventory[key] + '</strong></span>';
  function link(item) {
    const t = item.target;
    let result = '';
    if (Object.hasOwn(labels,t)) {
      result = '<button type="button" data-dv-open="'+t+'" data-record="'+esc(item.record)+'">'+labels[t]+' ↗</button>';
    } else if (t.startsWith('#device/') || t === '#rabi') {
      const label = t === '#rabi' ? 'Rabi 工作台' : t.endsWith('/field') ? '场求解' :
        t.endsWith('/compare') ? '频谱对照' : '查看器件';
      result = '<a href="'+esc(t)+'">'+label+' ↗</a>';
    }
    const {page, book_revision} = item.evidence;
    if (book_revision && page) {
      result += '<a href="#sheets/'+Number(page)+'">图册第 '+Number(page)+' 页 ↗</a>';
    }
    return result;
  }
  function render() {
    const selected = report.groups.filter(g => !code || g.code === code);
    const rows = selected.flatMap(g => g.rows);
    const visible = selected.map(g => ({...g, rows:g.rows.filter(r =>
      (!filter || r.state === filter) && (!query || JSON.stringify(r).toLowerCase().includes(query))
    )})).filter(g => g.rows.length);
    const count = visible.reduce((n,g) => n+g.rows.length,0);
    $('count').textContent = '显示 '+count+' / '+rows.length+' 条检查';
    $('filters').innerHTML = Object.entries({'':'全部状态', ...states}).map(([id,label]) =>
      '<button type="button" data-qr-filter="'+id+'" aria-pressed="'+(filter===id)+'">'+label+' '+
      rows.filter(r => !id || r.state === id).length+'</button>').join('');
    host.querySelectorAll('[data-qr-code]').forEach(b => b.setAttribute('aria-pressed', b.dataset.qrCode === code));
    $('rows').innerHTML = visible.map(g =>
      '<section class="panel qr-section"><div class="qr-title"><h2>'+g.code+' · '+esc(g.title)+'</h2>'+
      '<p>'+esc(descriptions[g.code] || '')+'</p></div>'+
      g.rows.map(r => {
        const e = r.evidence;
        const evidence = Object.keys(e).length ?
          '<details><summary>查看依据</summary><pre>'+esc(JSON.stringify(e, null, 2))+'</pre></details>' : '';
        return '<article data-qr-key="'+esc(r.key)+'"><div class="qr-item">'+
          '<span class="qr-pill qr-'+r.state+'">'+states[r.state]+'</span><strong>'+esc(r.title)+'</strong>'+
          '<small>'+esc(r.key)+'</small></div><div class="qr-notes"><b>'+esc(r.detail)+'</b>'+
          '<p>'+esc(r.action)+'</p>'+evidence+'</div><div class="qr-links">'+link(r)+'</div></article>';
      }).join('')+'</section>').join('') ||
      '<p class="panel">本组没有符合筛选条件的记录。<button type="button" id="qr-clear">清除筛选</button></p>';
  }
  function csv() {
    const rows = [['任务','类别','编号','核对项','资料状态','依据','建议处置','记录 ID','修订 ID','图册页','摘要','处置意见（另交审）']];
    for (const g of report.groups) for (const r of g.rows) {
      const e = r.evidence;
      rows.push([g.code,g.title,r.key,r.title,states[r.state],r.detail,r.action,r.record,e.revision_id,e.page,
        e.sha256 || e.raw_sha256,'']);
    }
    const safe = v => {
      const s = String(v ?? '');
      return '"' + (/^\s*[=+\-@]/.test(s) ? "'" : '') + s.replaceAll('"','""') + '"';
    };
    return '\uFEFF'+rows.map(values => values.map(safe).join(',')).join('\r\n')+'\r\n';
  }
  async function refresh() {
    host.innerHTML = '<section class="panel" role="status">正在核对图纸、参数、测次原件与关联修订…</section>';
    try {
      const response = await fetchResponse('/device/readiness?project_id=PRJ-SQ01');
      blob = await response.blob();
      report = JSON.parse(await blob.text());
      if (!isLive()) return;
      if (report.schema !== 'sq01-readiness-v1') throw new Error('请核对核查页面与服务版本。');
      host.innerHTML = '<div class="qr-work">'+
        '<header class="dv-bar dv-header"><div><div class="overview-eyebrow">SQ-01 / Q1 · 工程资料</div>'+
        '<h1>资料与签核清单</h1></div><div class="dv-actions"><a href="#device/OBJ-Q1">← 器件关联</a>'+
        '<button type="button" id="qr-refresh">重新核对</button><button type="button" id="qr-csv">↓ 全部清单 CSV</button>'+
        '<button type="button" id="qr-json">↓ 依据 JSON</button></div></header>'+
        '<div class="qr-summary">'+field('matched_drawings','原件摘要吻合')+field('mapped_pages','映射图页')+
        field('samples','芯片样品')+field('q1_measurements','Q1 测次')+field('current_runs','有效快照')+'</div>'+
        '<div class="qr-caption">'+esc(report.scope)+' 核对时间 '+esc(new Date(report.generated_at).toLocaleString('zh-CN'))+'</div>'+
        report.warnings.map(w => '<div class="notice">'+esc(w)+'</div>').join('')+
        '<div class="qr-body"><nav class="panel qr-nav" aria-label="检查分类">'+
        [{code:'',title:'全部检查',rows:report.groups.flatMap(g=>g.rows)},...report.groups].map(g =>
          '<button data-qr-code="'+g.code+'" type="button"><span>'+g.code+' '+esc(g.title)+'</span><b>'+g.rows.length+'</b></button>').join('')+
        '</nav><div class="qr-main"><div class="qr-bar"><input id="qr-query" type="search" placeholder="搜索图号、器件或工作点" aria-label="搜索本组检查">'+
        '<div id="qr-filters"></div><span id="qr-count" aria-live="polite"></span></div>'+
        '<div id="qr-rows"></div></div></div></div>';
      $('query').value = query;
      $('query').oninput = e => {query = e.target.value.trim().toLowerCase(); render();};
      render();
    } catch (err) {
      if (isLive()) host.innerHTML = '<div class="notice">'+esc(err.message)+' <button type="button" id="qr-refresh">重试</button></div>';
    }
  }
  host.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (!b || !isLive()) return;
    const name = 'SQ01-readiness-' + (report?.sha256 || '').slice(0,12);
    if (b.id === 'qr-refresh') return refresh();
    if (b.id === 'qr-json') return saveBlob(blob,name+'.json');
    if (b.id === 'qr-csv') return saveBlob(new Blob([csv()],{type:'text/csv;charset=utf-8'}),name+'.csv');
    if (b.dataset.qrCode != null || b.id === 'qr-clear') {
      code = b.dataset.qrCode ?? code;
      filter = query = $('query').value = '';
      render();
    } else if (b.dataset.qrFilter != null) {
      filter = b.dataset.qrFilter;
      render();
      $('filters').querySelector('[aria-pressed="true"]').focus({preventScroll:true});
    }
  });
  return refresh();
};
