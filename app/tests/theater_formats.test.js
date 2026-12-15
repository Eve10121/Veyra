'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { buildMessagesWithPreset, parseSillyTavernPreset, squashSystemMessages } = require('../web/static/theater/preset-engine.js');
const { createRuntime } = require('../web/static/theater/macro-engine.js');
const prompts = ['worldInfoBefore','charPersonality','scenario','worldInfoAfter','dialogueExamples','chatHistory'].map(identifier => ({ identifier, marker: true }));
const identity = { userName: 'U[1]', charName: 'C:2' };
const sys = content => ({ role:'system', content });
const ex = (name, content) => ({ ...sys(content), name: `example_${name}` });
const history = { role:'user', content:'now' };
function run(raw, data, opts = {}) {
  const runtime = createRuntime({ ...identity, cardData: data });
  return buildMessagesWithPreset({ ...identity, preset: { prompts, ...raw }, card: { data }, historyMessages: [history],
    substituteParams: runtime.expand, ...opts }).messages;
}

test('酒馆 names_behavior 四种模式及 completion name 安全清洗', () => {
  const source = [{ role:'assistant', content:'group', name:'Group NPC' }, { role:'assistant', content:'self', name:'C:2' },
    { role:'user', content:'narrator', name:'DM', extra:{type:'narrator'} }];
  const make = names_behavior => buildMessagesWithPreset({
    preset:{ prompts:[{identifier:'chatHistory'}] }, settings:{names_behavior}, historyMessages:source, isGroup:true, charName:'C:2' }).messages;
  assert.deepEqual(make(-1), [{ role:'assistant',content:'group' },{ role:'assistant',content:'self' },sys('narrator')]);
  assert.deepEqual(make(0).map(m=>[m.role,m.content]), [['assistant','Group NPC: group'],['assistant','C:2: self'],['system','narrator']]);
  assert.deepEqual(make(2).map(m=>m.content), ['Group NPC: group','C:2: self','narrator']);
  assert.deepEqual(make(1).map(m=>m.name), ['Group_NPC','C_2','DM']);
  assert.deepEqual(make(1).map(m=>m.content), ['group','self','narrator']);
  assert.deepEqual(make(-1).map(m=>m.name), [undefined,undefined,undefined]);
});

test('send_if_empty is budget gated and only follows an assistant history tail', () => {
  const opts = { preset:{ send_if_empty:'Please continue', prompts:[{identifier:'chatHistory'}] },
    historyMessages:[{role:'assistant',content:'answer'}], canAfford:()=>true };
  assert.deepEqual(buildMessagesWithPreset(opts).messages, [{role:'assistant',content:'answer'},{role:'user',content:'Please continue'}]);
  assert.deepEqual(buildMessagesWithPreset({...opts,canAfford:()=>false}).messages, [{role:'assistant',content:'answer'}]);
  assert.deepEqual(buildMessagesWithPreset({...opts,historyMessages:[{role:'user',content:'last'}]}).messages, [{role:'user',content:'last'}]);
});

test('續寫 nudge 接回被移出的尾部 assistant，并展开原文；无配置不增加消息', () => {
  const historyMessages = [{role:'user',content:'question'},{role:'assistant',content:'partial'}];
  const make = (preset, capabilities) => buildMessagesWithPreset({ preset:{prompts:[{identifier:'chatHistory'}],continue_nudge_prompt:'Continue: {{lastChatMessage}}',...preset},
    historyMessages, capabilities, generationType:'continue',substituteParams: createRuntime({}).expand }).messages;
  assert.deepEqual(make({}).map(m=>[m.role,m.content]), [['user','question'],['system','Continue: partial'],['assistant','partial']]);
  assert.deepEqual(make({continue_prefill:true,assistant_prefill:'Sure'}, {continuePrefill:true,assistantPrefill:true}).map(m=>m.content), ['question','Sure\n\npartial']);
  assert.deepEqual(make({continue_prefill:true,assistant_prefill:'Sure',capabilities:{continuePrefill:false}}).map(m=>m.content), ['question','Continue: partial','partial']);
  assert.deepEqual(buildMessagesWithPreset({preset:{prompts:[{identifier:'chatHistory'}]},historyMessages,generationType:'normal'}).messages.map(m=>m.content), ['question','partial']);
});

test('assistant prefill capability is explicitly gated and Claude applies it to normal completion', () => {
  const base = {preset:{assistant_prefill:'Yes',prompts:[{identifier:'chatHistory'}]},settings:{chat_completion_source:'openai'},
    capabilities:{assistantPrefill:false},historyMessages:[{role:'assistant',content:'old'}],generationType:'normal'};
  assert.deepEqual(buildMessagesWithPreset(base).messages.map(m=>m.content), ['old']);
  const claude = buildMessagesWithPreset({...base,settings:{chat_completion_source:'claude'},capabilities:{assistantPrefill:true},generationType:'normal'});
  assert.deepEqual(claude.messages.map(m=>m.content), ['old','Yes']);
  assert.deepEqual(buildMessagesWithPreset({...base,settings:{chat_completion_source:'claude'},capabilities:{assistantPrefill:true},generationType:'quiet'}).messages.map(m=>m.content), ['old']);
});

