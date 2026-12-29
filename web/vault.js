'use strict';
(()=>{
const by=id=>document.getElementById(id);
const send=(action,data={})=>request('transfer-'+action,data);
let defaults, busy=false, poll, items=[],seq=0;
const bind=(id,fn)=>{by(id).onclick=run(fn)};
function lock(flag){
  busy=flag;
  for(const id of ['backupLocal','backupCloud','verifyFile','restoreFile','forgetKey','reloadVault'])by(id).disabled=flag;
  for(const id of ['verifyFile','restoreFile'])by(id).disabled=flag||!by('versions').value;
}
function show(s){
  const p=s.status||{};
  by('vState').textContent={done:'已完成',error:'需要检查',working:'处理中',restarting:'恢复中'}[p.stage]||'准备备份';
  by('vState').parentNode.parentNode.dataset.state=p.stage||'';
  by('vTime').textContent=(p.time||'').replace('T',' ');
  by('vProgress').textContent=p.message||'可备份到本地，也可以加密后同步到 OSS。';
  by('vFile').textContent=p.file||'';
  by('rememberKey').checked=s.remembered;
  by('vaultKey').placeholder=s.remembered?'已在本机保存，留空沿用':'至少 10 个字符';
  lock(s.busy);
}
function describe(){
  const f=items.find(v=>v.name===by('versions').value);
  by('selectedFile').textContent=f?f.name+(f.incremental?' · 增量备份（含共享数据包）':' · '+(f.size/1048576).toFixed(1)+' MB'):'';
  lock(busy);
}
async function list(){
  const id=++seq;
  by('versions').innerHTML='<option value="">正在读取…</option>';items=[];describe();
  try{
    const r=await send('list',{folder:by('folder').value.trim(),cloud:by('origin').value==='oss'});
    if(id!==seq)return;
    items=r.items;
    by('versions').innerHTML=items.map(v=>'<option value="'+esc(v.name)+'">'+esc(v.name.replace(/^LinkHub-/,'').replace(/-(.{8})\.lhb(\.idx)?$/,' · $1')+(v.incremental?' · 增量':''))+'</option>').join('')||'<option value="">没有找到备份</option>';
    describe();
  }catch(e){if(id===seq)by('versions').innerHTML='<option value="">读取失败，请检查配置</option>';throw e}
}
function connection(){
 const form=by('bucketForm'),v=state.profiles.backup||{};
 by('backupSource').innerHTML='<option value="">单独设置</option>'+cloud.filter(id=>['both','oss'].includes(state.profiles[id]?.mode)).map(id=>'<option value="'+id+'">复用 '+app(id).name+' 存储桶和密钥</option>').join('');
 for(const k of ['region','endpoint','bucket','prefix','key','secret']){
   const f=form.elements.namedItem(k);
   f.value=v[k]||(k==='prefix'?'linkhub-backup/':'');
   if(v.filled?.includes(k))f.placeholder='已保存，留空沿用';
 }
 toggle();
}
function toggle(){
 for(const label of document.querySelectorAll('#bucketForm .connection')){
  label.hidden=!!by('backupSource').value;
  label.querySelector('input').disabled=label.hidden;
 }
}
async function monitor(){
 let retry=0;
 for(;;){
  await new Promise(r=>setTimeout(r,1500));
  let s;
  try{s=await send('settings');retry=0}
  catch(e){
   by('vProgress').textContent='正在等待 LinkHub 服务重新连接…';
   if(++retry>200){lock(false);throw Error('连接超时，请重新打开 LinkHub 检查恢复记录')}
   continue;
  }
  show(s);
  if(!s.busy){await refresh();await list();return}
 }
}
function follow(){if(!poll)poll=monitor().finally(()=>poll=null);return poll}
async function init(){
 defaults=await send('settings');
 by('folder').value=defaults.folder;
 by('rememberKey').checked=defaults.remembered;
 show(defaults);connection();
 if(defaults.busy)await follow();else await list();
}
async function start(action,cloudTarget){
 if(busy)return;
 const name=by('versions').value,make=action==='backup';
 const password=by(make?'vaultKey':'restoreKey').value;
 if(make&&password!==by('vaultRepeat').value)throw Error('两次迁移密码不一致');
 const body={folder:by('folder').value.trim(),cloud:make?cloudTarget:by('origin').value==='oss',name,password,keep:by('rememberKey').checked,incremental:by('incremental').checked};
 if(action==='restore'){
  if(!confirm('确认从 '+name+' 恢复六款软件？将先保存恢复前备份，替换同名数据并重启本机服务。'))return;
  body.confirm=name;
 }
 if(make&&cloudTarget&&!state.profiles.backup)throw Error('请先展开下方的备份专用 OSS 配置并保存');
 lock(true);
 try{
  await send(action,body);
  by('vaultKey').value=by('vaultRepeat').value=by('restoreKey').value='';
  by('vState').textContent='处理中';by('vProgress').textContent='正在准备…';by('vFile').textContent='';
  if(make)by('origin').value=cloudTarget?'oss':'local';
  await follow();
 }catch(e){lock(false);throw e}
}
by('bucketForm').onsubmit=run(async e=>{
 e.preventDefault();
 const profile=await request('save',{app:'backup',mode:'oss',...Object.fromEntries(new FormData(e.currentTarget))});
 state.profiles.backup=profile.profile;connection();notice('备份专用 OSS 方案已在本机加密保存。');
 if(by('origin').value==='oss')await list();
});
by('backupSource').onchange=toggle;
by('origin').onchange=run(list);by('folder').onchange=run(list);by('versions').onchange=describe;
bind('reloadVault',list);
bind('defaultFolder',async()=>{by('folder').value=defaults.default;await list()});
bind('backupLocal',()=>start('backup',false));bind('backupCloud',()=>start('backup',true));
bind('verifyFile',()=>start('verify'));bind('restoreFile',()=>start('restore'));
bind('forgetKey',async()=>{await send('preferences',{folder:by('folder').value,forget:true});await init();notice('已清除本机保存的迁移密码')});
async function model(enable){
 const r=await send('engine',{enable});
 by('modelBadge').textContent=r.online?'已连接':r.enabled?'等待服务':r.installed?'已暂停':'未找到模型';
 by('aiInfo').textContent=r.model+' · 127.0.0.1:'+r.port+' · 未填写 API 时默认使用本机，已启用的自定义服务优先。空闲五分钟后释放推理资源。';
 by('startAi').disabled=!r.installed||r.online;by('stopAi').disabled=!r.enabled;
}
bind('startAi',()=>model(true));bind('stopAi',()=>model(false));
document.addEventListener('click',run(async e=>{
 const id=e.target.closest('button')?.dataset.tab;
 if(!id||!state)return;
 if(id==='vault')await init();
 else{by('vaultKey').value=by('vaultRepeat').value=by('restoreKey').value='';by('bucketForm').reset()}
 if(id==='network')await model();
}));
})();
