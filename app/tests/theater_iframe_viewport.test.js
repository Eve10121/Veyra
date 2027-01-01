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
<script src="/static/theater/vendor/js-yaml.min.js"></script>
<script src="/static/theater/png-card-parser.js"></script>
<script src="/regex-renderer.js"></script>
<script src="/template-sandbox.js"></script>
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

// Optional heap probe. Compare the same mounted frames before and after full history access.
async function measureDisplayHeap(cdp) {
  const usage = async () => {
    await cdp.send('HeapProfiler.collectGarbage');
    return (await cdp.send('Runtime.getHeapUsage')).usedSize;
  };
  const mount = async () => {
    const r = window.VeyraTheater.regexRenderer;
    const messages = Array.from({length:120},(_,i)=>{
      const data = {stat_data:{items:Array.from({length:300},(_,j)=>({id:j, count:i+j, label:'物品'+j}))}};
      return {message_id:i,message:'row',swipes:['row'],swipe_id:0,data,swipes_data:[data]};
    });
    const get = r.createDisplaySnapshotBatch(i=>({messages,currentMessageId:i,lastMessageId:119}));
    const host = document.createElement('div');
    host.id = 'heap-probe';
    document.body.appendChild(host);
    host.innerHTML = Array.from({length:6},(_,i)=>r.renderMessageWithRegex('<html><body>status</body></html>',
      {allowSameOrigin:true,renderMarkdown:x=>x,getThSnapshot:()=>get(114+i)})).join('');
    const frames = Array.from(host.querySelectorAll('iframe'));
    for (let i=0; i<150 && frames.some(f=>!f.contentWindow.TavernHelper); i++) {
      await new Promise(resolve=>setTimeout(resolve,20));
    }
    return frames.map(f=>f.contentWindow.TavernHelper.getChatMessages(-1)[0].data.stat_data.items.length);
  };
  const base = await usage();
  try {
    assert.deepEqual(await cdp.evalJs('('+mount.toString()+')()'),Array(6).fill(300));
    const latest = await usage();
    await cdp.evalJs(`document.querySelectorAll('#heap-probe iframe').forEach(f=>{
      f.contentWindow.TavernHelper._state.messages.forEach(row=>void row.data);
    })`);
    const full = await usage();
    console.log('JS heap bytes', {base,latest,full});
  } finally {
    await cdp.evalJs("document.getElementById('heap-probe')?.remove()");
  }
}

async function verifyFrameTimeTags() {
  const r = window.VeyraTheater.regexRenderer;
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox','allow-scripts');
  const story = '<bbs_start>酉时</bbs_start>正文仍在，酉时出发。<bbs_end>戌时</bbs_end>';
  const html = `<main id="view"></main><code id="example"></code><div contenteditable id="editor"></div>
    <script>
      const raw = getChatMessages(0)[0].message;
      const view = document.getElementById('view');
      const example = document.getElementById('example');
      const editor = document.getElementById('editor');
      view.textContent = example.textContent = editor.textContent = raw;
      setTimeout(() => {
        const first = view.innerText;
        const added = document.createElement('p');
        added.textContent = raw;
        document.body.appendChild(added);
        view.firstChild.data = '更新后' + raw;
        const markup = document.createElement('div');
        markup.innerHTML = '<bbs_start>酉时</bbs_start>第二段<bbs_end>戌时</bbs_end>';
        document.body.appendChild(markup);
        setTimeout(() => {
          parent.postMessage({timeProbe:[first,added.innerText,view.innerText,markup.innerText,
            example.textContent===raw,editor.textContent===raw,getChatMessages(0)[0].message]},'*');
        }, 30);
      }, 30);
    </script>`;
  frame.srcdoc = r.buildSandboxedSrcdoc(html,{thSnapshot:{messages:[
    {role:'assistant',message:story,swipe_id:0,swipes:[story]},
  ]}});
  let seen;
  const collect = e=>{if(e.source===frame.contentWindow && e.data?.timeProbe) seen=e.data.timeProbe;};
  window.addEventListener('message',collect);
  try {
    document.body.appendChild(frame);
    for(let i=0;i<100 && !seen;i++) await new Promise(resolve=>setTimeout(resolve,20));
    return seen;
  } finally {
    window.removeEventListener('message',collect);
    frame.remove();
  }
}

