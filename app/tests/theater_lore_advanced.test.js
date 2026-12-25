'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const lore = require('../web/static/theater/lorebook-engine.js');
test('同一历史的两个回复可独立恢复计时，回溯和克隆不继承未来事件', () => {
  const user = { role:'user', content:'start' };
  const reply = { role:'assistant', extra:{ kept:1 }, swipes:['A','B'], swipe_id:0 };
  const messages = [user, reply];
  const events = [{ key:42, start:1, prefix:1 }];
  lore.recordSwipeTimers(reply, { events }, 1);
  reply.swipe_id = 1;
  lore.recordSwipeTimers(reply, { events:[] }, 1);
  assert.deepEqual(lore.restoreSwipeTimers(messages, { events }), {events:[]});
  reply.swipe_id = 0;
  const branch = JSON.parse(JSON.stringify(messages));
  assert.deepEqual(lore.restoreSwipeTimers(branch), {events});
  assert.equal(reply.extra.kept, 1);
  assert.deepEqual(lore.restoreSwipeTimers([user], {events}), {events:[]});
});
const run = (entries, texts = [], opts = {}) => lore.evaluateLorebooks({
  books: [{ id: 'book', entries }], messages: texts.map(content => ({ content })), ...opts,
});
const fixed = (content, extras) => ({ constant: true, content, ...extras });
const keyed = (key, content, extras) => ({ key: [key], content, ...extras });

test('八个位置独立路由，出口按名称隔离，宏只展开一次', () => {
  const calls = [];
  const entries = Array.from({ length: 8 }, (_, position) => fixed(`pos${position}`, {
    position: 'after_char', extensions: { position, outlet_name: 'stats', depth: 0, role: 1 },
  }));
  entries.push(fixed('extra', { position: 7, outletName: 'stats', order: 20 }),
    fixed('invalid', { position: 7 }), fixed('safe', { position: 7, outletName: '__proto__' }));
  const result = run(entries, [], { substituteParams: s => { calls.push(s); return s + '!'; } });
  for (const [index, field] of ['beforeChar','afterChar','anBefore','anAfter',null,'emBefore','emAfter'].entries()) {
    if (field) assert.deepEqual(result[field], [`pos${index}!`]);
  }
  assert.deepEqual(result.atDepth, [{ content: 'pos4!', depth: 0, role: 'user', order: 100 }]);
  assert.deepEqual(result.outlets.stats, ['pos7!', 'extra!']);
  assert.deepEqual(result.outlets.__proto__, ['safe!']);
  assert.equal(result.activatedCount, 10);
  assert.equal(new Set(calls).size, 10);
  assert.equal(calls.length, 10);
  assert.ok(result.diagnostics.every(s => typeof s === 'string'));
  assert.match(result.diagnostics.join(), /出口/);
});

test('单条扫描范围和全词匹配同样作用于辅助词，正则保留自己的边界', () => {
  const entries = [keyed('ancient','old',{extensions:{scan_depth:3}}), keyed('ancient','too far'),
    keyed('cat','partial',{ matchWholeWords: true }), keyed('/CAT/i','regex',{matchWholeWords:true}),
    keyed('sun','secondary',{keysecondary:['cat'], extensions:{match_whole_words:true}}),
    keyed('sun','disabled',{scanDepth:0})];
  assert.deepEqual(run(entries,['ancient','rain','sun! catalog'],{scanDepth:1}).beforeChar,['old','regex']);
  assert.deepEqual(run(entries,['sun cat!']).beforeChar,['partial','regex','secondary']);
});

test('概率边界及失败后不因递归重抽', () => {
  let draws = 0;
  const out = run([fixed('always',{probability:100}), fixed('never',{extensions:{probability:0}}),
    fixed('chance',{probability:30}), fixed('ignore',{probability:0,useProbability:false}),
    keyed('always','recursive'), keyed('never','leak')], [], {random:()=>{draws++;return 0.4;}});
  assert.equal(draws,1);
  assert.deepEqual(out.beforeChar,['always','ignore','recursive']);
  assert.match(out.diagnostics.join(),/概率/);
});

