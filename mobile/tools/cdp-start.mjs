// 验「开始」面板上的思考模式开关：点开面板 → 找到 #stThinkQuick → 读它的状态。
//
//   node tools/cdp-start.mjs "http://127.0.0.1:8765/?t=<token>"
import { spawn } from 'node:child_process';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PROFILE = 'D:\\Veyra\\.testtmp\\cdp-start-profile';
const PORT = 9336;
const url = process.argv[2];
if (!url) {
  console.error('用法：node tools/cdp-start.mjs <url>');
  process.exit(1);
}

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--no-sandbox',
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${PROFILE}`, 'about:blank',
], { stdio: 'ignore' });

const fail = (msg) => {
  console.error('FAIL ' + msg);
  try { chrome.kill(); } catch {}
  process.exit(1);
};

let version = null;
for (let i = 0; i < 80 && !version; i++) {
  try { version = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); }
  catch { await sleep(250); }
}
if (!version) fail('DevTools 没起来');

const tab = await (await fetch(
  `http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(url)}`,
  { method: 'PUT' },
)).json();

const ws = new WebSocket(tab.webSocketDebuggerUrl);
const pending = new Map();
let seq = 0;
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});
const errors = [];
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result);
    return;
  }
  if (msg.method === 'Runtime.exceptionThrown') {
    errors.push(msg.params.exceptionDetails?.exception?.description || msg.params.exceptionDetails?.text);
  }
};
await send('Runtime.enable');
await sleep(4000);

const evalJs = async (expression, awaitPromise = false) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true, userGesture: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};

await evalJs(`(() => { const b = document.querySelector('[data-panel="start"]'); if (b) b.click(); return true; })()`);
await sleep(1500);

const state = await evalJs(`(() => {
  const box = document.getElementById('stThinkQuick');
  const label = box ? (box.closest('label') || {}).textContent : '';
  return {
    found: !!box,
    checked: box ? box.checked : null,
    label: (label || '').trim(),
    thinkingSelect: (document.getElementById('stThink') || {}).value || '',
    panelText: (document.getElementById('panel') || document.body).textContent.slice(0, 0),
  };
})()`);
console.log('state:', JSON.stringify(state));
if (!state.found) fail('开始面板里没有 #stThinkQuick');
if (!state.label.includes('思考模式')) fail('开关文字不对：' + state.label);
if (String(state.thinkingSelect) !== (state.checked ? 'enabled' : 'disabled')) {
  fail(`开关状态和底层 select 不一致：${state.checked} vs ${state.thinkingSelect}`);
}
if (errors.length) fail('页面抛异常：' + errors.slice(0, 3).join(' | '));
console.log('OK 开始面板的思考模式开关渲染正常，状态=' + (state.checked ? '开' : '关'));
try { chrome.kill(); } catch {}
process.exit(0);
