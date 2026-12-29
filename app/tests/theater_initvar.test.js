'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const dir = path.resolve(__dirname,'../web/static/theater');
const vars = require(path.join(dir,'st-compat-shim')).variables;
const books = require(path.join(dir,'lorebook-engine'));
const yaml = [
  'player:',
  '  balance: 100',
  '  item:',
  '    note: >-',
  '      two',
  '      lines',
  '  list: [one, two]',
  'phone:',
  '  contacts:',
  '    $meta: {extensible: true}',
  '  muted: true',
  'scene:',
  '  $meta: {extensible: false, required: [objects]}',
  '  objects:',
  '    $meta: {extensible: true}',
  '    pen: 1',
  'world:',
  '  $meta: {extensible: false, required: [date]}',
  '  date: 2026-01-01',
  '  text: |-',
  '    one',
  '    two',
].join('\n');
const entry = {comment:'[InitVar] initial',enabled:false,content:yaml};
const card = {id:'test',data:{character_book:{entries:[entry]}}};
const oldVars = () => ({stat_data:{player:{balance:0,equipped:{note:'>-'}}}});
const initial = () => vars.extractInitialCardVariables(card);
const replace = {op:'replace',path:'/world/objects',value:{book:2}};
const ops = [{op:'add',path:'/phone/contacts',value:{p:{name:'A'}}},replace];
const apply = (data, mode='smart', items=ops) => vars.applyUpdateVariableBlock(data,
  '<UpdateVariable><JSONPatch>'+JSON.stringify(items)+'</JSONPatch></UpdateVariable>',mode);

test('both hosts parse complete inactive InitVar YAML, including bound books and fenced content',()=>{
  for (const file of ['../../chat.html','../../../../mobile/www/theater/index.html']) {
    const html = fs.readFileSync(path.join(dir,file),'utf8');
    assert.ok(html.includes('vendor/js-yaml.min.js') && html.indexOf('vendor/js-yaml.min.js') < html.indexOf('st-compat-shim.js'));
  }
  const data = initial().stat_data;
  assert.equal(data.player.item.note,'two lines');
  assert.equal(data.world.text,'one\ntwo');
  assert.equal(data.world.date,'2026-01-01');
  assert.deepEqual(data.player.list,['one','two']);
  assert.deepEqual(books.extractInitVarFromWorldbooks([{name:'external',source_card_id:'test',
    entries:[{...entry,content:'```yaml\n'+yaml+'\n```'}]}],{id:'test',data:{}}),data);
  assert.deepEqual(vars.parseInitVarContent('```json\n{"map":{}}\n```'),{map:{}});
  assert.equal(vars.parseInitVarContent('a: &a [*a]'),null);
  assert.equal(vars.parseInitVarContent('a: {__proto__: {bad: true}}'),null);
  const context = vm.createContext({});
  vm.runInContext(fs.readFileSync(path.join(dir,'st-compat-shim.js'),'utf8'),context);
  assert.equal(context.VeyraTheater.variables.parseInitVarContent(yaml),null);
});