async function verifyCollapsedFrames() {
  const r = window.VeyraTheater.regexRenderer;
  const group = document.createElement('div');
  const hidden = '<template><p>template</p></template><div id="card" style="display:none;height:127px">card</div>' +
    '<script>addEventListener("message",e=>{if(typeof e.data==="boolean")document.getElementById("card").style.display=e.data?"block":"none"})</script>';
  group.innerHTML = [hidden, '<div style="height:127px">visible</div>', hidden, 'text'+hidden].map(body =>
    r.renderMessageWithRegex('<html><body>'+body+'</body></html>', {renderMarkdown:x=>x,allowSameOrigin:false})
  ).join('');
  document.body.appendChild(group);
  const wraps = [...group.querySelectorAll('.th-frame-wrap')];
  const until = async fn => {
    for (let i=0;i<80 && !fn();i++) await new Promise(resolve=>setTimeout(resolve,25));
    return fn();
  };
  try {
    if (wraps.length !== 4) return wraps.length;
    const [card, visible, other, text] = wraps;
    const initial = await until(()=>card.offsetHeight===0 && other.offsetHeight===0 && visible.offsetHeight===127);
    const result = [initial, getComputedStyle(card).marginTop, text.offsetHeight>0];
    for (const show of [true,false,true]) {
      card.querySelector('iframe').contentWindow.postMessage(show, '*');
      result.push(await until(()=>card.offsetHeight===(show?127:0)));
    }
    return result;
  } finally { group.remove(); }
}

async function verifySandboxBroadcast() {
  const r = window.VeyraTheater.regexRenderer;
  const frames = ['th-html-frame','th-script-runner'].map(name=>{
    const frame = document.createElement('iframe');
    frame.className = name;
    frame.setAttribute('sandbox','allow-scripts');
    frame.srcdoc = r.buildTavernHelperInlineScript(name,{messages:[]}) +
      `<script>
        for (const event of ['message_updated','mag_variable_update_ended','variable_updated']) {
          TavernHelper.eventOn(event,()=>{
            const row = TavernHelper.getChatMessages(0)[0];
            parent.postMessage({probe:[event,row.data.balance,row.message]},'*');
          });
        }
        parent.postMessage({probe:['ready']},'*');
      </script>`;
    return frame;
  });
  const seen = [[],[]];
  function collect(e) {
    const idx = frames.findIndex(f=>f.contentWindow===e.source);
    if (idx>=0 && e.data?.probe) seen[idx].push(e.data.probe);
  }
  window.addEventListener('message',collect);
  try {
    document.body.append(...frames);
    for (let i=0;i<100 && seen.some(list=>!list.length);i++) await new Promise(resolve=>setTimeout(resolve,20));
    const data = {balance:42};
    r.broadcastSnapshotEvents([
      {event:'mag_variable_update_ended',displayOnly:true,payload:[data,{}]},
      {event:'message_updated',payload:0},
      {event:'variable_updated',payload:data},
    ],{messages:[{swipe_id:0,message:'updated',swipes:['updated'],data,swipes_data:[data]}],lastMessageId:0});
    for (let i=0;i<100 && (seen[0].length<4 || seen[1].length<3);i++) await new Promise(resolve=>setTimeout(resolve,20));
    return seen;
  } finally {
    window.removeEventListener('message',collect);
    frames.forEach(f=>f.remove());
  }
}

