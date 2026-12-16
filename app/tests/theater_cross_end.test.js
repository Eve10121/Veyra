'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname,'../..');
const files = ['macro-engine','preset-types','prompt-pipeline','lorebook-engine','preset-engine','regex-renderer','theater-offline'];
const mobileDir = path.join(root, 'mobile/www/theater');
if (!files.every((f) => fs.existsSync(path.join(mobileDir, f + '.js')))) {
  console.log('skip theater_cross_end: mobile/www/theater build copies not generated in this checkout');
  process.exit(0);
}
function load(dir) {
  const ctx = vm.createContext({console, URL, TextEncoder, TextDecoder});
  for (const f of files) vm.runInContext(fs.readFileSync(path.join(root,dir,f+'.js'),'utf8'), ctx, {filename:f+'.js'});
  return ctx.VeyraTheater;
}
const pc = load('app/web/static/theater');
const mobile = load('mobile/www/theater');
const user = content => ({role:'user',content});
const assistant = content => ({role:'assistant',content});
const sys = content => ({role:'system',content});
const history = {identifier:'chatHistory'};
const preset = {prompts:[history], openai_max_context:512, openai_max_tokens:64, names_behavior:-1};
function check(title, options, expected) {
  const input = {card:{id:'fixture',data:{name:'Alex'}}, settings:{user_name:'U'}, preset,...options};
  const before = JSON.stringify(input);
  const results = [pc,mobile].map(api => {
    const copy = JSON.parse(before);
    copy.preset = api.preset.parseSillyTavernPreset(copy.preset);
    const frozen = JSON.stringify(copy);
    const r = api.promptPipeline.buildTheaterRequest({...copy,random:()=>0,now:0});
    assert.equal(JSON.stringify(copy),frozen);
    return JSON.parse(JSON.stringify(r));
  });
  assert.deepEqual(results[0],results[1],title);
  assert.deepEqual(results[0].messages,expected,title);
  assert.equal(results[0].sampling.max_tokens,64);
  console.log('ok',title);
  return results[0].context;
}
const normal = check('关闭名称保留历史，系统合并不计作裁剪',{preset:{...preset,squash_system_messages:true,prompts:[{identifier:'main',content:'a'},{identifier:'custom',content:'b'},history]},session:{messages:[user('hello')]}},[sys('a\nb'),user('hello')]);
assert.equal(normal.dropped,0);
const greetings = ['Hello','Evening {{user}}'];
for(const swipe_id of [0,1]) check('开场候选 '+swipe_id,{session:{messages:[{...assistant('old'),swipe_id,swipes:greetings}]}},[assistant(swipe_id?'Evening U':'Hello')]);
check('世界书深度和示例',{preset:{...preset,prompts:[{identifier:'worldInfoBefore'},{identifier:'dialogueExamples'},history]},card:{id:'a',data:{name:'Alex',mes_example:'<START>U: hi\nAlex: hello',character_book:{entries:[{constant:true,content:'guild',extensions:{position:0}},{keys:['castle'],content:'depth',extensions:{position:4,depth:0}}]}}},session:{messages:[user('castle')]}},[sys('guild'),{...sys('hi'),name:'example_user'},{...sys('hello'),name:'example_assistant'},user('castle'),sys('depth')]);
const rx=check('前端卡显示与发送分离',{regexScripts:[{placement:[2],findRegex:'X',replaceString:'XX'},{placement:[2],findRegex:'XX',replaceString:'sent',promptOnly:true},{placement:[2],findRegex:'X',replaceString:'<div>panel</div>',markdownOnly:true}],session:{messages:[assistant('X')]}},[assistant('sent')]);
assert.deepEqual(rx.regex.map(r=>r.mode),['source','prompt']);
const diag=check('宏和禁用块',{preset:{...preset,prompts:[{identifier:'main',content:'{{char}} {{missing}}'},{identifier:'off',enabled:false,content:'skip'},history]}},[sys('Alex {{missing}}')]);
assert.ok(diag.macros.length && diag.skipped[0].identifier==='off');
const last=user('latest');
const ctx=check('超长历史',{session:{messages:[...Array.from({length:24},()=>assistant('x'.repeat(2000))),last]}},[last]);
assert.equal(ctx.dropped,24);
for (const turns of [1,2]) {
  const messages=Array.from({length:turns},()=>user('ping'));
  check('作者注与人设 '+turns,{preset:{...preset,prompts:[{identifier:'personaDescription'},history]},
    session:{messages,chat_metadata:{note_interval:2,note_depth:0,note_prompt:'note'}},
    settings:{user_persona:'persona',persona_description_position:1},lorebookResult:{anBefore:['top'],anAfter:['bottom']}},
    [...messages,sys(turns===1?'top\npersona\nbottom':'top\npersona\nnote\nbottom')]);
}
// 仅对固定摘要的上游源码提取两个转换步骤，无网络或宿主模块注入。
if (process.argv.includes('--upstream')) {
  const source=fs.readFileSync(0,'utf8').replace(/\r/g,'').trim();
  assert.equal(require('node:crypto').createHash('sha256').update(source).digest('hex'),'7ef766315872e65df6b90006678a2733d8faf74faf4b15039ec236fa90a6b9ab');
  const isolated=vm.createContext({}, {codeGeneration:{strings:false,wasm:false}});
  const run=code=>vm.runInContext(code,isolated,{timeout:1000});
  run(`const name1='U',name2='Alex',selected_group=false,IGNORE_SYMBOL=Symbol(),system_message_types={NARRATOR:'narrator'},oai_settings={},getGroupNames=()=>[],getMediaIndex=()=>0,getMediaDisplay=()=>null,getChatCompletionModel=()=>'';`);
  for(const start of ['const character_names_behavior =','function setOpenAIMessages(','function setOpenAIMessageExamples(','function parseExampleIntoIndividual(']) {
    const i=source.indexOf(start), end=source.indexOf('\n}',i);
    assert.ok(i>=0 && end>i);
    run(source.slice(i,end+2));
  }
  const examples='<START>\nU: hi\nAlex: hello\nagain';
  const ex=JSON.parse(run(`JSON.stringify(setOpenAIMessageExamples([${JSON.stringify(examples)}])[0])`));
  for(const names_behavior of [-1,0,1,2]) {
    const chat=[{name:'U',is_user:true,mes:'hello'},{name:'Alex',mes:'reply'}];
    const converted=JSON.parse(run(`oai_settings.names_behavior=${names_behavior};JSON.stringify(setOpenAIMessages(${JSON.stringify(chat)}))`));
    const expected=converted.reverse().map(({role,content,name})=>names_behavior===1?{role,content,name}:{role,content});
    check('ST 1.19.1 名称和示例 '+names_behavior,{preset:{...preset,names_behavior,prompts:[{identifier:'dialogueExamples'},history]},card:{data:{name:'Alex',mes_example:examples}},session:{messages:[user('hello'),assistant('reply')]}},[...ex,...expected]);
  }
}
check('预设不能自行声明模型能力',{preset:{...preset,capabilities:{assistantPrefill:true},assistant_prefill:'ignored',send_if_empty:'go'},session:{messages:[assistant('prior')]}},[assistant('prior'),user('go')]);
