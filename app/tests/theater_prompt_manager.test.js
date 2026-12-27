'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const pe = require('../web/static/theater/preset-engine.js');

test('提示词顺序支持按 Veyra 角色卡覆盖，旧扁平结构保持回退', () => {
  const flat = { prompts: [{ identifier: 'main' }, { identifier: 'chatHistory' }], prompt_order: [
    { identifier: 'main', enabled: true }, { identifier: 'chatHistory', enabled: false },
  ] };
  assert.deepEqual(pe.resolvePromptOrder(flat), [
    { identifier: 'main', enabled: true }, { identifier: 'chatHistory', enabled: false },
  ]);
  const scoped = Object.assign({}, flat, {
    prompt_order: [
      { character_id: 100001, order: [{ identifier: 'main', enabled: true }, { identifier: 'chatHistory', enabled: true }] },
      { character_id: 'card_x', order: [{ identifier: 'chatHistory', enabled: true }, { identifier: 'main', enabled: false }] },
    ],
  });
  assert.deepEqual(pe.resolvePromptOrder(scoped).map(x => x.identifier), ['main', 'chatHistory']);
  assert.deepEqual(pe.resolvePromptOrder(scoped, { cardId: 'card_x' }).map(x => [x.identifier, x.enabled]),
    [['chatHistory', true], ['main', false]]);
  assert.deepEqual(pe.resolvePromptOrder(scoped, { cardId: 'other' }).map(x => x.identifier), ['main', 'chatHistory']);
  assert.equal(pe.hasPromptOrderForScope(scoped, 'card_x'), true);
  assert.equal(pe.hasPromptOrderForScope(flat, 'card_x'), false);
});

test('写入/重置角色专属顺序保留其它作用域', () => {
  const preset = { prompt_order: [{ identifier: 'main', enabled: true }] };
  const cardOrder = [{ identifier: 'main', enabled: false }, { identifier: 'chatHistory', enabled: true }];
  const withCard = pe.setPromptOrderForScope(preset, cardOrder, { cardId: 'card_a' });
  assert.equal(Array.isArray(withCard) && withCard[0].character_id, 100001);
  assert.equal(withCard.length, 2);
  assert.equal(withCard[1].character_id, 'card_a');
  assert.deepEqual(withCard[1].order, cardOrder);
  const withDefault = pe.setPromptOrderForScope({ prompt_order: withCard }, [{ identifier: 'main', enabled: true }]);
  assert.equal(withDefault.find(x => x.character_id === 100001).order[0].enabled, true);
  assert.equal(withDefault.find(x => x.character_id === 'card_a').order[0].enabled, false);
  const removed = pe.removePromptOrderForScope({ prompt_order: withCard }, 'card_a');
  assert.deepEqual(removed, [{ character_id: 100001, order: [{ identifier: 'main', enabled: true }] }]);
});

test('buildMessagesWithPreset 使用当前 cardId 的顺序并支持 pin_examples', () => {
  const card = { id: 'card_a', data: { name: 'Char', mes_example: 'User: hi\nChar: hello' } };
  const historyMessages = [{ role: 'user', content: '历史消息' }];
  const base = {
    prompts: [{ identifier: 'chatHistory', content: '' }, { identifier: 'dialogueExamples', content: '' }],
    prompt_order: [{ identifier: 'chatHistory', enabled: true }, { identifier: 'dialogueExamples', enabled: true }],
  };
  const opts = (preset, settings) => ({
    preset, card, historyMessages, userName: 'User', charName: 'Char', substituteParams: (s) => s,
    settings: settings || {},
  });
  const normal = pe.buildMessagesWithPreset(opts(base, { pin_examples: false })).messages;
  const pinned = pe.buildMessagesWithPreset(opts(base, { pin_examples: true })).messages;
  const historyIdx = list => list.findIndex(m => m.content.includes('历史消息'));
  const exampleIdx = list => list.findIndex(m => m.content.includes('hello') && m.name === 'example_assistant');
  assert.ok(historyIdx(normal) >= 0 && exampleIdx(normal) >= 0);
  assert.ok(historyIdx(normal) < exampleIdx(normal));
  assert.ok(exampleIdx(pinned) >= 0 && historyIdx(pinned) >= 0);
  assert.ok(exampleIdx(pinned) < historyIdx(pinned));

  const scoped = Object.assign({}, base, {
    prompt_order: [
      { character_id: 100001, order: [{ identifier: 'chatHistory' }, { identifier: 'dialogueExamples' }] },
      { character_id: 'card_a', order: [{ identifier: 'dialogueExamples' }, { identifier: 'chatHistory' }] },
    ],
  });
  const scopedMessages = pe.buildMessagesWithPreset(opts(scoped, { pin_examples: false })).messages;
  assert.ok(exampleIdx(scopedMessages) < historyIdx(scopedMessages));
});

