'use strict';
(()=>{
const el=id=>document.getElementById(id), bind=(id,fn)=>el(id).onclick=run(fn);
const show=(id,value)=>{el(id).textContent=value};
const opt=(value,label)=>'<option value="'+esc(value)+'">'+esc(label)+'</option>';
const research=(op,data={})=>request('research-'+op,data);
let lab,editing={},refs=[],stage='',pending=null,viewId=0,qrTimeout,qrVersion=0,poll;
const noteLink=id=>'researchnote://entry?id='+encodeURIComponent(id);
function summary(row){
  return '<button type="button" class="'+(row.review?'overdue':'')+'" data-idea="'+esc(row.id)+'"><b>'+esc(row.title)+'</b><small>'+esc([row.review?'到期回看':'',row.phase,row.state,row.due,row.next].filter(Boolean).join(' · '))+'</small></button>';
}
function draw(){
  const active=lab.cards.filter(r=>!['暂停','完成'].includes(r.state));
  const draft=lab.drafts[lab.phases.indexOf(lab.phase)];
  show('phaseTitle',lab.phase+' · 科研进度');
  show('stageGoal',(lab.goals[lab.phase]||'【草案】'+draft)+'　·　'+active.length+' 项在推进，'+active.filter(r=>r.review).length+' 项待回看，'+lab.fresh.length+' 条原始想法待整理');
  el('nextSteps').innerHTML=active.slice(0,3).map(summary).join('')||lab.fresh.slice(0,2).map((_,i)=>'<button data-fresh="'+i+'">整理 ResearchNote 想法 '+(i+1)+' ↗</button>').join('');
  const filter=el('findIdea').value.trim().toLowerCase();
  el('ideas').innerHTML=lab.cards.filter(r=>JSON.stringify(r).toLowerCase().includes(filter)).map(summary).join('')||'<p>暂无匹配记录</p>';
  el('fresh').innerHTML=lab.fresh.map((n,i)=>[n,i]).filter(([n])=>n.body.toLowerCase().includes(filter)).map(([n,i])=>'<button data-fresh="'+i+'"><b>'+esc(n.body.slice(0,80))+'</b><small>整理并关联文献 ↗</small></button>').join('')||'<p>没有未整理的想法</p>';
  if(lab.warnings.length)notice(lab.warnings.join(' '));
}
function changeStage(s){
  stage=s;
  el('stages').innerHTML=lab.phases.map(k=>'<button data-stage="'+k+'" class="'+(k===s?'main':'')+'">'+k+(k===lab.phase?' · 当前':'')+'</button>').join('');
  el('phaseGoal').value=lab.goals[s]||'';
  el('phaseGoal').placeholder='【草案】'+lab.drafts[lab.phases.indexOf(s)];
  show('phaseHint','填入自己的目标，或留空保留草案。只有点击保存才会切换。');
}
function drawRefs(){
  el('citations').innerHTML=refs.map((p,i)=>'<div><div class="row"><a href="'+esc(p.link||paperLink(p))+'">'+esc(p.title||p.doi)+' ↗</a><button type="button" data-drop="'+i+'">移出本次记录</button></div><small>'+esc([p.first_author,p.year,p.journal,p.doi].filter(Boolean).join(' · '))+'</small><input data-locator="'+i+'" aria-label="原文位置" placeholder="页码、图号、段落或证据摘要" maxlength="800" value="'+esc(p.locator||'')+'"></div>').join('');
}
function paperLink(p){return 'litdesk://paper?'+new URLSearchParams({doi:p.doi||'',title:p.title||''}).toString()}
async function edit(r={}){
  const current=++viewId;
  editing=r;refs=(r.papers||[]).map(p=>({...p}));
  el('noteJump').hidden=!r.source;if(r.source)el('noteJump').href=noteLink(r.source);
  show('editTitle',r.id?'追加进展':'记录想法');
  el('ideaName').value=r.title||'';
  el('ideaBody').value=r.detail||'';
  el('ideaState').innerHTML=lab.states.map(s=>opt(s,s)).join('');
  el('ideaState').value=r.state||lab.states[0];
  const goals=state?.plan?.goals||[];
  el('ideaGoal').innerHTML=opt('','暂不关联')+goals.map(g=>opt(g.id,g.title)).join('')+
    (r.goal&&!goals.some(g=>g.id===r.goal)?opt(r.goal,r.goalTitle+' · 旧目标'):'');
  el('ideaGoal').value=r.goal||'';
  el('progressText').value='';el('progressText').required=!!r.id;
  el('nextText').value=r.next||'';
  el('dueOn').value=r.due||lab.nextWeek;
  el('paperTerm').value='';show('papers','');show('history','');
  el('makeTask').disabled=!r.id||!r.next;
  drawRefs();
  if(pending){show('papers','已从 LitDesk 带入一篇文献。可选择已有想法或新建，保存后关联。');attach(pending)}
  if(r.id){
    const log=await research('history',{id:r.id});
    if(viewId===current)el('history').innerHTML='<h3>历史进展</h3>'+log.items.reverse().map(e=>'<div><b>'+esc(e.time+' · '+e.phase+' · '+e.state)+'</b><p>'+esc(e.update||e.detail)+'</p><small>'+esc(e.next)+' · '+e.papers.length+' 篇文献</small></div>').join('');
  }
}
function newNote(n){return edit({source:n.id,title:n.body.split('\n')[0].slice(0,100),detail:n.body})}
function attach(p){
  if(!refs.some(r=>r.uid===p.uid))refs.push({...p});
  drawRefs();
}
let matches=[];
bind('findPaper',async()=>{
  matches=(await research('papers',{q:el('paperTerm').value.trim()})).items;
  el('papers').innerHTML=matches.map((p,i)=>'<button type="button" data-paper="'+i+'"><b>＋ '+esc(p.title)+'</b><small>'+esc([p.first_author,p.year,p.journal,p.doi].filter(Boolean).join(' · '))+'</small></button>').join('')||'<p>没有找到有效文献，请核对 DOI 或标题。</p>';
});
el('paperTerm').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();el('findPaper').click()}};
el('citations').oninput=e=>{const i=e.target.dataset.locator;if(i!=null)refs[i].locator=e.target.value};
el('findIdea').oninput=draw;
bind('savePhase',async()=>{
  lab=await research('phase',{phase:stage,goal:el('phaseGoal').value,rev:lab.rev});draw();changeStage(lab.phase);notice('已保存当前阶段，之前的研究进展仍在');
});
el('ideaForm').onsubmit=run(async e=>{
  e.preventDefault();
  const v=id=>el(id).value.trim();
  const payload={rev:lab.rev,id:editing.id||'',source:editing.source||'',title:v('ideaName'),detail:v('ideaBody'),state:v('ideaState'),goal:v('ideaGoal'),next:v('nextText'),due:v('dueOn'),update:v('progressText'),papers:refs.map(p=>({uid:p.uid,locator:p.locator||''}))};
  lab=await research('save',payload);
  const newest=lab.cards.find(r=>r.rev===lab.rev);
  pending=null;draw();await edit(newest);notice('已保存进展并保留历史版本');
});
bind('makeTask',async()=>{
  if(!editing.id||!editing.next)return;
  if(!confirm('将已保存的下一步加入 ReviewMe？\n'+editing.next+' · '+(editing.due||'今天')))return;
  await research('task',{id:editing.id});notice('已送入 ReviewMe 收件箱');
});
bind('exportLab',async()=>notice('可在此位置阅读和复制 · '+(await research('export')).path));
bind('reloadLab',async()=>{lab=await research('status');draw();changeStage(lab.phase);await edit(lab.cards.find(r=>r.id===editing.id))});
for(const id of ['newIdea','capture'])bind(id,async()=>{tab('lab');await edit();el('ideaName').focus()});