async function verifyDisplayBatch() {
  const r = window.VeyraTheater.regexRenderer;
  const title = "O'Brien & \"月亮\" <标签> \u2028下一行\u2029";
  const data = {stat_data:{title}};
  const messages = [
    {message_id:0, role:'assistant', message:'b', swipes:['a','b'], swipe_id:1,
      data, swipes_data:[{stat_data:{title:'old'}},data]},
    {message_id:1, role:'assistant', message:'c', swipes:['c'], swipe_id:0,
      data:{value:2}, swipes_data:[{value:1}]},
  ];
  let builds = 0;
  const batch = () => r.createDisplaySnapshotBatch(i => {
    builds++;
    return {messages, currentMessageId:i, lastMessageId:1, cardId:'fixture'};
  });
  const host = document.createElement('div');
  document.body.appendChild(host);
  async function render(get, ids) {
    host.innerHTML = ids.map(i => r.renderMessageWithRegex('<html><body>status</body></html>',
      {allowSameOrigin:true,renderMarkdown:x=>x,getThSnapshot:()=>get(i)})).join('');
    const frames = Array.from(host.querySelectorAll('iframe'));
    for (let i=0; i<100 && frames.some(f=>!f.contentWindow.TavernHelper); i++) {
      await new Promise(resolve=>setTimeout(resolve,20));
    }
    return frames.map(f=>f.contentWindow.TavernHelper);
  }
  try {
    const [a,b] = await render(batch(), [0,1]);
    a._state.messages[0].data.stat_data.title = 'local';
    const [first,second] = b.getChatMessages('0-1');
    const result = [builds,a.getCurrentMessageId(),b.getCurrentMessageId(),a.getLastMessageId(),
      first.data.stat_data.title===title,first.swipes_data[0].stat_data.title,
      first.swipes_data[1].stat_data.title===title,second.data.value,second.swipes_data[0].value];
    data.stat_data.title = 'edited';
    const [next] = await render(batch(),[1]);
    result.push(builds,next.getChatMessages(0)[0].data.stat_data.title);
    const rows = Array.from({length:120},(_,i)=>({...messages[0],message_id:i}));
    const [long] = await render(r.createDisplaySnapshotBatch(i=>({
      messages:rows,currentMessageId:i,lastMessageId:119,cardId:'long',
    })),[119]);
    const history = long._state.messages;
    const pending = () => history.filter(row=>Object.getOwnPropertyDescriptor(row,'data').get).length;
    result.push(history[0].message,pending());
    history[119].data.stat_data.title = 'changed';
    result.push(pending(),long.getChatMessages(0)[0].data.stat_data.title,pending());
    history[1].data = {value:42};
    result.push(history[1].data.value,history[1].swipes_data[1].stat_data.title,pending());
    const seen = [];
    for (const event of ['message_received','mag_variable_update_ended','variable_updated']) {
      long.eventOn(event,(value,before)=>{
        const current = long._state.messages;
        seen.push([event,value,before ?? null,current[119].data.stat_data.title,
          !!Object.getOwnPropertyDescriptor(current[0],'data').get]);
        current[119].data.stat_data.title = 'local';
        Promise.resolve().then(()=>seen.push('tick'));
      });
    }
    const snap = {messages:rows,currentMessageId:119,lastMessageId:119};
    r.broadcastSnapshotEvents([
      {event:'message_received',payload:119},
      {event:'mag_variable_update_ended',payload:[2,1],displayOnly:true},
    ],snap);
    result.push(long.getChatMessages(119)[0].data.stat_data.title);
    data.stat_data.title = 'new';
    r.broadcastSnapshotEvents([{event:'variable_updated',payload:3}],snap);
    for (let i=0;i<100 && seen.length<6;i++) await new Promise(resolve=>setTimeout(resolve,10));
    result.push(seen);
    return result;
  } finally { host.remove(); }
}