test('解析酒馆 settings.json：世界书全局设置与 power_user 提示词设置', () => {
  const raw = {
    world_info_settings: {
      world_info_budget: 35, world_info_budget_cap: 2048, world_info_min_activations: 2,
      world_info_min_activations_depth_max: 8, world_info_max_recursion_steps: 3,
      world_info_recursive: false, world_info_case_sensitive: true, world_info_match_whole_words: true,
      world_info_use_group_scoring: true, world_info_include_names: false,
      world_info_character_strategy: 2, world_info_overflow_alert: true,
    },
    power_user: {
      pin_examples: true, prefer_character_prompt: false, prefer_character_jailbreak: false,
      sysprompt: { enabled: true, content: 'IMPORTED SYSTEM' },
      unrelated: { shouldNotImport: true },
    },
    oai_settings: { names_behavior: 2 },
  };
  const result = pe.parseSillyTavernSettings(raw);
  assert.equal(result.patch.world_info_use_global_budget, true);
  assert.equal(result.patch.world_info_budget, 35);
  assert.equal(result.patch.world_info_budget_cap, 2048);
  assert.equal(result.patch.world_info_min_activations, 2);
  assert.equal(result.patch.world_info_min_activations_depth_max, 8);
  assert.equal(result.patch.world_info_max_recursion_steps, 3);
  assert.equal(result.patch.world_info_recursive, false);
  assert.equal(result.patch.world_info_case_sensitive, true);
  assert.equal(result.patch.world_info_match_whole_words, true);
  assert.equal(result.patch.world_info_use_group_scoring, true);
  assert.equal(result.patch.world_info_include_names, false);
  assert.equal(result.patch.world_info_character_strategy, 2);
  assert.equal(result.patch.world_info_overflow_alert, true);
  assert.equal(result.patch.pin_examples, true);
  assert.equal(result.patch.prefer_character_prompt, false);
  assert.equal(result.patch.prefer_character_jailbreak, false);
  assert.equal(result.patch.system_override, 'IMPORTED SYSTEM');
  assert.equal('names_behavior' in result.patch, false);
  assert.equal('unrelated' in result.patch, false);
  assert.equal(JSON.stringify(result.patch).includes('IMPORTED SYSTEM'), true);
  const empty = pe.parseSillyTavernSettings({ unrelated: true });
  assert.equal(empty.applied, 0);
});

test('代写请求优先使用预设 impersonation_prompt，并兼容旧存档 raw 回退', () => {
  globalThis.VeyraTheater = globalThis.VeyraTheater || {};
  globalThis.VeyraTheater.macros = require('../web/static/theater/macro-engine.js');
  globalThis.VeyraTheater.preset = pe;
  globalThis.VeyraTheater.lorebook = require('../web/static/theater/lorebook-engine.js');
  globalThis.VeyraTheater.templateSandbox = require('../web/static/theater/template-sandbox.js');
  const pipeline = require('../web/static/theater/prompt-pipeline.js');
  const rawPreset = {
    id: 'ps_raw',
    name: 'raw',
    prompts: [{ identifier: 'main', content: 'MAIN' }],
    prompt_order: [{ identifier: 'main', enabled: true }],
    raw: {
      impersonation_prompt: '[IMPERSONATION OVERRIDE] only {{user}}, no tags',
      prompts: [{ identifier: 'main', content: 'MAIN' }],
      prompt_order: [{ character_id: 100001, order: [{ identifier: 'main', enabled: true }] }],
    },
  };
  const req = pipeline.buildTheaterRequest({
    generationType: 'impersonate',
    card: { id: 'card_x', data: { name: 'Char', description: 'desc' } },
    session: { id: 's1', messages: [{ role: 'user', content: 'hello' }], chat_metadata: {} },
    settings: { user_name: 'User', model: 'test', base_url: 'https://api.openai.com/v1' },
    preset: rawPreset,
    userPersona: { name: 'User', description: '' },
  });
  const joined = req.messages.map((m) => m.content || '').join('\n');
  assert.ok(joined.includes('[IMPERSONATION OVERRIDE] only User, no tags'));
  assert.equal(joined.includes('请以 User 的视角'), false);
});

