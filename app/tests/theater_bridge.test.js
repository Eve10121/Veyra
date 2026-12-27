'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const renderer = require('../web/static/theater/regex-renderer.js');
const runner = require('../web/static/theater/tavern-script-runner.js');

// Run the actual inline helper in a separate JS realm. Simulate only the DOM and postMessage boundaries.
const frames = [];
let receive, onWindowResize, buttons, saved;
const host = { appendChild(frame) { frames.push(frame); } };
global.window = {
  addEventListener(type, fn) {
    if (type === 'message') receive = fn;
    else if (type === 'resize') onWindowResize = fn;
    else assert.fail(`unexpected window listener: ${type}`);
  },
};
global.document = {
  createElement() {
    return { dataset: {}, style: {}, attrs: {}, classList: { contains: x => x === 'th-script-runner' },
      setAttribute(k,v) { this.attrs[k] = v; }, remove() { frames.splice(frames.indexOf(this), 1); this.isConnected = false; } };
  },
  querySelector(s) { return frames.find(f => s === `iframe[data-frame-id="${f.dataset.frameId}"]`); },
  querySelectorAll(s) { return s.includes('th-script-runner') ? frames : []; },
};
renderer.installIframeResizeListener({
  onScriptButtonsChanged(list) { buttons = list; },
  async onVarsUpdate(data) { await new Promise(resolve => setTimeout(resolve, 5)); saved = data.vars; },
});
const manager = runner.createRunnerManager({ getContainer: () => host, parseScripts: c => c });
const script = { id: 'id', name: 'one', content: 'void 0;', button: { enabled: true, buttons: [{ name: 'seed' }] } };
function mount() {
  manager.mountForSession({ id: 'card', scripts: [script] }, { id: 'session' }, {}, true);
  return boot(frames[0]);
}
function boot(frame) {
  assert.equal(frame.attrs.sandbox, 'allow-scripts');
  const parent = { postMessage(data) { receive({ data: structuredClone(data), source: frame.contentWindow }); } };
  const child = { parent, addEventListener(type, fn) { if (type === 'message') this.receive = fn; },
    postMessage(data) { this.receive({ source: parent, data: structuredClone(data) }); } };
  frame.contentWindow = child;
  const code = frame.srcdoc.match(/<script data-veyra-tavern-helper>([\s\S]*?)<\/script>/)[1];
  vm.runInNewContext(code, { window: child, console, setTimeout, clearTimeout });
  return { frame, child, id: frame.dataset.frameId };
}
test('声明式、动态按钮、可见性、定向点击、卸载与旧帧消息', () => {
  const { child, id } = mount();
  assert.equal(buttons[0].name, 'seed');
  let calls = 0;
  child.eventOn(child.getButtonEvent('A'), () => ++calls);
  child.appendInexistentScriptButtons([{ name: 'A' }, { name: 'A' }, { name: 'B', visible: false }]);
  assert.deepEqual(buttons.map(b => b.name), ['seed','A','B']);
  buttons[1].visible = false;
  assert.equal(renderer.clickScriptButton(id, 'A'), true);
  assert.equal(calls, 1);
  assert.equal(renderer.clickScriptButton(id, 'B'), false);
  child.replaceScriptButtons([{ name: 'C' }]);
  assert.equal(renderer.clickScriptButton(id, 'A'), false);
  assert.equal(child.getScriptButtons()[0].name, 'C');
  manager.destroyAll();
  child.replaceScriptButtons([{ name: 'late' }]);
  assert.deepEqual(buttons, []);
});
test('同名按钮只通知所属沙盒，分组回执各自独立', async () => {
  manager.mountForSession({ id:'card', scripts:[script] }, { id:'session' }, {}, true, { globalScripts:[script] });
  const [one,two] = frames.map(boot);
  const clicks = [];
  for (const item of [one,two]) item.child.eventOn(item.child.getButtonEvent('seed'), () => clicks.push(item.id));
  renderer.clickScriptButton(two.id, 'seed');
  assert.deepEqual(clicks, [two.id]);
  one.child.eventOnce('generation_started', () => { throw Error('expected'); });
  const result = await renderer.broadcastToIframesAndWait('generation_started', []);
  assert.deepEqual([result.sent,result.acked,result.failed],[2,1,1]);
  manager.destroyAll();
});
test('异步 eventOnce 和 MVU 消息变量保存先于回执，异常可见', async () => {
  const { child } = mount();
  child.eventOnce('generation_started', async n => {
    await Promise.resolve();
    child.replaceVariables({ score: n }, { type: 'message', message_id: 0 });
  });
  const out = await renderer.broadcastToIframesAndWait('generation_started', [42], { messages: [{ content:'hello' }] });
  assert.deepEqual(out, { sent:1, acked:1, failed:0, timedOut:0, cancelled:false });
  assert.equal(saved.score, 42);
  child.eventOn('message_sent', async () => { throw Error('expected'); });
  assert.equal((await renderer.broadcastToIframesAndWait('message_sent', [1])).failed, 1);
  manager.destroyAll();
});
test('生成前回执后组装 SPreset 工具声明', async () => {
  const pe = require('../web/static/theater/preset-engine.js');
  const { child } = mount();
  child.eventOn('generation_started', async () => { await Promise.resolve(); child.replaceVariables({ body:'ok' }); });
  const status = await renderer.broadcastToIframesAndWait('generation_started', []);
  assert.equal(status.acked, 1);
  const preset = { raw:{ extensions:{ SPreset:{ ToolBindings:{ reply:{ enabled:true, form:{ name:'reply', description:'test', parameters:[{name:'body', type:'string'}] } } } } } } };
  const req = pe.applySPresetRequest(preset, { messages:[{ role:'user', content:saved.body }], sampling:{} });
  assert.equal(req.messages[0].content,'ok');
  assert.equal(req.sampling.tools[0].function.name,'reply');
  manager.destroyAll();
});
test('未完成的监听器受超时和取消约束，切换会话中止旧等待', async () => {
  const { child, id } = mount();
  child.eventOn('message_sent', () => new Promise(() => {}));
  const wait = opts => renderer.broadcastToIframesAndWait('message_sent', [], null, opts);
  let ticket;
  const send = child.postMessage.bind(child);
  child.postMessage = msg => { ticket = msg.ticket; send(msg); };
  const timed = wait({ timeoutMs:10 });
  receive({ source:{}, data:{ id, type:'veyra-th-event-ack', ok:true, ticket, event:'message_sent' } });
  assert.equal((await timed).timedOut, 1);
  const controller = new AbortController();
  const abort = wait({signal:controller.signal});
  controller.abort();
  assert((await abort).cancelled);
  const pending = wait();
  const next = mount();
  assert((await pending).cancelled);
  assert.equal(renderer.clickScriptButton(id,'seed'),false);
  assert.equal((await wait()).acked,1);
  assert.equal(next.id === id,false);
  manager.destroyAll();
  assert.equal((await wait()).sent,0);
});
test('script 与 global 作用域变量互不覆盖聊天 MVU 变量，且不同 script_id 隔离', () => {
  const { child } = mount();
  child.replaceVariables({ stat_data: { hp: 100 } }, { type: 'chat' });
  child.replaceVariables({ cache: 'A' }, { type: 'script', script_id: 'scA' });
  child.replaceVariables({ cache: 'B' }, { type: 'script', script_id: 'scB' });
  child.replaceVariables({ theme: 'dark' }, { type: 'global' });
  const plain = v => JSON.parse(JSON.stringify(v));
  assert.deepEqual(plain(child.getVariables({ type: 'chat' })), { stat_data: { hp: 100 } });
  assert.deepEqual(plain(child.getVariables({ type: 'script', script_id: 'scA' })), { cache: 'A' });
  assert.deepEqual(plain(child.getVariables({ type: 'script', script_id: 'scB' })), { cache: 'B' });
  assert.deepEqual(plain(child.getVariables({ type: 'global' })), { theme: 'dark' });
  manager.destroyAll();
});
test('STCompat 同会话原地同步保留 ctx.chat 引用与柏宝书 bbs_leaf，切会话隔离', async () => {
  const shim = require('../web/static/theater/st-compat-shim.js');
  const compat = shim.createCompatInstance();
  const card = { id: 'card_jn', data: { name: '江念' } };
  const sess1 = {
    id: 'sess_1',
    chat_metadata: {},
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白正文' },
      { id: 'm1', role: 'user', content: '你好' },
    ],
  };
  compat.syncFromSession(sess1, card, [card], { user_name: '风早神人' });
  const ctx = compat.getContext();
  const chatRef = ctx.chat;
  const msg0Ref = ctx.chat[0];
  // 模拟发送后紧接 runGeneration 再次同步同一会话，引用不断开
  compat.syncFromSession(sess1, card, [card], { user_name: '风早神人' });
  assert.equal(ctx.chat, chatRef);
  assert.equal(ctx.chat[0], msg0Ref);
  // 模拟柏宝书异步完成首轮开场白摘要并写入 extra.bbs_leaf 与 chatMetadata
  chatRef[0].extra = { ...(chatRef[0].extra || {}), bbs_leaf: { id: 'leaf_0', delta: { time: '08:00' }, swipe: 0 } };
  ctx.chatMetadata.baibai_book = { version: 3, summaries: [{ id: 's1' }] };
  // 模拟流式结束用未带 bbs_leaf 的本地 session 对象合并保存
  const staleSess1 = {
    id: 'sess_1',
    chat_metadata: { variables: { hp: 100 } },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白正文', extra: { swipeVariables: { '0': { hp: 100 } } } },
      { id: 'm1', role: 'user', content: '你好' },
      { id: 'm2', role: 'assistant', content: '回复正文' },
    ],
  };
  compat.mergeIntoSession(staleSess1);
  assert.equal(staleSess1.messages[0].extra.bbs_leaf.id, 'leaf_0');
  assert.deepEqual(staleSess1.messages[0].extra.swipeVariables, { '0': { hp: 100 } });
  assert.deepEqual(staleSess1.chat_metadata.baibai_book, { version: 3, summaries: [{ id: 's1' }] });
  assert.deepEqual(staleSess1.chat_metadata.variables, { hp: 100 });
  // 切到另一会话后清空旧楼层与旧叶子，不串会话
  const sess2 = { id: 'sess_2', chat_metadata: {}, messages: [{ id: 'x0', role: 'assistant', content: '他卡开场' }] };
  compat.syncFromSession(sess2, card, [card], { user_name: '风早神人' });
  assert.equal(ctx.chat.length, 1);
  assert.equal(ctx.chat[0].id, 'x0');
  assert.equal(ctx.chat[0].extra.bbs_leaf, undefined);
});
test('theater-ui 脚本按钮仅更新自身标记节点不清空扩展菜单，且 GENERATION_STARTED 先于拦截器', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const uiSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  assert.equal(uiSrc.includes('persistentExtMenu.innerHTML = \'\''), false);
  assert.equal(uiSrc.includes('[data-th-script-btn="1"]'), true);
  const emitIdx = uiSrc.indexOf('stCompat.emit(stCompat.EVENT_TYPES.GENERATION_STARTED');
  const interceptIdx = uiSrc.indexOf('stCompat.runGenerateInterceptors(');
  assert.ok(emitIdx > 0 && interceptIdx > 0 && emitIdx < interceptIdx, 'GENERATION_STARTED 必须先于 generate_interceptor 触发');
  assert.equal(uiSrc.includes('if (stCompat && extLoader && !offlineMode)'), false, '离线模式同样必须执行扩展 generate_interceptor');
  assert.equal(uiSrc.includes('setCachedExtensionEnabled('), true);
  const extSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-extensions.js'), 'utf8');
  assert.equal(extSrc.includes('function setCachedExtensionEnabled('), true);
});
test('STCompat 支持 /sendas 柏宝书提示楼、/hide /unhide 与可见浮窗 toastr', async () => {
  const shim = require('../web/static/theater/st-compat-shim.js');
  const compat = shim.createCompatInstance();
  const card = { id: 'card_jn', data: { name: '江念' } };
  const sess = {
    id: 'sess_toast',
    chat_metadata: {},
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白' },
      { id: 'm1', role: 'user', content: '你好' },
    ],
  };
  let renderedSendAs = null;
  compat.configureHost({
    onSendAsMessage: (msg, idx) => { renderedSendAs = { msg, idx }; },
  });
  compat.syncFromSession(sess, card, [card], { user_name: '风早神人' });
  const ctx = compat.getContext();
  const r1 = await ctx.executeSlashCommandsWithOptions('/sendas name="柏宝书" 【柏宝书】提示{{newline}}请先补摘未摘要楼层');
  assert.equal(r1.ok, true);
  assert.equal(ctx.chat.length, 3);
  assert.equal(sess.messages.length, 3);
  assert.equal(ctx.chat[2].name, '柏宝书');
  assert.equal(ctx.chat[2].mes, '【柏宝书】提示\n请先补摘未摘要楼层');
  assert.equal(renderedSendAs && renderedSendAs.idx, 2);
  const r2 = await ctx.executeSlashCommandsWithOptions('/hide 0-1');
  assert.equal(r2.ok, true);
  assert.equal(ctx.chat[0].is_system, true);
  assert.equal(ctx.chat[1].is_system, true);
  assert.equal(ctx.chat[0].extra.bbs_hidden, true);
  const r3 = await ctx.executeSlashCommandsWithOptions('/unhide 1');
  assert.equal(r3.ok, true);
  assert.equal(ctx.chat[1].is_system, false);
  assert.equal(ctx.chat[1].extra.bbs_hidden, false);
  // 验证全局 toastr 垫片接口完整且可安全调用
  assert.equal(typeof globalThis.toastr.info, 'function');
  assert.equal(typeof globalThis.toastr.warning, 'function');
  assert.equal(typeof globalThis.toastr.error, 'function');
  assert.equal(typeof globalThis.toastr.clear, 'function');
});
test('流式生成期间柏宝书定时 ctx.saveChat 落盘 bbs_leaf 时，绝不抹掉正在流式的助手消息', async () => {
  const shim = require('../web/static/theater/st-compat-shim.js');
  const compat = shim.createCompatInstance();
  const card = { id: 'card_jn', data: { name: '江念' } };
  const sess = {
    id: 'sess_midstream',
    chat_metadata: {},
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白正文' },
      { id: 'm1', role: 'user', content: '你好，江念。' },
    ],
  };
  let savedSnapshots = [];
  compat.configureHost({
    saveSessionFn: async (s) => {
      savedSnapshots.push(JSON.parse(JSON.stringify(s)));
      return JSON.parse(JSON.stringify(s));
    },
  });
  compat.syncFromSession(sess, card, [card], { user_name: '风早神人' });
  const ctx = compat.getContext();
  // 主回复开始流式，往 session.messages 推入 _streaming 占位消息
  const targetMsg = { id: 'm2', role: 'assistant', content: '半截回复', swipes: ['半截回复'], swipe_id: 0, _streaming: true };
  sess.messages.push(targetMsg);
  // 1500ms 后柏宝书 scheduleLeafFlush 触发 ctx.saveChat()
  ctx.chat[0].extra = { ...(ctx.chat[0].extra || {}), bbs_leaf: { id: 'leaf_0', delta: { time: '08:30' }, swipe: 0 } };
  await ctx.saveChat();
  // 正在流式的 targetMsg 必须仍留在 sess.messages 里，且引用不断开
  assert.equal(sess.messages.indexOf(targetMsg), 2, '流式期间 ctx.saveChat 不能删掉正在流式的 targetMsg');
  assert.equal(sess.messages[0].extra.bbs_leaf.id, 'leaf_0');
  // 写入磁盘的快照包含 bbs_leaf 且不提前落盘未完成的 _streaming 占位
  assert.equal(savedSnapshots.length, 1);
  assert.equal(savedSnapshots[0].messages.length, 2);
  assert.equal(savedSnapshots[0].messages[0].extra.bbs_leaf.id, 'leaf_0');
  // 流式完成后合并扩展数据，3 条消息与 bbs_leaf 全部完整保留
  targetMsg.content = '完整首轮回复';
  delete targetMsg._streaming;
  compat.mergeIntoSession(sess);
  assert.equal(sess.messages.length, 3);
  assert.equal(sess.messages[0].extra.bbs_leaf.id, 'leaf_0');
  assert.equal(sess.messages[2].content, '完整首轮回复');
});

