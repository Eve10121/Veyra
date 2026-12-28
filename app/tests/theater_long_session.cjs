'use strict';
const assert = require('node:assert/strict');

// Runs in the temporary test page. Only the model and persistence are simulated.
async function setup(initialSize=121) {
  const T = window.VeyraTheater;
  const wait = ms=>new Promise(resolve=>setTimeout(resolve,ms));
  for (const file of ['macro-engine','prompt-pipeline','display-transforms','st-compat-shim','mvu-runtime','mvu-consistency','tavern-script-runner','theater-ui']) {
    await new Promise((resolve,reject)=>{
      const script = document.createElement('script');
      script.src = '/static/theater/'+file+'.js';
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }
  const card = {id:'card_stress',data:{name:'Test',extensions:{tavern_helper:{scripts:[{
    id:'listener',enabled:true,name:'listener',
    content:'eventOn("mag_variable_update_ended",(v,old)=>{v.stat_data.visits=old.stat_data.visits+1;});',
  }]}}}};
  const status = '<html><body><div id="box" style="height:60px">Loading</div><script>'+
    'setTimeout(()=>{const d=getChatMessages(getCurrentMessageId())[0].data.stat_data;'+
    'const box=document.getElementById("box");box.textContent=d.balance;box.style.height="440px";'+
    'parent.postMessage({stressBalance:d.balance},"*");},80);<\/script></body></html>';
  const variables = i=>({stat_data:{balance:1000+i,visits:0,items:Array.from({length:100},(_,j)=>({id:j,count:i+j,name:'物品'+j}))}});
  const text = '沿着街道前进，检查背包和任务记录。\n'.repeat(12);
  const messages = Array.from({length:initialSize},(_,i)=>{
    const content = i%2 ? 'continue' : text+status;
    return {id:'m'+i,role:i%2?'user':'assistant',content,swipe_id:0,swipes:[content],variables:variables(i)};
  });
  let session = {id:'sess_stress',title:'Stress',card_id:card.id,messages,chat_metadata:{variables:variables(initialSize-1)}};
  const storage = {
    listCards:async()=>[card],getConfig:async()=>({}),getSession:async()=>structuredClone(session),
    listSessions:async()=>[session],saveSession:async data=>(session=structuredClone(data),structuredClone(session)),
  };
  let ended, finished, shown, readDuringStream, readingTop, emptyStop;
  const transport = {
    async stream(req) {
      if (emptyStop) {
        await req.onDone('',true,'');
        finished=true;
        return;
      }
      req.onDelta(text,text);
      if (readDuringStream) {
        await wait(100);
        log.scrollTop=200;
        readingTop=log.scrollTop;
      }
      await wait(65);
      ended = performance.now();
      await req.onDone(text+status+'\n<UpdateVariable><JSONPatch>[{"op":"delta","path":"/balance","value":1}]</JSONPatch></UpdateVariable>',false,'');
      finished = true;
    },
    async complete(){throw Error('Unexpected model call');},
  };
  T.store={getStorage:()=>storage,getTransport:()=>transport};
  const panel=document.createElement('div');
  document.body.replaceChildren(panel);
  const controller=T.createController({panelEl:panel,setPanel:()=>{}});
  let log;
  const latest = ()=>log.querySelector('.th-row:last-child iframe.th-html-frame');
  window.addEventListener('message',e=>{
    if (e.data?.stressBalance && e.source===latest()?.contentWindow) shown=e.data.stressBalance;
  });
  async function open() {
    await controller.renderTheaterChat();
    log=panel.querySelector('#thLog');
    log.style.cssText='flex:none;height:520px;overflow-y:auto';
    await wait(600);
    log.scrollTop=log.scrollHeight;
    await wait(100);
  }
  await open();
  window.stress = {
    open,
    destroy:()=>controller.destroyRunners(),
    counts:()=>[session.messages.length,log.querySelectorAll('.th-row').length,log.querySelectorAll('iframe.th-html-frame').length,document.querySelectorAll('iframe.th-script-runner').length],
    async stopAndExpand() {
      emptyStop=true;
      panel.querySelector('#send_textarea').value='empty stop';
      panel.querySelector('#thSend').click();
      for (let i=0;!finished && i<200;i++) await wait(30);
      if (!finished) throw Error('empty stop timeout');
      const before=this.counts();
      const bar=log.querySelector('.th-lazy-bar');
      const start=Number(bar.dataset.lazyStart);
      bar.querySelector('[data-act="load-all-floors"]').click();
      await wait(500);
      const rows=Array.from(log.querySelectorAll(':scope > .th-row'));
      return [before,start,this.counts(),!log.querySelector('.th-lazy-bar'),
        rows.every((r,i)=>Number(r.dataset.idx)===i && session.messages[i].id===r.dataset.msgId)];
    },
    async review() {
      const menu=panel.querySelector('#thToolsPop'), btn=panel.querySelector('#thToolsBtn');
      btn.click();
      if (menu.hidden) throw Error('menu did not open');
      document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
      if (!menu.hidden) throw Error('Escape did not close menu');
      btn.click();
      document.body.click();
      if (!menu.hidden) throw Error('outside click did not close menu');
      const last=latest();
      const first=log.querySelector('.th-row');
      log.scrollTop=0;
      await wait(100);
      const top=first.getBoundingClientRect().top;
      log.querySelector('[data-act="load-more-floors"]').click();
      await wait(800);
      const drift=Math.round(first.getBoundingClientRect().top-top);
      if (last!==latest() || Math.abs(drift)>2) throw Error('history moved '+drift);
      panel.querySelector('#thScrollBottom').click();
      await wait(80);
      return this.counts();
    },
    async turn(n,limit=24,reading=false) {
      const previous=latest();
      readDuringStream=reading;
      shown=ended=finished=null;
      panel.querySelector('#send_textarea').value='continue '+n;
      const startedAt=performance.now();
      let last=startedAt, stall=0, ready=0;
      panel.querySelector('#thSend').click();
      while (performance.now()-startedAt<12000) {
        await new Promise(requestAnimationFrame);
        const now=performance.now();
        stall=Math.max(stall,now-last);
        last=now;
        if (finished && shown && latest()?.offsetHeight>=440) {
          ready=now;
          break;
        }
      }
      await wait(160);
      const msg=session.messages.at(-1), data=msg.variables?.stat_data;
      const result={n,elapsed:Math.round(ready-ended),stall:Math.round(stall),
        gap:Math.round(log.scrollHeight-log.clientHeight-log.scrollTop),button:!panel.querySelector('#thScrollBottom').hidden,
        balance:data?.balance,visits:data?.visits,shown,status:msg.extra?.mvuRuns?.[0]?.status};
      if (!ready) throw Error('Timeout '+JSON.stringify({...result,finished,height:latest()?.offsetHeight,counts:window.stress.counts(),tail:log.innerText.slice(-180)}));
      if (reading) {
        if (!result.button || Math.abs(log.scrollTop-readingTop)>2) throw Error('reading displaced '+log.scrollTop+' vs '+readingTop);
        panel.querySelector('#thScrollBottom').click();
        await wait(100);
        if (log.scrollHeight-log.scrollTop-log.clientHeight>2) throw Error('not pinned after return');
      }
      const rows=Array.from(log.querySelectorAll(':scope > .th-row'));
      const start=session.messages.length-limit;
      if (!previous?.isConnected || rows.length!==limit || !rows.every((r,i)=>Number(r.dataset.idx)===start+i && r.dataset.msgId===session.messages[start+i].id)
        || Number(log.querySelector('.th-lazy-bar')?.dataset.lazyStart)!==start || this.counts()[2]!==limit/2 || this.counts()[3]!==1) {
        throw Error('window mismatch '+JSON.stringify({n,counts:this.counts(),first:rows[0]?.dataset.idx,start,retained:previous?.isConnected}));
      }
      return result;
    },
  };
}

module.exports = async function stress(cdp) {
  const rounds=Number(process.env.THEATER_ROUNDS || 20);
  assert.ok(Number.isInteger(rounds) && rounds>0 && rounds<=100);
  const failures=[];
  for (const width of [390,1280]) {
    await cdp.send('Emulation.setDeviceMetricsOverride',{width,height:800,deviceScaleFactor:1,mobile:width<500});
    await cdp.send('Page.reload',{ignoreCache:true});
    await new Promise(resolve=>setTimeout(resolve,350));
    await cdp.evalJs('('+setup.toString()+')()');
    const snapshot=async n=>{
      await cdp.send('HeapProfiler.collectGarbage');
      const heap=(await cdp.send('Runtime.getHeapUsage')).usedSize;
      const dom=await cdp.send('Memory.getDOMCounters');
      console.log(width,n,heap,await cdp.evalJs('stress.counts()'),dom.documents,dom.nodes,dom.jsEventListeners);
      return dom;
    };
    await snapshot(0);
    const rows=[];
    for (let n=1;n<=rounds;n++) {
      const row=await cdp.evalJs('stress.turn('+n+')');
      rows.push(row);
      if (row.balance!==1120+n || row.visits!==n || row.status!=='settled' || row.shown!==row.balance || Math.abs(row.gap)>2 || row.button) failures.push({width,...row});
      if (n%5===0 || n===rounds) await snapshot(n);
    }
    for (const key of ['elapsed','stall']) {
      const sorted=rows.map(r=>r[key]).sort((a,b)=>a-b);
      console.log(width,key,'median/p95/max',(sorted[Math.floor((rounds-1)/2)]+sorted[Math.floor(rounds/2)])/2,sorted[Math.ceil(rounds*.95)-1],sorted.at(-1),'ms',rows.map(r=>r[key]).join(','));
    }
    const popupCount=async()=>{
      const {result}=await cdp.send('Runtime.evaluate',{
        expression:"Object.values(getEventListeners(document)).flat().filter(e=>['onDocClickClosePop','onDocKeyClosePop'].includes(e.listener.name)).length",
        includeCommandLineAPI:true,returnByValue:true,
      });
      return result.value;
    };
    let baseline;
    for (let i=1;i<=4;i++) {
      await cdp.evalJs('stress.open()');
      const dom=await snapshot('reopen'+i);
      baseline ??= dom.nodes;
      assert.equal(await popupCount(),2);
      assert.ok(dom.nodes<baseline+100,'old stage retained after reopen '+i);
    }
    await cdp.evalJs('stress.turn('+(rounds+1)+',24,true)');
    const counts=await cdp.evalJs('stress.review()');
    assert.deepEqual(counts.slice(1),[44,22,1]);
    const expanded=await cdp.evalJs('stress.turn('+(rounds+2)+',44)');
    assert.equal(expanded.balance,1120+rounds+2);
    assert.equal(expanded.shown,expanded.balance);
    await cdp.evalJs('stress.destroy()');
    assert.equal(await popupCount(),0);
  }
  assert.deepEqual(failures,[]);
  // Keep the expand-all fixture small so the stress measurement itself stays independent.
  await cdp.send('Page.reload',{ignoreCache:true});
  await new Promise(resolve=>setTimeout(resolve,350));
  await cdp.evalJs('('+setup.toString()+')(27)');
  assert.deepEqual(await cdp.evalJs('stress.stopAndExpand()'),[[28,24,12,1],4,[28,28,14,1],true,true]);
};
