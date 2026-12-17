'use strict';

/**
 * 典型复杂角色卡闭环回归测试（脱敏最小化结构，不读写用户真实存档）：
 * - 范式 A（白百合型）：自注入状态栏正则 + Mvu.replaceMvuData 写回即读闭环 + swipeVariables 同步
 * - 范式 B（都市春光型）：[初始化] 开场 + 4 条链式 <StatusPlaceHolderImpl/> 面板 + 围栏内嵌套反引号
 * - 范式 C（江念/柏宝书型）：扩展拦截 + 流式期间并发 saveChat 落盘 bbs_leaf 不丢流式消息
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const shim = require('../web/static/theater/st-compat-shim.js');
const rx = require('../web/static/theater/regex-renderer.js');

test('范式 A（白百合型）：自注入状态栏正则不重复补占位符，Mvu.replaceMvuData 写回后同微任务可读新收据', async () => {
  const cardRegexes = [
    {
      scriptName: '缺少占位符时补充状态栏',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '/^(?![\\s\\S]*<\\s*StatusPlaceHolderImpl\\b)([\\s\\S]*)$/i',
      replaceString: '$1\n<StatusPlaceHolderImpl/>',
    },
    {
      scriptName: '显示关系状态面板',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '/<\\s*StatusPlaceHolderImpl\\s*\\/?\\s*>/gi',
      replaceString: '```html\n<!doctype html><html><body><div>关系状态面板</div></body></html>\n```',
    },
  ];
  // 真实试跑探测：卡片已自带负向前瞻补充规则，不应再外部补占位符
  assert.equal(rx.needsStatusPlaceholder(cardRegexes), false);

  const compat = shim.createCompatInstance();
  const card = { id: 'card_archetype_a', data: { name: '角色A', extensions: { regex_scripts: cardRegexes } } };
  const sess = {
    id: 'sess_archetype_a',
    chat_metadata: { variables: { stat_data: { 关系: { revision: 0, xp: 0 } } } },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白', swipes: ['开场白'], swipe_id: 0, variables: { stat_data: { 关系: { revision: 0, xp: 0 } } } },
      { id: 'm1', role: 'user', content: '互动', swipes: ['互动'], swipe_id: 0, variables: { stat_data: { 关系: { revision: 0, xp: 0 } } } },
      { id: 'm2', role: 'assistant', content: '首轮回复', swipes: ['首轮回复'], swipe_id: 0 },
    ],
  };

  // 通过唯一写入口记录未结算初态（模拟 onDone 写回）
  shim.variables.writeMessageVariables(sess.messages[2], { stat_data: { 关系: { revision: 0, xp: 0 } } }, sess, 2);

  // 模拟同源脚本 iframe 内的 TavernHelper 运行时
  const scriptRt = rx.createTavernHelperRuntime({
    messages: sess.messages.map((m, i) => ({
      message_id: i,
      role: m.role,
      swipe_id: m.swipe_id || 0,
      swipes: m.swipes,
      swipes_data: [m.variables || {}],
      data: m.variables || {},
    })),
    lastMessageId: 2,
    chatVariables: sess.chat_metadata.variables,
  });

  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelectorAll() {
      return [{
        dataset: { frameId: 'f_script_a' },
        contentWindow: {
          TavernHelper: scriptRt,
          postMessage() {},
        },
      }];
    },
  };
  try {
    compat.configureHost({
      saveSessionFn: async (s) => JSON.parse(JSON.stringify(s)),
      onMvuReplaced: (updated) => {
        rx.broadcastToIframes('variable_updated', updated.chat_metadata.variables || {}, {
          messages: updated.messages.map((m, i) => ({
            message_id: i,
            role: m.role,
            swipe_id: m.swipe_id || 0,
            swipes: m.swipes,
            swipes_data: [m.variables || {}],
            data: m.variables || {},
          })),
          lastMessageId: updated.messages.length - 1,
          chatVariables: updated.chat_metadata.variables || {},
        });
      },
    });
    compat.syncFromSession(sess, card, [card], { user_name: '玩家' });

    const settled = { stat_data: { 关系: { revision: 1, xp: 160, lastRound: { turnId: 'round-1' } } } };
    await compat.Mvu.replaceMvuData(settled, { type: 'message', message_id: 2 });

    // await 返回后的同一微任务内，脚本侧立刻读取 swipes_data 与 getVariables 必须是 revision=1
    const msg2 = scriptRt.getChatMessages(2, { include_swipes: true }).at(-1);
    assert.equal(msg2.swipes_data[0].stat_data['关系'].revision, 1);
    assert.equal(msg2.swipes_data[0].stat_data['关系'].lastRound.turnId, 'round-1');
    assert.equal(scriptRt.getVariables({ type: 'message', message_id: 2 }).stat_data['关系'].revision, 1);

    // 持久化字段三处完全一致
    assert.equal(sess.messages[2].variables.stat_data['关系'].revision, 1);
    assert.equal(sess.messages[2].extra.variables.stat_data['关系'].revision, 1);
    assert.equal(sess.messages[2].extra.swipeVariables['0'].stat_data['关系'].revision, 1);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test('范式 B（都市春光型）：[初始化] 开场 + 4 条链式状态栏自动补占位符并按序产出全部面板', () => {
  const cardRegexes = [
    {
      scriptName: '开始游戏-初始化',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [1, 2],
      findRegex: '/\\[初始化\\]/g',
      replaceString: '```html\n<html><body><div>初始化向导</div></body></html>\n```',
    },
    {
      scriptName: 'AI 屏蔽占位符',
      disabled: false,
      markdownOnly: false,
      promptOnly: true,
      placement: [2],
      findRegex: '/<StatusPlaceHolderImpl\\/>/g',
      replaceString: '',
    },
    {
      scriptName: '面板1-直播间',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '\n\n```\n<head><style>.live{}</style></head><body><div>直播间</div></body>\n```\n\n<StatusPlaceHolderImpl/>',
    },
    {
      scriptName: '面板2-小浪书',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '\n\n```\n<head><style>.app{}</style></head><body><div>小浪书</div><script>const fence="```";</script></body>\n```\n\n<StatusPlaceHolderImpl/>',
    },
    {
      scriptName: '面板3-行为选项',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '<StatusPlaceHolderImpl/>\n\n```\n<html><body><div>行为选项</div></body></html>\n```\n',
    },
    {
      scriptName: '面板4-MVU主状态栏',
      disabled: false,
      markdownOnly: true,
      promptOnly: false,
      placement: [2],
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '```\n<head><style>.mvu{}</style></head><body><div>MVU主状态栏</div></body>\n```',
    },
  ];

  // 真实试跑探测：不依赖开场白是否含占位符，也不被链式透传误判
  assert.equal(rx.needsStatusPlaceholder(cardRegexes), true);

  // 普通非 MVU 卡返回 false
  assert.equal(rx.needsStatusPlaceholder([cardRegexes[0], cardRegexes[1]]), false);

  const rawReply = '第一天搬进新公寓。\n\n<StatusPlaceHolderImpl/>';
  const displayed = rx.applyRegexScripts(rawReply, cardRegexes, { placement: 2, depth: 0, markHtml: true });
  const htmlPanels = rx.segmentMixedContent(displayed).filter((s) => s.type === 'html');
  assert.equal(htmlPanels.length, 4);
  assert.match(htmlPanels[0].content, /直播间/);
  assert.match(htmlPanels[1].content, /小浪书/);
  assert.match(htmlPanels[2].content, /MVU主状态栏/);
  assert.match(htmlPanels[3].content, /行为选项/);
  for (const panel of htmlPanels) {
    assert.doesNotMatch(panel.content, /^\s*```/);
    assert.doesNotMatch(panel.content, /<StatusPlaceHolderImpl\/>/);
  }
});

test('范式 C（江念/柏宝书型）：流式生成期间扩展并发落盘不丢流式消息，合并后扩展元数据完整', async () => {
  const compat = shim.createCompatInstance();
  const card = { id: 'card_archetype_c', data: { name: '角色C' } };
  const sess = {
    id: 'sess_archetype_c',
    chat_metadata: {},
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白' },
      { id: 'm1', role: 'user', content: '继续走吧' },
    ],
  };
  let lastSaved = null;
  compat.configureHost({
    saveSessionFn: async (s) => {
      lastSaved = JSON.parse(JSON.stringify(s));
      return lastSaved;
    },
  });
  compat.syncFromSession(sess, card, [card], { user_name: '玩家' });
  const ctx = compat.getContext();

  const streamingMsg = { id: 'm2', role: 'assistant', content: '正在流式...', swipes: ['正在流式...'], swipe_id: 0, _streaming: true };
  sess.messages.push(streamingMsg);

  // 扩展在流式期间写回首楼摘要并触发 saveChat
  ctx.chat[0].extra = { ...(ctx.chat[0].extra || {}), bbs_leaf: { id: 'leaf_c0', summary: '首楼摘要' } };
  await ctx.saveChat();

  assert.equal(sess.messages.indexOf(streamingMsg), 2);
  assert.equal(lastSaved.messages.length, 2);
  assert.equal(lastSaved.messages[0].extra.bbs_leaf.id, 'leaf_c0');

  streamingMsg.content = '完整首轮正文';
  delete streamingMsg._streaming;
  compat.mergeIntoSession(sess);
  assert.equal(sess.messages.length, 3);
  assert.equal(sess.messages[0].extra.bbs_leaf.summary, '首楼摘要');
  assert.equal(sess.messages[2].content, '完整首轮正文');
});

test('范式 B 扩展（都市春光脚本与 MVU 结算）：压缩 import、含 async function 的顶层 await、错误归属与 VARIABLE_UPDATE_ENDED 原地写回', async () => {
  const sr = require('../web/static/theater/tavern-script-runner.js');

  // 1. 压缩 import/export（无空格）必须识别为 module
  assert.equal(sr.needsModuleScript("import{registerMvuSchema as r}from'https://example.com/mvu.js';"), true);
  assert.equal(sr.needsModuleScript("import'https://example.com/bundle.js';"), true);

  // 2. 同时定义 async function 且在文件末尾存在顶层 await 的脚本，必须识别为 module
  const mixedAwaitSrc = [
    'async function helper() { return await Promise.resolve(1); }',
    'if (typeof waitGlobalInitialized === "function") await waitGlobalInitialized("Mvu");',
  ].join('\n');
  assert.equal(sr.needsModuleScript(mixedAwaitSrc), true);

  // 3. 仅在 async function 内部使用 await 的普通脚本，不误判为 module
  const classicAsyncSrc = 'async function helper() { const v = await Promise.resolve(1); return v; }';
  assert.equal(sr.needsModuleScript(classicAsyncSrc), false);

  // 4. 多脚本合帧时错误上报归属当前执行的脚本而非 scripts[0]
  const html = sr.buildRunnerSrcdoc([
    { id: 'sc_mvu', name: 'MVU基础脚本', content: "import 'https://example.com/mvu.js';" },
    { id: 'sc_play', name: '玩法升级', content: mixedAwaitSrc },
  ], { frameId: 'f_test', vue: false, yaml: false, lodash: false, virtualStorage: false, jquery: false });
  assert.match(html, /window\.__veyraScriptId="sc_play";window\.__veyraScriptName="玩法升级"/);
  assert.match(html, /var curId=window\.__veyraScriptId\|\|sid;var curName=window\.__veyraScriptName\|\|sname/);

  // 5. mag_variable_update_ended 串行执行、支持 eventMakeLast，并把脚本原地改写的 stat_data 回传父页面
  const acks = [];
  const snap = {
    cardId: 'card_b',
    charName: '角色B',
    userName: '玩家',
    currentMessageId: 2,
    lastMessageId: 2,
    messages: [
      { message_id: 0, role: 'assistant', message: '开场白', data: {} },
      { message_id: 1, role: 'user', message: '开始', data: {} },
      { message_id: 2, role: 'assistant', message: '正文', data: {} },
    ],
  };
  const rt = rx.createTavernHelperRuntime(snap, (msg) => {
    if (msg && msg.type === 'veyra-th-event-ack') acks.push(msg);
  });
  const order = [];
  rt.eventMakeLast('mag_variable_update_ended', (vars) => {
    order.push('last');
    vars.stat_data._后置标记 = Boolean(vars.stat_data._行为选项);
  });
  rt.eventOn('mag_variable_update_ended', (vars) => {
    order.push('options');
    const m = rt.getChatMessages(-1)[0];
    const reported = vars.stat_data.本轮上报 && vars.stat_data.本轮上报.行为选项;
    if (reported) {
      delete vars.stat_data.本轮上报.行为选项;
      vars.stat_data._行为选项 = { 楼: Number(m.message_id), ...reported };
    }
  });
  // 将 last 再次挪到队尾，验证 eventMakeLast 语义
  const lastFn = (vars) => {
    order.push('final');
    vars.stat_data._最终确认 = vars.stat_data._行为选项 && vars.stat_data._行为选项.楼;
  };
  rt.eventMakeLast('mag_variable_update_ended', lastFn);

  const initialVars = {
    stat_data: {
      本轮上报: {
        行为选项: { 收: '方案1', 顺: '方案2', 进: '方案3', 岔: '方案4' },
      },
    },
  };
  await rt._dispatchWithAck({
    event: 'mag_variable_update_ended',
    ticket: 99,
    returnPayload: true,
    snapshot: snap,
    args: [initialVars, true],
  });

  assert.equal(acks.length, 1);
  assert.equal(acks[0].ok, true);
  assert.equal(acks[0].mutated, true);
  assert.deepEqual(acks[0].payload.stat_data._行为选项, {
    楼: 2,
    收: '方案1',
    顺: '方案2',
    进: '方案3',
    岔: '方案4',
  });
  assert.equal(acks[0].payload.stat_data.本轮上报.行为选项, undefined);
  assert.equal(acks[0].payload.stat_data._最终确认, 2);
  assert.deepEqual(order, ['last', 'options', 'final']);
});

test('预设/沙盒虚拟 IndexedDB 垫片：支持 open/put/get/openCursor/delete 与重载回水，且不污染 localStorage', async () => {
  const vm = require('vm');
  const persisted = {};
  function bootSandbox(seed) {
    const code = rx.buildVirtualStorageShimCode('preset_fox', seed);
    const win = {
      origin: 'null',
      parent: {
        postMessage(msg) {
          if (!msg || msg.type !== 'veyra-th-localstorage') return;
          if (msg.op === 'set') persisted[msg.key] = msg.value;
          else if (msg.op === 'remove') delete persisted[msg.key];
        },
      },
    };
    win.window = win;
    const ctx = vm.createContext({
      window: win,
      Window: { prototype: {} },
      Promise,
      setTimeout,
      clearTimeout,
      encodeURIComponent,
      decodeURIComponent,
    });
    vm.runInContext(code, ctx);
    return win;
  }

  const w1 = bootSandbox({});
  assert.ok(w1.indexedDB && typeof w1.indexedDB.open === 'function');
  const db1 = await new Promise((resolve, reject) => {
    const req = w1.indexedDB.open('fox_mem_db', 1);
    req.onupgradeneeded = () => { req.result.createObjectStore('kv'); };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  await new Promise((resolve) => {
    const tx = db1.transaction('kv', 'readwrite');
    const os = tx.objectStore('kv');
    os.put('记忆片段A', 'k1');
    os.put('记忆片段B', 'k2');
    tx.oncomplete = resolve;
  });
  // localStorage 不应看到内部 __veyra_idb__: 键
  assert.equal(w1.localStorage.length, 0);

  // 模拟页面重载：从 persisted 回水
  const w2 = bootSandbox({ ...persisted, normal_ls: 'hello' });
  assert.equal(w2.localStorage.length, 1);
  assert.equal(w2.localStorage.getItem('normal_ls'), 'hello');
  const db2 = await new Promise((resolve) => {
    const req = w2.indexedDB.open('fox_mem_db', 1);
    req.onsuccess = () => resolve(req.result);
  });
  const scanned = {};
  await new Promise((resolve) => {
    const os = db2.transaction('kv', 'readonly').objectStore('kv');
    const cReq = os.openCursor();
    cReq.onsuccess = () => {
      const cur = cReq.result;
      if (!cur) { resolve(); return; }
      scanned[cur.key] = cur.value;
      cur.continue();
    };
  });
  assert.deepEqual(scanned, { k1: '记忆片段A', k2: '记忆片段B' });
});
