const test = require('node:test');
const assert = require('node:assert/strict');
const renderer = require('../web/static/theater/regex-renderer.js');

test('结束事件按窗口只传一次历史，后台脚本跳过展示通知', t => {
  const {serialize} = require('node:v8');
  const messages = Array.from({length:120},(_,i)=>{
    const data = {stat_data:{items:Array.from({length:100},(_,j)=>({id:j,count:i+j}))}};
    return {message_id:i,message:'row',swipes:['row'],swipe_id:0,data,swipes_data:[data]};
  });
  const snapshot = {messages,currentMessageId:119,lastMessageId:119};
  const events = [
    {event:'message_received',payload:119},
    {event:'character_message_rendered',payload:119},
    {event:'generation_ended',payload:120},
    {event:'variable_updated',payload:{count:120}},
    {event:'mag_variable_update_ended',payload:[{count:120},{count:119}],displayOnly:true},
  ];
  const windows = Array.from({length:7},(_,i)=>{
    const posts = [], syncs = [];
    const runner = i===6;
    return {
      posts,syncs,runner,classList:{contains:name=>runner && name==='th-script-runner'},
      contentWindow:{
        get TavernHelper(){
          if (i===1) throw new Error('sandbox');
          return {_syncSnapshot:s=>syncs.push(s)};
        },
        postMessage:msg=>posts.push(msg),
      },
    };
  });
  const original = global.document;
  try {
    global.document = {querySelectorAll:s=>s.includes('th-script-runner') ? windows : windows.slice(0,6)};
    for (const {event,payload,displayOnly} of events) {
      renderer.broadcastToIframes(event,payload,snapshot,displayOnly ? '__runners__' : undefined);
    }
    const bytes = () => windows.flatMap(w=>w.posts).reduce((n,msg)=>n+serialize(msg).length,0);
    const before = bytes();
    for (const win of windows) win.posts.length = win.syncs.length = 0;
    renderer.broadcastSnapshotEvents(events,snapshot);
    for (const [i,win] of windows.entries()) {
      const list = win.runner ? events.slice(0,-1) : events;
      assert.deepEqual(win.posts.map(m=>m.event),list.map(m=>m.event));
      assert.equal(win.syncs.length,i===1 ? 0 : 1);
      assert.equal(win.posts.filter(m=>m.history).length,1);
      assert.ok(win.posts[0].history);
      assert.deepEqual(win.posts.map(m=>m.lastInBatch),list.map((_,j)=>j===list.length-1));
      assert.ok(win.posts.every(m=>m.batchId===win.posts[0].batchId));
    }
    const after = bytes();
    t.diagnostic('V8 serialized bytes '+before+' -> '+after);
    assert.ok(after<before);
    windows[0].syncs[0].messages[0].data.stat_data.items[0].count = 99;
    assert.equal(windows[2].syncs[0].messages[0].data.stat_data.items[0].count,0);
    assert.equal(messages[0].data.stat_data.items[0].count,0);
  } finally {
    if (original === undefined) delete global.document;
    else global.document = original;
  }
});

test('纯文本与流式占位不取快照，同批多楼层只构建一次', () => {
  let reads = 0, builds = 0;
  const get = renderer.createDisplaySnapshotBatch(() => {
    builds++;
    return {messages:[{},{}]};
  });
  const render = (text, index, isStreaming=false) => renderer.renderMessageWithRegex(text, {
    renderMarkdown:s=>s, isStreaming, getThSnapshot:()=>{ reads++; return get(index); },
  });
  const status = '<html><body>status</body></html>';
  render('text',0);
  assert.match(render(status,0,true), /th-frame-pending/);
  assert.equal(reads,0);
  assert.match(render(status,0), /allow-scripts"/);
  assert.match(render(status,1), /th-html-frame/);
  assert.equal(reads,2);
  assert.equal(builds,1);
});

test('同一条广播只序列化一次，同源状态栏各自接收独立数据', () => {
  let calls = 0, posts = 0;
  const received = [];
  const snapshot = {toJSON(){ calls++; return {messages:[{value:calls}]}; }};
  const frames = [0,1].map(()=>({contentWindow:{
    TavernHelper:{_syncSnapshot:s=>received.push(s)},
    postMessage:()=>{ posts++; },
  }}));
  const original = global.document;
  try {
    global.document = {querySelectorAll:()=>frames};
    renderer.broadcastToIframes('refresh',[],snapshot);
    received[0].messages[0].value = 99;
    assert.equal(received[1].messages[0].value,1);
    renderer.broadcastToIframes('refresh',[],snapshot);
    assert.equal(received[2].messages[0].value,2);
    assert.equal(calls,2);
    assert.equal(posts,4);
  } finally {
    if (original === undefined) delete global.document;
    else global.document = original;
  }
});