// Run the production UI, bridge and sandbox against an in-memory session.
async function verifyMvuReplay(review=false, checkScroll=false) {
  const T = window.VeyraTheater;
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  for (const file of ['macro-engine','prompt-pipeline','display-transforms','st-compat-shim','mvu-runtime','mvu-consistency','tavern-script-runner','theater-ui']) {
    if (review) break;
    await new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/static/theater/' + file + '.js';
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }
  const seed = {stat_data:{balance:100, bag:{}, scene:{}, visits:0}};
  const card = {id:'card_test', data:{name:'Test',extensions:{tavern_helper:{scripts:[{
    id:'listener',enabled:true,name:'listener',content:
      'registerMvuSchema(z.object({scene:z.object({count:z.number().prefault(1)})}));' +
      'eventOn("mag_variable_update_ended", (v,old)=>{ v.stat_data.visits=old.stat_data.visits+1; });'
  }]}}}};
  const blocked = ops => ({
    role:'assistant',content:'<UpdateVariable><JSONPatch>'+JSON.stringify(ops)+'</JSONPatch></UpdateVariable>',
    variables:structuredClone(seed),extra:{mvuRuns:{0:{status:'blocked'}},mvuIssues:{0:[{block:1,index:0,reason:'目标不存在'}]}}
  });
  const messages = [{role:'assistant',content:'opening',variables:seed},{role:'user',content:'first'},
    blocked([{op:'insert',path:'/bag/item',value:1},{op:'delta',path:'/scene/count',value:1}]),
    {role:'user',content:'second'},
    blocked([{op:'replace',path:'/bag/item',value:2},{op:'delta',path:'/balance',value:-10}]),
    {role:'user',content:'third'},
    blocked([{op:'replace',path:'/scene/count',value:'bad'},{op:'replace',path:'/bag/item',value:3}]),
    {role:'user',content:'waiting'}];
  if (review) {
    messages.splice(1);
    if (!checkScroll) card.data.extensions.mvu_consistency=[
      {title:'记录凭据',when:{path:'/visits',op:'increased'},then:[{path:'/receipt',op:'added'}]},
      {title:'脚本执行',when:{path:'/jobs/item/status',op:'equals',value:'done'},then:[{path:'/visits',op:'increased'}]},
    ];
    if (checkScroll) messages[0].content='old reply\n'.repeat(90);
    seed.stat_data.jobs={item:{status:'old'}};
    localStorage.setItem('veyra_theater_mvu_confirm_paths','1');
  }
  messages.forEach((m,i)=>Object.assign(m,{id:'m'+i,swipe_id:0,swipes:[m.content]}));
  const original = {id:'sess_test',title:'source',card_id:card.id,messages,chat_metadata:{variables:seed}};
  const saved=[];
  const storage = {
    listCards:async()=>[card],getConfig:async()=>({}),getSession:async()=>structuredClone(original),
    listSessions:async()=>[original,...saved],saveSession:async data=>{
      const copy=structuredClone(data);
      if (review) saved.push(copy);
      else if (!copy.id) {copy.id='branch';saved.push(copy);}
      return copy;
    }
  };
  let calls=0;
  const transport={
    async stream(req) {
      if (checkScroll) {
        req.onDelta('new reply','new reply');
        await wait(60);
      }
      await req.onDone(blocked([{op:'replace',path:'/other/list/item/status',value:'done'}]).content,false,'');
    },
    async complete(req) {
      calls++;
      return JSON.stringify(JSON.parse(req.messages[1].content).map(row=>row.id));
    }
  };
  T.store={getStorage:()=>storage,getTransport:()=>transport};
  const panelEl=document.createElement('div');
  document.body.replaceChildren(panelEl);
  const controller=T.createController({panelEl,setPanel:()=>{}});
  try {
    await controller.renderTheaterChat();
    if (review) {
      await wait(250);
      const log=panelEl.querySelector('#thLog');
      if (checkScroll) log.style.cssText='flex:none;height:320px;overflow-y:auto';
      panelEl.querySelector('#send_textarea').value='continue';
      panelEl.querySelector('#thSend').click();
      for (let i=0;i<100 && !saved.at(-1)?.messages[2]?.extra?.mvuRuns?.[0];i++) await wait(50);
      const msg=saved.at(-1)?.messages[2];
      if (!msg) throw Error('review failed '+panelEl.innerText.slice(-200));
      if (checkScroll) {
        const frame = idx => {
          const f=document.createElement('iframe');
          f.dataset.frameId='scroll-test-'+idx;
          f.style.cssText='display:block;height:100px;width:90%';
          f.srcdoc='<script>onmessage=e=>parent.postMessage({type:"veyra-theater-iframe-resize",id:"scroll-test-'+idx+'",height:e.data},"*")<\/script>';
          log.querySelector('.th-row[data-idx="'+idx+'"] .th-bubble-body').appendChild(f);
          return f;
        };
        const old=frame(0), latest=frame(2);
        const resize=async (f,h)=>{
          f.contentWindow.postMessage(h,'*');
          for(let i=0;i<50 && parseInt(f.style.height)!==h;i++) await wait(20);
          if (parseInt(f.style.height)!==h) throw Error('iframe resize missing');
          await wait(60);
        };
        const gap=()=>Math.round(log.scrollHeight-log.scrollTop-log.clientHeight);
        await wait(150);
        if (log.scrollHeight<=log.clientHeight) throw Error('fixture does not scroll');
        const gaps=[gap()];
        await resize(old,1000);
        gaps.push(gap());
        await resize(latest,700);
        gaps.push(gap());
        log.scrollTop-=240;
        await wait(60);
        const reading=log.scrollTop;
        await resize(latest,1000);
        const drift=Math.round(log.scrollTop-reading);
        const anchor=latest.getBoundingClientRect().top;
        await resize(old,1200);
        const oldDrift=Math.round(latest.getBoundingClientRect().top-anchor);
        const button=panelEl.querySelector('#thScrollBottom');
        const visible=!button.hidden;
        button.click();
        await resize(latest,1250);
        return {gaps,drift,oldDrift,visible,after:gap(),hidden:button.hidden};
      }
      const audit=panelEl.querySelector('.th-mvu-audit');
      return [calls,msg.variables.stat_data.jobs.item.status,msg.extra.mvuRuns[0].status,
        msg.extra.mvuIssues[0][0].modelConfirmed,msg.variables.stat_data.visits,
        msg.extra.mvuRuns[0].consistency?.issues.map(x=>x.title),
        audit?.textContent.includes('记录凭据'),audit?.open,audit?.querySelectorAll('button').length];
    }
    const buttons=panelEl.querySelectorAll('[data-act="mvu-replay"]');
    if (buttons.length!==1) throw Error('Expected one recovery button, got '+buttons.length);
    const btn=buttons[0];
    btn.closest('details').open=true;
    await wait(250);
    btn.click();
    btn.click();
    for(let i=0;i<140 && btn.disabled;i++) await wait(50);
    if (!saved.length) throw Error('Replay failed '+panelEl.innerText.slice(-300));
    const d=saved[0];
    return [saved.length,d.messages[6].variables.stat_data,d.chat_metadata.variables.stat_data.balance,
      d.messages[7].content,d.chat_metadata.branched_from.floor,original.chat_metadata.variables.stat_data.balance,
      d.messages[6].extra.mvuRuns[0].status,d.messages[6].extra.mvuIssues[0][0].index,
      panelEl.querySelectorAll('[data-act="mvu-replay"]').length];
  } finally {controller.destroyRunners();}
}