function hide(){
  qrVersion++;clearTimeout(qrTimeout);el('qrImage').removeAttribute('src');el('qrShow').hidden=true;
}
bind('hideCode',hide);
document.addEventListener('visibilitychange',()=>{if(document.hidden)hide()});
async function pairing(){
  hide();
  const r=await request('pair-options');
  el('lanAddress').innerHTML=r.ips.map(ip=>opt(ip,ip)).join('')||opt('','未检测到局域网地址');
  el('pairs').innerHTML=r.items.map(p=>'<div><b>'+esc(p.label)+'</b><p>'+esc(p.reason||(p.port?'TCP '+p.port+(p.online?' · 监听中':' · 服务未启动'):'OSS 配置'))+'</p><div class="buttons">'+
    (p.port&&!p.online&&['researchnote','hydrospeak'].includes(p.id)?'<button data-service="'+p.id+'hub">启动服务</button>':'')+
    '<button data-qr="'+p.id+'" data-title="'+esc(p.label)+'" '+(p.reason?'disabled':'')+'>显示二维码</button></div></div>').join('');
}
bind('refreshPair',pairing);
el('lanAddress').onchange=hide;
async function qr(b){
  const app=b.dataset.qr;
  if(!confirm('仅在自己的手机上扫描。'+(app!=='interviewmate'?'二维码含 OSS 密钥和同步口令。':'二维码含服务地址和配对口令。')+'隐藏后凭据仍有效，切勿分享截图。'))return;
  hide();const now=qrVersion;
  const r=await request('pair-code',{app,address:el('lanAddress').value,confirm:app});
  if(now!==qrVersion||document.hidden)return;
  el('qrImage').src=r.image;show('qrTitle',b.dataset.title+' · 手机扫码');
  show('qrHint','手机端打开同步设置或连接电脑，点击扫码。60 秒后自动隐藏。');
  el('qrShow').hidden=false;qrTimeout=setTimeout(hide,60000);el('qrShow').scrollIntoView({block:'nearest'});
}
async function bank(op='status',key=''){
  clearTimeout(poll);
  const r=await request('model-'+op,{key});
  el('modelBank').innerHTML=r.items.map((m,i)=>'<div><b>'+['轻量','均衡','高容量'][i]+' · '+m.key+'B</b><p>'+(m.size/1e9).toFixed(2)+' GB · '+m.version+'</p><div class="buttons">'+(m.selected?'<b>已选择</b>':m.installed?'<button data-model="activate" data-key="'+m.key+'">切换</button>':'')+((!m.installed||m.update)?'<button data-model="download" data-key="'+m.key+'">'+(m.update?'更新':'下载')+'</button>':'')+'</div></div>').join('');
  show('modelInfo',r.message+(r.percent?' · '+r.percent+'%':''));
  for(const node of document.querySelectorAll('[data-model],#checkModel'))node.disabled=r.busy;
  el('pauseModel').hidden=!(r.busy&&r.message.includes('下载'));
  if(r.busy)poll=setTimeout(run(()=>bank()),1800);
  else if(!el('network').hidden){
    const m=await request('transfer-engine');
    show('modelBadge',m.online?'已连接':m.enabled?'等待服务':'已暂停');
    show('aiInfo',m.model+' · 本机 127.0.0.1:'+m.port+' · 空闲五分钟后释放推理资源');
    el('startAi').disabled=!m.installed||m.online;el('stopAi').disabled=!m.enabled;
  }
}
bind('checkModel',()=>bank('check'));bind('pauseModel',()=>bank('pause'));
document.addEventListener('click',run(async e=>{
  const b=e.target.closest('button');if(!b)return;
  const d=b.dataset;
  if(d.tab&&state){
    hide();
    if(d.tab==='sync')await pairing();
    if(d.tab==='network')await bank();
  }
  if(d.sync){hide();await pairing()}
  if(d.service){await launch(d.service);setTimeout(run(pairing),3200)}
  if(d.qr)await qr(b);
  if(d.model)await bank(d.model,d.key);
  if(d.stage)changeStage(d.stage);
  if(d.idea){tab('lab');await edit(lab.cards.find(r=>r.id===d.idea))}
  if(d.fresh!=null){tab('lab');await newNote(lab.fresh[d.fresh])}
  if(d.drop!=null){if(refs[d.drop]?.uid===pending?.uid)pending=null;refs.splice(+d.drop,1);drawRefs()}
  if(d.paper!=null)attach(matches[d.paper]);
}));
async function deep(){
  const q=new URLSearchParams(location.hash.slice(1));
  if(location.hash==='#network'){tab('network');await bank();return}
  if(!q.has('research')&&!q.has('paper')&&!q.has('idea'))return;
  tab('lab');
  if(q.has('paper')){
    const paper=(await research('papers',{uid:q.get('paper')})).items[0];
    if(!paper)throw Error('LitDesk 未找到这篇有效文献');
    pending=paper;await edit({title:'',detail:''});
    const linked=lab.cards.filter(r=>r.papers.some(p=>p.uid===paper.uid));
    if(linked.length){el('findIdea').value=paper.doi||paper.title;draw();notice('已找到关联想法，也可继续新建')}
  }
  if(q.has('idea')){
    const id=q.get('idea'),r=lab.cards.find(r=>r.source===id),n=lab.fresh.find(n=>n.id===id);
    if(r)await edit(r);else if(n)await newNote(n);else notice('请先刷新 ResearchNote 记录');
  }
}
run(async()=>{
  lab=await research('status');
  if(!state)await refresh();
  draw();changeStage(lab.phase);await edit(lab.cards[0]);await deep();
  window.addEventListener('hashchange',run(deep));
  setInterval(run(async()=>{if(!document.hidden&&!el('home').hidden){const latest=await research('status');if(latest.rev!==lab.rev){notice("其他窗口已更新科研档案，请刷新后再编辑");return}lab=latest;draw()}}),60000);
})();
})();