test('递归层级、排除、阻断、环路与预算淘汰', () => {
  const entries = [keyed('start','next'),keyed('next','start',{delayUntilRecursion:true}),
    keyed('next','excluded',{extensions:{exclude_recursion:true}}),keyed('next','secret',{preventRecursion:true}),
    keyed('secret','leak'),keyed('start','later',{extensions:{delay_until_recursion:2}})];
  assert.deepEqual(run(entries,['start']).beforeChar,['next','start','secret','later']);
  assert.deepEqual(run(entries,['start'],{maxRecursionDepth:1}).beforeChar,['next','start','secret']);
  assert.deepEqual(run(entries,['start'],{recursiveScanning:false}).beforeChar,['next']);
  const calls = [];
  const result = run([fixed('oversized'),keyed('oversized','x')],[],{tokenBudget:1,substituteParams:s=>calls.push(s)});
  assert.equal(result.activatedCount,0);
  assert.deepEqual(calls,[]);
  assert.match(result.diagnostics.join(),/预算/);
});

test('分组权重、强制覆盖、正向辅助得分、跨递归组互斥', () => {
  const group = 'setting';
  const entries = [fixed('a',{group,groupWeight:10}),fixed('b',{extensions:{group,group_weight:90}})];
  assert.deepEqual(run(entries,[],{random:()=>0.01}).beforeChar,['a']);
  assert.deepEqual(run(entries,[],{random:()=>0.5}).beforeChar,['b']);
  entries.push(fixed('c',{group,groupOverride:true,order:2}),fixed('d',{group,order:3,extensions:{group_override:true}}));
  assert.deepEqual(run(entries).beforeChar,['d']);
  const result = run([keyed('a','low',{group,useGroupScoring:true}),
    keyed('a','winner',{group,keysecondary:['b'],extensions:{use_group_scoring:true}}),
    keyed('winner','later',{group:'other, setting',groupOverride:true})],['a b'],{random:()=>0});
  assert.deepEqual(result.beforeChar,['winner']);
  assert.match(result.diagnostics.join(),/分组/);
});

test('宏展开后递归匹配，稀疏延迟分组只按先后顺序开放', () => {
  const calls = [];
  const entries = [fixed('{{place}}'), keyed('harbor', 'first', {delayUntilRecursion:9}),
    keyed('first', 'last', {delayUntilRecursion:99})];
  const out = run(entries,[],{substituteParams:s=>{calls.push(s);return s.replace('{{place}}','harbor');}});
  assert.deepEqual(out.beforeChar,['harbor','first','last']);
  assert.deepEqual(calls,['{{place}}','first','last']);
});

test('未设置持续时冷却从激活时开始，同名书切换不串联', () => {
  const entries = [keyed('start','cool',{cooldown:3,scanDepth:1})];
  const start = run(entries,['start']);
  assert.equal(run(entries,['start','start'], {state:start.state}).activatedCount,0);
  assert.equal(run(entries,['start','x','x','start'], {state:start.state}).activatedCount,1);
  const twins = [0,1].map(() => ({name:'same',entries:[keyed('start','sticky',{sticky:4,scanDepth:1,probability:50})]}));
  const draws = [0,0.9];
  const first = run([],['start'],{books:twins,random:()=>draws.shift()});
  const second = run([],['start','z'],{books:twins,state:first.state});
  assert.equal(second.activatedCount,1);
});

test('按消息数延迟、持续、冷却，状态 JSON 往返和重生成不推进时钟', () => {
  const entries = [keyed('hit','once',{uid:42,extensions:{delay:2,sticky:3,cooldown:2,scan_depth:1}})];
  const next = (texts,state) => run(entries,texts,{state});
  assert.equal(next(['hit']).activatedCount,0);
  const start = next(['x','hit']);
  assert.equal(start.activatedCount,1);
  const state = JSON.parse(JSON.stringify(start.state));
  Object.freeze(state);
  const again = next(['x','hit'],state);
  assert.deepEqual(again.state,state);
  const texts = ['x','hit'];
  let last = start;
  for (const [text,count] of [['z',1],['z',1],['hit',0],['hit',0],['hit',1]]) {
    texts.push(text); last = next(texts,last.state); assert.equal(last.activatedCount,count);
  }
  assert.deepEqual(start.state,state);
  assert.equal(next(['x','hit','z'],last.state).activatedCount,1);
  assert.equal(next(['x','other','z'],last.state).activatedCount,0);
  assert.ok(!JSON.stringify(last.state).includes('hit'));
});