test('预算后系统消息合并跳过分隔、示例、带 name 的系统消息并不修改输入', () => {
  const preset={squash_system_messages:true};
  const messages=[sys('a'),sys(''),sys('b'),{...sys('example'),name:'example_user'},sys('c'),{...sys('named'),name:'n'},sys('d'),{role:'user',content:'u'},sys('e')];
  assert.deepEqual(squashSystemMessages(messages,preset), [sys('a\nb'),{...sys('example'),name:'example_user'},sys('c'),{...sys('named'),name:'n'},sys('d'),{role:'user',content:'u'},sys('e')]);
  assert.deepEqual(messages[0],sys('a'));
  assert.deepEqual(squashSystemMessages(messages,{squash_system_messages:false}),messages);
});

test('导入合集使用原始格式，命名示例保留多行并按组标记，分隔在深度注入之前', () => {
  const config = { prompts, new_example_chat_prompt: 'Example {{user}}', new_chat_prompt: 'Start {{char}}',
    wi_format: 'WI({0})/{0}', scenario_format: 'Scene={{scenario}}', personality_format: 'P={{personality}}' };
  const preset = parseSillyTavernPreset({ presets: { sample: config } });
  const data = { personality:'quiet', scenario:'{{char}} home', mes_example:'<START>\r\n{{user}}: Hi\r\nnext\r\n\r\nline\r\n{{char}}: OK\r\n<start>\n{{char}}: New' };
  const marks = [];
  const messages = run(preset, data, { lorebookResult: { beforeChar:['a$&','b'], afterChar:['c'], atDepth:[{ depth:4, content:'note' }] },
    markSource(msg, kind, group) { marks.push([kind,group]); return msg; } });
  assert.deepEqual(messages, [sys('WI(a$&\nb)/a$&\nb'), sys('P=quiet'), sys('Scene=C:2 home'), sys('WI(c)/c'),
    sys('Example U[1]'), ex('user','Hi\nnext\n\nline'), ex('assistant','OK'), sys('Example U[1]'), ex('assistant','New'),
    sys('Start C:2'), sys('note'), history]);
  assert.deepEqual(marks, [['example',0],['example',0],['example',0],['example',1],['example',1],['history',undefined]]);
});

test('省略 START 时识别名称，连续同一人保持一个段落；世界书示例前后也使用名称解析', () => {
  const messages = run({ new_chat_prompt:'', new_example_chat_prompt:'' }, { mes_example:'{{user}}: A\n{{user}}: B\n{{char}}: C' },
    { lorebookResult: { emBefore:['C:2: Intro'], emAfter:['U[1]: End'] } });
  assert.deepEqual(messages, [ex('assistant','Intro'), ex('user','A\nU[1]: B'), ex('assistant','C'), ex('user','End'), history]);
});

test('普通文本仍是单条系统消息，空内容不创建标签，空格式透传原值', () => {
  assert.deepEqual(run({}, { mes_example:'plain text' }, { lorebookResult:{ emBefore:['intro'], emAfter:['end'] } }),
    [sys('intro'),sys('plain text'),sys('end'),history]);
  assert.deepEqual(run({ scenario_format:'Scene: {{scenario}}', personality_format:'P: {{personality}}', wi_format:'WI', new_example_chat_prompt:'X' }, { mes_example:'<START>' }), [history]);
  assert.deepEqual(run({ scenario_format:'', personality_format:'', wi_format:'  ' }, { scenario:'S',personality:'P' },
    { lorebookResult:{beforeChar:['one']} }), [sys('one'),sys('P'),sys('S'),history]);
});

test('只在相应 marker 启用时插入分隔；同一示例模板只求值一次', () => {
  const raw = { new_chat_prompt:'Z', new_example_chat_prompt:'{{incvar::n}}#{{getvar::n}}', prompts: [{ identifier:'dialogueExamples' }] };
  assert.deepEqual(run(raw, { mes_example:'{{user}}: a<START>{{char}}: b' }), [sys('1#1'),ex('user','a'),sys('1#1'),ex('assistant','b')]);
  assert.deepEqual(run({ ...raw, prompts:[{identifier:'chatHistory'}] }, {}, { historyMessages:[] }), [sys('Z')]);
});

test('预设管线保留提示词首尾换行与合并空行，并展开小写 <user>/<char>', () => {
  const { buildTheaterRequest } = require('../web/static/theater/prompt-pipeline.js');
  const preset = {
    squash_system_messages: true,
    prompts: [
      { identifier: 's1', role: 'system', content: 'A <user>\n\n' },
      { identifier: 's2', role: 'system', content: 'B <<user>> <char>' },
      { identifier: 'u1', role: 'user', content: 'line1\n' },
      { identifier: 'a1', role: 'assistant', content: '\nreply' },
      { identifier: 'chatHistory', marker: true },
    ],
    prompt_order: [{ character_id: 100001, order: ['s1', 's2', 'u1', 'a1', 'chatHistory'].map(identifier => ({ identifier, enabled: true })) }],
  };
  const req = buildTheaterRequest({
    card: { data: { name: '江念' } },
    session: { messages: [{ role: 'user', content: '你好' }] },
    settings: { user_name: '风早神人' },
    preset,
  });
  assert.deepEqual(req.messages, [
    { role: 'system', content: 'A 风早神人\n\n\nB <风早神人> 江念' },
    { role: 'user', content: 'line1\n' },
    { role: 'assistant', content: '\nreply' },
    { role: 'user', content: '你好' },
  ]);
});
