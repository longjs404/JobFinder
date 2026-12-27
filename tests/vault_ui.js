'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const html=fs.readFileSync('web/hub.html','utf8'),elements={},events=[],calls=[];
const id=k=>elements[k];
for(const [,key] of html.matchAll(/id="(\w+)"/g)){
 assert.ok(!id(key),key);
 elements[key]={value:'',reset(){},parentNode:{parentNode:{dataset:{}}},elements:{namedItem(){return {}}}};
}
const record='LinkHub-20261228-050000-abcdef12.lhb';
const data={apps:[{id:'reviewme',name:'ReviewMe'}],profiles:{reviewme:{mode:'oss'}},ports:[],services:[],plan:{goals:[]}};
const folder='C:/backups';
const env={
 document:{getElementById:id,querySelector:s=>id(s.slice(1)),querySelectorAll:()=>[],
           addEventListener(t,f){if(t==='click')events.push(f)}},
 location:{port:8766},setInterval(){},setTimeout(fn,ms){if(ms===1500)fn()},clearTimeout(){},
 fetch:async(url,opts)=>{
  const op=url.split('/').pop(),payload=JSON.parse(opts.body);
  calls.push({op,payload});
  const reply={status:data,'transfer-settings':{folder,default:folder,status:{},busy:false},
               'transfer-list':{items:[{name:record,size:5242880}]},'transfer-engine':{online:true,installed:true,enabled:true,port:18798,model:'local'}};
  return {ok:true,json:async()=>reply[op]||{}};
 },
 confirm:()=>false
};
vm.createContext(env);
for(const file of ['hub','vault'])vm.runInContext(fs.readFileSync('web/'+file+'.js','utf8'),env);
async function tab(tab){for(const f of events)await f({target:{closest:()=>({dataset:{tab}})}})}
setImmediate(async()=>{
 await tab('vault');
 assert.equal(id('folder').value,folder);
 assert.match(id('backupSource').innerHTML,/ReviewMe/);
 assert.match(id('versions').innerHTML,/abcdef12/);
 id('vaultKey').value='testing-password';
 await id('backupLocal').onclick();
 assert.ok(!calls.some(c=>c.op==='transfer-backup'));
 id('vaultRepeat').value=id('vaultKey').value;
 await id('backupLocal').onclick();
 assert.equal(calls.find(c=>c.op==='transfer-backup').payload.cloud,false);
 assert.equal(id('vaultKey').value,'');
 id('versions').value=record;id('versions').onchange();
 await id('restoreFile').onclick();
 assert.ok(!calls.some(c=>c.op==='transfer-restore'));
 env.confirm=()=>true;
 await id('restoreFile').onclick();
 assert.equal(calls.find(c=>c.op==='transfer-restore').payload.confirm,record);
 await tab('network');
 assert.match(id('aiInfo').textContent,/18798/);
 assert.equal(id('modelBadge').textContent,'已连接');
 console.log('Backup UI, password checks, restore consent and model controls passed');
});
