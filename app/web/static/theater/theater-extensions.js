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
  function buildOfflineExtensionPlan(records) {
    const list = Array.isArray(records) ? records : [];
    return list
      .filter((record) => record && record.id && record.enabled !== false
        && (!record.meta || record.meta.enabled !== false))
      .map((record) => {
        const meta = (record.meta && typeof record.meta === 'object') ? record.meta : {};
        const files = (record.files && typeof record.files === 'object') ? record.files : {};
        const jsPath = stripVer(meta.js);
        const cssPath = stripVer(meta.css);
        return {
          id: String(record.id),
          meta,
          files,
          jsPath,
          cssPath,
          code: jsPath ? files[jsPath] : undefined,
          css: cssPath ? files[cssPath] : undefined,
          loadingOrder: Number(meta.loading_order) || 100,
        };
      })
      .filter((item) => typeof item.code === 'string' && item.code.length > 0)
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

  function createExtensionLoader() {
    let booted = false;
    let booting = null;
    let installed = [];
    let offlineModeActive = false;
    const loadedIds = new Set();
    const loadErrors = new Map();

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
        loadErrors.set(ext.id, msg);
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
      const offline = T.offline;
      const storage = offlineStorage();
      if (!offline || typeof offline.completeWithNative !== 'function' || !storage) return null;
      const sampling = {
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
      } catch (_) {
        return null;
      }
    }

    async function loadOfflineExtension(item) {
      if (!item || loadedIds.has(item.id)) return;
      loadErrors.delete(item.id);
      try {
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
        loadedIds.add(item.id);
      } catch (err) {
        const msg = err && err.message ? err.message : String(err);
        loadErrors.set(item.id, msg);
        if (typeof console !== 'undefined' && console.error) {
          console.error(`[TheaterExt] 离线加载扩展 ${item.id} 失败:`, err);
        }
      }
    }

    async function bootOffline() {
      if (booted) return installed;
      if (booting) return booting;
      offlineModeActive = true;

      booting = (async () => {
        try {
          await ensureJQuery();
          installOfflineFetchBridge();
          const records = await listCachedExtensionRecords();
          installed = records.map((record) => Object.assign({}, record.meta || {}, {
            id: record.id,
            enabled: record.enabled !== false,
          }));
          for (const item of buildOfflineExtensionPlan(records)) {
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
      unloadCachedExtension,
      isOfflineMode: () => offlineModeActive,
      getInstalled: () => installed.slice(),
      getLoadError: (id) => loadErrors.get(id) || '',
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
  };
  T.extensions = createExtensionLoader();
})(typeof globalThis !== 'undefined' ? globalThis : this);
