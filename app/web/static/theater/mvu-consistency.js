// 只读核对已选候选的最终快照。既不执行卡片代码，也不生成补丁。
(function (root) {
  'use strict';
  const T = root.VeyraTheater = root.VeyraTheater || {};
  const vars = T.variables || (typeof require === 'function' && require('./st-compat-shim').variables);
  const own = (obj,key) => Object.prototype.hasOwnProperty.call(obj,key);
  const predicates = {
    changed: (a,b) => JSON.stringify(a) !== JSON.stringify(b),
    added: (a,b) => a === undefined && b !== undefined,
    removed: (a,b) => a !== undefined && b === undefined,
    increased: (a,b) => Number.isFinite(a) && Number.isFinite(b) && b > a,
    decreased: (a,b) => Number.isFinite(a) && Number.isFinite(b) && b < a,
    equals: (a,b,value) => b === value,
    delta: (a,b,value) => Number.isFinite(a) && Number.isFinite(b) && b - a === value,
  };

  function condition(spec) {
    const keys = vars.mvuKeys(spec?.path);
    if (!keys || keys.length > 32 || spec.path.length > 256 ||
        typeof spec.op !== 'string' || !own(predicates,spec.op)) return null;
    if (spec.op === 'equals' && !['number','string','boolean'].includes(typeof spec.value)) return null;
    if (spec.op === 'delta' && !Number.isFinite(spec.value)) return null;
    const slot=keys.indexOf('*');
    if (slot!==keys.lastIndexOf('*')) return null;
    const resolve=key=>slot<0 ? keys : keys.map((part,i)=>i===slot?key:part);
    return {
      parent:slot<0 ? null : keys.slice(0,slot), op:spec.op,
      path:key=>slot<0 ? spec.path : vars.pointer(resolve(key)),
      test:(a,b,key) => {
        const path=resolve(key);
        return predicates[spec.op](vars.lookup(a,path),vars.lookup(b,path),spec.value);
      },
    };
  }

  function rulesFor(rules,entries) {
    const specs = Array.isArray(rules) ? rules.slice(0,32) : [];
    for (const entry of entries || []) {
      if (specs.length >= 32) break;
      if (!entry || entry.enabled === false || entry.disable === true ||
          !/\[mvu_consistency\]/i.test(entry.comment || entry.name || '') ||
          typeof entry.content !== 'string' || entry.content.length > 16384) continue;
      try {
        const value = JSON.parse(entry.content);
        specs.push(...(Array.isArray(value) ? value : [value]).slice(0,32-specs.length));
      } catch (_) { /* 不把普通世界书文本作为代码或规则执行 */ }
    }
    const out = [];
    for (const spec of specs) {
      const when = condition(spec?.when);
      if (!when || !Array.isArray(spec.then) || !spec.then.length || spec.then.length > 8) continue;
      const then = spec.then.map(condition);
      const within = spec.within ?? 0;
      if (!then.every(Boolean) || !Number.isInteger(within) || within < 0 || within > 4) continue;
      if (!when.parent && then.some(c=>c.parent)) continue;
      const title = typeof spec.title === 'string' ? spec.title.slice(0,80) : spec.when.path;
      out.push({title,when,then,within});
    }
    return out;
  }

  // 顺序为本楼、前一条助手回复……。不跨过缺失快照或未提交楼层。
  function history(messages,index,before,after,partial) {
    const list = [{index,data:after,partial}];
    for (let i=index-1;i>=0 && list.length<33;i--) {
      const m = messages[i];
      if (m?.role !== 'assistant') continue;
      const swipe = m.swipe_id || 0;
      const status = m.extra?.mvuRuns?.[swipe]?.status;
      const data = m.extra?.swipeVariables?.[swipe] || m.variables;
      if (!data?.stat_data || ['blocked','failed','pending'].includes(status)) break;
      list.push({index:i,data:list.length === 1 ? before : data,partial:status==='partial'});
    }
    return list;
  }

  // 单个通配符按原始字典键绑定，后置条件不能用另一条任务的变化抵消。
  function bindings(parent,a,b) {
    if (!parent) return [null];
    const keys=new Set();
    for (const state of [a,b]) {
      const obj=vars.lookup(state,parent);
      if (obj===undefined) continue;
      if (!vars.isPlainObject(obj)) return [];
      for (const key of Object.keys(obj)) {
        if (keys.size>=256) return [];
        if (key && key.length<=128 && !/^[_$]|^(prototype|constructor)$/.test(key)) keys.add(key);
      }
    }
    return keys;
  }

  // 从快照重新计算宽限期。用户发言、切换候选和原文重试不会多算一轮。
  function checkRules(list,rules,issues,waiting) {
    for (const {title,when,then,within} of rules) {
      for (let age=0;age<=within && age+1<list.length;age++) {
        const prev = list[age+1].data, trigger = list[age].data;
        for (const key of bindings(when.parent,prev,trigger)) {
          if (!when.test(prev,trigger,key) || (when.op==='equals' && when.test(prev,prev,key))) continue;
          const missing = then.filter(check => {
            for (let i=age;i>=0;i--) {
              if (check.test(list[i+1].data,list[i].data,key)) return false;
            }
            return true;
          });
          if (!missing.length) continue;
          const info = {title, floor:list[age].index, trigger:when.path(key), paths:missing.map(c=>c.path(key))};
          if (age < within) waiting.push({...info,remaining:within-age});
          else issues.push({...info,kind:'rule'});
        }
      }
    }
  }

  // 未声明规则的卡：只认单笔队列清空且同级编号列表仍保留唯一编号的变化。
  function consumed(a,b,path,idKey,receiptKey) {
    const queue = vars.lookup(a,path), end = vars.lookup(b,path);
    if (!Array.isArray(queue) || queue.length !== 1 || !Array.isArray(end) || end.length) return null;
    const row = queue[0];
    if (!vars.isPlainObject(row) || !own(row,idKey)) return null;
    const id = row[idKey], receipts = path.slice(0,-1).concat(receiptKey);
    if (typeof id !== 'string' || !id) return null;
    for (const state of [a,b]) {
      const ids = vars.lookup(state,receipts);
      if (!Array.isArray(ids) || ids.length>512 || ids.filter(x=>x===id).length !== 1) return null;
    }
    return row;
  }

  function candidates(a,b) {
    const result=[];
    const complete=vars.visitMvuTargets(a,(path,value)=>{
      if (!Array.isArray(value) || value.length!==1 || !vars.isPlainObject(value[0])) return;
      const end=vars.lookup(b,path);
      if (!Array.isArray(end) || end.length || path.length<3 || path.some(k=>/^\d+$/.test(k))) return;
      const parent=vars.lookup(a,path.slice(0,-1));
      const ids=Object.keys(value[0]).filter(k=>typeof value[0][k]==='string');
      if (ids.length>32 || Object.keys(parent).length>128) return;
      for (const key of Object.keys(parent)) {
        if (key===path.at(-1) || !Array.isArray(parent[key])) continue;
        for (const idKey of ids) {
          const row=consumed(a,b,path,idKey,key);
          if (row) result.push({path,idKey,key,row});
          if (result.length>1) return false;
        }
      }
    });
    return complete && result.length===1 ? result[0] : null;
  }

  function learn(list,{path,idKey,key,row}) {
    let match;
    for (let i=1;i+1<list.length;i++) {
      if (list[i].partial || list[i+1].partial) continue;
      const a=list[i+1].data, b=list[i].data;
      const old=consumed(a,b,path,idKey,key);
      if (!old || old[idKey]===row[idKey]) continue;
      const amounts=Object.keys(old).filter(k=>Number.isSafeInteger(old[k]) && old[k]>0 &&
        own(row,k) && Number.isSafeInteger(row[k]) && row[k]>0);
      if (!amounts.length || amounts.length>16) return null;
      let found;
      const complete=vars.visitMvuTargets(b,(keys,n)=>{
        if (!Number.isSafeInteger(n) || keys[1]===path[1] || keys.some(k=>/^[_$]|^\d+$/.test(k))) return;
        const prev=vars.lookup(a,keys);
        if (!Number.isSafeInteger(prev)) return;
        for (const field of amounts) if (n-prev===old[field]) {
          if (found) return false;
          found={field,dest:vars.pointer(keys),keys,sample:list[i].index};
        }
      });
      if (!complete || !found || (match && (match.dest!==found.dest || match.field!==found.field))) return null;
      match=found;
    }
    return match;
  }

  function checkLedger(list,issues) {
    if (list.length<4 || list[0].partial || list[1].partial) return;
    const a=list[1].data, b=list[0].data;
    const item=candidates(a,b);
    if (!item) return;
    const model=learn(list,item);
    if (!model) return;
    const prev=vars.lookup(a,model.keys), next=vars.lookup(b,model.keys);
    if (!Number.isSafeInteger(prev) || !Number.isSafeInteger(next)) return;
    const amount=item.row[model.field], actual=next-prev;
    if (actual!==0 && actual!==amount*2) return;
    issues.push({kind:actual===0?'missing':'double',path:model.dest,amount,actual,sample:model.sample});
  }

  function check({messages,index,before,after,entries,rules,partial}) {
    const issues=[], waiting=[];
    if (!before?.stat_data || !after?.stat_data) return;
    const list=history(messages,index,before,after,partial);
    checkRules(list,rulesFor(rules,entries),issues,waiting);
    checkLedger(list,issues);
    if (issues.length || waiting.length) return {issues:issues.slice(0,12),waiting:waiting.slice(0,32)};
  }
  T.mvuConsistency = {check};
  if (typeof module==='object' && module.exports) module.exports=T.mvuConsistency;
})(typeof globalThis!=='undefined'?globalThis:this);
