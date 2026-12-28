'use strict';

// 临时 Chromium 中使用实际 IndexedDB 和 Web Crypto。旧存储只提供虚构值，不往磁盘写明文。
module.exports = async function verifyOfflineCredentials() {
  const offline = window.VeyraTheater.offline;
  const storage = offline.createIndexedDbStorage();
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const legacy = new Map([[offline.PREF_API_KEY,'stale'], ['veyra_theater_mvu_api_key','mvu-test-6789']]);
  const prefs = new Map([[offline.PREF_API_KEY,'main-test-1234']]);
  const original = Object.getOwnPropertyDescriptor(window,'localStorage');
  const originalAdd = IDBObjectStore.prototype.add;
  const previousCap = window.Capacitor;
  await storage.getConfig(); // 由生产代码创建数据库和表
  const db = await new Promise((resolve,reject)=>{
    const req = indexedDB.open(offline.DB_NAME);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  const records = () => new Promise((resolve,reject)=>{
    const req = db.transaction('meta').objectStore('meta').getAll();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  let unsafeWrites = 0;
  try {
    Object.defineProperty(window,'localStorage',{configurable:true,value:{
      getItem:k=>legacy.get(k) ?? null,removeItem:k=>legacy.delete(k),setItem:()=>{unsafeWrites++;},
    }});
    let canRemove = false;
    const plugins = {Preferences:{
      get:async ({key})=>({value:prefs.get(key) ?? null}),
      remove:async ({key})=>{
        if (!canRemove && prefs.has(key)) throw Error('Test cleanup failure');
        prefs.delete(key);
      },
      set:async ()=>{unsafeWrites++;},
    }};
    window.Capacitor = {Plugins:plugins};
    IDBObjectStore.prototype.add = function () { throw Error('Test write failure'); };
    const failed = await storage.getConfig();
    check(failed.api_key_error && failed.mvu_api_key_error && prefs.size===1 && legacy.size===2,
      'failed migration must preserve both legacy sources');
    IDBObjectStore.prototype.add = originalAdd;
    const [first,second] = await Promise.all([storage.getConfig(),storage.getConfig()]);
    for (const config of [first,second]) {
      check(config.api_key_masked==='main…1234' && config.mvu_api_key_masked==='mvu-…6789','legacy precedence and concurrent migration');
    }
    check(first.api_key_error && prefs.size===1,'cleanup failure is visible');
    canRemove = true;
    check(!(await storage.getConfig()).api_key_error,'retry cleanup after migration');
    check(!prefs.size && !legacy.size,'legacy cleanup');
    const initial = await records();
    check(initial.length===2 && initial.every(r=>r.kind==='web' && r.wrappingKey.extractable===false &&
      r.ciphertext instanceof ArrayBuffer && r.iv.length===12),'encrypted web records');
    const saved = await storage.saveConfig({api_key:'next-test-1111', mvu_api_key:'', model:'test'});
    check(saved.api_key_masked==='next…1111' && saved.mvu_api_key_masked==='mvu-…6789','independent replacement');
    check(!JSON.stringify(await records()).includes('next-test-1111') && !('api_key' in saved),'no raw values in config');
    const cleared = await storage.saveConfig({mvu_api_key:'__CLEAR__'});
    check(cleared.has_api_key && !cleared.has_mvu_api_key,'independent clear');

    window.Capacitor.getPlatform=()=>'android';
    let rejected=false;
    try { await storage.saveConfig({api_key:'change-test-3333',model:'should-not-save'}); }
    catch (_) { rejected=true; }
    check(rejected && (await storage.getConfig()).model==='test','missing native plugin must fail closed');
    const vault = new Map();
    plugins.TheaterSecrets = {
      seal:async ({slot,value})=>{
        const ciphertext='fixture-'+vault.size;
        vault.set(ciphertext,{slot,value});
        return {iv:'fixture',ciphertext};
      },
      open:async ({slot,ciphertext})=>{
        const item=vault.get(ciphertext);
        if (!item || item.slot!==slot) throw Error('unavailable');
        return {value:item.value};
      },
    };
    const native=await storage.saveConfig({api_key:'phone-test-2222',mvu_api_key:'extra-test-3333'});
    check(native.api_key_masked==='phon…2222' && native.mvu_api_key_masked==='extr…3333','native bridge round trip');
    const rows=await records();
    check(rows.filter(r=>r.kind==='android').length===2 && !JSON.stringify(rows).includes('-test-'),'ciphertext only');
    vault.clear();
    const lost=await storage.getConfig();
    check(!lost.has_api_key && lost.api_key_error && !lost.has_mvu_api_key && lost.mvu_api_key_error,'unavailable credential recovery');
    const reset=await storage.saveConfig({api_key:'reset-test-4444',mvu_api_key:'__CLEAR__'});
    check(reset.api_key_masked==='rese…4444' && !reset.mvu_api_key_error && !unsafeWrites,'re-entry and no plaintext fallback');
  } finally {
    db.close();
    IDBObjectStore.prototype.add = originalAdd;
    Object.defineProperty(window,'localStorage',original);
    window.Capacitor = previousCap;
  }
};