test('切换回复时旧分支效果失效，跨书同 uid 不串联，持续期间不重抽', () => {
  const books = ['A','B'].map(id => ({id, entries:[keyed(id,id,{uid:0,sticky:4,probability:50,scanDepth:1})]}));
  const first = {swipes:['A','B'],swipe_id:0};
  const start = lore.evaluateLorebooks({books,messages:[first],random:()=>0.1});
  const check = swipe_id => lore.evaluateLorebooks({books,state:start.state,messages:[{...first,swipe_id},{content:'x'}],random:()=>assert.fail('unexpected random')});
  assert.deepEqual(check(0).beforeChar,['A']);
  assert.deepEqual(check(1).beforeChar,[]);
});

// ── P0-B：世界书高级规则（扫描源、角色过滤、预算/ignoreBudget、min activations、策略）──
test('世界书预算：默认保留单书 token_budget，全局预算仅显式开关生效', () => {
  const books = [{ token_budget: 2048 }];
  assert.deepEqual(
    lore.resolveWorldInfoBudget(books, { settings: { world_info_budget: 25 } , maxContext: 8000 }),
    { tokenBudget: 2048, source: 'book' },
  );
  assert.deepEqual(
    lore.resolveWorldInfoBudget(books, {
      settings: { world_info_use_global_budget: true, world_info_budget: 25, world_info_budget_cap: 0 },
      maxContext: 8000,
    }),
    { tokenBudget: 2000, source: 'global' },
  );
  assert.deepEqual(
    lore.resolveWorldInfoBudget(books, {
      settings: { world_info_use_global_budget: true, world_info_budget: 25, world_info_budget_cap: 1000 },
      maxContext: 8000,
    }),
    { tokenBudget: 1000, source: 'global' },
  );
  assert.equal(lore.resolveWorldInfoBudget([{ token_budget: 0 }], { settings: {}, maxContext: 8000 }).tokenBudget, 0);
});

test('额外扫描源、characterFilter、ignoreBudget、vectorized 与角色过滤', () => {
  const card = {
    id: 'card_a',
    data: {
      name: 'Aria', tags: ['hero', 'magic'],
      extensions: { depth_prompt: { prompt: 'hidden depth' } },
    },
  };
  const scanData = {
    personaDescription: 'wandering mage',
    characterDescription: 'dragon knight',
    characterPersonality: 'brave',
    characterDepthPrompt: 'hidden depth',
    scenario: 'castle',
    creatorNotes: 'secret note',
    cardId: 'card_a',
    cardName: 'Aria',
    cardTags: ['hero', 'magic'],
  };
  const entries = [
    keyed('dragon', 'desc', { matchCharacterDescription: true }),
    keyed('wandering', 'persona', { matchPersonaDescription: true }),
    keyed('castle', 'scenario', { matchScenario: true }),
    keyed('secret', 'notes', { matchCreatorNotes: true }),
    keyed('brave', 'pers', { matchCharacterPersonality: true }),
    keyed('hidden', 'depth', { matchCharacterDepthPrompt: true }),
    keyed('x', 'filterOut', { characterFilter: { names: ['other.png'], isExclude: false } }),
    keyed('x', 'filterIn', { characterFilter: { names: ['card_a.png'], isExclude: false } }),
    keyed('x', 'filterExclude', { characterFilter: { names: ['card_a'], isExclude: true } }),
    keyed('x', 'tagIn', { characterFilter: { tags: ['hero'], isExclude: false } }),
    keyed('x', 'tagExclude', { characterFilter: { tags: ['hero'], isExclude: true } }),
    keyed('x', 'vector', { vectorized: true }),
    fixed('ignore-me', { ignoreBudget: true }),
  ];
  const result = lore.evaluateLorebooks({
    books: [{ id: 'book', entries }],
    card,
    messages: [{ role: 'user', content: 'x' }],
    scanData,
    tokenBudget: 100,
  });
  assert.deepEqual(result.beforeChar, ['ignore-me', 'desc', 'persona', 'scenario', 'notes', 'pers', 'depth', 'filterIn', 'tagIn']);
  assert.match(result.diagnostics.join(), /向量词条/);
  assert.match(result.diagnostics.join(), /被角色\/标签过滤/);
  assert.match(result.diagnostics.join(), /忽略预算/);
  assert.equal(result.activatedCount, 9);
});

