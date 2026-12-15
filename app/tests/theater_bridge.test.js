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
