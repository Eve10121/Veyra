// 验「电脑上改了前端，手机回前台会自动重载页面」。
//
//   node tools/cdp-reload.mjs "http://127.0.0.1:8765/?t=<token>"
//
// 做法：打开页面 → 记下现在跑的 app.js 版本 → 把 chat.html 里的版本号改大 →
// 调 window.veyraResync() → 期望页面整页重载、版本号跟着变 → 最后把 chat.html 改回去。
import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PROFILE = 'D:\\Veyra\\.testtmp\\cdp-reload-profile';
const PORT = 9335;
const HTML = 'D:\\Veyra\\app\\web\\chat.html';
const url = process.argv[2];
if (!url) {
  console.error('用法：node tools/cdp-reload.mjs <url>');
  process.exit(1);
}

const original = await readFile(HTML, 'utf8');
const match = original.match(/app\.js\?v=(\d+)/);
if (!match) {
  console.error('chat.html 里找不到 app.js?v=…');
  process.exit(1);
}
const before = Number(match[1]);
const after = before + 1;

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--no-sandbox',
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${PROFILE}`, 'about:blank',
], { stdio: 'ignore' });

const cleanup = async () => {
  try { await writeFile(HTML, original, 'utf8'); } catch {}
  try { chrome.kill(); } catch {}
};
const fail = async (msg) => {
  console.error('FAIL ' + msg);
  await cleanup();
  process.exit(1);
};

let version = null;
for (let i = 0; i < 80 && !version; i++) {
  try { version = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); }
  catch { await sleep(250); }
}
if (!version) await fail('DevTools 没起来');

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
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result);
  }
};
await send('Runtime.enable');
await sleep(4000);

const evalJs = async (expression, awaitPromise = false) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true, userGesture: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};

const running = await evalJs(
  `(() => { const s = document.querySelector('script[src*="app.js"]'); return s ? s.getAttribute('src') : ''; })()`,
);
console.log('页面现在跑的：', running);
if (!running.includes(`v=${before}`)) {
  await fail(`页面版本不是 v${before}（是 ${running}），没法测`);
}

try {
  await writeFile(HTML, original.replace(`app.js?v=${before}`, `app.js?v=${after}`), 'utf8');
  console.log(`chat.html 改成 v${after}，调 resync…`);
  await evalJs('(async () => { await window.veyraResync(); return 1; })()', true);
  await sleep(4000);

  const now = await evalJs(
    `(() => { const s = document.querySelector('script[src*="app.js"]'); return s ? s.getAttribute('src') : ''; })()`,
  );
  console.log('重载后跑的：', now);
  if (!now.includes(`v=${after}`)) {
    await fail(`没有自动重载：还是 ${now}`);
  }
} finally {
  await cleanup();
}
console.log('OK 电脑上改前端，回前台会自动重载页面');
process.exit(0);
