'use strict';
const assert = require('node:assert/strict');
const shim = require('../web/static/theater/st-compat-shim.js');
const saved=[]; const session={id:'s1',messages:[{id:'m1',role:'user',content:'hi'}],chat_metadata:{variables:{score:1}}};
const inst=shim.createCompatInstance();
inst.configureHost({activeSession:session,activeCard:{id:'c1',data:{name:'Alex'}},config:{user_name:'U'},userName:'U',charName:'Alex',saveSessionFn:async s=>{saved.push(JSON.parse(JSON.stringify(s)));return s;},completeFn:async(messages,sampling)=>`${messages.length}:${sampling.max_tokens||0}`});
(async()=>{
  const ctx=inst.getContext();
  assert.equal(ctx.substituteParams('{{char}}/{{user}}'),'Alex/U');
  ctx.setExtensionPrompt('note','hello',1,0,false); assert.equal(inst.getExtensionPrompts()[0].value,'hello');
  assert.equal(await ctx.generateRaw({prompt:'ping',responseLength:12}),'1:12');
  assert.deepEqual(await ctx.getWorldInfoPrompt(),{worldInfoString:'',worldInfoBefore:'',worldInfoAfter:'',worldInfoDepth:[]});
  assert.deepEqual(await inst.Mvu.getMvuData(),{score:1});
  await inst.Mvu.replaceMvuData({score:2}); await new Promise(r=>setTimeout(r,300)); assert.equal(saved.at(-1).chat_metadata.variables.score,2);
  const ev=[]; ctx.eventSource.on('x',v=>ev.push(v)); ctx.eventSource.emit('x',3); assert.deepEqual(ev,[3]);
  assert.deepEqual(await ctx.executeSlashCommandsWithOptions('/getvar score'),{pipe:''});
  console.log('ok theater_stscript: supported commands, macros, worldbook and MVU boundaries');
})().catch(err=>{console.error(err);process.exitCode=1});
