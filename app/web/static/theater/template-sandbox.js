// 剧场 S2 安全 EJS 模板沙盒运行器（零外部依赖，PC 与手机离线端共用）。
//
// 安全边界：
// 1. 绝不在主页面调用 eval 或 new Function；所有模板代码只在独立隔离沙盒执行：
//    - 浏览器端：独立 Blob Web Worker（屏蔽 fetch/XHR/WebSocket/importScripts/indexedDB/caches，无 DOM/Cookie/localStorage）；
//      单条模板硬超时 200ms，超时立即 worker.terminate() 强杀死循环，绝不卡死主线程。
//    - Node 测试端：在可终止的独立线程中为每条模板创建隔离 VM，不传入宿主 API。
// 2. 最小白名单上下文：仅暴露 getvar、setvar、char、user、lastMessageId、lastMessage、
//    lastUserMessage、lastCharMessage、is_group、messages、chat、chat_metadata、variables、
//    受控纯计算 lodash 子集 (_)、只读 getwi/getWorldInfo 和 TavernHelper.getVariables。
// 3. 变更显式回写：setvar 仅写入本次请求的临时变量副本，绝不污染存档；dryRun 严格零副作用。
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.templateSandbox = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  const DEFAULT_TIMEOUT_MS = 200;
  const MAX_TIMEOUT_MS = 2000;
  const MAX_TEMPLATE_CHARS = 256 * 1024;
  const MAX_OUTPUT_CHARS = 512 * 1024;
  // Reviewed independent library revisions. No card names or field rules in the evaluator.
  const reviewedLibraries = new Set(['d273ea6fe8d0aad6ea259d65873bee53b6040a17493e478b7185d27effd8e0ac']);
  async function libraryKey(cardId, script) {
    if (!cardId || !script?.id || !script.content || !root.crypto?.subtle) return '';
    const bytes = new TextEncoder().encode(script.content.trim().replace(/\r\n?/g, '\n'));
    const digest = new Uint8Array(await root.crypto.subtle.digest('SHA-256', bytes));
    return 'veyra.ejs.lib.' + JSON.stringify([cardId, script.id]) + ':' +
      Array.from(digest, b => b.toString(16).padStart(2, '0')).join('');
  }

  function libraryEnabled(key, store) {
    if (!key) return false;
    let choice;
    try { choice = (store === undefined && typeof window !== 'undefined' ? root.localStorage : store)?.getItem(key); } catch (_) {}
    return choice == null ? reviewedLibraries.has(key.slice(-64)) : choice === '1';
  }

  async function cardLibraries(card, store) {
    if (card?.data?.extensions?.veyra_trusted !== true) return [];
    const vars = root.VeyraTheater?.variables ||
      (typeof module === 'object' && module.exports ? require('./st-compat-shim.js').variables : null);
    const scripts = vars?.parseTavernHelperExtension(card)?.scripts || [];
    const libs = [];
    for (const sc of scripts) {
      if (!sc.enabled || !sc.content || sc.content.length > MAX_TEMPLATE_CHARS) continue;
      const key = await libraryKey(card.id, sc);
      if (libraryEnabled(key, store)) libs.push({id:sc.id, source:sc.content});
    }
    return libs;
  }

  // Serialize one snapshot per request. Keep original IDs even for hidden messages.
  function messageRows(messages, user, char) {
    return (messages || []).map((raw, i) => {
      const m = raw || {};
      const role = m.role || 'assistant';
      const swipes = m.swipes?.length && Array.isArray(m.swipes) ? m.swipes.map(String) : [String(m.content ?? m.message ?? '')];
      const swipe_id = Math.max(0, Math.min(swipes.length - 1, Math.trunc(Number(m.swipe_id)) || 0));
      const extra = m.extra || {};
      const swipes_data = swipes.map((_, n) => m.swipes_data?.[n] ?? extra.swipeVariables?.[n] ??
        (n === swipe_id ? m.variables ?? m.data ?? extra.variables : null) ?? {});
      const { swipeVariables, variables, mvuBase, ...info } = extra;
      return {
        message_id: i, role, name: String(m.name || (role === 'user' ? user : char) || ''),
        is_hidden: !!(m.is_hidden || m.hidden || m.is_system || extra.bbs_hidden || extra.is_hidden),
        swipe_id, swipes, swipes_data, extra:info, swipes_info:m.swipes_info || m.swipe_info || [],
        message: swipes[swipe_id], content: swipes[swipe_id],
      };
    });
  }

  // These functions also run inside the generated Worker / Node VM.
  function createReader(rows, clone) {
    return function getChatMessages(range, options = {}) {
      if (!rows.length) return [];
      const expression = String(range ?? '0--1').trim().replace(/\{\{\s*lastMessageId\s*\}\}/gi, String(rows.length - 1));
      const match = /^(-?\d+)(?:\s*-\s*(-?\d+))?$/.exec(expression);
      if (!match) return [];
      const clamp = n => Math.max(0, Math.min(rows.length - 1, n < 0 ? rows.length + n : n));
      const a = clamp(Number(match[1])), b = clamp(Number(match[2] ?? match[1]));
      const result = [];
      for (let i = Math.min(a,b); i <= Math.max(a,b); i++) {
        const row = rows[i];
        if (options.role && options.role !== 'all' && row.role !== options.role) continue;
        if (options.hide_state && options.hide_state !== 'all' && (options.hide_state === 'hidden') !== row.is_hidden) continue;
        const {message_id, name, role, is_hidden, swipe_id, swipes, swipes_data, swipes_info} = row;
        const item = {message_id, name, role, is_hidden, swipe_id, swipes, swipes_data};
        if (options.include_swipes) item.swipes_info = swipes.map((_, n) => swipes_info[n] || (n === swipe_id ? row.extra : {}));
        else Object.assign(item, {message:row.message, content:row.message, data:swipes_data[swipe_id], extra:swipes_info[swipe_id] || row.extra});
        result.push(clone(item));
      }
      return result;
    };
  }

  function createWorldInfoReader(ctx, missing) {
    return async function getwi(book, title) {
      if (title == null || (typeof title === 'object' && !(title instanceof RegExp))) {
        title = book;
        book = null;
      }
      const name = String(book ?? '').trim();
      if (typeof title === 'string') title = title.trim();
      if (title == null || title === '') return '';
      for (const source of ctx.worldbooks) {
        if (name && source.name !== name) continue;
        const hit = source.entries.find(entry => {
          if (typeof title === 'number') return Number(entry.uid) === title;
          if (title instanceof RegExp) return entry.title.search(title) >= 0;
          return entry.title === title;
        });
        if (hit) {
          // Substitute the current names only on demand. Never execute the entry as another script.
          return hit.content.replace(/\{\{\s*(user|char)\s*\}\}/gi, (_, key) => ctx[key.toLowerCase()]);
        }
      }
      missing.add('getwi:' + (name ? name + '/' : '') + String(title));
      return '';
    };
  }

  function loadLibraries(libraries, helper, lodash, missing) {
    if (!libraries?.length) return undefined;
    const scope = new Proxy(Object.create(null), {
      get(target, key) {
        if (typeof key === 'string' && !(key in target) && missing.size < 32) missing.add(key.slice(0, 96));
        return target[key];
      }
    });
    scope.top = scope.parent = scope.window = scope;
    scope.TavernHelper = helper;
    scope.initializeGlobal = (name, value) => {
      if (typeof name !== 'string' || !name || (name in scope && scope[name] !== value)) throw Error('共用脚本注册名冲突');
      scope[name] = value;
    };
    for (const lib of libraries) {
      try {
        const previous = new Map(Object.entries(scope));
        const init = new Function('window','parent','top','globalThis','initializeGlobal','TavernHelper','_', '"use strict";\n' + lib.source);
        init(scope,scope,scope,scope,scope.initializeGlobal,helper,lodash);
        for (const [key, value] of previous) {
          if (scope[key] !== value) throw Error('共用脚本覆盖已有注册名 ' + key);
        }
      } catch (err) {
        throw Error('EJS 共用脚本 ' + lib.id + ' 初始化失败 ' + err.message);
      }
    }
    return scope;
  }


  function hasEjsSyntax(text) {
    if (typeof text !== 'string' || !text) return false;
    return text.includes('<%') && /<%[\s\S]*?%>/.test(text);
  }

  /**
   * 纯 JS EJS 编译器：将模板文本编译为一段 JS 函数体字符串（仅拼接源码，不在主页面执行）。
   * 支持：<% %>、<%_ _%>、<%= %>、<%- %>、<%# %>、-%>、<%%、%%>。
   */
  function compileEjsToBody(template) {
    const src = String(template || '');
    const parts = ['var __out = []; function __push(v) { if (v !== undefined && v !== null) __out.push(String(v)); }'];
    let i = 0;
    const len = src.length;
    let stripNextLeadingWs = false;
    let trimNextNewline = false;

    function emitLiteral(rawText) {
      let chunk = rawText;
      if (stripNextLeadingWs) {
        // _%> 吞掉紧随其后的行尾空白与至多一个换行
        chunk = chunk.replace(/^[ \t]*(?:\r?\n)?/, '');
        stripNextLeadingWs = false;
      } else if (trimNextNewline) {
        // -%> 吞掉紧随其后的单个换行
        chunk = chunk.replace(/^\r?\n/, '');
        trimNextNewline = false;
      }
      if (chunk) {
        parts.push(`__out.push(${JSON.stringify(chunk)});`);
      }
    }

    function slurpTrailingLineSpaces() {
      // <%_ 吞掉同一行标签前的纯水平空白
      for (let k = parts.length - 1; k >= 1; k -= 1) {
        const m = parts[k].match(/^__out\.push\(([\s\S]+)\);$/);
        if (!m) break;
        try {
          const prevStr = JSON.parse(m[1]);
          const trimmed = prevStr.replace(/[ \t]+$/, '');
          if (trimmed !== prevStr) {
            parts[k] = trimmed ? `__out.push(${JSON.stringify(trimmed)});` : '';
          }
          if (trimmed.length > 0) break;
        } catch (_) {
          break;
        }
      }
    }

    while (i < len) {
      const openIdx = src.indexOf('<%', i);
      if (openIdx < 0) {
        emitLiteral(src.slice(i));
        break;
      }
      if (openIdx > i) {
        emitLiteral(src.slice(i, openIdx));
      }
      // 字面量 <%%
      if (src.slice(openIdx, openIdx + 3) === '<%%') {
        emitLiteral('<%');
        i = openIdx + 3;
        continue;
      }

      const tagChar = src[openIdx + 2] || '';
      let mode = 'script';
      let codeStart = openIdx + 2;
      if (tagChar === '_') {
        mode = 'slurp';
        codeStart = openIdx + 3;
        slurpTrailingLineSpaces();
      } else if (tagChar === '=') {
        mode = 'escape';
        codeStart = openIdx + 3;
      } else if (tagChar === '-') {
        mode = 'raw';
        codeStart = openIdx + 3;
      } else if (tagChar === '#') {
        mode = 'comment';
        codeStart = openIdx + 3;
      }

      // 查找闭合 %>（对齐官方 ejs.js 词法：遇首个非 %%> 的 %> 即闭合，不被注释或正则里的引号误吞）
      let closeIdx = -1;
      let searchFrom = codeStart;
      while (searchFrom < len) {
        const hit = src.indexOf('%>', searchFrom);
        if (hit < 0) break;
        if (hit > codeStart && src[hit - 1] === '%') {
          searchFrom = hit + 2;
          continue;
        }
        closeIdx = hit;
        break;
      }

      if (closeIdx < 0) {
        // 未闭合标签：退回原文保留
        emitLiteral(src.slice(openIdx));
        break;
      }

      let codeEnd = closeIdx;
      const beforeClose = closeIdx > codeStart ? src[closeIdx - 1] : '';
      if (beforeClose === '_') {
        codeEnd -= 1;
        stripNextLeadingWs = true;
      } else if (beforeClose === '-') {
        codeEnd -= 1;
        trimNextNewline = true;
      }

      const code = src.slice(codeStart, codeEnd).replace(/%%>/g, '%>');
      if (mode === 'escape') {
        parts.push(`__out.push(__esc(${code.trim()}));`);
      } else if (mode === 'raw') {
        parts.push(`__push(${code.trim()});`);
      } else if (mode === 'script' || mode === 'slurp') {
        if (code.trim()) parts.push(code);
      }
      i = closeIdx + 2;
    }

    parts.push('return __out.join("");');
    return parts.filter(Boolean).join('\n');
  }

  /**
   * 生成沙盒内运行的纯 JS 运行时代码（同时供浏览器 Worker 与 Node vm 使用）。
   * 不含任何外部依赖；严格限定白名单 API，屏蔽网络/存储/脚本加载全局量。
   */
  function buildSandboxRuntimeSource() {
    return `
      'use strict';
      ${createReader.toString()}
      ${createWorldInfoReader.toString()}
      ${loadLibraries.toString()}
      function __clone(v) {
        if (v === null || typeof v !== 'object') return v;
        try { return JSON.parse(JSON.stringify(v)); } catch (_) { return v; }
      }
      function __esc(v) {
        if (v === undefined || v === null) return '';
        return String(v)
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;')
          .replace(/'/g, '&#39;');
      }
      function __splitPath(path) {
        if (Array.isArray(path)) return path.map(String);
        const raw = String(path || '').trim();
        if (!raw) return [];
        const out = [];
        let buf = '';
        let i = 0;
        while (i < raw.length) {
          const ch = raw[i];
          if (ch === '.') {
            if (buf) { out.push(buf); buf = ''; }
            i += 1;
          } else if (ch === '[') {
            if (buf) { out.push(buf); buf = ''; }
            const end = raw.indexOf(']', i + 1);
            if (end < 0) { buf += raw.slice(i); break; }
            let key = raw.slice(i + 1, end).trim();
            if ((key.startsWith('"') && key.endsWith('"')) || (key.startsWith("'") && key.endsWith("'"))) {
              key = key.slice(1, -1);
            }
            if (key !== '') out.push(key);
            i = end + 1;
          } else {
            buf += ch;
            i += 1;
          }
        }
        if (buf) out.push(buf);
        return out;
      }
      function __isUnsafeKey(k) {
        return k === '__proto__' || k === 'constructor' || k === 'prototype';
      }
      function __getPath(obj, path, defVal) {
        if (!obj || typeof obj !== 'object') return defVal;
        const raw = String(path || '');
        if (Object.prototype.hasOwnProperty.call(obj, raw)) return obj[raw];
        const parts = __splitPath(path);
        if (!parts.length) return defVal;
        let cur = obj;
        for (let i = 0; i < parts.length; i += 1) {
          const k = parts[i];
          if (__isUnsafeKey(k) || cur === null || cur === undefined || typeof cur !== 'object') return defVal;
          if (!Object.prototype.hasOwnProperty.call(cur, k)) return defVal;
          cur = cur[k];
        }
        return cur === undefined ? defVal : cur;
      }
      function __setPath(obj, path, val) {
        if (!obj || typeof obj !== 'object') return obj;
        const parts = __splitPath(path);
        if (!parts.length) return obj;
        let cur = obj;
        for (let i = 0; i < parts.length - 1; i += 1) {
          const k = parts[i];
          if (__isUnsafeKey(k)) return obj;
          if (!cur[k] || typeof cur[k] !== 'object') cur[k] = {};
          cur = cur[k];
        }
        const last = parts[parts.length - 1];
        if (!__isUnsafeKey(last)) cur[last] = val;
        return obj;
      }
      function __hasPath(obj, path) {
        return __getPath(obj, path, '__VEYRA_MISSING__') !== '__VEYRA_MISSING__';
      }
      function __isPlain(v) {
        return Boolean(v && typeof v === 'object' && !Array.isArray(v));
      }
      function __merge(dst, src) {
        if (!__isPlain(dst) || !__isPlain(src)) return dst;
        for (const k of Object.keys(src)) {
          if (__isUnsafeKey(k)) continue;
          if (__isPlain(dst[k]) && __isPlain(src[k])) __merge(dst[k], src[k]);
          else dst[k] = __clone(src[k]);
        }
        return dst;
      }
      const __lodash = {
        get: __getPath,
        set: __setPath,
        has: __hasPath,
        cloneDeep: __clone,
        isPlainObject: __isPlain,
        isArray: Array.isArray,
        isObject(v) { return v !== null && (typeof v === 'object' || typeof v === 'function'); },
        isString(v) { return typeof v === 'string'; },
        isNumber(v) { return typeof v === 'number'; },
        isBoolean(v) { return typeof v === 'boolean'; },
        isNil(v) { return v === null || v === undefined; },
        size(v) {
          if (v === null || v === undefined) return 0;
          if (typeof v === 'string' || Array.isArray(v)) return v.length;
          if (typeof v === 'object') return Object.keys(v).length;
          return 0;
        },
        keys(v) { return v && typeof v === 'object' ? Object.keys(v) : []; },
        values(v) { return v && typeof v === 'object' ? Object.values(v) : []; },
        entries(v) { return v && typeof v === 'object' ? Object.entries(v) : []; },
        isEmpty(v) {
          if (v === null || v === undefined) return true;
          if (typeof v === 'string' || Array.isArray(v)) return v.length === 0;
          if (typeof v === 'object') return Object.keys(v).length === 0;
          return true;
        },
        clamp(n, lo, hi) {
          const x = Number(n);
          if (!Number.isFinite(x)) return lo;
          return Math.max(lo, Math.min(hi, x));
        },
        uniq(arr) { return Array.isArray(arr) ? Array.from(new Set(arr)) : []; },
        flatten(arr) { return Array.isArray(arr) ? arr.reduce((a, b) => a.concat(b), []) : []; },
        includes(col, val) {
          if (typeof col === 'string' || Array.isArray(col)) return col.includes(val);
          if (col && typeof col === 'object') return Object.values(col).includes(val);
          return false;
        },
        pick(obj, keys) {
          const out = {};
          if (!obj || typeof obj !== 'object') return out;
          for (const k of (Array.isArray(keys) ? keys : [])) {
            if (Object.prototype.hasOwnProperty.call(obj, k)) out[k] = obj[k];
          }
          return out;
        },
        omit(obj, keys) {
          const out = {};
          if (!obj || typeof obj !== 'object') return out;
          const drop = new Set(Array.isArray(keys) ? keys : []);
          for (const k of Object.keys(obj)) {
            if (!drop.has(k)) out[k] = obj[k];
          }
          return out;
        },
        defaultTo(v, def) { return (v === undefined || v === null || Number.isNaN(v)) ? def : v; },
        toNumber(v) { return Number(v); },
        map(col, fn) {
          const cb = typeof fn === 'function' ? fn : (typeof fn === 'string' ? (item) => __getPath(item, fn) : (x) => x);
          if (Array.isArray(col)) return col.map((v, i) => cb(v, i, col));
          if (col && typeof col === 'object') return Object.keys(col).map((k) => cb(col[k], k, col));
          return [];
        },
        filter(col, fn) {
          const cb = typeof fn === 'function' ? fn : (typeof fn === 'string' ? (item) => Boolean(__getPath(item, fn)) : Boolean);
          if (Array.isArray(col)) return col.filter((v, i) => cb(v, i, col));
          if (col && typeof col === 'object') return Object.keys(col).filter((k) => cb(col[k], k, col)).map((k) => col[k]);
          return [];
        },
        find(col, fn) {
          const cb = typeof fn === 'function' ? fn : (typeof fn === 'string' ? (item) => Boolean(__getPath(item, fn)) : Boolean);
          if (Array.isArray(col)) return col.find((v, i) => cb(v, i, col));
          if (col && typeof col === 'object') {
            for (const k of Object.keys(col)) { if (cb(col[k], k, col)) return col[k]; }
          }
          return undefined;
        },
        some(col, fn) {
          const cb = typeof fn === 'function' ? fn : Boolean;
          if (Array.isArray(col)) return col.some((v, i) => cb(v, i, col));
          if (col && typeof col === 'object') return Object.keys(col).some((k) => cb(col[k], k, col));
          return false;
        },
        every(col, fn) {
          const cb = typeof fn === 'function' ? fn : Boolean;
          if (Array.isArray(col)) return col.every((v, i) => cb(v, i, col));
          if (col && typeof col === 'object') return Object.keys(col).every((k) => cb(col[k], k, col));
          return true;
        },
        forEach(col, fn) {
          if (typeof fn !== 'function') return col;
          if (Array.isArray(col)) { col.forEach((v, i) => fn(v, i, col)); }
          else if (col && typeof col === 'object') { Object.keys(col).forEach((k) => fn(col[k], k, col)); }
          return col;
        },
        compact(arr) { return Array.isArray(arr) ? arr.filter(Boolean) : []; },
        trim(s) { return String(s === undefined || s === null ? '' : s).trim(); },
        sum(arr) { return Array.isArray(arr) ? arr.reduce((a, b) => a + (Number(b) || 0), 0) : 0; },
        sumBy(arr, fn) {
          if (!Array.isArray(arr)) return 0;
          const cb = typeof fn === 'function' ? fn : (typeof fn === 'string' ? (item) => __getPath(item, fn) : (x) => x);
          return arr.reduce((a, b) => a + (Number(cb(b)) || 0), 0);
        },
        mean(arr) { return Array.isArray(arr) && arr.length ? this.sum(arr) / arr.length : NaN; },
        min(arr) { return Array.isArray(arr) && arr.length ? Math.min(...arr.map(Number)) : undefined; },
        max(arr) { return Array.isArray(arr) && arr.length ? Math.max(...arr.map(Number)) : undefined; },
        round(n, p) { const f = Math.pow(10, Number(p) || 0); return Math.round((Number(n) || 0) * f) / f; },
        merge: __merge,
      };
      const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
      async function __runOne(compiledBody, ctx) {
        const chatVars = __clone(ctx.chatVariables || {});
        const globalVars = __clone(ctx.globalVariables || {});
        const msgVars = __clone(ctx.messageVariables || {});
        const mergedVars = Object.assign({}, globalVars, chatVars, msgVars);
        const varChanges = [];
        function getvar(path, opts) {
          const opt = (opts && typeof opts === 'object') ? opts : {};
          const defVal = Object.prototype.hasOwnProperty.call(opt, 'defaults')
            ? opt.defaults
            : (Object.prototype.hasOwnProperty.call(opt, 'default') ? opt.default : undefined);
          const scope = String(opt.scope || (typeof opts === 'string' ? opts : '')).toLowerCase();
          let store = mergedVars;
          if (scope === 'global') store = globalVars;
          else if (scope === 'chat' || scope === 'local') store = chatVars;
          else if (scope === 'message') store = msgVars;
          const val = __getPath(store, path, '__VEYRA_MISSING__');
          if (val !== '__VEYRA_MISSING__') return val;
          if (scope === 'chat' || scope === 'local') {
            const fallback = __getPath(mergedVars, path, '__VEYRA_MISSING__');
            if (fallback !== '__VEYRA_MISSING__') return fallback;
          }
          return defVal;
        }
        function setvar(path, value, opts) {
          const opt = (opts && typeof opts === 'object') ? opts : {};
          const scope = String(opt.scope || (typeof opts === 'string' ? opts : 'chat')).toLowerCase() || 'chat';
          const clonedVal = __clone(value);
          if (scope === 'global') __setPath(globalVars, path, clonedVal);
          else if (scope === 'message') __setPath(msgVars, path, clonedVal);
          else __setPath(chatVars, path, clonedVal);
          __setPath(mergedVars, path, clonedVal);
          varChanges.push({ path: String(path || ''), value: clonedVal, scope });
          return clonedVal;
        }
        function getLocalVar(path, opts) {
          const o = (opts && typeof opts === 'object') ? Object.assign({}, opts, { scope: 'local' }) : { scope: 'local' };
          return getvar(path, o);
        }
        function setLocalVar(path, value, opts) {
          const o = (opts && typeof opts === 'object') ? Object.assign({}, opts, { scope: 'local' }) : { scope: 'local' };
          return setvar(path, value, o);
        }
        function getGlobalVar(path, opts) {
          const o = (opts && typeof opts === 'object') ? Object.assign({}, opts, { scope: 'global' }) : { scope: 'global' };
          return getvar(path, o);
        }
        function setGlobalVar(path, value, opts) {
          const o = (opts && typeof opts === 'object') ? Object.assign({}, opts, { scope: 'global' }) : { scope: 'global' };
          return setvar(path, value, o);
        }
        const TavernHelper = {
          getVariables(opt) {
            const o = (opt && typeof opt === 'object') ? opt : { type: 'chat' };
            const t = String(o.type || 'chat').toLowerCase();
            if (t === 'extension' && String(o.extension_id || '') === 'mvu_settings') {
              return ctx.mvuSettings && typeof ctx.mvuSettings === 'object'
                ? Object.assign({ 更新方式: '随AI输出' }, __clone(ctx.mvuSettings))
                : { 更新方式: '随AI输出' };
            }
            if (t === 'message') {
              const rows = ctx.messages;
              if (!rows.length) return __clone(msgVars);
              const latest = o.message_id === undefined || o.message_id === 'latest';
              const id = latest ? -1 : Number(o.message_id);
              if (!Number.isInteger(id) || id < -rows.length || id >= rows.length) throw Error('消息楼层超出范围');
              const row = latest ? rows.slice().reverse().find(m => !m.is_hidden) : rows[id < 0 ? rows.length + id : id];
              return __clone(row?.swipes_data[row.swipe_id] || {});
            }
            if (t === 'global') return __clone(globalVars);
            return __clone(mergedVars);
          },
          getChatMessages: createReader(ctx.messages, __clone),
          getLastMessageId() { return Number(ctx.lastMessageId) || 0; },
        };
        const missing = new Set();
        const scope = loadLibraries(ctx.libraries, TavernHelper, __lodash, missing);
        missing.clear();
        const visible = ctx.messages.filter(m => !m.is_hidden).map(({message_id, role, name, content, message}) =>
          ({message_id, role, name, content, message}));
        const getwi = createWorldInfoReader(ctx, missing);
        const fn = new AsyncFunction(
          '__esc', 'getvar', 'setvar', 'getLocalVar', 'setLocalVar', 'getGlobalVar', 'setGlobalVar', '_', 'TavernHelper',
          'char', 'user', 'lastMessageId', 'lastMessage', 'lastUserMessage', 'lastCharMessage',
          'is_group', 'messages', 'chat', 'chat_metadata', 'variables',
          'window', 'globalThis', 'getChatMessages', 'getVariables', 'parent', 'top', 'getwi', 'getWorldInfo',
          compiledBody
        );
        const output = String(await fn(
          __esc, getvar, setvar, getLocalVar, setLocalVar, getGlobalVar, setGlobalVar, __lodash, TavernHelper,
          String(ctx.char || ''),
          String(ctx.user || ''),
          Number(ctx.lastMessageId) || 0,
          String(ctx.lastMessage || ''),
          String(ctx.lastUserMessage || ''),
          String(ctx.lastCharMessage || ''),
          Boolean(ctx.is_group),
          __clone(visible),
          __clone(visible),
          __clone(ctx.chat_metadata || {}),
          __clone(mergedVars), scope, scope || globalThis, TavernHelper.getChatMessages, TavernHelper.getVariables, scope, scope,
          getwi, getwi
        ) || '');
        return { output, varChanges, missing: Array.from(missing), chatVariables: chatVars, globalVariables: globalVars, messageVariables: msgVars };
      }
    `;
  }

  /**
   * 生成浏览器 Web Worker 源码：屏蔽网络/存储/子 Worker 全局量后再挂入 __runOne。
   */
  function buildWorkerSource() {
    return `
      (function () {
        'use strict';
        var _postMessage = self.postMessage.bind(self);
        // 屏蔽网络与持久化 API，确保模板代码无任何外联或存储读写能力
        ['fetch', 'XMLHttpRequest', 'WebSocket', 'EventSource', 'importScripts',
         'indexedDB', 'caches', 'BroadcastChannel', 'SharedWorker', 'Worker',
         'FileReaderSync', 'openDatabase', 'webkitRequestFileSystem'].forEach(function (k) {
          try { Object.defineProperty(self, k, { value: undefined, writable: false, configurable: false }); } catch (_) {}
        });
        ${buildSandboxRuntimeSource()}
        let snapshot;
        self.onmessage = async function (ev) {
          var req = ev && ev.data;
          if (!req || typeof req.id !== 'number') return;
          try {
            if (req.snapshot) snapshot = req.snapshot;
            if (snapshot) Object.assign(req.ctx, snapshot);
            var res = await __runOne(String(req.body || ''), req.ctx || {});
            _postMessage({ id: req.id, ok: true, res: res });
          } catch (err) {
            _postMessage({ id: req.id, ok: false, error: (err && err.message) ? String(err.message) : String(err) });
          }
        };
      })();
    `;
  }

  // A VM timeout alone cannot safely interrupt a loop after await. The parent owns
  // the deadline; only strings cross into each fresh Node VM, never a host callback.
  const nodeThreads = typeof module === 'object' && module.exports && typeof Worker !== 'function'
    ? require('node:worker_threads') : null;
  const workerTag = 'veyra-template-vm';
  if (nodeThreads?.workerData === workerTag) {
    const vm = require('node:vm');
    const script = new vm.Script(`${buildSandboxRuntimeSource()}
      __runOne(__body, JSON.parse(__ctx)).then(res => JSON.stringify(res));`);
    let snapshot;
    nodeThreads.parentPort.on('message', async ({ id, body, ctx, snapshot: incoming }) => {
      try {
        if (incoming) snapshot = incoming;
        const sandbox = Object.create(null);
        sandbox.__body = body;
        sandbox.__ctx = JSON.stringify({ ...ctx, ...snapshot });
        const json = await script.runInNewContext(sandbox);
        nodeThreads.parentPort.postMessage({ id, ok: true, res: JSON.parse(json) });
      } catch (err) {
        nodeThreads.parentPort.postMessage({ id, ok: false, error: String(err?.message || err) });
      }
    });
  }

  let workerReqSeq = 0;

  function disposeWorker(batch = {}) {
    if (batch.worker) {
      try { batch.worker.terminate(); } catch (_) { /* 忽略 */ }
      batch.worker = null;
    }
    if (batch.url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      try { URL.revokeObjectURL(batch.url); } catch (_) { /* 忽略 */ }
      batch.url = '';
    }
  }

  function ensureWorker(batch) {
    if (batch.worker) return batch.worker;
    if (nodeThreads) {
      batch.worker = new nodeThreads.Worker(__filename, { workerData: workerTag });
      return batch.worker;
    }
    if (typeof Worker !== 'function' || typeof Blob !== 'function' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
      return null;
    }
    const blob = new Blob([buildWorkerSource()], { type: 'application/javascript' });
    batch.url = URL.createObjectURL(blob);
    batch.worker = new Worker(batch.url);
    return batch.worker;
  }

  function runInWorker(compiledBody, ctx, timeoutMs, batch) {
    return new Promise((resolve) => {
      const worker = ensureWorker(batch);
      if (!worker) {
        resolve({ ok: false, timedOut: false, error: '当前运行环境不支持 Worker 沙盒' });
        return;
      }
      const id = ++workerReqSeq;
      let settled = false;
      const done = (payload) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        const off = nodeThreads ? 'off' : 'removeEventListener';
        worker[off]('message', onMsg);
        worker[off]('error', onErr);
        resolve(payload);
      };
      const onMsg = (ev) => {
        const d = nodeThreads ? ev : ev && ev.data;
        if (!d || d.id !== id) return;
        if (d.ok) done({ ok: true, res: d.res });
        else done({ ok: false, timedOut: false, error: d.error || 'EJS 模板执行异常' });
      };
      const onErr = (ev) => {
        disposeWorker(batch);
        done({ ok: false, timedOut: false, error: (ev && ev.message) || 'EJS 沙盒 Worker 异常' });
      };
      const timer = setTimeout(() => {
        // 硬超时：直接 terminate 杀掉死循环线程，下一次请求自动重建干净 Worker
        disposeWorker(batch);
        done({ ok: false, timedOut: true, error: `EJS 模板执行超时（>${timeoutMs}ms）` });
      }, timeoutMs);
      const on = nodeThreads ? 'on' : 'addEventListener';
      worker[on]('message', onMsg);
      worker[on]('error', onErr);
      try {
        // A request owns its worker. Transfer the immutable history and sources only once.
        const { messages, libraries, worldbooks, ...dynamic } = ctx;
        const snapshot = batch.sent === worker ? undefined : { messages, libraries, worldbooks };
        worker.postMessage({ id, body: compiledBody, ctx: dynamic, snapshot });
        batch.sent = worker;
      } catch (err) {
        disposeWorker(batch);
        done({ ok: false, timedOut: false, error: (err && err.message) || String(err) });
      }
    });
  }

  function sanitizeContext(rawCtx) {
    const c = (rawCtx && typeof rawCtx === 'object') ? rawCtx : {};
    const safeClone = (obj) => {
      if (!obj || typeof obj !== 'object') return {};
      try { return JSON.parse(JSON.stringify(obj)); } catch (_) { return {}; }
    };
    const msgs = Array.isArray(c.messages) ? messageRows(c.messages, c.user, c.char) : [];
    return {
      char: String(c.char || ''),
      user: String(c.user || ''),
      lastMessageId: Number.isFinite(Number(c.lastMessageId)) ? Number(c.lastMessageId) : Math.max(0, msgs.length - 1),
      lastMessage: String(c.lastMessage || ''),
      lastUserMessage: String(c.lastUserMessage || ''),
      lastCharMessage: String(c.lastCharMessage || ''),
      is_group: Boolean(c.is_group),
      messages: msgs,
      libraries: Array.isArray(c.libraries) ? c.libraries.map(x => ({ id: String(x.id), source: String(x.source) })) : [],
      worldbooks: Array.isArray(c.worldbooks) ? c.worldbooks : [],
      chat_metadata: safeClone(c.chat_metadata),
      chatVariables: safeClone(c.chatVariables),
      globalVariables: safeClone(c.globalVariables),
      messageVariables: safeClone(c.messageVariables),
      mvuSettings: (c.mvuSettings && typeof c.mvuSettings === 'object') ? safeClone(c.mvuSettings) : null,
    };
  }

  /**
   * 渲染单条含 EJS 语法的文本。绝不在主页面执行模板代码。
   */
  async function renderTemplate(template, rawCtx, options, batch) {
    const raw = String(template === undefined || template === null ? '' : template);
    if (!hasEjsSyntax(raw)) {
      return { ok: true, output: raw, changed: false, timedOut: false, error: '', varChanges: [] };
    }
    if (raw.length > MAX_TEMPLATE_CHARS) {
      return {
        ok: false,
        output: raw,
        changed: false,
        timedOut: false,
        error: `EJS 模板体积超过上限（${MAX_TEMPLATE_CHARS} 字符），已按原文保留`,
        varChanges: [],
      };
    }
    const opts = (options && typeof options === 'object') ? options : {};
    const timeoutMs = Math.max(20, Math.min(MAX_TIMEOUT_MS, Number(opts.timeoutMs) || DEFAULT_TIMEOUT_MS));
    const ctx = batch ? rawCtx : sanitizeContext(rawCtx);

    let compiledBody = '';
    try {
      compiledBody = compileEjsToBody(raw);
    } catch (err) {
      return {
        ok: false,
        output: raw,
        changed: false,
        timedOut: false,
        error: `EJS 编译失败：${(err && err.message) || err}`,
        varChanges: [],
      };
    }

    const owner = batch || {};
    let execRes;
    try {
      execRes = await runInWorker(compiledBody, ctx, timeoutMs, owner);
    } catch (err) {
      execRes = { ok: false, error: String(err?.message || err) };
    } finally {
      if (!batch) disposeWorker(owner);
    }

    if (!execRes || !execRes.ok) {
      return {
        ok: false,
        output: raw,
        changed: false,
        timedOut: Boolean(execRes && execRes.timedOut),
        error: (execRes && execRes.error) || 'EJS 模板执行失败',
        varChanges: [],
      };
    }

    let output = String((execRes.res && execRes.res.output) || '');
    if (output.length > MAX_OUTPUT_CHARS) {
      output = output.slice(0, MAX_OUTPUT_CHARS);
    }
    return {
      ok: true,
      output,
      changed: output !== raw,
      missing: execRes.res?.missing || [],
      timedOut: false,
      error: '',
      varChanges: Array.isArray(execRes.res && execRes.res.varChanges) ? execRes.res.varChanges : [],
      nextVars: {
        chatVariables: (execRes.res && execRes.res.chatVariables) || ctx.chatVariables,
        globalVariables: (execRes.res && execRes.res.globalVariables) || ctx.globalVariables,
        messageVariables: (execRes.res && execRes.res.messageVariables) || ctx.messageVariables,
      },
    };
  }

  /**
   * 批量按序渲染一组消息中的 EJS 模板：
   * - 前一条模板里 setvar 写入的临时变量，对同一请求里的后续模板可见；
   * - 单条失败或超时仅回退该条原文并记录诊断，不中断其余消息与整轮对话；
   * - dryRun 与正式请求均不直接修改外部入参对象，由调用方决定是否应用临时变更。
   */
  async function renderMessages(messages, rawCtx, options) {
    const batch = {};
    try {
      return await renderBatch(messages, rawCtx, options, batch);
    } finally {
      disposeWorker(batch);
    }
  }

  async function renderBatch(messages, rawCtx, options, batch) {
    const list = Array.isArray(messages) ? messages : [];
    const opts = (options && typeof options === 'object') ? options : {};
    const workingCtx = sanitizeContext(rawCtx);
    const outMessages = [];
    const allVarChanges = [];
    const diagnostics = [];
    const trace = [];
    let rendered = 0;
    let failed = 0;
    let timedOut = 0;
    let savedChars = 0;

    for (let idx = 0; idx < list.length; idx += 1) {
      const item = list[idx];
      if (!item || typeof item !== 'object' || typeof item.content !== 'string' || !hasEjsSyntax(item.content)) {
        outMessages.push(item);
        continue;
      }
      const beforeLen = item.content.length;
      const res = await renderTemplate(item.content, workingCtx, opts, batch);
      if (opts.trace) trace.push({
        input: idx, output: res.ok && item.role === 'system' && !res.output.trim() ? null : outMessages.length,
        length: res.output.length, ok: res.ok, missing: res.missing || [],
      });
      if (res.ok) {
        rendered += 1;
        savedChars += Math.max(0, beforeLen - res.output.length);
        if (res.varChanges && res.varChanges.length) {
          allVarChanges.push(...res.varChanges);
        }
        if (res.nextVars) {
          workingCtx.chatVariables = res.nextVars.chatVariables;
          workingCtx.globalVariables = res.nextVars.globalVariables;
          workingCtx.messageVariables = res.nextVars.messageVariables;
        }
        // 纯模板系统消息若求值后完全为空，跳过空消息避免向模型发空白 system 块
        if (item.role === 'system' && !res.output.trim()) {
          continue;
        }
        outMessages.push({ ...item, content: res.output });
      } else {
        failed += 1;
        if (res.timedOut) timedOut += 1;
        diagnostics.push(`EJS 模板 #${idx}（${item.role || 'system'}）执行降级为原文：${res.error}`);
        outMessages.push(item);
      }
    }

    return {
      messages: outMessages,
      varChanges: opts.dryRun ? [] : allVarChanges,
      diagnostics,
      stats: {
        ...(opts.trace ? { trace } : {}),
        rendered,
        failed,
        timedOut,
        savedChars,
      },
    };
  }

  return {
    libraryKey, libraryEnabled, cardLibraries, messageRows,
    DEFAULT_TIMEOUT_MS,
    hasEjsSyntax,
    compileEjsToBody,
    renderTemplate,
    renderMessages,
    disposeWorker,
  };
});
