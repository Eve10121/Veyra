// 验「游戏」面板的 MAA 卡片上有没有任务参数（details.game-config）。
//
//   node tools/cdp-games.mjs "http://127.0.0.1:8765/?t=<token>"
import { spawn } from 'node:child_process';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PROFILE = 'D:\\Veyra\\.testtmp\\cdp-games-profile';
const PORT = 9337;
const url = process.argv[2];
if (!url) {
  console.error('用法：node tools/cdp-games.mjs <url>');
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

await evalJs(`(() => { const b = document.querySelector('[data-panel="games"]'); if (b) b.click(); return true; })()`);
await sleep(2500);

const state = await evalJs(`(() => {
  const card = document.querySelector('.game-card');
  const box = document.querySelector('.game-card .game-config');
  const inputs = box ? Array.from(box.querySelectorAll('input')) : [];
  return {
    hasCard: !!card,
    hasConfig: !!box,
    summary: box ? (box.querySelector('summary') || {}).textContent : '',
    inputs: inputs.length,
    labels: inputs.slice(0, 12).map((el) => (el.closest('label') || {}).textContent || ''),
  };
})()`);
console.log('state:', JSON.stringify(state));
if (!state.hasCard) fail('游戏面板没有卡片');
if (!state.hasConfig) fail('MAA 卡片上没有任务参数区');
if (state.inputs < 5) fail('任务参数输入框太少：' + state.inputs);

// 面板每 2 秒会重绘一次：展开后不能被自动收回去（2026-11-16 用户报的 bug）
await evalJs(`(() => { const s = document.querySelector('.game-card .game-config > summary'); if (s) s.click(); return true; })()`);
await sleep(3500);
const after = await evalJs(`(() => {
  const box = document.querySelector('.game-card .game-config');
  const open = !!(box && box.open);
  const inputs = box ? box.querySelectorAll('input').length : 0;
  return { open, inputs };
})()`);
console.log('展开 3.5 秒后:', JSON.stringify(after));
if (!after.open) fail('参数区被自动收回去了');
if (after.inputs < 5) fail('重绘后输入框丢了');

if (errors.length) fail('页面抛异常：' + errors.slice(0, 3).join(' | '));
console.log('OK 游戏卡片上有 ' + state.inputs + ' 个任务参数输入框，展开后不会被自动收回');
try { chrome.kill(); } catch {}
process.exit(0);
