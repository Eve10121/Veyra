// 用 Chrome DevTools Protocol 在真 Chromium 里验证网页层（跟 Android WebView 同引擎）。
//
//   node tools/cdp-check.mjs "http://127.0.0.1:8765/?t=<token>"
//
// 验三件事：
//   1. 页面能加载、没有 JS 异常、消息行渲染出来、断线横幅没亮
//   2. window.veyraResync 存在（原生壳 onResume 靠它）
//   3. 调一次 resync 真的会重新请求 /api/history、/api/meta、/api/sessions、/api/events
//      （= 从后台回来会重建连接并补齐历史）
import { spawn } from 'node:child_process';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PROFILE = 'D:\\Veyra\\.testtmp\\cdp-profile';
const PORT = 9333;
const url = process.argv[2];
if (!url) {
  console.error('用法：node tools/cdp-check.mjs <url>');
  process.exit(1);
}

const chrome = spawn(CHROME, [
  '--headless=new',
  '--disable-gpu',
  '--no-first-run',
  '--no-default-browser-check',
  '--no-sandbox',
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${PROFILE}`,
  'about:blank',
], { stdio: 'ignore' });

const fail = (msg) => {
  console.error('FAIL ' + msg);
  try { chrome.kill(); } catch {}
  process.exit(1);
};

let version = null;
for (let i = 0; i < 80 && !version; i++) {
  try {
    version = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
  } catch {
    await sleep(250);
  }
}
if (!version) fail('DevTools 没起来');
console.log('chrome:', version.Browser);

const tab = await (await fetch(
  `http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(url)}`,
  { method: 'PUT' },
)).json();
if (!tab.webSocketDebuggerUrl) fail('拿不到 tab 的 ws 地址');

const ws = new WebSocket(tab.webSocketDebuggerUrl);
const pending = new Map();
let seq = 0;
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});

const exceptions = [];
const consoleErrors = [];
const requests = [];

await new Promise((resolve, reject) => {
  ws.onopen = resolve;
  ws.onerror = reject;
});
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
    return;
  }
  if (msg.method === 'Runtime.exceptionThrown') {
    exceptions.push(msg.params.exceptionDetails?.exception?.description
      || msg.params.exceptionDetails?.text || 'unknown');
  }
  if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
    consoleErrors.push((msg.params.args || []).map((a) => a.value ?? a.description).join(' '));
  }
  if (msg.method === 'Network.requestWillBeSent') {
    requests.push(msg.params.request.url);
  }
};

await send('Runtime.enable');
await send('Network.enable');
await send('Page.enable');

await sleep(4000); // 让页面把 UI、历史、SSE 都跑起来

const evalJs = async (expression, awaitPromise = false) => {
  const r = await send('Runtime.evaluate', {
    expression,
    awaitPromise,
    returnByValue: true,
    userGesture: true,
  });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};

const before = await evalJs(`(() => ({
  rows: document.querySelectorAll('.row').length,
  bannerShown: document.getElementById('banner').classList.contains('show'),
  botName: document.getElementById('botName').textContent,
  turns: document.getElementById('turns').textContent,
  hasResync: typeof window.veyraResync,
  script: (document.querySelector('script[src*="app.js"]') || {}).src || '',
}))()`);
console.log('before:', JSON.stringify(before, null, 0));

if (before.hasResync !== 'function') fail('window.veyraResync 没挂上');
if (before.rows < 1) fail('消息行没渲染出来');
if (before.bannerShown) fail('断线横幅亮着');

// 模拟「从后台回来」：原生壳 onResume 就是这么调的
const mark = requests.length;
const resumed = await evalJs(
  `(async () => { await window.veyraResync(); return 'ok'; })()`,
  true,
);
console.log('resync:', resumed);
await sleep(1200);

const after = requests.slice(mark);
const need = ['/api/history', '/api/meta', '/api/sessions', '/api/events'];
const missing = need.filter((p) => !after.some((u) => u.includes(p)));
console.log('resync 之后请求了:', after.map((u) => u.replace(/^https?:\/\/[^/]+/, '')).join(', '));
if (missing.length) fail('resync 没重新请求：' + missing.join(', '));

const state = await evalJs(`(() => ({
  rows: document.querySelectorAll('.row').length,
  bannerShown: document.getElementById('banner').classList.contains('show'),
}))()`);
console.log('after:', JSON.stringify(state));

if (exceptions.length) fail('页面抛异常：' + exceptions.slice(0, 3).join(' | '));
if (consoleErrors.length) fail('console.error：' + consoleErrors.slice(0, 3).join(' | '));

console.log('OK 网页层：加载 / 渲染 / resync 都正常');
try { chrome.kill(); } catch {}
process.exit(0);
