'use strict';

/**
 * S1 阶段（单卡高频交互与阅读体验）单元测试：
 * 1. dryRun: true 零副作用保证（不递增 loreState、不返回 loreState、不污染 macroVars/globalMacroVars）
 * 2. context.breakdown 分区 Token 统计（默认管线与预设管线含系统消息合并）
 * 3. 隐藏楼层过滤（is_hidden / hidden / is_system / extra.bbs_hidden 均不发给模型）
 * 4. 续写（continue）与代写（impersonate）提示词组装及前端状态互斥契约
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const pipeline = require('../web/static/theater/prompt-pipeline.js');

test('dryRun: true 严格零副作用：不修改 loreState 计时、不返回 loreState、不污染宏变量', () => {
  const loreState = { timers: { 'book1:1': { stickyUntil: 2, cooldownUntil: 0 } }, turn: 3 };
  const loreStateBefore = JSON.stringify(loreState);
  const macroVars = { mood: 'calm' };
  const globalMacroVars = { counter: '1' };

  const card = {
    id: 'c_dry',
    data: {
      name: '测试角色',
      description: '设定描述 {{setvar::mood::excited}}{{setglobalvar::counter::99}}',
    },
  };
  const lorebooks = [{
    id: 'book1',
    name: '测试世界书',
    entries: [{
      uid: 1,
      comment: '触发词条',
      key: ['钥匙'],
      content: '这是一条带有冷却和持续的世界书设定。',
      enabled: true,
      sticky: 2,
      cooldown: 3,
      position: 0,
    }],
  }];
  const session = {
    id: 's_dry',
    chat_metadata: { loreState, global_variables: globalMacroVars },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白' },
      { id: 'm1', role: 'user', content: '我掏出了钥匙。' },
    ],
  };

  const res = pipeline.buildTheaterRequest({
    dryRun: true,
    card,
    session,
    lorebooks,
    macroVars,
    globalMacroVars,
    settings: { max_context: 4096, max_tokens: 512 },
  });

  assert.equal(res.context.dryRun, true);
  assert.equal(res.loreState, undefined, 'dryRun 模式绝不能回传可变 loreState');
  assert.equal(JSON.stringify(loreState), loreStateBefore, 'dryRun 绝不能原地修改 loreState');
  assert.equal(macroVars.mood, 'calm', 'dryRun 绝不能污染局部宏变量');
  assert.equal(globalMacroVars.counter, '1', 'dryRun 绝不能污染全局宏变量');
  assert.ok(Array.isArray(res.context.lore) && res.context.lore.length >= 1, 'dryRun 仍需返回命中的世界书诊断');
});

test('context.breakdown 准确统计 system/character/lorebook/history/tools/reserved（默认管线与预设管线）', () => {
  const card = {
    id: 'c_bd',
    data: {
      name: '艾拉',
      description: '资深图书管理员，性格沉稳。',
      personality: '温和理性',
      scenario: '傍晚的旧书店',
    },
  };
  const lorebooks = [{
    id: 'lb_bd',
    name: '设定集',
    entries: [{
      uid: 10,
      comment: '旧书店规矩',
      key: ['借书'],
      content: '借书必须登记姓名与日期，逾期不候。',
      enabled: true,
      position: 0,
    }],
  }];
  const session = {
    id: 's_bd',
    messages: [
      { id: 'm0', role: 'assistant', content: '欢迎来到旧书店。' },
      { id: 'm1', role: 'user', content: '我想借书。' },
    ],
  };

  // 默认管线
  const resDefault = pipeline.buildTheaterRequest({
    dryRun: true,
    card,
    session,
    lorebooks,
    settings: { max_context: 8192, max_tokens: 512 },
  });
  const bd1 = resDefault.context.breakdown;
  assert.ok(bd1 && typeof bd1 === 'object');
  assert.ok(bd1.system > 0, 'system > 0');
  assert.ok(bd1.character > 0, 'character > 0');
  assert.ok(bd1.lorebook > 0, 'lorebook > 0');
  assert.ok(bd1.history > 0, 'history > 0');
  assert.equal(bd1.tools, 0);
  assert.equal(bd1.reserved, 512);

  // 预设管线（含系统消息合并）
  const preset = {
    name: '测试预设',
    max_context: 8192,
    max_tokens: 256,
    squash_system_messages: true,
    prompts: [
      { identifier: 'main', role: 'system', content: '主系统指令', enabled: true },
      { identifier: 'worldInfoBefore', marker: true, enabled: true },
      { identifier: 'charDescription', marker: true, enabled: true },
      { identifier: 'chatHistory', marker: true, enabled: true },
    ],
    prompt_order: [{
      character_id: 100001,
      order: [
        { identifier: 'main', enabled: true },
        { identifier: 'worldInfoBefore', enabled: true },
        { identifier: 'charDescription', enabled: true },
        { identifier: 'chatHistory', enabled: true },
      ],
    }],
  };
  const resPreset = pipeline.buildTheaterRequest({
    dryRun: true,
    card,
    session,
    lorebooks,
    preset,
    settings: {},
  });
  const bd2 = resPreset.context.breakdown;
  assert.ok(bd2.system > 0, '预设合并后仍保留 system 分区统计');
  assert.ok(bd2.character > 0, '预设合并后仍保留 character 分区统计');
  assert.ok(bd2.lorebook > 0, '预设合并后仍保留 lorebook 分区统计');
  assert.ok(bd2.history > 0, '预设合并后仍保留 history 分区统计');
  assert.equal(bd2.reserved, 256);
});

test('隐藏楼层（is_hidden / hidden / is_system / extra.bbs_hidden）绝不发送给模型', () => {
  const session = {
    id: 's_hide',
    messages: [
      { id: 'm0', role: 'assistant', content: '可见开场白' },
      { id: 'm1', role: 'user', content: '被 is_hidden 隐藏', is_hidden: true },
      { id: 'm2', role: 'assistant', content: '被 bbs_hidden 隐藏', extra: { bbs_hidden: true } },
      { id: 'm3', role: 'user', content: '被 is_system 隐藏', is_system: true },
      { id: 'm4', role: 'user', content: '唯一可见的用户发言' },
    ],
  };
  const res = pipeline.buildTheaterRequest({
    dryRun: true,
    card: { data: { name: '角色' } },
    session,
    settings: { max_context: 4096, max_tokens: 256 },
  });
  const joined = res.messages.map((m) => m.content).join('\n');
  assert.match(joined, /可见开场白/);
  assert.match(joined, /唯一可见的用户发言/);
  assert.doesNotMatch(joined, /被 is_hidden 隐藏/);
  assert.doesNotMatch(joined, /被 bbs_hidden 隐藏/);
  assert.doesNotMatch(joined, /被 is_system 隐藏/);
});

test('续写（continue）与代写（impersonate）组装及前端全局互斥锁契约', () => {
  const session = {
    id: 's_ci',
    messages: [
      { id: 'm0', role: 'assistant', content: '她停在门前，欲言又止。' },
    ],
  };
  const contReq = pipeline.buildTheaterRequest({
    dryRun: true,
    generationType: 'continue',
    card: { data: { name: '林汐' } },
    session,
    settings: { user_name: '阿澈', max_context: 4096, max_tokens: 256 },
  });
  assert.match(contReq.messages.at(-1).content, /无缝续写/);

  const impReq = pipeline.buildTheaterRequest({
    dryRun: true,
    generationType: 'impersonate',
    impersonatePrompt: '以 {{user}} 视角代写一段话',
    card: { data: { name: '林汐' } },
    session,
    settings: { user_name: '阿澈', max_context: 4096, max_tokens: 256 },
  });
  assert.match(impReq.messages.at(-1).content, /阿澈/);

  // 校验 theater-ui.js 中 runContinue / runImpersonate 均受 state.streaming 全局互斥锁保护，
  // 且工具按钮、悬浮卡片与防抢滚动阈值完整存在
  const uiSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  assert.match(uiSrc, /async function runContinue[\s\S]{0,120}if \(state\.streaming\) return;/);
  assert.match(uiSrc, /async function runImpersonate[\s\S]{0,120}if \(state\.streaming\) return;/);
  assert.match(uiSrc, /aria-label="剧场工具"/);
  assert.match(uiSrc, /<= 48/);
});
