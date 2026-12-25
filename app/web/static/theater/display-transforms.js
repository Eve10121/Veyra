// 剧场消息渲染转换管道（为 Phase 4 酒馆正则脚本预留 displayTransforms[] 钩子）
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.displayTransforms = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const HIDDEN_BLOCK_TAGS = new Set([
    'bbs_start',
    'bbs_end',
    'updatevariable',
    'update_variable',
    'script',
    'style',
    'ap_status',
  ]);

  function isAsciiLetter(code) {
    return (code >= 65 && code <= 90) || (code >= 97 && code <= 122);
  }

  function isTagNameChar(code) {
    return isAsciiLetter(code)
      || (code >= 48 && code <= 57)
      || code === 95 || code === 45 || code === 58; // _ - :
  }

  function skipLineBreakAfter(str, idx) {
    let p = idx;
    while (p < str.length && (str[p] === ' ' || str[p] === '\t')) p += 1;
    if (str[p] === '\r') p += 1;
    if (str[p] === '\n') p += 1;
    return p;
  }

  function findClosingTagEnd(lower, tagName, fromIdx) {
    const needle = `</${tagName}`;
    let pos = fromIdx;
    while (pos < lower.length) {
      const hit = lower.indexOf(needle, pos);
      if (hit < 0) return -1;
      const afterName = hit + needle.length;
      const ch = lower.charCodeAt(afterName);
      if (afterName < lower.length && isTagNameChar(ch)) {
        pos = afterName;
        continue;
      }
      const gt = lower.indexOf('>', afterName);
      return gt < 0 ? -1 : gt + 1;
    }
    return -1;
  }

  /**
   * 线性字符扫描剥离未知 XML/HTML 外壳标签（无 HTML 正则，彻底规避不完整多字符清理问题）。
   */
  function scanAndStripTags(seg, collapseSpaces) {
    if (!seg || !seg.includes('<')) return seg;
    const lower = seg.toLowerCase();
    let out = '';
    let pos = 0;

    while (pos < seg.length) {
      const lt = seg.indexOf('<', pos);
      if (lt < 0) {
        out += seg.slice(pos);
        break;
      }
      if (lt > pos) out += seg.slice(pos, lt);

      // HTML 注释 <!-- ... -->
      if (seg.startsWith('<!--', lt)) {
        const end = seg.indexOf('-->', lt + 4);
        if (end >= 0) {
          pos = skipLineBreakAfter(seg, end + 3);
          continue;
        }
      }

      let cursor = lt + 1;
      const isClosing = seg[cursor] === '/';
      if (isClosing) cursor += 1;
      if (cursor >= seg.length || !isAsciiLetter(seg.charCodeAt(cursor))) {
        out += '<';
        pos = lt + 1;
        continue;
      }
      const nameStart = cursor;
      while (cursor < seg.length && isTagNameChar(seg.charCodeAt(cursor))) cursor += 1;
      const tagName = lower.slice(nameStart, cursor);

      // 属性区不能包含未闭合的 '<'
      const gt = seg.indexOf('>', cursor);
      if (gt < 0 || (seg.indexOf('<', cursor) !== -1 && seg.indexOf('<', cursor) < gt)) {
        out += '<';
        pos = lt + 1;
        continue;
      }
      const afterTag = gt + 1;

      if (!isClosing && HIDDEN_BLOCK_TAGS.has(tagName)) {
        const closeEnd = findClosingTagEnd(lower, tagName, afterTag);
        pos = closeEnd >= 0 ? skipLineBreakAfter(seg, closeEnd) : skipLineBreakAfter(seg, afterTag);
        continue;
      }
      if (!isClosing && tagName === 'option') {
        const closeEnd = findClosingTagEnd(lower, 'option', afterTag);
        if (closeEnd >= 0) {
          const closeStart = lower.lastIndexOf('</option', closeEnd);
          const inner = seg.slice(afterTag, closeStart >= afterTag ? closeStart : closeEnd).trim();
          out += `• ${inner}`;
          pos = closeEnd;
          continue;
        }
      }
      if (!isClosing && tagName === 'br') {
        out += '\n';
        pos = afterTag;
        continue;
      }
      if (!isClosing && tagName === 'hr') {
        out += '\n\n';
        pos = afterTag;
        continue;
      }

      // 独占一行的外壳标签连同换行一起清掉，避免留下空行
      const lineStart = out.lastIndexOf('\n') + 1;
      const onlySpacesBefore = /^[ \t]*$/.test(out.slice(lineStart));
      let afterWs = afterTag;
      while (afterWs < seg.length && (seg[afterWs] === ' ' || seg[afterWs] === '\t')) afterWs += 1;
      const lineEndAfter = afterWs >= seg.length || seg[afterWs] === '\n' || seg[afterWs] === '\r';
      if (onlySpacesBefore && lineEndAfter) {
        out = out.slice(0, lineStart);
        pos = skipLineBreakAfter(seg, afterTag);
      } else {
        if (collapseSpaces) out += ' ';
        pos = afterTag;
      }
    }
    return out;
  }

  /**
   * 仅在代码块之外清理未消费的 XML/HTML 外壳标签（保留正文、代码块与普通比较符号如 a < b）。
   * 对应 SillyTavern 气泡里浏览器会自动忽略未知自定义标签的行为，避免新预设/角色卡反复露标。
   */
  function stripUnrenderedTagsOutsideCode(raw) {
    const src = String(raw || '');
    if (!src || !src.includes('<')) return src;
    const parts = src.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
    for (let i = 0; i < parts.length; i += 2) {
      parts[i] = scanAndStripTags(parts[i], false);
    }
    return parts.join('');
  }

  function stripPlainTags(raw) {
    return scanAndStripTags(String(raw || ''), true).replace(/\s+/g, ' ').trim();
  }

  /** 代写输出只保留用户正文：去掉预设格式要求的包装与元信息标签。 */
  function stripImpersonationMarkup(raw) {
    let text = String(raw ?? '');
    if (!text) return '';
    text = text.replace(/<think_fox~?>[\s\S]*?<\/think_fox~?>/gi, '');
    text = text.replace(/<(?:think|thinking|thought|reasoning)\b[^>]*>[\s\S]*?<\/(?:think|thinking|thought|reasoning)\s*>/gi, '');
    text = text.replace(/<(bbs_start|bbs_end|updatevariable|update_variable|fox_selc|fox_tip|ap_status|script|style)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '');
    text = text.replace(/<\/?content\b[^>]*>/gi, '');
    text = text.replace(/<StatusPlaceHolderImpl\b[^>]*\/?>(?:\s*<\/StatusPlaceHolderImpl\s*>)?/gi, '');
    text = text.replace(/<\/?(?:content|bbs_start|bbs_end|updatevariable|update_variable|fox_selc|fox_tip|think_fox~?|think|thinking|reasoning|script|style|ap_status)\b[^>]*>/gi, '');
    text = scanAndStripTags(text, false);
    return text.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  }

  const registry = [
    {
      id: 'veyra_hide_bbs_timestamps',
      stage: 'pre',
      order: 15,
      // 仅隐藏前端气泡中的柏宝书时间戳、MVU 更新块与任意未消费 XML/HTML 外壳标签（原始消息与模型上下文保持原样）
      fn: (text) => stripUnrenderedTagsOutsideCode(text),
    },
  ];

  function escapeHtml(text) {
    return String(text ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function registerDisplayTransform(fn, options) {
    if (typeof fn !== 'function') return;
    const opts = options || {};
    const entry = {
      id: String(opts.id || `tr_${registry.length + 1}`),
      stage: opts.stage === 'post' ? 'post' : 'pre',
      order: Number.isFinite(Number(opts.order)) ? Number(opts.order) : 100,
      fn,
    };
    const idx = registry.findIndex((item) => item.id === entry.id);
    if (idx >= 0) registry[idx] = entry;
    else registry.push(entry);
    registry.sort((a, b) => a.order - b.order);
  }

  function unregisterDisplayTransform(id) {
    const idx = registry.findIndex((item) => item.id === id);
    if (idx >= 0) registry.splice(idx, 1);
  }

  function listDisplayTransforms() {
    return registry.slice();
  }

  function highlightDialogueQuotes(html) {
    // 跳过 <code> 块与 HTML 标签属性；若整段加粗本身就是一句“对话”，把 span 包在 <strong> 外侧
    const withBold = html.replace(
      /(<strong>(?:“[^“”\n]+”|「[^「」\n]+」)<\/strong>)/g,
      '<span class="th-dialogue">$1</span>'
    );
    const parts = withBold.split(/(<code\b[^>]*>[\s\S]*?<\/code>|<span class="th-dialogue">[\s\S]*?<\/span>|<[^>]+>)/g);
    for (let i = 0; i < parts.length; i += 2) {
      if (!parts[i]) continue;
      parts[i] = parts[i].replace(/(“[^“”\n]+”|「[^「」\n]+」)/g, '<span class="th-dialogue">$1</span>');
    }
    return parts.join('');
  }

  function getCharxParser() {
    if (typeof module === 'object' && module.exports) {
      try { return require('./charx-parser.js'); } catch (_) { return null; }
    }
    return (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.charxParser) || null;
  }

  function renderInline(escaped, context) {
    const imgTokens = [];
    const withImages = escaped.replace(/!\[([^\]\n]*)\]\(([^)\n]+)\)/g, (full, altEsc, rawUriEsc) => {
      const rawUri = rawUriEsc.replace(/&amp;/g, '&').trim();
      const charx = getCharxParser();
      const card = context && context.card;
      let resolved = '';
      if (charx && typeof charx.resolveCardAssetUri === 'function') {
        resolved = charx.resolveCardAssetUri(card, rawUri);
      }
      if (!resolved && charx && typeof charx.isSafeBitmapDataUrl === 'function' && charx.isSafeBitmapDataUrl(rawUri)) {
        resolved = rawUri;
      }
      if (resolved) {
        const idx = imgTokens.length;
        imgTokens.push(`<img class="th-card-asset-img" src="${resolved}" alt="${altEsc}" loading="lazy" />`);
        return `\u0000IMG${idx}\u0000`;
      }
      if (/^(?:embeded|embedded):\/\/|^__asset:/i.test(rawUri)) {
        const idx = imgTokens.length;
        imgTokens.push(`<span class="th-asset-missing">[缺失资源：${altEsc || rawUriEsc}]</span>`);
        return `\u0000IMG${idx}\u0000`;
      }
      return full;
    });
    const md = withImages
      .replace(/`([^`\n]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em class="th-action">$1</em>');
    const highlighted = highlightDialogueQuotes(md);
    if (!imgTokens.length) return highlighted;
    return highlighted.replace(/\u0000IMG(\d+)\u0000/g, (_m, n) => imgTokens[Number(n)] || '');
  }

  /**
   * 安全的轻量级角色扮演 Markdown 渲染器（已做 HTML 转义，防止脚本注入）。
   */
  function renderSafeMarkdown(rawText, context) {
    const text = String(rawText || '').replace(/\r\n?/g, '\n');
    if (!text) return '';

    // 切分围栏代码块，避免内部被行内规则改写
    const segments = text.split(/(```[\s\S]*?```)/g);
    const htmlParts = [];

    for (const seg of segments) {
      if (!seg) continue;
      if (seg.startsWith('```') && seg.endsWith('```') && seg.length >= 6) {
        const inner = seg.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\n/, '');
        htmlParts.push(`<pre class="th-code"><code>${escapeHtml(inner)}</code></pre>`);
        continue;
      }

      const paragraphs = seg.split(/\n{2,}/);
      for (const para of paragraphs) {
        const trimmed = para.trim();
        if (!trimmed) continue;
        const lines = trimmed.split('\n');
        if (lines.every((l) => /^>\s?/.test(l))) {
          const quoteBody = lines
            .map((l) => renderInline(escapeHtml(l.replace(/^>\s?/, '')), context))
            .join('<br>');
          htmlParts.push(`<blockquote class="th-quote">${quoteBody}</blockquote>`);
        } else {
          const body = lines
            .map((l) => renderInline(escapeHtml(l), context))
            .join('<br>');
          htmlParts.push(`<p>${body}</p>`);
        }
      }
    }

    return htmlParts.join('');
  }

  /**
   * 剧场消息统一渲染入口：pre 文本转换 -> 安全 Markdown -> post 钩子。
   */
  function applyDisplayTransforms(rawText, ctx) {
    const context = ctx || {};
    let current = String(rawText || '');

    for (const item of registry) {
      if (item.stage !== 'pre') continue;
      try {
        const next = item.fn(current, context);
        if (typeof next === 'string') current = next;
      } catch (_) {
        // 单个正则或转换器异常不破坏消息渲染
      }
    }

    let html = renderSafeMarkdown(current, context);

    for (const item of registry) {
      if (item.stage !== 'post') continue;
      try {
        const next = item.fn(html, context);
        if (typeof next === 'string') html = next;
      } catch (_) {
        // 忽略异常转换器
      }
    }

    return html;
  }

  // ── 思维链（<think> / <thinking> / <reasoning>）──────────────────────────
  // 展示层折叠用：返回 { reasoning, body, streaming }；落盘原文不动。
  function extractThinkBlocks(rawText) {
    const raw = String(rawText || '');
    const blocks = [];
    let body = raw.replace(/<(think|thinking|reasoning)\b[^>]*>([\s\S]*?)<\/\1\s*>/gi, (_m, _tag, inner) => {
      const text = String(inner || '').trim();
      if (text) blocks.push(text);
      return '';
    });
    // 流式到一半、后面还没闭合的思考块
    const openMatch = /<(think|thinking|reasoning)\b[^>]*>([\s\S]*)$/i.exec(body);
    if (openMatch) {
      const text = String(openMatch[2] || '').trim();
      if (text) blocks.push(text);
      body = body.slice(0, openMatch.index);
      return { reasoning: blocks.join('\n\n').trim(), body: body.trim(), streaming: true };
    }
    return { reasoning: blocks.join('\n\n').trim(), body: body.trim(), streaming: false };
  }

  /** 只要正文（发给下一轮 LLM 用，去掉思考块）。 */
  function stripThinkBlocks(rawText) {
    return extractThinkBlocks(rawText).body;
  }

  return {
    escapeHtml,
    renderSafeMarkdown,
    registerDisplayTransform,
    unregisterDisplayTransform,
    listDisplayTransforms,
    applyDisplayTransforms,
    extractThinkBlocks,
    stripThinkBlocks,
    stripPlainTags,
    stripImpersonationMarkup,
  };
});
