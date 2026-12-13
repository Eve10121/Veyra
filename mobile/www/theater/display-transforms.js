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

  const registry = [
    {
      id: 'veyra_hide_bbs_timestamps',
      stage: 'pre',
      order: 15,
      // 仅隐藏前端气泡中的柏宝书时间戳与 MVU 更新块标签，原始消息与模型上下文保持原样
      fn: (text) => String(text || '')
        .replace(/<bbs_(?:start|end)\b[^>]*>[\s\S]*?<\/bbs_(?:start|end)>[ \t]*\r?\n?/gi, '')
        .replace(/<(?:UpdateVariable|update_variable)\b[^>]*>[\s\S]*?<\/(?:UpdateVariable|update_variable)>[ \t]*\r?\n?/gi, ''),
    },
  ];

  function escapeHtml(text) {
    return String(text || '')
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

  function renderInline(escaped) {
    return escaped
      .replace(/`([^`\n]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em class="th-action">$1</em>');
  }

  /**
   * 安全的轻量级角色扮演 Markdown 渲染器（已做 HTML 转义，防止脚本注入）。
   */
  function renderSafeMarkdown(rawText) {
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
            .map((l) => renderInline(escapeHtml(l.replace(/^>\s?/, ''))))
            .join('<br>');
          htmlParts.push(`<blockquote class="th-quote">${quoteBody}</blockquote>`);
        } else {
          const body = lines
            .map((l) => renderInline(escapeHtml(l)))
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

    let html = renderSafeMarkdown(current);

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

  return {
    escapeHtml,
    renderSafeMarkdown,
    registerDisplayTransform,
    unregisterDisplayTransform,
    listDisplayTransforms,
    applyDisplayTransforms,
  };
});
