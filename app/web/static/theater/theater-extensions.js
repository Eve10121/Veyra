// 剧场模式 SillyTavern 扩展加载器（PC 走服务端托管；手机离线走 IndexedDB 缓存 + Blob URL）
(function (root) {
  'use strict';

  const T = (root.VeyraTheater = root.VeyraTheater || {});

  // ── 离线包工具（纯函数，便于单测）──────────────────────────────────────────

  /** 去掉 `?ver=1.3.5` / `#frag` / 前导斜杠，得到扩展内的相对路径。 */
  function stripVer(value) {
    return String(value || '').split('?')[0].split('#')[0].replace(/^\/+/, '');
  }

  function offlineMime(relPath) {
    const lower = String(relPath || '').toLowerCase();
    if (lower.endsWith('.css')) return 'text/css; charset=utf-8';
    if (lower.endsWith('.json')) return 'application/json; charset=utf-8';
    return 'text/javascript; charset=utf-8';
  }

  /**
   * 把 IndexedDB 里的扩展记录整理成「按 loading_order 排好的加载计划」。
   * 只保留启用的、并且真的带入口 js 代码的。
   */
  /**
   * 离线扩展的模块地址：手机端没有静态服务器，Blob URL 又没法做相对解析
   * （new URL('./index.css', blob:...) 直接抛 Invalid URL，柏宝书就是在这一步炸掉、连菜单按钮都来不及插），
   * 所以把扩展源码里的 import.meta.url 换成一个同源的虚拟地址：
   * 相对资源能正常解析，真正的文件读取由 installOfflineFetchBridge + 缓存 CSS 注入兜住。
   */
  function offlineExtensionBaseUrl(extId, jsPath, origin) {
    const base = String(origin || (typeof location !== 'undefined' && location.origin) || 'https://veyra.offline.local');
    return `${base.replace(/\/+$/, '')}/__veyra_ext__/${encodeURIComponent(extId)}/${String(jsPath || 'index.js').replace(/^\/+/, '')}`;
  }

  function rewriteImportMetaUrl(code, baseUrl) {
    return String(code || '').replace(/import\.meta\.url/g, JSON.stringify(String(baseUrl || '')));
  }

  function buildOfflineExtensionPlan(records, options) {
    const opts = options || {};
    const list = Array.isArray(records) ? records : [];
    return list
      .filter((record) => record && record.id && record.enabled !== false
        && (!record.meta || record.meta.enabled !== false))
      .map((record) => {
        const meta = (record.meta && typeof record.meta === 'object') ? record.meta : {};
        const files = (record.files && typeof record.files === 'object') ? record.files : {};
        const jsPath = stripVer(meta.js);
        const cssPath = stripVer(meta.css);
        const baseUrl = jsPath ? offlineExtensionBaseUrl(record.id, jsPath, opts.origin) : '';
        // 很多扩展的 manifest 不填 css（柏宝书就是），但 bundle 里带 dist/index.css：
        // 先按入口同目录找 index.css，再退到包里任意 .css
        let cssText = cssPath ? files[cssPath] : undefined;
        if (typeof cssText !== 'string' && jsPath) {
          const siblingCss = jsPath.replace(/[^/]+$/, 'index.css');
          if (typeof files[siblingCss] === 'string') cssText = files[siblingCss];
        }
        if (typeof cssText !== 'string') {
          const anyCss = Object.keys(files).find((rel) => /\.css$/i.test(rel) && typeof files[rel] === 'string');
          if (anyCss) cssText = files[anyCss];
        }
        return {
          id: String(record.id),
          meta,
          files,
          jsPath,
          cssPath,
          baseUrl,
          code: jsPath ? files[jsPath] : undefined,
          css: cssText,
          loadingOrder: Number(meta.loading_order) || 100,
        };
      })
      .filter((item) => typeof item.code === 'string' && item.code.length > 0)
      .map((item) => Object.assign({}, item, {
        code: rewriteImportMetaUrl(item.code, item.baseUrl),
      }))
      .sort((a, b) => a.loadingOrder - b.loadingOrder);
  }

  /** 用 Blob URL 承载扩展入口代码（手机端没有静态文件服务器，模块只能这么 import）。 */
  function createExtensionBlobUrl(code, impl) {
    const api = impl || {};
    const BlobCtor = api.Blob || (typeof Blob !== 'undefined' ? Blob : null);
    const URLApi = api.URL || (typeof URL !== 'undefined' ? URL : null);
    if (!BlobCtor || !URLApi || typeof URLApi.createObjectURL !== 'function') {
      throw new Error('当前环境不支持 Blob URL，无法离线加载扩展');
    }
    return URLApi.createObjectURL(new BlobCtor([String(code || '')], { type: 'application/javascript' }));
  }

  function offlineFileTable() {
    return root.__VEYRA_OFFLINE_EXT_FILES__ || {};
  }

  /**
   * 把扩展内部的 fetch 请求映射到缓存文件：
   *   1. /api/theater/extensions/<id>/files/<rel>（PC 端那套 URL）
   *   2. 相对路径（如 dist/index.css）按后缀匹配
   */
  function matchOfflineFile(urlText) {
    const table = offlineFileTable();
    let pathname = '';
    const raw = String(urlText || '');
    if (!raw) return null;
    try {
      pathname = new URL(raw, 'https://veyra.offline.local/').pathname;
    } catch (_) {
      pathname = raw.split('?')[0].split('#')[0];
    }
    const clean = pathname.replace(/^\/+/, '');
    if (!clean) return null;

    const apiMatch = /^api\/theater\/extensions\/([^/]+)\/files\/(.+)$/.exec(clean);
    if (apiMatch) {
      const extId = decodeURIComponent(apiMatch[1]);
      const rel = decodeURIComponent(apiMatch[2]);
      const files = table[extId];
      if (files && typeof files[rel] === 'string') return { text: files[rel], extId, rel };
      return null;
    }

    for (const extId of Object.keys(table)) {
      const files = table[extId] || {};
      for (const rel of Object.keys(files)) {
        if (clean === rel || clean.endsWith(`/${rel}`)) {
          return { text: files[rel], extId, rel };
        }
      }
    }
    return null;
  }

  async function apiJson(url, options) {
    const resp = await fetch(url, options || {});
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `请求失败（HTTP ${resp.status}）`);
    }
    return data;
  }

  // 记录扩展创建的 shadow root：扩展的 UI 与样式都住在里面，需要按 id 补一份 CSS。
  // 挂在 root 上而不是模块闭包里，重复注入脚本时两边看到的是同一份清单。
  function shadowRootRegistry() {
    if (!root.__veyraShadowRoots) root.__veyraShadowRoots = [];
    return root.__veyraShadowRoots;
  }

  function patchAttachShadow() {
    if (typeof root === 'undefined' || !root.Element || root.__veyraShadowPatched) return;
    const proto = root.Element.prototype;
    if (!proto || typeof proto.attachShadow !== 'function') return;
    root.__veyraShadowPatched = true;
    const orig = proto.attachShadow;
    proto.attachShadow = function patchedAttachShadow(init) {
      const shadow = orig.call(this, init);
      try {
        shadowRootRegistry().push(shadow);
      } catch (_) { /* 忽略 */ }
      return shadow;
    };
  }

  function injectCssIntoShadowRoots(item, fromIndex) {
    if (!item || !item.css || typeof document === 'undefined') return 0;
    const all = shadowRootRegistry();
    const fresh = all.slice(Math.max(0, Number(fromIndex) || 0));
    let applied = 0;
    for (const shadow of fresh) {
      try {
        if (!shadow || shadow.querySelector(`style[data-veyra-ext-css="${item.id}"]`)) continue;
        const style = document.createElement('style');
        style.setAttribute('data-veyra-ext-css', item.id);
        style.textContent = String(item.css);
        shadow.appendChild(style);
        applied += 1;
      } catch (_) { /* 单个 shadow root 失败不影响其它 */ }
    }
    return applied;
  }

  const SAFE_MODE_KEY = 'veyra_theater_ext_safe_mode';

  function readSafeModeFlag() {
    try {
      if (typeof localStorage !== 'undefined' && localStorage) {
        return localStorage.getItem(SAFE_MODE_KEY) === '1';
      }
    } catch (_) { /* 忽略存储异常 */ }
    return Boolean(root.__VEYRA_EXT_SAFE_MODE__);
  }

  function writeSafeModeFlag(enabled) {
    const flag = Boolean(enabled);
    root.__VEYRA_EXT_SAFE_MODE__ = flag;
    try {
      if (typeof localStorage !== 'undefined' && localStorage) {
        if (flag) localStorage.setItem(SAFE_MODE_KEY, '1');
        else localStorage.removeItem(SAFE_MODE_KEY);
      }
    } catch (_) { /* 忽略存储异常 */ }
    return flag;
  }

  function createExtensionLoader() {
    let booted = false;
    let booting = null;
    let installed = [];
    let offlineModeActive = false;
    let safeMode = readSafeModeFlag();
    const loadedIds = new Set();
    const loadErrors = new Map();

    function recordLoadError(id, message) {
      const key = String(id || '');
      if (!key) return;
      loadErrors.set(key, {
        message: String(message || ''),
        timestamp: Date.now(),
      });
    }

    function getLoadErrorInfo(id) {
      const entry = loadErrors.get(String(id || ''));
      if (!entry) return null;
      if (typeof entry === 'string') return { message: entry, timestamp: 0 };
      return { message: entry.message, timestamp: entry.timestamp || 0 };
    }

    function getLoadError(id) {
      const info = getLoadErrorInfo(id);
      return info ? info.message : '';
    }

    function getStatusSummary(extId, enabledOverride) {
      const key = String(extId || '');
      const rec = installed.find((x) => String(x.id) === key);
      const isEnabled = enabledOverride !== undefined ? Boolean(enabledOverride) : Boolean(rec && rec.enabled !== false);
      const errInfo = getLoadErrorInfo(key);
      if (safeMode) {
        return {
          id: key,
          status: 'safe-mode',
          label: '安全模式已跳过',
          error: '',
          timestamp: 0,
        };
      }
      if (!isEnabled) {
        return {
          id: key,
          status: 'disabled',
          label: '已停用',
          error: '',
          timestamp: 0,
        };
      }
      if (errInfo && errInfo.message) {
        return {
          id: key,
          status: 'error',
          label: '加载异常',
          error: errInfo.message,
          timestamp: errInfo.timestamp,
        };
      }
      if (loadedIds.has(key)) {
        return {
          id: key,
          status: 'ready',
          label: '已就绪',
          error: '',
          timestamp: 0,
        };
      }
      return {
        id: key,
        status: 'pending',
        label: '未加载',
        error: '',
        timestamp: 0,
      };
    }

    function setSafeMode(enabled) {
      safeMode = writeSafeModeFlag(enabled);
      return safeMode;
    }

    function isSafeMode() {
      return safeMode;
    }

    // —— 扩展前置条件：本地 jQuery 3.7.1 ——
    // 酒馆扩展普遍直接用 `$`；必须先挂好再 import 任何扩展模块。
    // st-compat-shim.js 是静态脚本，进剧场时早已挂载完成，所以这里的时序天然满足
    // 「st-compat-shim 之后、第三方扩展之前」。失败不抛给调用方：剧场本身不依赖 jQuery。
    async function ensureJQuery() {
      const loader = T.jquery;
      if (!loader || typeof loader.ensure !== 'function') return null;
      try {
        return await loader.ensure();
      } catch (err) {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn('[TheaterExt] 本地 jQuery 加载失败，扩展里可能拿不到 $：', err);
        }
        return null;
      }
    }

    async function fetchList() {
      const res = await apiJson('/api/theater/extensions');
      installed = Array.isArray(res.extensions) ? res.extensions : [];
      return installed;
    }

    async function loadSettingsFirst() {
      const res = await apiJson('/api/theater/extension-settings');
      if (T.stCompat && typeof T.stCompat.setLoadedExtensionSettings === 'function') {
        T.stCompat.setLoadedExtensionSettings(res.settings || {});
      }
    }

    function injectCss(ext) {
      if (!ext.css || typeof document === 'undefined') return;
      const linkId = `veyra-ext-css-${ext.id}`;
      if (document.getElementById(linkId)) return;
      const link = document.createElement('link');
      link.id = linkId;
      link.rel = 'stylesheet';
      link.href = `/api/theater/extensions/${encodeURIComponent(ext.id)}/files/${ext.css.replace(/^\/+/, '')}`;
      document.head.appendChild(link);
    }

    async function loadSingleExtension(ext) {
      if (safeMode) return;
      if (!ext || !ext.enabled || loadedIds.has(ext.id)) return;
      loadErrors.delete(ext.id);
      try {
        await ensureJQuery();
        injectCss(ext);
        const jsRel = String(ext.js || '').replace(/^\/+/, '');
        if (!jsRel) return;
        const modUrl = `/api/theater/extensions/${encodeURIComponent(ext.id)}/files/${jsRel}`;
        await import(modUrl);
        loadedIds.add(ext.id);
      } catch (err) {
        const msg = err && err.message ? err.message : String(err);
        recordLoadError(ext.id, msg);
        if (typeof console !== 'undefined' && console.error) {
          console.error(`[TheaterExt] 加载扩展 ${ext.id} 失败:`, err);
        }
      }
    }

    // ── 手机离线：从 IndexedDB 缓存加载 ─────────────────────────────────────

    function offlineStorage() {
      const store = T.store;
      if (!store || typeof store.getStorage !== 'function') return null;
      const impl = store.getStorage();
      return impl && typeof impl.listExtensions === 'function' ? impl : null;
    }

    async function listCachedExtensionRecords() {
      const storage = offlineStorage();
      if (!storage) return [];
      return storage.listExtensions();
    }

    function getNativeLlmPlugin() {
      const cap = typeof window !== 'undefined' ? window.Capacitor : null;
      const plugins = cap && cap.Plugins ? cap.Plugins : null;
      return (plugins && plugins.NativeLlm && typeof plugins.NativeLlm.request === 'function')
        ? plugins.NativeLlm
        : null;
    }

    function normalizeHeadersObj(rawHeaders) {
      const out = {};
      if (!rawHeaders) return out;
      if (typeof Headers !== 'undefined' && rawHeaders instanceof Headers) {
        rawHeaders.forEach((v, k) => { out[k] = v; });
        return out;
      }
      if (Array.isArray(rawHeaders)) {
        for (const pair of rawHeaders) {
          if (Array.isArray(pair) && pair.length >= 2) out[String(pair[0])] = String(pair[1]);
        }
        return out;
      }
      if (typeof rawHeaders === 'object') {
        for (const k of Object.keys(rawHeaders)) {
          if (rawHeaders[k] !== undefined && rawHeaders[k] !== null) out[k] = String(rawHeaders[k]);
        }
      }
      return out;
    }

    async function nativeHttpFetch(urlText, init) {
      const plugin = getNativeLlmPlugin();
      if (!plugin) return null;
      const method = String((init && init.method) || 'GET').toUpperCase();
      const headers = normalizeHeadersObj(init && init.headers);
      if (urlText.toLowerCase().includes('opencode.ai') && !headers['x-opencode-session']) {
        headers['x-opencode-session'] = 'veyra';
      }
      const bodyStr = init && init.body !== undefined && init.body !== null
        ? (typeof init.body === 'string' ? init.body : JSON.stringify(init.body))
        : '';
      const res = await plugin.request({ url: urlText, method, headers, body: bodyStr });
      const status = Number(res && res.status) || 200;
      const respBody = String((res && res.body) || '');
      return new Response(respBody, {
        status,
        headers: { 'Content-Type': respBody.trim().startsWith('{') || respBody.trim().startsWith('[') ? 'application/json' : 'text/plain; charset=utf-8' },
      });
    }

    function installOfflineFetchBridge() {
      if (typeof window === 'undefined' || window.__veyraOfflineFetchPatched) return;
      window.__veyraOfflineFetchPatched = true;
      const origFetch = typeof window.fetch === 'function' ? window.fetch.bind(window) : null;

      window.fetch = async function patchedFetch(input, init) {
        const urlText = typeof input === 'string' ? input : ((input && input.url) || '');
        if (urlText) {
          const served = matchOfflineFile(urlText);
          if (served) {
            return new Response(served.text, {
              status: 200,
              headers: { 'Content-Type': offlineMime(served.rel) },
            });
          }
          if (/(\/api\/backends\/chat-completions\/generate|\/api\/theater\/chat\/complete)(\?|$)/.test(urlText)) {
            const res = await offlineCompletionResponse(init);
            if (res) return res;
          }
          // 手机离线模式：扩展直连外部副 API（测试连接 / 拉模型 / 对话补全）走 NativeLlm 原生桥接绕过 WebView CORS
          const isExternalHttp = /^https?:\/\//i.test(urlText)
            && !/^https?:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/i.test(urlText);
          if (isExternalHttp && getNativeLlmPlugin()) {
            try {
              const nativeResp = await nativeHttpFetch(urlText, init);
              if (nativeResp) return nativeResp;
            } catch (_) { /* 退回原 fetch */ }
          }
        }
        if (origFetch) return origFetch(input, init);
        throw new Error('离线模式下没有可用的网络通道');
      };
    }

    async function offlineCompletionResponse(init) {
      let body = {};
      try {
        body = JSON.parse(String((init && init.body) || '{}'));
      } catch (_) {
        return null;
      }
      const messages = Array.isArray(body.messages) ? body.messages : [];
      if (!messages.length) return null;

      // 若扩展（如柏宝书副 API）自带 custom_url / reverse_proxy，优先走原生桥接直连该自定义渠道
      const customBase = String(body.custom_url || body.reverse_proxy || body.api_url || '').trim().replace(/\/+$/, '');
      const customKey = String(body.custom_api_key || body.api_key || body.proxy_password || '').trim();
      const customModel = String(body.model || body.custom_model_id || '').trim();
      if (customBase && getNativeLlmPlugin()) {
        const targetUrl = /\/chat\/completions$/i.test(customBase)
          ? customBase
          : `${customBase}/chat/completions`;
        const headers = { 'Content-Type': 'application/json' };
        if (customKey) headers.Authorization = `Bearer ${customKey}`;
        if (targetUrl.toLowerCase().includes('opencode.ai')) headers['x-opencode-session'] = 'veyra';
        const fwdBody = {
          model: customModel,
          messages,
          stream: false,
        };
        if (Number.isFinite(Number(body.temperature))) fwdBody.temperature = Number(body.temperature);
        if (Number.isFinite(Number(body.top_p))) fwdBody.top_p = Number(body.top_p);
        if (Number.isFinite(Number(body.max_tokens))) fwdBody.max_tokens = Number(body.max_tokens);
        try {
          const nativeResp = await nativeHttpFetch(targetUrl, {
            method: 'POST',
            headers,
            body: JSON.stringify(fwdBody),
          });
          if (nativeResp) return nativeResp;
        } catch (err) {
          console.warn('[theater-ext] 副 API 转发失败', err && err.message ? err.message : 'request failed');
          return new Response(JSON.stringify({ error: '副 API 请求失败，请检查地址、密钥与网络连通性' }), {
            status: 502,
            headers: { 'Content-Type': 'application/json' },
          });
        }
      }

      const offline = T.offline;
      const storage = offlineStorage();
      if (!offline || typeof offline.completeWithNative !== 'function' || !storage) return null;
      const sampling = {
        model: customModel || undefined,
        max_tokens: body.max_tokens,
        temperature: body.temperature,
        top_p: body.top_p,
      };
      try {
        const text = await offline.completeWithNative(storage, messages, sampling);
        // 同时满足 OpenAI 形状（扩展副 API）与 {ok,text}（generateRaw）
        return new Response(JSON.stringify({
          ok: true,
          text,
          choices: [{ message: { role: 'assistant', content: text }, text, finish_reason: 'stop' }],
        }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      } catch (err) {
        console.warn('[theater-ext] 离线模型补全失败', err && err.message ? err.message : 'completion failed');
        return new Response(JSON.stringify({ error: '离线模型补全失败，请检查剧场 API 配置与网络连通性' }), {
          status: 502,
          headers: { 'Content-Type': 'application/json' },
        });
      }
    }

    async function loadOfflineExtension(item) {
      if (safeMode) return;
      if (!item || loadedIds.has(item.id)) return;
      loadErrors.delete(item.id);
      try {
        patchAttachShadow();
        const shadowCursor = shadowRootRegistry().length;
        if (item.css && typeof document !== 'undefined') {
          const styleId = `veyra-ext-css-${item.id}`;
          if (!document.getElementById(styleId)) {
            const style = document.createElement('style');
            style.id = styleId;
            style.setAttribute('data-theater-ext-id', item.id);
            style.textContent = String(item.css);
            document.head.appendChild(style);
          }
        }
        // 扩展内部 fetch 自己的 dist/index.css 之类，靠这张表命中
        const table = (root.__VEYRA_OFFLINE_EXT_FILES__ = root.__VEYRA_OFFLINE_EXT_FILES__ || {});
        table[item.id] = item.files;

        const blobUrl = createExtensionBlobUrl(item.code);
        await import(blobUrl);
        // 扩展常把 UI 放进自己的 shadow root（柏宝书就是），外面的 <style> 进不去，
        // 而它自己那条 <link> 在离线虚拟地址上取不到文件，这里补一份进去
        injectCssIntoShadowRoots(item, shadowCursor);
        setTimeout(() => injectCssIntoShadowRoots(item, shadowCursor), 120);
        setTimeout(() => injectCssIntoShadowRoots(item, shadowCursor), 600);
        loadedIds.add(item.id);
      } catch (err) {
        const msg = err && err.message ? err.message : String(err);
        recordLoadError(item.id, msg);
        if (typeof console !== 'undefined' && console.error) {
          console.error(`[TheaterExt] 离线加载扩展 ${item.id} 失败:`, err);
        }
      }
    }

    /** 重新加载一条已缓存的扩展（手机端没有刷新按钮时的自愈入口）。 */
    async function reloadExtension(id) {
      if (safeMode) return false;
      const key = String(id || '').trim();
      if (!key) return false;
      const records = await listCachedExtensionRecords();
      const record = records.find((item) => String(item.id) === key);
      if (!record) return false;
      loadedIds.delete(key);
      loadErrors.delete(key);
      const item = buildOfflineExtensionPlan([record])[0];
      if (!item) {
        const jsPath = stripVer((record.meta || {}).js);
        recordLoadError(key, jsPath ? `离线包缺少入口文件 ${jsPath}` : '扩展记录缺少入口 js');
        return false;
      }
      await loadOfflineExtension(item);
      return loadedIds.has(key);
    }

    async function bootOffline() {
      if (booted) return installed;
      if (booting) return booting;
      offlineModeActive = true;

      booting = (async () => {
        try {
          await ensureJQuery();
          installOfflineFetchBridge();
          // 手机离线模式：先从本机 IndexedDB / localStorage 恢复扩展设置并绑定保存回调，
          // 确保柏宝书副 API 渠道等配置在调用 saveSettingsDebounced() 后持久落盘、重启不丢。
          const store = offlineStorage();
          if (T.stCompat) {
            let loadedSettings = {};
            if (store && typeof store.getExtensionSettings === 'function') {
              try {
                loadedSettings = (await store.getExtensionSettings()) || {};
              } catch (_) { loadedSettings = {}; }
            }
            if (store && typeof store.saveExtensionSettings === 'function' && typeof T.stCompat.configureHost === 'function') {
              T.stCompat.configureHost({
                saveSettingsFn: (next) => store.saveExtensionSettings(next),
              });
            }
            if (typeof T.stCompat.setLoadedExtensionSettings === 'function') {
              T.stCompat.setLoadedExtensionSettings(loadedSettings);
            }
          }
          const records = await listCachedExtensionRecords();
          installed = records.map((record) => Object.assign({}, record.meta || {}, {
            id: record.id,
            enabled: record.enabled !== false,
          }));
          if (safeMode) {
            booted = true;
            return installed;
          }
          const plan = buildOfflineExtensionPlan(records);
          // 被计划跳过的记录要留下原因：否则手机上只会看到「有扩展但没按钮」
          const plannedIds = new Set(plan.map((item) => item.id));
          for (const record of records) {
            if (plannedIds.has(record.id)) continue;
            const jsPath = stripVer((record.meta || {}).js);
            recordLoadError(String(record.id), jsPath
              ? `离线包缺少入口文件 ${jsPath}，请重新同步或重装`
              : '扩展记录缺少入口 js，请重新同步或重装');
          }
          for (const item of plan) {
            await loadOfflineExtension(item);
          }
          booted = true;
          if (T.stCompat) {
            T.stCompat.emit(T.stCompat.EVENT_TYPES.APP_READY);
          }
        } catch (err) {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn('[TheaterExt] 离线扩展初始化失败:', err);
          }
        } finally {
          booting = null;
        }
        return installed;
      })();

      return booting;
    }

    async function bootOnce(options) {
      if (options && options.offlineMode) return bootOffline();
      if (booted) return installed;
      if (booting) return booting;

      booting = (async () => {
        try {
          await ensureJQuery();
          await loadSettingsFirst();
          await fetchList();
          if (safeMode) {
            booted = true;
            return installed;
          }
          const enabled = installed
            .filter((x) => x && x.enabled)
            .sort((a, b) => (Number(a.loading_order) || 100) - (Number(b.loading_order) || 100));

          for (const ext of enabled) {
            await loadSingleExtension(ext);
          }

          booted = true;
          if (T.stCompat) {
            T.stCompat.emit(T.stCompat.EVENT_TYPES.APP_READY);
          }
        } catch (err) {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn('[TheaterExt] 初始化扩展系统失败:', err);
          }
        } finally {
          booting = null;
        }
        return installed;
      })();

      return booting;
    }

    async function install(url, branch) {
      const res = await apiJson('/api/theater/extensions/install', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url, branch: branch || '' }),
      });
      await fetchList();
      if (res.extension && res.extension.enabled) {
        loadedIds.delete(res.extension.id);
        await loadSingleExtension(res.extension);
      }
      return res.extension;
    }

    async function toggle(extId, enabled) {
      const res = await apiJson(`/api/theater/extensions/${encodeURIComponent(extId)}/toggle`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      await fetchList();
      if (res.extension && res.extension.enabled && !loadedIds.has(extId)) {
        await loadSingleExtension(res.extension);
      }
      return res.extension;
    }

    async function update(extId) {
      const res = await apiJson(`/api/theater/extensions/${encodeURIComponent(extId)}/update`, {
        method: 'POST',
      });
      await fetchList();
      return res.extension;
    }

    async function uninstall(extId) {
      await apiJson(`/api/theater/extensions/${encodeURIComponent(extId)}`, {
        method: 'DELETE',
      });
      loadedIds.delete(extId);
      loadErrors.delete(extId);
      const cssEl = typeof document !== 'undefined' && document.getElementById(`veyra-ext-css-${extId}`);
      if (cssEl) cssEl.remove();
      await fetchList();
      return true;
    }

    function getEnabledInterceptors() {
      if (safeMode) return [];
      return installed
        .filter((x) => x && x.enabled && x.generate_interceptor)
        .sort((a, b) => (Number(a.loading_order) || 100) - (Number(b.loading_order) || 100))
        .map((x) => x.generate_interceptor);
    }

    /** 手机端直装 / 更新后立刻热加载某一个已缓存的扩展。 */
    async function loadCachedExtension(id) {
      const storage = offlineStorage();
      if (!storage || typeof storage.listExtensions !== 'function') return false;
      const key = String(id === undefined || id === null ? '' : id);
      if (!key) return false;
      const records = await storage.listExtensions({ includeDeleted: true });
      const record = records.find((item) => String(item.id) === key);
      if (!record) return false;
      const plan = buildOfflineExtensionPlan([record]);
      if (!plan.length) return false;
      loadedIds.delete(key);
      installed = installed
        .filter((item) => String(item.id) !== key)
        .concat([Object.assign({}, record.meta || {}, { id: key, enabled: true })]);
      for (const item of plan) {
        await loadOfflineExtension(item);
      }
      return loadedIds.has(key);
    }

    /** 同步离线扩展的启停状态到内存列表，避免禁用后拦截器仍执行。 */
    function setCachedExtensionEnabled(id, enabled) {
      const key = String(id === undefined || id === null ? '' : id);
      if (!key) return;
      const flag = Boolean(enabled);
      installed = installed.map((item) => (String(item.id) === key ? Object.assign({}, item, { enabled: flag }) : item));
    }

    /** 卸载时把已挂载的样式与文件表一起摘掉。 */
    function unloadCachedExtension(id) {
      const key = String(id === undefined || id === null ? '' : id);
      if (!key) return;
      loadedIds.delete(key);
      installed = installed.filter((item) => String(item.id) !== key);
      if (typeof document !== 'undefined') {
        const style = document.getElementById(`veyra-ext-css-${key}`);
        if (style && style.remove) style.remove();
      }
      const table = root.__VEYRA_OFFLINE_EXT_FILES__;
      if (table && table[key]) delete table[key];
    }

    return {
      bootOnce,
      bootOffline,
      ensureJQuery,
      fetchList,
      install,
      toggle,
      update,
      uninstall,
      listCached: listCachedExtensionRecords,
      loadCachedExtension,
      setCachedExtensionEnabled,
      unloadCachedExtension,
      reloadExtension,
      isOfflineMode: () => offlineModeActive,
      isSafeMode,
      setSafeMode,
      getInstalled: () => installed.slice(),
      getLoadError,
      getLoadErrorInfo,
      getStatusSummary,
      isLoaded: (id) => loadedIds.has(id),
      getEnabledInterceptors,
    };
  }

  T.extensionsOffline = {
    stripVer,
    offlineMime,
    buildOfflineExtensionPlan,
    createExtensionBlobUrl,
    matchOfflineFile,
    offlineExtensionBaseUrl,
    rewriteImportMetaUrl,
    injectCssIntoShadowRoots,
  };
  T.extensions = createExtensionLoader();
})(typeof globalThis !== 'undefined' ? globalThis : this);
