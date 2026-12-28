'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {check}=require('../web/static/theater/mvu-consistency');
const lore=require('../web/static/theater/lorebook-engine');

const snapshot=stat_data=>({stat_data});
const assistant=(variables,status='settled')=>({role:'assistant',variables,swipe_id:0,extra:{mvuRuns:{0:{status}}}});
const user={role:'user'};
function evaluate(states,opts={}) {
  const messages=states.slice(0,-1).flatMap(v=>[assistant(v),user]);
  return check({index:messages.length,messages,before:states.at(-2),after:states.at(-1),...opts});
}
const condition=(path,op,value)=>({path,op,value});
const purchase={title:'收货',when:condition('/wallet','decreased'),then:[condition('/bag/key','added')]};
const complete={title:'任务',when:condition('/job','equals','done'),then:[condition('/records','changed'),
  condition('/wallet','delta',25)],within:1};

test('declared rules check related paths and ignore disabled or malformed entries without prompt injection',()=>{
  const start=snapshot({wallet:30,bag:{},clock:4});
  const paid=snapshot({wallet:10,bag:{},clock:4});
  const entry={constant:true,comment:'[mvu_consistency]',content:JSON.stringify(purchase)};
  assert.equal(lore.evaluateLorebooks({books:[{id:'rules',entries:[entry]}],messages:[]}).activatedCount,0);
  assert.deepEqual(evaluate([start,paid],{entries:[entry]}).issues[0].paths,['/bag/key']);
  assert.equal(evaluate([start,paid],{entries:[{...entry,enabled:false},{...entry,content:'bad'}],
    rules:[null,{...purchase,within:100},{...purchase,then:[condition('/bag','unknown')]}]}),undefined);
  const rules=[purchase,{title:'旅行',when:condition('/wallet','delta',-20),then:[condition('/clock','increased')]}];
  assert.deepEqual(evaluate([start,paid],{rules}).issues.map(i=>i.title),['收货','旅行']);
  assert.equal(evaluate([start,snapshot({wallet:10,bag:{key:1},clock:5})],{rules}),undefined);
});

test('deferred checks count assistant turns only and clear after fulfillment, rewind or switching swipes',()=>{
  const a=snapshot({wallet:3,job:'active',records:[]});
  const b=snapshot({wallet:3,job:'done',records:['ticket']});
  const c=snapshot({...b.stat_data,wallet:28});
  const rules=[complete];
  assert.deepEqual(evaluate([a,b],{rules}).waiting[0].paths,['/wallet']);
  assert.equal(evaluate([a,b,c],{rules}),undefined);
  const result=evaluate([a,b,b],{rules});
  assert.equal(result.issues[0].floor,2);
  assert.deepEqual(result.issues[0].paths,['/wallet']);
  assert.deepEqual(evaluate([a,b,b],{rules}),result);
  assert.equal(evaluate([a,b,b,b],{rules}),undefined);
  const first=assistant(a);
  first.extra.swipeVariables={0:a,1:b};
  first.swipe_id=1;
  assert.equal(evaluate([a,b,b],{rules,messages:[first,user,assistant(b),user]}),undefined);
  assert.equal(evaluate([a,b,b],{rules,messages:[assistant(a),user,assistant(b,'blocked'),user]}),undefined);
});

test('dynamic keys bind the same task across directories and escape pointer segments',()=>{
  const rules=[{when:condition('/tasks/*/state','equals','done'),then:[condition('/history/*','added')]}];
  const a=snapshot({tasks:{'a/b~c':{state:'open'},other:{state:'open'}},history:{}});
  const b=snapshot({tasks:{'a/b~c':{state:'done'},other:{state:'done'}},history:{other:true}});
  const result=evaluate([a,b],{rules});
  assert.equal(result.issues.length,1);
  assert.deepEqual(result.issues[0].paths,['/stat_data/history/a~1b~0c']);
  b.stat_data.history['a/b~c']=true;
  assert.equal(evaluate([a,b],{rules}),undefined);
});

function ledger(id,amount,balance,closed=false) {
  return snapshot({account:{points:balance}, journal:{
    queue:closed?[]:[{token:id,units:amount}], seen:id==='t1'?['t1']:['t1',id],
  }});
}
test('learns a unique prior credit, ignores pending rows, reports missing or double without writes',()=>{
  const sequence=[ledger('t1',70,5),ledger('t1',70,75,true),ledger('t2',24,75)];
  const original=JSON.stringify(sequence);
  assert.equal(evaluate(sequence),undefined);
  assert.equal(evaluate([...sequence,ledger('t2',24,75)]),undefined);
  assert.equal(evaluate([...sequence,ledger('t2',24,99,true)]),undefined);
  for(const [balance,kind] of [[75,'missing'],[123,'double']]) {
    const result=evaluate([...sequence,ledger('t2',24,balance,true)]);
    assert.deepEqual(result.issues,[{kind,path:'/stat_data/account/points',amount:24,actual:balance-75,sample:2}]);
  }
  assert.equal(JSON.stringify(sequence),original);
});

test('declines to infer from multiple entries, conflicting balances, gaps or unretained IDs',()=>{
  const states=()=>[ledger('t1',70,5),ledger('t1',70,75,true),ledger('t2',24,75),ledger('t2',24,75,true)];
  for (const mutate of [
    rows=>rows[2].journal.queue.push({token:'t3',units:8}),
    rows=>rows.forEach(r=>r.other=r.account.points),
    rows=>rows[3].journal.seen.pop(),
    rows=>rows[2].journal.seen.push('t2'),
    rows=>rows[0].journal.queue[0].token='t2',
  ]){
    const list=states();
    mutate(list.map(v=>v.stat_data));
    assert.equal(evaluate(list),undefined);
  }
  const list=states();
  assert.equal(evaluate(list,{partial:true}),undefined);
  assert.equal(evaluate(list,{messages:[assistant(list[0]),user,assistant(list[1],'failed'),user,assistant(list[2]),user]}),undefined);
});
