'use strict';

// Run the real controller through streaming, final status frame resize, and a fresh session load.
module.exports = async function verifyReplyText(offlineMode) {
  const T = window.VeyraTheater;
  const rule = (findRegex,replaceString)=>({findRegex,replaceString,placement:[2],markdownOnly:true});
  const card={id:'reply-card',data:{name:'Test',extensions:{regex_scripts:[
    rule('([\\s\\S]*)\\[OS\\]([\\s\\S]*)','$1[OS]$2\n'),
    rule('/([\\s\\S]*)<\\/(think_?fox~?)>/','<details><summary>思考</summary>$1</details>'),
    rule('/<UpdateVariable>(.*?)<\\/UpdateVariable>/s','<details><summary>变量</summary>$1</details>'),
    rule('<StatusPlaceHolderImpl/>','<div style="height:173px">面板</div>'),
  ]}}};
  const story='<content>开门。[OS]<div class="note">纸条</div>关门。</content>';
  const reply=story+'<think_fox~>内部记录</think_fox~>'+
    '<UpdateVariable><JSONPatch>[{"op":"replace","path":"/count","value":2}]</JSONPatch></UpdateVariable><StatusPlaceHolderImpl/>';
  const vars={stat_data:{count:1}};
  let session={id:'reply-session',card_id:card.id,title:'test',chat_metadata:{variables:vars},
    messages:[{id:'m0',role:'assistant',content:'opening',variables:vars}]};
  const storage={
    listCards:async()=>[card],getConfig:async()=>({}),listSessions:async()=>[session],
    getSession:async()=>structuredClone(session),
    saveSession:async data=>{session=structuredClone(data);return structuredClone(data);},
  };
  const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const panelEl=document.createElement('div');
  panelEl.style.height='720px';
  document.body.replaceChildren(panelEl);
  const body=()=>panelEl.querySelector('.th-row[data-idx="2"] .th-bubble-body');
  let streamed=false;
  const transport={async stream(req){
    req.onDelta(story,story);
    await delay(120);
    streamed=!!body()?.textContent.includes('纸条');
    await req.onDone(reply,false,'');
  }};
  const previous=T.store;
  T.store={getStorage:()=>storage,getTransport:()=>transport};
  const open=()=>T.createController({panelEl,offlineMode,setPanel:()=>{}});
  let ctrl=open();
  async function inspect(){
    for (let i=0;i<100;i++) {
      const frames=body()?.querySelectorAll('iframe.th-html-frame');
      if (frames?.length===3 && frames[2].style.height==='173px') break;
      await delay(25);
    }
    const row=body();
    const text=row?.innerText || '';
    const frames=row?.querySelectorAll('iframe.th-html-frame');
    return [text.split('纸条').length-1,text.includes('开门。'),text.includes('关门。'),
      /内部记录|JSONPatch|StatusPlaceHolderImpl/.test(text),frames?.length,frames?.[2]?.style.height];
  }
  try {
    await ctrl.renderTheaterChat();
    panelEl.querySelector('#send_textarea').value='continue';
    panelEl.querySelector('#thSend').click();
    const final=await inspect();
    ctrl.destroyRunners();
    ctrl=open();
    await ctrl.renderTheaterChat();
    const reopened=await inspect();
    return [streamed,final,reopened,session.messages[2]?.content===reply,session.messages[2]?.variables?.stat_data?.count];
  } finally {
    ctrl.destroyRunners();
    T.store=previous;
  }
};