test('Mvu.replaceMvuData 同步更新 swipeVariables 并触发 onMvuReplaced，同源 iframe 快照立即可读', async () => {
  const shim = require('../web/static/theater/st-compat-shim.js');
  const rxMod = require('../web/static/theater/regex-renderer.js');
  const compat = shim.createCompatInstance();
  const card = { id: 'card_bbh', data: { name: '白百合' } };
  const sess = {
    id: 'sess_bbh_settle',
    chat_metadata: { variables: { stat_data: { 亲密关系: { revision: 0, xp: 0 } } } },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白', swipes: ['开场白'], swipe_id: 0, variables: { stat_data: { 亲密关系: { revision: 0, xp: 0 } } } },
      { id: 'm1', role: 'user', content: '牵手', swipes: ['牵手'], swipe_id: 0, variables: { stat_data: { 亲密关系: { revision: 0, xp: 0 } } } },
      {
        id: 'm2',
        role: 'assistant',
        content: '第一轮回复',
        swipes: ['第一轮回复'],
        swipe_id: 0,
        variables: { stat_data: { 亲密关系: { revision: 0, xp: 0 } } },
        extra: {
          variables: { stat_data: { 亲密关系: { revision: 0, xp: 0 } } },
          swipeVariables: { '0': { stat_data: { 亲密关系: { revision: 0, xp: 0 } } } },
        },
      },
    ],
  };

  // 模拟一个同源脚本 iframe，初始快照为未结算 revision=0
  const syncedSnaps = [];
  const postedMsgs = [];
  const fakeDoc = {
    querySelectorAll(sel) {
      if (!sel.includes('th-script-runner')) return [];
      return [{
        dataset: { frameId: 'f_script' },
        contentWindow: {
          TavernHelper: {
            _syncSnapshot(s) { syncedSnaps.push(s); },
          },
          postMessage(m) { postedMsgs.push(m); },
        },
      }];
    },
  };
  const prevDoc = globalThis.document;
  globalThis.document = fakeDoc;
  try {
    let replacedCalled = 0;
    compat.configureHost({
      saveSessionFn: async (s) => JSON.parse(JSON.stringify(s)),
      onMvuReplaced: (updatedSess) => {
        replacedCalled += 1;
        rxMod.broadcastToIframes('variable_updated', updatedSess.chat_metadata.variables || {}, {
          messages: updatedSess.messages.map((m, i) => ({
            message_id: i,
            swipe_id: m.swipe_id || 0,
            swipes_data: [m.variables],
          })),
        });
      },
    });
    compat.syncFromSession(sess, card, [card], { user_name: '玩家' });

    const settled = { stat_data: { 亲密关系: { revision: 1, xp: 160, lastRound: { turnId: 't1' } } } };
    const ok = await compat.Mvu.replaceMvuData(settled, { type: 'message', message_id: 2 });
    assert.equal(ok, true);
    assert.equal(replacedCalled, 1);

    // 持久化与 swipeVariables 均已更新为 revision=1
    assert.equal(sess.messages[2].variables.stat_data['亲密关系'].revision, 1);
    assert.equal(sess.messages[2].extra.variables.stat_data['亲密关系'].revision, 1);
    assert.equal(sess.messages[2].extra.swipeVariables['0'].stat_data['亲密关系'].revision, 1);
    assert.equal(sess.chat_metadata.variables.stat_data['亲密关系'].revision, 1);

    // 同源脚本 iframe 在 await replaceMvuData 返回前即已同步收到 revision=1 快照
    assert.equal(syncedSnaps.length, 1);
    assert.equal(syncedSnaps[0].messages[2].swipes_data[0].stat_data['亲密关系'].revision, 1);
    assert.equal(postedMsgs.length, 1);
    assert.equal(postedMsgs[0].event, 'variable_updated');
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test('MVU 远程引导脚本识别与原生沙盒接管（零远程依赖、按钮生效与 mvu_settings 隔离）', async () => {
  const fs = require('node:fs');
  const path = require('node:path');

  // 1. 识别所有常见 MagVarUpdate 远程引导写法，拒绝误伤普通脚本
  assert.equal(runner.isNativelyHandledMvuScript({
    name: 'MVU基础脚本',
    content: "import 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate/artifact/bundle.js'",
  }), true);
  assert.equal(runner.isNativelyHandledMvuScript({
    name: 'MVUbeta',
    content: "// 注释\nimport 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate@beta/artifact/bundle.js';",
  }), true);
  assert.equal(runner.isNativelyHandledMvuScript({
    name: '自定义脚本',
    content: "import 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate/artifact/bundle.js';\nconsole.log('custom');",
  }), false);
  assert.equal(runner.isNativelyHandledMvuScript({
    name: '普通脚本',
    content: "console.log('MagVarUpdate');",
  }), false);

  // 2. buildRunnerSrcdoc 替换远程 import 为内联原生引导，保留声明式按钮并维持严格 sandbox
  const mvuScript = {
    id: 'mvu_boot',
    name: 'MVU基础脚本',
    enabled: true,
    content: "import 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate/artifact/bundle.js'",
    button: {
      enabled: true,
      buttons: [
        { name: '重新处理变量', visible: true },
        { name: '重试额外模型解析', visible: true },
        { name: '重新读取初始变量', visible: false },
      ],
    },
  };
  const rpcCalls = [];
  const prevHandlers = renderer.installIframeResizeListener({
    onScriptButtonsChanged(list) { buttons = list; },
    async onVarsUpdate(data) { saved = data.vars; },
    async onRpc(action, payload) {
      rpcCalls.push({ action, payload });
      if (action === 'mvuReprocessVariables') {
        return { ok: true, applied: true, message: '已重新处理第 2 楼变量' };
      }
      if (action === 'mvuRetryExtraModel') {
        return { ok: true, applied: true, message: '额外模型解析完成' };
      }
      return { ok: true };
    },
  });
  void prevHandlers;

  const initSnap = {
    extensionSettings: {
      mvu_settings: { 更新方式: '随AI输出', 额外模型解析配置: { 模型来源: '与插头相同', 请求次数: 3 } },
    },
    chatVariables: { stat_data: { hp: 100 } },
  };
  manager.mountForSession({ id: 'card_mvu', scripts: [mvuScript] }, { id: 'sess_mvu' }, initSnap, true);
  assert.equal(frames.length, 1);
  assert.equal(frames[0].attrs.sandbox, 'allow-scripts');
  assert.equal(frames[0].srcdoc.includes('testingcf.jsdelivr.net'), false, 'srcdoc 不得再包含远程 MagVarUpdate CDN import');
  assert.equal(frames[0].srcdoc.includes('data-veyra-mvu-native'), true);

  // 在隔离 vm realm 中执行真实桥接脚本 + 原生 MVU 引导脚本
  const frame = frames[0];
  const parent = { postMessage(data) { receive({ data: structuredClone(data), source: frame.contentWindow }); } };
  const slashLogs = [];
  const child = {
    parent,
    addEventListener(type, fn) { if (type === 'message') this.receive = fn; },
    postMessage(data) { this.receive({ source: parent, data: structuredClone(data) }); },
  };
  frame.contentWindow = child;
  const helperCode = frame.srcdoc.match(/<script data-veyra-tavern-helper>([\s\S]*?)<\/script>/)[1];
  const nativeCode = frame.srcdoc.match(/<script data-veyra-mvu-native>([\s\S]*?)<\/script>/)[1];
  const ctx = vm.createContext({ window: child, console, setTimeout, clearTimeout, setInterval, clearInterval });
  vm.runInContext(helperCode, ctx);
  const origSlash = child.TavernHelper.triggerSlash;
  child.TavernHelper.triggerSlash = (cmd) => { slashLogs.push(String(cmd)); return origSlash(cmd); };
  vm.runInContext(nativeCode, ctx);

  // window.Mvu 立即就绪且 waitGlobalInitialized 秒过
  assert.equal(child.Mvu.shouldEnable, true);
  assert.equal(child.Mvu.events.VARIABLE_UPDATE_ENDED, 'mag_variable_update_ended');
  const resolved = await child.waitGlobalInitialized('Mvu');
  assert.equal(resolved, child.Mvu);

  // extensionSettings / getVariables({ type: 'extension', extension_id: 'mvu_settings' }) 可读取且与 chat 变量隔离
  const mvuCfg = child.getVariables({ type: 'extension', extension_id: 'mvu_settings' });
  assert.equal(mvuCfg['更新方式'], '随AI输出');
  assert.equal(child.SillyTavern.extensionSettings.mvu_settings['更新方式'], '随AI输出');
  child.replaceVariables({ 更新方式: '随AI输出', note: 'ext' }, { type: 'extension', extension_id: 'mvu_settings' });
  assert.equal(child.getVariables({ type: 'chat' }).stat_data.hp, 100);
  assert.equal(child.getVariables({ type: 'extension', extension_id: 'mvu_settings' }).note, 'ext');

  // 点击「重新处理变量」触发 RPC 并通知结果
  assert.equal(renderer.clickScriptButton(frame.dataset.frameId, '重新处理变量'), true);
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(rpcCalls.some((c) => c.action === 'mvuReprocessVariables'), true);
  assert.equal(slashLogs.some((l) => l.includes('已重新处理第 2 楼变量')), true);

  // 「随AI输出」模式下点击「重试额外模型解析」应给出明确提示且不发额外模型 RPC
  rpcCalls.length = 0;
  slashLogs.length = 0;
  assert.equal(renderer.clickScriptButton(frame.dataset.frameId, '重试额外模型解析'), true);
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(rpcCalls.length, 0);
  assert.equal(slashLogs.some((l) => l.includes('随AI输出') && l.includes('[config_override]')), true);

  // 切换为「额外模型解析」后，点击「重试额外模型解析」会触发 mvuRetryExtraModel RPC
  child.TavernHelper._syncSnapshot({
    extensionSettings: { mvu_settings: { 更新方式: '额外模型解析' } },
  });
  assert.equal(renderer.clickScriptButton(frame.dataset.frameId, '重试额外模型解析'), true);
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(rpcCalls.some((c) => c.action === 'mvuRetryExtraModel'), true);
  assert.equal(child.Mvu.isDuringExtraAnalysis(), false);

  // 3. theater-ui.js 契约校验
  const uiSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  assert.equal(uiSrc.includes('function resolveMvuEffectiveSettings('), true);
  assert.equal(uiSrc.includes('function sanitizeExtensionSettingsEntry('), true);
  assert.equal(uiSrc.includes("'[config_override]'"), true);
  assert.equal(uiSrc.includes("action === 'mvuReprocessVariables'"), true);
  assert.equal(uiSrc.includes("action === 'mvuRetryExtraModel'"), true);
  assert.equal(uiSrc.includes("action === 'mvuReloadInitVar'"), true);
  assert.equal(uiSrc.includes("broadcastToIframes('worldbook_updated', null, snap)"), true);

  manager.destroyAll();
});

test('消息级变量同步到 chat_metadata.variables 时保留 玩法开关 / 开局设定，且不残留旧楼层 stat_data', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const shim = require('../web/static/theater/st-compat-shim.js');
  const v = shim.variables;

  const existing = {
    stat_data: { hp: 80 },
    display_data: { hp: '80' },
    delta_data: { hp: -20 },
    schema: { type: 'object' },
    initialized_lorebooks: { main: true },
    玩法开关: { 免打扰邀约: true, 不写档案: true, 不出选项: true, 不出弹幕: true },
    开局设定: { 名字: '夏沫' },
  };
  const nextMsg = {
    stat_data: { hp: 100 },
    _重来: { 次: 1 },
  };
  const merged = v.syncMessageVarsIntoChat(existing, nextMsg);
  assert.deepEqual(merged.stat_data, { hp: 100 });
  assert.deepEqual(merged._重来, { 次: 1 });
  assert.deepEqual(merged.玩法开关, { 免打扰邀约: true, 不写档案: true, 不出选项: true, 不出弹幕: true });
  assert.deepEqual(merged.开局设定, { 名字: '夏沫' });
  // 楼层专属键在新快照缺失时不从旧 chat 残留
  assert.equal(merged.display_data, undefined);
  assert.equal(merged.delta_data, undefined);
  assert.equal(merged.schema, undefined);
  assert.equal(merged.initialized_lorebooks, undefined);

  // 回滚到空楼层快照时同样保留聊天级开局开关，但清空楼层 stat_data
  const rolled = v.syncMessageVarsIntoChat(existing, {});
  assert.equal(rolled.stat_data, undefined);
  assert.deepEqual(rolled.玩法开关, { 免打扰邀约: true, 不写档案: true, 不出选项: true, 不出弹幕: true });

  // writeMessageVariables（及 Mvu.replaceMvuData）同步第 0 楼 / 最后一楼时保留聊天级开关
  const sess = {
    id: 'sess_keep',
    chat_metadata: { variables: JSON.parse(JSON.stringify(existing)) },
    messages: [{ id: 'm0', role: 'assistant', content: '开场白', swipe_id: 0, swipes: ['开场白'], variables: {} }],
  };
  v.writeMessageVariables(sess.messages[0], { stat_data: { hp: 99 } }, sess, 0);
  assert.equal(sess.chat_metadata.variables.stat_data.hp, 99);
  assert.equal(sess.chat_metadata.variables.玩法开关.免打扰邀约, true);
  assert.equal(sess.chat_metadata.variables.玩法开关.不出选项, true);
  assert.equal(sess.chat_metadata.variables.开局设定.名字, '夏沫');

  // theater-ui.js 契约检查：消息同步与分支不再整包覆盖 chat_metadata.variables
  const uiSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  assert.equal(uiSrc.includes('function assignChatVarsFromMessage('), true);
  assert.equal(uiSrc.includes('function mergeMsgVarsIntoChat('), true);
  assert.ok(uiSrc.includes('recordSwipeVariables(target, result.variables, draft, idx)'));
  assert.ok(uiSrc.includes('session.chat_metadata = draft.chat_metadata'));
  assert.ok(uiSrc.includes('assignChatVarsFromMessage(targetSession, nextVars)'));
  assert.equal(uiSrc.includes('assignChatVarsFromMessage(session, rolled)'), true);
  assert.equal(uiSrc.includes('assignChatVarsFromMessage(session, result.variables || {})'), true);
});

test('长开局页与多段状态栏 iframe 高度上限足够大且测量补偿 pageYOffset，防止手机窄屏截断', () => {
  assert.ok(renderer.MAX_IFRAME_HEIGHT >= 8000, `MAX_IFRAME_HEIGHT=${renderer.MAX_IFRAME_HEIGHT} 过小`);
  const srcdoc = renderer.buildSandboxedSrcdoc('<div>hi</div>', { frameId: 'f_h' });
  assert.equal(srcdoc.includes('window.pageYOffset||0'), true);
});

test('createHttpTransport().complete() 复用 stream() 收集完整文本并在错误/中止时 reject', async () => {
  const storeMod = require('../web/static/theater/theater-store.js');
  const tr = storeMod.createHttpTransport();
  let capturedArgs = null;
  tr.stream = async (args) => {
    capturedArgs = args;
    args.onDelta('你', '你');
    args.onDelta('好', '你好');
    args.onDone('你好世界', false, '');
    return 'rid_ok';
  };
  const out = await tr.complete({
    messages: [{ role: 'user', content: 'hi' }],
    sampling: { model: 'm-extra', temperature: 0.2 },
  });
  assert.equal(out, '你好世界');
  assert.equal(capturedArgs.sampling.model, 'm-extra');

  tr.stream = async (args) => {
    args.onDone('部分文本', true, '');
    return 'rid_abort';
  };
  await assert.rejects(() => tr.complete({ messages: [{ role: 'user', content: 'hi' }], sampling: {} }), /取消/);

  tr.stream = async (args) => {
    args.onError(new Error('upstream 502'));
    return 'rid_err';
  };
  await assert.rejects(() => tr.complete({ messages: [{ role: 'user', content: 'hi' }], sampling: {} }), /502/);
});

test('mvuRetryExtraModel 透传 sampling.model 并按请求次数重试直至拿到有效更新块', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const uiSrc = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  const start = uiSrc.indexOf("if (action === 'mvuRetryExtraModel') {");
  const end = uiSrc.indexOf("if (action === 'mvuReloadInitVar') {");
  assert.ok(start > 0 && end > start, '未找到 mvuRetryExtraModel 分支');
  const block = uiSrc.slice(start, end);

  const calls = [];
  const toasts = [];
  let settledCount = 0;
  const session = {
    id: 'sess_retry',
    chat_metadata: { variables: { stat_data: { hp: 10 } } },
    messages: [
      { id: 'm0', role: 'assistant', content: '开场白', swipes: ['开场白'], swipe_id: 0, variables: { stat_data: { hp: 10 } } },
      { id: 'm1', role: 'user', content: '继续' },
      { id: 'm2', role: 'assistant', content: '主角喝了一口药水。', swipes: ['主角喝了一口药水。'], swipe_id: 0 },
    ],
  };
  const fn = vm.runInNewContext(
    `(async function(action, session, state, card, statusEl, varUtils, transport, resolveMvuEffectiveSettings, activeMessageContent, getFloorVariablesBefore, worldbookSnapshotFor, recordSwipeVariables, assignChatVarsFromMessage, settleMvuFloorAndBroadcast, showStageToast) { ${block} })`,
    { Number, Math, String, Array, JSON, RegExp, Boolean, p:{},
      normalizedMvuText: text => text,
      mvuBaseBefore: s => s.messages[0].variables,
      mvuMode: () => 'smart', mvuRuleEntries: () => [],
      renderMvuRuleChunks: async () => ['HP 规则'],
      settleFloor: async (idx, source) => {
        assert.equal(source, 'extra-model');
        const vars = require('../web/static/theater/st-compat-shim').variables;
        const result = vars.applyUpdateVariableBlock(session.messages[0].variables, session.messages[idx].content);
        vars.writeMessageVariables(session.messages[idx], result.variables, session, idx);
        return result;
      }
    }
  );
  const res = await fn(
    'mvuRetryExtraModel',
    session,
    { activeSession: session, streaming: false, config: { max_tokens: 1024 } },
    { id: 'c1' },
    { textContent: '' },
    require('../web/static/theater/st-compat-shim').variables,
    () => ({
      async complete(req) {
        calls.push(req);
        if (calls.length === 1) throw new Error('temp timeout');
        if (calls.length === 2) return '没有更新块';
        if (calls.length === 3) return '<UpdateVariable><JSONPatch>[{"op":"replace","path":"/hp","value":30},{"op":"replace","path":"/missing","value":1}]</JSONPatch></UpdateVariable>';
        return '<UpdateVariable><JSONPatch>[{"op":"replace","path":"/hp","value":90}]</JSONPatch></UpdateVariable>';
      },
    }),
    () => ({ 更新方式: '额外模型解析', 额外模型解析配置: { 模型名称: '  extra-flash  ', 请求次数: 4 } }),
    (m) => m.content,
    () => ({ stat_data: { hp: 10 } }),
    () => ({ primaryName: 'wb', booksByName: { wb: [{ name: '规则[mvu_update]', enabled: true, content: 'HP 规则' }] } }),
    (msg, vars) => { msg.variables = vars; },
    (s, vars) => { s.chat_metadata.variables = vars; },
    async () => { settledCount += 1; },
    (msg, tone) => { toasts.push({ msg, tone }); }
  );
  assert.equal(calls.length, 4);
  assert.equal(calls[0].sampling.model, 'extra-flash');
  assert.equal(calls[2].sampling.model, 'extra-flash');
  assert.match(calls[2].messages[1].content, /HP 规则/);
  assert.equal(session.chat_metadata.variables.stat_data.hp, 90);
  assert.equal(res.ok, true);
  assert.equal(res.notified, true);
  assert.equal(res.attempts, 4);
  assert.equal(settledCount, 1);
  assert.equal(session.messages[2].variables.stat_data.hp, 90);
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0].tone, 'success');
});

