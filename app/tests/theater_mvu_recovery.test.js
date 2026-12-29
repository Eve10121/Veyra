'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const dir = path.resolve(__dirname, '../web/static/theater');
require(path.join(dir, 'st-compat-shim'));
const rt = require(path.join(dir, 'mvu-runtime'));
const runner = require(path.join(dir, 'tavern-script-runner'));
const text = ops => '<UpdateVariable><JSONPatch>' + JSON.stringify(ops) + '</JSONPatch></UpdateVariable>';
const op = (op, path, value) => ({ op, path, value });
const seed = {stat_data:{world:{time:1},user:{bag:{},wallet:100,todo:{visit:true}},scene:{},report:{},old:{}}};
function makePhase() {
  const bus = {};
  const context = vm.createContext({TavernHelper:{},eventOn:(k,fn)=>bus[k]=fn});
  vm.runInContext('window=globalThis;\n'+fs.readFileSync(path.join(dir,'vendor/zod-4.4.3.min.js'),'utf8'),context);
  const tag=runner.buildRunnerSrcdoc([],{}).match(/<script>(\(function installMvuSchema[\s\S]+?)<\/script>/);
  vm.runInContext(tag[1]+
    "registerMvuSchema(z.object({old:z.string(),scene:z.object({level:z.number().prefault(3),note:z.string().optional(),actors:z.record(z.string().regex(/^id/),z.preprocess(v=>v,z.object({name:z.string()}).prefault({}))).optional()}),report:z.record(z.string(),z.any())}))",context);
  return async(event,args)=>{
    if(bus[event]) await bus[event](...args);
    return {args,listeners:bus[event]?1:0};
  };
}
const phase = makePhase();
test('record validation excludes MVU declarations, keeps them in snapshots and rejects invalid entries',async()=>{
  const meta={extensible:true,template:{name:'sample'}};
  const initial={stat_data:{old:'ok',report:{},scene:{actors:{$meta:meta,id1:{name:'A'}}}}};
  const result=await rt.initialize(initial,0,phase);
  assert.deepEqual(result.variables.stat_data.scene.actors.$meta,meta);
  assert.equal(result.variables.stat_data.scene.actors.id1.name,'A');
  assert.equal(result.variables.stat_data.scene.level,3);
  initial.stat_data.scene.actors.id2={name:123};
  await assert.rejects(rt.initialize(initial,0,phase),/actors\/id2\/name/);
});
const entries=[{comment:'rules[mvu_update]',content:'/report/items: {name: {description, type}}'}];
const settle=(previous,ops,mode='smart',removed)=>rt.settle({previous,mode,entries,phase,text:text(ops),removed});
const bad = op('insert','/user/bag/unknown/note','memo');
const clock = op('replace','/world/time',2);
test('EJS projections retain parent indentation, guard every source, and never execute the template',async()=>{
  const vars=globalThis.VeyraTheater.variables;
  const previous={stat_data:{...seed.stat_data,_ledger:{points:11,view:{tier:'silver'}},world:{time:1,_day:'Mon'}}};
  const entry={content:[
    'world:',
    '<%_',
    "var ledger=getvar('stat_data._ledger', {defaults:null}), view=ledger && ledger.view ? ledger.view : null;",
    'throw Error("must not execute");',
    '_%>',
    '<%_ if (view) { _%>',
    '  score: <%- Math.round(Number(ledger.points) || 0) %>（<%= view.tier %>） # 自动算，唯读，供剧情参考',
    '  label: <%- view.tier %> # read-only',
    "  weekday: <%- getvar('stat_data.world._day') %>",
    '  viewers: <%- ledger.live.viewers %> # 只读',
    '<%_ } _%>',
  ].join('\n')};
  const paths=()=>[...vars.mvuDisplayBindings(previous.stat_data,[entry]).keys()];
  assert.deepEqual(paths(),['/stat_data/world/score','/stat_data/world/label','/stat_data/world/weekday']);
  const result=await rt.settle({previous,phase,mode:'smart',entries:[entry],text:text([
    clock,op('delta','/user/wallet',15),op('replace','/world/score','invented'),
    op('replace','/_ledger/view/tier','fake'),op('replace','/_ledger/points',42)])});
  assert.equal(result.variables.stat_data.user.wallet,115);
  assert.equal(result.variables.stat_data.world.time,2);
  assert.deepEqual(result.variables.stat_data._ledger,previous.stat_data._ledger);
  assert.equal(result.diagnostics.filter(x=>x.ignoredDisplay).length,3);
  assert.equal(result.partial,false);
  previous.stat_data._ledger.live={viewers:0};
  assert.ok(paths().includes('/stat_data/world/viewers'));
  previous.stat_data.world.score=0;
  assert.ok(!paths().includes('/stat_data/world/score'));
  entry.content=entry.content.replace('label:','newLabel:');
  assert.ok(paths().includes('/stat_data/world/newLabel'));
  entry.enabled=false;
  assert.deepEqual(paths(),[]);
});
test('dynamic EJS, public data, mixed sources and conflicting aliases never authorize skipping a credit conflict',async()=>{
  const previous={stat_data:{...seed.stat_data,_log:{n:44},_other:{n:12}}};
  const header="world:\n<% const a=getvar('stat_data._log') || {}; %>\n";
  const good='  total: <%- a.n %> # 只读';
  const ops=[op('delta','/user/wallet',100),op('replace','/world/total',12)];
  const run=entries=>rt.settle({previous,phase,mode:'smart',text:text(ops),entries});
  for (const body of [
    '  total: <%- a.n %>', '  total: <%- a[key] %> # 只读',
    '  total: <%- calculate(a.n) %> # 只读',
    "  total: <%- getvar('stat_data.world.time') %> # 只读",
    "  total: <%- a.n %> (<%- getvar('stat_data.world.time') %>) # 只读",
    '<% a = another; %>\n'+good,
    '  <%- key %>:\n  '+good,
    good+'\n'+good.replace('a.n',"getvar('stat_data._other.n')"),
  ]) await assert.rejects(run([{content:header+body}]),/无法执行/);
  await assert.rejects(run([{content:'world:\n'+good+"\n<% const a=getvar('stat_data._log'); %>"}]),/无法执行/);
  assert.equal((await run([{content:header+good}])).variables.stat_data.user.wallet,200);
  assert.equal(previous.stat_data.user.wallet,100);
});
test('display labels do not double-count script totals or block independent credits',async()=>{
  const display={content:'stats:\n  summary: {{format_message_variable::stat_data.stats._computed}}'};
  const previous={stat_data:{...seed.stat_data,stats:{_computed:'two'}}};
  const label=op('replace','/stats/summary','three');
  const credit=op('delta','/user/wallet',50);
  const run=(items,opts={})=>rt.settle({previous,phase,mode:'smart',text:text(items),entries:[display],...opts});
  let calls=0;
  for(const mode of ['smart','tavern','smart']){
    const result=await run([clock,credit,label],{mode,confirmPaths:()=>{calls++;return '[]'}});
    assert.equal(result.partial,false);
    assert.equal(result.variables.stat_data.user.wallet,150);
    assert.equal(result.variables.stat_data.world.time,2);
    assert.deepEqual(result.variables.stat_data.stats,{_computed:'two'});
    assert.equal(result.diagnostics[0].ignoredDisplay,true);
    assert.equal(result.diagnostics[0].index,2);
    assert.equal(result.content,text([clock,credit,label]));
  }
  assert.equal(calls,0);
  assert.equal(previous.stat_data.user.wallet,100);
  const direct=await run([credit,op('replace','/stats/_computed','bad'),op('insert',label.path,'bad')]);
  assert.deepEqual(direct.variables.stat_data.stats,{_computed:'two'});
  assert.equal(direct.diagnostics.length,2);
  const guard=require('../web/static/theater/prompt-pipeline').mvuDisplayGuard(previous.stat_data,[display]);
  assert.match(guard,/\/stats\/summary/);
  assert.doesNotMatch(guard,/_computed|two/);
  const conflict={content:display.content.replace('_computed','_other')};
  for (const opts of [{mode:'strict'},{entries:[{...display,enabled:false}]},{entries:[display,conflict]},
    {entries:[{content:display.content.replace('stats:','other:')}]},
    {previous:{stat_data:{...seed.stat_data,stats:{}}}}]) {
    await assert.rejects(run([credit,label],opts),/无法执行/);
  }
  await assert.rejects(run([credit,label,op('replace','/stats/unknown','bad')]),/无法执行/);
  await assert.rejects(run([credit,{op:'move',from:'/stats/_computed',path:'/stats/new'}]),/无法执行/);
  const real=await run([label],{previous:{stat_data:{...seed.stat_data,stats:{_computed:'two',summary:'one'}}}});
  assert.equal(real.variables.stat_data.stats.summary,'three');
  const optional=await run([op('replace','/scene/note','yes')],{
    entries:[{content:'scene:\n  note: {{format_message_variable::stat_data.scene._note}}'}],
    previous:{stat_data:{...seed.stat_data,scene:{_note:'old'}}}});
  assert.equal(optional.variables.stat_data.scene.note,'yes');
});
const misplaced=op('replace','/wrong/list/item/status','private-new');
const reviewBase={stat_data:{...seed.stat_data,jobs:{item:{status:'private-old',count:0}}}};
const review=overrides=>rt.settle({previous:reviewBase,mode:'smart',entries,phase,
  text:text([clock,misplaced]), ...overrides});
test('one bounded path review, no values or prose sent, single settlement and deterministic replay',async()=>{
  let calls=0;
  const result=await review({confirmPaths:async input=>{
    calls++;
    assert.deepEqual(JSON.parse(input),[{id:'1:1',op:'replace',path:misplaced.path,reason:'目标不存在',target:'/stat_data/jobs/item/status'}]);
    return '["1:1"]';
  }});
  assert.equal(calls,1);
  assert.equal(result.variables.stat_data.jobs.item.status,'private-new');
  assert.equal(result.variables.stat_data.world.time,2);
  assert.equal(result.partial,false);
  assert.equal(result.diagnostics[0].modelConfirmed,true);
  assert.equal(result.events.filter(e=>e.event==='mag_variable_update_ended').length,1);
  assert.equal(result.content,text([clock,misplaced]));
  assert.equal(reviewBase.stat_data.jobs.item.status,'private-old');
  const replay=await review({confirmedPaths:result.confirmedPaths});
  assert.deepEqual(result.variables,replay.variables);
  const changed=await review({confirmedPaths:result.confirmedPaths,previous:{stat_data:{...seed.stat_data,archive:reviewBase.stat_data.jobs}}});
  assert.equal(changed.partial,true);
});
test('review refuses ambiguous, numeric, overlapping, internal or incomplete targets',async()=>{
  let calls=0;
  const confirmPaths=async()=>{calls++;return '["1:1"]'};
  const base=reviewBase.stat_data;
  for(const options of [
    {previous:{stat_data:{...base,archive:base.jobs}}},
    {previous:{stat_data:{...seed.stat_data,_cache:base.jobs}}},
    {text:text([clock,op('replace','/wrong/list/item/count',4)])},
    {text:text([op('replace','/jobs/item/status','other'),misplaced])},
    {text:text([clock,misplaced,op('replace','/missing/list/y/status','x')])}
  ]) assert.equal((await review({...options,confirmPaths})).partial,true);
  assert.equal(calls,0);
});
test('bad replies and timeouts keep the local result; late replies cannot commit',async()=>{
  const baseline=await review({});
  for(const confirmPaths of [()=> '[]',()=> '["1:1","1:1"]',()=> '["1:2"]',()=> '{"path":"/foo"}',
    ()=>{throw Error('offline')},(_,signal)=>new Promise(resolve=>signal.addEventListener('abort',()=>resolve(null)))]) {
    const result=await review({confirmPaths,timeoutMs:5});
    assert.equal(result.partial,true);
    assert.deepEqual(result.variables,baseline.variables);
  }
  await assert.rejects(review({confirmPaths:()=> '["1:1"]',current:()=>false}),/基线已变化/);
});
test('smart drops isolated invalid operations, keeps original numbering and runs settlement once',async()=>{
  const wrong=op('replace','/scene/level','oops');
  const missing=op('replace','/report/unknown/name','oops');
  const result=await rt.settle({previous:seed,phase,entries,mode:'smart',
    text:text([clock,wrong])+text([missing,op('insert','/user/bag/apple',1)])});
  assert.equal(result.partial,true);
  assert.equal(result.variables.stat_data.world.time,2);
  assert.equal(result.variables.stat_data.user.bag.apple,1);
  assert.deepEqual(result.variables.stat_data.scene,{});
  assert.deepEqual(result.diagnostics.map(d=>[d.block,d.index]),[[1,1],[2,0]]);
  assert.match(result.diagnostics[0].reason,/变量校验失败/);
  assert.equal(result.events.filter(e=>e.event==='mag_variable_update_ended').length,1);
  assert.equal(seed.stat_data.world.time,1);
  await assert.rejects(settle(seed,[clock,wrong],'strict'),/变量校验失败/);
  await assert.rejects(settle(seed,[clock,wrong,op('delta','/user/wallet',100)]),/无法执行/);
  await assert.rejects(settle(seed,[clock,wrong,op('remove','/user/todo/visit')]),/无法执行/);
  await assert.rejects(settle(seed,[clock,wrong,op('move','/user/test',1)]),/无法执行/);
});
test('tavern reads last accepted value across blocks, rejects malformed blocks and total failure',async()=>{
  const level=value=>op('replace','/scene/level',value);
  const invalid=level('oops');
  const previous={stat_data:{...seed.stat_data,old:'ok'}};
  const opts={previous,phase,entries,mode:'tavern'};
  const result=await rt.settle({...opts,text:text([level(8),invalid])+text([op('delta','/scene/level',2)])});
  assert.equal(result.variables.stat_data.scene.level,10);
  assert.equal(result.partial,true);
  assert.equal(result.diagnostics.length,1);
  assert.equal(result.diagnostics[0].index,1);
  await assert.rejects(settle(previous,[level(8),invalid]),/无法执行/);
  await assert.rejects(settle(previous,[invalid],'tavern'),/变量校验失败/);
  await assert.rejects(rt.settle({...opts,text:text([clock])+'<UpdateVariable><JSONPatch>oops</JSONPatch></UpdateVariable>'}),/无法执行/);
  const added=await settle(previous,[op('replace','/scene/note','ok')],'tavern');
  assert.equal(added.variables.stat_data.scene.note,'ok');
  assert.equal(added.partial,false);
});
test('smart accepts typed dictionary entries and a unique redundant prefix without mutating the base',async()=>{
  const previous={stat_data:{...seed.stat_data,scene:{actors:{}},jobs:{a:{status:'new'}}}};
  const actor=op('replace','/scene/actors/id1',{name:'Lee'});
  const status=op('set','/user/jobs/a/status','active');
  const result=await settle(previous,[actor,status]);
  assert.equal(result.variables.stat_data.jobs.a.status,'active');
  assert.equal(result.variables.stat_data.scene.actors.id1.name,'Lee');
  assert.equal(result.diagnostics.length,2);
  assert.ok(result.diagnostics.some(d=>d.inserted));
  assert.equal(previous.stat_data.jobs.a.status,'new');
  assert.deepEqual(previous.stat_data.scene.actors,{});
  for(const item of [actor,status]) await assert.rejects(settle(previous,[item],'strict'),/无法执行/);
  for(const item of [
    {...actor,path:'/scene/actors/wrong'}, {...actor,path:'/user/bag/id1'},
    {...actor,value:{name:3}}, {...actor,value:{name:'Lee',extra:1}},
    {...actor,value:{}}, {...status,value:1}, {...status,path:'/user/jobs/b/status'}
  ]) await assert.rejects(settle(previous,[item]),/无法执行/);
  previous.stat_data.archive={a:{status:'old'}};
  await assert.rejects(settle(previous,[status]),/无法执行/);
});
test('isolated missing insert does not freeze time, strict mode and related transactions remain atomic',async()=>{
  const result=await settle(seed,[clock,bad]);
  assert.equal(result.partial,true);
  assert.equal(result.variables.stat_data.world.time,2);
  assert.equal(result.diagnostics[0].path,bad.path);
  assert.equal(seed.stat_data.world.time,1);
  await assert.rejects(settle(seed,[clock,bad],'strict'),/无法执行/);
  await assert.rejects(settle(seed,[op('insert','/user/bag/item',true),bad]),/无法执行/);
  await assert.rejects(settle(seed,[op('delta','/user/wallet',-10),bad]),/无法执行/);
  await assert.rejects(settle(seed,[clock,op('replace','/absent',1)]),/无法执行/);
});
test('schema defaults resolve missing leaves despite old errors; only declared dictionaries are created',async()=>{
  const result=await settle(seed,[op('delta','/scene/level',2),op('insert','/report/items/coat',{type:'jacket'})]);
  assert.equal(result.variables.stat_data.scene.level,5);
  assert.equal(result.variables.stat_data.report.items.coat.type,'jacket');
  assert.ok(result.warnings.length);
  await assert.rejects(settle(seed,[op('delta','/scene/other',1)]),/无法执行/);
  await assert.rejects(settle(seed,[op('replace','/scene/level','wrong')]),/变量校验失败/);
});
test('replay starts at stable floor, reuses earlier writes, skips only confirmed redundant deletion, and never re-debits',async()=>{
  const del = op('remove','/user/todo/visit');
  const user={role:'user',content:'next'};
  const blocked=ops=>({role:'assistant',swipe_id:1,content:text(ops),variables:seed,extra:{
    swipeVariables:{0:{other:true},1:seed},mvuRuns:{1:{status:'blocked'}}}});
  const s={id:'a',chat_metadata:{variables:{setting:true}},messages:[
    {role:'assistant',variables:seed},user,blocked([clock,bad]),user,
    blocked([del,op('insert','/user/bag/item',1)]),user,
    blocked([del,op('replace','/user/bag/item',2),op('delta','/user/wallet',-10)]),user
  ]};
  const orig=JSON.stringify(s);
  const replay=src=>rt.recoverBlocked(src,(draft,idx,previous,removed)=>rt.settle({
    previous,removed,index:idx,text:draft.messages[idx].content,phase,mode:'smart',entries
  }));
  const {draft,indices,skipped}=await replay(s);
  assert.equal(JSON.stringify(s),orig);
  assert.deepEqual(indices,[2,4,6]);
  assert.equal(skipped.length,1);
  assert.equal(draft.id,undefined);
  assert.equal(draft.chat_metadata.variables.setting,true);
  assert.equal(draft.chat_metadata.variables.stat_data.user.wallet,90);
  assert.equal(draft.messages[6].extra.swipeVariables[1].stat_data.user.bag.item,2);
  assert.equal(draft.messages[6].extra.swipeVariables[0].other,true);
  assert.equal(draft.messages.at(-1).content,'next');
  await assert.rejects(replay(draft),/没有可恢复/);
  s.messages[4].content=text([op('insert','/user/bag/item',1)]);
  s.messages[6].content=text([op('remove','/user/todo/absent'),op('delta','/user/wallet',-10)]);
  await assert.rejects(replay(s),/第 6 楼未恢复/);
});
