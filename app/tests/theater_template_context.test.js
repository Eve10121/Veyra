'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const sb = require('../web/static/theater/template-sandbox');
const pipeline = require('../web/static/theater/prompt-pipeline');
const source = "(() => { const prefix = 'offer:'; initializeGlobal('Board', { pick: read => prefix + read(-1)[0].message }); })()";
const card = { id:'fixture', data: {name:'test', extensions:{veyra_trusted:true,
  tavern_helper:{scripts:[{id:'lib',enabled:true,content:source}]}
},character_book:{entries:[{uid:1,enabled:true,constant:true,position:'after_char',
  content:"<% if (typeof window !== 'undefined' && window.Board) { %><%- window.top.Board.pick(TavernHelper.getChatMessages) %><% } %>"}]}}};
const messages = [{role:'assistant',content:'old',swipe_id:1,swipes:['old','new'],
  extra:{swipeVariables:{0:{score:0},1:{score:7}}}},{role:'assistant',hidden:true,content:'hidden-only'},
  {role:'user',content:'request'}];

test('EJS indexes, selected swipe data, role filtering and hidden IDs',async()=>{
  const res=await sb.renderTemplate(String.raw`<% const read=TavernHelper.getChatMessages; const m=read(0)[0];m.data.score=99; %><%- JSON.stringify([read(-1)[0].message_id,read(0)[0].message,read('2-0',{role:'assistant',hide_state:'unhidden'}).length,read(0,{include_swipes:true})[0].swipes_data[0].score,TavernHelper.getVariables({type:'message',message_id:0}).score,read('invalid').length]) %>`,{messages});
  assert.equal(res.ok,true,res.error);
  assert.deepEqual(JSON.parse(res.output),[2,'new',1,0,7,0]);
});
test('only locally approved, enabled, unchanged pure scripts enter template requests',async()=>{
  const key=await sb.libraryKey(card.id,card.data.extensions.tavern_helper.scripts[0]);
  const storage={getItem:k=>k===key?'1':null};
  const run=async(c,store)=>{
    const req=await pipeline.buildTheaterRequestAsync({card:c,session:{messages},settings:{ejs_enabled:true,context_size:8192},dryRun:true,libraryStorage:store});
    const text=req.messages.map(m=>m.content).join('\n');
    assert.ok(!text.includes('hidden-only'));
    return text.includes('offer:request');
  };
  assert.equal(await run(card,storage),true);
  assert.equal(await run(card,null),false);
  for(const patch of [{enabled:false},{content:source+';void 0'}]){
    const copy=structuredClone(card);
    Object.assign(copy.data.extensions.tavern_helper.scripts[0],patch);
    assert.equal(await run(copy,storage),false);
  }
  const copy=structuredClone(card);
  copy.data.extensions.veyra_trusted=false;
  assert.equal(await run(copy,storage),false);
});

test('pure libraries stay local and conflicts, missing exports and timeouts are visible',async()=>{
  const lib={id:'a',source};
  const tpl="<%- parent.Board.pick(getChatMessages) %><% void top.Optional %>";
  const result=await sb.renderMessages([{role:'system',content:tpl}],{messages,libraries:[lib]},{trace:true});
  assert.equal(result.messages[0].content,'offer:request');
  assert.deepEqual([...result.stats.trace[0].missing],['Optional']);
  const conflict=await sb.renderTemplate(tpl,{messages,libraries:[lib,{id:'b',source:'window.Board = {}'}]});
  assert.match(conflict.error,/覆盖已有注册名/);
  const timeout=await sb.renderTemplate(tpl,{messages,libraries:[{id:'c',source:'while(true){}'}]},{timeoutMs:50});
  assert.ok(timeout.timedOut);
  const clean=await sb.renderTemplate('<%- typeof window %>',{messages});
  assert.equal(clean.output,'undefined');
});