test('MVU RPC 返回 notified: true 时沙箱不再重复触发 toastr / echo', async () => {
  const mvuScript = {
    id: 'mvu_boot_dedupe',
    name: 'MVU基础脚本',
    enabled: true,
    content: "import 'https://testingcf.jsdelivr.net/gh/MagicalAstrogy/MagVarUpdate/artifact/bundle.js'",
    button: {
      enabled: true,
      buttons: [
        { name: '重新处理变量', visible: true },
        { name: '重试额外模型解析', visible: true },
        { name: '重新读取初始变量', visible: true },
      ],
    },
  };
  renderer.installIframeResizeListener({
    onScriptButtonsChanged(list) { buttons = list; },
    async onRpc(action) {
      return { ok: true, notified: true, message: `父页已提示:${action}` };
    },
  });
  manager.mountForSession(
    { id: 'card_dedupe', scripts: [mvuScript] },
    { id: 'sess_dedupe' },
    { extensionSettings: { mvu_settings: { 更新方式: '额外模型解析' } } },
    true
  );
  const frame = frames[0];
  const parent = { postMessage(data) { receive({ data: structuredClone(data), source: frame.contentWindow }); } };
  const slashLogs = [];
  const child = {
    parent,
    addEventListener(type, fn) { if (type === 'message') this.receive = fn; },
    postMessage(data) { this.receive({ source: parent, data: structuredClone(data) }); },
  };
  frame.contentWindow = child;
  const helperCode = frame.srcdoc.match(/<script data-veyra-tavern-helper>([\s\S]*?)<\/script>/)[1];
  const nativeCode = frame.srcdoc.match(/<script data-veyra-mvu-native>([\s\S]*?)<\/script>/)[1];
  const ctx = vm.createContext({ window: child, console, setTimeout, clearTimeout, setInterval, clearInterval });
  vm.runInContext(helperCode, ctx);
  child.TavernHelper.triggerSlash = (cmd) => { slashLogs.push(String(cmd)); };
  vm.runInContext(nativeCode, ctx);

  for (const name of ['重新处理变量', '重试额外模型解析', '重新读取初始变量']) {
    assert.equal(renderer.clickScriptButton(frame.dataset.frameId, name), true);
  }
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(slashLogs, []);
  manager.destroyAll();
});

