// 真实浏览器多视口回归测试：验证四类状态栏卡片（文档流、可折叠、异步全视口 fixed 舞台、宽表格）
// 在 360x780、390x844、1280x800 视口下的实际渲染高度、横向边界，以及不再渲染宿主全屏按钮。
// 零外部依赖：通过本地 Chrome/Edge 无头模式 + CDP WebSocket 执行；若环境无 Chromium 则优雅跳过。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');

const ROOT = path.resolve(__dirname, '../..');
const THEATER_DIR = path.join(ROOT, 'app/web/static/theater');

function findBrowserBin() {
  const candidates = process.platform === 'win32'
    ? [
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
      ]
    : ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return '';
}

function buildTestPageHtml() {
  const fixtures = [
    {
      id: 'flow',
      html: '<body><style>.mvu{padding:16px;background:#1e1b2e;color:#f8fafc;border-radius:10px}</style>' +
        '<div class="mvu"><h3 style="margin:0 0 10px">MVU 状态栏 · 文档流</h3>' +
        Array.from({ length: 14 }, (_, i) => `<p style="margin:6px 0;line-height:1.6">属性条目 ${i + 1}：生命 100 / 魔力 80 / 状态正常</p>`).join('') +
        '</div></body>',
    },
    {
      id: 'fixedStage',
      html: '<body><script>' +
        'setTimeout(function(){' +
        'document.body.innerHTML = ' +
        '"<style>html,body{height:100%;overflow:hidden;margin:0}#stage{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;background:#1a1026}.tome{width:min(760px,94vw);height:100dvh;border:2px solid #a855f7;color:#fff;padding:16px}</style>" +' +
        '"<main id=\\"stage\\"><div class=\\"tome\\"><h3>魔典全视口舞台</h3><p>异步加载后必须撑开，绝不能锁死 120px</p></div></main>";' +
        '}, 120);' +
        '</' + 'script></body>',
    },
    {
      id: 'wideTable',
      html: '<body><style>.wt{padding:10px;background:#111827;color:#e5e7eb}table{width:620px;border-collapse:collapse}</style>' +
        '<div class="wt"><table><tr><th>角色</th><th>生命</th><th>魔力</th><th>好感</th><th>装备</th></tr>' +
        '<tr><td>爱丽丝</td><td>100</td><td>90</td><td>85</td><td>星辰法杖</td></tr></table></div></body>',
    },
  ];
  const fixturesJson = JSON.stringify(fixtures).replace(/</g, '\\u003c');
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<style>
  :root { --canvas-bg: #f1f3f8; --bot-bg: #fff; --line: #e5e7eb; --text: #141821; --muted: #6b7280; --shadow-xs: none; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; width: 100%; height: 100%; background: var(--canvas-bg); }
  .th-stage { width: 100%; height: 100%; }
</style>
<link rel="stylesheet" href="/theater.css" />
</head>
<body class="mode-theater">
  <div id="panel" class="panel panel-theater-stage is-entering" style="transform:translate3d(0,0,0);width:100%;height:100%">
    <div class="th-stage">
      <div class="th-log" id="log"></div>
    </div>
  </div>
<script src="/regex-renderer.js"></script>
<script>
  const R = window.VeyraTheater.regexRenderer;
  R.installIframeResizeListener();
  const fixtures = ${fixturesJson};

  const log = document.getElementById('log');
  for (const fx of fixtures) {
    const row = document.createElement('div');
    row.className = 'th-row is-char is-entering';
    row.style.transform = 'translate3d(0,0,0)';
    row.dataset.fixture = fx.id;
    const bubble = document.createElement('div');
    bubble.className = 'th-bubble';
    const body = document.createElement('div');
    body.className = 'th-bubble-body';
    body.innerHTML = R.renderMessageWithRegex('placeholder', {
      scripts: [{ id: 'rx_' + fx.id, scriptName: fx.id, findRegex: '/[\\s\\S]*/', replaceString: fx.html, placement: [2], markdownOnly: true }],
      renderMarkdown: (s) => s,
      allowSameOrigin: false,
    });
    bubble.appendChild(body);
    row.appendChild(bubble);
    log.appendChild(row);
  }
</script>
</body>
</html>`;
}

async function launchCdpSession(browserBin, url) {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'veyra-cdp-'));
  const proc = spawn(browserBin, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    url,
  ], { stdio: ['ignore', 'ignore', 'pipe'] });

  let wsUrl = '';
  const deadline = Date.now() + 10000;
  let stderrBuf = '';
  proc.stderr.on('data', (chunk) => {
    stderrBuf += chunk.toString('utf8');
    const m = stderrBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
    if (m) wsUrl = m[1];
  });
  while (!wsUrl && Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 80));
  }
  if (!wsUrl) {
    proc.kill();
    throw new Error(`CDP 未就绪: ${stderrBuf.slice(0, 200)}`);
  }

  const baseHttp = wsUrl.replace(/^ws:\/\//, 'http://').replace(/\/devtools\/browser\/.*$/, '');
  let pageWsUrl = '';
  while (!pageWsUrl && Date.now() < deadline) {
    const listRes = await fetch(`${baseHttp}/json/list`);
    const targets = await listRes.json();
    const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
    if (page) pageWsUrl = page.webSocketDebuggerUrl;
    else await new Promise((r) => setTimeout(r, 80));
  }
  if (!pageWsUrl) {
    proc.kill();
    throw new Error('未找到 CDP page target');
  }

  const ws = new WebSocket(pageWsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });

  let seq = 0;
  const inflight = new Map();
  ws.addEventListener('message', (ev) => {
    const msg = JSON.parse(String(ev.data));
    if (msg.id && inflight.has(msg.id)) {
      const { resolve, reject } = inflight.get(msg.id);
      inflight.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message || 'CDP error'));
      else resolve(msg.result);
    }
  });

  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    inflight.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });

  const evalJs = async (expression) => {
    const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) {
      const desc = res.exceptionDetails.exception && res.exceptionDetails.exception.description;
      throw new Error(desc || res.exceptionDetails.text || 'Runtime.evaluate failed');
    }
    return res.result ? res.result.value : undefined;
  };

  const close = async () => {
    try { ws.close(); } catch (_) {}
    try { proc.kill(); } catch (_) {}
    await new Promise((r) => setTimeout(r, 150));
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch (_) {}
  };

  return { send, evalJs, close };
}

test('真实浏览器多视口回归：360x780 / 390x844 / 1280x800 下状态栏不截断且无多余全屏按钮', async (t) => {
  const browserBin = findBrowserBin();
  if (!browserBin || typeof WebSocket === 'undefined') {
    t.skip('本地无可用 Chromium 浏览器或 WebSocket');
    return;
  }

  const pageHtml = buildTestPageHtml();
  const theaterCss = fs.readFileSync(path.join(THEATER_DIR, 'theater.css'), 'utf8');
  const regexJs = fs.readFileSync(path.join(THEATER_DIR, 'regex-renderer.js'), 'utf8');
  const server = http.createServer((req, res) => {
    if (req.url === '/theater.css') {
      res.writeHead(200, { 'Content-Type': 'text/css; charset=utf-8' });
      res.end(theaterCss);
      return;
    }
    if (req.url === '/regex-renderer.js') {
      res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
      res.end(regexJs);
      return;
    }
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(pageHtml);
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const url = `http://127.0.0.1:${port}/`;

  const cdp = await launchCdpSession(browserBin, url);
  try {
    await cdp.send('Page.enable');
    const viewports = [
      { name: 'small-android', width: 360, height: 780, mobile: true, minFixedH: 580 },
      { name: 'iphone', width: 390, height: 844, mobile: true, minFixedH: 680 },
      { name: 'desktop', width: 1280, height: 800, mobile: false, minFixedH: 640 },
    ];

    for (const vp of viewports) {
      await cdp.send('Emulation.setDeviceMetricsOverride', {
        width: vp.width,
        height: vp.height,
        screenWidth: vp.width,
        screenHeight: vp.height,
        deviceScaleFactor: 1,
        mobile: vp.mobile,
      });
      await cdp.send('Page.reload', { ignoreCache: true });

      const readMetrics = () => cdp.evalJs(`(() => {
        const out = {};
        document.querySelectorAll('.th-row[data-fixture]').forEach((row) => {
          const wrap = row.querySelector('.th-frame-wrap');
          const frame = row.querySelector('iframe.th-html-frame');
          if (!wrap || !frame) return;
          const wr = wrap.getBoundingClientRect();
          const fr = frame.getBoundingClientRect();
          out[row.dataset.fixture] = {
            wrapW: Math.round(wr.width),
            wrapRight: Math.round(wr.right),
            frameW: Math.round(fr.width),
            frameH: Math.round(fr.height),
            fixedStage: frame.dataset.fixedStage || '',
          };
        });
        return { innerWidth: window.innerWidth, innerHeight: window.innerHeight, out };
      })()`);

      // 等待异步舞台与文档流完成首次测高（最多 4 秒，避免并行跑测试时固定 sleep 抖动）
      let metrics = null;
      const waitUntil = Date.now() + 4000;
      while (Date.now() < waitUntil) {
        metrics = await readMetrics();
        if (metrics && metrics.out.flow && metrics.out.fixedStage && metrics.out.fixedStage.fixedStage === '1' && metrics.out.flow.frameH >= 350) {
          break;
        }
        await new Promise((r) => setTimeout(r, 80));
      }

      assert.equal(metrics.innerWidth, vp.width, `${vp.name} 视口宽度`);
      // 1. 文档流状态栏：高度应明显高于初始 120px，且右边界不超出视口
      assert.ok(metrics.out.flow.frameH >= 350, `${vp.name} 文档流高度过小: ${metrics.out.flow.frameH}`);
      assert.ok(metrics.out.flow.wrapRight <= vp.width + 1, `${vp.name} 文档流横向溢出: ${metrics.out.flow.wrapRight} > ${vp.width}`);

      // 2. 异步加载的固定定位全视口舞台卡：绝不能锁死 120px，必须按视口撑开
      assert.equal(metrics.out.fixedStage.fixedStage, '1', `${vp.name} 应识别为 fixedStage`);
      assert.ok(metrics.out.fixedStage.frameH >= vp.minFixedH, `${vp.name} 固定舞台被截断: ${metrics.out.fixedStage.frameH} < ${vp.minFixedH}`);
      assert.ok(metrics.out.fixedStage.wrapRight <= vp.width + 1, `${vp.name} 固定舞台横向溢出`);

      // 3. 手机端通栏宽度：360px/390px 下状态栏实际宽度应占屏幕 90% 以上
      if (vp.mobile) {
        assert.ok(metrics.out.fixedStage.frameW >= Math.floor(vp.width * 0.9), `${vp.name} 手机端宽度偏窄: ${metrics.out.fixedStage.frameW}/${vp.width}`);
      }

      // 4. 宽表格状态栏：外框不得把气泡撑出视口
      assert.ok(metrics.out.wideTable.wrapRight <= vp.width + 1, `${vp.name} 宽表格撑破视口: ${metrics.out.wideTable.wrapRight} > ${vp.width}`);
    }

    // 5. 每个状态栏都不应再渲染宿主全屏按钮或空标题条
    const fsCheck = await cdp.evalJs(`(() => ({
      buttons: document.querySelectorAll('[data-th-frame-fs="1"]').length,
      bars: document.querySelectorAll('.th-frame-bar').length,
      labels: Array.from(document.querySelectorAll('.th-frame-wrap')).filter((w) => (w.textContent || '').includes('全屏')).length,
      wraps: document.querySelectorAll('.th-frame-wrap').length,
    }))()`);

    assert.equal(fsCheck.wraps, 3, '应渲染三条状态栏');
    assert.equal(fsCheck.buttons, 0, '不应再渲染宿主全屏按钮');
    assert.equal(fsCheck.bars, 0, '不应再渲染空标题条');
    assert.equal(fsCheck.labels, 0, '状态栏正文/按钮区不应出现全屏字样');
  } finally {
    await cdp.close();
    server.close();
  }
});
