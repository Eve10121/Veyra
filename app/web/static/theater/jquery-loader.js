// 剧场模式本地 jQuery（官方 3.7.1 压缩版）按需加载器。
//
// 为什么要它：酒馆（SillyTavern）生态的第三方扩展和角色卡前端脚本普遍直接用 `$` / `jQuery`，
// 但伙伴模式一行 jQuery 都不该拉。所以这里做成「进剧场才挂、且只挂一次」的懒加载器：
//   - 文件走本地静态目录（vendor/jquery-3.7.1.min.js），不走外网 CDN；
//   - mobile/build-apk.ps1 会把整个 theater/ 目录同步进 mobile/www/theater/，
//     手机离线端（https://localhost/theater/ 或 file://）用同一个相对路径也能取到；
//   - 伙伴模式页面永远不会调用 ensure()，网络面板零 jQuery 请求。
//
// 两个实现细节（都是实测逼出来的，改之前先看注释）：
//   1. 取到源码后**内联执行**，不靠 <script src>：沙盒 iframe 里同源 <script src> 会被浏览器
//      静默拦掉（见 ensure() 注释），只有内联脚本一定能跑。
//   2. 记住源码文本 cacheText()：状态栏 / tavern_helper 脚本的沙盒 iframe（opaque origin）
//      连本地 http 都取不到，只能把源码内联进 srcdoc。
//
// 本文件由 <script src> 引入，所以用 document.currentScript 记住自己的目录：
// PC 端是 /static/theater/，离线端是 ./theater/。
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.jquery = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  const VERSION = '3.7.1';
  const RELATIVE_SRC = 'vendor/jquery-3.7.1.min.js';
  const LOADER_STEM = 'jquery-loader.js';

  function detectBaseHref() {
    if (typeof document === 'undefined') return '';
    const srcOf = (el) => (el && el.src ? String(el.src) : '');
    let src = srcOf(document.currentScript);
    if (!src) {
      const tags = document.getElementsByTagName('script');
      for (let i = tags.length - 1; i >= 0; i -= 1) {
        const candidate = srcOf(tags[i]);
        if (candidate.indexOf(LOADER_STEM) >= 0) {
          src = candidate;
          break;
        }
      }
    }
    if (!src) return '';
    const clean = src.replace(/[?#].*$/, '');
    const cut = clean.lastIndexOf('/');
    return cut >= 0 ? clean.slice(0, cut + 1) : '';
  }

  const baseHref = detectBaseHref();
  // 没有 document 或拿不到自身地址时回落到 PC 端的静态路径（离线页一定会命中 currentScript）
  const src = baseHref ? baseHref + RELATIVE_SRC : `/static/theater/${RELATIVE_SRC}`;

  let pending = null;
  let sourcePromise = null;
  let sourceText = '';
  let sourceFailedAt = 0;
  let injectedEl = null;

  function isReady() {
    const jq = root && root.jQuery;
    return Boolean(jq && jq.fn && typeof jq.fn.jquery === 'string' && jq.fn.jquery === VERSION);
  }

  function findInjectedTag() {
    if (typeof document === 'undefined') return null;
    return document.querySelector(`script[data-veyra-jquery="${VERSION}"]`);
  }

  // 与 st-compat-shim.js 里的零依赖垫片对齐：Veyra 顶栏的 #extensionsMenu 是常驻内联槽位，
  // 酒馆插件习惯用 $('...').hide() 关掉酒馆的弹窗菜单（柏宝书就有一段），在 Veyra 里不能真藏掉。
  // 真 jQuery 挂上来后，把这条特例补回去，免得换了实现就丢行为。
  function guardExtensionsMenu(jq) {
    if (!jq || !jq.fn || jq.fn.__veyraExtensionsMenuGuard) return;
    const originalHide = jq.fn.hide;
    if (typeof originalHide !== 'function') return;
    const isMenu = (el) => Boolean(el && el.id === 'extensionsMenu');
    jq.fn.hide = function patchedHide(...args) {
      const rest = this.filter(function () { return !isMenu(this); });
      if (rest.length) originalHide.apply(rest, args);
      return this;
    };
    jq.fn.__veyraExtensionsMenuGuard = true;
  }

  function looksLikeJQuery(text) {
    const s = String(text || '');
    if (s.length < 10000) return false;
    // 官方压缩版开头是 `/*! jQuery v3.7.1 ... */`，版本号另存为 `var t="3.7.1"`
    return s.indexOf('jQuery v3.7.1') >= 0 || (s.indexOf('jQuery') >= 0 && s.indexOf('3.7.1') >= 0);
  }

  /** 取一次源码文本（只取一次），失败后清掉缓存允许重试。 */
  function loadSource(href) {
    if (sourceText) return Promise.resolve(sourceText);
    if (sourcePromise) return sourcePromise;
    if (typeof fetch !== 'function') return Promise.reject(new Error('环境不支持 fetch'));
    const url = href || src;
    sourcePromise = fetch(url, { cache: 'force-cache', credentials: 'same-origin' })
      .then((resp) => {
        if (!resp || !resp.ok) throw new Error(`HTTP ${resp && resp.status}`);
        return resp.text();
      })
      .then((text) => {
        if (!looksLikeJQuery(text)) throw new Error('取到的不是 3.7.1 的源码');
        sourceText = text;
        return text;
      })
      .catch((err) => {
        sourcePromise = null;
        sourceFailedAt = Date.now(); // 取不到就安静一阵，别在进剧场时连拉四次
        throw err;
      });
    return sourcePromise;
  }

  // 内联执行：append 即同步执行，省一次请求，也绕开沙盒 iframe 里被拦的同源 <script src>。
  function injectInline(text, href) {
    const el = document.createElement('script');
    el.setAttribute('data-veyra-jquery', VERSION);
    el.textContent = text;
    injectedEl = el;
    document.head.appendChild(el);
    if (!isReady()) throw new Error(`本地 jQuery 已内联但没挂到 window：${href}`);
  }

  // 兜底：内联取不到源码时（例如直接 file:// 打开、fetch 被禁）退回 <script src>。
  function injectByTag(href) {
    return new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = href;
      el.async = false;
      el.setAttribute('data-veyra-jquery', VERSION);
      injectedEl = el;
      el.onload = () => {
        if (!isReady()) {
          const got = root && root.jQuery && root.jQuery.fn ? root.jQuery.fn.jquery : '未挂到 window';
          reject(new Error(`本地 jQuery 已加载但版本不对：${got}`));
          return;
        }
        resolve(root.jQuery);
      };
      el.onerror = () => {
        try { el.remove(); } catch (_) { /* 忽略 */ }
        reject(new Error(`本地 jQuery 加载失败：${href}（手机端请重新打包 APK）`));
      };
      document.head.appendChild(el);
    });
  }

  /**
   * 确保 window.$ / window.jQuery 是本地 3.7.1；重复调用只拉一次。
   * 失败时 reject，调用方自行决定是否降级（剧场本身不依赖 jQuery，不该被它拖垮）。
   */
  function ensure(options) {
    const opts = options || {};
    if (isReady()) {
      if (!sourceText && !sourcePromise && Date.now() - sourceFailedAt > 3000) {
        loadSource(opts.src).catch(() => {});
      }
      return Promise.resolve(root.jQuery);
    }
    if (pending) return pending;
    if (typeof document === 'undefined') return Promise.resolve(null);

    const href = opts.src ? String(opts.src) : src;
    pending = (async () => {
      try {
        const text = await loadSource(href);
        injectInline(text, href);
      } catch (err) {
        // fetch 拿不到（file:// 直开等）就退回脚本标签；PC 与 Capacitor（https://localhost）都能跑
        await injectByTag(href);
      }
      guardExtensionsMenu(root.jQuery);
      return root.jQuery;
    })().catch((err) => {
      pending = null; // 失败后允许重试
      throw err;
    });
    return pending;
  }

  /** 已经插入的 <script data-veyra-jquery>（内联或外链），供调用方判断状态。 */
  function injectedTag() {
    return injectedEl || findInjectedTag();
  }

  /** 沙盒 iframe 用：拿到缓存的源码文本（没取过返回空串，不会触发请求）。 */
  function sourceTextNow() {
    return sourceText;
  }

  return {
    version: VERSION,
    relativeSrc: RELATIVE_SRC,
    src,
    ensure,
    isReady,
    injectedTag,
    sourceText: sourceTextNow,
    loadSource,
  };
});
