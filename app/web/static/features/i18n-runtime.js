// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：界面多语言语言包翻译与 DOM 监听
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.i18nRuntime = function (ctx) {
    const { UIT, escapeHtml } = ctx;

    const I18N = {
      zh: { chat: '对话', start: '开始', habits: '习惯', appearance: '外观', voice: '语音', usage: '用量', models: '形象', persona: '人格', memory: '记忆', extensions: '扩展', games: '游戏', settings: '设置' },
      en: { chat: 'Chat', start: 'Start', habits: 'Habits', appearance: 'Appearance', voice: 'Voice', usage: 'Usage', models: 'Models', persona: 'Persona', memory: 'Memory', extensions: 'Extensions', games: 'Games', settings: 'Settings' },
    };

    // —— 多语言：语言包翻译（zh / en 之外的语言走这里）——
    // 语言包是 JSON（后端把 app\i18n 与 data\i18n 合并后给），键是界面里的中文原文、
    // 值是译文。只翻「界面骨架」：导航、按钮、面板标签、短提示；查不到就保持中文。
    // 聊天正文、输入框、代码块永远不翻（见 I18N_SKIP）。
    const I18N_ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];
    const I18N_SKIP = 'script,style,pre,code,textarea,#log,.msg,.bubble,.board,[data-no-i18n]';
    let i18nPack = null;      // { code, strings, patterns }；null = 中文/英文（引擎不介入）
    let i18nTouched = [];     // 翻过的节点，切回中文时要还原
    let i18nPacks = [];       // 下拉里的语言列表（/api/ui 给）

    function i18nLookup(text) {
      if (!i18nPack) return null;
      return UIT.i18nLookup(i18nPack.strings, i18nPack.patterns, text);
    }

    // 文本节点前后的空白要保住，否则「收起侧边栏 ▾」这类会粘在一起
    function i18nKeepSpace(src, out) {
      const lead = (src.match(/^\s*/) || [''])[0];
      const tail = (src.match(/\s*$/) || [''])[0];
      return lead + out + tail;
    }

    function i18nSkipNode(node) {
      const el = node.nodeType === 1 ? node : node.parentElement;
      if (!el || !el.closest) return true;
      if (el.closest(I18N_SKIP)) return true;
      // 整块翻译的元素（data-i18n）内部不再逐节点翻，免得把整句拆碎
      if (el.closest('[data-i18n]')) return true;
      return !!el.isContentEditable;
    }

    // 一句话里夹着 <b> 之类的标签时，逐文本节点翻会翻不动（碎片匹配不上）。
    // 给那个元素加 data-i18n，就整块翻：属性值当键，空值就用它原来的 textContent。
    function i18nTranslateWhole(el) {
      if (!i18nPack || el.nodeType !== 1 || !el.hasAttribute('data-i18n')) return;
      if (i18nSkipNodeThrough(el)) return;
      const raw = el.__i18nWhole != null ? el.__i18nWhole : el.textContent;
      const key = el.getAttribute('data-i18n') || raw;
      const out = i18nLookup(key);
      if (out == null) return;
      if (el.__i18nWhole == null) { el.__i18nWhole = raw; i18nTouched.push(el); }
      el.textContent = out;
    }

    // 整块元素的"跳过"判断要绕过它自己那一层（它自己就带 data-i18n）
    function i18nSkipNodeThrough(el) {
      if (!el.closest) return true;
      if (el.closest(I18N_SKIP)) return true;
      return !!el.isContentEditable;
    }

    function i18nTranslateText(node) {
      if (!i18nPack || node.nodeType !== 3 || i18nSkipNode(node)) return;
      const src = node.__i18nSrc != null ? node.__i18nSrc : node.nodeValue;
      const out = i18nLookup(src);
      if (out == null) return;
      if (node.__i18nSrc == null) { node.__i18nSrc = src; i18nTouched.push(node); }
      node.nodeValue = i18nKeepSpace(src, out);
    }

    function i18nTranslateAttrs(el) {
      if (!i18nPack || !el.getAttribute) return;
      for (const name of I18N_ATTRS) {
        if (!el.hasAttribute(name)) continue;
        if (!el.__i18nAttr) el.__i18nAttr = {};
        const raw = el.__i18nAttr[name] != null ? el.__i18nAttr[name] : el.getAttribute(name);
        const out = i18nLookup(raw);
        if (out == null) continue;
        if (el.__i18nAttr[name] == null) { el.__i18nAttr[name] = raw; i18nTouched.push([el, name]); }
        el.setAttribute(name, out);
      }
    }

    function i18nWalk(root) {
      if (!i18nPack || !root) return;
      if (root.nodeType === 3) { i18nTranslateText(root); return; }
      if (root.nodeType !== 1) return;
      if (root.closest && root.closest(I18N_SKIP)) return;
      // 先处理整块翻译的元素，再走逐节点的短文案
      if (root.hasAttribute('data-i18n')) i18nTranslateWhole(root);
      for (const el of root.querySelectorAll('[data-i18n]')) i18nTranslateWhole(el);
      i18nTranslateAttrs(root);
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
      let node = walker.nextNode();
      while (node) {
        if (node.nodeType === 3) i18nTranslateText(node);
        else i18nTranslateAttrs(node);
        node = walker.nextNode();
      }
    }

    function i18nRestore() {
      for (const item of i18nTouched) {
        if (Array.isArray(item)) {
          const [el, name] = item;
          const orig = el.__i18nAttr && el.__i18nAttr[name];
          if (orig != null) el.setAttribute(name, orig);
        } else if (item.nodeType === 1 && item.__i18nWhole != null) {
          item.textContent = item.__i18nWhole;
        } else if (item.__i18nSrc != null) {
          item.nodeValue = item.__i18nSrc;
        }
      }
      i18nTouched = [];
    }

    let i18nObserver = null;
    function i18nWatch() {
      if (i18nObserver || !window.MutationObserver) return;
      i18nObserver = new MutationObserver((list) => {
        if (!i18nPack) return;
        for (const m of list) {
          for (const n of m.addedNodes) {
            if (n.nodeType === 1 && n.closest && n.closest(I18N_SKIP)) continue;
            if (n.nodeType === 3 && i18nSkipNode(n)) continue;
            i18nWalk(n);
          }
        }
      });
      i18nObserver.observe(document.body, { childList: true, subtree: true });
    }

    async function applyI18n(code) {
      const want = String(code || 'zh');
      if (want === 'zh' || want === 'en') {
        // 中文是原文，英文仍走上面那张老字典：引擎只负责把之前翻过的还原
        i18nPack = null;
        i18nRestore();
        document.documentElement.lang = want === 'en' ? 'en' : 'zh-CN';
        return;
      }
      if (i18nPack && i18nPack.code === want) return;
      try {
        const resp = await fetch('/api/i18n/' + encodeURIComponent(want));
        if (!resp.ok) throw new Error('pack ' + resp.status);
        const pack = await resp.json();
        i18nRestore();
        i18nPack = { code: want, strings: pack.strings || {}, patterns: pack.patterns || [] };
        document.documentElement.lang = want;
        i18nWatch();
        i18nWalk(document.body);
      } catch (_) {
        // 包读不到/JSON 坏了：保持中文，绝不把界面刷成空白
        i18nPack = null;
        i18nRestore();
        document.documentElement.lang = 'zh-CN';
      }
    }

    function i18nOptionsHtml() {
      const packs = i18nPacks && i18nPacks.length
        ? i18nPacks
        : [{ code: 'zh', label: '中文' }, { code: 'en', label: 'English' }];
      return packs.map((p) => '<option value="' + escapeHtml(p.code) + '">' +
        escapeHtml(p.label || p.code) + '</option>').join('');
    }

    return {
      I18N,
      setPacks: (packs) => { i18nPacks = packs; },
      applyI18n,
      i18nOptionsHtml,
    };
  };
})();
