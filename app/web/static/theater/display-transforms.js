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

  /**
   * 仅在代码块之外清理未消费的 XML/HTML 外壳标签（保留正文、代码块与普通比较符号如 a < b）。
   * 对应 SillyTavern 气泡里浏览器会自动忽略未知自定义标签的行为，避免新预设/角色卡反复露标。
   */
  function stripUnrenderedTagsOutsideCode(raw) {
    const src = String(raw || '');
    if (!src || !src.includes('<')) return src;
    // 切分围栏代码块与行内反引号代码，代码内部原样保留
    const parts = src.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
    for (let i = 0; i < parts.length; i += 2) {
      let seg = parts[i];
      if (!seg || !seg.includes('<')) continue;
      seg = seg
        .replace(/<bbs_(?:start|end)\b[^>]*>[\s\S]*?<\/bbs_(?:start|end)>[ \t]*\r?\n?/gi, '')
        .replace(/<(?:UpdateVariable|update_variable)\b[^>]*>[\s\S]*?<\/(?:UpdateVariable|update_variable)>[ \t]*\r?\n?/gi, '')
        .replace(/<(?:script|style)\b[^>]*>[\s\S]*?<\/(?:script|style)>[ \t]*\r?\n?/gi, '')
        .replace(/<!--[\s\S]*?-->[ \t]*\r?\n?/g, '')
        .replace(/<option\b[^>]*>([\s\S]*?)<\/option>/gi, (_, inner) => `• ${String(inner || '').trim()}`)
        .replace(/<br\s*\/?>/gi, '\n')
        .replace(/<hr\s*\/?>/gi, '\n\n')
        // 独占一行的未知 XML/HTML 标签（含自闭合）：整行移除，不留多余空行
        .replace(/^[ \t]*<\/?[a-zA-Z][a-zA-Z0-9_:-]*(?:\s+[^<>]*)?\/?>[ \t]*(?:\r?\n|$)/gm, '')
        // 行内剩余的未知 XML/HTML 标签：仅剥离标签壳，保留内部正文
        .replace(/<\/?[a-zA-Z][a-zA-Z0-9_:-]*(?:\s+[^<>]*)?\/?>/g, '');
      parts[i] = seg;
    }
    return parts.join('');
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

  function renderInline(escaped) {
    const md = escaped
      .replace(/`([^`\n]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em class="th-action">$1</em>');
    return highlightDialogueQuotes(md);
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
  };
});
