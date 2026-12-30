'use strict';
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cloud=['reviewme','researchnote','hydrospeak'];
const desc={reviewme:'维护目标、复盘与待办',researchnote:'整理会议、研究笔记和行动项',litdesk:'索引 EndNote 文献，接收 DOI',hydrospeak:'保存英文原句与口语练习',interviewmate:'接收面试资料与术语',jobfinder:'寻找博后、兼职和其他工作'};
let state,timer;
function notice(t){clearTimeout(timer);$('#msg').hidden=false;$('#msg').textContent=t;timer=setTimeout(()=>$('#msg').hidden=true,9000)}
async function request(action,body={}){
 const res=await fetch('/api/linkhub/'+action,{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-PF':'1'},body:JSON.stringify(body)});
 const data=await res.json();if(!res.ok)throw Error(data.detail||'未完成');return data;
}
function run(f){return async e=>{try{await f(e)}catch(err){notice(err.message)}}}
async function tab(id){
 for(const s of document.querySelectorAll('main section'))s.hidden=s.id!==id;
 for(const b of document.querySelectorAll('[data-tab]'))b.setAttribute('aria-current',b.dataset.tab===id?'page':'false');
 if(id!=='sync')$('#form').reset();
 if(id==='cloudFiles')await browse();
 if(id==='sync')editor();
}
function app(id){return state.apps.find(a=>a.id===id)}
function icon(a){return '<img src="/api/linkhub/icon/'+a.id+'" alt="">'}
function redraw(){
 const p=state.plan;
 $('#stamp').textContent=p.draft?'来自本机草案':'由 ReviewMe 维护 · '+(p.updated?new Date(p.updated).toLocaleString('zh-CN'):'等待首次同步');
 $('#goals').innerHTML=[['短期','本周 · 本月',['week','month']],['中期','本年',['year']],['长期','三至十年',['3y','5y','10y']]].map(([label,h,periods])=>{
  const g=p.goals.find(g=>periods.includes(g.horizon)),v=Math.round(Math.min(1,Math.max(0,Number(g?.progress)||0))*100);
  const href=g?.id?'reviewme://goal?id='+encodeURIComponent(g.id):'reviewme://plan?period=week';
  return '<article><div class="row">'+label+'<small>'+h+' · '+v+'%</small></div><a href="'+href+'">'+esc(g?.title||'添加目标 ↗')+'</a><progress aria-label="'+label+'" value="'+v+'" max="100"></progress></article>'
 }).join('');
 $('#root').textContent=state.root;
 $('#count').textContent=state.apps.filter(a=>a.running).length+' / 6 运行中';
 $('#apps').innerHTML=state.apps.map(a=>'<article><div class="top"><div class="app">'+icon(a)+'<div><h3>'+a.name+'</h3><small>'+esc(a.version||'尚未登记')+'</small></div></div><span class="badge '+(a.running?'':'off')+'">'+(a.running?'运行中':a.installed?'未启动':'未找到')+'</span></div><p class="desc">'+desc[a.id]+'</p><p class="routes">'+esc(a.routes.join(' · ')||(a.id==='jobfinder'?'向其他软件发送岗位资料':'尚无接收功能登记'))+'</p><small class="'+(a.failed?'warn':'')+'">'+(a.id==='jobfinder'?'本机服务 · '+location.port:'待处理 '+a.pending+'　失败 '+a.failed)+'</small><div class="bottom">'+(cloud.includes(a.id)?'<button data-sync="'+a.id+'">统一同步</button>':'<small>本机联动</small>')+'<button data-open="'+a.id+'" '+(a.installed?'':'disabled')+'>打开 ↗</button></div></article>').join('');
 $('#ports').innerHTML=state.ports.map(([n,p])=>'<div class="row"><b>'+esc(n)+'</b><span>'+esc(p)+'</span></div>').join('');
 $('#services').innerHTML=state.services.map(s=>'<button data-open="'+s.id+'" '+(s.installed&&!s.running?'':'disabled')+'>'+s.name+(s.running?' · 运行中':s.installed?' · 启动':' · 未安装')+'</button>').join('');
 if(state.warning)notice(state.warning);
}
async function refresh(){
 state=await request('status');redraw();
}
async function launch(id){
 if(id==='jobfinder'){location.href='/';return}
 const service=state.services.find(s=>s.id===id);
 if(service&&!confirm('启动 '+service.name+'？它可能监听局域网地址，请先确认网络环境。'))return;
 const reply=await request('launch',{app:id});notice(reply.tray?'已在运行，请从系统托盘打开。':id==='all'?'已请求后台启动，跳过正在运行的实例。':'已请求打开 '+(service||app(id)).name);setTimeout(run(refresh),3200);
}
function privacy(){
 const show=$('#syncPrivacy').value==='password';
 $('#syncPassword').hidden=!show;
 $('#channelPassword').disabled=!show;
 $('#channelPassword').required=show&&!state.account?.encrypted;
 if(!show)$('#channelPassword').value='';
}
function editor(){
 const a=state.account||{},v=state.profiles[a.source]||{};
 $('#form').reset();
 $('#accountState').textContent=a.managed?'已统一管理 · '+v.bucket+' · '+v.endpoint:'保存一次即可为三款同步应用和整套备份分配目录。';
 $('#accountFields').hidden=!!a.managed;
 $('#accountEdit').hidden=!a.managed;
 $('#sharedBucket').value=v.bucket||'';
 $('#sharedEndpoint').value=v.endpoint||'';
 $('#sharedKey').placeholder=$('#sharedSecret').placeholder=v.bucket?'已保存，留空沿用':'必填';
 $('#channelPassword').placeholder=a.encrypted?'已保存，留空沿用':'至少 6 个字符';
 $('#sharedMinutes').value=a.minutes||30;$('#sharedAuto').value=a.auto==='manual'?'manual':'auto';
 $('#syncPrivacy').value=a.encrypted?'password':'plain';
 $('#channels').innerHTML=Object.entries(a.prefixes||{}).map(([id,path])=>'<div><b>'+esc(id==='backup'?'六款软件备份':app(id)?.name)+'</b><small>'+esc(path)+'</small></div>').join('');
 privacy();
}
$('#accountEdit').onclick=()=>{$('#accountFields').hidden=!$('#accountFields').hidden};
$('#syncPrivacy').onchange=privacy;
$('#form').onsubmit=run(async e=>{
 e.preventDefault();
 const fields=Object.fromEntries(new FormData(e.currentTarget));
 if(!confirm('统一使用 '+fields.bucket+' 的四个目录？当前云端内容保持不变。'+(fields.encryption==='plain'?'日常同步不额外加密。':'请保留原有口令。')))return;
 await request('account-save',{...fields,confirm:'apply'});
 $('#form').reset();$('#hideCode').click();await refresh();editor();$('#refreshPair').click();
 notice('已保存。请重开运行中的桌面应用，手机重新扫码后采用新设置。');
});
let objects=[],more='',generation=0;
function selection(){
 const ids=Array.from(document.querySelectorAll('#objects input:checked')).map(n=>n.value);
 $('#removeCloud').disabled=!ids.length;
 $('#cloudSummary').textContent='已加载 '+objects.length+' 个对象 · 已选 '+ids.length;
 return ids;
}
function drawHistory(){
 const q=$('#cloudSearch').value.trim().toLowerCase();
 const match=objects.filter(v=>v.name.toLowerCase().includes(q));
 $('#objects').innerHTML=match.map(v=>'<label class="object"><input type="checkbox" value="'+esc(v.id)+'" '+(v.reason?'disabled':'')+'><span>'+esc(v.name)+'<small>'+esc(v.reason||new Date(v.modified).toLocaleString('zh-CN'))+'</small></span><span>'+esc((v.size/1024).toFixed(1))+' KiB</span></label>').join('')||'<p>当前没有匹配文件</p>';
 $('#cloudMore').hidden=!more;selection();
}
async function browse(next=false){
 const id=++generation,app=$('#cloudScope').value;
 const v=state.profiles[app]||{};
 $('#cloudBucket').textContent=state.account?.managed?v.bucket+' / '+v.prefix:'请先保存统一账户';
 if(!next){more='';objects=[];$('#cloudSearch').value=''}
 $('#objects').innerHTML='';$('#cloudMore').hidden=true;$('#removeCloud').disabled=true;
 if(!state.account?.managed){$('#cloudSummary').textContent='等待配置';return}
 $('#cloudSummary').textContent='正在读取…';
 try{
  const r=await request('history-list',{app,cursor:more});
  if(id!==generation)return;
  objects=objects.concat(r.items);more=r.cursor;drawHistory();
 }catch(e){if(id===generation)$('#cloudSummary').textContent='未能加载';throw e}
}
$('#cloudScope').onchange=$('#cloudReload').onclick=run(()=>browse());
$('#cloudMore').onclick=run(()=>browse(true));
$('#objects').onchange=selection;$('#cloudSearch').oninput=drawHistory;
$('#removeCloud').onclick=run(async()=>{
 const ids=selection(),app=$('#cloudScope').value,v=state.profiles[app];
 if(!ids.length||ids.length>100)throw Error('每次请选择 1 到 100 个文件');
 const names=objects.filter(o=>ids.includes(o.id)).map(o=>o.name);
 if(!confirm('从 '+v.bucket+'/'+v.prefix+' 删除 '+ids.length+' 个对象？此操作可能无法撤销。同步记录或附件丢失会影响其他设备。\n'+names.slice(0,8).join('\n')+(names.length>8?'\n…':'')))return;
 $('#removeCloud').disabled=true;
 const r=await request('history-delete',{app,ids,bucket:v.bucket,confirm:v.prefix});
 notice('已删除 '+r.deleted+' 个对象。'+r.error);
 await browse();
});
$('#openCloud').onclick=run(()=>tab('cloudFiles'));
document.addEventListener('click',run(async e=>{
 const b=e.target.closest('button');if(!b||!state)return;
 if(b.dataset.tab)await tab(b.dataset.tab);
 if(b.dataset.open)await launch(b.dataset.open);
 if(b.dataset.sync)await tab('sync');
}));
$('#refresh').onclick=run(refresh);
$('#all').onclick=run(()=>launch('all'));
run(refresh)();setInterval(()=>{if(!document.hidden&&!$('#home').hidden)run(refresh)()},30000);
