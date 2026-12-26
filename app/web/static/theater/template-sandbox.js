// 剧场 S2 安全 EJS 模板沙盒运行器（零外部依赖，PC 与手机离线端共用）。
//
// 安全边界：
// 1. 绝不在主页面调用 eval 或 new Function；所有模板代码只在独立隔离沙盒执行：
//    - 浏览器端：独立 Blob Web Worker（屏蔽 fetch/XHR/WebSocket/importScripts/indexedDB/caches，无 DOM/Cookie/localStorage）；
//      单条模板硬超时 200ms，超时立即 worker.terminate() 强杀死循环，绝不卡死主线程。
//    - Node 测试端：vm.runInNewContext({ timeout }) 隔离上下文，无 process/require/fs 访问。
// 2. 最小白名单上下文：仅暴露 getvar、setvar、char、user、lastMessageId、lastMessage、
//    lastUserMessage、lastCharMessage、is_group、messages、chat、chat_metadata、variables、
//    受控纯计算 lodash 子集 (_) 及只读 TavernHelper.getVariables。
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
      function __runOne(compiledBody, ctx) {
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
            if (t === 'global') return __clone(globalVars);
            if (t === 'message') return __clone(msgVars);
            return __clone(mergedVars);
          },
          getChatMessages() { return __clone(ctx.messages || []); },
          getLastMessageId() { return Number(ctx.lastMessageId) || 0; },
        };
        const fn = new Function(
          '__esc', 'getvar', 'setvar', 'getLocalVar', 'setLocalVar', 'getGlobalVar', 'setGlobalVar', '_', 'TavernHelper',
          'char', 'user', 'lastMessageId', 'lastMessage', 'lastUserMessage', 'lastCharMessage',
          'is_group', 'messages', 'chat', 'chat_metadata', 'variables',
          compiledBody
        );
        const output = String(fn(
          __esc, getvar, setvar, getLocalVar, setLocalVar, getGlobalVar, setGlobalVar, __lodash, TavernHelper,
          String(ctx.char || ''),
          String(ctx.user || ''),
          Number(ctx.lastMessageId) || 0,
          String(ctx.lastMessage || ''),
          String(ctx.lastUserMessage || ''),
          String(ctx.lastCharMessage || ''),
          Boolean(ctx.is_group),
          __clone(ctx.messages || []),
          __clone(ctx.messages || []),
          __clone(ctx.chat_metadata || {}),
          __clone(mergedVars)
        ) || '');
        return { output, varChanges, chatVariables: chatVars, globalVariables: globalVars, messageVariables: msgVars };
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
        self.onmessage = function (ev) {
          var req = ev && ev.data;
          if (!req || typeof req.id !== 'number') return;
          try {
            var res = __runOne(String(req.body || ''), req.ctx || {});
            _postMessage({ id: req.id, ok: true, res: res });
          } catch (err) {
            _postMessage({ id: req.id, ok: false, error: (err && err.message) ? String(err.message) : String(err) });
          }
        };
      })();
    `;
  }

  let sharedWorker = null;
  let sharedWorkerUrl = '';
  let workerReqSeq = 0;

  function disposeWorker() {
    if (sharedWorker) {
      try { sharedWorker.terminate(); } catch (_) { /* 忽略 */ }
      sharedWorker = null;
    }
    if (sharedWorkerUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      try { URL.revokeObjectURL(sharedWorkerUrl); } catch (_) { /* 忽略 */ }
      sharedWorkerUrl = '';
    }
  }

  function ensureBrowserWorker() {
    if (sharedWorker) return sharedWorker;
    if (typeof Worker !== 'function' || typeof Blob !== 'function' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
      return null;
    }
    const blob = new Blob([buildWorkerSource()], { type: 'application/javascript' });
    sharedWorkerUrl = URL.createObjectURL(blob);
    sharedWorker = new Worker(sharedWorkerUrl);
    return sharedWorker;
  }

  function runInBrowserWorker(compiledBody, ctx, timeoutMs) {
    return new Promise((resolve) => {
      const worker = ensureBrowserWorker();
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
        worker.removeEventListener('message', onMsg);
        worker.removeEventListener('error', onErr);
        resolve(payload);
      };
      const onMsg = (ev) => {
        const d = ev && ev.data;
        if (!d || d.id !== id) return;
        if (d.ok) done({ ok: true, res: d.res });
        else done({ ok: false, timedOut: false, error: d.error || 'EJS 模板执行异常' });
      };
      const onErr = (ev) => {
        disposeWorker();
        done({ ok: false, timedOut: false, error: (ev && ev.message) || 'EJS 沙盒 Worker 异常' });
      };
      const timer = setTimeout(() => {
        // 硬超时：直接 terminate 杀掉死循环线程，下一次请求自动重建干净 Worker
        disposeWorker();
        done({ ok: false, timedOut: true, error: `EJS 模板执行超时（>${timeoutMs}ms）` });
      }, timeoutMs);
      worker.addEventListener('message', onMsg);
      worker.addEventListener('error', onErr);
      try {
        worker.postMessage({ id, body: compiledBody, ctx });
      } catch (err) {
        disposeWorker();
        done({ ok: false, timedOut: false, error: (err && err.message) || String(err) });
      }
    });
  }

  function runInNodeVm(compiledBody, ctx, timeoutMs) {
    let vm = null;
    try {
      // eslint-disable-next-line global-require
      vm = require('vm');
    } catch (_) {
      return Promise.resolve({ ok: false, timedOut: false, error: '当前环境无可用沙盒执行器' });
    }
    try {
      const sandbox = Object.create(null);
      sandbox.__body = compiledBody;
      sandbox.__ctx = JSON.parse(JSON.stringify(ctx || {}));
      const script = `${buildSandboxRuntimeSource()}\n__runOne(__body, __ctx);`;
      const res = vm.runInNewContext(script, sandbox, {
        timeout: timeoutMs,
        displayErrors: false,
      });
      return Promise.resolve({ ok: true, res });
    } catch (err) {
      const msg = (err && err.message) ? String(err.message) : String(err);
      const timedOut = /timed out/i.test(msg) || (err && err.code === 'ERR_SCRIPT_EXECUTION_TIMEOUT');
      return Promise.resolve({
        ok: false,
        timedOut,
        error: timedOut ? `EJS 模板执行超时（>${timeoutMs}ms）` : msg,
      });
    }
  }

  function sanitizeContext(rawCtx) {
    const c = (rawCtx && typeof rawCtx === 'object') ? rawCtx : {};
    const safeClone = (obj) => {
      if (!obj || typeof obj !== 'object') return {};
      try { return JSON.parse(JSON.stringify(obj)); } catch (_) { return {}; }
    };
    const msgs = Array.isArray(c.messages)
      ? c.messages.map((m, idx) => ({
        message_id: Number.isFinite(Number(m && m.message_id)) ? Number(m.message_id) : idx,
        role: String((m && m.role) || 'assistant'),
        name: String((m && m.name) || ''),
        content: String((m && (m.content !== undefined ? m.content : m.message)) || '').slice(0, 8000),
      }))
      : [];
    return {
      char: String(c.char || ''),
      user: String(c.user || ''),
      lastMessageId: Number.isFinite(Number(c.lastMessageId)) ? Number(c.lastMessageId) : Math.max(0, msgs.length - 1),
      lastMessage: String(c.lastMessage || ''),
      lastUserMessage: String(c.lastUserMessage || ''),
      lastCharMessage: String(c.lastCharMessage || ''),
      is_group: Boolean(c.is_group),
      messages: msgs,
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
  async function renderTemplate(template, rawCtx, options) {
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
    const ctx = sanitizeContext(rawCtx);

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

    const isNode = typeof process !== 'undefined' && process.versions && process.versions.node && typeof Worker !== 'function';
    const execRes = isNode
      ? await runInNodeVm(compiledBody, ctx, timeoutMs)
      : await runInBrowserWorker(compiledBody, ctx, timeoutMs);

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
    const list = Array.isArray(messages) ? messages : [];
    const opts = (options && typeof options === 'object') ? options : {};
    const workingCtx = sanitizeContext(rawCtx);
    const outMessages = [];
    const allVarChanges = [];
    const diagnostics = [];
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
      const res = await renderTemplate(item.content, workingCtx, opts);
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
        rendered,
        failed,
        timedOut,
        savedChars,
      },
    };
  }

  return {
    DEFAULT_TIMEOUT_MS,
    hasEjsSyntax,
    compileEjsToBody,
    renderTemplate,
    renderMessages,
    disposeWorker,
  };
});