test('全视口 fixed 舞台卡（如魔典）在手机端与非同源沙盒下不会被 120px 初始高度或窄气泡截断', () => {
  const fs = require('node:fs');
  const path = require('node:path');

  const srcdoc = renderer.buildSandboxedSrcdoc('<main id="stage" style="position:fixed;inset:0"><div>hi</div></main>', {
    frameId: 'thf_fixed_stage',
  });
  assert.equal(srcdoc.includes('fixedStage'), true);
  assert.equal(srcdoc.includes('watchKids()'), true);
  assert.equal(srcdoc.includes('overflow-x:auto;overflow-y:hidden'), true);
  assert.equal(srcdoc.includes('window.addEventListener("resize",bump)'), true);
  assert.equal(srcdoc.includes('document.fonts.ready'), true);

  // 渲染输出不应再带宿主全屏按钮（MVU 状态栏每楼一个太占地方）
  const html = renderer.renderMessageWithRegex('placeholder', {
    scripts: [{ id: 'rx_fs', scriptName: 'fs', findRegex: '/[\\s\\S]*/', replaceString: '<style>.s{}</style><div class="s">ok</div>', placement: [2], markdownOnly: true }],
    renderMarkdown: (s) => s,
  });
  assert.equal(html.includes('data-th-frame-fs="1"'), false);
  assert.equal(html.includes('th-frame-bar'), false);
  assert.equal(html.includes('th-frame-fs-btn'), false);

  const frame = {
    dataset: { frameId: 'thf_fixed_stage' },
    style: { height: '120px' },
    contentWindow: {},
    classList: { contains: () => false },
  };
  const prevQuery = global.document.querySelector;
  const prevW = global.window.innerWidth;
  const prevH = global.window.innerHeight;
  global.document.querySelector = (sel) => (sel.includes('thf_fixed_stage') ? frame : prevQuery(sel));

  try {
    // 手机标准屏（390x844）：初始 120px 必须撑开到 700px
    global.window.innerWidth = 390;
    global.window.innerHeight = 844;
    receive({
      source: frame.contentWindow,
      data: { type: renderer.RESIZE_MSG_TYPE, id: 'thf_fixed_stage', height: 120, fixedStage: true },
    });
    assert.equal(frame.style.height, '700px');
    assert.equal(frame.dataset.fixedStage, '1');

    // 较矮手机屏（375x667）：初始 120px 时留出顶栏与输入区，按 vh - 140 = 527px 适配
    frame.style.height = '120px';
    global.window.innerWidth = 375;
    global.window.innerHeight = 667;
    receive({
      source: frame.contentWindow,
      data: { type: renderer.RESIZE_MSG_TYPE, id: 'thf_fixed_stage', height: 1, fixedStage: true },
    });
    assert.equal(frame.style.height, '527px');

    // 若卡片自身（如 iframeGuard）已把高度设到 800px，不与之抢夺控制权
    frame.style.height = '800px';
    receive({
      source: frame.contentWindow,
      data: { type: renderer.RESIZE_MSG_TYPE, id: 'thf_fixed_stage', height: 1, fixedStage: true },
    });
    assert.equal(frame.style.height, '800px');
  } finally {
    global.document.querySelector = prevQuery;
    global.window.innerWidth = prevW;
    global.window.innerHeight = prevH;
  }

  // 桌面端与手机离线端样式同步，且离线壳无重复内联宽度覆盖
  const pcCss = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater.css'), 'utf8');
  const mobCss = fs.readFileSync(path.join(__dirname, '../../mobile/www/theater/theater.css'), 'utf8');
  const pcRx = fs.readFileSync(path.join(__dirname, '../web/static/theater/regex-renderer.js'), 'utf8');
  const mobRx = fs.readFileSync(path.join(__dirname, '../../mobile/www/theater/regex-renderer.js'), 'utf8');
  const mobHtml = fs.readFileSync(path.join(__dirname, '../../mobile/www/theater/index.html'), 'utf8');
  assert.equal(pcCss, mobCss);
  assert.equal(pcRx, mobRx);
  assert.equal(pcCss.includes('.th-row.is-char:has(.th-frame-wrap)'), true);
  assert.equal(pcCss.includes('th-frame-fs-btn'), false);
  assert.equal(pcCss.includes('is-fullscreen'), false);
  assert.equal(pcCss.includes('.th-lazy-bar'), true);
  assert.equal(mobHtml.includes('.th-row { max-width: 96%; }'), false);
  assert.equal(mobHtml.includes('.th-log { padding: 14px 12px; }'), false);
});

