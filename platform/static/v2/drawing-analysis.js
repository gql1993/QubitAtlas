'use strict';

window.createDrawingAnalysis=function({api,apiPost,apiUpload,fetchResponse,esc,apply,adopt,markup,original}) {
  const sheet=document.createElement('dialog');
  sheet.id='da-sheet';
  sheet.setAttribute('aria-labelledby','da-title');
  document.body.append(sheet);
  const endpoint='/drawing-edits/';
  const $=id=>sheet.querySelector('#da-'+id);
  const titles={ocr:'扫描件 OCR',topology:'电路拓扑',entities:'图元编辑',consult:'模型审图'};
  let ticket=0,context,info,tool,answer,selection,box,adjusted;
  const notes=rows=>rows?.length?'<ul>'+rows.map(s=>'<li>'+esc(s)+'</li>').join('')+'</ul>':'';
  const toText=v=>v==null?'—':typeof v==='object'?JSON.stringify(v):String(v);
  function reset(){
    ++ticket;
    if(sheet.open)sheet.close();
    sheet.replaceChildren();
    context=answer=tool=selection=box=adjusted=null;
  }
  function mount(ctx,host){
    const rec=ctx.record;
    if(!rec)return;
    const keys=[];
    if(['pdf','png','jpeg'].includes(rec.format)||rec.structure?.preview)keys.push('ocr');
    if(['pdf','dwg','dxf'].includes(rec.format))keys.push('topology');
    if(['dwg','dxf'].includes(rec.format))keys.push('entities');
    keys.push('consult');
    host.innerHTML=keys.map(k=>'<button type="button" data-da="'+k+'">'+titles[k]+'</button>').join('');
    host.onclick=e=>{
      const key=e.target.closest('[data-da]')?.dataset.da;
      if(key&&document.querySelector('#de-studio')?.getAttribute('aria-busy')!=='true')open(ctx,key);
    };
  }
  function message(s,warning=false){
    $('status').textContent=s;
    $('status').classList.toggle('da-bad',warning);
  }
  function body(){return {...context.source,fingerprint:context.fingerprint};}
  function bridge(options){
    const previous=selection;
    window.openCircuitBridge({sheet,api,apiPost,apiUpload,fetchResponse,esc,graph,message,
      source:context.record,body:body(),reset,restore:()=>{selection=previous;}},options);
  }
  function exportJSON(){
    if(!answer)return;
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(answer,null,2)],{type:'application/json'}));
    a.download='QA-'+tool+'-'+context.record.sha256.slice(0,12)+'-p'+context.record.page+'.json';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  async function open(ctx,key){
    reset();
    const n=ticket;
    context=ctx;
    tool=key;
    const r=ctx.record;
    sheet.innerHTML=`<header><div><b id="da-title">${titles[key]}</b>
      <small>${esc(r.filename)}　·　第 ${r.page} 页　·　${esc(r.sha256.slice(0,12))}</small></div>
      <button id="da-export" disabled>导出 JSON</button><button id="da-close">关闭</button></header>
      <div class="da-grid"><section><div id="da-toolbar"></div><div id="da-viewport"><div id="da-board"></div></div>
      <div id="da-caption"></div></section><aside id="da-aside"></aside></div>
      <footer><span id="da-status" role="status">正在核对原件与工具状态…</span><span id="da-actions"></span></footer>`;
    $('close').onclick=reset;
    $('export').onclick=exportJSON;
    sheet.showModal();
    try{
      const meta=await api(endpoint+'tools');
      if(ticket!==n)return;
      info=meta;
      if(tool==='consult')return consult();
      if(tool==='ocr'&&!info.ocr.available)throw new Error(info.ocr.hint||'本机 OCR 未安装');
      if(r.format==='dwg'&&tool!=='ocr'&&!info.dwg.available)throw new Error(info.dwg.hint||'本机未安装 DWG 读取器');
      const loading={ocr:'正在本机识别文字和位置，首次加载模型需要一些时间…',topology:'正在解析导线、端口和连接点…',entities:'正在核对图元、图层与原始句柄…'};
      message(loading[tool]);
      $('board').innerHTML='<p class="da-loading">'+loading[tool]+'</p>';
      const res=await apiPost(endpoint+tool,body());
      if(ticket!==n)return;
      if(res.fingerprint!==ctx.fingerprint||res.source.sha256!==r.sha256)throw new Error('原图已变化，请重新识别。');
      answer=res;
      $('export').disabled=false;
      $('board').replaceChildren();
      if(tool==='ocr')ocr(res.result);
      if(tool==='topology')graph(res.result);
      if(tool==='entities')cad(res.result);
    }catch(e){
      if(n!==ticket)return;
      if(key==='entities'&&r.format==='dwg'){
        answer={restriction:'',source:r};
        cad({format:'dwg',entity_count:0,editable_count:0,entities:[],warnings:[e.message],engine:'可载入工作站清单'});
        return;
      }
      $('board').innerHTML='<p class="da-loading">暂时无法完成本次分析</p>';
      $('aside').textContent=e.message;
      message('请核对图纸类型、工具状态与识别范围。原图未更改。',true);
    }finally{
      if(n===ticket&&(key==='topology'||key==='entities')){
        $('export').insertAdjacentHTML('beforebegin','<button id="da-archives">模型档案</button>');
        $('archives').onclick=()=>bridge({history:true});
      }
    }
  }
  function stage(url,ratio,extra=''){
    $('toolbar').innerHTML='<button id="da-zoom">放大</button><button id="da-fit">适应宽度</button>'+extra;
    const board=$('board');
    if(url)board.innerHTML='<img alt="原图预览" src="'+esc(url)+'" draggable="false">';
    if(ratio>0&&!url)board.style.aspectRatio=String(ratio);
    const zoom=()=>{
      const el=board.querySelector('.da-focus');
      if(el)el.scrollIntoView({block:'center',inline:'center'});
    };
    $('zoom').onclick=()=>{board.style.width=Math.min(600,parseFloat(board.style.width||'100')+100)+'%';zoom();};
    $('fit').onclick=()=>{board.style.width='';zoom();};
  }
  function locate(rect,grow=true){
    const board=$('board');
    board.querySelector('.da-focus')?.remove();
    if(!rect)return;
    const [x,y,w,h]=rect;
    const el=document.createElement('span');
    el.className='da-focus';
    Object.assign(el.style,{left:x*100+'%',top:y*100+'%',width:w*100+'%',height:h*100+'%'});
    if(grow&&!board.style.width&&w<.4)board.style.width='200%';
    board.appendChild(el);
    el.scrollIntoView({block:'center',inline:'center'});
  }
  function list(values,describe,act,placeholder){
    $('find').placeholder=placeholder;
    const draw=()=>{
      const term=$('find').value.trim().toLowerCase();
      const result=[];
      for(const [i,v] of values.entries()){
        const [label,detail]=describe(v,i);
        if(term&&!(label+' '+detail).toLowerCase().includes(term))continue;
        result.push(`<button data-da-item="${i}" aria-pressed="${i===selection}"><b>${esc(label)}</b><small>${esc(detail)}</small></button>`);
        if(result.length>=250)break;
      }
      $('list').innerHTML=result.join('')+(result.length===250?'<small>仅显示前 250 项，请继续筛选。</small>':'')||'<small>没有匹配项</small>';
    };
    $('find').oninput=draw;
    $('list').onclick=e=>{
      const b=e.target.closest('[data-da-item]');
      if(!b)return;
      selection=Number(b.dataset.daItem);
      for(const item of $('list').querySelectorAll('button'))item.setAttribute('aria-pressed',String(item===b));
      act(values[selection],selection);
    };
    draw();
  }
  const filters='<input id="da-find" type="search" aria-label="筛选分析结果"><div id="da-list"></div>';
  function ocr(data){
    const url=original();
    const rows=data.rows;
    const weak=rows.filter(v=>v.confidence<.85).length;
    stage(url,data.width/data.height);
    $('caption').innerHTML=esc(data.engine+' · '+data.version+' · '+data.width+' × '+data.height+' px')+notes(data.warnings);
    $('aside').innerHTML=`<strong>识别 ${rows.length} 行　·　低分 ${weak} 行</strong><small>低于 85% 的行优先核对。逐项检查单位、上下标及小数点。</small>
      <div class="da-choices"><button id="da-all">全部文字</button><button id="da-weak">低分行</button><button id="da-facts">工程信息</button></div>${filters}
      <div id="da-read"></div>`;
    const show=(items,facts=false)=>{
      selection=null;
      $('find').value='';
      list(items,v=>[facts?v.label+' · '+v.value:v.text,(v.confidence!=null?(v.confidence*100).toFixed(1)+'%　':'')+(facts?v.evidence:v.confidence<.85?'低分待核':'识别结果')],
        v=>{
          locate(v.bbox);
          box=v.bbox;
          $('read').textContent=facts?v.evidence:v.text;
          $('mark').disabled=!box||!original();
        },'搜索位号、文字或单位');
    };
    $('actions').innerHTML='<button class="primary" id="da-mark" disabled>圈注所选位置</button>';
    $('mark').onclick=()=>{const area=box;reset();markup(area);};
    $('all').onclick=()=>show(rows);
    $('weak').onclick=()=>show(rows.filter(v=>v.confidence<.85));
    $('facts').onclick=()=>show(data.semantics?.facts||[],true);
    show(rows);
    message(rows.length?'点击文字定位原图。识别结果不会自动改写图纸参数。':'未识别到有效文字，请检查清晰度或旋转方向。',!rows.length);
  }
  function consult(){
    const enabled=info.deepseek;
    $('toolbar').textContent='DeepSeek　/　'+info.model;
    $('board').innerHTML='<div id="da-response">在右侧输入脱敏的审图问题或改图需求。模型看不到原图，可帮助核对条件、整理指令。</div>';
    $('caption').textContent='建议仅供工程师复核。应用前须在本机再次解析、预览和核验。';
    $('aside').innerHTML=`<strong>拟发送的全部用户文字</strong><textarea id="da-prompt" maxlength="450" rows="6" placeholder="例如，将 XY 脉宽缩短 3 ns"></textarea>
      <small>点击发送将把此框内容提交到 api.deepseek.com，使用服务端密钥，可能计费。请勿填写机密信息。图纸、OCR 结果和项目记录不会自动发送。</small>
      <button class="primary" id="da-send" ${enabled?'':'disabled'}>发送给 DeepSeek</button>
      <div id="da-diff"></div>`;
    message(enabled?'已配置，尚未发送。':'未启用。请在受控服务端配置 DEEPSEEK_API_KEY，并检查云模型开关。',!enabled);
    const clear=()=>{$('actions').replaceChildren();$('diff').replaceChildren();$('export').disabled=true;answer=null;};
    $('prompt').oninput=()=>{clear();$('response').textContent='文字已变化，请确认后重新发送。';};
    $('send').onclick=async()=>{
      const n=ticket;
      const prompt=$('prompt').value.trim();
      if(!prompt)return message('请填写脱敏文字。',true);
      clear();
      $('send').disabled=$('prompt').disabled=true;
      $('response').textContent='等待模型回复…';
      message('正在请求模型并在本机核对返回内容…');
      try{
        const response=await apiPost(endpoint+'consult',{...body(),send_text:'deepseek',prompt});
        if(n!==ticket)return;
        answer=response;
        const a=response.result;
        $('response').innerHTML='<b>审图建议</b>'+notes(a.checks)+(a.command?'<b>建议指令</b><p>'+esc(a.command)+'</p>':'');
        $('export').disabled=false;
        if(a.applicable){
          const d=a.diff;
          $('diff').textContent='本机核对 · '+d.label+'　'+d.before+' → '+d.target+' '+d.unit;
          $('actions').innerHTML='<button id="da-use" class="primary">填入改图指令</button>';
          $('use').onclick=()=>{reset();apply(a.command);};
        }
        message(a.notice||'模型已回复，未执行任何修改。',!!a.notice);
      }catch(e){if(n===ticket){$('response').textContent='未取得有效建议。';message(e.message,true);}}
      finally{if(n===ticket)$('send').disabled=$('prompt').disabled=false;}
    };
  }
  function graph(g,reviewing=false){
    const {nets,components,junctions,crossings,issues}=g;
    const url=context.record.format==='pdf'?original():null;
    const compact=!url&&g.kind==='dxf'&&components.length<=10&&nets.length<=6;
    stage(url,g.aspect||1.4,url?'<button id="da-fade">隐藏底图</button>':'');
    const w=1200,h=w/(g.aspect||1.4);
    $('viewport').classList.toggle('da-compact',compact);
    if(compact){
      $('board').style.setProperty('--da-ratio',w/h);
      $('fit').textContent='查看全图';
    }
    const xy=([x,y])=>[x*w,y*h];
    const dot=(p,cls)=>`<circle class="${cls}" cx="${xy(p)[0]}" cy="${xy(p)[1]}" r="4"/>`;
    const wires=nets.map((net,i)=>{
      const lines=net.segments.map(([a,b,c,d])=>'M'+xy([a,b]).join(' ')+'L'+xy([c,d]).join(' ')).join('');
      return `<path data-net="${i}" d="${lines}"><title>${esc(net.label||net.id)}</title></path>`;
    });
    // The interchange graph carries ports and normalized boxes, not the source
    // glyphs. Show standardized two-terminal symbols only in the schematic view.
    function symbol(item,x,y,b,a){
      const box=`<rect x="${x}" y="${y}" width="${b}" height="${a}"/>`;
      if(url||item.ports.length!==2||!item.ports.every(p=>p.point))return box;
      const [p,q]=item.ports.map(t=>xy(t.point));
      const dx=q[0]-p[0],dy=q[1]-p[1];
      const vertical=Math.abs(dy)>Math.abs(dx);
      let d='';
      if(item.kind==='junction_symbol'){
        d=`M${x} ${y}l${b} ${a}M${x+b} ${y}l${-b} ${a}`;
      }else if(item.kind==='capacitor'){
        d=vertical?`M${x} ${y}h${b}M${x} ${y+a}h${b}`:`M${x} ${y}v${a}M${x+b} ${y}v${a}`;
      }else if(item.kind==='inductor'){
        const offset=vertical?x+b/2-(p[0]+q[0])/2:y+a/2-(p[1]+q[1])/2;
        const rise=(vertical?b:a)*(offset<0?-1:1);
        d='M'+p.join(' ');
        for(let i=0;i<4;i++)
          d+=`q${dx/8+(vertical?rise:0)} ${dy/8+(vertical?0:rise)} ${dx/4} ${dy/4}`;
      }else return box;
      return (item.kind==='junction_symbol'?box:box.replace('<rect ','<rect class="da-target" '))+
        `<path class="da-symbol" d="${d}"/>`;
    }
    const blocks=components.map((item,i)=>{
      const [x,y,b,a]=item.bbox;
      return `<g data-block="${i}">${symbol(item,x*w,y*h,b*w,a*h)}
       <title>${esc(item.label||item.id)}</title>${url?'':'<text x="'+(x*w+3)+'" y="'+(y*h-(compact?10:3))+'">'+esc(item.label||item.id)+'</text>'}</g>`;
    });
    $('board').insertAdjacentHTML('beforeend',`<svg id="da-network" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="候选拓扑连线与器件">
      ${wires.join('')}${blocks.join('')}${junctions.map(j=>dot(j.point,'da-junction')).join('')}
      ${crossings.map(c=>dot(c.point,'da-cross')).join('')}</svg>`);
    if(url)$('fade').onclick=()=>{
      const img=$('board').querySelector('img');
      img.style.opacity=img.style.opacity==='0'?'1':'0';
      $('fade').textContent=img.style.opacity==='0'?'显示底图':'隐藏底图';
    };
    $('caption').innerHTML='<b>蓝色 器件　青线 网络　实心 接点　空心 跨越</b>'+
      (url?'':'　标准符号仅示意识别类型，实际形状请复核原图。')+notes(g.warnings);
    const uncertain=[...issues,...crossings.map(c=>({...c,message:'交叉未自动并网，请核对跨线标记。',kind:'交叉'}))];
    const pairs=g.parallel_groups||[];
    $('aside').innerHTML=`<strong>${esc(g.summary)}</strong><div class="da-choices">
      <button id="da-blocks">器件 ${components.length}</button><button id="da-wires">网络 ${nets.length}</button><button id="da-alert">核对 ${uncertain.length}</button></div>
      ${pairs.length?'<div class="da-choices"><b>并联候选</b>'+pairs.map((v,i)=>'<button data-da-pair="'+i+'">'+esc(v.labels.join(' / ')+' · '+v.nets.join(' + '))+'</button>').join('')+'</div>':''}
      ${filters}<div id="da-read"></div>`;
    const label=id=>components.find(c=>c.id===id)?.label||id;
    const ends=n=>n.terminals.map(t=>label(t.component)+' · '+t.port+(t.direction==='in'?' 入':t.direction==='out'?' 出':'')).join(' / ');
    let activePair=null;
    const highlight=pair=>{
      activePair=pair;
      const joint=pair.kind==='coupled';
      const group=components.filter(c=>pair.components.includes(c.id));
      const extent=joint?[...group,...nets.filter(n=>pair.nets.includes(n.id)),
        ...components.filter(c=>['ground','terminal'].includes(c.kind)&&c.ports.some(p=>pair.nets.includes(p.net)))]:group;
      const min=k=>Math.min(...extent.map(c=>c.bbox[k]));
      const max=k=>Math.max(...extent.map(c=>c.bbox[k]+c.bbox[k+2]));
      for(const e of $('network').querySelectorAll('[data-net]'))e.classList.toggle('da-hot',pair.nets.includes(nets[e.dataset.net].id));
      for(const e of $('network').querySelectorAll('[data-block]'))e.classList.toggle('da-hot',pair.components.includes(components[e.dataset.block].id));
      if(group.length){
        const fit=[min(0),min(1),max(0)-min(0),max(1)-min(1)];
        if(joint&&!compact){
          const view=$('viewport');
          const scale=Math.min(.9/fit[2],.9*g.aspect*view.clientHeight/(view.clientWidth*fit[3]));
          $('board').style.width=Math.max(100,Math.min(500,100*scale))+'%';
        }
        locate(compact?null:fit);
      }
      $('read').textContent=group.map(c=>c.label+' · '+c.id).join(' / ')+
        (joint?'\n跨节点 '+pair.nets.join('、')+'，请核对耦合电容、端口和接地。':'\n共同连接到 '+pair.nets.join(' 和 ')+'，请核对两端连线。');
    };
    for(const b of sheet.querySelectorAll('[data-da-pair]'))b.onclick=()=>highlight(pairs[+b.dataset.daPair]);
    const show=(group,pick)=>{
      selection=pick??null;
      const comp=group==='block',net=group==='net';
      const items=comp?components:net?nets:uncertain;
      const act=(v,i)=>{
        activePair=null;
        const ids=comp?v.ports.map(p=>p.net):net?[v.id]:v.nets||[];
        for(const e of $('network').querySelectorAll('[data-net]'))e.classList.toggle('da-hot',ids.includes(nets[e.dataset.net].id));
        for(const e of $('network').querySelectorAll('[data-block]'))e.classList.toggle('da-hot',comp?i===+e.dataset.block:
          components[e.dataset.block].ports.some(p=>ids.includes(p.net)));
        locate(v.bbox||(v.point?[v.point[0]-.01,v.point[1]-.01,.02,.02]:null),comp||!net);
        $('read').textContent=comp?[v.id+' · '+v.label,...v.ports.map(p=>p.id+' → '+(p.net||'待确认')),...(v.evidence||[])].join('\n'):
          net?v.id+' · '+(v.label||'未命名网络')+'\n'+(ends(v)||'未解析端点'):v.message;
      };
      $('find').value='';
      list(items,v=>comp?[v.label||v.id,v.id+' · '+v.kind+' · '+v.ports.length+' 个端口']:net?
        [v.id+' '+(v.label||''),ends(v)||'未解析端点']:[v.kind,v.message],act,'按位号、端口或网络名查找');
      if(pick!=null)act(items[pick],pick);
    };
    $('blocks').onclick=()=>show('block');
    $('wires').onclick=()=>show('net');
    $('alert').onclick=()=>show('issue');
    $('network').onclick=e=>{
      const b=e.target.closest('[data-block]');
      if(b)show('block',+b.dataset.block);
      else if(e.target.dataset.net!=null)show('net',+e.target.dataset.net);
    };
    show(components.length?'block':'net');
    message((answer.converted?'基于 DWG 转换的模型空间。':'')+'识别结果仅作候选连接，交叉点与端子须复核。'+(url?'':'所示为几何简图。'));
    if(!reviewing){
      $('actions').innerHTML='<button class="primary" id="da-review">复核与建模</button>';
      $('review').onclick=()=>bridge({pair:activePair});
    }
    return highlight;
  }
  const actions={move:'平移',text:'替换文字',radius:'修改半径'};
  function entityInfo(row){
    if(!row)return '';
    const detail=[row.text,row.radius!=null?'R '+row.radius:'',(row.points||[]).slice(0,2).map(p=>p.map(v=>+v.toFixed(4)).join(', ')).join(' → ')];
    return detail.filter(Boolean).join(' · ')||row.label||row.type;
  }
  function receipt(report){
    return `<div class="da-receipt"><b>句柄 ${esc(report.before?.handle)} · ${esc(actions[report.action]||report.action)}</b>
    <p>原图　${esc(entityInfo(report.before))}</p><p>副本　${esc(entityInfo(report.after))}</p>
    <small>${esc(report.engine)} · 其余 ${esc(report.unchanged_count)} 个图元核对一致</small>
    ${notes(report.checks)}${notes(report.warnings)}</div>`;
  }
  function stationInput(){
    $('toolbar').insertAdjacentHTML('beforeend','<button id="da-station">载入 AutoCAD 工作站清单</button><input type="file" id="da-file" accept="application/json,.json" hidden><button id="da-return">AutoCAD 回传</button>');
    $('return').onclick=()=>bridge({station:true});
    $('station').onclick=()=>{
      message('在可信工作站先用 dwg_station.py inspect 导出 objects.json。清单只在浏览器内读取。');
      $('file').click();
    };
    $('file').onchange=async e=>{
      const file=e.target.files[0],n=ticket;
      if(!file)return;
      try{
        if(file.size>16*1024*1024)throw new Error('清单超过 16 MiB，请分图处理。');
        const input=JSON.parse(await file.text());
        if(n!==ticket||!e.target.isConnected)return;
        if(input.schema!=='QA-DWG-STATION/1'||input.source_sha256!==context.record.sha256)
          throw new Error('该清单格式或原件 SHA-256 不匹配，请重新导出。');
        if(!Array.isArray(input.entities)||input.entities.length>12000||input.entity_count!==input.entities.length)
          throw new Error('清单图元数量异常。');
        const bounds=[Infinity,Infinity,-Infinity,-Infinity],seen=new Set();
        let total=0;
        const valid=v=>Number.isFinite(v)&&Math.abs(v)<1e10;
        const entities=input.entities.map(r=>{
          if(typeof r.handle!=='string'||!/^[1-9a-f][a-f0-9]{0,15}$/i.test(r.handle)||seen.has(r.handle.toUpperCase())||
            typeof r.type!=='string'||typeof r.layer!=='string'||!Array.isArray(r.actions)||!Array.isArray(r.points))
            throw new Error('工作站句柄或属性无效。');
          seen.add(r.handle.toUpperCase());
          const pts=r.points.map(p=>{
            if(++total>100000||!Array.isArray(p)||!valid(p[0])||!valid(p[1]))throw new Error('工作站坐标无效或点数过多。');
            bounds[0]=Math.min(bounds[0],p[0]);bounds[1]=Math.min(bounds[1],p[1]);
            bounds[2]=Math.max(bounds[2],p[0]);bounds[3]=Math.max(bounds[3],p[1]);
            return p.slice(0,2);
          });
          const a=r.actions.filter(k=>['move','text','radius'].includes(k));
          if(pts.length&&valid(r.radius)&&r.radius>0){
            bounds[0]=Math.min(bounds[0],pts[0][0]-r.radius);bounds[1]=Math.min(bounds[1],pts[0][1]-r.radius);
            bounds[2]=Math.max(bounds[2],pts[0][0]+r.radius);bounds[3]=Math.max(bounds[3],pts[0][1]+r.radius);
          }
          return {handle:r.handle,type:r.type,layer:r.layer,points:pts,actions:a,label:String(r.label||r.type).slice(0,150),
            start_angle:valid(r.start_angle)?r.start_angle*180/Math.PI:null,end_angle:valid(r.end_angle)?r.end_angle*180/Math.PI:null,
            width:valid(r.width)?r.width:null,attachment:valid(r.attachment)?r.attachment:null,
            align:valid(r.alignment)?(r.alignment>=6?(r.alignment-6)%3:r.alignment):null,
            text:typeof r.text==='string'?r.text.slice(0,1000):'',closed:r.closed===true,
            height:valid(r.height)?r.height:null,rotation:valid(r.rotation)?r.rotation*180/Math.PI:0,
            radius:valid(r.radius)&&r.radius>0?r.radius:null,center:pts[0]};
        });
        const data={format:'dwg',entity_count:entities.length,editable_count:entities.filter(v=>v.actions.length).length,
          units:'工作站原始坐标',warnings:['外部清单仅用于选择句柄。执行前需在工作站复核实际图元与原图摘要。'],
          engine:String(input.engine||'AutoCAD'),editable:true,station:true,entities,bounds:total?bounds:[]};
        adjusted=null;selection=null;
        $('board').style.width='100%';
        $('export').disabled=true;
        $('actions').replaceChildren();
        cad(data);
      }catch(err){if(n===ticket)message(err.message,true);}
    };
  }
  function stationTask(r,action,parameters){
    const task={schema:'QA-DWG-STATION/1',source_sha256:context.record.sha256,handle:r.handle,type:r.type,layer:r.layer,action,parameters};
    if(action==='text'){
      if(!parameters.text.trim()||parameters.text===r.text||/[\\{}^\x00-\x1f]|%%|%<|>%/.test(parameters.text))
        return message('请指定有变化的单行纯文本。',true);
    }else if(!Object.values(parameters).every(v=>Number.isFinite(v)&&Math.abs(v)<=1e8)||
       (action==='move'?Math.max(Math.abs(parameters.dx),Math.abs(parameters.dy))<1e-8:
        parameters.radius<=1e-8||Math.abs(parameters.radius-r.radius)<1e-8))
        return message('请填写有效且有变化的位移或半径。',true);
    const link=document.createElement('a');
    link.download='job-'+r.handle+'.json';
    link.href=URL.createObjectURL(new Blob([JSON.stringify(task,null,2)],{type:'application/json'}));
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    message('已导出任务。请在原工作站核对后用 dwg_station.py apply 执行。尚未生成修改版。');
  }
  function cad(data){
    const rows=data.entities;
    stage(null,1.38);
    const [xmin,ymin,xmax,ymax]=data.bounds?.length===4?data.bounds:[0,0,1,1];
    const scale=Math.min(1140/Math.max(xmax-xmin,.0001),810/Math.max(ymax-ymin,.0001));
    const point=p=>[600+(p[0]-(xmin+xmax)/2)*scale,435-(p[1]-(ymin+ymax)/2)*scale];
    function glyph(r,i){
      const pts=(r.points||[]).map(point);
      let shape='';
      if(r.type==='CIRCLE'&&(r.center||pts.length)){
        const [x,y]=r.center?point(r.center):pts[0];
        shape=`<circle cx="${x}" cy="${y}" r="${r.radius*scale}"/>`;
      }else if(r.type==='ARC'&&r.center&&r.radius){
        const a=Number(r.start_angle),b=Number(r.end_angle);
        const arc=t=>point([r.center[0]+r.radius*Math.cos(t*Math.PI/180),r.center[1]+r.radius*Math.sin(t*Math.PI/180)]);
        const radius=r.radius*scale;
        if(Number.isFinite(a+b))shape=`<path d="M${arc(a)} A${radius},${radius} 0 ${(b-a+360)%360>180?1:0} 0 ${arc(b)}"/>`;
      }else if(pts.length&&r.text){
        const size=Math.max(5,Math.min(40,(r.height||2.7)*scale));
        const cols=r.width?Math.max(3,Math.floor(r.width*scale/size)):32;
        const lines=r.text.split('\n').flatMap(line=>line.match(new RegExp('.{1,'+Math.min(cols,1000)+'}','gu'))||['']).slice(0,12);
        const align=r.attachment?(r.attachment-1)%3:r.align||0;
        const start=r.attachment?size*(.86-Math.floor((r.attachment-1)/3)*lines.length*.6):0;
        const spans=lines.map((line,j)=>'<tspan x="0" y="'+(start+j*size*1.22)+'">'+esc(line)+'</tspan>').join('');
        shape=`<text transform="translate(${pts[0].join(' ')}) rotate(${-Number(r.rotation||0)})" text-anchor="${['start','middle','end'][align]||'start'}" style="font-size:${size}px">${spans}</text>`;
      }else if(pts.length>1){
        shape=`<polyline points="${(r.closed?[...pts,pts[0]]:pts).map(p=>p.join(',')).join(' ')}"/>`;
      }else if(pts.length)shape=`<circle cx="${pts[0][0]}" cy="${pts[0][1]}" r="4"/>`;
      return shape?`<g data-entity="${i}">${shape}<title>${esc(r.handle+' · '+r.type+' · '+r.layer)}</title></g>`:'';
    }
    $('board').innerHTML=(data.bounds?.length?'':'<p class="da-loading">暂缺可核对的模型坐标，请从右侧清单选择句柄或导入工作站清单。</p>')+'<svg id="da-model" viewBox="0 0 1200 870" role="img" aria-label="可点选的图元定位简图">'+rows.map(glyph).join('')+'</svg>';
    $('caption').innerHTML='<b>模型空间定位简图</b>　几何按图纸单位显示，字形、块、弧线与未解码对象须在 CAD 中核对。'+notes(data.warnings);
    $('aside').innerHTML=`<strong>${esc(data.format.toUpperCase())} · ${esc(data.entity_count)} 个图元 · ${answer.restriction?0:esc(data.editable_count)} 个可选改</strong>
      <small>${esc(data.engine)}　·　单位 ${esc(data.units)}</small>
      <label><input type="checkbox" id="da-editable"> 只看可修改图元</label>${filters}<div id="da-editor"></div>`;
    if(data.format==='dwg')stationInput();
    const clear=()=>{
      adjusted=null;
      $('actions').replaceChildren();
      $('model').querySelector('[data-entity="-1"]')?.remove();
      $('caption').querySelector('.da-receipt')?.remove();
    };
    const pick=r=>{
      clear();
      const idx=rows.indexOf(r);
      for(const el of $('model').querySelectorAll('[data-entity]'))el.classList.toggle('da-hot',+el.dataset.entity===idx);
      const station=!!data.station;
      const valid=data.editable&&!answer.restriction&&r.actions.length;
      const panel=$('editor');
      panel.innerHTML='<b>'+esc(r.type+' · '+r.handle+' · '+r.layer)+'</b><small>'+esc(entityInfo(r))+'</small>';
      if(!valid){message(answer.restriction||'当前图元只读。复杂 DWG 可导入原生工作站清单后导出任务。',true);return;}
      panel.insertAdjacentHTML('beforeend','<select id="da-action" aria-label="修改方式">'+r.actions.map(a=>'<option value="'+esc(a)+'">'+esc(actions[a])+'</option>').join('')+'</select><div id="da-inputs"></div><button class="primary" id="da-preview">试改副本并回读</button>');
      if(station)$('preview').textContent='导出 AutoCAD 工作站任务';
      const input=(id,label,value)=>`<label>${label}<input id="da-${id}" type="number" step="any" required value="${esc(value)}"></label>`;
      const update=()=>{
        clear();
        const act=$('action').value;
        $('inputs').innerHTML=act==='move'?input('dx','ΔX',0)+input('dy','ΔY',0):
          act==='text'?'<label>新标注<input type="text" id="da-text" maxlength="240" required></label>':input('radius','新半径',r.radius);
        if(act==='text')$('text').value=r.text||'';
        message(station?'工作站清单仅用于生成任务，未调用本机 CAD。':'核对原图句柄及单位，修改仅作用于工作副本。');
      };
      $('action').onchange=update;
      $('inputs').oninput=clear;
      update();
      $('preview').onclick=async()=>{
        clear();
        const n=ticket,action=$('action').value,args={};
        for(const field of $('inputs').querySelectorAll('input')){
          if(!field.reportValidity())return;
          args[field.id.slice(3)]=field.type==='text'?field.value:field.valueAsNumber;
        }
        if(station)return stationTask(r,action,args);
        message('正在改绘工作副本并检查其他图元…');
        $('aside').inert=$('board').inert=$('toolbar').inert=true;
        $('archives').disabled=true;
        try{
          const res=await apiPost(endpoint+'entity-preview',{...body(),handle:r.handle,action,...args});
          if(n!==ticket)return;
          adjusted=res;
          const report=res.edit.feedback.report;
          $('caption').insertAdjacentHTML('afterbegin',receipt(report));
          $('caption').scrollTop=0;
          $('model').insertAdjacentHTML('beforeend',glyph(report.after,-1));
          $('actions').innerHTML='<button id="da-review">复核与建模</button> <button id="da-adopt" class="primary">查看交付文件</button>';
          $('review').onclick=()=>bridge({previewId:adjusted.preview_id});
          $('adopt').onclick=()=>{const value=adjusted;reset();adopt(value);};
          message('已回读副本。橙色为原图，绿色为改后。'+(res.files.includes('dwg')?'附 DWG 复核文件。':'仅输出 DXF 副本。'));
        }catch(e){if(n===ticket)message(e.message,true);}
        finally{if(n===ticket){
          $('aside').inert=$('board').inert=$('toolbar').inert=false;
          $('archives').disabled=false;
        }}
      };
    };
    const refresh=()=>{
      selection=null;
      const selectable=$('editable').checked?rows.filter(r=>r.actions.length&&data.editable&&!answer.restriction):rows;
      list(selectable,r=>[r.handle+' · '+r.type+' · '+r.layer,(r.text||r.label||entityInfo(r))],pick,'搜索句柄、图层或标注');
    };
    $('editable').onchange=refresh;
    $('model').onclick=e=>{
      const i=e.target.closest('[data-entity]')?.dataset.entity;
      if(i!=null&&rows[i])pick(rows[i]);
    };
    refresh();
    message(data.station?'已核对工作站清单的原件摘要。选择图元生成离线任务。':answer.restriction||
      (data.editable?'选择图元检查原始属性。仅支持经回读验证的修改。':'原件在本机只读。可载入匹配的 AutoCAD 工作站清单。'));
  }
  sheet.oncancel=e=>{
    e.preventDefault();
    const back=sheet.querySelector('#cb-back');
    if(back)back.click();
    else reset();
  };
  return {mount,reset,receipt};
};
