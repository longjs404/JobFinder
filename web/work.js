'use strict';

let finder = {mode:'postdoc', plan:{goals:[]}, apps:{}};
const workKinds = {part:'兼职', freelance:'自由职业', consult:'咨询', contract:'合同项目', full:'全职', all:'其他 / 不限'};
const appLabels = {reviewme:'ReviewMe', researchnote:'ResearchNote', hydrospeak:'HydroSpeak', interviewmate:'InterviewMate', litdesk:'LitDesk'};
function options(map, selected) {
  return Object.entries(map).map(([k,v]) => `<option value="${esc(k)}" ${selected===k?'selected':''}>${esc(v)}</option>`).join('');
}

function showPlans() {
  const plan = finder.plan;
  const groups = [['短期','本周 · 本月',['week','month']],['中期','本年',['year']],['长期','三至十年',['3y','5y','10y']]];
  const cards = groups.map(([name, horizon, periods]) => {
    const goals = plan.goals.filter(g => periods.includes(g.horizon));
    const rows = goals.map(g => {
      if(plan.draft) return '<div class="goal"><span>'+esc(g.title)+'</span><small>草稿</small></div>';
      const value = Math.round(Math.max(0,Math.min(1,Number(g.progress)||0))*100);
      return `<a class="goal" href="reviewme://goal?id=${encodeURIComponent(g.id)}"><span>${esc(g.title)}</span><b>${value}%</b><progress max="100" value="${value}"></progress></a>`;
    });
    return `<section><div class="horizon">${name}<small>${horizon}</small></div>
      ${rows[0] || '<a class="small" href="reviewme://plan?period=week">在 ReviewMe 设置目标 ↗</a>'}
      ${rows.length>1?`<details><summary>其余 ${rows.length-1} 项</summary>${rows.slice(1).join('')}</details>`:''}</section>`;
  }).join('');
  const box = $('#horizons');
  if (box._snapshot === cards) return;
  box._snapshot=cards;
  box.innerHTML=`<div class="plans">${cards}</div>`;
}

