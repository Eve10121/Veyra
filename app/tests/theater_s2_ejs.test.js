'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const sandbox = require('../web/static/theater/template-sandbox.js');
const pipeline = require('../web/static/theater/prompt-pipeline.js');
const { buildTemplateWorldbooks } = require('../web/static/theater/lorebook-engine.js');

test('EJS 管线按需读取内嵌停用词条，支持异步脚本、原样输出和转义输出', async () => {
  const card = { id: 'card', data: { name: '向导', character_book: { name: '地图', entries: [
    { comment: '控制器', enabled: true, constant: true, content: [
      '<%_ const source = await getwi("目录"); _%>',
      '<%= source %>|<%- await getwi("地图", "事件") %>|<%- await getwi(null, "目录") %>',
    ].join('\n') },
    { uid: 0, comment: '目录', enabled: false, constant: true, content: '<北门>' },
    { name: '事件', enabled: false, content: '{{user}}与{{char}}同行' },
    { comment: '未请求', enabled: false, constant: true, content: '没有触发的资料' },
  ] } } };
  const req = await pipeline.buildTheaterRequestAsync({
    card, session: { messages: [{ role: 'user', content: '继续' }] },
    settings: { user_name: '旅人' }, dryRun: true, traceTemplates: true,
  });
  assert.equal(req.context.ejs.failed, 0);
  assert.equal(req.context.ejs.rendered, 1);
  assert.match(req.messages.map(m => m.content).join('\n'), /&lt;北门&gt;\|旅人与向导同行\|<北门>/);
  assert.doesNotMatch(JSON.stringify(req), /没有触发的资料|await getwi/);
});

test('getwi 先隔离书库再按主书、附加和公共书查找，不恢复已删除的提取书', async () => {
  const card = { id: 'one', data: { character_book: { name: '主书', entries: [{ comment: '标题', content: '旧版' }] } } };
  const entry = (content, comment = '标题') => ({ uid: 0, comment, content, enabled: false });
  const own = { name: '主书', scope: 'character', source_card_id: 'one',
    entries: [entry('新版'), { ...entry('已删', '已删'), deleted: true }] };
  const books = [
    { name: '主书', source_card_id: 'two', scope: 'global', entries: [entry('同名其他卡')] },
    { name: '其他', character_ids: ['two'], scope: 'global', entries: [entry('跨卡')] },
    { name: '公共', scope: 'global', entries: [entry('公共内容'), entry('共享', '通用')] },
    { name: '关闭', scope: 'global', enabled: false, entries: [entry('不可见')] },
    { name: '附加', character_ids: ['one'], entries: { 0: entry('附加内容'), 1: entry('补充', '通用') } },
    own,
  ];
  const rows = [
    { role: 'system', content: '<% setvar("tmp", await getwi("标题")); %>' },
    { role: 'system', content: '<%- getvar("tmp") %>|<%- await getwi("附加", 0) %>|<%- await getwi("通用") %>|<%- await getWorldInfo("公共", /^标题$/) %>|<%- await getwi("其他","标题") %><%- await getwi("已删") %>' },
  ];
  const worldbooks = buildTemplateWorldbooks(books, card, rows);
  assert.deepEqual(worldbooks.map(b => b.name), ['主书', '附加', '公共']);
  assert.doesNotMatch(JSON.stringify(worldbooks), /同名其他卡|跨卡|不可见|已删|旧版/);
  const result = await sandbox.renderMessages(rows, { worldbooks }, { trace: true, dryRun: true });
  assert.equal(result.stats.failed, 0);
  assert.deepEqual(result.varChanges, []);
  assert.equal(result.messages[0].content, '新版|附加内容|补充|公共内容|');
  assert.deepEqual(Array.from(result.stats.trace[1].missing), ['getwi:其他/标题', 'getwi:已删']);
  assert.deepEqual(buildTemplateWorldbooks([{ ...own, deleted: true }], card, rows), []);
  assert.deepEqual(buildTemplateWorldbooks([{ ...own, enabled: false }], card, rows), []);
  assert.deepEqual(buildTemplateWorldbooks(books, card, [{ content: '<%= user %>' }]), []);
});

test('异步模板抛错、悬挂或在 await 后死循环都回退，后续模板不接收失败写入', async () => {
  const rows = [
    '<% setvar("x", 1); await Promise.reject(Error("异步失败")); %>',
    '<% setvar("x", 2); await new Promise(() => {}); %>',
    '<% await getwi("空"); setvar("x", 3); while (true) {} %>',
    '<%- await Promise.resolve(getvar("x", { defaults: "原值" })) %>',
  ].map(content => ({ role: 'system', content }));
  const result = await sandbox.renderMessages(rows, {}, { timeoutMs: 250 });
  assert.equal(result.stats.failed, 3);
  assert.equal(result.stats.timedOut, 2);
  assert.match(result.diagnostics[0], /异步失败/);
  assert.deepEqual(result.messages.slice(0, 3), rows.slice(0, 3));
  assert.equal(result.messages[3].content, '原值');
  assert.deepEqual(result.varChanges, []);
});

