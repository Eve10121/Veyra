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
  // 手机窄屏排版换行较多，长开局页/多段状态栏极易超过 2400px 被截断，放宽上限至 12000px（仍防无限增高环路）
  const MAX_IFRAME_HEIGHT = 12000;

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

  // 历史快照以 JSON 为主。用单引号包裹时只转义对应的定界符，避免每个 JSON 双引号膨胀为六个字符。
  function srcdocAttribute(doc, snapshot) {
    if (!displaySnapshots.has(snapshot)) return '"' + escapeAttr(doc) + '"';
    return "'" + doc.replace(/&/g, '&amp;').replace(/'/g, '&#39;')
      .replace(/</g, '&lt;').replace(/>/g, '&gt;') + "'";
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
    const context = ctx || {};
    const mode = context.mode || 'display';
    if (context.isEdit && !script.runOnEdit) return false;
    // 旧版 0 迁移为显示 + 发给模型，旧版独立 4 迁移为 Slash；不改动导入的对象。
    let placement = Array.isArray(script.placement) ? script.placement.map(Number) : [2];
    const legacy = placement.includes(0);
    if (legacy) placement = placement.length === 1 ? [1, 2, 3, 5, 6] : placement.filter(n => n !== 0);
    if (placement.includes(4)) placement = placement.length === 1 ? [3] : placement.filter(n => n !== 4);
    const target = Number(context.placement ?? (context.role === 'user' ? 1 : 2));
    if (target === 0 ? !legacy : !placement.includes(target)) return false;
    const display = legacy || script.markdownOnly === true;
    const prompt = legacy || script.promptOnly === true;
    if (mode === 'source') {
      if (display || prompt) return false;
    } else if (mode === 'prompt') {
      if (!prompt) return false;
    } else if (!display && (prompt || context.sourceApplied || mode === 'markdown')) {
      return false;
    }

    const depth = ctx && Number.isFinite(Number(ctx.depth)) ? Number(ctx.depth) : 0;
    if (script.minDepth !== null && script.minDepth !== undefined && script.minDepth !== '') {
      const minD = Number(script.minDepth);
      if (Number.isFinite(minD) && depth < minD) return false;
    }
    if (script.maxDepth !== null && script.maxDepth !== undefined && script.maxDepth !== '') {
      const maxD = Number(script.maxDepth);
      if (Number.isFinite(maxD) && maxD >= 0 && depth > maxD) return false;
    }
    return true;
  }

  function substituteMacros(text, vars) {
    let out = String(text || '');
    if (!out || !vars) return out;
    if (vars.charName) {
      out = out
        .replace(/\{\{\s*char\s*\}\}/gi, () => String(vars.charName))
        .replace(/<(?:BOT|CHAR)>/gi, () => String(vars.charName));
    }
    if (vars.userName) {
      out = out
        .replace(/\{\{\s*user\s*\}\}/gi, () => String(vars.userName))
        .replace(/<USER>/gi, () => String(vars.userName));
    }
    return out;
  }

  function escapeRegexValue(value) {
    const controls = { '\n': 'n', '\r': 'r', '\t': 't', '\v': 'v', '\f': 'f', '\0': '0' };
    return String(value).replace(/[\n\r\t\v\f\0.^$*+?{}[\]\\/|()]/g, c => '\\' + (controls[c] || c));
  }

  function expandScriptText(text, vars, escape) {
    if (!vars) return text;
    const expand = typeof vars.substituteParams === 'function'
      ? vars.substituteParams : s => substituteMacros(s, vars);
    if (!escape) return String(expand(text) ?? '');
    // 仅转义宏值，不转义作者写的分组、锚点和 flags。识别带嵌套参数的宏。
    let start = 0, depth = 0, cursor = 0, result = '';
    const tokens = /\{\{|\}\}|<(?:BOT|CHAR|USER)>/gi;
    for (const m of text.matchAll(tokens)) {
      if (m[0] === '{{') { if (depth++ === 0) start = m.index; continue; }
      if (m[0] === '}}') { if (!depth || --depth) continue; }
      else if (depth) continue;
      else start = m.index;
      const end = m.index + m[0].length;
      const macro = text.slice(start, end);
      const value = String(expand(macro) ?? '');
      result += text.slice(cursor, start) + (value === macro ? macro : escapeRegexValue(value));
      cursor = end;
    }
    return result + text.slice(cursor);
  }

  function expandReplacement(template, fullMatch, captures, vars, groups, trims) {
    // 同一遍处理 {{match}} 和 $0，防止正文里的 $1 再次充当占位符。
    const expanded = template.replace(/\{\{\s*match\s*\}\}|\$(\$|&|<([^>]+)>|[0-9]+)/gi, (token, key, groupName) => {
      if (key === '$') return '$';
      let value = fullMatch;
      if (groupName !== undefined) {
        value = groups && Object.prototype.hasOwnProperty.call(groups, groupName) ? groups[groupName] : '';
      } else if (key && key !== '&' && Number(key) > 0) value = captures[Number(key) - 1];
      value = String(value ?? '');
      for (const trim of trims) value = value.split(trim).join('');
      return value;
    });
    return expandScriptText(expanded, vars, false);
  }

  // 有些预设用“从开头到思考结束标签”兼容省略开标签的回复。
  // 正文在思考块之前时，只有边界完整、第一组确实吞了整个前缀才收窄匹配。
  function replacePairedThoughts(match, prefix, rule, format) {
    if (typeof prefix !== 'string' || !prefix.includes('<')) return null;
    const end = /<\/((?:think|reasoning)[\w~-]*)\s*>\s*$/i.exec(match);
    if (!end || prefix !== match.slice(0, end.index)) return null;
    const single = new RegExp(rule.source, rule.flags.replace(/[gy]/g, ''));
    const blocks = [];
    let start = -1, cursor = 0;
    for (const tag of match.matchAll(/<(\/?)((?:think|reasoning)[\w~-]*)(?:\s[^<>]*)?>/gi)) {
      if (tag[2].toLowerCase() !== end[1].toLowerCase()) return null;
      if (!tag[1]) {
        if (start !== -1) return null;
        start = tag.index;
      } else {
        if (start === -1) return null;
        const to = tag.index + tag[0].length;
        const block = match.slice(start, to);
        const hit = single.exec(block);
        if (!hit || hit[0] !== block) return null;
        blocks.push({ before: match.slice(cursor, start), hit });
        cursor = to;
        start = -1;
      }
    }
    if (start !== -1 || !blocks.length || (blocks.length === 1 && !blocks[0].before)) return null;
    // 先核实所有块，再展开替换模板，防止带副作用的宏重复执行。
    return blocks.map(({ before, hit }) => before + format(hit[0], hit.slice(1), hit.groups)).join('');
  }

  function isHtmlReplacement(template, result) {
    if (!looksLikeHtmlFragment(result)) return false;
    // 独立界面可以来自模板或完整的捕获块。纯文本规则回填的正文可能自带内联 div，
    // 这时后续正则仍需要访问整条消息中的思考、变量与面板占位符。
    if (template.includes('```') || looksLikeHtmlFragment(template)) return true;
    return /^\s*(?:```|<!doctype\s+html|<(?:html|head)\b)/i.test(result) ||
      /^\s*<(div|section|article|table|header|main|aside|details|svg|canvas|style|script)\b[^>]*>[\s\S]*<\/\1>\s*$/i.test(result);
  }

  function applySingleScript(text, script, options) {
    const vars = options && options.vars;
    try {
      const mode = Number(script.substituteRegex);
      const rawFind = mode === 1 || mode === 2
        ? expandScriptText(script.findRegex, vars, mode === 2) : script.findRegex;
      const re = parseRegexPattern(rawFind);
      if (!re) return text;
      const trims = Array.isArray(script.trimStrings)
        ? script.trimStrings.map(s => expandScriptText(String(s || ''), vars, false)).filter(Boolean)
        : [];
      const replaceTpl = typeof script.replaceString === 'string' ? script.replaceString : '';
      const markHtml = Boolean(options && options.markHtml);
      const protectThoughts = options?.assistant && /think|reasoning/i.test(re.source);
      function format(fullMatch, captures, groups) {
        const replaced = expandReplacement(replaceTpl, fullMatch, captures, vars, groups, trims);
        if (markHtml && isHtmlReplacement(replaceTpl, replaced)) {
          // 剥离酒馆正则 replaceString 常见的外层 ```html ... ``` 围栏，
          // 并把围栏前后的透传内容（如链式多面板状态栏的 <StatusPlaceHolderImpl/>）留在 HTML_START/END 之外，
          // 既避免正文多出孤立反引号，又让后续正则继续消费链式占位符。
          const fenced = replaced.match(/^([\s\S]*?)```(?:html)?[ \t]*\r?\n([\s\S]*)\r?\n?```([\s\S]*)$/i);
          if (fenced && fenced[1].indexOf('```') === -1 && fenced[3].indexOf('```') === -1 && looksLikeHtmlFragment(fenced[2])) {
            return `${fenced[1]}${HTML_START}${fenced[2]}${HTML_END}${fenced[3]}`;
          }
          return `${HTML_START}${replaced}${HTML_END}`;
        }
        return replaced;
      }
      return String(text).replace(re, (match, ...args) => {
        const groups = typeof args.at(-1) === 'object' ? args.pop() : null;
        const captures = args.slice(0, -2); // 跳过 offset 和原文
        if (protectThoughts) {
          const narrowed = replacePairedThoughts(match, captures[0], re, format);
          if (narrowed !== null) return narrowed;
        }
        return format(match, captures, groups);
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
    const vars = (context.charName || context.userName || context.substituteParams) ? context : null;
    const expandBody = vars && context.mode !== 'source';
    let current = expandBody ? substituteMacros(rawText, vars) : String(rawText || '');
    if (!current || !Array.isArray(scripts) || !scripts.length) {
      return current;
    }
    const assistant = context.mode !== 'source' && (context.role || 'assistant') === 'assistant' &&
      Number(context.placement ?? 2) === 2;
    const options = { markHtml: context.markHtml !== false, vars, assistant };

    const sentinelSplitRe = new RegExp(`${HTML_START}[\\s\\S]*?${HTML_END}`, 'g');
    for (const script of scripts) {
      if (!shouldRunScript(script, context)) continue;
      // 用唯一占位符保护已标记的 HTML 沙盒块，让整条消息仍保持单一字符串执行正则，
      // 既防止后续正则破坏已生成的 HTML/JS，又避免 ^...$ 锚点正则在分段上重复触发多次。
      if (current.indexOf(HTML_START) !== -1) {
        const slots = [];
        const masked = current.replace(sentinelSplitRe, (block) => {
          const token = `\u0001VEYRA_HTML_SLOT_${slots.length}\u0001`;
          slots.push(block);
          return token;
        });
        let next = applySingleScript(masked, script, options);
        for (let i = 0; i < slots.length; i += 1) {
          const token = `\u0001VEYRA_HTML_SLOT_${i}\u0001`;
          next = next.split(token).join(slots[i]);
        }
        current = next;
      } else {
        const previous = current;
        current = applySingleScript(current, script, options);
        if (current !== previous) context.traceRegex?.(script, context.mode, context.placement ?? (context.role === 'user' ? 1 : 2));
      }
    }
    return expandBody ? substituteMacros(current, vars) : current;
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
      scriptVariables: (snap.scriptVariables && typeof snap.scriptVariables === 'object') ? snap.scriptVariables : {},
      extensionSettings: (snap.extensionSettings && typeof snap.extensionSettings === 'object') ? snap.extensionSettings : {},
      charName: String(snap.charName || '角色'),
      userName: String(snap.userName || '你'),
      cardId: String(snap.cardId || ''),
      cardAvatar: String(snap.cardAvatar || (snap.cardId ? `${snap.cardId}.png` : `${snap.charName || 'character'}.png`)),
      chatId: String(snap.chatId || ''),
      scriptId: String(snap.scriptId || ''),
      scriptName: String(snap.scriptName || ''),
      worldbooks: normalizeWorldbooks(snap.worldbooks),
    };

    const isPlain = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v)
      && !(v instanceof Set) && !(v instanceof Map) && !(v instanceof Date) && !(v instanceof RegExp);
    const cloneDeep = (v) => {
      if (v === null || typeof v !== 'object') return v;
      if (Array.isArray(v)) return v.map(cloneDeep);
      if (v instanceof Date) return new Date(v.getTime());
      if (v instanceof RegExp) return new RegExp(v.source, v.flags);
      if (v instanceof Set) return new Set(Array.from(v, cloneDeep));
      if (v instanceof Map) return new Map(Array.from(v.entries(), ([mk, mv]) => [cloneDeep(mk), cloneDeep(mv)]));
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
      c[ks[ks.length - 1]] = v;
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

    function createLodashChain(initialVal) {
      let cur = initialVal;
      const toArr = (v) => (Array.isArray(v) ? v : (v && typeof v === 'object' ? Object.values(v) : []));
      const wrap = (next) => createLodashChain(next);
      const chainObj = {
        value: () => cur,
        chain: () => chainObj,
        filter: (fn) => wrap(toArr(cur).filter(typeof fn === 'function' ? fn : Boolean)),
        map: (fn) => wrap(toArr(cur).map(typeof fn === 'function' ? fn : (x) => (x && fn ? x[fn] : x))),
        find: (fn) => toArr(cur).find(typeof fn === 'function' ? fn : Boolean),
        findLast: (fn) => {
          const arr = toArr(cur);
          const pred = typeof fn === 'function' ? fn : Boolean;
          for (let i = arr.length - 1; i >= 0; i -= 1) if (pred(arr[i], i, arr)) return arr[i];
          return undefined;
        },
        first: () => toArr(cur)[0],
        head: () => toArr(cur)[0],
        last: () => { const arr = toArr(cur); return arr.length ? arr[arr.length - 1] : undefined; },
        uniq: () => wrap(Array.from(new Set(toArr(cur)))),
        compact: () => wrap(toArr(cur).filter(Boolean)),
        flatten: () => wrap([].concat(...toArr(cur))),
        reverse: () => wrap(toArr(cur).slice().reverse()),
        slice: (s, e) => wrap(toArr(cur).slice(s, e)),
        take: (n) => wrap(toArr(cur).slice(0, n === undefined ? 1 : n)),
        drop: (n) => wrap(toArr(cur).slice(n === undefined ? 1 : n)),
        sortBy: (iter) => {
          const fn = typeof iter === 'function' ? iter : (x) => (x && iter ? x[iter] : x);
          return wrap(toArr(cur).slice().sort((a, b) => {
            const va = fn(a); const vb = fn(b);
            return va < vb ? -1 : (va > vb ? 1 : 0);
          }));
        },
        size: () => (Array.isArray(cur) || typeof cur === 'string' ? cur.length : (cur && typeof cur === 'object' ? Object.keys(cur).length : 0)),
        join: (sep) => toArr(cur).join(sep),
      };
      return chainObj;
    }

    function lodash(value) {
      return createLodashChain(value);
    }
    Object.assign(lodash, {
      chain: createLodashChain,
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
      defaults(target, ...sources) {
        const base = (target && typeof target === 'object') ? target : {};
        for (const src of sources) {
          if (!src || typeof src !== 'object') continue;
          for (const key of Object.keys(src)) {
            if (base[key] === undefined) base[key] = src[key];
          }
        }
        return base;
      },
      update(obj, path, updater) {
        if (!obj || typeof obj !== 'object') return obj;
        const cur = _get(obj, path);
        const next = typeof updater === 'function' ? updater(cur) : cur;
        return _set(obj, path, next);
      },
      updateWith(obj, path, updater) {
        if (!obj || typeof obj !== 'object') return obj;
        const cur = _get(obj, path);
        const next = typeof updater === 'function' ? updater(cur) : cur;
        return _set(obj, path, next);
      },
      pickBy(obj, predicate) {
        const src = (obj && typeof obj === 'object') ? obj : {};
        const fn = typeof predicate === 'function' ? predicate : Boolean;
        const out = {};
        for (const key of Object.keys(src)) {
          if (fn(src[key], key)) out[key] = src[key];
        }
        return out;
      },
      omitBy(obj, predicate) {
        const src = (obj && typeof obj === 'object') ? obj : {};
        const fn = typeof predicate === 'function' ? predicate : Boolean;
        const out = {};
        for (const key of Object.keys(src)) {
          if (!fn(src[key], key)) out[key] = src[key];
        }
        return out;
      },
      mapValues(obj, iteratee) {
        const src = (obj && typeof obj === 'object') ? obj : {};
        const out = {};
        for (const key of Object.keys(src)) {
          out[key] = typeof iteratee === 'function' ? iteratee(src[key], key, src) : src[key];
        }
        return out;
      },
      random(lower, upper, floating) {
        let lo = lower;
        let hi = upper;
        let isFloat = Boolean(floating);
        if (typeof hi === 'boolean') { isFloat = hi; hi = undefined; }
        if (lo === undefined && hi === undefined) { lo = 0; hi = 1; }
        else if (hi === undefined) { hi = Number(lo); lo = 0; }
        else { lo = Number(lo); hi = Number(hi); }
        if (lo > hi) { const t = lo; lo = hi; hi = t; }
        if (isFloat || !Number.isInteger(lo) || !Number.isInteger(hi)) {
          return lo + Math.random() * (hi - lo);
        }
        return lo + Math.floor(Math.random() * (hi - lo + 1));
      },
      isNil(v) { return v === null || v === undefined; },
      isObject(v) { return v !== null && (typeof v === 'object' || typeof v === 'function'); },
      isArray(v) { return Array.isArray(v); },
      isString(v) { return typeof v === 'string'; },
      isNumber(v) { return typeof v === 'number'; },
      isBoolean(v) { return typeof v === 'boolean'; },
      isFunction(v) { return typeof v === 'function'; },
      isDate(v) { return v instanceof Date; },
      toPath: splitPath,
      escape(str) {
        return String(str === null || str === undefined ? '' : str)
          .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
      },
      remove(arr, predicate) {
        if (!Array.isArray(arr)) return [];
        const fn = typeof predicate === 'function' ? predicate : Boolean;
        const removed = [];
        for (let i = arr.length - 1; i >= 0; i -= 1) {
          if (fn(arr[i], i, arr)) {
            removed.unshift(arr[i]);
            arr.splice(i, 1);
          }
        }
        return removed;
      },
      concat(arr, ...vals) {
        const base = Array.isArray(arr) ? arr.slice() : (arr === undefined ? [] : [arr]);
        for (const v of vals) {
          if (Array.isArray(v)) base.push(...v);
          else base.push(v);
        }
        return base;
      },
      range(start, end, step) {
        let s = start; let e = end; let st = step;
        if (e === undefined) { e = s; s = 0; }
        s = Number(s) || 0; e = Number(e) || 0;
        if (st === undefined) st = s < e ? 1 : -1;
        st = Number(st);
        const out = [];
        if (st === 0) return out;
        if (st > 0) { for (let x = s; x < e; x += st) out.push(x); }
        else { for (let x = s; x > e; x += st) out.push(x); }
        return out;
      },
      sortBy(col, iter) {
        const arr = Array.isArray(col) ? col.slice() : (col && typeof col === 'object' ? Object.values(col) : []);
        const fn = typeof iter === 'function' ? iter : (x) => (x && iter ? _get(x, iter) : x);
        return arr.sort((a, b) => {
          const va = fn(a); const vb = fn(b);
          return va < vb ? -1 : (va > vb ? 1 : 0);
        });
      },
      add(a, b) { return (Number(a) || 0) + (Number(b) || 0); },
      times(n, iter) {
        const count = Math.max(0, Math.floor(Number(n) || 0));
        const out = [];
        for (let i = 0; i < count; i += 1) out.push(typeof iter === 'function' ? iter(i) : i);
        return out;
      },
      intersectionBy(...args) {
        if (args.length < 2) return Array.isArray(args[0]) ? args[0].slice() : [];
        const iter = args[args.length - 1];
        const arrays = args.slice(0, -1).map((a) => (Array.isArray(a) ? a : []));
        const fn = typeof iter === 'function' ? iter : (x) => (x && iter ? _get(x, iter) : x);
        const first = arrays[0] || [];
        const restSets = arrays.slice(1).map((a) => new Set(a.map(fn)));
        const seen = new Set();
        const out = [];
        for (const item of first) {
          const k = fn(item);
          if (!seen.has(k) && restSets.every((st) => st.has(k))) {
            seen.add(k);
            out.push(item);
          }
        }
        return out;
      },
      mergeWith(target, ...rest) {
        const customizer = typeof rest[rest.length - 1] === 'function' ? rest.pop() : null;
        const base = (target && typeof target === 'object') ? target : {};
        const doMerge = (dst, src) => {
          if (!src || typeof src !== 'object') return dst;
          for (const key of Object.keys(src)) {
            const sv = src[key];
            const dv = dst[key];
            if (customizer) {
              const custom = customizer(dv, sv, key, dst, src);
              if (custom !== undefined) { dst[key] = custom; continue; }
            }
            if (isPlain(dv) && isPlain(sv)) doMerge(dv, sv);
            else if (sv !== undefined) dst[key] = cloneDeep(sv);
          }
          return dst;
        };
        for (const src of rest) doMerge(base, src);
        return base;
      },
      size(v) {
        if (v === null || v === undefined) return 0;
        if (Array.isArray(v) || typeof v === 'string') return v.length;
        if (v instanceof Map || v instanceof Set) return v.size;
        if (typeof v === 'object') return Object.keys(v).length;
        return 0;
      },
      filter(col, pred) {
        const arr = Array.isArray(col) ? col : (col && typeof col === 'object' ? Object.values(col) : []);
        const fn = typeof pred === 'function' ? pred : Boolean;
        return arr.filter(fn);
      },
      forEach(col, iter) {
        if (typeof iter !== 'function' || !col) return col;
        if (Array.isArray(col)) { for (let i = 0; i < col.length; i += 1) { if (iter(col[i], i, col) === false) break; } }
        else if (typeof col === 'object') { for (const k of Object.keys(col)) { if (iter(col[k], k, col) === false) break; } }
        return col;
      },
      union(...arrays) {
        const out = [];
        const seen = new Set();
        for (const arr of arrays) {
          if (!Array.isArray(arr)) continue;
          for (const item of arr) {
            if (!seen.has(item)) { seen.add(item); out.push(item); }
          }
        }
        return out;
      },
      max(arr) {
        if (!Array.isArray(arr) || !arr.length) return undefined;
        let best = arr[0];
        for (let i = 1; i < arr.length; i += 1) { if (arr[i] > best) best = arr[i]; }
        return best;
      },
    });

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
    const eventMakeLast = (ev, fn) => {
      if (!ev || typeof fn !== 'function') return () => {};
      if (!bus.has(ev)) bus.set(ev, []);
      const arr = bus.get(ev);
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
      arr.push(fn);
      return () => eventOff(ev, fn);
    };
    const eventOff = (ev, fn) => {
      const arr = bus.get(ev);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    };
    const eventClearAll = () => { bus.clear(); };
    const eventClearEvent = (ev) => { if (ev) bus.delete(ev); };
    const eventClearListener = (fn) => {
      if (typeof fn !== 'function') return;
      for (const arr of bus.values()) {
        const idx = arr.indexOf(fn);
        if (idx >= 0) arr.splice(idx, 1);
      }
    };
    const eventOnce = (ev, fn) => {
      if (!ev || typeof fn !== 'function') return () => {};
      const w = (...a) => { eventOff(ev, w); return fn(...a); };
      return eventOn(ev, w);
    };
    const _emitLocal = (ev, ...args) => {
      const arr = bus.get(ev);
      if (!arr) return;
      for (const fn of arr.slice()) {
        try { fn(...args); } catch (_) { /* 忽略 */ }
      }
    };
    // 同步启动所有监听器，保持 makeFirst 的调用顺序。单个失败不跳过其他脚本。
    // 对于 MVU 的 mag_variable_update_ended，按注册顺序串行执行并将脚本原地修改后的 variables 回传父页面落盘。
    let activeMvuTicket, activeMvuArgs;
    function stageMessageData(idx, next) {
      if (!activeMvuArgs || idx !== state.lastMessageId) return;
      if (activeMvuArgs.context) activeMvuArgs.args[0].variables = next;
      else activeMvuArgs.args[0] = next;
    }
    async function _dispatchWithAck(data) {
      if (data.mvuPhase) activeMvuTicket = data.ticket;
      let ok = true;
      let ranCount = 0;
      let detail = '';
      let args = [];
      try {
        if (data.snapshot) api._syncSnapshot(data.snapshot);
        args = Array.isArray(data.args) ? data.args : data.payload === undefined ? [] : [data.payload];
        if (data.mvuPhase && data.event.startsWith('mag_')) {
          activeMvuArgs = { args, context: data.event === 'mag_before_message_update' };
        }
        const listeners = (bus.get(data.event) || []).slice();
        if (data.event === 'mag_variable_initialized') {
          for (const fn of bus.get('mag_variable_initiailized') || []) if (!listeners.includes(fn)) listeners.push(fn);
        }
        ranCount = listeners.length;
        if (data.mvuPhase || data.event === 'mag_variable_update_ended') {
          for (const fn of listeners) {
            try { await fn(...args); } catch (err) { ok = false; detail ||= String(err?.message || err).slice(0, 240); }
          }
        } else {
          const results = await Promise.allSettled(listeners.map(async fn => fn(...args)));
          ok = results.every(r => r.status === 'fulfilled');
        }
      } finally {
        const ackMsg = { type: 'veyra-th-event-ack', event: data.event, ticket: data.ticket, ok, detail };
        if (data.returnPayload && ranCount > 0 && args.length > 0 && args[0] && typeof args[0] === 'object') {
          try {
            ackMsg.mutated = true;
            if (data.mvuPhase) ackMsg.args = cloneDeep(args);
            else ackMsg.payload = cloneDeep(args[0]);
          } catch (_) { ackMsg.ok = false; }
        }
        if (activeMvuTicket === data.ticket) activeMvuTicket = activeMvuArgs = undefined;
        postFn(ackMsg);
      }
    }
    const buttons = new Map();
    const getScriptButtons = () => Array.from(buttons, ([name, visible]) => ({ name, visible }));
    const getButtonEvent = name => 'veyra_script_btn_' + String(name || '').trim();
    function appendInexistentScriptButtons(list) {
      for (const entry of Array.isArray(list) ? list : []) {
        const name = typeof entry?.name === 'string' ? entry.name.trim() : '';
        if (buttons.size >= 64) break;
        if (name && name.length <= 128 && !buttons.has(name)) buttons.set(name, entry.visible !== false);
      }
      const next = getScriptButtons();
      if (typeof postFn === 'function') postFn({ type: 'veyra-th-buttons', buttons: next });
      return next;
    }
    function replaceScriptButtons(list) {
      buttons.clear();
      return appendInexistentScriptButtons(list);
    }
    if (Array.isArray(snap.scriptButtons) && snap.scriptButtons.length) replaceScriptButtons(snap.scriptButtons);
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

    const macroLikes = [];
    const registerMacroLike = (regex, replace) => {
      if (!(regex instanceof RegExp) && typeof regex !== 'string') return;
      const re = regex instanceof RegExp ? regex : new RegExp(regex, 'g');
      macroLikes.push({ regex: re, replace });
    };
    const unregisterMacroLike = (regex) => {
      const targetSrc = regex instanceof RegExp ? regex.source : String(regex || '');
      for (let i = macroLikes.length - 1; i >= 0; i -= 1) {
        if (macroLikes[i].regex.source === targetSrc) macroLikes.splice(i, 1);
      }
    };

    const substitudeMacros = (text) => {
      let out = String(text || '')
        .replace(/\{\{\s*user\s*\}\}/gi, () => state.userName)
        .replace(/\{\{\s*char\s*\}\}/gi, () => state.charName)
        .replace(/\{\{\s*lastMessageId\s*\}\}/gi, () => String(state.lastMessageId))
        .replace(/\{\{\s*currentMessageId\s*\}\}/gi, () => String(state.currentMessageId));
      for (const item of macroLikes) {
        try {
          out = out.replace(item.regex, item.replace);
        } catch (_) { /* 单个宏异常不影响其余宏 */ }
      }
      return out;
    };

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
      if (type === 'extension') {
        const extId = String(opt.extension_id || opt.id || 'default').trim();
        return cloneDeep((state.extensionSettings && state.extensionSettings[extId]) || {});
      }
      if (type === 'script') {
        const sid = String(opt.script_id || state.scriptId || 'default');
        return cloneDeep((state.scriptVariables && state.scriptVariables[sid]) || {});
      }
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

    const getAllVariables = () => {
      const merged = _merge({}, cloneDeep(state.globalVariables || {}), cloneDeep(state.chatVariables || {}));
      const idx = resolveMsgIndex(state.currentMessageId);
      const msg = state.messages[idx];
      if (msg && msg.data && typeof msg.data === 'object' && Object.keys(msg.data).length) {
        _merge(merged, cloneDeep(msg.data));
      }
      return merged;
    };

    const emitVarsToParent = (mode, vars, option) => {
      if (typeof postFn === 'function') {
        postFn({ type: VARS_MSG_TYPE, mode, vars: cloneDeep(vars), option: option || { type: 'chat' }, mvuTicket: activeMvuTicket });
      }
    };

    const replaceVariables = (vars, option) => {
      const opt = option && typeof option === 'object' ? option : { type: 'chat' };
      const type = String(opt.type || 'chat').toLowerCase();
      const next = isPlain(vars) ? cloneDeep(vars) : {};
      if (type === 'global') state.globalVariables = next;
      else if (type === 'extension') {
        const extId = String(opt.extension_id || opt.id || 'default').trim();
        if (!state.extensionSettings || typeof state.extensionSettings !== 'object') state.extensionSettings = {};
        state.extensionSettings[extId] = next;
      } else if (type === 'script') {
        const sid = String(opt.script_id || state.scriptId || 'default');
        if (!state.scriptVariables || typeof state.scriptVariables !== 'object') state.scriptVariables = {};
        state.scriptVariables[sid] = next;
      } else if (type === 'message') {
        const idx = resolveMsgIndex(opt.message_id);
        const target = state.messages[idx];
        if (target) {
          target.data = next;
          stageMessageData(idx, next);
          const si = Number(target.swipe_id) || 0;
          if (!Array.isArray(target.swipes_data)) target.swipes_data = [];
          target.swipes_data[si] = cloneDeep(next);
        }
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
      else if (type === 'extension') {
        const extId = String(opt.extension_id || opt.id || 'default').trim();
        if (!state.extensionSettings || typeof state.extensionSettings !== 'object') state.extensionSettings = {};
        state.extensionSettings[extId] = merged;
      } else if (type === 'script') {
        const sid = String(opt.script_id || state.scriptId || 'default');
        if (!state.scriptVariables || typeof state.scriptVariables !== 'object') state.scriptVariables = {};
        state.scriptVariables[sid] = merged;
      } else if (type === 'message') {
        const idx = resolveMsgIndex(opt.message_id);
        const target = state.messages[idx];
        if (target) {
          target.data = merged;
          stageMessageData(idx, merged);
          const si = Number(target.swipe_id) || 0;
          if (!Array.isArray(target.swipes_data)) target.swipes_data = [];
          target.swipes_data[si] = cloneDeep(merged);
        }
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
    const insertVariables = (vars, option) => {
      const cur = getVariables(option);
      const fill = (dst, src) => {
        if (!isPlain(src)) return dst;
        for (const k of Object.keys(src)) {
          if (dst[k] === undefined) dst[k] = cloneDeep(src[k]);
          else if (isPlain(dst[k]) && isPlain(src[k])) fill(dst[k], src[k]);
        }
        return dst;
      };
      return replaceVariables(fill(cur, isPlain(vars) ? vars : {}), option);
    };
    const deleteVariable = (varPath, option) => {
      const cur = getVariables(option);
      const existed = _unset(cur, varPath);
      if (existed) replaceVariables(cur, option);
      return { variables: cur, delete_occurred: existed };
    };
    const initializeGlobal = (name, value) => {
      const key = String(name || '').trim();
      if (!key) return;
      try { if (typeof globalThis !== 'undefined') globalThis[key] = value; } catch (_) { /* 忽略 */ }
      try { if (typeof window !== 'undefined' && window.parent && window.parent !== window) window.parent[key] = value; } catch (_) { /* 跨源忽略 */ }
      eventEmit(`global_initialized:${key}`, value);
    };
    const getCurrentCharacterName = () => state.charName;
    const getCurrentCharacterId = () => 0;
    const getCharacterNames = () => (state.charName ? [state.charName] : []);
    const getCharData = () => ({ name: state.charName, avatar: state.cardAvatar, data: { name: state.charName } });
    const getCurrentPersonaName = () => state.userName;
    const getMessageId = () => state.currentMessageId;
    const getTavernVersion = () => '1.13.0';
    const getLoadedPresetName = () => '';
    const getPresetNames = () => [];
    const getTavernRegexes = () => [];
    const formatAsTavernRegexedString = (text) => substitudeMacros(String(text || ''));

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
          if (u.data || u.swipes_data) stageMessageData(idx, cur.data);
          if (activeMvuArgs?.context && idx === state.lastMessageId && typeof u.message === 'string') {
            activeMvuArgs.args[0].message_content = u.message;
          }
          if (typeof u.name === 'string') cur.name = u.name;
        }
      }
      if (typeof postFn === 'function') {
        postFn({ type: SET_MSGS_MSG_TYPE, messages: cloneDeep(list), option: option || {}, mvuTicket: activeMvuTicket });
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
    const makeSchema = (shapeObj) => {
      let hasDefault = false;
      let defaultVal;
      const shape = (shapeObj && typeof shapeObj === 'object' && !Array.isArray(shapeObj)) ? shapeObj : null;
      const evalDefault = () => (typeof defaultVal === 'function' ? defaultVal() : cloneDeep(defaultVal));
      const parseVal = (v) => {
        let out = v === undefined ? (hasDefault ? evalDefault() : (shape ? {} : v)) : v;
        if (shape && out && typeof out === 'object' && !Array.isArray(out)) {
          const filled = Object.assign({}, out);
          for (const k of Object.keys(shape)) {
            const sub = shape[k];
            if (sub && typeof sub.parse === 'function') {
              const parsed = sub.parse(filled[k]);
              if (parsed !== undefined || k in filled) filled[k] = parsed;
            }
          }
          return filled;
        }
        return out;
      };
      const base = {
        _def: { typeName: 'ZodObject', shape: () => (shape || {}) },
        shape: shape || {},
        parse: parseVal,
        safeParse: (v) => ({ success: true, data: parseVal(v) }),
        parseAsync: (v) => Promise.resolve(parseVal(v)),
        safeParseAsync: (v) => Promise.resolve({ success: true, data: parseVal(v) }),
      };
      const proxy = new Proxy(base, {
        get(target, prop) {
          if (prop in target) return target[prop];
          if (prop === 'then' || typeof prop === 'symbol') return undefined;
          if (prop === 'default' || prop === 'prefault' || prop === 'catch') {
            return (val) => { hasDefault = true; defaultVal = val; return proxy; };
          }
          return () => proxy;
        },
      });
      return proxy;
    };
    function MiniZodCtor(arg) { return makeSchema(arg); }
    Object.defineProperty(MiniZodCtor, Symbol.hasInstance, { value: () => true });
    const miniZodTarget = {
      ZodIssueCode: { custom: 'custom' },
      ZodFirstPartyTypeKind: new Proxy({}, { get: (_, k) => String(k) }),
      coerce: new Proxy({}, { get: () => MiniZodCtor }),
      union(schemas) {
        const list = Array.isArray(schemas) ? schemas : [];
        const fallbackSchema = list.length ? list[list.length - 1] : null;
        const s = makeSchema();
        const origParse = s.parse;
        s.parse = (v) => {
          if (fallbackSchema && typeof fallbackSchema.parse === 'function') {
            try { return fallbackSchema.parse(v); } catch (_) { /* 继续兜底 */ }
          }
          return origParse(v);
        };
        s.safeParse = (v) => ({ success: true, data: s.parse(v) });
        return s;
      },
    };
    const miniZod = new Proxy(miniZodTarget, {
      get(target, prop) {
        if (prop === 'z') return miniZod;
        if (prop in target) return target[prop];
        if (prop === 'then' || typeof prop === 'symbol') return undefined;
        return MiniZodCtor;
      },
    });

    // ── P0 跨 iframe RPC（请求-响应桥接：generate / generateRaw / getModelList 等）──
    const pendingRpc = new Map();
    let rpcSeq = 0;
    const _resolveRpc = (msg) => {
      if (!msg || !msg.reqId) return;
      const slot = pendingRpc.get(msg.reqId);
      if (!slot) return;
      pendingRpc.delete(msg.reqId);
      if (slot.timer) clearTimeout(slot.timer);
      if (msg.ok) slot.resolve(msg.result);
      else slot.reject(new Error(String(msg.error || 'RPC failed')));
    };
    const rpcCall = (action, payload, timeoutMs) => {
      if (typeof postFn !== 'function') return Promise.resolve(undefined);
      const reqId = `rpc_${Date.now()}_${++rpcSeq}`;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pendingRpc.delete(reqId);
          reject(new Error(`RPC timeout: ${action}`));
        }, Math.max(3000, Number(timeoutMs) || 60000));
        pendingRpc.set(reqId, { resolve, reject, timer });
        try {
          postFn({ type: 'veyra-th-rpc', reqId, action, payload: cloneDeep(payload || {}) });
        } catch (err) {
          clearTimeout(timer);
          pendingRpc.delete(reqId);
          reject(err);
        }
      });
    };

    // ── P0 消息增删、旋转与刷新（chat_message / displayed_message）──
    const createChatMessages = async (messages, option) => {
      const list = Array.isArray(messages) ? messages : [];
      const opt = (option && typeof option === 'object') ? option : {};
      const insertAt = opt.insert_at === 'end' || opt.insert_at === undefined
        ? state.messages.length
        : Math.max(0, Math.min(state.messages.length, Number(opt.insert_at) || 0));
      const created = list.map((item, idx) => {
        const m = (item && typeof item === 'object') ? item : {};
        const role = m.role === 'user' || m.role === 'system' ? m.role : 'assistant';
        const text = String(m.message !== undefined ? m.message : (m.content || ''));
        const vars = (m.data && typeof m.data === 'object') ? cloneDeep(m.data) : {};
        return {
          message_id: insertAt + idx,
          name: String(m.name || (role === 'user' ? state.userName : state.charName)),
          role,
          is_hidden: Boolean(m.is_hidden),
          message: text,
          swipe_id: 0,
          swipes: [text],
          data: vars,
          swipes_data: [cloneDeep(vars)],
          swipes_info: [{}],
        };
      });
      state.messages.splice(insertAt, 0, ...created);
      for (let i = 0; i < state.messages.length; i += 1) state.messages[i].message_id = i;
      state.lastMessageId = Math.max(0, state.messages.length - 1);
      await rpcCall('createChatMessages', { messages: list, option: opt }).catch(() => {});
    };

    const deleteChatMessages = async (messageIds, option) => {
      const ids = Array.isArray(messageIds) ? messageIds.map((x) => resolveMsgIndex(x)) : [];
      const uniqueDesc = Array.from(new Set(ids)).sort((a, b) => b - a);
      for (const idx of uniqueDesc) {
        if (idx >= 0 && idx < state.messages.length) state.messages.splice(idx, 1);
      }
      for (let i = 0; i < state.messages.length; i += 1) state.messages[i].message_id = i;
      state.lastMessageId = Math.max(0, state.messages.length - 1);
      await rpcCall('deleteChatMessages', { messageIds: uniqueDesc, option: option || {} }).catch(() => {});
    };

    const rotateChatMessages = async (begin, middle, end, option) => {
      const b = Math.max(0, Math.min(state.messages.length, Number(begin) || 0));
      const e = Math.max(b, Math.min(state.messages.length, Number(end) || state.messages.length));
      const m = Math.max(b, Math.min(e, Number(middle) || b));
      const slice = state.messages.slice(b, e);
      const pivot = m - b;
      const rotated = slice.slice(pivot).concat(slice.slice(0, pivot));
      state.messages.splice(b, e - b, ...rotated);
      for (let i = 0; i < state.messages.length; i += 1) state.messages[i].message_id = i;
      await rpcCall('rotateChatMessages', { begin: b, middle: m, end: e, option: option || {} }).catch(() => {});
    };

    const refreshOneMessage = async (messageId) => {
      await rpcCall('refreshOneMessage', { messageId: resolveMsgIndex(messageId) }).catch(() => {});
    };

    const formatAsDisplayedMessage = (text) => substitudeMacros(String(text || ''));
    const retrieveDisplayedMessage = () => (typeof window !== 'undefined' && typeof window.$ === 'function' ? window.$() : { length: 0 });

    // ── P0 模型生成（generate / generateRaw / getModelList / stop）──
    const generateRaw = async (config) => {
      const res = await rpcCall('generateRaw', config || {}, 120000);
      return res === undefined ? '' : res;
    };
    const generate = async (config) => {
      const res = await rpcCall('generate', config || {}, 120000);
      return res === undefined ? '' : res;
    };
    const getModelList = async (customApi) => {
      const res = await rpcCall('getModelList', customApi || {}, 30000).catch(() => []);
      return Array.isArray(res) ? res : [];
    };
    const stopGenerationById = (generationId) => {
      rpcCall('stopGenerationById', { generationId: String(generationId || '') }).catch(() => {});
      return true;
    };
    const stopAllGeneration = () => {
      rpcCall('stopAllGeneration', {}).catch(() => {});
      return true;
    };

    // ── P0 变量 Schema 注册（registerVariableSchema）──
    const registeredSchemas = new Map();
    const registerVariableSchema = (schema, option) => {
      const opt = (option && typeof option === 'object') ? option : { type: 'chat' };
      const key = `${opt.type || 'chat'}:${opt.message_id ?? ''}`;
      registeredSchemas.set(key, schema);
      if (schema && typeof schema.safeParse === 'function') {
        try {
          const cur = getVariables(opt);
          const parsed = schema.safeParse(cur);
          if (parsed && parsed.success && parsed.data && typeof parsed.data === 'object') {
            replaceVariables(parsed.data, opt);
          }
        } catch (_) { /* 容错不阻断 */ }
      }
    };

    // ── P0 世界书扩展 CRUD 与旧版 Lorebook 别名 ──
    const createWorldbook = async (name, entries) => {
      const key = String(name || '').trim();
      if (!key) return false;
      const list = Array.isArray(entries) ? cloneDeep(entries) : [];
      state.worldbooks.booksByName[key] = list;
      await rpcCall('createWorldbook', { name: key, entries: list }).catch(() => {});
      return true;
    };
    const createOrReplaceWorldbook = createWorldbook;
    const deleteWorldbook = async (name) => {
      const key = String(name || '').trim();
      if (!key) return false;
      delete state.worldbooks.booksByName[key];
      await rpcCall('deleteWorldbook', { name: key }).catch(() => {});
      return true;
    };
    const rebindGlobalWorldbooks = async (names) => {
      state.worldbooks.global = Array.isArray(names) ? names.map(String) : [];
      await rpcCall('rebindGlobalWorldbooks', { names: state.worldbooks.global }).catch(() => {});
    };
    const rebindCharWorldbooks = async (books) => {
      if (books && typeof books === 'object') {
        state.worldbooks.char = {
          primary: books.primary ? String(books.primary) : null,
          additional: Array.isArray(books.additional) ? books.additional.map(String) : [],
        };
      }
      await rpcCall('rebindCharWorldbooks', { books: state.worldbooks.char }).catch(() => {});
    };
    const rebindChatWorldbook = async (name) => {
      state.worldbooks.chat = name ? String(name) : null;
      await rpcCall('rebindChatWorldbook', { name: state.worldbooks.chat }).catch(() => {});
    };
    const getOrCreateChatWorldbook = async (name) => {
      const existing = getChatWorldbookName();
      if (existing) return existing;
      const target = String(name || `${state.charName || 'chat'}_worldbook`).trim();
      await createWorldbook(target, []);
      await rebindChatWorldbook(target);
      return target;
    };

    // ── P0 角色 / 马甲 / 预设 / 正则读写 ──
    const getCharacterIds = () => [state.cardId || '0'];
    const getCharacter = () => ({
      name: state.charName,
      avatar: state.cardAvatar || `${state.cardId || state.charName || 'character'}.png`,
      description: '',
      personality: '',
      scenario: '',
      first_mes: (state.messages[0] && state.messages[0].message) || '',
      data: { name: state.charName },
    });
    const getPersonaNames = () => (Array.isArray(snap.personaNames) && snap.personaNames.length ? snap.personaNames.slice() : [state.userName]);
    const getPersonaIds = () => (Array.isArray(snap.personaIds) && snap.personaIds.length ? snap.personaIds.slice() : ['default']);
    const getCurrentPersonaId = () => String(snap.currentPersonaId || 'default');
    const getPersona = () => ({
      id: getCurrentPersonaId(),
      name: state.userName,
      description: String(snap.personaDescription || ''),
    });
    const getPreset = (name) => {
      if (snap.activePreset && (!name || name === 'in_use' || name === state.presetName)) {
        return cloneDeep(snap.activePreset);
      }
      return { name: String(name || state.presetName || ''), prompts: [], prompt_order: [] };
    };
    const loadPreset = (name) => {
      const target = String(name || '').trim();
      if (!target) return false;
      state.presetName = target;
      rpcCall('loadPreset', { name: target }).catch(() => {});
      return true;
    };
    const replacePreset = async (name, preset) => {
      await rpcCall('replacePreset', { name: String(name || 'in_use'), preset: cloneDeep(preset || {}) }).catch(() => {});
    };
    const updatePresetWith = async (name, updater) => {
      const cur = getPreset(name);
      const next = typeof updater === 'function' ? updater(cur) : cur;
      await replacePreset(name, next);
      return next;
    };
    const isCharacterTavernRegexesEnabled = () => true;
    const replaceTavernRegexes = async (regexes, option) => {
      state.tavernRegexes = Array.isArray(regexes) ? cloneDeep(regexes) : [];
      await rpcCall('replaceTavernRegexes', { regexes: state.tavernRegexes, option: option || {} }).catch(() => {});
    };
    const updateTavernRegexesWith = async (updater, option) => {
      const cur = getTavernRegexes(option);
      const next = typeof updater === 'function' ? updater(cur) : cur;
      if (Array.isArray(next)) await replaceTavernRegexes(next, option);
      return next;
    };

    const invokeMvuAction = (action, payload) => rpcCall(String(action || ''), payload || {}, 120000);
    const api = {
      getVariables,
      getAllVariables,
      replaceVariables,
      insertOrAssignVariables,
      insertVariables,
      deleteVariable,
      updateVariablesWith,
      registerVariableSchema,
      initializeGlobal,
      getCurrentCharacterName,
      getCurrentCharacterId,
      getCharacterNames,
      getCharacterIds,
      getCharacter,
      getCharData,
      getCurrentPersonaName,
      getCurrentPersonaId,
      getPersonaNames,
      getPersonaIds,
      getPersona,
      getMessageId,
      getTavernVersion,
      getLoadedPresetName,
      getPresetNames,
      getPreset,
      loadPreset,
      replacePreset,
      updatePresetWith,
      getTavernRegexes,
      isCharacterTavernRegexesEnabled,
      replaceTavernRegexes,
      updateTavernRegexesWith,
      formatAsTavernRegexedString,
      getChatMessages,
      setChatMessages,
      createChatMessages,
      deleteChatMessages,
      rotateChatMessages,
      refreshOneMessage,
      formatAsDisplayedMessage,
      retrieveDisplayedMessage,
      generate,
      generateRaw,
      getModelList,
      stopGenerationById,
      stopAllGeneration,
      registerMacroLike,
      unregisterMacroLike,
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
      getChatLorebook: getChatWorldbookName,
      setChatLorebook: rebindChatWorldbook,
      getOrCreateChatWorldbook,
      getOrCreateChatLorebook: getOrCreateChatWorldbook,
      createWorldbook,
      createOrReplaceWorldbook,
      createLorebook: createWorldbook,
      deleteWorldbook,
      deleteLorebook: deleteWorldbook,
      rebindGlobalWorldbooks,
      rebindCharWorldbooks,
      setCurrentCharLorebooks: rebindCharWorldbooks,
      rebindChatWorldbook,
      getTavernHelperVersion,
      getSillyTavernVersion,
      getTavernHelperExtensionId,
      getCharAvatarPath,
      errorCatched,
      replaceWorldbook,
      setLorebookEntries,
      replaceLorebookEntries: replaceWorldbook,
      updateWorldbookWith,
      updateLorebookEntriesWith: updateWorldbookWith,
      createWorldbookEntries,
      createLorebookEntries: createWorldbookEntries,
      deleteWorldbookEntries,
      deleteLorebookEntries: deleteWorldbookEntries,
      eventOn,
      eventMakeFirst,
      eventMakeLast,
      eventOnce,
      eventOff,
      eventClearAll,
      eventClearEvent,
      eventClearListener,
      eventEmit,
      _emitLocal,
      _dispatchWithAck,
      getScriptButtons, appendInexistentScriptButtons, replaceScriptButtons, getButtonEvent,
      _resolveRpc,
      _rpc: rpcCall,
      _invokeMvuAction: invokeMvuAction,
      tavern_events,
      _: lodash,
      z: (typeof window !== 'undefined' && window.z?.core?.version) ? window.z : miniZod,
      _state: state,
      _syncSnapshot(nextSnap) {
        if (!nextSnap || typeof nextSnap !== 'object') return;
        if (Array.isArray(nextSnap.messages)) state.messages = nextSnap.messages;
        if (Number.isFinite(Number(nextSnap.lastMessageId))) state.lastMessageId = Number(nextSnap.lastMessageId);
        if (nextSnap.mvuRow) state.messages[state.lastMessageId] = nextSnap.mvuRow;
        if (Number.isInteger(nextSnap.currentMessageId)) state.currentMessageId = nextSnap.currentMessageId;
        if (nextSnap.chatVariables && typeof nextSnap.chatVariables === 'object') state.chatVariables = nextSnap.chatVariables;
        if (nextSnap.globalVariables && typeof nextSnap.globalVariables === 'object') state.globalVariables = nextSnap.globalVariables;
        if (nextSnap.scriptVariables && typeof nextSnap.scriptVariables === 'object') state.scriptVariables = nextSnap.scriptVariables;
        if (nextSnap.extensionSettings && typeof nextSnap.extensionSettings === 'object') {
          state.extensionSettings = cloneDeep(nextSnap.extensionSettings);
        }
        if (nextSnap.worldbooks && typeof nextSnap.worldbooks === 'object') state.worldbooks = normalizeWorldbooks(nextSnap.worldbooks);
      },
    };
    return api;
  }

  function safeJsonForScript(obj) {
    return JSON.stringify(obj || {})
      .replace(/</g, '\\u003c')
      .replace(/>/g, '\\u003e')
      .replace(/\u2028/g, '\\u2028')
      .replace(/\u2029/g, '\\u2029');
  }

  // 此函数会内联到独立窗口。只读正文时不构造各候选的变量树。
  function deferDisplayVariables(row, json) {
    const selected = row.swipe_id;
    function restore() {
      const swipes = JSON.parse(json);
      Object.defineProperties(row, {
        data:{value:swipes[selected], writable:true, enumerable:true, configurable:true},
        swipes_data:{value:swipes, writable:true, enumerable:true, configurable:true},
      });
    }
    for (const key of ['data','swipes_data']) {
      Object.defineProperty(row,key,{
        enumerable:true, configurable:true,
        get() { restore(); return row[key]; },
        set(value) { restore(); row[key] = value; },
      });
    }
  }

  function packHistory(snapshot) {
    const restore = [], texts = [], pool = new Map();
    const messages = snapshot.messages.map((row, i) => {
      if (!row.data || !Array.isArray(row.swipes_data) || row.data !== row.swipes_data[row.swipe_id]) return row;
      const json = safeJsonForScript(row.swipes_data);
      if (!pool.has(json)) pool.set(json,pool.size);
      restore.push([i,pool.get(json)]);
      const compact = {...row, data:undefined, swipes_data:undefined};
      if (typeof row.message === 'string' && row.message === row.swipes?.[row.swipe_id]) {
        compact.message = undefined;
        texts.push(i);
      }
      return compact;
    });
    return {json:safeJsonForScript({...snapshot,messages}),pool:Array.from(pool.keys()),texts,restore};
  }

  function unpackHistory(packed, defer) {
    const snapshot = JSON.parse(packed.json);
    for (const i of packed.texts) {
      const row = snapshot.messages[i];
      row.message = row.swipes[row.swipe_id];
    }
    for (const [i,key] of packed.restore) defer(snapshot.messages[i],packed.pool[key]);
    return snapshot;
  }

  // 只复用同步绘制批次内的转义文本。每个 iframe 仍独立初始化全部楼层。
  const displaySnapshots = new WeakMap();
  function createDisplaySnapshotBatch(build) {
    let prepared;
    return index => {
      if (!prepared) {
        const snapshot = build(index);
        const {json,pool,texts,restore} = packHistory(snapshot);
        prepared = {
          cardId:snapshot.cardId,
          json,
          // 单引号字符串保留 JSON 双引号，外层 srcdoc 会另行转义 HTML 属性。
          pool:'[' + pool.map(s => "'" + s.replace(/\\/g,'\\\\').replace(/'/g,"\\'") + "'").join(',') + ']',
          texts:JSON.stringify(texts),
          restore:JSON.stringify(restore),
          last:Math.max(0,snapshot.messages.length-1),
        };
      }
      const handle = {cardId:prepared.cardId};
      const id = Number.isInteger(index) ? Math.max(0,Math.min(prepared.last,index)) : prepared.last;
      displaySnapshots.set(handle,{prepared,id});
      return handle;
    };
  }

  function buildTavernHelperInlineScript(frameId, snapshot) {
    const batch = displaySnapshots.get(snapshot);
    const init = batch
      ? `var snap=${batch.prepared.json};snap.currentMessageId=${batch.id};` +
        `${batch.prepared.texts}.forEach(function(i){var row=snap.messages[i];row.message=row.swipes[row.swipe_id];});` +
        `(function(pool,defer){${batch.prepared.restore}.forEach(function(pair){defer(snap.messages[pair[0]],pool[pair[1]]);});` +
        `})(${batch.prepared.pool},deferVariables);`
      : `var snap=${safeJsonForScript(snapshot)};`;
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
      `var deferVariables=${deferDisplayVariables.toString()},unpack=${unpackHistory.toString()},pendingBatch=null;` +
      init +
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
      'try{if(typeof window.Mvu==="undefined"&&window.parent&&window.parent.Mvu)window.Mvu=window.parent.Mvu;}catch(_){}' +
      'if(typeof window.Mvu==="undefined"){' +
        'window.Mvu={' +
          'events:{BEFORE_MESSAGE_UPDATE:"mag_before_message_update",COMMAND_PARSED:"mag_command_parsed",VARIABLE_INITIALIZED:"mag_variable_initialized",VARIABLE_UPDATE_STARTED:"mag_variable_update_started",VARIABLE_UPDATE_ENDED:"mag_variable_update_ended",SINGLE_VARIABLE_UPDATED:"mag_single_variable_updated"},' +
          'getMvuData:function(opt){return rt.getVariables(opt||{type:"message"});},' +
          'parseMessage:function(text,previous){return rt._invokeMvuAction("mvuParseMessage",{text:text,previous:previous});},' +
          'replaceMvuData:function(data,opt){return rt.replaceVariables(data,opt||{type:"message"});},' +
          'getRecordFromMvuData:function(data,kind){if(!data||typeof data!=="object")return undefined;if(kind==="display")return data.display_data;if(kind==="delta")return data.delta_data;return data.stat_data;},' +
          'isDuringExtraAnalysis:function(){return Boolean(window.__veyraMvuExtraAnalysis);},' +
          'shouldEnable:true' +
        '};' +
      '}' +
      'window.appendInexistentScriptButtons=rt.appendInexistentScriptButtons;' +
      'window.replaceScriptButtons=rt.replaceScriptButtons;' +
      'window.getScriptButtons=rt.getScriptButtons;' +
      'window.getButtonEvent=rt.getButtonEvent;' +
      // window.SillyTavern.getContext()：部分 MVU / 状态栏脚本只认这个入口，不认 TavernHelper
      'function stChatMessage(m,i){return {name:String(m&&m.name||""),is_user:(m&&m.role)==="user",' +
        'is_system:(m&&m.role)==="system",mes:String(m&&m.content||""),' +
        'swipes:Array.isArray(m&&m.swipes)?m.swipes.slice():undefined,' +
        'swipe_id:(m&&m.swipe_id)||0,extra:{variables:(m&&m.variables)||{}},id:(m&&m.id)||("m_"+i)};}' +
      'function stContext(){' +
        'var wb=rt.getCharWorldbookNames?rt.getCharWorldbookNames():{primary:"",additional:[]};' +
        'var cName=rt._state?rt._state.charName:"";' +
        'var cAvatar=(rt._state&&rt._state.cardAvatar)||((rt._state&&rt._state.cardId)?(rt._state.cardId+".png"):((cName||"character")+".png"));' +
        'var extCfg=(rt._state&&rt._state.extensionSettings&&typeof rt._state.extensionSettings==="object")?rt._state.extensionSettings:{};' +
        'return {' +
          'chat:(rt._state&&rt._state.messages?rt._state.messages:[]).map(stChatMessage),' +
          'chatId:(rt._state&&rt._state.chatId)||"",' +
          'getCurrentChatId:function(){return (rt._state&&rt._state.chatId)||"";},' +
          'chatMetadata:{variables:(rt._state&&rt._state.chatVariables)||{}},' +
          'extensionSettings:extCfg,' +
          'saveSettingsDebounced:function(){},' +
          'name1:rt._state?rt._state.userName:"",name2:cName,' +
          'characters:[{name:cName,avatar:cAvatar,data:{extensions:{world:(wb&&wb.primary)||""}}}],' +
          'characterId:0,' +
          'eventSource:{on:rt.eventOn,once:rt.eventOnce,off:rt.eventOff,emit:rt.eventEmit,makeFirst:rt.eventMakeFirst,makeLast:rt.eventMakeLast},' +
          'eventTypes:rt.tavern_events,event_types:rt.tavern_events,' +
          'substituteParams:rt.substitudeMacros,substituteMacros:rt.substitudeMacros,' +
          'saveChat:function(){return Promise.resolve();},' +
          'saveMetadata:function(){return Promise.resolve();},' +
          'saveMetadataDebounced:function(){return Promise.resolve();},' +
          'getRequestHeaders:function(){return {"Content-Type":"application/json"};}' +
        '};}' +
      // Pinia 4.0+ 必需的 Vue 全局标志（对齐 JS-Slash-Runner predefine.js）
      'if(typeof window.__VUE_PROD_DEVTOOLS__==="undefined")window.__VUE_PROD_DEVTOOLS__=true;' +
      'if(typeof window.__VUE_OPTIONS_API__==="undefined")window.__VUE_OPTIONS_API__=true;' +
      'if(typeof window.__VUE_PROD_HYDRATION_MISMATCH_DETAILS__==="undefined")window.__VUE_PROD_HYDRATION_MISMATCH_DETAILS__=false;' +
      // 只有未从父页面透传真实 SillyTavern 时才挂兜底实现，并用 Proxy 展开 getContext()（对齐 predefine.js）
      'if(typeof window.SillyTavern==="undefined"){' +
        'window.SillyTavern=new Proxy({getContext:stContext},{' +
          'get:function(t,p){if(p==="getContext")return stContext;var c=stContext();var v=c[p];return typeof v==="function"?v.bind(c):v;},' +
          'has:function(t,p){return p==="getContext"||(p in stContext());}' +
        '});' +
      '}' +
      'rt.getContext=function(){try{if(window.SillyTavern&&typeof window.SillyTavern.getContext==="function")return window.SillyTavern.getContext();}catch(_){}return stContext();};' +
      '["getVariables","getAllVariables","replaceVariables","insertOrAssignVariables","insertVariables","deleteVariable","updateVariablesWith","registerVariableSchema",' +
      '"getChatMessages","setChatMessages","createChatMessages","deleteChatMessages","rotateChatMessages","refreshOneMessage","formatAsDisplayedMessage","retrieveDisplayedMessage",' +
      '"generate","generateRaw","getModelList","stopGenerationById","stopAllGeneration","registerMacroLike","unregisterMacroLike",' +
      '"getLastMessageId","getCurrentMessageId","getMessageId","getScriptId","getScriptName",' +
      '"getCurrentCharacterName","getCurrentCharacterId","getCharacterNames","getCharacterIds","getCharacter","getCharData",' +
      '"getCurrentPersonaName","getCurrentPersonaId","getPersonaNames","getPersonaIds","getPersona",' +
      '"getLoadedPresetName","getPresetNames","getPreset","loadPreset","replacePreset","updatePresetWith",' +
      '"getTavernRegexes","isCharacterTavernRegexesEnabled","replaceTavernRegexes","updateTavernRegexesWith","formatAsTavernRegexedString",' +
      '"substitudeMacros","substituteMacros","triggerSlash","injectPrompts","uninjectPrompts","initializeGlobal","waitGlobalInitialized",' +
      '"getCharWorldbookNames","getCharLorebooks","getCurrentCharPrimaryLorebook","getGlobalWorldbookNames","getWorldbookNames",' +
      '"getLorebooks","getWorldbook","getLorebookEntries","getChatWorldbookName","getChatLorebook","setChatLorebook",' +
      '"getOrCreateChatWorldbook","getOrCreateChatLorebook","createWorldbook","createOrReplaceWorldbook","createLorebook","deleteWorldbook","deleteLorebook",' +
      '"rebindGlobalWorldbooks","rebindCharWorldbooks","setCurrentCharLorebooks","rebindChatWorldbook",' +
      '"getTavernHelperVersion","getSillyTavernVersion","getTavernVersion","getTavernHelperExtensionId","getCharAvatarPath",' +
      '"errorCatched","replaceWorldbook","setLorebookEntries","replaceLorebookEntries","updateWorldbookWith","updateLorebookEntriesWith",' +
      '"createWorldbookEntries","createLorebookEntries","deleteWorldbookEntries","deleteLorebookEntries",' +
      '"eventOn","eventMakeFirst","eventMakeLast","eventOnce","eventOff","eventClearAll","eventClearEvent","eventClearListener","eventEmit"].forEach(function(k){' +
        'if(typeof window[k]==="undefined")window[k]=rt[k];' +
      '});' +
      'window.addEventListener("message",function(ev){' +
        'var d=ev&&ev.data;if(!d||ev.source!==window.parent)return;' +
        'if(d.type==="veyra-th-rpc-res"){rt._resolveRpc(d);return;}' +
        'if(d.type!==EVENT_MSG_TYPE)return;' +
        'if(d.ticket){rt._dispatchWithAck(d).catch(function(){});return;}' +
        'if(d.batchId){' +
          'if(d.history){pendingBatch={id:d.batchId,history:d.history};delete d.history;}' +
          'if(pendingBatch&&pendingBatch.id===d.batchId){' +
            'var packed=pendingBatch.history;' +
            'if(d.lastInBatch)pendingBatch=null;' +
            'd.snapshot=unpack(packed,deferVariables);' +
          '}' +
        '}' +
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

  // 仅注入展示 iframe。自绘卡片可能把 getChatMessages 的原文直接写入文本节点，
  // 跳过普通气泡的显示转换。柏宝书仍需从原消息读取时间，不能改桥接数据。
  function hideFrameTimeTags(root) {
    if (!root || !document.body?.contains(root)) return;
    function clean(node) {
      const parent = node.parentElement;
      if (!parent || parent.tagName === 'SCRIPT' || parent.tagName === 'STYLE') return;
      const text = node.data;
      if (!/<bbs_(?:start|end)\b/i.test(text) || parent.isContentEditable ||
          parent.closest('textarea,pre,code,kbd,samp,script,style,noscript,template')) return;
      // 只处理单行、完整配对的时间标记。缺少闭合标签时绝不向后吞正文。
      const next = text.replace(/<bbs_(start|end)\b[^<>\r\n]*>[^<\r\n]*<\/bbs_\1\s*>/gi, '');
      if (next !== text) node.data = next;
    }
    if (root.nodeType === Node.TEXT_NODE) return clean(root);
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) clean(walker.currentNode);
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
      'overflow-x:auto;overflow-y:hidden;box-sizing:border-box;}' +
      '*,*::before,*::after{box-sizing:border-box;}' +
      'body :is(bbs_start,bbs_end):not(pre *,code *,[contenteditable] *){display:none!important;}' +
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
    const lodashTag = (opts.lodash === false || !lodashVendorCache.text) ? '' : buildLodashScriptTag(lodashVendorCache.text);
    const vueTag = (opts.vue === false || !vueVendorCache.text) ? '' : buildVueScriptTag(vueVendorCache.text);
    const yamlTag = (opts.yaml === false || !yamlVendorCache.text) ? '' : buildYamlScriptTag(yamlVendorCache.text);
    const headInject = storageShim + errorTrap + jqueryTag + lodashTag + vueTag + yamlTag + baseStyle + helperScript;

    const resizeScript =
      '<script data-veyra-resize>' +
      '(function(){' +
      `var id=${JSON.stringify(frameId)};` +
      `var type=${JSON.stringify(RESIZE_MSG_TYPE)};` +
      'var last=0,lastFixed=false;' +
      'function measure(){' +
        'var b=document.body;' +
        'if(!b)return;' +
        'var h=0,fixedStage=false,hiddenRoot=false,visibleRoot=false;' +
        'var cs=window.getComputedStyle?getComputedStyle(b):null;' +
        'var pb=cs?(parseFloat(cs.paddingBottom)||0):0;' +
        'var kids=b.children||[];' +
        'var sy=window.pageYOffset||0;' +
        'var vw=window.innerWidth||0,vh=window.innerHeight||0;' +
        'for(var i=0;i<kids.length;i++){' +
          'var el=kids[i],tag=el.tagName;' +
          'if(tag==="SCRIPT"||tag==="STYLE"||tag==="LINK"||tag==="META"||tag==="TEMPLATE"||tag==="TITLE"||tag==="NOSCRIPT")continue;' +
          'var ecs=window.getComputedStyle?getComputedStyle(el):null;' +
          'if(ecs&&ecs.display==="none"){hiddenRoot=true;continue;}' +
          'visibleRoot=true;' +
          'if(ecs&&ecs.position==="fixed"){' +
            'if(ecs.visibility!=="hidden"&&el.children&&el.children.length>0){' +
              'var fr=el.getBoundingClientRect();' +
              'var fillsStage=(vw>0&&fr.width>=vw*0.6&&vh>0&&fr.height>=vh*0.6)||(ecs.top==="0px"&&ecs.bottom==="0px");' +
              'if(fillsStage)fixedStage=true;' +
            '}' +
            'continue;' +
          '}' +
          'var r=el.getBoundingClientRect();' +
          'var mb=ecs?(parseFloat(ecs.marginBottom)||0):0;' +
          'var bottom=Math.ceil(r.bottom+sy+mb);' +
          'if(bottom>h)h=bottom;' +
        '}' +
        // 隔离沙盒不能直接隐藏 frameElement。只有明确隐藏了所有内容才收起占位。
        'if(hiddenRoot&&!visibleRoot&&!Array.prototype.some.call(b.childNodes,function(n){return n.nodeType===3&&String(n.nodeValue).trim();})){' +
          'if(last!==-1){last=-1;lastFixed=false;try{window.parent.postMessage({type:type,id:id,height:0,collapsed:true},"*");}catch(_){}}' +
          'return;' +
        '}' +
        'if(h>0){' +
          'h=Math.ceil(h+pb);fixedStage=false;' +
          'if(Math.abs(h-last)>=2||lastFixed){last=h;lastFixed=false;try{window.parent.postMessage({type:type,id:id,height:h,fixedStage:false},"*");}catch(_){}}' +
        '}else if(fixedStage){' +
          'if(!lastFixed){lastFixed=true;try{window.parent.postMessage({type:type,id:id,height:1,fixedStage:true},"*");}catch(_){}}' +
        '}else{' +
          'h=Math.max(b.offsetHeight||0,b.scrollHeight||0);' +
          'if(h>0&&Math.abs(h-last)>=2){last=h;try{window.parent.postMessage({type:type,id:id,height:h,fixedStage:false},"*");}catch(_){}}' +
        '}' +
      '}' +
      'function bump(){measure();setTimeout(measure,80);setTimeout(measure,260);setTimeout(measure,480);}' +
      'var ro=null,observed=typeof WeakSet!=="undefined"?new WeakSet():null;' +
      'function watchKids(){if(!ro||!document.body)return;var ks=document.body.children||[];for(var i=0;i<ks.length;i++){var k=ks[i],t=k.tagName;if(t==="SCRIPT"||t==="STYLE"||t==="LINK"||t==="META")continue;if(observed&&observed.has(k))continue;try{ro.observe(k);if(observed)observed.add(k);}catch(_){}}}' +
      'if(typeof ResizeObserver!=="undefined"){try{ro=new ResizeObserver(measure);if(document.documentElement)ro.observe(document.documentElement);if(document.body)ro.observe(document.body);watchKids();}catch(_){}}' +
      hideFrameTimeTags.toString() +
      'hideFrameTimeTags(document.body);' +
      'if(typeof MutationObserver!=="undefined"){try{var mo=new MutationObserver(function(records){' +
        'for(const record of records){' +
          'if(record.type==="characterData")hideFrameTimeTags(record.target);' +
          'else if(record.type==="childList")for(const child of record.addedNodes)hideFrameTimeTags(child);' +
        '}' +
        'watchKids();bump();' +
      '});mo.observe(document.documentElement,{childList:true,subtree:true,attributes:true,characterData:true});}catch(_){}}' +
      'document.addEventListener("transitionend",measure,true);' +
      'document.addEventListener("animationend",measure,true);' +
      'document.addEventListener("toggle",bump,true);' +
      'document.addEventListener("click",bump,true);' +
      'window.addEventListener("resize",bump);' +
      'window.addEventListener("load",bump);' +
      'document.addEventListener("DOMContentLoaded",bump);' +
      'if(document.fonts&&document.fonts.ready){try{document.fonts.ready.then(bump);}catch(_){}}' +
      'bump();' +
      '})();' +
      '</script>';

    const frag = String(htmlFragment || '');
    if (/<html[\s>]/i.test(frag) || /<!doctype\s+html/i.test(frag)) {
      let doc = frag;
      if (/<head[\s>]/i.test(doc)) {
        // 必须用函数替换：headInject 含内联 jQuery/Vue 源码，字符串模板会把源码里的 $1 / $& 当正则替换符破坏掉
        doc = doc.replace(/<head([^>]*)>/i, (_, attrs) => `<head${attrs}>${REFERRER_META}${headInject}`);
      } else if (/<html[^>]*>/i.test(doc)) {
        doc = doc.replace(/<html([^>]*)>/i, (_, attrs) => `<html${attrs}><head>${REFERRER_META}${headInject}</head>`);
      } else {
        doc = REFERRER_META + headInject + doc;
      }
      if (/<\/body>/i.test(doc)) {
        doc = doc.replace(/<\/body>/i, () => `${resizeScript}</body>`);
      } else if (/<\/html>/i.test(doc)) {
        doc = doc.replace(/<\/html>/i, () => `${resizeScript}</html>`);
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
      placement: opts.placement,
      sourceApplied: opts.sourceApplied,
      isEdit: opts.isEdit,
      substituteParams: opts.substituteParams,
      role: opts.role || 'assistant',
      depth: opts.depth || 0,
      charName: opts.charName || '',
      userName: opts.userName || '',
      markHtml: true,
    });

    const segments = segmentMixedContent(transformed);
    if (!segments.length) return '';

    const parts = [];
    let thSnapshot = opts.thSnapshot;
    for (const seg of segments) {
      if (seg.type === 'markdown') {
        parts.push(renderMarkdown(seg.content));
      } else if (isStreaming) {
        parts.push('<div class="th-frame-pending">状态栏渲染中，生成完成后自动展示…</div>');
      } else {
        const frameId = `thf_${++frameSeq}`;
        if (!thSnapshot && opts.getThSnapshot) thSnapshot = opts.getThSnapshot();
        const srcdoc = buildSandboxedSrcdoc(seg.content, {
          frameId,
          isDark,
          textColor,
          thSnapshot: thSnapshot || null,
          cardId: opts.cardId,
          jquerySource: opts.jquerySource,
          jquery: opts.jquery,
        });
        // 默认严格仅启用 allow-scripts；仅当用户针对单张可信角色卡显式开启同源桥接时附加 allow-same-origin
        const sandboxAttr = opts.allowSameOrigin ? 'allow-scripts allow-same-origin' : 'allow-scripts';
        parts.push(
          '<div class="th-frame-wrap">' +
            `<iframe class="th-html-frame" data-frame-id="${escapeAttr(frameId)}" ` +
            `sandbox="${sandboxAttr}" allowfullscreen scrolling="no" srcdoc=${srcdocAttribute(srcdoc, thSnapshot)}></iframe>` +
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

  const registeredButtons = new Map();
  const pendingAcks = new Map();
  // 变量写回 postMessage 在回执之前发出，宿主的异步保存可能更晚结束。
  function runFrameUpdate(frame, handler, data) {
    const waiting = Array.from(pendingAcks.values()).filter(job => job.frames.has(frame));
    const update = (async () => handler.call(bridgeHandlers, data))().then(() => true, err => {
      console.warn('[theater] 脚本更新失败', err);
      return false;
    });
    for (const job of waiting) job.updates.get(frame)?.push(update);
  }
  let ticketSeq = 0;
  function listScriptButtons() {
    const out = [];
    for (const [frame, buttons] of registeredButtons) {
      if (frame.isConnected === false) continue;
      for (const b of buttons) out.push({ ...b });
    }
    return out;
  }
  function notifyButtons() {
    if (typeof bridgeHandlers.onScriptButtonsChanged === 'function') bridgeHandlers.onScriptButtonsChanged(listScriptButtons());
  }
  function registerButtons(frame, entries) {
    if (!Array.isArray(entries) || !frame.classList.contains('th-script-runner')) return;
    const buttons = new Map();
    for (const item of entries.slice(0, 64)) {
      const name = typeof item?.name === 'string' ? item.name.trim() : '';
      if (name && name.length <= 128) buttons.set(name, {
        frameId: frame.dataset.frameId, name, visible: item.visible !== false, event: 'veyra_script_btn_' + name,
      });
    }
    registeredButtons.set(frame, Array.from(buttons.values()));
    notifyButtons();
  }
  function clickScriptButton(frameId, name) {
    for (const [frame, buttons] of registeredButtons) {
      if (frame.dataset.frameId !== frameId || frame.isConnected === false) continue;
      const button = buttons.find(b => b.visible && b.name === name);
      if (!button) return false;
      try {
        frame.contentWindow.postMessage({ type: EVENT_MSG_TYPE, event: button.event, args: [] }, '*');
        return true;
      } catch (_) { return false; }
    }
    return false;
  }
  function releaseScriptFrame(frame) {
    for (const job of pendingAcks.values()) if (job.frames.has(frame)) job.cancel();
    if (registeredButtons.delete(frame)) notifyButtons();
  }
  // 按挂载顺序在各作用域间传递同一阶段的结果，禁止后返回的旧副本覆盖先前的改动。
  async function runMvuPhase(event, args, snapshot, options = {}) {
    const frames = Array.from(document.querySelectorAll('iframe.th-script-runner'));
    const phase = { args, listeners: 0, frames: frames.length };
    for (const frame of frames) {
      if (options.current && !options.current()) throw new Error('当前候选已变化');
      const row = snapshot.mvuRow || snapshot.messages?.[snapshot.lastMessageId];
      if (row && event.startsWith('mag_')) {
        row.data = event === 'mag_before_message_update' ? phase.args[0].variables : phase.args[0];
        row.swipes_data[row.swipe_id] = row.data;
      }
      const ack = await broadcastToIframesAndWait(event, phase.args, snapshot, {
        mvuFrame: frame, runnersOnly: true, returnPayload: true, timeoutMs: 5000,
      });
      if (ack.failed || ack.timedOut || ack.cancelled || !ack.acked) {
        throw new Error(ack.detail || (event + (ack.timedOut ? ' 等待脚本超时' : ' 脚本执行失败')));
      }
      if (Array.isArray(ack.args)) {
        phase.listeners++;
        phase.args = ack.args;
      }
    }
    return phase;
  }

  function broadcastToIframesAndWait(event, payloadOrArgs, snapshot, options = {}) {
    const { signal, timeoutMs = 1500, runnersOnly = false, returnPayload = false } = options;
    const result = returnPayload
      ? { sent: 0, acked: 0, failed: 0, timedOut: 0, cancelled: !!signal?.aborted, mutated: false, payload: null }
      : { sent: 0, acked: 0, failed: 0, timedOut: 0, cancelled: !!signal?.aborted };
    if (result.cancelled || typeof document === 'undefined') return Promise.resolve(result);
    if (!options.mvuFrame && event !== 'generation_started' && event !== 'message_sent' && event !== 'mag_variable_update_ended') {
      broadcastToIframes(event, payloadOrArgs, snapshot);
      return Promise.resolve(result);
    }
    installIframeResizeListener();
    const ticket = ++ticketSeq;
    const frames = new Set(options.mvuFrame ? [options.mvuFrame] : document.querySelectorAll('iframe.th-script-runner'));
    const msg = { type: EVENT_MSG_TYPE, event, snapshot: snapshot || null };
    if (options.mvuFrame) msg.mvuPhase = true;
    if (returnPayload) msg.returnPayload = true;
    if (Array.isArray(payloadOrArgs)) msg.args = payloadOrArgs;
    else if (payloadOrArgs !== undefined) msg.payload = payloadOrArgs;
    if (!runnersOnly) {
      document.querySelectorAll('iframe.th-html-frame').forEach(frame => {
        try { frame.contentWindow.postMessage(msg, '*'); } catch (_) { /* 展示帧已卸载 */ }
      });
    }
    if (!frames.size) return Promise.resolve(result);
    return new Promise(resolve => {
      function finish() {
        pendingAcks.delete(ticket);
        clearTimeout(timer);
        signal?.removeEventListener('abort', cancel);
        resolve(result);
      }
      function cancel() { result.cancelled = true; finish(); }
      let receivedCardVariables = false;
      function ack(frame, ok, ackData) {
        if (!frames.delete(frame)) return;
        if (ok) result.acked++;
        else result.failed++;
        if (options.mvuFrame && ackData) {
          result.args = ackData.args;
          result.detail = ackData.detail;
        }
        if (returnPayload && ackData && ackData.mutated && ackData.payload && typeof ackData.payload === 'object') {
          // 结算时各作用域收到的是独立副本。其他脚本较晚回执不能覆盖角色卡的归档结果。
          if (!receivedCardVariables || !options.preferCardVariables) {
            result.mutated = true;
            result.payload = ackData.payload;
            receivedCardVariables = frame.dataset?.scope === 'card';
          }
        }
        if (!frames.size) finish();
      }
      const timer = setTimeout(() => {
        result.timedOut = frames.size;
        finish();
      }, Number.isFinite(timeoutMs) ? Math.max(0, Math.min(timeoutMs, 5000)) : 1500);
      const updates = new Map(Array.from(frames, frame => [frame, []]));
      pendingAcks.set(ticket, { frames, event, cancel, updates, ack(frame, ok, ackData) {
        const writes = updates.get(frame);
        if (!writes) return;
        updates.delete(frame);
        Promise.all(writes).then(status => {
          if (pendingAcks.has(ticket)) ack(frame, ok && status.every(Boolean), ackData);
        });
      } });
      signal?.addEventListener('abort', cancel, { once: true });
      for (const frame of frames) {
        result.sent++;
        try { frame.contentWindow.postMessage({ ...msg, ticket }, '*'); }
        catch (_) { ack(frame, false); }
      }
    });
  }

  let broadcastSeq = 0;
  // 仅用于一组共用快照、无需回执的连续通知。各事件仍独占一次消息任务。
  function broadcastSnapshotEvents(events, snapshot) {
    if (typeof document === 'undefined' || !events.length) return;
    const batchId = ++broadcastSeq;
    let history;
    const frames = document.querySelectorAll('iframe.th-html-frame, iframe.th-script-runner');
    const runnerEvents = events.filter(item => !item.displayOnly);
    for (const frame of frames) {
      const list = frame.classList.contains('th-script-runner') ? runnerEvents : events;
      const win = frame.contentWindow;
      if (!win || !list.length) continue;
      history ??= packHistory(snapshot);
      try {
        const th = win.TavernHelper;
        if (th?._syncSnapshot) th._syncSnapshot(unpackHistory(history,deferDisplayVariables));
      } catch (_) { /* 非同源窗口通过消息同步 */ }
      let sent = false;
      for (const [i,{event,payload}] of list.entries()) {
        const msg = {type:EVENT_MSG_TYPE,event,batchId,lastInBatch:i===list.length-1};
        if (!sent) msg.history = history;
        if (Array.isArray(payload)) msg.args = payload;
        else if (payload !== undefined) msg.payload = payload;
        try {
          win.postMessage(msg,'*');
          sent = true;
        } catch (_) { /* 首条发送失败时，下一条仍携带快照 */ }
      }
    }
  }

  function broadcastToIframes(event, payloadOrArgs, snapshot, excludeFrameId) {
    if (typeof document === 'undefined') return;
    let serialized;
    const msg = { type: EVENT_MSG_TYPE, event, snapshot: snapshot || null };
    if (Array.isArray(payloadOrArgs)) msg.args = payloadOrArgs;
    else if (payloadOrArgs !== undefined) msg.payload = payloadOrArgs;
    const selector = excludeFrameId === '__runners__'
      ? 'iframe.th-html-frame'
      : 'iframe.th-html-frame, iframe.th-script-runner';
    document.querySelectorAll(selector).forEach((frame) => {
      if (excludeFrameId && excludeFrameId !== '__runners__' && frame.dataset && frame.dataset.frameId === excludeFrameId) return;
      try {
        if (frame.contentWindow) {
          // 同源脚本/状态栏 iframe 同步刷新快照：确保 await Mvu.replaceMvuData() 后
          // 紧接着的 G.getChatMessages / G.getVariables 立即读到新状态，不等异步 postMessage。
          if (snapshot) {
            try {
              const th = frame.contentWindow.TavernHelper;
              if (th && typeof th._syncSnapshot === 'function') {
                serialized ??= JSON.stringify(snapshot);
                th._syncSnapshot(JSON.parse(serialized));
              }
            } catch (_) { /* 沙盒跨源 iframe 走下方 postMessage */ }
          }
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

  function resolveVendorUrl(filename) {
    const scope = globalScope();
    const jqSrc = scope && scope.VeyraTheater && scope.VeyraTheater.jquery && scope.VeyraTheater.jquery.src;
    if (typeof jqSrc === 'string' && jqSrc) {
      const cut = jqSrc.lastIndexOf('/');
      if (cut >= 0) return jqSrc.slice(0, cut + 1) + filename;
    }
    return `/static/theater/vendor/${filename}`;
  }

  /** 带 HTTP 缓存地取一次 vendored Vue 3 全局构建。 */
  async function loadVueSource() {
    if (vueVendorCache.text) return vueVendorCache.text;
    const resp = await fetch(resolveVendorUrl('vue.global.prod.js'), { credentials: 'same-origin' });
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
    const resp = await fetch(resolveVendorUrl('js-yaml.min.js'), { credentials: 'same-origin' });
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

  // 酒馆全局的完整版官方 lodash（window._）：消除手写垫片反复缺 _.xxx 方法的问题
  let zodSource = '';
  async function loadZodSource() {
    if (zodSource) return zodSource;
    const response = await fetch(resolveVendorUrl('zod-4.4.3.min.js'), { credentials: 'same-origin' });
    if (!response.ok) throw new Error('Zod 加载失败（HTTP ' + response.status + '）');
    zodSource = await response.text();
    return zodSource;
  }

  function buildZodScriptTag() {
    return zodSource ? '<script data-veyra-zod>' + zodSource.replace(/<\/script/gi, '<\\/script') + '</script>' : '';
  }

  const lodashVendorCache = { text: '' };

  async function loadLodashSource() {
    if (lodashVendorCache.text) return lodashVendorCache.text;
    const resp = await fetch(resolveVendorUrl('lodash.min.js'), { credentials: 'same-origin' });
    if (!resp.ok) throw new Error(`Lodash 资源加载失败（HTTP ${resp.status}）`);
    lodashVendorCache.text = await resp.text();
    return lodashVendorCache.text;
  }

  function buildLodashScriptTag(source) {
    if (source) lodashVendorCache.text = String(source);
    const body = String(source || lodashVendorCache.text || '');
    if (!body) return '';
    return `<script data-veyra-lodash>${body.replace(/<\/script/gi, '<\\/script')}</script>`;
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
      Object.keys(current).forEach((key) => {
        if (!key.startsWith('__veyra_idb__:')) delete current[key];
      });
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
      'var IDB_PREFIX="__veyra_idb__:";' +
      'function notifyParent(op,key,value){try{window.parent.postMessage({type:MSG_TYPE,cardId:CARD_ID,op:op,key:key,value:value},"*");}catch(_){}}' +
      'function createVirtualStorage(seedData,persistToParent){' +
        'var store=Object.create(null);' +
        'if(seedData&&typeof seedData==="object"){Object.keys(seedData).forEach(function(k){if(k.indexOf(IDB_PREFIX)!==0)store[String(k)]=String(seedData[k]);});}' +
        'function notify(op,key,value){if(!persistToParent)return;notifyParent(op,key,value);}' +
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
      // 虚拟 IndexedDB 垫片：供无 allow-same-origin 的预设/全局/卡片沙盒使用，避免 indexedDB.open 抛 SecurityError，
      // 并复用 veyra-th-vstorage 通道按卡/预设维度持久化。
      'function createVirtualIndexedDB(seedData){' +
        'var dbs=Object.create(null);' +
        'function ensureDb(name){if(!dbs[name])dbs[name]={version:0,stores:Object.create(null)};return dbs[name];}' +
        'function ensureStore(dbObj,sName){if(!dbObj.stores[sName])dbObj.stores[sName]=Object.create(null);return dbObj.stores[sName];}' +
        'function wireKey(dbName,sName,k){return IDB_PREFIX+encodeURIComponent(dbName)+":"+encodeURIComponent(sName)+":"+String(k);}' +
        'if(seedData&&typeof seedData==="object"){' +
          'Object.keys(seedData).forEach(function(rawK){' +
            'if(rawK.indexOf(IDB_PREFIX)!==0)return;' +
            'var rest=rawK.slice(IDB_PREFIX.length);var p1=rest.indexOf(":");if(p1<0)return;' +
            'var p2=rest.indexOf(":",p1+1);if(p2<0)return;' +
            'try{' +
              'var dName=decodeURIComponent(rest.slice(0,p1));var sName=decodeURIComponent(rest.slice(p1+1,p2));var key=rest.slice(p2+1);' +
              'var dbObj=ensureDb(dName);if(dbObj.version<1)dbObj.version=1;' +
              'var st=ensureStore(dbObj,sName);st[key]=JSON.parse(String(seedData[rawK]));' +
            '}catch(_){}' +
          '});' +
        '}' +
        'function makeReq(){return {result:undefined,error:null,readyState:"pending",onsuccess:null,onerror:null,onupgradeneeded:null,addEventListener:function(t,fn){if(t==="success")this.onsuccess=fn;else if(t==="error")this.onerror=fn;else if(t==="upgradeneeded")this.onupgradeneeded=fn;},removeEventListener:function(){}};}' +
        'function fire(req,fnName,val){if(val!==undefined)req.result=val;req.readyState="done";var fn=req[fnName];if(typeof fn==="function"){try{fn.call(req,{target:req});}catch(_){}}}' +
        'function makeDbHandle(dbName,dbObj){' +
          'function listNames(){var a=Object.keys(dbObj.stores);a.contains=function(x){return a.indexOf(String(x))>=0;};return a;}' +
          'return {' +
            'name:dbName,' +
            'get version(){return dbObj.version;},' +
            'get objectStoreNames(){return listNames();},' +
            'createObjectStore:function(sName){ensureStore(dbObj,String(sName));return {name:String(sName)};},' +
            'deleteObjectStore:function(sName){delete dbObj.stores[String(sName)];},' +
            'close:function(){},' +
            'transaction:function(storeNames,mode){' +
              'var pending=0,done=false,timer=null;' +
              'var tx={mode:mode||"readonly",oncomplete:null,onerror:null,onabort:null,error:null,' +
                'abort:function(){done=true;if(timer)clearTimeout(timer);if(typeof tx.onabort==="function")try{tx.onabort({target:tx});}catch(_){}},' +
                'addEventListener:function(t,fn){if(t==="complete")tx.oncomplete=fn;else if(t==="error")tx.onerror=fn;else if(t==="abort")tx.onabort=fn;},' +
                'removeEventListener:function(){}' +
              '};' +
              'function scheduleComplete(){if(done)return;if(timer)clearTimeout(timer);timer=setTimeout(function(){if(done||pending>0)return;done=true;if(typeof tx.oncomplete==="function")try{tx.oncomplete({target:tx});}catch(_){}},0);}' +
              'function track(fn){pending+=1;Promise.resolve().then(function(){try{fn();}finally{pending-=1;if(pending<=0)scheduleComplete();}});}' +
              'tx.objectStore=function(sName){' +
                'var sn=String(sName);var st=ensureStore(dbObj,sn);' +
                'return {' +
                  'name:sn,' +
                  'get:function(k){var r=makeReq();var ks=String(k);track(function(){fire(r,"onsuccess",Object.prototype.hasOwnProperty.call(st,ks)?st[ks]:undefined);});return r;},' +
                  'put:function(v,k){var r=makeReq();var ks=String(k!==undefined?k:(v&&v.id!==undefined?v.id:""));track(function(){st[ks]=v;try{notifyParent("set",wireKey(dbName,sn,ks),JSON.stringify(v));}catch(_){}fire(r,"onsuccess",ks);});return r;},' +
                  'add:function(v,k){return this.put(v,k);},' +
                  'delete:function(k){var r=makeReq();var ks=String(k);track(function(){delete st[ks];notifyParent("remove",wireKey(dbName,sn,ks),null);fire(r,"onsuccess",undefined);});return r;},' +
                  'clear:function(){var r=makeReq();track(function(){Object.keys(st).forEach(function(ks){delete st[ks];notifyParent("remove",wireKey(dbName,sn,ks),null);});fire(r,"onsuccess",undefined);});return r;},' +
                  'getAll:function(){var r=makeReq();track(function(){fire(r,"onsuccess",Object.keys(st).map(function(ks){return st[ks];}));});return r;},' +
                  'getAllKeys:function(){var r=makeReq();track(function(){fire(r,"onsuccess",Object.keys(st));});return r;},' +
                  'count:function(){var r=makeReq();track(function(){fire(r,"onsuccess",Object.keys(st).length);});return r;},' +
                  'openCursor:function(){' +
                    'var r=makeReq();var keys=Object.keys(st);var idx=0;' +
                    'function step(){' +
                      'if(idx>=keys.length){fire(r,"onsuccess",null);return;}' +
                      'var k=keys[idx];var cur={key:k,primaryKey:k,value:st[k],continue:function(){idx+=1;track(step);}};' +
                      'fire(r,"onsuccess",cur);' +
                    '}' +
                    'track(step);return r;' +
                  '}' +
                '};' +
              '};' +
              'scheduleComplete();' +
              'return tx;' +
            '}' +
          '};' +
        '}' +
        'return {' +
          'open:function(name,version){' +
            'var r=makeReq();var dbName=String(name||"default");var ver=Number(version)||1;' +
            'Promise.resolve().then(function(){' +
              'var existed=Boolean(dbs[dbName]);var dbObj=ensureDb(dbName);var oldVer=dbObj.version;' +
              'var handle=makeDbHandle(dbName,dbObj);r.result=handle;' +
              'if(!existed||ver>oldVer){dbObj.version=ver;if(typeof r.onupgradeneeded==="function"){try{r.onupgradeneeded({target:r,oldVersion:oldVer,newVersion:ver});}catch(_){}}}' +
              'fire(r,"onsuccess",handle);' +
            '});' +
            'return r;' +
          '},' +
          'deleteDatabase:function(name){' +
            'var r=makeReq();var dbName=String(name||"default");' +
            'Promise.resolve().then(function(){' +
              'var dbObj=dbs[dbName];if(dbObj){Object.keys(dbObj.stores).forEach(function(sn){Object.keys(dbObj.stores[sn]).forEach(function(ks){notifyParent("remove",wireKey(dbName,sn,ks),null);});});delete dbs[dbName];}' +
              'fire(r,"onsuccess",undefined);' +
            '});' +
            'return r;' +
          '}' +
        '};' +
      '}' +
      // 优先装在 window 实例上；某些 WebView 里 window 上的属性是只读 getter，
      // 退一步装到 Window.prototype 上，保证卡片脚本拿到的 localStorage 一定是垫片
      'var LS=createVirtualStorage(initialData,true),SS=createVirtualStorage({},false);' +
      'function install(k,v){' +
        'try{Object.defineProperty(window,k,{value:v,configurable:true,enumerable:true});return;}catch(_){}' +
        'try{Object.defineProperty(Window.prototype,k,{get:function(){return v;},configurable:true,enumerable:true});}catch(__){}' +
      '}' +
      'install("localStorage",LS);install("sessionStorage",SS);' +
      'if(typeof window.indexedDB==="undefined"||String(window.origin||"")==="null"){install("indexedDB",createVirtualIndexedDB(initialData));}' +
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

  function computeFixedStageIdealHeight() {
    const vw = (typeof window !== 'undefined' && window.innerWidth) || 0;
    const vh = (typeof window !== 'undefined' && window.innerHeight) || 0;
    const isMobile = vw > 0 && vw <= 760;
    // 全视口 position:fixed 舞台卡（如魔典）在非同源沙盒里拿不到父页高度，
    // 按视口给出合理默认舞台高度，避免被初始 120px 截断，同时尊重卡片更高的实测值
    return isMobile
      ? Math.max(480, Math.min(700, vh > 0 ? Math.round(vh - 140) : 640))
      : Math.max(560, Math.min(800, vh > 0 ? Math.round(vh - 120) : 760));
  }

  function installIframeResizeListener(handlers) {
    if (handlers) setIframeBridgeHandlers(handlers);
    if (listenerInstalled || typeof window === 'undefined' || typeof document === 'undefined') {
      return;
    }
    listenerInstalled = true;
    // 父页窗口尺寸变化（手机横竖屏切换、软键盘收起）时重算固定舞台框架高度
    if (typeof window.addEventListener === 'function') {
      window.addEventListener('resize', () => {
        if (typeof document.querySelectorAll !== 'function') return;
        const ideal = computeFixedStageIdealHeight();
        document.querySelectorAll('iframe.th-html-frame[data-fixed-stage="1"]').forEach((f) => {
          f.style.height = `${ideal}px`;
        });
      });
    }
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
        && data.type !== 'veyra-th-rpc'
        && data.type !== 'veyra-th-buttons'
        && data.type !== 'veyra-th-event-ack'
      ) return;

      const safeId = (typeof CSS !== 'undefined' && CSS.escape)
        ? CSS.escape(data.id)
        : data.id.replace(/[^a-zA-Z0-9_-]/g, '');
      const frame = document.querySelector(`iframe[data-frame-id="${safeId}"]`);
      if (!frame || frame.dataset.frameId !== data.id || !event.source || event.source !== frame.contentWindow) return;

      if (data.type === 'veyra-th-buttons') {
        registerButtons(frame, data.buttons);
      } else if (data.type === 'veyra-th-event-ack') {
        const job = pendingAcks.get(data.ticket);
        if (job && job.event === data.event) job.ack(frame, data.ok === true, data);
      } else if (data.type === RESIZE_MSG_TYPE) {
        const wrap = frame.parentElement;
        if (wrap?.classList?.contains('th-frame-wrap')) {
          if (data.collapsed === true) {
            wrap.dataset.frameCollapsed = '1';
            return;
          }
          if (data.fixedStage || Number(data.height) > 0) delete wrap.dataset.frameCollapsed;
        }
        if (data.fixedStage) {
          frame.dataset.fixedStage = '1';
          const curH = parseFloat(frame.style.height) || 0;
          // 全视口 fixed 舞台卡：若卡片自身（如 iframeGuard）已把高度设到 >=400px，不与之抢夺控制权
          if (curH >= 400) return;
          const ideal = computeFixedStageIdealHeight();
          const rawH = Number(data.height);
          const targetH = Number.isFinite(rawH) && rawH > ideal ? Math.ceil(rawH) : ideal;
          const clamped = Math.max(MIN_IFRAME_HEIGHT, Math.min(MAX_IFRAME_HEIGHT, targetH));
          frame.style.height = `${clamped}px`;
          void frame.offsetHeight;
          return;
        }
        const rawH = Number(data.height);
        if (!Number.isFinite(rawH) || rawH <= 0) return;
        const clamped = Math.max(MIN_IFRAME_HEIGHT, Math.min(MAX_IFRAME_HEIGHT, Math.ceil(rawH)));
        const nextH = `${clamped}px`;
        if (frame.style.height !== nextH) {
          frame.style.height = nextH;
          // 同步触发一次几何提交，避免 Chromium/WebView2 在 iframe 高度跳变后命中测试区域滞后
          void frame.offsetHeight;
        }
      } else if (data.type === VARS_MSG_TYPE && typeof bridgeHandlers.onVarsUpdate === 'function') {
        if (data.mvuTicket != null && !pendingAcks.get(data.mvuTicket)?.frames.has(frame)) return;
        runFrameUpdate(frame, bridgeHandlers.onVarsUpdate, data);
      } else if (data.type === SLASH_MSG_TYPE && typeof bridgeHandlers.onTriggerSlash === 'function') {
        bridgeHandlers.onTriggerSlash(String(data.command || ''));
      } else if (data.type === SET_MSGS_MSG_TYPE && typeof bridgeHandlers.onSetChatMessages === 'function') {
        if (data.mvuTicket != null && !pendingAcks.get(data.mvuTicket)?.frames.has(frame)) return;
        runFrameUpdate(frame, bridgeHandlers.onSetChatMessages, data);
      } else if (data.type === INJECT_PROMPTS_MSG_TYPE && typeof bridgeHandlers.onInjectPrompts === 'function') {
        runFrameUpdate(frame, bridgeHandlers.onInjectPrompts, data);
      } else if (data.type === EMIT_MSG_TYPE && data.event) {
        // 中央事件总线：将任意 iframe 的 eventEmit 转发给其余所有活跃 iframe（排除发送者防止回环）
        broadcastToIframes(data.event, Array.isArray(data.args) ? data.args : [], null, data.id);
      } else if (data.type === SCRIPT_ERR_MSG_TYPE && typeof bridgeHandlers.onScriptError === 'function') {
        bridgeHandlers.onScriptError(data);
      } else if (data.type === 'veyra-th-rpc') {
        const reqId = data.reqId;
        const reply = (ok, result, error) => {
          try {
            frame.contentWindow.postMessage({ type: 'veyra-th-rpc-res', reqId, ok, result, error }, '*');
          } catch (_) { /* 忽略已卸载 iframe */ }
        };
        if (typeof bridgeHandlers.onRpc === 'function') {
          Promise.resolve(bridgeHandlers.onRpc(String(data.action || ''), data.payload || {}))
            .then((res) => reply(true, res))
            .catch((err) => reply(false, undefined, (err && err.message) || String(err)));
        } else {
          reply(true, undefined);
        }
      }
    });
  }

  // 仅处理普通规则。默认返回干净正文，markHtml:true 只用于即时展示副本。
  function applySourceRegexScripts(text, scripts, ctx) {
    const context = { ...ctx, mode: 'source', markHtml: ctx?.markHtml === true };
    return applyRegexScripts(text, normalizeRegexScripts(scripts), context);
  }

  function applyPromptRegexScripts(text, scripts, ctx) {
    const list = normalizeRegexScripts(scripts);
    const promptCtx = Object.assign({}, ctx, { mode: 'prompt', markHtml: false });
    return applyRegexScripts(text, list, promptCtx);
  }

  const statusPlaceholderProbeCache = typeof WeakMap === 'function' ? new WeakMap() : null;

  /**
   * 用真实正则试跑判断角色卡是否需要自动补齐 <StatusPlaceHolderImpl/>：
   * - 若无任何启用的 AI 展示层正则在 findRegex 中涉及 StatusPlaceHolderImpl 且替换非空，直接返回 false。
   * - 否则用不含占位符与含占位符的短探测文本分别试跑展示层正则：
   *   只有当补上占位符后确实产出了更多 HTML 面板（或把占位符消费为非空内容）时返回 true；
   *   若卡片已有自注入兜底正则（如负向前瞻补充规则），两次 HTML 面板数相同，自动返回 false。
   */
  function needsStatusPlaceholder(scripts) {
    if (!Array.isArray(scripts) || !scripts.length) return false;
    if (statusPlaceholderProbeCache && statusPlaceholderProbeCache.has(scripts)) {
      return statusPlaceholderProbeCache.get(scripts);
    }
    const list = normalizeRegexScripts(scripts);
    const hasCandidate = list.some((r) => (
      r && !r.disabled && !r.promptOnly
      && (!Array.isArray(r.placement) || r.placement.includes(2))
      && String(r.replaceString || '').trim().length > 0
      && /StatusPlaceHolderImpl/i.test(String(r.findRegex || ''))
    ));
    let needed = false;
    if (hasCandidate) {
      const probe = 'veyra_status_probe';
      const baseOut = applyRegexScripts(probe, list, { placement: 2, depth: 0, markHtml: true });
      const withOut = applyRegexScripts(`${probe}\n\n<StatusPlaceHolderImpl/>`, list, { placement: 2, depth: 0, markHtml: true });
      const baseHtml = segmentMixedContent(baseOut).filter((s) => s.type === 'html').length;
      const withHtml = segmentMixedContent(withOut).filter((s) => s.type === 'html').length;
      needed = withHtml > baseHtml;
    }
    if (statusPlaceholderProbeCache) statusPlaceholderProbeCache.set(scripts, needed);
    return needed;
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
    applySourceRegexScripts,
    applyPromptRegexScripts,
    needsStatusPlaceholder,
    segmentMixedContent,
    createTavernHelperRuntime,
    createDisplaySnapshotBatch,
    buildTavernHelperInlineScript,
    referencesJQuery,
    resolveJQuerySource,
    buildJQueryScriptTag,
    referencesVue,
    loadVueSource,
    buildVueScriptTag,
    loadYamlSource,
    buildYamlScriptTag,
    runMvuPhase,
    loadZodSource,
    buildZodScriptTag,
    loadLodashSource,
    buildLodashScriptTag,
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
    broadcastSnapshotEvents,
    broadcastToIframesAndWait,
    listScriptButtons, clickScriptButton, releaseScriptFrame,
    installIframeResizeListener,
  };
});