test('任意楼层分叉保留完整会话元数据与马甲/作者注，且长对话默认懒渲染并支持增量前置加载', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const pcUi = fs.readFileSync(path.join(__dirname, '../web/static/theater/theater-ui.js'), 'utf8');
  const mobUi = fs.readFileSync(path.join(__dirname, '../../mobile/www/theater/theater-ui.js'), 'utf8');
  assert.equal(pcUi, mobUi);
  // 分叉保留 persona_id、author_note、完整 chat_metadata 与分叉来源标记，并避免标题叠加多个「· 分支」
  assert.equal(pcUi.includes('branchMeta.branched_from'), true);
  assert.equal(pcUi.includes('persona_id: session.persona_id || \'\''), true);
  assert.equal(pcUi.includes('author_note: session.author_note || \'\''), true);
  assert.equal(pcUi.includes('第${idx + 1}楼分支'), true);
  // 长对话懒渲染：默认只渲染最近 LAZY_DEFAULT_VISIBLE 楼，前置增量加载不重载下方已挂载 iframe
  assert.equal(pcUi.includes('const LAZY_DEFAULT_VISIBLE = 24;'), true);
  assert.equal(pcUi.includes('data-act="load-more-floors"'), true);
  assert.equal(pcUi.includes('data-act="load-all-floors"'), true);
  assert.equal(pcUi.includes("logEl.insertAdjacentHTML('afterbegin', prependParts.join(''))"), true);
});
