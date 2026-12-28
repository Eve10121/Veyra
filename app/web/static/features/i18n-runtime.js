// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：界面多语言语言包翻译与 DOM 监听
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.i18nRuntime = function (ctx) {
    const { UIT, escapeHtml } = ctx;

    const I18N = {
      zh: { chat: '对话', start: '开始', habits: '习惯', appearance: '外观', voice: '语音', usage: '用量', models: '形象', persona: '人格', memory: '记忆', extensions: '扩展', tasks: '任务', games: '游戏', settings: '设置' },
      en: { chat: 'Chat', start: 'Start', habits: 'Habits', appearance: 'Appearance', voice: 'Voice', usage: 'Usage', models: 'Models', persona: 'Persona', memory: 'Memory', extensions: 'Extensions', tasks: 'Tasks', games: 'Games', settings: 'Settings' },
    };

    // —— 多语言：语言包翻译（zh 之外的所有语言均走语言包，包括 en / ja / ko / zh-Hant）——
    // 语言包是 JSON（后端把 app\i18n 与 data\i18n 合并后给），键是界面里的中文原文、
    // 值是译文。除对话消息正文与用户输入/代码块外，所有界面文案都参与翻译。
    const I18N_ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];
    const I18N_SKIP_TEXT = 'script,style,pre,code,textarea,.msg,.row:not(.typing) .bubble,.proc-detail,.proc-result,[data-no-i18n]';
    const I18N_SKIP_ATTRS = 'script,style,pre,code,.msg,.proc-detail,.proc-result,[data-no-i18n]';
    let i18nPack = null;      // { code, strings, patterns }；null = 中文原文（引擎不介入）
    let i18nTouched = [];     // 翻过的节点，切回中文或切换语言时要还原
    let i18nPacks = [];       // 下拉里的语言列表（/api/ui 给）
    let i18nMutating = false; // 自身改写 DOM 期间屏蔽 MutationObserver 递归

    function i18nLookup(text) {
      if (!i18nPack) return null;
      return UIT.i18nLookup(i18nPack.strings, i18nPack.patterns, text);
    }

    function t(text) {
      const out = i18nLookup(text);
      return out != null ? out : String(text == null ? '' : text);
    }

    // 文本节点前后的空白要保住，否则「收起侧边栏 ▾」这类会粘在一起
    function i18nKeepSpace(src, out) {
      const lead = (src.match(/^\s*/) || [''])[0];
      const tail = (src.match(/\s*$/) || [''])[0];
      return lead + out + tail;
    }

    function i18nSkipTextNode(node) {
      const el = node.nodeType === 1 ? node : node.parentElement;
      if (!el || !el.closest) return true;
      if (el.closest(I18N_SKIP_TEXT)) return true;
      // 整块翻译的元素（data-i18n）内部不再逐节点翻，免得把整句拆碎
      if (el.closest('[data-i18n]')) return true;
      return !!el.isContentEditable;
    }

    function i18nSkipAttrEl(el) {
      if (!el || !el.closest) return true;
      if (el.closest(I18N_SKIP_ATTRS)) return true;
      return !!el.isContentEditable;
    }

    // 整块元素的"跳过"判断要绕过它自己那一层（它自己就带 data-i18n）
    function i18nSkipWholeEl(el) {
      if (!el || !el.closest) return true;
      if (el.closest(I18N_SKIP_TEXT)) return true;
      return !!el.isContentEditable;
    }

    // 一句话里夹着 <b> 之类的标签时，逐文本节点翻会翻不动（碎片匹配不上）。
    // 给那个元素加 data-i18n，就整块翻：属性值当键，空值就用它原来的 textContent。
    function i18nTranslateWhole(el) {
      if (!i18nPack || el.nodeType !== 1 || !el.hasAttribute('data-i18n')) return;
      if (i18nSkipWholeEl(el)) return;
      const raw = el.__i18nWhole != null ? el.__i18nWhole : el.textContent;
      const key = el.getAttribute('data-i18n') || raw;
      const out = i18nLookup(key);
      if (out == null) return;
      if (el.__i18nWhole == null) {
        el.__i18nWhole = raw;
        el.__i18nWholeHtml = el.innerHTML;
        i18nTouched.push(el);
      }
      el.__i18nWholeOut = out;
      if (el.textContent !== out) {
        el.textContent = out;
      }
    }

    function i18nTranslateText(node) {
      if (!i18nPack || node.nodeType !== 3 || i18nSkipTextNode(node)) return;
      const src = node.__i18nSrc != null ? node.__i18nSrc : node.nodeValue;
      const out = i18nLookup(src);
      if (out == null) return;
      if (node.__i18nSrc == null) { node.__i18nSrc = src; i18nTouched.push(node); }
      const next = i18nKeepSpace(src, out);
      node.__i18nOut = next;
      if (node.nodeValue !== next) node.nodeValue = next;
    }

    function i18nTranslateAttrs(el) {
      if (!i18nPack || !el || el.nodeType !== 1 || !el.getAttribute) return;
      if (i18nSkipAttrEl(el)) return;
      for (const name of I18N_ATTRS) {
        if (!el.hasAttribute(name)) continue;
        if (!el.__i18nAttr) el.__i18nAttr = {};
        if (!el.__i18nAttrOut) el.__i18nAttrOut = {};
        const raw = el.__i18nAttr[name] != null ? el.__i18nAttr[name] : el.getAttribute(name);
        const out = i18nLookup(raw);
        if (out == null) continue;
        if (el.__i18nAttr[name] == null) { el.__i18nAttr[name] = raw; i18nTouched.push([el, name]); }
        el.__i18nAttrOut[name] = out;
        if (el.getAttribute(name) !== out) el.setAttribute(name, out);
      }
    }

    function withMutating(fn) {
      const prev = i18nMutating;
      i18nMutating = true;
      try {
        fn();
      } finally {
        // MutationObserver 回调是异步微任务：必须同步 takeRecords() 清空自身写入产生的记录，
        // 否则微任务执行时 i18nMutating 已恢复为 false，会误删 __i18nSrc 导致切换语言失效。
        if (!prev && i18nObserver) i18nObserver.takeRecords();
        i18nMutating = prev;
      }
    }

    function i18nWalk(root) {
      if (!i18nPack || !root) return;
      withMutating(() => {
        if (root.nodeType === 3) { i18nTranslateText(root); return; }
        if (root.nodeType !== 1) return;
        if (root.closest && root.closest(I18N_SKIP_ATTRS)) return;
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
      });
    }

    function i18nRestore() {
      withMutating(() => {
        for (const item of i18nTouched) {
          if (Array.isArray(item)) {
            const [el, name] = item;
            const orig = el.__i18nAttr && el.__i18nAttr[name];
            if (orig != null) {
              if (el.getAttribute(name) !== orig) el.setAttribute(name, orig);
              delete el.__i18nAttr[name];
              if (el.__i18nAttrOut) delete el.__i18nAttrOut[name];
            }
          } else if (item.nodeType === 1 && item.__i18nWhole != null) {
            if (item.__i18nWholeHtml != null) item.innerHTML = item.__i18nWholeHtml;
            else item.textContent = item.__i18nWhole;
            delete item.__i18nWhole;
            delete item.__i18nWholeHtml;
            delete item.__i18nWholeOut;
          } else if (item.__i18nSrc != null) {
            if (item.nodeValue !== item.__i18nSrc) item.nodeValue = item.__i18nSrc;
            delete item.__i18nSrc;
            delete item.__i18nOut;
          }
        }
        i18nTouched = [];
      });
    }

    let i18nObserver = null;
    function i18nWatch() {
      if (i18nObserver || !window.MutationObserver) return;
      i18nObserver = new MutationObserver((list) => {
        if (!i18nPack || i18nMutating) return;
        withMutating(() => {
          for (const m of list) {
            if (m.type === 'characterData') {
              const node = m.target;
              if (node && node.nodeType === 3 && !i18nSkipTextNode(node)) {
                if (node.__i18nOut != null && node.nodeValue === node.__i18nOut) continue;
                delete node.__i18nSrc;
                delete node.__i18nOut;
                i18nTranslateText(node);
              }
            } else if (m.type === 'attributes') {
              const el = m.target;
              if (el && el.nodeType === 1 && !i18nSkipAttrEl(el)) {
                if (el.__i18nAttrOut && el.__i18nAttrOut[m.attributeName] === el.getAttribute(m.attributeName)) continue;
                if (el.__i18nAttr) delete el.__i18nAttr[m.attributeName];
                if (el.__i18nAttrOut) delete el.__i18nAttrOut[m.attributeName];
                i18nTranslateAttrs(el);
              }
            } else if (m.type === 'childList') {
              if (m.target && m.target.nodeType === 1 && m.target.hasAttribute('data-i18n')) {
                if (m.target.__i18nWholeOut != null && m.target.textContent === m.target.__i18nWholeOut) continue;
                delete m.target.__i18nWhole;
                delete m.target.__i18nWholeHtml;
                delete m.target.__i18nWholeOut;
                i18nTranslateWhole(m.target);
                continue;
              }
              for (const n of m.addedNodes) {
                if (n.nodeType === 1 && n.closest && n.closest(I18N_SKIP_ATTRS)) continue;
                if (n.nodeType === 3 && i18nSkipTextNode(n)) continue;
                i18nWalk(n);
              }
            }
          }
        });
      });
      i18nObserver.observe(document.body, {
        childList: true,
        subtree: true,
        characterData: true,
        attributes: true,
        attributeFilter: I18N_ATTRS,
      });
    }

    async function applyI18n(code) {
      const want = String(code || 'zh');
      if (want === 'zh') {
        // 中文是原文：还原之前翻过的节点即可
        i18nPack = null;
        i18nRestore();
        document.documentElement.lang = 'zh-CN';
        return;
      }
      if (i18nPack && i18nPack.code === want) {
        i18nWalk(document.body);
        return;
      }
      try {
        const resp = await fetch('/api/i18n/' + encodeURIComponent(want), { cache: 'no-store' });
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

    window.VeyraI18n = { t };

    return {
      I18N,
      t,
      setPacks: (packs) => { i18nPacks = packs; },
      applyI18n,
      i18nOptionsHtml,
    };
  };
})();
