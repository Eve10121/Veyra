// SillyTavern regex_scripts 执行引擎 + <iframe sandbox="allow-scripts"> 前端状态栏渲染器
// 纯前端零依赖（PC 与 Phase 2 离线手机共用；严格只作用于展示层，绝不污染原始消息与 LLM 上下文）。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.regexRenderer = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const HTML_START = '\u0000VEYRA_HTML_START\u0000';
  const HTML_END = '\u0000VEYRA_HTML_END\u0000';
  const RESIZE_MSG_TYPE = 'veyra-theater-iframe-resize';
  const VARS_MSG_TYPE = 'veyra-theater-th-vars';
  const SLASH_MSG_TYPE = 'veyra-theater-th-slash';
  const EMIT_MSG_TYPE = 'veyra-theater-th-emit';
  const EVENT_MSG_TYPE = 'veyra-theater-th-event';
  const SET_MSGS_MSG_TYPE = 'veyra-theater-th-set-msgs';
  const INJECT_PROMPTS_MSG_TYPE = 'veyra-theater-th-inject-prompts';
  const SCRIPT_ERR_MSG_TYPE = 'veyra-theater-script-error';
  const MIN_IFRAME_HEIGHT = 40;
  const MAX_IFRAME_HEIGHT = 2400;

  let frameSeq = 0;
  let listenerInstalled = false;
  let bridgeHandlers = {
    onVarsUpdate: null,
    onTriggerSlash: null,
    onSetChatMessages: null,
    onInjectPrompts: null,
    onScriptError: null,
  };

  function escapeAttr(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  // —— 沙盒 iframe 里的本地 jQuery ——
  // 角色卡的前端状态栏和 tavern_helper 脚本常直接用 `$` / `jQuery`；命中才注入，
  // 不命中就不拉（每张卡都塞 87KB 没必要）。
  // 注意是**内联源码**而不是 `<script src>`：实测（2026-12-12，Chrome）
  // `sandbox="allow-scripts"` 的 srcdoc iframe（opaque origin）向本机 http 取同源脚本会被静默拦掉
  // （外部 https 反而能过），只有内联脚本一定能执行，而且离线端同样可用。
  const JQUERY_VERSION_HINT = '3.7.1';

  function globalScope() {
    return typeof globalThis !== 'undefined' ? globalThis : null;
  }

  /**
   * 判断一段前端代码是否引用了 `$` / `jQuery`。
   * 排除正则里的 `\$`、`$$foo`、以及模板字符串的 `${`（否则几乎每段现代 JS 都会误判）。
   */
  function referencesJQuery(code) {
    const src = String(code || '');
    if (!src) return false;
    if (/\bjQuery\b/.test(src)) return true;
    const re = /\$\s*[.([]/g;
    let match;
    while ((match = re.exec(src)) !== null) {
      const prev = match.index > 0 ? src.charAt(match.index - 1) : '';
      if (prev === '\\' || prev === '$') continue;
      return true;
    }
    return false;
  }

  /** 本地 jQuery 源码：优先用显式传入的，其次用 jquery-loader.js 缓存的那一份。 */
  function resolveJQuerySource(options) {
    const opts = options || {};
    if (typeof opts.source === 'string' && opts.source) return opts.source;
    const scope = globalScope();
    const loader = scope && scope.VeyraTheater && scope.VeyraTheater.jquery;
    if (loader && typeof loader.sourceText === 'function') {
      const text = loader.sourceText();
      if (text) return text;
    }
    return '';
  }

  /**
   * 供 status bar / 脚本运行器共用的内联 `<script>` 标签（同步执行，保证先于卡内脚本）。
   * 拿不到源码时返回空串：桥接脚本里的 `$` 兜底桩会顶上，卡脚本不会直接崩。
   */
  function buildJQueryScriptTag(options) {
    const text = resolveJQuerySource(options);
    if (!text) return '';
    const safe = String(text).replace(/<\/script/gi, '<\\/script');
    return `<script data-veyra-jquery="${JQUERY_VERSION_HINT}">${safe}</script>`;
  }


  /**
   * 解析酒馆 /pattern/flags 字符串或纯正则字符串；损坏的规则返回 null 而不抛错。
   */
  function parseRegexPattern(raw) {
    const str = String(raw || '');
    if (!str) return null;
    try {
      if (str.startsWith('/')) {
        const lastSlash = str.lastIndexOf('/');
        if (lastSlash > 0) {
          const pattern = str.slice(1, lastSlash);
          const flags = str.slice(lastSlash + 1);
          if (/^[dgimsuvy]*$/.test(flags)) {
            return new RegExp(pattern, flags);
          }
        }
      }
      return new RegExp(str, 'g');
    } catch (_) {
      return null;
    }
  }

  /**
   * 规范化单个或数组形式的 SillyTavern regex_scripts，保留原始扩展字段。
   */
  function normalizeRegexScripts(raw) {
    const list = Array.isArray(raw) ? raw : (raw && typeof raw === 'object' ? [raw] : []);
    const out = [];
    for (let i = 0; i < list.length; i++) {
      const item = list[i];
      if (!item || typeof item !== 'object') continue;
      if (typeof item.findRegex !== 'string' || !item.findRegex.trim()) continue;
      const copy = Object.assign({}, item);
      copy.id = String(copy.id || `rx_${Date.now()}_${i}_${Math.random().toString(36).slice(2, 6)}`);
      copy.scriptName = String(copy.scriptName || copy.name || `正则脚本 ${i + 1}`).trim();
      copy.replaceString = typeof copy.replaceString === 'string' ? copy.replaceString : '';
      copy.trimStrings = Array.isArray(copy.trimStrings)
        ? copy.trimStrings.map((s) => String(s || '')).filter(Boolean)
        : [];
      copy.placement = Array.isArray(copy.placement)
        ? copy.placement.map((p) => Number(p)).filter((n) => Number.isFinite(n))
        : [2];
      copy.disabled = Boolean(copy.disabled);
      out.push(copy);
    }
    return out;
  }

  /**
   * 判断一段文本是否包含需要沙盒 iframe 渲染的前端 HTML/CSS/JS 片段。
   */
  function looksLikeHtmlFragment(text) {
    const s = String(text || '').trim();
    if (!s || s.indexOf('<') === -1) return false;
    if (/<!doctype\s+html|<html\b|<style\b|<script\b/i.test(s)) return true;
    // 含结构化容器标签且有属性或成对闭合标签（典型状态栏卡片）
    if (/<(div|section|article|table|header|main|aside|details|svg|canvas)\b[^>]*>[\s\S]*<\/\1>/i.test(s)) {
      return true;
    }
    return false;
  }

  function shouldRunScript(script, ctx) {
    if (!script || typeof script !== 'object') return false;
    if (script.disabled === true) return false;
    if (script.promptOnly === true) return false;

    const role = (ctx && ctx.role) || 'assistant';
    const placement = Array.isArray(script.placement) ? script.placement.map(Number) : null;
    if (placement && placement.length > 0) {
      const targetCode = role === 'user' ? 1 : 2;
      if (!placement.includes(targetCode)) return false;
    }

    const depth = ctx && Number.isFinite(Number(ctx.depth)) ? Number(ctx.depth) : 0;
    if (script.minDepth !== null && script.minDepth !== undefined && script.minDepth !== '') {
      const minD = Number(script.minDepth);
      if (Number.isFinite(minD) && depth < minD) return false;
    }
    if (script.maxDepth !== null && script.maxDepth !== undefined && script.maxDepth !== '') {
      const maxD = Number(script.maxDepth);
      if (Number.isFinite(maxD) && depth > maxD) return false;
    }
    return true;
  }

  function substituteMacros(text, vars) {
    let out = String(text || '');
    if (!out || !vars) return out;
    if (vars.charName) {
      out = out
        .replace(/\{\{\s*char\s*\}\}/gi, () => String(vars.charName))
        .replace(/<BOT>/g, () => String(vars.charName));
    }
    if (vars.userName) {
      out = out
        .replace(/\{\{\s*user\s*\}\}/gi, () => String(vars.userName))
        .replace(/<USER>/g, () => String(vars.userName));
    }
    return out;
  }

  function expandReplacement(template, trimmedMatch, captures, vars) {
    const withMatch = String(template || '').replace(/\{\{\s*match\s*\}\}/gi, () => trimmedMatch);
    const expanded = withMatch.replace(/\$(\$|&|[0-9]{1,2})/g, (token, key) => {
      if (key === '$') return '$';
      if (key === '&') return trimmedMatch;
      const idx = parseInt(key, 10) - 1;
      if (idx >= 0 && idx < captures.length) {
        return captures[idx] !== undefined ? String(captures[idx]) : '';
      }
      return token;
    });
    return substituteMacros(expanded, vars);
  }

  function applySingleScript(text, script, options) {
    const vars = options && options.vars;
    const rawFind = (script.substituteRegex && vars)
      ? substituteMacros(script.findRegex, vars)
      : script.findRegex;
    const re = parseRegexPattern(rawFind);
    if (!re) return text;
    const trims = Array.isArray(script.trimStrings)
      ? script.trimStrings.map((s) => String(s || '')).filter(Boolean)
      : [];
    const replaceTpl = typeof script.replaceString === 'string' ? script.replaceString : '';
    const markHtml = Boolean(options && options.markHtml);

    try {
      return String(text).replace(re, function () {
        const args = Array.prototype.slice.call(arguments);
        const fullMatch = String(args[0] || '');
        // 判断末尾是否携带 named groups 对象
        const hasGroupsObj = args.length >= 4 && typeof args[args.length - 1] === 'object' && args[args.length - 1] !== null;
        const captureEnd = hasGroupsObj ? args.length - 3 : args.length - 2;
        const captures = args.slice(1, captureEnd);

        let trimmed = fullMatch;
        for (const t of trims) {
          trimmed = trimmed.split(t).join('');
        }

        let replaced = expandReplacement(replaceTpl, trimmed, captures, vars);
        if (markHtml && looksLikeHtmlFragment(replaced)) {
          // 剥离酒馆正则 replaceString 常见的外层 ```html ... ``` 围栏，避免正文多出孤立反引号
          const fenced = replaced.match(/^\s*```(?:html)?[ \t]*\r?\n([\s\S]*?)\r?\n?```\s*$/i);
          if (fenced) replaced = fenced[1];
          return `${HTML_START}${replaced}${HTML_END}`;
        }
        return replaced;
      });
    } catch (_) {
      return text;
    }
  }

  /**
   * 按顺序执行全局正则 -> 角色卡正则（展示层专用）。
   */
  function applyRegexScripts(rawText, scripts, ctx) {
    const context = ctx || {};
    const vars = (context.charName || context.userName)
      ? { charName: context.charName || '', userName: context.userName || '' }
      : null;
    let current = vars ? substituteMacros(rawText, vars) : String(rawText || '');
    if (!current || !Array.isArray(scripts) || !scripts.length) {
      return current;
    }
    const markHtml = context.markHtml !== false;

    for (const script of scripts) {
      if (!shouldRunScript(script, context)) continue;
      // 跳过已标记为 HTML 沙盒块的片段，避免后续正则破坏已生成的 HTML/JS
      if (current.indexOf(HTML_START) !== -1) {
        const parts = current.split(new RegExp(`(${HTML_START}[\\s\\S]*?${HTML_END})`, 'g'));
        current = parts.map((part) => {
          if (part.startsWith(HTML_START) && part.endsWith(HTML_END)) return part;
          return applySingleScript(part, script, { markHtml, vars });
        }).join('');
      } else {
        current = applySingleScript(current, script, { markHtml, vars });
      }
    }
    return vars ? substituteMacros(current, vars) : current;
  }

  /**
   * 将混合文本拆分为有序的 { type: 'markdown' | 'html', content } 数组。
   * 识别：
   * 1. 正则替换产出的 HTML 沙盒块（sentinel 包裹）
   * 2. ```html ... ``` 围栏前端块
   * 3. 独立的 <!DOCTYPE / <html / <style>...<script> 原始前端片段
   */
  function segmentMixedContent(text) {
    const raw = String(text || '');
    if (!raw) return [];

    const segments = [];
    const pushSeg = (type, content) => {
      const str = String(content || '');
      if (!str.trim()) return;
      segments.push({ type, content: str });
    };

    // 先拆出正则替换标记的 HTML 块
    const sentinelRe = new RegExp(`${HTML_START}([\\s\\S]*?)${HTML_END}`, 'g');
    let last = 0;
    let m;
    const coarse = [];
    while ((m = sentinelRe.exec(raw)) !== null) {
      if (m.index > last) coarse.push({ type: 'text', content: raw.slice(last, m.index) });
      coarse.push({ type: 'html', content: m[1] });
      last = sentinelRe.lastIndex;
    }
    if (last < raw.length) coarse.push({ type: 'text', content: raw.slice(last) });

    // 在普通文本段中继续拆出 ```html ... ``` 与独立 HTML 文档/样式块
    const htmlFenceRe = /```html[ \t]*\r?\n([\s\S]*?)```/gi;
    const rawHtmlDocRe = /(<!doctype\s+html[\s\S]*?<\/html>|<html\b[\s\S]*?<\/html>)/gi;

    for (const piece of coarse) {
      if (piece.type === 'html') {
        pushSeg('html', piece.content);
        continue;
      }
      const txt = piece.content;
      let cursor = 0;
      let fm;
      htmlFenceRe.lastIndex = 0;
      const subParts = [];
      while ((fm = htmlFenceRe.exec(txt)) !== null) {
        if (fm.index > cursor) subParts.push({ type: 'text', content: txt.slice(cursor, fm.index) });
        const inner = fm[1] || '';
        if (looksLikeHtmlFragment(inner)) {
          subParts.push({ type: 'html', content: inner });
        } else {
          subParts.push({ type: 'text', content: fm[0] });
        }
        cursor = htmlFenceRe.lastIndex;
      }
      if (cursor < txt.length) subParts.push({ type: 'text', content: txt.slice(cursor) });

      for (const sp of subParts) {
        if (sp.type === 'html') {
          pushSeg('html', sp.content);
          continue;
        }
        let dCursor = 0;
        let dm;
        rawHtmlDocRe.lastIndex = 0;
        while ((dm = rawHtmlDocRe.exec(sp.content)) !== null) {
          if (dm.index > dCursor) pushSeg('markdown', sp.content.slice(dCursor, dm.index));
          pushSeg('html', dm[1]);
          dCursor = rawHtmlDocRe.lastIndex;
        }
        if (dCursor < sp.content.length) {
          pushSeg('markdown', sp.content.slice(dCursor));
        }
      }
    }

    return segments;
  }

  /**
   * 纯 JS TavernHelper 运行时工厂（同时用于 iframe 内联注入与 Node 单元测试）。
   */
  function createTavernHelperRuntime(initialSnapshot, postFn) {
    const snap = initialSnapshot && typeof initialSnapshot === 'object' ? initialSnapshot : {};
    // 世界书快照（MVU / 酒馆助手读取用）：必须是纯数据，运行时会整体序列化进 iframe
    const normalizeWorldbooks = (raw) => {
      const src = (raw && typeof raw === 'object') ? raw : {};
      const dict = (src.booksByName && typeof src.booksByName === 'object') ? src.booksByName : {};
      const booksByName = {};
      for (const key of Object.keys(dict)) {
        if (Array.isArray(dict[key])) booksByName[String(key)] = dict[key];
      }
      const names = (list) => (Array.isArray(list) ? list.map(String).filter(Boolean) : []);
      return {
        primaryName: src.primaryName === undefined || src.primaryName === null ? null : String(src.primaryName),
        additionalNames: names(src.additionalNames),
        globalNames: names(src.globalNames),
        booksByName,
      };
    };
    const state = {
      messages: Array.isArray(snap.messages) ? snap.messages : [],
      currentMessageId: Number.isFinite(Number(snap.currentMessageId)) ? Number(snap.currentMessageId) : 0,
      lastMessageId: Number.isFinite(Number(snap.lastMessageId))
        ? Number(snap.lastMessageId)
        : Math.max(0, (Array.isArray(snap.messages) ? snap.messages.length : 1) - 1),
      chatVariables: (snap.chatVariables && typeof snap.chatVariables === 'object') ? snap.chatVariables : {},
      globalVariables: (snap.globalVariables && typeof snap.globalVariables === 'object') ? snap.globalVariables : {},
      charName: String(snap.charName || '角色'),
      userName: String(snap.userName || '你'),
      scriptId: String(snap.scriptId || ''),
      scriptName: String(snap.scriptName || ''),
      worldbooks: normalizeWorldbooks(snap.worldbooks),
    };

    const isPlain = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);
    const cloneDeep = (v) => {
      if (v === null || typeof v !== 'object') return v;
      if (Array.isArray(v)) return v.map(cloneDeep);
      const o = {};
      for (const k of Object.keys(v)) o[k] = cloneDeep(v[k]);
      return o;
    };
    const splitPath = (p) => {
      if (Array.isArray(p)) return p.map(String);
      const out = [];
      const re = /[^.[\]]+|\[(?:'([^']*)'|"([^"]*)"|([^\]]+))\]/g;
      let m;
      while ((m = re.exec(String(p || ''))) !== null) {
        out.push(m[1] !== undefined ? m[1] : (m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : m[0])));
      }
      return out;
    };
    const _get = (o, p, d) => {
      let c = o;
      for (const k of splitPath(p)) {
        if (c === null || c === undefined || typeof c !== 'object' || !(k in c)) return d;
        c = c[k];
      }
      return c === undefined ? d : c;
    };
    const _set = (o, p, v) => {
      if (!o || typeof o !== 'object') return o;
      const ks = splitPath(p);
      if (!ks.length) return o;
      let c = o;
      for (let i = 0; i < ks.length - 1; i++) {
        const k = ks[i];
        if (c[k] === null || typeof c[k] !== 'object') c[k] = /^\d+$/.test(ks[i + 1]) ? [] : {};
        c = c[k];
      }
      c[ks[ks.length - 1]] = cloneDeep(v);
      return o;
    };
    const _unset = (o, p) => {
      if (!o || typeof o !== 'object') return false;
      const ks = splitPath(p);
      if (!ks.length) return false;
      let c = o;
      for (let i = 0; i < ks.length - 1; i++) {
        if (c === null || typeof c !== 'object') return false;
        c = c[ks[i]];
      }
      const last = ks[ks.length - 1];
      if (c && typeof c === 'object' && last in c) {
        if (Array.isArray(c) && /^\d+$/.test(last)) c.splice(Number(last), 1);
        else delete c[last];
        return true;
      }
      return false;
    };
    const _merge = (t, ...srcs) => {
      if (!isPlain(t)) t = {};
      for (const s of srcs) {
        if (!isPlain(s)) continue;
        for (const k of Object.keys(s)) {
          if (isPlain(s[k]) && isPlain(t[k])) _merge(t[k], s[k]);
          else t[k] = cloneDeep(s[k]);
        }
      }
      return t;
    };
    /** 轻量深比较：脚本里 _.isEqual 主要用于变量快照对比，够用即可 */
    function _isEqual(a, b) {
      if (a === b) return true;
      if (typeof a !== typeof b) return false;
      if (a === null || b === null) return false;
      if (typeof a !== 'object') return Number.isNaN(a) && Number.isNaN(b);
      if (Array.isArray(a) !== Array.isArray(b)) return false;
      if (Array.isArray(a)) {
        if (a.length !== b.length) return false;
        return a.every((item, i) => _isEqual(item, b[i]));
      }
      const ka = Object.keys(a);
      const kb = Object.keys(b);
      if (ka.length !== kb.length) return false;
      return ka.every((key) => Object.prototype.hasOwnProperty.call(b, key) && _isEqual(a[key], b[key]));
    }

    const lodash = {
      get: _get,
      set: _set,
      unset: _unset,
      merge: _merge,
      assign: Object.assign,
      cloneDeep,
      isPlainObject: isPlain,
      has: (o, p) => _get(o, p, '__VEYRA_MISS__') !== '__VEYRA_MISS__',
      debounce(fn, wait, options) {
        let timer = null;
        let lastArgs = null;
        let lastThis = null;
        let result;
        let lastCallTime = 0;
        const waitMs = Math.max(0, Number(wait) || 0);
        const opts = options && typeof options === 'object' ? options : {};
        const leading = opts.leading === true;
        const trailing = opts.trailing !== false;
        let invokedDuringWindow = false;

        const invoke = () => {
          const args = lastArgs;
          const thisArg = lastThis;
          lastArgs = null;
          lastThis = null;
          invokedDuringWindow = true;
          result = typeof fn === 'function' ? fn.apply(thisArg, args || []) : undefined;
          return result;
        };

        function debounced(...args) {
          lastArgs = args;
          lastThis = this;
          const now = Date.now();
          const isFirstCall = !timer;
          if (isFirstCall && leading && (now - lastCallTime >= waitMs)) {
            invoke();
          }
          if (timer) clearTimeout(timer);
          timer = setTimeout(() => {
            timer = null;
            const shouldTrail = trailing && !(leading && invokedDuringWindow && lastArgs === null);
            if (shouldTrail && lastArgs) invoke();
            invokedDuringWindow = false;
            lastCallTime = Date.now();
          }, waitMs);
          if (isFirstCall) invokedDuringWindow = false;
          lastCallTime = now;
          return result;
        }

        debounced.cancel = () => {
          if (timer) clearTimeout(timer);
          timer = null;
          lastArgs = null;
          lastThis = null;
          invokedDuringWindow = false;
        };
        debounced.flush = () => {
          if (!timer) return result;
          clearTimeout(timer);
          timer = null;
          if (lastArgs) result = invoke();
          return result;
        };
        debounced.pending = () => Boolean(timer);
        return debounced;
      },
      throttle(fn, wait) {
        const waitMs = Math.max(0, Number(wait) || 0);
        let last = 0;
        let timer = null;
        let lastArgs = null;
        let lastThis = null;
        function throttled(...args) {
          lastArgs = args;
          lastThis = this;
          const now = Date.now();
          const remaining = waitMs - (now - last);
          if (remaining <= 0 || remaining > waitMs) {
            last = now;
            const args2 = lastArgs;
            const this2 = lastThis;
            lastArgs = null;
            lastThis = null;
            return typeof fn === 'function' ? fn.apply(this2, args2 || []) : undefined;
          }
          if (!timer) {
            timer = setTimeout(() => {
              timer = null;
              last = Date.now();
              const args2 = lastArgs;
              const this2 = lastThis;
              lastArgs = null;
              lastThis = null;
              if (args2 && typeof fn === 'function') fn.apply(this2, args2);
            }, remaining);
          }
          return undefined;
        }
        throttled.cancel = () => {
          if (timer) clearTimeout(timer);
          timer = null;
          lastArgs = null;
          lastThis = null;
          last = 0;
        };
        return throttled;
      },
      isEqual: _isEqual,
      isEmpty(value) {
        if (value === null || value === undefined) return true;
        if (typeof value === 'string' || Array.isArray(value)) return value.length === 0;
        if (value instanceof Map || value instanceof Set) return value.size === 0;
        if (isPlain(value)) return Object.keys(value).length === 0;
        return !Object.keys(Object(value)).length;
      },
      pick(obj, keys) {
        const src = (obj && typeof obj === 'object') ? obj : {};
        const list = Array.isArray(keys) ? keys : Array.prototype.slice.call(arguments, 1);
        const out = {};
        for (const key of list) {
          if (Object.prototype.hasOwnProperty.call(src, key)) out[key] = src[key];
        }
        return out;
      },
      omit(obj, keys) {
        const src = (obj && typeof obj === 'object') ? obj : {};
        const list = Array.isArray(keys) ? keys : Array.prototype.slice.call(arguments, 1);
        const drop = new Set(list.map(String));
        const out = {};
        for (const key of Object.keys(src)) {
          if (!drop.has(String(key))) out[key] = src[key];
        }
        return out;
      },
      uniq(list) {
        if (!Array.isArray(list)) return [];
        return Array.from(new Set(list));
      },
      clamp(value, lower, upper) {
        const num = Number(value);
        if (!Number.isFinite(num)) return num;
        let lo = Number(lower);
        let hi = Number(upper);
        if (hi === undefined || Number.isNaN(hi)) { hi = lo; lo = undefined; }
        if (lo !== undefined && !Number.isNaN(lo) && num < lo) return lo;
        if (hi !== undefined && !Number.isNaN(hi) && num > hi) return hi;
        return num;
      },
      defaultsDeep(target, ...sources) {
        const base = (target && typeof target === 'object') ? target : {};
        const fill = (dst, src) => {
          if (!src || typeof src !== 'object') return dst;
          for (const key of Object.keys(src)) {
            const sv = src[key];
            const dv = dst[key];
            if (dv === undefined) {
              dst[key] = cloneDeep(sv);
            } else if (isPlain(dv) && isPlain(sv)) {
              fill(dv, sv);
            }
          }
          return dst;
        };
        for (const src of sources) fill(base, src);
        return base;
      },
    };

    const tavern_events = {
      APP_READY: 'app_ready',
      CHAT_CHANGED: 'chat_id_changed',
      MESSAGE_SENT: 'message_sent',
      MESSAGE_RECEIVED: 'message_received',
      MESSAGE_UPDATED: 'message_updated',
      MESSAGE_EDITED: 'message_edited',
      MESSAGE_DELETED: 'message_deleted',
      MESSAGE_SWIPED: 'message_swiped',
      GENERATION_STARTED: 'generation_started',
      GENERATION_ENDED: 'generation_ended',
      CHARACTER_MESSAGE_RENDERED: 'character_message_rendered',
      USER_MESSAGE_RENDERED: 'user_message_rendered',
      VARIABLE_UPDATED: 'variable_updated',
    };

    const bus = new Map();
    const eventOn = (ev, fn) => {
      if (!ev || typeof fn !== 'function') return () => {};
      if (!bus.has(ev)) bus.set(ev, []);
      const arr = bus.get(ev);
      if (!arr.includes(fn)) arr.push(fn);
      return () => eventOff(ev, fn);
    };
    const eventMakeFirst = (ev, fn) => {
      if (!ev || typeof fn !== 'function') return () => {};
      if (!bus.has(ev)) bus.set(ev, []);
      const arr = bus.get(ev);
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
      arr.unshift(fn);
      return () => eventOff(ev, fn);
    };
    const eventOff = (ev, fn) => {
      const arr = bus.get(ev);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    };
    const eventOnce = (ev, fn) => {
      if (!ev || typeof fn !== 'function') return () => {};
      const w = (...a) => { eventOff(ev, w); fn(...a); };
      return eventOn(ev, w);
    };
    const _emitLocal = (ev, ...args) => {
      const arr = bus.get(ev);
      if (!arr) return;
      for (const fn of arr.slice()) {
        try { fn(...args); } catch (_) { /* 忽略 */ }
      }
    };
    const eventEmit = (ev, ...args) => {
      _emitLocal(ev, ...args);
      if (typeof postFn === 'function') {
        try {
          postFn({ type: EMIT_MSG_TYPE, event: String(ev || ''), args: cloneDeep(args) });
        } catch (_) { /* 忽略不可序列化参数 */ }
      }
    };

    const getLastMessageId = () => state.lastMessageId;
    const getCurrentMessageId = () => state.currentMessageId;
    const getScriptId = () => state.scriptId;
    const getScriptName = () => state.scriptName;

    const substitudeMacros = (text) => String(text || '')
      .replace(/\{\{\s*user\s*\}\}/gi, () => state.userName)
      .replace(/\{\{\s*char\s*\}\}/gi, () => state.charName)
      .replace(/\{\{\s*lastMessageId\s*\}\}/gi, () => String(state.lastMessageId))
      .replace(/\{\{\s*currentMessageId\s*\}\}/gi, () => String(state.currentMessageId));

    const resolveMsgIndex = (rawId) => {
      if (rawId === undefined || rawId === null || rawId === '') return state.currentMessageId;
      const expanded = typeof rawId === 'string' ? substitudeMacros(rawId).trim() : rawId;
      const n = Number(expanded);
      if (!Number.isFinite(n)) return state.currentMessageId;
      if (n < 0) return Math.max(0, state.messages.length + n);
      return Math.max(0, Math.min(state.messages.length - 1, Math.floor(n)));
    };

    const getVariables = (option) => {
      const opt = option && typeof option === 'object' ? option : {};
      const type = String(opt.type || 'chat').toLowerCase();
      if (type === 'global') return cloneDeep(state.globalVariables);
      if (type === 'message') {
        const idx = resolveMsgIndex(opt.message_id);
        const msg = state.messages[idx];
        const v = (msg && msg.data && typeof msg.data === 'object' && Object.keys(msg.data).length)
          ? msg.data
          : state.chatVariables;
        return cloneDeep(v || {});
      }
      return cloneDeep(state.chatVariables || {});
    };

    const emitVarsToParent = (mode, vars, option) => {
      if (typeof postFn === 'function') {
        postFn({ type: VARS_MSG_TYPE, mode, vars: cloneDeep(vars), option: option || { type: 'chat' } });
      }
    };

    const replaceVariables = (vars, option) => {
      const opt = option && typeof option === 'object' ? option : { type: 'chat' };
      const type = String(opt.type || 'chat').toLowerCase();
      const next = isPlain(vars) ? cloneDeep(vars) : {};
      if (type === 'global') state.globalVariables = next;
      else if (type === 'message') {
        const idx = resolveMsgIndex(opt.message_id);
        if (state.messages[idx]) state.messages[idx].data = next;
      } else {
        state.chatVariables = next;
      }
      emitVarsToParent('replace', next, opt);
      eventEmit(tavern_events.VARIABLE_UPDATED, next, opt);
      return cloneDeep(next);
    };

    const insertOrAssignVariables = (vars, option) => {
      const cur = getVariables(option);
      const merged = _merge(cur, isPlain(vars) ? vars : {});
      const opt = option && typeof option === 'object' ? option : { type: 'chat' };
      const type = String(opt.type || 'chat').toLowerCase();
      if (type === 'global') state.globalVariables = merged;
      else if (type === 'message') {
        const idx = resolveMsgIndex(opt.message_id);
        if (state.messages[idx]) state.messages[idx].data = merged;
      } else {
        state.chatVariables = merged;
      }
      emitVarsToParent('assign', isPlain(vars) ? vars : {}, opt);
      eventEmit(tavern_events.VARIABLE_UPDATED, merged, opt);
      return cloneDeep(merged);
    };

    const updateVariablesWith = (updater, option) => {
      const cur = getVariables(option);
      const res = typeof updater === 'function' ? updater(cur) : cur;
      const next = isPlain(res) ? res : cur;
      return replaceVariables(next, option);
    };

    const getChatMessages = (range, option) => {
      if (!state.messages.length) return [];
      const raw = range === undefined || range === null ? state.currentMessageId : range;
      let start = 0;
      let end = state.messages.length - 1;

      if (typeof raw === 'number') {
        const idx = resolveMsgIndex(raw);
        start = idx;
        end = idx;
      } else {
        const str = substitudeMacros(String(raw)).trim();
        const rangeMatch = str.match(/^(-?\d+)\s*-\s*(-?\d+)$/);
        if (rangeMatch) {
          start = resolveMsgIndex(Number(rangeMatch[1]));
          end = resolveMsgIndex(Number(rangeMatch[2]));
          if (start > end) { const t = start; start = end; end = t; }
        } else {
          const idx = resolveMsgIndex(str);
          start = idx;
          end = idx;
        }
      }

      const opt = option && typeof option === 'object' ? option : {};
      const out = [];
      for (let i = start; i <= end; i++) {
        const m = state.messages[i];
        if (!m) continue;
        if (opt.role && opt.role !== 'all' && m.role !== opt.role) continue;
        if (opt.hide_state === 'hidden' && !m.is_hidden) continue;
        if (opt.hide_state === 'unhidden' && m.is_hidden) continue;
        out.push(cloneDeep(m));
      }
      return out;
    };

    const triggerSlash = (command) => {
      const cmd = substitudeMacros(String(command || '')).trim();
      if (!cmd) return Promise.resolve('');
      if (typeof postFn === 'function') {
        postFn({ type: SLASH_MSG_TYPE, command: cmd });
      }
      return Promise.resolve('');
    };

    const setChatMessages = (updates, option) => {
      const list = Array.isArray(updates) ? updates : [];
      for (const u of list) {
        if (!u || typeof u !== 'object') continue;
        const idx = resolveMsgIndex(u.message_id);
        const cur = state.messages[idx];
        if (cur) {
          if (typeof u.swipe_id === 'number') cur.swipe_id = u.swipe_id;
          const si = Number(cur.swipe_id) || 0;
          if (Array.isArray(u.swipes)) {
            cur.swipes = u.swipes.map((s) => String(s || ''));
            cur.message = cur.swipes[si] || cur.message;
          } else if (typeof u.message === 'string') {
            cur.message = u.message;
            if (Array.isArray(cur.swipes)) cur.swipes[si] = u.message;
          }
          if (Array.isArray(u.swipes_data)) {
            cur.swipes_data = cloneDeep(u.swipes_data);
            if (cur.swipes_data[si] && typeof cur.swipes_data[si] === 'object') {
              cur.data = cloneDeep(cur.swipes_data[si]);
            }
          } else if (u.data && typeof u.data === 'object') {
            cur.data = cloneDeep(u.data);
            if (Array.isArray(cur.swipes_data)) cur.swipes_data[si] = cloneDeep(u.data);
          }
          if (typeof u.name === 'string') cur.name = u.name;
        }
      }
      if (typeof postFn === 'function') {
        postFn({ type: SET_MSGS_MSG_TYPE, messages: cloneDeep(list), option: option || {} });
      }
      return Promise.resolve();
    };

    const injectPrompts = (prompts) => {
      const list = Array.isArray(prompts) ? prompts : [];
      if (typeof postFn === 'function') {
        postFn({ type: INJECT_PROMPTS_MSG_TYPE, action: 'inject', prompts: cloneDeep(list) });
      }
    };

    const uninjectPrompts = (ids) => {
      const list = Array.isArray(ids) ? ids : (ids ? [ids] : []);
      if (typeof postFn === 'function') {
        postFn({ type: INJECT_PROMPTS_MSG_TYPE, action: 'uninject', ids: list.map(String) });
      }
    };

    // ── 世界书读取 API（MVU / 酒馆助手用）──────────────────────────────────
    // 快照在父页面构造（含停用词条），这里只读不写，同步返回 + 兼容 await。
    const getCharWorldbookNames = (_character) => ({
      primary: state.worldbooks.primaryName,
      additional: state.worldbooks.additionalNames.slice(),
    });
    // MVU / 酒馆助手常见别名：同步返回 + 兼容 await（本质是同一个快照）
    const getCharLorebooks = (_option) => ({
      primary: state.worldbooks.primaryName,
      additional: state.worldbooks.additionalNames.slice(),
    });
    const getCurrentCharPrimaryLorebook = () => state.worldbooks.primaryName;
    const getGlobalWorldbookNames = () => state.worldbooks.globalNames.slice();
    const getWorldbookNames = () => Object.keys(state.worldbooks.booksByName);
    const getWorldbook = async (name) => {
      const key = String(name === undefined || name === null ? '' : name).trim();
      const list = key ? state.worldbooks.booksByName[key] : null;
      return Array.isArray(list) ? cloneDeep(list) : [];
    };
    const getChatWorldbookName = async (_chat) => state.worldbooks.primaryName || '';

    // ── 酒馆助手（JS-Slash-Runner）常用 API ──────────────────────────────
    const getTavernHelperVersion = () => '4.0.0';
    const getSillyTavernVersion = () => '1.13.0';
    const getTavernHelperExtensionId = () => 'JS-Slash-Runner';
    const getCharAvatarPath = () => String(state.cardAvatar || '');
    const errorCatched = (fn) => (...args) => {
      try {
        return typeof fn === 'function' ? fn(...args) : undefined;
      } catch (err) {
        try {
          if (typeof console !== 'undefined' && console.warn) console.warn('[TavernHelper] errorCatched:', err);
        } catch (_) { /* 忽略 */ }
        return undefined;
      }
    };

    /** 把新的词条数组写回 state 快照，并通知父页面落盘 */
    const replaceWorldbook = async (name, entries) => {
      const key = String(name === undefined || name === null ? '' : name).trim();
      if (!key) return [];
      const list = Array.isArray(entries) ? entries.map((item) => Object.assign({}, item)) : [];
      state.worldbooks.booksByName[key] = list;
      if (typeof postFn === 'function') {
        try {
          postFn({ type: 'veyra-th-worldbook-replace', name: key, entries: cloneDeep(list) });
        } catch (_) { /* 父页面不在也不影响脚本继续跑 */ }
      }
      return list;
    };
    const setLorebookEntries = replaceWorldbook;

    const updateWorldbookWith = async (name, updater) => {
      const entries = await getWorldbook(name);
      let next = entries;
      if (typeof updater === 'function') {
        const result = await updater(entries);
        if (Array.isArray(result)) next = result;
      }
      return replaceWorldbook(name, next);
    };

    const createWorldbookEntries = async (name, newEntries) => {
      const add = Array.isArray(newEntries) ? newEntries : (newEntries ? [newEntries] : []);
      return updateWorldbookWith(name, (entries) => (entries || []).concat(add.map((item) => Object.assign({}, item))));
    };

    const deleteWorldbookEntries = async (name, predicate) => {
      const test = (typeof predicate === 'function') ? predicate : ((entry) => (
        String((entry && (entry.comment || entry.name)) || '') === String(predicate || '')
      ));
      return updateWorldbookWith(name, (entries) => (entries || []).filter((entry, index) => {
        try { return !test(entry, index); } catch (_) { return true; }
      }));
    };

    const waitGlobalInitialized = (name) => {
      const key = String(name || '').trim();
      if (!key) return Promise.resolve(undefined);
      const read = () => {
        if (typeof globalThis !== 'undefined' && globalThis[key] !== undefined) return globalThis[key];
        try {
          if (typeof window !== 'undefined' && window.parent && window.parent[key] !== undefined) {
            return window.parent[key];
          }
        } catch (_) { /* 跨源忽略 */ }
        return undefined;
      };
      const immediate = read();
      if (immediate !== undefined) return Promise.resolve(immediate);
      return new Promise((resolve) => {
        const start = Date.now();
        const timer = setInterval(() => {
          const val = read();
          if (val !== undefined || Date.now() - start > 3000) {
            clearInterval(timer);
            resolve(val);
          }
        }, 50);
      });
    };

    // 轻量 Zod 兼容构造器（Proxy 链式兜底 + Symbol.hasInstance，兼容 superRefine / instanceof）
    const makeSchema = () => {
      const base = {
        _def: { typeName: 'ZodObject', shape: () => ({}) },
        shape: {},
        parse: (v) => v,
        safeParse: (v) => ({ success: true, data: v }),
        parseAsync: (v) => Promise.resolve(v),
        safeParseAsync: (v) => Promise.resolve({ success: true, data: v }),
      };
      const proxy = new Proxy(base, {
        get(target, prop) {
          if (prop in target) return target[prop];
          if (prop === 'then' || typeof prop === 'symbol') return undefined;
          return () => proxy;
        },
      });
      return proxy;
    };
    function MiniZodCtor() { return makeSchema(); }
    Object.defineProperty(MiniZodCtor, Symbol.hasInstance, { value: () => true });
    const miniZodTarget = {
      ZodIssueCode: { custom: 'custom' },
      ZodFirstPartyTypeKind: new Proxy({}, { get: (_, k) => String(k) }),
      coerce: new Proxy({}, { get: () => MiniZodCtor }),
    };
    const miniZod = new Proxy(miniZodTarget, {
      get(target, prop) {
        if (prop === 'z') return miniZod;
        if (prop in target) return target[prop];
        if (prop === 'then' || typeof prop === 'symbol') return undefined;
        return MiniZodCtor;
      },
    });

    const api = {
      getVariables,
      replaceVariables,
      insertOrAssignVariables,
      updateVariablesWith,
      getChatMessages,
      setChatMessages,
      getLastMessageId,
      getCurrentMessageId,
      getScriptId,
      getScriptName,
      substitudeMacros,
      substituteMacros: substitudeMacros,
      triggerSlash,
      injectPrompts,
      uninjectPrompts,
      waitGlobalInitialized,
      getCharWorldbookNames,
      getCharLorebooks,
      getCurrentCharPrimaryLorebook,
      getGlobalWorldbookNames,
      getWorldbookNames,
      getLorebooks: getWorldbookNames,
      getWorldbook,
      getLorebookEntries: getWorldbook,
      getChatWorldbookName,
      getTavernHelperVersion,
      getSillyTavernVersion,
      getTavernHelperExtensionId,
      getCharAvatarPath,
      errorCatched,
      replaceWorldbook,
      setLorebookEntries,
      updateWorldbookWith,
      createWorldbookEntries,
      deleteWorldbookEntries,
      eventOn,
      eventMakeFirst,
      eventOnce,
      eventOff,
      eventEmit,
      _emitLocal,
      tavern_events,
      _: lodash,
      z: miniZod,
      _state: state,
      _syncSnapshot(nextSnap) {
        if (!nextSnap || typeof nextSnap !== 'object') return;
        if (Array.isArray(nextSnap.messages)) state.messages = nextSnap.messages;
        if (Number.isFinite(Number(nextSnap.lastMessageId))) state.lastMessageId = Number(nextSnap.lastMessageId);
        if (nextSnap.chatVariables && typeof nextSnap.chatVariables === 'object') state.chatVariables = nextSnap.chatVariables;
        if (nextSnap.globalVariables && typeof nextSnap.globalVariables === 'object') state.globalVariables = nextSnap.globalVariables;
        if (nextSnap.worldbooks && typeof nextSnap.worldbooks === 'object') state.worldbooks = normalizeWorldbooks(nextSnap.worldbooks);
      },
    };
    return api;
  }

  function safeJsonForScript(obj) {
    return JSON.stringify(obj || {}).replace(/<\/script/gi, '<\\/script');
  }

  function buildTavernHelperInlineScript(frameId, snapshot) {
    return (
      '<script data-veyra-tavern-helper>' +
      '(function(){' +
      `var frameId=${JSON.stringify(frameId)};` +
      `var VARS_MSG_TYPE=${JSON.stringify(VARS_MSG_TYPE)};` +
      `var SLASH_MSG_TYPE=${JSON.stringify(SLASH_MSG_TYPE)};` +
      `var EMIT_MSG_TYPE=${JSON.stringify(EMIT_MSG_TYPE)};` +
      `var EVENT_MSG_TYPE=${JSON.stringify(EVENT_MSG_TYPE)};` +
      `var SET_MSGS_MSG_TYPE=${JSON.stringify(SET_MSGS_MSG_TYPE)};` +
      `var INJECT_PROMPTS_MSG_TYPE=${JSON.stringify(INJECT_PROMPTS_MSG_TYPE)};` +
      `var snap=${safeJsonForScript(snapshot)};` +
      `var createRuntime=${createTavernHelperRuntime.toString()};` +
      'var rt=createRuntime(snap,function(msg){msg.id=frameId;try{window.parent.postMessage(msg,"*");}catch(_){}});' +
      'if(typeof window._==="undefined")window._=rt._;' +
      'if(typeof window.z==="undefined")window.z=rt.z;' +
      'try{if(typeof window.SillyTavern==="undefined"&&window.parent&&window.parent.SillyTavern)window.SillyTavern=window.parent.SillyTavern;}catch(_){}' +
      'if(typeof window.toastr==="undefined"){' +
        'window.toastr={' +
          'info:function(m){rt.triggerSlash("/echo "+String(m||""));},' +
          'success:function(m){rt.triggerSlash("/echo "+String(m||""));},' +
          'warning:function(m){rt.triggerSlash("/echo "+String(m||""));},' +
          'error:function(m){rt.triggerSlash("/echo "+String(m||""));}' +
        '};' +
      '}' +
      'if(typeof window.$==="undefined"){' +
        'var jq=function(s){if(typeof s==="function"){if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",s,{once:true});else Promise.resolve().then(s);}return{length:0,on:function(){return this;},off:function(){return this;},append:function(){return this;},remove:function(){return this;},hide:function(){return this;},show:function(){return this;}};};' +
        'window.$=jq;window.jQuery=jq;' +
      '}' +
      'window.TavernHelper=rt;' +
      'window.tavern_events=rt.tavern_events;' +
      // 脚本按钮 API：卡片脚本常直接调用，缺了就 ReferenceError（appendExtensionsScriptButtons 等）
      'function noopButtons(){return [];}' +
      'window.appendInexistentScriptButtons=window.appendInexistentScriptButtons||noopButtons;' +
      'window.replaceScriptButtons=window.replaceScriptButtons||noopButtons;' +
      'window.getScriptButtons=window.getScriptButtons||noopButtons;' +
      'rt.appendInexistentScriptButtons=window.appendInexistentScriptButtons;' +
      'rt.replaceScriptButtons=window.replaceScriptButtons;' +
      'rt.getScriptButtons=window.getScriptButtons;' +
      // window.SillyTavern.getContext()：部分 MVU / 状态栏脚本只认这个入口，不认 TavernHelper
      'function stChatMessage(m,i){return {name:String(m&&m.name||""),is_user:(m&&m.role)==="user",' +
        'is_system:(m&&m.role)==="system",mes:String(m&&m.content||""),' +
        'swipes:Array.isArray(m&&m.swipes)?m.swipes.slice():undefined,' +
        'swipe_id:(m&&m.swipe_id)||0,extra:{variables:(m&&m.variables)||{}},id:(m&&m.id)||("m_"+i)};}' +
      'function stContext(){' +
        'var wb=rt.getCharWorldbookNames?rt.getCharWorldbookNames():{primary:"",additional:[]};' +
        'return {' +
          'chat:(rt._state&&rt._state.messages?rt._state.messages:[]).map(stChatMessage),' +
          'chatMetadata:{variables:(rt._state&&rt._state.chatVariables)||{}},' +
          'name1:rt._state?rt._state.userName:"",name2:rt._state?rt._state.charName:"",' +
          'characters:[{name:rt._state?rt._state.charName:"",data:{extensions:{world:(wb&&wb.primary)||""}}}],' +
          'characterId:0,' +
          'eventSource:{on:rt.eventOn,once:rt.eventOnce,off:rt.eventOff,emit:rt.eventEmit,makeFirst:rt.eventMakeFirst},' +
          'eventTypes:rt.tavern_events,event_types:rt.tavern_events,' +
          'substituteParams:rt.substitudeMacros,substituteMacros:rt.substitudeMacros,' +
          'saveChat:function(){return Promise.resolve();},' +
          'saveMetadata:function(){return Promise.resolve();},' +
          'saveMetadataDebounced:function(){return Promise.resolve();},' +
          'getRequestHeaders:function(){return {"Content-Type":"application/json"};}' +
        '};}' +
      'window.SillyTavern={getContext:stContext};' +
      'rt.getContext=stContext;' +
      '["getVariables","replaceVariables","insertOrAssignVariables","updateVariablesWith",' +
      '"getChatMessages","setChatMessages","getLastMessageId","getCurrentMessageId","getScriptId","getScriptName",' +
      '"substitudeMacros","substituteMacros","triggerSlash","injectPrompts","uninjectPrompts","waitGlobalInitialized",' +
      '"getCharWorldbookNames","getCharLorebooks","getCurrentCharPrimaryLorebook","getGlobalWorldbookNames","getWorldbookNames",' +
      '"getLorebooks","getWorldbook","getLorebookEntries","getChatWorldbookName",' +
      '"getTavernHelperVersion","getSillyTavernVersion","getTavernHelperExtensionId","getCharAvatarPath",' +
      '"errorCatched","replaceWorldbook","setLorebookEntries","updateWorldbookWith",' +
      '"createWorldbookEntries","deleteWorldbookEntries",' +
      '"eventOn","eventMakeFirst","eventOnce","eventOff","eventEmit"].forEach(function(k){' +
        'if(typeof window[k]==="undefined")window[k]=rt[k];' +
      '});' +
      'window.addEventListener("message",function(ev){' +
        'var d=ev&&ev.data;if(!d||d.type!==EVENT_MSG_TYPE)return;' +
        'if(d.snapshot)rt._syncSnapshot(d.snapshot);' +
        'if(d.event){' +
          'if(Array.isArray(d.args))rt._emitLocal.apply(null,[d.event].concat(d.args));' +
          'else if(d.payload!==undefined)rt._emitLocal(d.event,d.payload);' +
          'else rt._emitLocal(d.event);' +
        '}' +
      '});' +
      '})();' +
      '</script>'
    );
  }

  /**
   * 构造注入了主题基础适配、TavernHelper 轻量桥接与自适应高度 postMessage 脚本的 iframe srcdoc。
   */
  function buildSandboxedSrcdoc(htmlFragment, options) {
    const opts = options || {};
    const frameId = String(opts.frameId || `thf_${++frameSeq}`);
    const isDark = Boolean(opts.isDark);
    const textColor = String(opts.textColor || (isDark ? '#e6eaf2' : '#141821'));

    const baseStyle =
      '<style data-veyra-base>' +
      `:root{color-scheme:${isDark ? 'dark' : 'light'};}` +
      `html,body{margin:0;padding:0;background:transparent;color:${textColor};` +
      'font-family:"Inter","PingFang SC","Microsoft YaHei UI",system-ui,sans-serif;' +
      'overflow-x:hidden;overflow-y:hidden;box-sizing:border-box;}' +
      '*,*::before,*::after{box-sizing:border-box;}' +
      '</style>';

    const helperScript = buildTavernHelperInlineScript(frameId, opts.thSnapshot || {});
    // 虚拟存储垫片必须是 <head> 第一个 <script>：早于 jQuery、桥接和角色卡自己的脚本
    const cardId = resolveCardId(opts);
    const storageShim = buildVirtualStorageShimScript(cardId, loadCardVirtualStorage(cardId));
    // 紧跟垫片放错误捕获：卡片脚本一抛错，父页面控制台就能看到 [theater-card-iframe-err]
    const errorTrap = buildCardErrorTrapScript(frameId);
    // jQuery 必须排在 helper 之前：helper 里有个 `$` 兜底桩，
    // 真 jQuery 先到，兜底桩才不会顶掉它（见 buildTavernHelperInlineScript 的 typeof window.$ 判断）。
    // 卡片的脚本常常是以 <script src> / 动态 import 形式外挂的，正文里看不到 "Vue"，
    // 靠文本探测会漏（原神卡 mvu_zod.js 就是外部脚本，报 Vue is not defined）。
    // Vue 一律给；jQuery 仍然按引用判断（87KB × 每个 iframe 太重）。
    const jqueryTag = (opts.jquery === false || !referencesJQuery(htmlFragment))
      ? ''
      : buildJQueryScriptTag({ source: opts.jquerySource });
    const vueTag = (opts.vue === false || !vueVendorCache.text) ? '' : buildVueScriptTag(vueVendorCache.text);
    const yamlTag = (opts.yaml === false || !yamlVendorCache.text) ? '' : buildYamlScriptTag(yamlVendorCache.text);
    const headInject = storageShim + errorTrap + jqueryTag + vueTag + yamlTag + baseStyle + helperScript;

    const resizeScript =
      '<script data-veyra-resize>' +
      '(function(){' +
      `var id=${JSON.stringify(frameId)};` +
      `var type=${JSON.stringify(RESIZE_MSG_TYPE)};` +
      'var last=0;' +
      'function measure(){' +
        'var b=document.body,d=document.documentElement;' +
        'var h=Math.max(b?b.scrollHeight:0,b?b.offsetHeight:0,d?d.scrollHeight:0);' +
        'if(h>0&&Math.abs(h-last)>=2){last=h;try{window.parent.postMessage({type:type,id:id,height:h},"*");}catch(_){}}' +
      '}' +
      'if(typeof ResizeObserver!=="undefined"){try{var ro=new ResizeObserver(measure);ro.observe(document.documentElement);if(document.body)ro.observe(document.body);}catch(_){}}' +
      'if(typeof MutationObserver!=="undefined"){try{var mo=new MutationObserver(measure);mo.observe(document.documentElement,{childList:true,subtree:true,attributes:true,characterData:true});}catch(_){}}' +
      'window.addEventListener("load",measure);' +
      'document.addEventListener("DOMContentLoaded",measure);' +
      'setTimeout(measure,0);setTimeout(measure,120);setTimeout(measure,450);' +
      '})();' +
      '</script>';

    const frag = String(htmlFragment || '');
    if (/<html[\s>]/i.test(frag) || /<!doctype\s+html/i.test(frag)) {
      let doc = frag;
      if (/<head[\s>]/i.test(doc)) {
        doc = doc.replace(/<head([^>]*)>/i, `<head$1>${REFERRER_META}${headInject}`);
      } else if (/<html[^>]*>/i.test(doc)) {
        doc = doc.replace(/<html([^>]*)>/i, `<html$1><head>${REFERRER_META}${headInject}</head>`);
      } else {
        doc = REFERRER_META + headInject + doc;
      }
      if (/<\/body>/i.test(doc)) {
        doc = doc.replace(/<\/body>/i, `${resizeScript}</body>`);
      } else if (/<\/html>/i.test(doc)) {
        doc = doc.replace(/<\/html>/i, `${resizeScript}</html>`);
      } else {
        doc = doc + resizeScript;
      }
      return doc;
    }

    return (
      '<!DOCTYPE html><html><head>' +
      REFERRER_META +
      '<meta charset="utf-8" />' +
      '<meta name="viewport" content="width=device-width,initial-scale=1" />' +
      headInject +
      '</head><body>' +
      frag +
      resizeScript +
      '</body></html>'
    );
  }

  function detectDarkTheme() {
    if (typeof document === 'undefined') return false;
    const rootEl = document.documentElement;
    const attr = (rootEl && (rootEl.dataset.theme || rootEl.getAttribute('data-color-scheme'))) || '';
    if (attr.toLowerCase().includes('dark')) return true;
    if (document.body && document.body.classList.contains('dark')) return true;
    try {
      const bg = getComputedStyle(rootEl).getPropertyValue('--text').trim();
      if (bg && /^#[defDEF]/.test(bg)) return true;
    } catch (_) { /* 忽略 */ }
    return false;
  }

  /**
   * 完整展示层管线：正则替换 -> 混合分段 -> Markdown + <iframe sandbox="allow-scripts">。
   */
  function renderMessageWithRegex(rawText, options) {
    const opts = options || {};
    const scripts = Array.isArray(opts.scripts) ? opts.scripts : [];
    const renderMarkdown = typeof opts.renderMarkdown === 'function'
      ? opts.renderMarkdown
      : (s) => s;
    const isStreaming = Boolean(opts.isStreaming);
    const isDark = opts.isDark !== undefined ? Boolean(opts.isDark) : detectDarkTheme();
    const textColor = opts.textColor || '';

    const transformed = applyRegexScripts(rawText, scripts, {
      role: opts.role || 'assistant',
      depth: opts.depth || 0,
      charName: opts.charName || '',
      userName: opts.userName || '',
      markHtml: true,
    });

    const segments = segmentMixedContent(transformed);
    if (!segments.length) return '';

    const parts = [];
    for (const seg of segments) {
      if (seg.type === 'markdown') {
        parts.push(renderMarkdown(seg.content));
      } else if (isStreaming) {
        parts.push('<div class="th-frame-pending">状态栏渲染中，生成完成后自动展示…</div>');
      } else {
        const frameId = `thf_${++frameSeq}`;
        const srcdoc = buildSandboxedSrcdoc(seg.content, {
          frameId,
          isDark,
          textColor,
          thSnapshot: opts.thSnapshot || null,
          cardId: opts.cardId,
          jquerySource: opts.jquerySource,
          jquery: opts.jquery,
        });
        // 默认严格仅启用 allow-scripts；仅当用户针对单张可信角色卡显式开启同源桥接时附加 allow-same-origin
        const sandboxAttr = opts.allowSameOrigin ? 'allow-scripts allow-same-origin' : 'allow-scripts';
        parts.push(
          '<div class="th-frame-wrap">' +
            `<iframe class="th-html-frame" data-frame-id="${escapeAttr(frameId)}" ` +
            `sandbox="${sandboxAttr}" scrolling="no" srcdoc="${escapeAttr(srcdoc)}"></iframe>` +
          '</div>'
        );
      }
    }

    return parts.join('');
  }

  function setIframeBridgeHandlers(handlers) {
    bridgeHandlers = Object.assign({
      onVarsUpdate: null,
      onTriggerSlash: null,
      onSetChatMessages: null,
      onInjectPrompts: null,
      onScriptError: null,
      onWorldbookReplace: null,
    }, handlers || {});
  }

  function broadcastToIframes(event, payloadOrArgs, snapshot, excludeFrameId) {
    if (typeof document === 'undefined') return;
    const msg = { type: EVENT_MSG_TYPE, event, snapshot: snapshot || null };
    if (Array.isArray(payloadOrArgs)) msg.args = payloadOrArgs;
    else if (payloadOrArgs !== undefined) msg.payload = payloadOrArgs;
    document.querySelectorAll('iframe.th-html-frame, iframe.th-script-runner').forEach((frame) => {
      if (excludeFrameId && frame.dataset && frame.dataset.frameId === excludeFrameId) return;
      try {
        if (frame.contentWindow) {
          frame.contentWindow.postMessage(msg, '*');
        }
      } catch (_) { /* 忽略 */ }
    });
  }

  /**
   * 父页面监听 iframe 消息：高度自适应、变量写回、跨 iframe 事件广播、脚本错误与 triggerSlash 转发。
   * 仅校验 event.source === iframe.contentWindow 与 frameId，兼容 Android WebView origin === "null"。
   */
  // ── 沙盒 iframe 的虚拟 localStorage / sessionStorage ───────────────────────
  // sandbox="allow-scripts" 没有 allow-same-origin，真 localStorage 会抛 SecurityError，
  // 互动卡的「已阅读并同意」按钮就直接中断了。这里按 cardId 做父页面隔离存储 + iframe 垫片。
  // 绝不给 iframe 加 allow-same-origin（角色卡脚本就能碰到主页面的 API Key）。
  const VIRTUAL_STORAGE_MSG_TYPE = 'veyra-th-localstorage';
  const CARD_ERR_MSG_TYPE = 'veyra-card-error';
  // 防盗链：MVU 状态栏里很多立绘走外链图床，带 referrer 会被拒 → 随机裂图
  const REFERRER_META = '<meta name="referrer" content="no-referrer" />';

  // 部分状态栏 / MVU Zod 脚本直接拿全局 Vue（酒馆里确实有），沙盒里没有就 Uncaught ReferenceError。
  // 直接用 \bVue\b 判定：脚本可能只是 Vue.version / 把 Vue 传进函数，列表法会漏。
  const VUE_TAG_RE = /\bVue\b/;
  const vueVendorCache = { text: '' };

  function referencesVue(html) {
    return VUE_TAG_RE.test(String(html || ''));
  }

  /** 带 HTTP 缓存地取一次 vendored Vue 3 全局构建。 */
  async function loadVueSource() {
    if (vueVendorCache.text) return vueVendorCache.text;
    const resp = await fetch('/static/theater/vendor/vue.global.prod.js', { credentials: 'same-origin' });
    if (!resp.ok) throw new Error(`Vue 资源加载失败（HTTP ${resp.status}）`);
    vueVendorCache.text = await resp.text();
    return vueVendorCache.text;
  }

  function buildVueScriptTag(source) {
    if (source) vueVendorCache.text = String(source);
    return `<script data-veyra-vue>${String(source || vueVendorCache.text || '').replace(/<\/script/gi, '<\\/script')}</script>`;
  }

  // 酒馆全局的 js-yaml（window.YAML）：世界书/开关脚本常用 YAML.load 解析卡里的配置
  const yamlVendorCache = { text: '' };

  async function loadYamlSource() {
    if (yamlVendorCache.text) return yamlVendorCache.text;
    const resp = await fetch('/static/theater/vendor/js-yaml.min.js', { credentials: 'same-origin' });
    if (!resp.ok) throw new Error(`YAML 资源加载失败（HTTP ${resp.status}）`);
    yamlVendorCache.text = await resp.text();
    return yamlVendorCache.text;
  }

  function buildYamlScriptTag(source) {
    if (source) yamlVendorCache.text = String(source);
    // js-yaml 的浏览器构建只挂 window.jsyaml（小写），酒馆把它别名成 window.YAML；
    // 不补这一行，脚本里 YAML.load 一定 ReferenceError
    const alias = '<script data-veyra-yaml-alias>(function(){' +
      'try{if(typeof window.YAML==="undefined"){' +
        'window.YAML=window.jsyaml||window.yaml||window.Yaml||null;' +
      '}}catch(_){}})();</script>';
    return `<script data-veyra-yaml>${String(source || yamlVendorCache.text || '').replace(/<\/script/gi, '<\\/script')}</script>` + alias;
  }

  /**
   * 卡片 iframe 的错误透传：任何未捕获异常 / Promise 拒绝都 postMessage 给父页面，
   * 父页面用 console.warn('[theater-card-iframe-err]', ...) 打出来，F12 直接看到行号。
   */
  function buildCardErrorTrapScript(frameId) {
    return '<script data-veyra-card-error-trap>' +
      '(function(){' +
      `var id=${JSON.stringify(String(frameId || ''))};` +
      `var t=${JSON.stringify(CARD_ERR_MSG_TYPE)};` +
      'function send(p){try{p.id=id;window.parent.postMessage(p,"*");}catch(_){}}' +
      'window.addEventListener("error",function(e){send({type:t,kind:"error",' +
        'message:String((e&&e.message)||""),source:String((e&&e.filename)||""),' +
        'line:(e&&e.lineno)||0,column:(e&&e.colno)||0,stack:(e&&e.error&&e.error.stack)?String(e.error.stack).slice(0,800):""});});' +
      'window.addEventListener("unhandledrejection",function(e){var r=e&&e.reason;' +
        'send({type:t,kind:"rejection",message:(r&&r.message)?String(r.message):String(r||""),' +
        'stack:(r&&r.stack)?String(r.stack).slice(0,800):""});});' +
      '})();' +
      '</script>';
  }

  function cardStorageKey(cardId) {
    return `veyra_theater_card_ls::${String(cardId || 'default')}`;
  }

  /** 父页面的 localStorage（Node 单测没有 window，直接返回 null，避免碰到全局 getter）。 */
  function parentLocalStorage() {
    if (typeof window === 'undefined') return null;
    try {
      return window.localStorage || null;
    } catch (_) {
      return null;
    }
  }

  function loadCardVirtualStorage(cardId) {
    try {
      const storage = parentLocalStorage();
      if (!storage) return {};
      const raw = storage.getItem(cardStorageKey(cardId));
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function saveCardVirtualStorage(cardId, dataObj) {
    try {
      const storage = parentLocalStorage();
      if (!storage) return;
      storage.setItem(cardStorageKey(cardId), JSON.stringify(dataObj || {}));
    } catch (err) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn('[theater] saveCardVirtualStorage failed:', err);
      }
    }
  }

  /** 父页面收到 iframe 的存储变更消息后合并落盘（不校验 origin，兼容 Android WebView）。 */
  function applyVirtualStorageMessage(data) {
    const cardId = String((data && data.cardId) || 'default');
    const op = String((data && data.op) || '');
    const current = loadCardVirtualStorage(cardId);
    if (op === 'set' && typeof data.key === 'string') {
      current[data.key] = String(data.value === undefined || data.value === null ? '' : data.value);
    } else if (op === 'remove' && typeof data.key === 'string') {
      delete current[data.key];
    } else if (op === 'clear') {
      Object.keys(current).forEach((key) => { delete current[key]; });
    } else {
      return false;
    }
    saveCardVirtualStorage(cardId, current);
    return true;
  }

  /** 垫片 JS 本体（不含 <script> 标签，便于 Node 单测直接执行）。 */
  function buildVirtualStorageShimCode(cardId, seed) {
    const safeCardIdJson = JSON.stringify(String(cardId || 'default')).replace(/<\//g, '<\\/');
    const safeSeedJson = JSON.stringify(seed && typeof seed === 'object' ? seed : {}).replace(/<\//g, '<\\/');
    return (
      '(function(){' +
      `var CARD_ID=${safeCardIdJson};` +
      `var MSG_TYPE=${JSON.stringify(VIRTUAL_STORAGE_MSG_TYPE)};` +
      `var initialData=${safeSeedJson};` +
      'function createVirtualStorage(seedData,persistToParent){' +
        'var store=Object.create(null);' +
        'if(seedData&&typeof seedData==="object"){Object.keys(seedData).forEach(function(k){store[String(k)]=String(seedData[k]);});}' +
        'function notify(op,key,value){if(!persistToParent)return;try{window.parent.postMessage({type:MSG_TYPE,cardId:CARD_ID,op:op,key:key,value:value},"*");}catch(_){}}' +
        'var api={' +
          'getItem:function(k){var key=String(k);return Object.prototype.hasOwnProperty.call(store,key)?store[key]:null;},' +
          'setItem:function(k,v){var key=String(k);var val=String(v);store[key]=val;notify("set",key,val);},' +
          'removeItem:function(k){var key=String(k);var had=Object.prototype.hasOwnProperty.call(store,key);delete store[key];if(had)notify("remove",key,null);},' +
          'clear:function(){Object.keys(store).forEach(function(k){delete store[k];});notify("clear",null,null);},' +
          'key:function(index){var keys=Object.keys(store);return index>=0&&index<keys.length?keys[index]:null;}' +
        '};' +
        'Object.defineProperty(api,"length",{get:function(){return Object.keys(store).length;},enumerable:true});' +
        'return new Proxy(api,{' +
          'get:function(target,prop){if(prop in target){var v=target[prop];return typeof v==="function"?v.bind(target):v;}' +
            'if(typeof prop==="string"&&Object.prototype.hasOwnProperty.call(store,prop))return store[prop];return undefined;},' +
          'set:function(target,prop,value){if(typeof prop==="string"&&!(prop in target)){target.setItem(prop,value);return true;}return false;},' +
          'deleteProperty:function(target,prop){if(typeof prop==="string"&&!(prop in target)){target.removeItem(prop);return true;}return true;},' +
          'ownKeys:function(){return Object.keys(store);},' +
          'getOwnPropertyDescriptor:function(target,prop){if(typeof prop==="string"&&Object.prototype.hasOwnProperty.call(store,prop)){return {enumerable:true,configurable:true,value:store[prop]};}return Object.getOwnPropertyDescriptor(target,prop);}' +
        '});' +
      '}' +
      // 优先装在 window 实例上；某些 WebView 里 window 上的属性是只读 getter，
      // 退一步装到 Window.prototype 上，保证卡片脚本拿到的 localStorage 一定是垫片
      'var LS=createVirtualStorage(initialData,true),SS=createVirtualStorage({},false);' +
      'function install(k,v){' +
        'try{Object.defineProperty(window,k,{value:v,configurable:true,enumerable:true});return;}catch(_){}' +
        'try{Object.defineProperty(Window.prototype,k,{get:function(){return v;},configurable:true,enumerable:true});}catch(__){}' +
      '}' +
      'install("localStorage",LS);install("sessionStorage",SS);' +
      '})();'
    );
  }

  /** 供 srcdoc 最顶部插入的 <script> 标签。 */
  function buildVirtualStorageShimScript(cardId, seed) {
    return '<script data-veyra-virtual-storage>' + buildVirtualStorageShimCode(cardId, seed) + '</script>';
  }

  /** 解析 iframe 该用哪个 cardId：显式传入 > 快照里的 cardId > default。 */
  function resolveCardId(options) {
    const opts = options || {};
    if (typeof opts.cardId === 'string' && opts.cardId) return opts.cardId;
    const snap = opts.thSnapshot || opts.snapshot;
    if (snap && typeof snap.cardId === 'string' && snap.cardId) return snap.cardId;
    return 'default';
  }

  function installIframeResizeListener(handlers) {
    if (handlers) setIframeBridgeHandlers(handlers);
    if (listenerInstalled || typeof window === 'undefined' || typeof document === 'undefined') {
      return;
    }
    listenerInstalled = true;
    window.addEventListener('message', (event) => {
      const data = event && event.data;
      // 卡片 iframe 的报错：转成父页面控制台的一条 warn，F12 直接看到行号
      if (data && data.type === CARD_ERR_MSG_TYPE) {
        try {
          console.warn(
            '[theater-card-iframe-err]',
            data.kind || 'error',
            data.message || '',
            data.source ? `${data.source}:${data.line || 0}:${data.column || 0}` : '',
            data.stack || ''
          );
        } catch (_) { /* 忽略 */ }
        return;
      }
      // 世界书动态更新：脚本侧 replaceWorldbook / setLorebookEntries 发过来，父页面负责落盘
      if (data && data.type === 'veyra-th-worldbook-replace') {
        const sink = (bridgeHandlers && typeof bridgeHandlers.onWorldbookReplace === 'function')
          ? bridgeHandlers.onWorldbookReplace
          : null;
        if (sink) {
          try {
            Promise.resolve(sink(String(data.name || ''), Array.isArray(data.entries) ? data.entries : []))
              .catch((err) => {
                try { console.warn('[theater] 世界书更新落盘失败:', err); } catch (_) {}
              });
          } catch (err) {
            try { console.warn('[theater] 世界书更新失败:', err); } catch (_) {}
          }
        }
        return;
      }
      // 虚拟存储：任何活跃剧场 iframe 都能发，先于 frameId 校验处理
      if (data && data.type === VIRTUAL_STORAGE_MSG_TYPE) {
        applyVirtualStorageMessage(data);
        return;
      }
      if (!data || typeof data.id !== 'string') return;
      if (
        data.type !== RESIZE_MSG_TYPE
        && data.type !== VARS_MSG_TYPE
        && data.type !== SLASH_MSG_TYPE
        && data.type !== EMIT_MSG_TYPE
        && data.type !== SET_MSGS_MSG_TYPE
        && data.type !== INJECT_PROMPTS_MSG_TYPE
        && data.type !== SCRIPT_ERR_MSG_TYPE
      ) return;

      const safeId = (typeof CSS !== 'undefined' && CSS.escape)
        ? CSS.escape(data.id)
        : data.id.replace(/[^a-zA-Z0-9_-]/g, '');
      const frame = document.querySelector(`iframe[data-frame-id="${safeId}"]`);
      if (!frame || event.source !== frame.contentWindow) return;

      if (data.type === RESIZE_MSG_TYPE) {
        const rawH = Number(data.height);
        if (!Number.isFinite(rawH) || rawH <= 0) return;
        const clamped = Math.max(MIN_IFRAME_HEIGHT, Math.min(MAX_IFRAME_HEIGHT, Math.ceil(rawH)));
        frame.style.height = `${clamped}px`;
      } else if (data.type === VARS_MSG_TYPE && typeof bridgeHandlers.onVarsUpdate === 'function') {
        bridgeHandlers.onVarsUpdate(data);
      } else if (data.type === SLASH_MSG_TYPE && typeof bridgeHandlers.onTriggerSlash === 'function') {
        bridgeHandlers.onTriggerSlash(String(data.command || ''));
      } else if (data.type === SET_MSGS_MSG_TYPE && typeof bridgeHandlers.onSetChatMessages === 'function') {
        bridgeHandlers.onSetChatMessages(data);
      } else if (data.type === INJECT_PROMPTS_MSG_TYPE && typeof bridgeHandlers.onInjectPrompts === 'function') {
        bridgeHandlers.onInjectPrompts(data);
      } else if (data.type === EMIT_MSG_TYPE && data.event) {
        // 中央事件总线：将任意 iframe 的 eventEmit 转发给其余所有活跃 iframe（排除发送者防止回环）
        broadcastToIframes(data.event, Array.isArray(data.args) ? data.args : [], null, data.id);
      } else if (data.type === SCRIPT_ERR_MSG_TYPE && typeof bridgeHandlers.onScriptError === 'function') {
        bridgeHandlers.onScriptError(data);
      }
    });
  }

  return {
    RESIZE_MSG_TYPE,
    VARS_MSG_TYPE,
    SLASH_MSG_TYPE,
    EMIT_MSG_TYPE,
    EVENT_MSG_TYPE,
    SCRIPT_ERR_MSG_TYPE,
    MIN_IFRAME_HEIGHT,
    MAX_IFRAME_HEIGHT,
    parseRegexPattern,
    normalizeRegexScripts,
    looksLikeHtmlFragment,
    shouldRunScript,
    applyRegexScripts,
    segmentMixedContent,
    createTavernHelperRuntime,
    buildTavernHelperInlineScript,
    referencesJQuery,
    resolveJQuerySource,
    buildJQueryScriptTag,
    referencesVue,
    loadVueSource,
    buildVueScriptTag,
    loadYamlSource,
    buildYamlScriptTag,
    cardStorageKey,
    loadCardVirtualStorage,
    saveCardVirtualStorage,
    applyVirtualStorageMessage,
    buildVirtualStorageShimCode,
    buildVirtualStorageShimScript,
    buildCardErrorTrapScript,
    buildSandboxedSrcdoc,
    renderMessageWithRegex,
    setIframeBridgeHandlers,
    broadcastToIframes,
    installIframeResizeListener,
  };
});
