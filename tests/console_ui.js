'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const html=fs.readFileSync('web/hub.html','utf8'),elements={};
for(const [,id] of html.matchAll(/id="(\w+)"/g))elements['#'+id]={id,reset(){},hidden:false};
const apps=['reviewme','researchnote','litdesk','hydrospeak','interviewmate','jobfinder'].map(id=>({id,name:id,running:true,routes:['收件'],installed:true}));
const data={apps,services:[],ports:[['JobFinder','TCP 8766']],plan:{goals:['month','year','5y'].map(horizon=>({title:'<test>'+horizon,horizon}))},profiles:{researchnote:{mode:'oss',filled:['secret']}}};
const env={document:{querySelector:s=>elements[s]??null,querySelectorAll:()=>[],addEventListener(){}},location:{port:8766},setInterval(){},setTimeout(){},clearTimeout(){},fetch:async()=>({ok:true,json:async()=>data})};
elements['[name=mode]']={value:'oss'};
vm.createContext(env);
vm.runInContext(fs.readFileSync('web/hub.js','utf8'),env);
setImmediate(()=>{
 assert.match(elements['#count'].textContent,/6 \/ 6/);
 assert.equal((elements['#apps'].innerHTML.match(/data-open=/g)||[]).length,6);
 assert.equal((elements['#goals'].innerHTML.match(/&lt;test&gt;/g)||[]).length,3);
 for(const id of ['reviewme','hydrospeak','researchnote']){
  vm.runInContext("selected='"+id+"';editor()",env);
  const html=elements['#inputs'].innerHTML;
  assert.equal(html.includes('name="reuse"'),id!=='researchnote');
  assert.equal(html.includes('name="token"'),id!=='reviewme');
  assert.equal(html.includes('name="password"'),id!=='hydrospeak');
  assert.equal(elements['#copy'].disabled,id!=='researchnote');
 }
 console.log('LinkHub dashboard, goals, escaping and per-app forms passed');
});