async function refreshFinder(){
  finder=await api('/api/finder');
  showPlans();
}
function paintMode(page) {
  const other = page==='work' || (['hub','tasks','settings'].includes(page) && finder.mode==='other');
  $$('[data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode===(other?'other':'postdoc'))));
  $$('.rail a').forEach(a=>{
    const p=a.dataset.page;
    a.hidden = p==='work' ? !other : other && !['settings','tasks','hub'].includes(p);
  });
}

async function startFinder(){
  await refreshFinder();
  $$('[data-mode]').forEach(b=>b.onclick=async()=>{
    const m=b.dataset.mode;
    const r=await act(()=>post('/api/mode/'+m));
    if(!r)return;
    finder.mode=m;
    const target=m==='other'?'#/work':'#/overview';
    if(location.hash===target)route(); else location.hash=target;
  });
  if(!location.hash && finder.mode==='other') history.replaceState(null,'','#/work');
  route();
  window.addEventListener('focus',()=>act(refreshFinder));
  setInterval(()=>{if(!document.hidden)act(refreshFinder);},60000);
}

function viewWork(v) {
  const s=finder.search||{};
  v.innerHTML=`<div class="page-head"><div><h1>其他工作与副业</h1><p>搜集岗位线索，核实原文后再加入申请计划。此模式暂停博后定时采集。</p></div>
    <button class="btn" id="addWork">＋ 录入岗位</button></div>
    <form class="searchbox btn-row" id="workSearch">
      <input type="search" name="keywords" required maxlength="180" aria-label="方向" placeholder="如 Python 数据分析、遥感制图" value="${esc(s.keywords || '')}">
      <select name="work_type" aria-label="工作类型">${options(workKinds,s.work_type||'part')}</select>
      <input type="text" name="location" aria-label="地区" placeholder="地区不限" value="${esc(s.location||'')}">
      <label><input type="checkbox" name="remote" ${s.remote?'checked':''}> 远程</label>
      <button class="btn primary">搜索岗位</button></form>
    <div id="workFeedback" role="status"></div>
    <div class="btn-row workfilters"><input type="search" id="workFilter" placeholder="在已收录的岗位中查找">
    <select id="statusFilter">${options({'':'全部进度',...L.status},'')}</select>
    <select id="typeFilter">${options({'':'所有类型',...workKinds},'')}</select>
    <button id="workRefresh" class="btn">刷新</button><span class="muted" id="workTotal"></span></div>
    <div id="workList"></div>`;
  let items=[];
  function draw() {
    const q=$('#workFilter').value.trim().toLowerCase(), status=$('#statusFilter').value, kind=$('#typeFilter').value;
    const rows=items.filter(j=>(!status?j.status!=='ignored':j.status===status)&&(!kind||kind===j.work_type)&&
      [j.title,j.org_name,j.notes,j.description,j.location].join(' ').toLowerCase().includes(q));
    $('#workTotal').textContent=rows.length+' 条';
    const box=$('#workList');
    box.innerHTML=rows.map(j=>`<article class="workitem"><div class="btn-row"><span class="tag">${esc(workKinds[j.work_type])}</span>
       <strong>${esc(L.status[j.status])}</strong> ${j.deadline?'截止 '+esc(j.deadline):''}</div>
       <h3><a target="_blank" rel="noopener noreferrer" href="${esc(safeUrl(j.url))}">${esc(j.title)} ↗</a></h3>
       <div>${[j.org_name,j.location,j.salary].filter(Boolean).map(esc).join(' · ')}</div>
       <p class="muted">${esc((j.description||'').slice(0,320))}</p>
       <p>${esc(j.notes)}</p><div class="btn-row"><button class="btn" data-edit="${j.id}">编辑与跟进</button>
       <button class="btn primary" data-share="${j.id}">发送到 LinkHub</button></div></article>`).join('')||
       '<div class="empty">暂无匹配的岗位。可搜索关键词或直接录入招聘链接。</div>';
    $$('[data-edit]',box).forEach(b=>b.onclick=()=>edit(rows.find(j=>j.id===+b.dataset.edit)));
    $$('[data-share]',box).forEach(b=>b.onclick=()=>shareJob('other',rows.find(j=>j.id===+b.dataset.share)));
  }
  async function reload(){
    const data=await act(()=>api('/api/work'));
    if(!data || !$('#workList') || data.length===items.length && JSON.stringify(data)===JSON.stringify(items) && $('#workList').childNodes.length)return;
    items=data;draw();
  }
  function edit(j={}) {
    const fields=[['title','岗位名','text'],['url','招聘链接','url'],['org_name','单位或客户','text'],['location','地点','text'],['salary','报酬','text'],['deadline','截止日期','date']];
    workDialog(j.id?'编辑与跟进':'录入岗位',fields.map(([k,n,t])=>`<label>${n}<input name="${k}" type="${t}" value="${esc(j[k])}" ${['title','url'].includes(k)?'required':''}></label>`).join('')+
      `<label>工作类型<select name="work_type">${options(workKinds,j.work_type||'part')}</select></label>
      <label>申请进度<select name="status">${options(L.status,j.status||'interested')}</select></label>
      <label>本地备注<textarea name="notes">${esc(j.notes)}</textarea></label>`,'保存',async data=>{
        await post('/api/work',{...data,id:j.id});await reload();toast('已保存');
      });
  }
  $('#workSearch').onsubmit=async e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(e.target));
    data.remote=!!data.remote;
    const r=await act(()=>post('/api/work/search',data));
    if(!r || !$('#workFeedback'))return;
    finder.search=data;
    $('#workFeedback').innerHTML=`${r.seeded.work?'已加入搜索队列，结果将自动显示':'相同搜索已在队列中'}。${S.ov?.bridge.connected?'':'请连接 Chrome 扩展。'}<a href="#/tasks">查看任务</a>`;
  };
  $('#workRefresh').onclick=reload;
  $('#addWork').onclick=()=>edit();
  ['workFilter','statusFilter','typeFilter'].forEach(x=>$('#'+x).oninput=draw);
  reload();S.timers.push(setInterval(()=>{if(!document.hidden)reload();},6000));
}