test('migrate only verified partial snapshots, preserve choices, zero, false and later deletions',()=>{
  const active = oldVars();
  active.stat_data.phone = {contacts:{existing:{name:'B'}},muted:false,_private:23};
  const last = oldVars();
  last.stat_data.phone = {muted:false};
  last.stat_data.player.equipped.note = 'custom';
  const original = {
    card_id:'test',chat_metadata:{variables:{...structuredClone(last),options:{enabled:true}}},
    messages:[
      {role:'assistant',variables:oldVars(),extra:{variables:oldVars()}},
      {role:'user',content:'continue'},
      {role:'assistant',variables:active,swipes:['a','b'],extra:{mvuBase:oldVars(),swipeVariables:{0:oldVars(),1:structuredClone(active)}}},
      {role:'assistant',variables:last},
    ],
  };
  const source = structuredClone(original);
  const result = vars.repairTruncatedInitVars(card,original);
  assert.deepEqual(original,source);
  assert.equal(vars.repairTruncatedInitVars(card,result),null);
  assert.equal(vars.repairTruncatedInitVars({...card,id:'different'},original),null);
  assert.equal(vars.repairTruncatedInitVars(card,{messages:[{role:'assistant',variables:last}]}),null);
  const [first,user,mid,end] = result.messages;
  assert.deepEqual(user,source.messages[1]);
  assert.deepEqual(mid.swipes,['a','b']);
  for (const snapshot of [first.variables,first.extra.variables,mid.extra.mvuBase,...Object.values(mid.extra.swipeVariables),mid.variables]) {
    assert.equal(snapshot.stat_data.player.equipped.note,'two lines');
    assert.equal(snapshot.stat_data.player.balance,0);
    assert.equal(snapshot.stat_data.phone.contacts.$meta.extensible,true);
    assert.equal(snapshot.stat_data.scene.objects.pen,1);
    assert.equal(snapshot.stat_data.player.item,undefined);
  }
  assert.equal(mid.variables.stat_data.phone.muted,false);
  assert.equal(mid.variables.stat_data.phone._private,23);
  assert.equal(mid.variables.stat_data.phone.contacts.existing.name,'B');
  assert.equal(end.variables.stat_data.player.equipped.note,'custom');
  assert.equal(end.variables.stat_data.phone.contacts,undefined);
  assert.equal(result.chat_metadata.variables.stat_data.phone.contacts,undefined);
  assert.equal(result.chat_metadata.variables.options.enabled,true);
  const updated = apply(first.variables).variables.stat_data;
  assert.equal(updated.phone.contacts.p.name,'A');
  assert.equal(updated.scene.objects.book,2);
  assert.equal(updated.player.balance,0);
});

test('failure to persist migration leaves original in use and untouched',async()=>{
  const ui=fs.readFileSync(path.join(dir,'theater-ui.js'),'utf8');
  const fn=ui.slice(ui.indexOf('async function applyInitVarFallback'),ui.indexOf('async function openCardChat'));
  let saved;
  const open=new Function('varUtils','storage','pushHelperLog',fn+';return applyInitVarFallback;')(
    vars,()=>({saveSession:async draft=>{saved=draft;throw Error('disk full');}}),()=>{});
  const original={messages:[{role:'assistant',variables:oldVars()}]};
  assert.equal(await open(card,original),original);
  assert.equal(saved.messages[0].variables.stat_data.scene.objects.pen,1);
  assert.deepEqual(original.messages[0].variables,oldVars());
});

test('only smart mode routes a uniquely declared dictionary and never previews its parent',()=>{
  const data = initial();
  const result = apply(data);
  const target = '/stat_data/scene/objects';
  assert.deepEqual(result.diagnostics.map(d=>d.corrected),[target]);
  assert.deepEqual(result.variables.stat_data.world,data.stat_data.world);
  assert.equal(result.variables.stat_data.phone.contacts.p.name,'A');
  assert.equal(result.variables.stat_data.phone.contacts.$meta.extensible,true);
  assert.deepEqual(result.variables.stat_data.scene.objects,{book:2,$meta:{extensible:true}});
  assert.equal(vars.mvuChange(data,replace,'/stat_data/world'),null);
  assert.equal(vars.mvuChange(data,replace,'/scene'),null);
  assert.equal(vars.mvuChange(data,replace,'/scene/$meta'),null);
  assert.deepEqual(vars.mvuChange(data,replace,target).after,result.variables.stat_data.scene.objects);
  assert.equal(vars.suggestMvuRepairs(data,[replace])[0].hit.path,target);
  for (const mode of ['strict','tavern']) assert.ok(apply(data,mode,[replace]).diagnostics[0].reason);
  for (const mutate of [
    d=>{d.other={objects:{}};},d=>{delete d.world.$meta;},d=>{d.world.$meta.required.push('objects');},
    d=>{d.scene.objects=[];},d=>{delete d.scene.objects.$meta;},d=>{d.scene.$meta.required=[];},
  ]) {
    const other=initial();
    mutate(other.stat_data);
    assert.ok(apply(other,'smart',[replace]).diagnostics[0].reason);
    assert.equal(vars.suggestMvuRepairs(other,[replace])[0].hit,null);
  }
});