test('S2 EJS 基础语法：脚本块、去空白 <%_ _%>、转义 <%= %>、原样 <%- %> 与注释 <%# %>', async () => {
  const tpl = [
    '<%# 注释不应出现在结果里 %>',
    '角色：<%- char %> / 玩家：<%= user %>',
    '<%_ if (getvar("stat_data.世界.地点", { defaults: "" }).includes("公寓")) { _%>',
    '当前在家中，可选动作：<%- getvar("stat_data.动作", { defaults: "休息" }) %>',
    '<%_ } else { _%>',
    '当前在户外',
    '<%_ } _%>',
    '字面量：<%%= raw %>',
  ].join('\n');

  const res = await sandbox.renderTemplate(tpl, {
    char: '林星',
    user: '<夏沫>',
    chatVariables: { stat_data: { 世界: { 地点: '月光里公寓' }, 动作: '看手机' } },
  });

  assert.equal(res.ok, true);
  assert.equal(res.timedOut, false);
  assert.doesNotMatch(res.output, /注释不应出现/);
  assert.match(res.output, /角色：林星 \/ 玩家：&lt;夏沫&gt;/);
  assert.match(res.output, /当前在家中，可选动作：看手机/);
  assert.doesNotMatch(res.output, /当前在户外/);
  assert.match(res.output, /字面量：<%= raw %>/);
});

test('S2 EJS 跨消息 setvar 临时传递与零污染：不改写调用方原始变量对象', async () => {
  const origChatVars = { stat_data: { 分数: 10 }, 玩法开关: { 不出选项: false } };
  const snapshotBefore = JSON.stringify(origChatVars);

  const msgs = [
    { role: 'system', content: '<%_ setvar("tempFlag", "ok"); setLocalVar("bonus", 5); _%>' },
    { role: 'system', content: '状态：<%- getvar("tempFlag") %>，总分=<%- _.sum([getvar("stat_data.分数"), getLocalVar("bonus")]) %>，模式=<%- _.get(TavernHelper.getVariables({ type: "extension", extension_id: "mvu_settings" }), "更新方式") %>' },
    { role: 'user', content: '普通用户消息不走模板' },
  ];

  const res = await sandbox.renderMessages(msgs, {
    char: '测试角色',
    user: '玩家',
    chatVariables: origChatVars,
  }, { dryRun: false });

  assert.equal(res.stats.rendered, 2);
  assert.equal(res.stats.failed, 0);
  // 首条纯模板系统消息求值后为空，自动跳过
  assert.equal(res.messages.length, 2);
  assert.equal(res.messages[0].content, '状态：ok，总分=15，模式=随AI输出');
  assert.equal(res.messages[1].content, '普通用户消息不走模板');
  assert.equal(res.varChanges.length, 2);
  // 原始入参对象绝对未被污染
  assert.equal(JSON.stringify(origChatVars), snapshotBefore);
});

test('S2 安全红线：死循环在硬超时内中止降级原文，宿主机 API 与原型污染全部拦截', async () => {
  const t0 = Date.now();
  const loopRes = await sandbox.renderTemplate('<% while (true) {} %>', {}, { timeoutMs: 80 });
  const elapsed = Date.now() - t0;
  assert.equal(loopRes.ok, false);
  assert.equal(loopRes.timedOut, true);
  assert.equal(loopRes.output, '<% while (true) {} %>');
  assert.ok(elapsed < 1500, `超时中止耗时过长: ${elapsed}ms`);

  const probeTpl = [
    'process=<%- typeof process %>',
    'require=<%- typeof require %>',
    'document=<%- typeof document %>',
    'window=<%- typeof window %>',
    'fetch=<%- typeof fetch %>',
    'localStorage=<%- typeof localStorage %>',
    '<%_ setvar("__proto__.polluted", "yes"); _%>',
  ].join('|');

  const probeRes = await sandbox.renderTemplate(probeTpl, {});
  assert.equal(probeRes.ok, true);
  assert.equal(probeRes.output, 'process=undefined|require=undefined|document=undefined|window=undefined|fetch=undefined|localStorage=undefined|');
  assert.equal(({}).polluted, undefined);
});

test('S2 管线集成：buildTheaterRequestAsync 求值并更新 Token、支持 ejs_enabled 开关与 dryRun 零副作用', async () => {
  const card = {
    id: 'card_ejs_test',
    data: {
      name: '都市测试卡',
      description: '基础设定。',
      character_book: {
        entries: [
          {
            uid: 1,
            comment: '条件世界书',
            enabled: true,
            constant: true,
            position: 'after_char',
            content: '<%_ if (getvar("玩法开关.不出选项", { scope: "chat" }) !== true) { _%>必须输出四方向行为选项<%_ } else { _%>' + '冗余停用说明。'.repeat(200) + '<%_ } _%>',
          },
        ],
      },
    },
  };
  const session = {
    id: 'sess_ejs_test',
    chat_metadata: { variables: { 玩法开关: { 不出选项: false } } },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白' },
      { id: 'm1', role: 'user', content: '继续' },
    ],
  };

  // 1. 开启 EJS（默认）+ dryRun
  const onReq = await pipeline.buildTheaterRequestAsync({
    dryRun: true,
    generationType: 'normal',
    card,
    session,
    settings: { ejs_enabled: true, user_name: '夏沫' },
  });
  const onAll = onReq.messages.map((m) => m.content).join('\n');
  assert.match(onAll, /必须输出四方向行为选项/);
  assert.doesNotMatch(onAll, /冗余停用说明/);
  assert.doesNotMatch(onAll, /<%/);
  assert.equal(onReq.context.ejs.enabled, true);
  assert.equal(onReq.context.ejs.rendered, 1);
  assert.equal(onReq.context.ejs.failed, 0);
  assert.equal(onReq.loreState, undefined);

  // 2. 关闭 EJS 开关：严格退回原文并给出宏告警
  const offReq = await pipeline.buildTheaterRequestAsync({
    dryRun: true,
    generationType: 'normal',
    card,
    session,
    settings: { ejs_enabled: false, user_name: '夏沫' },
  });
  const offAll = offReq.messages.map((m) => m.content).join('\n');
  assert.match(offAll, /<%_/);
  assert.equal(offReq.context.ejs.enabled, false);
  assert.ok(offReq.context.estimatedTokens > onReq.context.estimatedTokens);
});
