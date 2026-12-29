/* Veyra 前端纯函数：不碰 DOM，浏览器和 node 都能用。
 *
 * 为什么要单独一个文件：这些逻辑出错**不会抛异常**，只会让界面悄悄变样
 * （译文失效、时间显示错、转义漏一个字符被当标签执行），
 * 靠肉眼很难在特定条件下撞见 —— 拆出来就能在 node 里直接测。
 *
 * 用法：
 *   浏览器：<script src="/static/ui-utils.js?v=N"></script> → window.UiUtils
 *   node  ：const UIT = require('../web/static/ui-utils.js')
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.UiUtils = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  // HTML 转义。注意：**单引号不转**（沿用原来的行为，属性和文本里都兼容）。
  function escapeHtml(text) {
    return String(text).replace(/[&<>"]/g, (c) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
    }[c]));
  }

  function fmtBytes(value) {
    const n = Number(value) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  }

  // 今天 / 昨天只给时分，今年给「11月20日 15:19」，跨年时聊天仍保留时分。
  // `now` 可以传（Date 或毫秒），测试用；不传就是现在。
  function fmtWhen(ts, now, keepClock = false) {
    const n = Number(ts);
    if (!n) return '—';
    const when = new Date(n * 1000);
    const current = now instanceof Date ? now : new Date(now == null ? Date.now() : now);
    const pad = (v) => String(v).padStart(2, '0');
    const clock = pad(when.getHours()) + ':' + pad(when.getMinutes());
    const sameDay = (a, b) => a.toDateString() === b.toDateString();
    if (sameDay(when, current)) return '今天 ' + clock;
    const yesterday = new Date(current.getFullYear(), current.getMonth(), current.getDate() - 1);
    if (sameDay(when, yesterday)) return '昨天 ' + clock;
    if (when.getFullYear() === current.getFullYear()) {
      return (when.getMonth() + 1) + '月' + when.getDate() + '日 ' + clock;
    }
    const date = when.getFullYear() + '-' + pad(when.getMonth() + 1) + '-' + pad(when.getDate());
    return keepClock ? date + ' ' + clock : date;
  }

  // 语言包命中：先精确匹配（去掉首尾空白），再按 patterns 依次试正则。
  // 返回 null = 没命中（调用方保持中文原文，不能返回空串，否则界面会变空白）。
  //
  // 占位符用 `{1}` / `{2}` 这种写法（和语言包文档一致），**不是** JS 的 `$1`：
  // 2026-11-22 单测发现原来的实现直接把 `{1} 件の会話` 原样吐了出来 —— 因为
  // `String.replace` 只认 `$1`，`{1}` 会被当普通文本。
  function i18nLookup(strings, patterns, text) {
    const key = String(text == null ? '' : text).trim();
    if (!key) return null;
    const table = strings || {};
    if (Object.prototype.hasOwnProperty.call(table, key)) return table[key];
    for (const pair of patterns || []) {
      if (!Array.isArray(pair) || pair.length !== 2) continue;
      let re = null;
      try {
        re = new RegExp(pair[0]);
      } catch (_) {
        continue; // 坏正则跳过，别让整个包失效
      }
      const found = key.match(re);
      if (!found) continue;
      return String(pair[1]).replace(/\{(\d+)\}/g, (whole, index) => {
        const captured = found[Number(index)];
        return captured == null ? whole : captured;
      });
    }
    return null;
  }

  // 把她的一段回复拆成几个气泡。
  //
  // 规则要和内核的 `agent_core.segments.split_messages()` 对齐：**按单换行拆**、
  // 去掉空行、最多 maxParts 条（多的并进最后一条）。
  // 2026-11-24：之前前端按「空行」拆，而系统提示告诉她「一行就是一条消息」——
  // 于是她按换行写、界面却挤在一个气泡里（只有偶尔用空行时才分开）。
  function splitBubbles(text, maxParts) {
    const cap = Number(maxParts) || 0;
    const lines = String(text == null ? '' : text)
      .replace(/\r\n?/g, '\n')
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean);
    if (lines.length <= 1) return lines;
    if (cap > 0 && lines.length > cap) {
      const head = lines.slice(0, cap - 1);
      const tail = lines.slice(cap - 1).join(' ');
      return head.concat(tail);
    }
    return lines;
  }

  // 把用户敲的颜色码收敛成 `#rrggbb`（小写）；认不出来返回 null。
  // 2026-11-28：外观页原来只有系统原生调色板（<input type="color">），没法直接敲色号。
  // 接受 `#4f6ef7` / `4f6ef7` / `#abc`（三位缩写展开成 aabbcc），忽略首尾空白与大小写。
  function normalizeHex(value) {
    let text = String(value == null ? '' : value).trim().toLowerCase();
    if (text.charAt(0) === '#') text = text.slice(1);
    if (/^[0-9a-f]{3}$/.test(text)) {
      text = text.split('').map((ch) => ch + ch).join('');
    }
    return /^[0-9a-f]{6}$/.test(text) ? '#' + text : null;
  }

  // 两个 hex 按比例混合（ratio 是 a 的占比），给气泡同色渐变用。
  function mixHex(a, b, ratio) {
    const pa = normalizeHex(a);
    const pb = normalizeHex(b);
    if (!pa || !pb) return null;
    const cut = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
    const ca = cut(pa);
    const cb = cut(pb);
    const out = ca.map((v, i) => Math.round(v * ratio + cb[i] * (1 - ratio)));
    return '#' + out.map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, '0')).join('');
  }

  // 渐变站点（2026-11-28）："#4f556d@0,#ff8a3d@100" <-> [{c, p}]
  // 解析时按位置排序、夹到 0~100、最多 6 段；认不出来就返回 []（调用方回落到自动渐变）。
  function parseStops(text) {
    const raw = String(text == null ? '' : text).trim();
    if (!raw) return [];
    const out = [];
    for (const part of raw.split(',')) {
      const piece = part.trim();
      const match = /^(#[0-9a-fA-F]{6})@(\d{1,3})$/.exec(piece);
      if (!match) return [];
      const color = normalizeHex(match[1]);
      const pos = Math.max(0, Math.min(100, Number(match[2])));
      if (!color) return [];
      out.push({ c: color, p: Math.round(pos) });
    }
    if (out.length < 2 || out.length > 6) return [];
    out.sort((a, b) => a.p - b.p);
    return out;
  }

  function formatStops(stops) {
    return (stops || [])
      .map((stop) => (normalizeHex(stop.c) || '#000000') + '@' + Math.round(Math.max(0, Math.min(100, stop.p))))
      .join(',');
  }

  // 渐变条：角度默认 135°（斜向），传了就按那个角度
  function gradientCss(stops, angle) {
    const raw = Number(angle);
    const deg = Number.isFinite(raw) ? ((raw % 360) + 360) % 360 : 135;
    const list = (stops || []).map(
      (stop) => (normalizeHex(stop.c) || '#000000') + ' ' + Math.round(stop.p) + '%'
    );
    return list.length ? 'linear-gradient(' + Math.round(deg) + 'deg, ' + list.join(', ') + ')' : null;
  }

  // 某个位置上的颜色（在渐变条上点一下加点时用）
  function stopColorAt(stops, position) {
    const list = stops || [];
    if (!list.length) return null;
    const at = Math.max(0, Math.min(100, Number(position) || 0));
    if (at <= list[0].p) return list[0].c;
    const last = list[list.length - 1];
    if (at >= last.p) return last.c;
    for (let i = 0; i < list.length - 1; i += 1) {
      const a = list[i];
      const b = list[i + 1];
      if (at >= a.p && at <= b.p) {
        const span = b.p - a.p || 1;
        const k = 1 - (at - a.p) / span;   // mixHex 的第三个参数是 a 的占比
        return mixHex(b.c, a.c, 1 - k) || a.c;
      }
    }
    return last.c;
  }

  // 聊天气泡的涂法（2026-11-28）：返回可直接写进 `--user` 的值。  //   accent   -> null（交给 CSS 的主题渐变，不带内联变量）
  //   solid    -> 单色（start）
  //   gradient -> 两色渐变：start → end；end 没填就用 start 压暗 28%
  // `start` 为空时用 `accent`（当前主题主色）兜底；都认不出来返回 null。
  function bubblePaint(style, start, end, accent, angle) {
    const first = normalizeHex(start) || normalizeHex(accent);
    if (style === 'solid') return first;
    if (style === 'gradient') {
      const stops = parseStops(end);
      if (stops.length >= 2) return gradientCss(stops, angle);
      if (!first) return null;
      return gradientCss([
        { c: first, p: 0 },
        { c: mixHex(first, '#000000', 0.72) || first, p: 100 },
      ], angle);
    }
    return null;
  }

  // 给定一个背景色，返回更可读的文字色（白 or 近黑）。
  // 2026-11-28：气泡颜色可由用户自选，浅色底配白字会糊成一片，所以按对比度挑。
  function readableInk(hex) {
    const color = normalizeHex(hex);
    if (!color) return null;
    const channel = (v) => {
      const n = v / 255;
      return n <= 0.03928 ? n / 12.92 : Math.pow((n + 0.055) / 1.055, 2.4);
    };
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
    const lum = 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
    const whiteContrast = 1.05 / (lum + 0.05);
    const darkContrast = (lum + 0.05) / 0.0587;   // #141821 的相对亮度约 0.0087
    return whiteContrast >= darkContrast ? '#ffffff' : '#141821';
  }

  // 聊天背景（2026-11-28）："" -> null（跟主题）；solid -> 单色；gradient -> 站点渐变
  function bgPaint(style, color, stops, accent, angle) {
    const base = normalizeHex(color) || normalizeHex(accent);
    if (style === 'solid') return base;
    if (style === 'gradient') {
      const parsed = parseStops(stops);
      if (parsed.length >= 2) return gradientCss(parsed, angle);
      // 没站点：和编辑器一样，用这个颜色 → 往白里拉 28% 作为默认两站
      if (!base) return null;
      return gradientCss([
        { c: base, p: 0 },
        { c: mixHex(base, '#ffffff', 0.28) || base, p: 100 },
      ], angle);
    }
    return null;
  }

  // 生物钟（2026-11-29）：距离上次输入超过 threshold 就算「打盹」。
  // 时钟回拨/坏值一律当「刚动过」——宁可不睡，也不能一开页面就躺着。
  function isIdle(lastActiveMs, nowMs, thresholdMs) {
    const last = Number(lastActiveMs);
    const now = Number(nowMs);
    const limit = Number(thresholdMs);
    if (!isFinite(last) || !isFinite(now) || !isFinite(limit) || limit <= 0) return false;
    if (now <= last) return false;
    return now - last >= limit;
  }

  // 夜间时段（2026-11-29）：`hour` 落在 [start, 24) ∪ [0, end)（start > end，跨零点）
  // 或 [start, end)（start < end，不跨零点）。start === end 视为「没有夜间」。
  // 只认 0–23 的整数小时；坏值一律 false（宁可不开夜间色温，也别白天变暗）。
  function isNightHour(hour, startHour, endHour) {
    const h = Number(hour);
    const start = Number(startHour);
    const end = Number(endHour);
    if (!isFinite(h) || !isFinite(start) || !isFinite(end)) return false;
    if (h < 0 || h > 23) return false;
    const s = ((Math.trunc(start) % 24) + 24) % 24;
    const e = ((Math.trunc(end) % 24) + 24) % 24;
    if (s === e) return false;
    return s > e ? (h >= s || h < e) : (h >= s && h < e);
  }

  const BOND_SLOTS = ['关系', '偏好', '约定', '进行中'];

  // 羁绊抽屉（2026-11-29）：按固定四槽分组（关系→偏好→约定→进行中），
  // 槽内把未过期排前、已过期排后，未过期里钉住的排前；保留 retired 条目不过滤。
  function groupBondItems(items) {
    const buckets = {};
    for (const slot of BOND_SLOTS) buckets[slot] = [];
    let total = 0;
    for (const raw of Array.isArray(items) ? items : []) {
      if (!raw || typeof raw !== 'object') continue;
      const slot = String(raw.slot || '').trim();
      if (!Object.prototype.hasOwnProperty.call(buckets, slot)) continue;
      const text = String(raw.text || '').trim();
      if (!text) continue;
      buckets[slot].push({
        slot,
        text,
        pinned: Boolean(raw.pinned),
        retired: Boolean(raw.retired),
        at: Number(raw.at) || 0,
        seen_at: Number(raw.seen_at) || 0,
      });
      total += 1;
    }
    const groups = BOND_SLOTS.map((slot) => {
      const list = buckets[slot].slice().sort((a, b) => {
        if (a.retired !== b.retired) return a.retired ? 1 : -1;
        if (!a.retired && a.pinned !== b.pinned) return a.pinned ? -1 : 1;
        return 0;
      });
      return { slot, items: list };
    });
    return { total, groups };
  }

  // 距离底部多近算「贴着底」（2026-11-29）：手机键盘把视口压矮后，要不要重新贴底看它。
  function isNearBottom(scrollHeight, scrollTop, clientHeight, slack) {
    const h = Number(scrollHeight);
    const t = Number(scrollTop);
    const c = Number(clientHeight);
    const s = Number(slack);
    if (!isFinite(h) || !isFinite(t) || !isFinite(c)) return false;
    const gap = h - t - c;
    return gap < (isFinite(s) && s > 0 ? s : 140);
  }

  // 键盘把窗口压矮后，把 scrollTop 顶同样多，底部内容才不会掉出去（2026-11-29）。
  // heightDelta = 旧高度 - 新高度（变矮为正）；结果夹在 [0, 新的最大可滚距离]。
  function anchorScrollTop(scrollTop, heightDelta, maxScroll) {
    const t = Number(scrollTop);
    const d = Number(heightDelta);
    const m = Number(maxScroll);
    if (!isFinite(t) || !isFinite(d)) return 0;
    const next = t + d;
    const cap = isFinite(m) && m > 0 ? m : 0;
    return Math.max(0, Math.min(next, cap));
  }

  // 流式打字预览清洗：剥掉完整与半截 [[emotion:…]] 或 <｜DSML… 内部标记，避免打字时闪烁原文。
  function cleanStreamPreview(text) {
    let out = String(text == null ? '' : text);
    out = out.replace(/\[\[\s*emotion\s*:[^\]]*\]\]/gi, '');
    out = out.replace(/<[｜|][^>]*calls>[\s\S]*$/i, '');
    out = out.replace(/<[｜|][^<>\n]*[｜|]>/g, '');
    out = out.replace(/(?:\[\[(?:[^\]]*)?|<[｜|][^\n>]*)$/, '');
    return out.trimEnd();
  }

  function hasRichMarkdown(text) {
    const src = String(text == null ? '' : text).replace(/\r\n?/g, '\n');
    if (/^\s*```/m.test(src)) return true;
    if (/^\s*#{1,4}\s+\S/m.test(src)) return true;
    if (/^\s*>\s+\S/m.test(src)) return true;
    const listMatches = src.match(/^\s*(?:[-*+]\s+|\d+\.\s+)\S/gm);
    return Boolean(listMatches && listMatches.length >= 2);
  }

  function escapeAttr(text) {
    return String(text == null ? '' : text).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[c]));
  }

  function renderInlineMarkdown(line) {
    const src = String(line == null ? '' : line);
    const codeSlots = [];
    let withSlots = src.replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeSlots.length;
      codeSlots.push('<code class="md-inline">' + escapeAttr(code) + '</code>');
      return `\u0000CODE${idx}\u0000`;
    });
    const linkSlots = [];
    withSlots = withSlots.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      const idx = linkSlots.length;
      linkSlots.push(
        '<a class="md-link" href="' + escapeAttr(url) +
        '" target="_blank" rel="noopener noreferrer">' + escapeAttr(label) + '</a>'
      );
      return `\u0000LINK${idx}\u0000`;
    });
    let html = escapeAttr(withSlots);
    html = html.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
    html = html.replace(/\u0000LINK(\d+)\u0000/g, (_, i) => linkSlots[Number(i)] || '');
    html = html.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSlots[Number(i)] || '');
    return html;
  }

  function renderCodeBlock(lang, codeLines) {
    const cleanLang = String(lang || '').trim().toLowerCase().replace(/[^a-z0-9_+#.-]/g, '') || 'text';
    const body = escapeAttr(codeLines.join('\n'));
    return (
      '<div class="md-code-wrap">' +
        '<div class="md-code-head">' +
          '<span class="md-lang">' + escapeAttr(cleanLang) + '</span>' +
          '<button type="button" class="md-copy">复制</button>' +
        '</div>' +
        '<pre class="md-code"><code>' + body + '</code></pre>' +
      '</div>'
    );
  }

  // 流式安全的轻量 Markdown 渲染：支持未闭合代码围栏、标题、列表、引用、行内代码与安全外链。
  function renderMarkdown(text, opts = {}) {
    const raw = String(text == null ? '' : text).replace(/\r\n?/g, '\n');
    if (!raw) return '';
    if (!hasRichMarkdown(raw)) {
      return raw.split('\n').map((line) => renderInlineMarkdown(line)).join('<br>');
    }
    const lines = raw.split('\n');
    const out = [];
    let i = 0;
    let para = [];
    const flushPara = () => {
      if (!para.length) return;
      out.push('<p class="md-p">' + para.map((l) => renderInlineMarkdown(l)).join('<br>') + '</p>');
      para = [];
    };

    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(/^\s*```([^\n]*)$/);
      if (fence) {
        flushPara();
        const lang = fence[1] || '';
        const codeLines = [];
        i += 1;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
          codeLines.push(lines[i]);
          i += 1;
        }
        // 流式模式下未闭合的代码围栏照样渲染成代码块，避免闪烁回纯文本
        if (i < lines.length && /^\s*```\s*$/.test(lines[i])) i += 1;
        else if (!opts.streaming && codeLines.length === 0 && !lang) {
          para.push(line);
          continue;
        }
        out.push(renderCodeBlock(lang, codeLines));
        continue;
      }
      const heading = line.match(/^\s*(#{1,4})\s+(.+)$/);
      if (heading) {
        flushPara();
        const level = heading[1].length;
        out.push(`<div class="md-h md-h${level}">${renderInlineMarkdown(heading[2].trim())}</div>`);
        i += 1;
        continue;
      }
      if (/^\s*>\s?/.test(line)) {
        flushPara();
        const quoteLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ''));
          i += 1;
        }
        out.push(
          '<blockquote class="md-quote">' +
            quoteLines.map((q) => renderInlineMarkdown(q)).join('<br>') +
          '</blockquote>'
        );
        continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        flushPara();
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push('<li>' + renderInlineMarkdown(lines[i].replace(/^\s*[-*+]\s+/, '')) + '</li>');
          i += 1;
        }
        out.push('<ul class="md-list">' + items.join('') + '</ul>');
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        flushPara();
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push('<li>' + renderInlineMarkdown(lines[i].replace(/^\s*\d+\.\s+/, '')) + '</li>');
          i += 1;
        }
        out.push('<ol class="md-list">' + items.join('') + '</ol>');
        continue;
      }
      if (!line.trim()) {
        flushPara();
        i += 1;
        continue;
      }
      para.push(line);
      i += 1;
    }
    flushPara();
    return out.join('');
  }

  return {
    escapeHtml, fmtBytes, fmtWhen, i18nLookup, splitBubbles,
    normalizeHex, mixHex, parseStops, formatStops, gradientCss, stopColorAt,
    bubblePaint, bgPaint, readableInk, isIdle, isNightHour,
    BOND_SLOTS, groupBondItems, isNearBottom, anchorScrollTop,
    cleanStreamPreview, hasRichMarkdown, renderMarkdown,
  };
});