test('代写输出会剥离预设格式标签，仅保留纯正文', () => {
  const transforms = require('../web/static/theater/display-transforms.js');
  const onlyTags = '<content>\n<bbs_start>2026/3/1 21:12</bbs_start>\n<bbs_end>2026/3/1 21:20</bbs_end>\n</content>';
  assert.equal(transforms.stripImpersonationMarkup(onlyTags), '');
  const mixed = '<content>\n<bbs_start>2026/3/1 21:12</bbs_start>\n我把手机放下。\n<fox_tip>吐槽</fox_tip>\n<bbs_end>2026/3/1 21:20</bbs_end>\n</content>';
  assert.equal(transforms.stripImpersonationMarkup(mixed), '我把手机放下。');
  const thinking = '<think_fox~>思考</think_fox~>正文<UpdateVariable><JSONPatch>[]</JSONPatch></UpdateVariable>';
  assert.equal(transforms.stripImpersonationMarkup(thinking), '正文');
});

test('MVU 路径目录优先当前对象，隐藏值和内部键，预算不足不挤占历史', () => {
  const pipeline = require('../web/static/theater/prompt-pipeline.js');
  globalThis.VeyraTheater.preset = pe;
  const data = { _cache:{hidden:2}, $meta:'secret', list:['secret'], jobs:{} };
  for(let i=0;i<150;i++) data.jobs['item'+i]={status:'secret'};
  data.jobs['a/b~c']={status:'private'};
  const directory=pipeline.mvuPathDirectory(data,'a/b~c','status');
  assert.match(directory,/\/jobs\/a~1b~0c\/status/);
  assert.doesNotMatch(directory,/secret|private|hidden|_cache|\$meta|list/);
  assert.ok(directory.length < 820);
  const crowded = Object.fromEntries(Array.from({length:50},(_,i)=>['行李'+i,'秘密']));
  const partial=pipeline.mvuPathDirectory({行李:crowded,安排:{周末湖边散步:{进展:'秘密'}}},'带上行李，去湖边');
  assert.match(partial,/\/安排\/周末湖边散步\/进展/);
  const content='规则 <UpdateVariable><JSONPatch>[]</JSONPatch></UpdateVariable>';
  const build=patch=>pipeline.buildTheaterRequest({
    card:{id:'card_paths',data:{name:'Test',system_prompt:content}},
    session:{messages:[{role:'user',content:'a/b~c'}],chat_metadata:{variables:{stat_data:data}}},
    settings:{user_name:'User'},...patch,
  }).messages.map(m=>m.content).join('\n');
  const preset={id:'test',prompts:[{identifier:'main',content}],prompt_order:[{identifier:'main',enabled:true}]};
  for (const patch of [{},{preset}]) assert.match(build(patch),/现有变量路径节选/);
  assert.doesNotMatch(build({mvuSettings:{更新方式:'额外模型解析'}}),/现有变量路径节选/);
  assert.doesNotMatch(build({generationType:'impersonate'}),/现有变量路径节选/);
  const short=build({settings:{max_context:1,max_tokens:1}});
  assert.doesNotMatch(short,/现有变量路径节选/);
  assert.match(short,/a\/b~c/);
});

test('普通 MVU 请求追加 JSONPatch 路径约束，非 MVU 请求不追加', () => {
  globalThis.VeyraTheater = globalThis.VeyraTheater || {};
  globalThis.VeyraTheater.macros = require('../web/static/theater/macro-engine.js');
  globalThis.VeyraTheater.promptPipeline = require('../web/static/theater/prompt-pipeline.js');
  const pipeline = globalThis.VeyraTheater.promptPipeline;
  const mk = (systemPrompt) => pipeline.buildTheaterRequest({
    generationType: 'normal',
    card: { id: 'card_guard', data: { name: 'Char', description: 'desc', system_prompt: systemPrompt } },
    session: { id: 's1', messages: [{ role: 'user', content: 'hello' }], chat_metadata: {} },
    settings: { user_name: 'User', model: 'test', base_url: 'https://api.openai.com/v1' },
    userPersona: { name: 'User', description: '' },
  });
  const mvu = mk('规则：<UpdateVariable><JSONPatch>[]</JSONPatch></UpdateVariable>');
  assert.equal(mvu.messages.some((m) => /【MVU JSONPatch 路径约束/.test(String(m.content || ''))), true);
  const plain = mk('普通角色提示词');
  assert.equal(plain.messages.some((m) => /【MVU JSONPatch 路径约束/.test(String(m.content || ''))), false);
});
