'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const renderer = require('../web/static/theater/regex-renderer.js');
const runner = require('../web/static/theater/tavern-script-runner.js');

// Run the actual inline helper in a separate JS realm. Simulate only the DOM and postMessage boundaries.
const frames = [];
let receive, buttons, saved;
const host = { appendChild(frame) { frames.push(frame); } };
global.window = { addEventListener(type, fn) { assert.equal(type, 'message'); receive = fn; } };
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