test('消息角色名、全局大小写/整词与扫描匹配设置', () => {
  const namedMessages = [{ role: 'user', name: 'Alice', content: 'hi' }];
  assert.deepEqual(lore.evaluateLorebooks({
    books: [{ id: 'book', entries: [keyed('Alice', 'named')] }],
    messages: namedMessages,
  }).beforeChar, ['named']);
  assert.deepEqual(lore.evaluateLorebooks({
    books: [{ id: 'book', entries: [keyed('Alice', 'named')] }],
    messages: namedMessages,
    includeNames: false,
  }).beforeChar, []);
  const caseEntries = [keyed('Dragon', 'case'), keyed('cat', 'whole')];
  const caseMessages = [{ content: 'dragon catalog' }];
  assert.deepEqual(run(caseEntries, ['dragon catalog']).beforeChar, ['case', 'whole']);
  assert.deepEqual(lore.evaluateLorebooks({
    books: [{ id: 'book', entries: caseEntries }],
    messages: caseMessages,
    caseSensitive: true,
  }).beforeChar, ['whole']);
  assert.deepEqual(lore.evaluateLorebooks({
    books: [{ id: 'book', entries: [keyed('cat', 'whole')] }],
    messages: [{ content: 'CAT!' }],
    matchWholeWords: true,
  }).beforeChar, ['whole']);
  assert.deepEqual(lore.evaluateLorebooks({
    books: [{ id: 'book', entries: [keyed('cat', 'whole')] }],
    messages: [{ content: 'catalog' }],
    matchWholeWords: true,
  }).beforeChar, []);
});

test('ignoreBudget 词条可越过预算，但普通词条仍被预算淘汰', () => {
  const entries = [fixed('A'.repeat(10)), fixed('B'.repeat(10), { ignoreBudget: true }), fixed('C'.repeat(10))];
  const out = lore.evaluateLorebooks({ books: [{ id: 'book', entries }], messages: [], tokenBudget: 5 });
  assert.deepEqual(out.beforeChar, ['A'.repeat(10), 'B'.repeat(10)]);
  assert.equal(out.activatedCount, 2);
  assert.match(out.diagnostics.join(), /超出预算/);
});

test('min_activations 不足时向更早历史推进扫描深度', () => {
  const messages = ['deep', 'x', 'x', 'x', 'x'].map(content => ({ role: 'user', content }));
  const entries = [keyed('deep', 'deep hit')];
  const out = lore.evaluateLorebooks({
    books: [{ id: 'book', entries }], messages,
    scanDepth: 1, minActivations: 1, minActivationsDepthMax: 0,
  });
  assert.deepEqual(out.beforeChar, ['deep hit']);
  const limited = lore.evaluateLorebooks({
    books: [{ id: 'book', entries }], messages,
    scanDepth: 1, minActivations: 1, minActivationsDepthMax: 3,
  });
  assert.deepEqual(limited.beforeChar, []);
});

test('角色书/全局书插入策略影响预算优先顺序', () => {
  const books = [
    { id: 'global', scope: 'global', entries: [fixed('G'.repeat(10))] },
    { id: 'char', scope: 'character', character_ids: ['card1'], entries: [fixed('C'.repeat(10))] },
  ];
  const card = { id: 'card1', data: {} };
  const charFirst = lore.evaluateLorebooks({ books, card, tokenBudget: 5, characterStrategy: 1 });
  const globalFirst = lore.evaluateLorebooks({ books, card, tokenBudget: 5, characterStrategy: 2 });
  assert.deepEqual(charFirst.beforeChar, ['C'.repeat(10)]);
  assert.deepEqual(globalFirst.beforeChar, ['G'.repeat(10)]);
});