const stressMode = process.env.THEATER_STRESS === '1';
test(stressMode ? '长存档连续游玩、重开清理与历史回看' :
  '真实浏览器多视口回归：360x780 / 390x844 / 1280x800 下状态栏不截断且无多余全屏按钮', async (t) => {
  const browserBin = findBrowserBin();
  if (!browserBin || typeof WebSocket === 'undefined') {
    t.skip('本地无可用 Chromium 浏览器或 WebSocket');
    return;
  }

  const pageHtml = buildTestPageHtml();
  const theaterCss = fs.readFileSync(path.join(THEATER_DIR, 'theater.css'), 'utf8');
  const regexJs = fs.readFileSync(path.join(THEATER_DIR, 'regex-renderer.js'), 'utf8');
  const server = http.createServer((req, res) => {
    if (/^\/static\/theater\/(?:png-card-parser|macro-engine|prompt-pipeline|display-transforms|st-compat-shim|mvu-runtime|mvu-consistency|tavern-script-runner|theater-ui|vendor\/(?:zod-4\.4\.3\.min|lodash\.min|vue\.global\.prod|js-yaml\.min))\.js$/.test(req.url)) {
      res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
      res.end(fs.readFileSync(path.join(THEATER_DIR, req.url.slice('/static/theater/'.length))));
      return;
    }
    if (req.url === '/template-sandbox.js') {
      res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
      res.end(fs.readFileSync(path.join(THEATER_DIR, 'template-sandbox.js')));
      return;
    }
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
    if (stressMode) {
      await require('./theater_long_session.cjs')(cdp);
      return;
    }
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
    const workerCheck = await cdp.evalJs(`(async () => {
      const sb = window.VeyraTheater.templateSandbox;
      const ctx = {
        messages: [{role:'user',content:'sample'}],
        libraries: [{id:'helper',source:"initializeGlobal('Helper', { read: fn => fn(-1)[0].message });"}]
      };
      const row = {role:'system', content:"<%- window.top.Helper.read(TavernHelper.getChatMessages) %>"};
      const result = await sb.renderMessages([row,row], ctx, {timeoutMs:1500});
      const clean = await sb.renderMessages([{role:'system',content:'<%- typeof window %>'}], {}, {timeoutMs:1500});
      return [...result.messages, ...clean.messages].map(m => m.content);
    })()`);
    assert.deepEqual(workerCheck, ['sample','sample','undefined']);
    const asyncCheck = await cdp.evalJs(`(async () => {
      const sb = window.VeyraTheater.templateSandbox;
      const ctx = {worldbooks: [{name:'guide', entries:[{title:'index',content:'north'}]}]};
      const read = {role:'system',content:'<%- await getwi("guide", "index") %>'};
      const loop = {role:'system',content:'<% await getwi("index"); setvar("bad", 1); while(true) {} %>'};
      const [run, other] = await Promise.all([
        sb.renderMessages([read, loop, read], ctx, {timeoutMs:500}),
        sb.renderMessages([read], {}, {timeoutMs:1500, trace:true}),
      ]);
      return [run.stats.rendered, run.stats.timedOut, run.varChanges.length,
        run.messages.map(m => m.content), other.messages.length, other.stats.trace[0].missing];
    })()`);
    assert.deepEqual(asyncCheck, [2, 1, 0,
      ['north', '<% await getwi("index"); setvar("bad", 1); while(true) {} %>', 'north'],
      0, ['getwi:guide/index']]);
    if (process.env.THEATER_HEAP_PROBE === '1') await measureDisplayHeap(cdp);
    const sandbox = await cdp.evalJs('('+verifySandboxBroadcast.toString()+')()');
    const common = [['message_updated',42,'updated'],['variable_updated',42,'updated']];
    assert.deepEqual(sandbox,[[['ready'],['mag_variable_update_ended',42,'updated'],...common],[['ready'],...common]]);
    const batch = await cdp.evalJs('('+verifyDisplayBatch.toString()+')()');
    assert.deepEqual(batch,[1,0,1,1,true,'old',true,2,1,2,'edited','b',120,119,'edited',118,42,'edited',117,
      'edited',[
        ['message_received',119,null,'edited',true],'tick',
        ['mag_variable_update_ended',2,1,'edited',true],'tick',
        ['variable_updated',3,null,'new',true],'tick',
      ]]);
    await cdp.evalJs(fs.readFileSync(path.join(THEATER_DIR, 'theater-offline.js'), 'utf8'));
    await cdp.evalJs('('+require('./theater_credentials.cjs').toString()+')()');
    const recovery = await cdp.evalJs('('+verifyMvuReplay.toString()+')()');
    assert.deepEqual(recovery,[1,{balance:90,bag:{item:3},scene:{count:2},visits:3},90,'waiting',0,100,'partial',0,0]);
    const review = await cdp.evalJs('('+verifyMvuReplay.toString()+')(true)');
    assert.deepEqual(review,[1,'done','settled',true,1,['记录凭据'],true,false,0]);
    for (const width of [390,1280]) {
      await cdp.send('Emulation.setDeviceMetricsOverride',{width,height:800,deviceScaleFactor:1,mobile:width<500});
      const frames=await cdp.evalJs('('+verifyCollapsedFrames.toString()+')()');
      assert.deepEqual(frames,[true,'0px',true,true,true,true]);
      const times=await cdp.evalJs('('+verifyFrameTimeTags.toString()+')()');
      const story='正文仍在，酉时出发。';
      assert.deepEqual(times,[story,story,'更新后'+story,'第二段',true,true,
        '<bbs_start>酉时</bbs_start>'+story+'<bbs_end>戌时</bbs_end>']);
      const scroll=await cdp.evalJs('('+verifyMvuReplay.toString()+')(true,true)');
      assert.deepEqual(scroll,{gaps:[0,0,0],drift:0,oldDrift:0,visible:true,after:0,hidden:true});
      const imports=await cdp.evalJs('('+require('./theater_card_trust.cjs').toString()+')('+ (width < 500) +')');
      assert.deepEqual(imports,[false,true,false,false]);
      const reply=await cdp.evalJs('('+require('./theater_reply_text.cjs').toString()+')('+ (width < 500) +')');
      const shown=[1,true,true,false,3,'173px'];
      assert.deepEqual(reply,[true,shown,shown,true,2]);
    }
  } finally {
    await cdp.close();
    server.close();
  }
});
