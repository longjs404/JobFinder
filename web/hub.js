'use strict';
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cloud=['reviewme','researchnote','hydrospeak'];
const desc={reviewme:'维护目标、复盘与待办',researchnote:'整理会议、研究笔记和行动项',litdesk:'索引 EndNote 文献，接收 DOI',hydrospeak:'保存英文原句与口语练习',interviewmate:'接收面试资料与术语',jobfinder:'寻找博后、兼职和其他工作'};
let state,selected=cloud[0],timer;
function notice(t){clearTimeout(timer);$('#msg').hidden=false;$('#msg').textContent=t;timer=setTimeout(()=>$('#msg').hidden=true,9000)}
async function request(action,body={}){
 const res=await fetch('/api/linkhub/'+action,{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-PF':'1'},body:JSON.stringify(body)});
 const data=await res.json();if(!res.ok)throw Error(data.detail||'未完成');return data;
}
function run(f){return async e=>{try{await f(e)}catch(err){notice(err.message)}}}
function tab(id){
 for(const s of document.querySelectorAll('main section'))s.hidden=s.id!==id;
 for(const b of document.querySelectorAll('[data-tab]'))b.setAttribute('aria-current',b.dataset.tab===id?'page':'false');
 if(id!=='sync'){$('#form').reset();$('#code').value=''}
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
 $('#apps').innerHTML=state.apps.map(a=>'<article><div class="top"><div class="app">'+icon(a)+'<div><h3>'+a.name+'</h3><small>'+esc(a.version||'尚未登记')+'</small></div></div><span class="badge '+(a.running?'':'off')+'">'+(a.running?'运行中':a.installed?'未启动':'未找到')+'</span></div><p class="desc">'+desc[a.id]+'</p><p class="routes">'+esc(a.routes.join(' · ')||(a.id==='jobfinder'?'向其他软件发送岗位资料':'尚无接收功能登记'))+'</p><small class="'+(a.failed?'warn':'')+'">'+(a.id==='jobfinder'?'本机服务 · '+location.port:'待处理 '+a.pending+'　失败 '+a.failed)+'</small><div class="bottom">'+(cloud.includes(a.id)?'<button data-sync="'+a.id+'">同步配置</button>':'<small>本机联动</small>')+'<button data-open="'+a.id+'" '+(a.installed?'':'disabled')+'>打开 ↗</button></div></article>').join('');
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
function editor(){
 const v=state.profiles[selected]||{},hs=selected==='hydrospeak',review=selected==='reviewme';
 $('#cloud').innerHTML=cloud.map(k=>'<button data-sync="'+k+'" aria-current="'+(k===selected?'page':'false')+'">'+icon(app(k))+app(k).name+'</button>').join('');
 $('#caption').innerHTML='<h3>'+app(selected).name+' · '+(state.profiles[selected]?'已保存本机方案':'新建本机方案')+'</h3><p>'+(hs?'使用原有 HS1 连接码，OSS 用作中转，必须提供 Hub 令牌。':review?'使用 RN1 连接码。复盘和科研笔记必须使用不同存储前缀。':'使用 RN1 连接码，可选择 Hub 直连、OSS 或同时使用。')+'</p>';
 const shared=cloud.filter(id=>id!==selected&&['oss','both'].includes(state.profiles[id]?.mode));
 const reuse=shared.length?'<label class="oss wide">OSS 配置来源<select name="reuse"><option value="">单独配置</option>'+shared.map(id=>'<option value="'+id+'">沿用 '+app(id).name+' 的存储桶与密钥</option>').join('')+'</select></label>':'';
 const modes=review?{oss:'阿里云 OSS'}:hs?{hub:'Hub 直连',oss:'OSS 中转',both:'Hub 与 OSS 中转'}:{oss:'阿里云 OSS',hub:'Hub 直连',both:'Hub 与 OSS'};
 const field=(k,label,group,placeholder='',password=false)=>'<label class="'+group+'">'+label+'<input autocomplete="'+(password?'new-password':'off')+'" type="'+(password?'password':'text')+'" name="'+k+'" placeholder="'+esc(v.filled?.includes(k)?'已保存，留空沿用':placeholder)+'" value="'+esc(password?'':v[k]??(k==='prefix'?selected+'/':''))+'"></label>';
 $('#inputs').innerHTML='<label class="wide">同步方式<select name="mode">'+Object.entries(modes).map(([k,t])=>'<option value="'+k+'" '+(v.mode===k?'selected':'')+'>'+t+'</option>').join('')+'</select></label>'+reuse+
 field('endpoint','Endpoint','oss','oss-cn-beijing.aliyuncs.com')+field('region','地域','oss','留空自动识别')+field('bucket','Bucket','oss','存储桶名称')+field('prefix','应用前缀','oss')+
 field('key','AccessKey ID','oss','',true)+field('secret','AccessKey Secret','oss','',true)+
 (review?'':field('urls','Hub 地址 · 多个用空格分隔','hub wide','http://主机地址:端口')+field('token','Hub 令牌',hs?'wide':'hub wide','',true))+
 (hs?'':field('password','原有同步加密口令 · 选填','wide','请勿更改已有数据的口令',true));
 const mode=$('[name=mode]');
 const source=$('#inputs [name=reuse]');
 const toggle=()=>{
  if(source&&mode.value==='hub')source.value='';
  for(const e of document.querySelectorAll('#inputs .hub,#inputs .oss')){
   const input=e.querySelector('input,select');
   const using=source?.value&&['key','secret','region','endpoint','bucket'].includes(input.name);
   e.hidden=!!using||mode.value!=='both'&&!e.classList.contains(mode.value);
   input.disabled=e.hidden;
  }
 };
 if(source)source.onchange=toggle;
 mode.onchange=toggle;toggle();$('#code').value='';$('#forget').disabled=$('#copy').disabled=!state.profiles[selected];
}
async function save(fields){
 const id=selected;
 if(fields.reuse&&!confirm('仅复制 '+app(fields.reuse).name+' 的 OSS 存储桶与访问密钥到当前方案。独立前缀、Hub 令牌与加密口令保持分开。继续？'))return;
 const out=await request('save',{app:id,...fields});
 state.profiles[id]=out.profile;
 if(selected===id)editor();notice('方案已加密保存在本机。复制连接码并导入目标应用后生效。');
}
document.addEventListener('click',run(async e=>{
 const b=e.target.closest('button');if(!b||!state)return;
 if(b.dataset.tab)tab(b.dataset.tab);
 if(b.dataset.open)await launch(b.dataset.open);
 if(b.dataset.sync){selected=b.dataset.sync;tab('sync')}
}));
$('#form').onsubmit=run(async e=>{e.preventDefault();await save(Object.fromEntries(new FormData(e.currentTarget)))});
$('#forget').onclick=run(async()=>{const id=selected;if(confirm('仅删除 '+app(id).name+' 的本机方案？软件原有配置和云端内容不变。')){await request('forget',{app:id});delete state.profiles[id];if(id===selected)editor();notice('已删除本机方案。')}});
$('#copy').onclick=run(async()=>{if(!confirm('连接码含凭据，可能进入剪贴板历史记录。确认复制？'))return;await request('copy',{app:selected});notice('已复制含凭据的连接码，请在对应应用中导入。使用后请清空剪贴板。')});
$('#import').onclick=run(async()=>{const code=$('#code').value.trim();if(!code)throw Error('请填写连接码');if(confirm('仅替换当前应用在 LinkHub 中保存的同步方案？'))await save({code})});
$('#target').onclick=run(()=>launch(selected));
$('#refresh').onclick=run(refresh);
$('#all').onclick=run(()=>launch('all'));
run(refresh)();setInterval(()=>{if(!document.hidden&&!$('#home').hidden)run(refresh)()},30000);
