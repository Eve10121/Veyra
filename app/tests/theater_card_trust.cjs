'use strict';

// The real JSON parser and controller run in a temporary browser profile with in-memory storage.
module.exports = async function verifyImportTrust(offlineMode) {
  const T = window.VeyraTheater;
  const cards = [];
  const storage = {
    getConfig: async()=>({}), listCards: async()=>cards.slice(), listSessions: async()=>[],
    saveCard: async card=>{
      const saved = {...structuredClone(card), id:'import-'+cards.length};
      cards.push(saved);
      return saved;
    },
    saveSession: async session=>({...session,id:'test-session'}),
  };
  const previous = T.store;
  T.store = {getStorage:()=>storage};
  const panelEl = document.createElement('div');
  document.body.replaceChildren(panelEl);
  const controller = T.createController({panelEl,offlineMode,setPanel:()=>{}});
  const data = (...files)=>{
    const list = new DataTransfer();
    for (const file of files) list.items.add(file);
    return list;
  };
  const file = (name,id,trust=true)=>new File([JSON.stringify({
    name, extensions:{veyra_trusted:trust, custom:id}
  })],id+'.json',{type:'application/json'});
  const check = (condition,message)=>{if (!condition) throw Error(message);};
  const waitFor = async fn=>{
    for (let i=0;i<100;i++) {
      if (fn()) return fn();
      await new Promise(resolve=>setTimeout(resolve,15));
    }
    throw Error('import timeout '+panelEl.innerText.slice(-160));
  };
  const choose = async (id,choice,progress)=>{
    const dialog = await waitFor(()=>document.querySelector('dialog.th-trust-dialog[open]'));
    check(cards.length===id,'saved before consent');
    check(dialog.querySelector('small').textContent===id+'.json','wrong card');
    check(dialog.innerText.includes(progress),'missing file number');
    check(dialog.querySelector('strong').children.length===0,'card name interpreted as markup');
    check(document.activeElement.dataset.choice==='isolate','default focus must preserve isolation');
    check(dialog.scrollWidth<=dialog.clientWidth && dialog.offsetWidth<=innerWidth,'dialog overflow');
    if (choice) dialog.querySelector('[data-choice="'+choice+'"]').click();
    else dialog.close();
  };
  try {
    await controller.renderTheaterChat();
    const quick = document.getElementById('thQuickFile');
    quick.files = data(file('<b>Test</b>',0)).files;
    const first = quick.onchange();
    await choose(0,'isolate','导入角色卡');
    await first;
    await controller.renderTheaterCards();
    const input = document.getElementById('thCardFile');
    input.files = data(file('<b>Test</b>',1,false),file('Second',2)).files;
    const batch = input.onchange();
    await choose(1,'trust','1 / 2');
    await choose(2,null,'2 / 2');
    await batch;
    const drop = document.getElementById('thDropzone');
    drop.dispatchEvent(new DragEvent('drop',{dataTransfer:data(new File(['{}'],'bad.json'),file('Third',3))}));
    await choose(3,'isolate','2 / 2');
    await waitFor(()=>!drop.isConnected);
    check(!document.querySelector('.th-trust-dialog'),'dialog leaked');
    check(cards.every((card,i)=>card.data.extensions.custom===i),'extensions lost');
    document.querySelector('[data-card-act="edit"][data-id="import-1"]').click();
    const toggle = document.getElementById('thEdTrusted');
    check(toggle.checked && toggle.compareDocumentPosition(document.getElementById('thEdDesc')) & Node.DOCUMENT_POSITION_FOLLOWING,
      'editor must expose saved trust above description');
    return cards.map(card=>card.data.extensions.veyra_trusted);
  } finally {
    controller.destroyRunners();
    T.store = previous;
  }
};
