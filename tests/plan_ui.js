// Render the dashboard from fixture data without a browser or external libraries.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const box = {};
const context = vm.createContext({$: () => box, esc: s => String(s).replaceAll('<', '&lt;')});
vm.runInContext(fs.readFileSync('web/work.js', 'utf8'),context);
function render(plan){
  context.plan=plan;
  vm.runInContext('finder.plan=plan; showPlans()',context);
  return box.innerHTML;
}
const goals = ['week','month','year','3y','5y','10y'].map((horizon,i)=>({title:'Test '+horizon, id:'g'+i,horizon,progress:i/5}));
const page=render({goals});
for(const g of goals) assert.ok(page.includes(g.title));
assert.ok(page.includes('100%') && page.includes('reviewme://goal?id=g0'));
const local=render({draft:true,goals:[{title:'<local>',horizon:'month'}]});
assert.ok(local.includes('&lt;local>') && local.includes('草稿') && !local.includes('0%'));
console.log('All six horizons, progress, deep links and local drafts passed.');
