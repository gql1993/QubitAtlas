'use strict';

// Coordinates are normalized to the exact page displayed, never interpreted as CAD dimensions.
window.createDrawingMarkups = function({api,apiPost,esc}){
  const dialog=document.createElement('dialog');
  dialog.id='dm-dialog';
  dialog.setAttribute('aria-label','原图圈注');
  document.body.append(dialog);
  const endpoint='/drawing-edits/markups';
  const $=id=>dialog.querySelector('#dm-'+id);
  let token=0,items=[],origin,rec,active,anchor,pending=false,zoomed=false;
  function message(text){ $('status').textContent=text; }
  function reset(){
    ++token;
    if(dialog.open)dialog.close();
    dialog.replaceChildren();
    anchor=origin=rec=active=null;
    items=[];
    pending=zoomed=false;
  }
  function clearSelection(){
    active=anchor=null;
    $('draft').hidden=true;
    $('save').disabled=true;
  }
  function place(el,bbox){
    const [x,y,w,h]=bbox;
    Object.assign(el.style,{left:x*100+'%',top:y*100+'%',width:w*100+'%',height:h*100+'%'});
    el.hidden=false;
  }
  function select(bbox){
    active=bbox;
    place($('draft'),active);
    $('save').disabled=pending||!$('note').value.trim();
  }
  function point(e){
    const r=$('image').getBoundingClientRect(),clamp=t=>Math.min(1,Math.max(0,t));
    return [clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)];
  }
  function move(e){
    if(!anchor||anchor.id!==e.pointerId)return;
    const [x,y]=point(e),a=anchor.x,b=anchor.y;
    select([Math.min(x,a),Math.min(y,b),Math.abs(x-a),Math.abs(y-b)]);
  }
  function zoom(){
    zoomed=!zoomed;
    $('canvas').classList.toggle('dm-large',zoomed);
    $('zoom').textContent=zoomed?'适应窗口':'放大审图';
    const focus=active?$('draft'):$('marks').querySelector('.dm-focus');
    if(focus)focus.scrollIntoView({block:'center',inline:'center'});
  }
  function render(){
    $('marks').replaceChildren();
    $('count').textContent='本页批注 · '+items.length;
    $('notes').innerHTML=items.map((s,i)=>`<button type="button" data-dm-index="${i}"><b>${i+1}</b>
      <span>${esc(s.note)}<small>${esc(s.actor_id)}　${esc(new Date(s.created_at).toLocaleString('zh-CN',{dateStyle:'short',timeStyle:'short'}))}</small></span></button>`).join('');
    for(const [i,entry] of items.entries()){
      const box=document.createElement('span');
      box.className='dm-box';
      box.innerHTML='<b>'+(i+1)+'</b>';
      place(box,entry.bbox);
      $('marks').appendChild(box);
    }
    $('export').disabled=$('json').disabled=!items.length;
  }
  async function list(n){
    const result=await api(endpoint+'?'+new URLSearchParams(origin));
    if(n!==token)return;
    if(result.sha256!==rec.sha256)throw new Error('原图摘要已变，请重新识别。');
    items=result.items;
    render();
  }
  async function save(){
    const note=$('note').value.trim();
    if(!active||pending||!note||anchor)return;
    const n=token;
    pending=true;
    $('close').disabled=$('save').disabled=$('clear').disabled=$('note').disabled=true;
    message('正在核对原图修订并登记批注…');
    try{
      await apiPost(endpoint,{...origin,note,bbox:active});
      if(n!==token)return;
      clearSelection();
      $('note').value='';
      await list(n);
      if(n===token)message('已登记到当前修订。点右侧批注可定位。');
    }catch(e){if(n===token)message('请核对批注记录。'+e.message);}
    finally{
      if(n===token){
        pending=false;
        $('close').disabled=$('clear').disabled=$('note').disabled=false;
        $('save').disabled=!active||!$('note').value.trim();
      }
    }
  }
  function download(blob,name){
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=name;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  function exportNotes(png){
    const name='QA-review-'+rec.sha256.slice(0,12)+'-p'+rec.page;
    if(!png){
      const record={...origin,filename:rec.filename,sha256:rec.sha256,coordinates:'normalized top-left x,y,width,height',items};
      download(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}),name+'.json');
      return;
    }
    const img=$('image'),c=document.createElement('canvas'),g=c.getContext('2d');
    const w=2000,h=Math.round(w*img.naturalHeight/img.naturalWidth);
    const lines=[];
    g.font='25px sans-serif';
    for(const [i,it] of items.entries()){
      let line=(i+1)+'   '+it.actor_id+'   ';
      for(const ch of it.note){
        if(ch==='\n'||g.measureText(line+ch).width>w-90){lines.push(line);line='     ';}
        if(ch!=='\n')line+=ch;
      }
      lines.push(line);
    }
    if(h>7000||h+lines.length*40>12000)return message('图幅或批注超出单张图片范围，请导出批注清单。');
    c.width=w;c.height=h+160+lines.length*40;
    g.fillStyle='white';g.fillRect(0,0,w,c.height);
    g.fillStyle='#102e51';g.font='bold 29px sans-serif';
    g.fillText('审图批注 · 第 '+rec.page+' 页 · '+rec.filename+' · 仅供复核',38,42,w-76);
    g.font='22px monospace';g.fillText('SHA-256  '+rec.sha256,38,79);
    try{
      g.translate(0,95);
      g.drawImage(img,0,0,w,h);
      for(const [i,it] of items.entries()){
        const [x,y,b,a]=it.bbox;
        g.strokeStyle='#d83228';g.lineWidth=4;g.strokeRect(x*w,y*h,b*w,a*h);
        const left=Math.min(w-47,x*w),top=Math.max(0,y*h-35);
        g.fillStyle='#bf2c21';g.fillRect(left,top,46,35);
        g.font='bold 24px sans-serif';g.fillStyle='white';g.fillText(String(i+1),left+8,top+26,34);
      }
      g.fillStyle='#193b5f';g.font='25px sans-serif';
      lines.forEach((line,i)=>g.fillText(line,40,h+42+i*40,w-80));
      c.toBlob(blob=>{if(blob)download(blob,name+'.png');},'image/png');
    }catch{message('浏览器未能导出该预览，请使用批注清单。');}
  }
  async function open(context,imageURL,selected){
    reset();
    const n=token;
    rec=context.record;
    origin={...context.source,fingerprint:context.fingerprint};
    dialog.innerHTML=`<header><div><strong>原图圈注 · 第 ${rec.page} 页</strong>　${esc(rec.filename)}
       <small>${esc(rec.revision_id)} · SHA-256 ${esc(rec.sha256.slice(0,12))}</small></div>
       <button id="dm-zoom" type="button">放大审图</button><button id="dm-close" type="button">关闭</button></header>
      <div class="dm-main"><div id="dm-area"><div id="dm-canvas">
        <img id="dm-image" alt="本页审图底稿" draggable="false">
        <div id="dm-marks"></div><span id="dm-draft" class="dm-box" hidden></span>
      </div></div>
      <aside><label for="dm-note">框选区域，填写修改意见</label>
      <textarea id="dm-note" rows="3" maxlength="240" placeholder="例如：此处标注与时序图不一致，请核对。"></textarea>
      <div class="dm-actions"><button id="dm-clear">重选</button><button id="dm-save" class="primary" disabled>登记批注</button></div>
      <div id="dm-status" role="status">正在核对原图…</div>
      <b id="dm-count">本页批注</b><div id="dm-notes"></div>
      <div class="dm-actions"><button id="dm-export" disabled>导出审图 PNG</button><button id="dm-json" disabled>批注清单</button></div>
      <small>批注随修订保留。只含已登记意见，不改变图纸或审批状态。</small></aside></div>`;
    dialog.showModal();
    $('close').onclick=reset;
    $('image').src=imageURL;
    try{
      await Promise.all([$('image').decode(),list(n)]);
      if(token!==n)return;
    }catch(e){if(n===token)message('无法加载圈注。'+e.message);return;}
    message('在图上拖出矩形。放大后可用滚动条平移。');
    if(selected){
      select(selected);
      zoom();
      message('已采用文字所在区域，也可重新框选。');
    }
    $('zoom').onclick=zoom;
    $('save').onclick=save;
    $('clear').onclick=clearSelection;
    $('note').oninput=()=>$('save').disabled=pending||!active||!$('note').value.trim();
    $('notes').onclick=e=>{
      const b=e.target.closest('[data-dm-index]');
      if(!b)return;
      for(const el of dialog.querySelectorAll('.dm-focus'))el.classList.remove('dm-focus');
      const mark=$('marks').children[Number(b.dataset.dmIndex)];
      mark.classList.add('dm-focus');
      b.classList.add('dm-focus');
      mark.scrollIntoView({block:'center',inline:'center'});
    };
    $('export').onclick=()=>exportNotes(true);
    $('json').onclick=()=>exportNotes(false);
    const canvas=$('canvas');
    canvas.onpointerdown=e=>{
      if(e.button!==0||!e.isPrimary||pending)return;
      clearSelection();
      const [x,y]=point(e);
      anchor={x,y,id:e.pointerId};
      canvas.setPointerCapture(e.pointerId);
    };
    canvas.onpointermove=move;
    canvas.onpointercancel=clearSelection;
    canvas.onpointerup=e=>{
      if(!anchor||anchor.id!==e.pointerId)return;
      move(e);
      anchor=null;
      const [, ,w,h]=active;
      if(w*canvas.clientWidth<3||h*canvas.clientHeight<3){
        clearSelection();message('请拖动框选需要批注的区域。');return;
      }
      message('蓝色选框尚未登记。填写意见后点“登记批注”。');
      $('note').focus({preventScroll:true});
    };
  }
  dialog.oncancel=e=>{e.preventDefault();if(!pending)reset();};
  return {open,reset};
};
