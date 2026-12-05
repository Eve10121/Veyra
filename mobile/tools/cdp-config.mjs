// 在真 Chromium 里验「首启连接页」：表单能出来、坏地址会报错、好地址会跳转。
//
//   node tools/cdp-config.mjs "http://127.0.0.1:8765/?t=<token>"
//
// 页面本身没有 Capacitor（这里用普通 HTTP 打开），会自动退回 localStorage，
// 正好覆盖「浏览器里直接打开也能用」这条兜底路径。
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PROFILE = 'D:\\Veyra\\.testtmp\\cdp-config-profile';
const CDP_PORT = 9334;
const WEB_PORT = 8771;
const WEB_ROOT = resolve(new URL('../www/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));

const target = process.argv[2];
if (!target) {
  console.error('用法：node tools/cdp-config.mjs <要跳转到的地址>');
  process.exit(1);
}

const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css' };
const server = createServer(async (req, res) => {
  const rel = decodeURIComponent(req.url.split('?')[0]).replace(/^[\\/]+/, '');
  const file = resolve(WEB_ROOT, rel === '' ? 'index.html' : rel);
  if (file !== WEB_ROOT && !file.startsWith(WEB_ROOT + sep)) {
    res.writeHead(403).end();
    return;
  }
  try {
    const body = await readFile(file);
    res.writeHead(200, { 'Content-Type': MIME[extname(file)] || 'application/octet-stream' });
    res.end(body);
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((r) => server.listen(WEB_PORT, '127.0.0.1', r));

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--no-sandbox',
  `--remote-debugging-port=${CDP_PORT}`,
  `--user-data-dir=${PROFILE}`,
  'about:blank',
], { stdio: 'ignore' });

const fail = (msg) => {
  console.error('FAIL ' + msg);
  try { chrome.kill(); } catch {}
  try { server.close(); } catch {}
  process.exit(1);
};

let version = null;
for (let i = 0; i < 80 && !version; i++) {
  try { version = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json/version`)).json(); }
  catch { await sleep(250); }
}
if (!version) fail('DevTools 没起来');

const tab = await (await fetch(
  `http://127.0.0.1:${CDP_PORT}/json/new?${encodeURIComponent(`http://127.0.0.1:${WEB_PORT}/index.html`)}`,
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
await send('Page.enable');
await sleep(1500);

const evalJs = async (expression, awaitPromise = false) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true, userGesture: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};

const form = await evalJs(`(() => ({
  hasInput: !!document.getElementById('url'),
  hasButton: !!document.getElementById('go'),
  placeholder: document.getElementById('url').placeholder,
  title: document.title,
}))()`);
console.log('form:', JSON.stringify(form));
if (!form.hasInput || !form.hasButton) fail('连接页表单没渲染出来');

// 1) 坏地址要报错
const bad = await evalJs(`(() => {
  const input = document.getElementById('url');
  input.value = 'http://example.com/?nope=1';
  document.getElementById('go').click();
  return { err: document.getElementById('err').textContent,
           shown: !document.getElementById('err').hidden,
           href: location.href };
})()`);
console.log('bad url:', JSON.stringify(bad));
if (!bad.shown || !bad.err.includes('令牌')) fail('坏地址没给出「没有令牌」的提示');
if (!bad.href.includes('index.html')) fail('坏地址居然跳走了');

// 2) 好地址要跳过去
await evalJs(`(() => {
  document.getElementById('url').value = ${JSON.stringify(target)};
  document.getElementById('go').click();
  return true;
})()`);
await sleep(4000);
const after = await evalJs(`(() => ({ href: location.href, title: document.title }))()`);
console.log('after redirect:', JSON.stringify(after));
if (!after.href.startsWith(target.split('?')[0])) fail('没有跳到目标地址');
if (!after.title.includes('Veyra')) fail('跳过去之后不是 Veyra 页面');

if (errors.length) fail('页面抛异常：' + errors.slice(0, 3).join(' | '));
console.log('OK 连接页：渲染 / 校验 / 跳转 都正常');
try { chrome.kill(); } catch {}
try { server.close(); } catch {}
process.exit(0);