function workDialog(title,html,button,submit){
  const dlg=$('#dlg'), form=$('#dlgBody');
  form.innerHTML=`<h2>${esc(title)}</h2><div class="workfields">${html}</div>
   <p role="alert" id="formError"></p><div class="btn-row"><button type="button" class="btn" id="closeWork">取消</button>
   <button class="btn primary" id="saveWork">${button}</button></div>`;
  $('#closeWork').onclick=()=>dlg.close();
  form.onsubmit=async e=>{
    e.preventDefault(); const button=$('#saveWork');button.disabled=true;
    try{await submit(Object.fromEntries(new FormData(form)));dlg.close();}
    catch(err){$('#formError').textContent=err.message;button.disabled=false;}
  };
  dlg.addEventListener('close',()=>{form.onsubmit=null;},{once:true});
  dlg.showModal();
}

async function shareJob(mode,j){
  await refreshFinder();
  const routes={};
  for(const [id,app] of Object.entries(finder.apps)){
    for(const [kind,label] of Object.entries(app.routes))routes[id+'/'+kind]=appLabels[id]+' · '+label;
  }
  if(!Object.keys(routes).length){location.hash='#/hub';toast('没有已登记的接收功能');return;}
  const goals=finder.plan.draft ? [] : finder.plan.goals;
  workDialog('发送到 LinkHub',`<label>接收功能<select name="route" id="sendTo">${options(routes,'reviewme/task')}</select></label>
    <div class="small muted">${esc(j.title)} · 仅发送岗位名称、链接和下面确认的内容</div><div id="shareFields"></div>`,'发送', async data=>{
      const [target,kind]=data.route.split('/');
      const r=await post('/api/share/'+mode+'/'+j.id,{...data,target,kind});
      toast(r.warning||(r.duplicate?'已发送过，未重复创建':'已写入对方收件箱'));
    });
  function fields(){
    const kind=$('#sendTo').value.split('/')[1];
    const text=kind==='paper'||kind==='sentence'?'':[j.org_name,j.location,j.deadline?'截止 '+j.deadline:'',kind==='note'?(j.description||'').slice(0,1800):''].filter(Boolean).join('\n');
    $('#shareFields').innerHTML=`${kind==='task'?`<label>关联 ReviewMe 目标<select name="goal"><option value="">暂不关联</option>${goals.map(g=>`<option>${esc(g.title)}</option>`).join('')}</select></label>`:''}
      ${['task','action'].includes(kind)?`<label>跟进日期<input type="date" name="due" value="${esc(j.deadline)}"></label>`:''}
      <label>${kind==='paper'?'论文 DOI':kind==='sentence'?'英文原句':'发送内容'}<textarea rows="5" name="text">${esc(text)}</textarea></label>`;
  }
  $('#sendTo').onchange=fields;fields();
}
async function viewHub(v){
  await refreshFinder();if(S.page!=='hub')return;
  v.innerHTML=`<div class="page-head"><div><h1>LinkHub</h1><p>共用目录 · ${esc(finder.root)}</p></div><button class="btn" id="hubRefresh">重新检查</button></div>
    ${Object.entries(finder.apps).map(([id,a])=>`<article class="workitem"><strong>${appLabels[id]} ${esc(a.version)}</strong>
    <p>${a.registered?Object.values(a.routes).map(esc).join(' · ')||'未登记可接收的功能':'未登记，请在电脑上启动应用并检查联动目录'}</p>
    ${id==='reviewme' && !a.routes.task?'请使用支持接收待办的 ReviewMe 版本并重新登记。':''}</article>`).join('')}`;
  $('#hubRefresh').onclick=()=>viewHub(v);
}
