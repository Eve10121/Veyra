// 手机端离线剧场存储（IndexedDB + 加密凭据）与原生流式传输（NativeLlmPlugin）
// 与 PC 端 data/theater/ 同构 Schema，零外部依赖，方便 Phase 3 双向增量同步。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.offline = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DB_NAME = 'veyra_theater_v1';
  // v2：世界书（lorebooks）；v3：酒馆预设（presets）；v4：Git 扩展离线包（extensions）
  const DB_VERSION = 4;
  const PREF_API_KEY = 'veyra_theater_api_key';
  const PREF_MVU_API_KEY = 'veyra_theater_mvu_api_key';

  const DEFAULT_MVU_SETTINGS = {
    更新方式: '随AI输出',
    额外模型解析配置: {
      模型来源: '与插头相同',
      api地址: '',
      接口协议: 'auto',
      模型名称: '',
      启用自动请求: true,
      请求次数: 3,
    },
  };

  const DEFAULT_OFFLINE_CONFIG = {
    use_companion_api: false,
    base_url: 'https://api.deepseek.com/v1',
    model: '',
    provider: '',
    api_protocol: 'auto',
    temperature: 0.9,
    top_p: 0.95,
    max_tokens: 2048,
    user_name: '你',
    user_persona: '',
    system_override: '',
    prefer_character_prompt: true,
    prefer_character_jailbreak: true,
    regex_scripts: [],
    active_preset_id: '',
    pin_examples: false,
    personas: [],
    default_persona_id: '',
    tavern_scripts: [],
    tavern_scripts_enabled: true,
    preset_scripts_enabled: true,
    mvu_settings: DEFAULT_MVU_SETTINGS,
    world_info_use_global_budget: false,
    world_info_budget: 25,
    world_info_budget_cap: 0,
    world_info_min_activations: 0,
    world_info_min_activations_depth_max: 0,
    world_info_max_recursion_steps: 0,
    world_info_recursive: true,
    world_info_case_sensitive: false,
    world_info_match_whole_words: false,
    world_info_use_group_scoring: false,
    world_info_include_names: true,
    world_info_character_strategy: 1,
    world_info_overflow_alert: false,
  };

  function capPlugin(name) {
    return (typeof window !== 'undefined'
      && window.Capacitor
      && window.Capacitor.Plugins
      && window.Capacitor.Plugins[name]) || null;
  }

  /**
   * 离线剧场的 <body> 必须带 mode-theater：theater.css 里有
   * `body:not(.mode-theater) #top-settings-holder/#extensionsMenu { display:none!important }`，
   * 少了这个类，柏宝书等 ST 扩展挂到顶栏的按钮就会被整块藏掉。
   */
  function ensureTheaterModeClass(doc) {
    const target = doc === undefined ? (typeof document !== 'undefined' ? document : null) : doc;
    if (!target || !target.body || !target.body.classList) return false;
    try {
      target.body.classList.add('mode-theater');
      return true;
    } catch (_) {
      return false;
    }
  }

  /**
   * 软键盘弹起时给 <body> 打 keyboard-open（手机页面据此隐藏底部 Tab 栏）。
   * 判据：visualViewport 高度骤降到 78% 以下；配合输入框 focus/blur 兜底。
   */
  function installKeyboardInsetWatcher(doc, win) {
    const d = doc || (typeof document !== 'undefined' ? document : null);
    const w = win || (typeof window !== 'undefined' ? window : null);
    if (!d || !w || !d.body) return () => {};
    const vv = w.visualViewport || null;
    const body = d.body;
    const isComposer = (el) => Boolean(el && (el.id === 'send_textarea' || el.classList && el.classList.contains('th-input')));

    const isEditor = (el) => Boolean(el && el.classList && el.classList.contains('th-edit-area'));
    let editHeight = 0;
    let timer;
    const check = () => {
      // adjustResize 下 innerHeight 和 visualViewport 会一起缩小，需保留聚焦前的高度。
      const height = Number(w.innerHeight) || 0;
      const visible = (vv && vv.height) || height;
      const base = Math.max(height, editHeight);
      body.classList.toggle('keyboard-open', visible > 0 && visible < base * 0.78);
      const area = d.activeElement;
      if (!isEditor(area)) return;
      const log = area.closest('.th-log');
      const box = area.closest('.th-edit-box');
      if (!log || !box) return;
      // 只滚动消息区；空间不足时优先保证文本框而不是底部按钮可见。
      const bounds = log.getBoundingClientRect();
      const top = Math.max(bounds.top, (vv && vv.offsetTop) || 0);
      const bottom = Math.min(bounds.bottom, ((vv && vv.offsetTop) || 0) + visible);
      const rect = box.getBoundingClientRect();
      const target = rect.height <= bottom - top ? rect : area.getBoundingClientRect();
      if (target.top < top) log.scrollTop += target.top - top;
      else if (target.bottom > bottom) log.scrollTop += Math.min(target.bottom - bottom, target.top - top);
    };

    const onFocusIn = (ev) => {
      if (isEditor(ev.target)) editHeight = w.innerHeight;
      else if (!isComposer(ev.target)) return;
      clearTimeout(timer);
      timer = setTimeout(check, 220);
    };
    const onFocusOut = (ev) => {
      if (isEditor(ev.target)) editHeight = 0;
      else if (!isComposer(ev.target)) return;
      clearTimeout(timer);
      timer = setTimeout(check, 140);
    };
    const onResize = () => check();

    d.addEventListener('focusin', onFocusIn);
    d.addEventListener('focusout', onFocusOut);
    if (vv && typeof vv.addEventListener === 'function') {
      vv.addEventListener('resize', onResize);
      vv.addEventListener('scroll', onResize);
    }
    const onRotate = () => { editHeight = 0; check(); };
    w.addEventListener('orientationchange', onRotate);
    w.addEventListener('resize', onResize);

    return () => {
      clearTimeout(timer);
      d.removeEventListener('focusin', onFocusIn);
      d.removeEventListener('focusout', onFocusOut);
      if (vv && typeof vv.removeEventListener === 'function') {
        vv.removeEventListener('resize', onResize);
        vv.removeEventListener('scroll', onResize);
      }
      w.removeEventListener('orientationchange', onRotate);
      w.removeEventListener('resize', onResize);
      body.classList.remove('keyboard-open');
    };
  }

  ensureTheaterModeClass();
  if (typeof document !== 'undefined' && document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => ensureTheaterModeClass(), { once: true });
  }

  function makeId(prefix) {
    const rand = Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
    return `${prefix}_${rand.slice(0, 16)}`;
  }

  function maskSecret(val) {
    const s = String(val || '').trim();
    if (!s) return '';
    if (s.length <= 8) return '****';
    return `${s.slice(0, 4)}…${s.slice(-4)}`;
  }

  function completionsUrl(rawBase) {
    const base = String(rawBase || '').trim().replace(/\/+$/, '');
    if (!base) return '';
    if (base.endsWith('/chat/completions')) return base;
    return `${base}/chat/completions`;
  }

  // 密文与普通配置分开，配置同步、导出及设置面板都不接触凭据记录。
  const credentialKey = slot => 'credential:v1:' + slot;
  const legacyKey = slot => slot === 'mvu' ? PREF_MVU_API_KEY : PREF_API_KEY;
  const keyError = '无法读取离线密钥，请重试或在剧场设置中重新填写';

  async function sealCredential(slot, value) {
    const key = credentialKey(slot);
    // 保留清除标记，避免旧版存储暂时不可访问时，已清除的值下次又被迁回。
    if (!value) return { key, kind: 'cleared' };
    const plugin = capPlugin('TheaterSecrets');
    if (plugin) {
      const { iv, ciphertext } = await plugin.seal({ slot, value });
      if (!iv || !ciphertext) throw new Error('密钥加密失败');
      return { key, kind: 'android', iv, ciphertext };
    }
    if (typeof window !== 'undefined' && window.Capacitor?.getPlatform?.() === 'android') {
      throw new Error('当前安装包缺少密钥保护组件，请更新应用');
    }
    if (!globalThis.crypto?.subtle) throw new Error('当前环境不支持加密保存密钥');
    // 独立浏览器使用 IndexedDB 的 CryptoKey 结构化克隆，不导出密钥材料。
    const wrappingKey = await crypto.subtle.generateKey({ name:'AES-GCM', length:256 }, false, ['encrypt','decrypt']);
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ciphertext = await crypto.subtle.encrypt(
      { name:'AES-GCM', iv, additionalData:new TextEncoder().encode(key) },
      wrappingKey, new TextEncoder().encode(value));
    return { key, kind:'web', wrappingKey, iv, ciphertext };
  }

  async function openCredential(slot, record) {
    if (record.kind === 'cleared') return '';
    const { iv, ciphertext } = record;
    if (record.kind === 'android') {
      const result = await capPlugin('TheaterSecrets').open({ slot, iv, ciphertext });
      if (!result?.value) throw new Error(keyError);
      return result.value;
    }
    if (record.kind !== 'web') throw new Error(keyError);
    const plain = await crypto.subtle.decrypt(
      { name:'AES-GCM', iv, additionalData:new TextEncoder().encode(credentialKey(slot)) },
      record.wrappingKey, ciphertext);
    return new TextDecoder().decode(plain);
  }

  // 等待事务真正提交。只在迁移时使用 add，避免并发读取覆盖刚保存的密钥。
  async function writeMeta(records, migrating = false) {
    const db = await openDb();
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction('meta','readwrite');
        tx.oncomplete = () => resolve();
        tx.onabort = () => reject(tx.error || new Error('保存离线设置失败'));
        const store = tx.objectStore('meta');
        try {
          for (const record of records) {
            if (migrating) store.add(record);
            else store.put(record);
          }
        } catch (err) {
          tx.abort();
          reject(err);
        }
      });
    } finally { db.close(); }
  }

  const cleanupState = new Map();
  function credentialWarning(slot, value) {
    if (value === null) return keyError;
    return cleanupState.get(slot) === false ? '旧版明文未能清理，下次读取时会重试' : '';
  }
  async function removeLegacy(slot) {
    if (cleanupState.get(slot)) return;
    const key = legacyKey(slot);
    let cleaned = true;
    try { localStorage.removeItem(key); } catch (_) { cleaned = false; }
    try {
      const pref = capPlugin('Preferences');
      if (pref) await pref.remove({ key });
    } catch (_) { cleaned = false; }
    cleanupState.set(slot, cleaned);
  }

  async function readCredential(slot) {
    try {
      const key = credentialKey(slot);
      let record = await idbGet('meta', key);
      if (!record) {
        const pref = capPlugin('Preferences');
        const legacy = legacyKey(slot);
        const previous = pref ? (await pref.get({key:legacy})).value : null;
        const value = String(previous ?? localStorage.getItem(legacy) ?? '').trim();
        if (previous == null && !value) return '';
        const encrypted = await sealCredential(slot, value);
        let migrated = true;
        try { await writeMeta([encrypted], true); }
        catch (err) {
          if (err.name !== 'ConstraintError') throw err;
          migrated = false;
        }
        record = await idbGet('meta', key);
        const verified = await openCredential(slot, record);
        if (migrated && verified !== value) throw new Error(keyError);
        await removeLegacy(slot);
        return verified;
      }
      const value = await openCredential(slot, record);
      await removeLegacy(slot);
      return value;
    } catch (_) {
      throw new Error(keyError);
    }
  }

  const secretStore = {
    getKey: () => readCredential('main'),
    getMvuKey: () => readCredential('mvu'),
  };

  // ── IndexedDB 封装 ────────────────────────────────────────────────────────
  function openDb() {
    return new Promise((resolve, reject) => {
      if (typeof indexedDB === 'undefined') {
        reject(new Error('当前浏览器不支持 IndexedDB'));
        return;
      }
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('cards')) {
          db.createObjectStore('cards', { keyPath: 'id' });
        }
        if (!db.objectStoreNames.contains('sessions')) {
          db.createObjectStore('sessions', { keyPath: 'id' });
        }
        if (!db.objectStoreNames.contains('meta')) {
          db.createObjectStore('meta', { keyPath: 'key' });
        }
        if (!db.objectStoreNames.contains('lorebooks')) {
          db.createObjectStore('lorebooks', { keyPath: 'id' });
        }
        if (!db.objectStoreNames.contains('presets')) {
          db.createObjectStore('presets', { keyPath: 'id' });
        }
        if (!db.objectStoreNames.contains('extensions')) {
          db.createObjectStore('extensions', { keyPath: 'id' });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('打开本地数据库失败'));
    });
  }

  async function idbGetAll(storeName) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readonly');
      const req = tx.objectStore(storeName).getAll();
      req.onsuccess = () => resolve(Array.isArray(req.result) ? req.result : []);
      req.onerror = () => reject(req.error || new Error('读取失败'));
    });
  }

  async function idbGet(storeName, key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readonly');
      const req = tx.objectStore(storeName).get(key);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => reject(req.error || new Error('读取失败'));
    });
  }

  async function idbPut(storeName, value) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readwrite');
      const req = tx.objectStore(storeName).put(value);
      req.onsuccess = () => resolve(value);
      req.onerror = () => reject(req.error || new Error('保存失败'));
    });
  }

  function createIndexedDbStorage() {
    return {
      kind: 'indexeddb',

      async listCards(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('cards');
        return all
          .filter((c) => c && c.id && (includeDeleted || !c.deleted))
          .sort((a, b) => (Number(b.updated_at) || 0) - (Number(a.updated_at) || 0));
      },

      async saveCard(payload) {
        if (!payload || typeof payload !== 'object' || !payload.data || typeof payload.data !== 'object') {
          throw new Error('角色卡缺少 data 字段');
        }
        const name = String(payload.data.name || '').trim();
        if (!name) throw new Error('角色名不能为空');
        const id = String(payload.id || makeId('card')).trim();
        const existing = (await idbGet('cards', id)) || {};
        const now = Date.now();
        const spec = payload.spec === 'chara_card_v3' ? 'chara_card_v3' : 'chara_card_v2';
        const record = {
          id,
          spec,
          spec_version: String(payload.spec_version || existing.spec_version || (spec === 'chara_card_v3' ? '3.0' : '2.0')),
          data: Object.assign({}, payload.data, { name }),
          avatar_data_url: 'avatar_data_url' in payload
            ? String(payload.avatar_data_url || '')
            : String(existing.avatar_data_url || ''),
          created_at: Number(existing.created_at || payload.created_at || now),
          updated_at: now,
          deleted: false,
        };
        await idbPut('cards', record);
        return record;
      },

      async deleteCard(id) {
        const existing = await idbGet('cards', id);
        if (!existing) return false;
        existing.deleted = true;
        existing.updated_at = Date.now();
        await idbPut('cards', existing);
        return true;
      },

      async listSessions(cardId, opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('sessions');
        return all
          .filter((s) => s && s.id && (includeDeleted || !s.deleted) && (!cardId || s.card_id === cardId))
          .sort((a, b) => (Number(b.updated_at) || 0) - (Number(a.updated_at) || 0))
          .map((s) => {
            const msgs = Array.isArray(s.messages) ? s.messages : [];
            const last = msgs.length ? msgs[msgs.length - 1] : null;
            let preview = '';
            if (last) {
              if (Array.isArray(last.swipes) && last.swipes.length) {
                const idx = Math.max(0, Math.min(last.swipes.length - 1, Number(last.swipe_id) || 0));
                preview = String(last.swipes[idx] || '');
              } else {
                preview = String(last.content || '');
              }
            }
            return {
              id: s.id,
              card_id: s.card_id || '',
              title: s.title || '未命名剧场',
              message_count: msgs.length,
              preview: preview.replace(/\s+/g, ' ').trim().slice(0, 80),
              created_at: Number(s.created_at) || 0,
              updated_at: Number(s.updated_at) || 0,
              deleted: Boolean(s.deleted),
            };
          });
      },

      async getSession(id) {
        const s = await idbGet('sessions', id);
        if (!s || s.deleted) throw new Error('会话不存在');
        return s;
      },

      async saveSession(payload) {
        if (!payload || typeof payload !== 'object') throw new Error('会话数据无效');
        const id = String(payload.id || makeId('sess')).trim();
        const existing = (await idbGet('sessions', id)) || {};
        const now = Date.now();
        const record = {
          id,
          card_id: String(payload.card_id || existing.card_id || ''),
          title: String(payload.title || existing.title || '新剧场').trim().slice(0, 120),
          messages: Array.isArray(payload.messages) ? payload.messages : (existing.messages || []),
          bg_data_url: 'bg_data_url' in payload
            ? String(payload.bg_data_url || '')
            : String(existing.bg_data_url || ''),
          chat_metadata: (payload.chat_metadata && typeof payload.chat_metadata === 'object')
            ? Object.assign({}, payload.chat_metadata)
            : (existing.chat_metadata && typeof existing.chat_metadata === 'object' ? Object.assign({}, existing.chat_metadata) : {}),
          // 当前会话显式选的玩家马甲（空 = 自动匹配）
          persona_id: 'persona_id' in payload
            ? String(payload.persona_id || '').trim().slice(0, 80)
            : String(existing.persona_id || ''),
          created_at: Number(existing.created_at || payload.created_at || now),
          updated_at: now,
          deleted: false,
        };
        await idbPut('sessions', record);
        return record;
      },

      async deleteSession(id) {
        const existing = await idbGet('sessions', id);
        if (!existing) return false;
        existing.deleted = true;
        existing.updated_at = Date.now();
        await idbPut('sessions', existing);
        return true;
      },

      async listRawSessions(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('sessions');
        return all.filter((s) => s && s.id && (includeDeleted || !s.deleted));
      },

      // ── 世界书（Lorebook / World Info）──
      async listLorebooks(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('lorebooks');
        return all
          .filter((b) => b && b.id && (includeDeleted || !b.deleted))
          .sort((a, b) => (Number(b.updated_at) || 0) - (Number(a.updated_at) || 0));
      },

      async saveLorebook(payload) {
        if (!payload || typeof payload !== 'object') throw new Error('世界书数据无效');
        const engine = (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.lorebook) || null;
        const incoming = engine && typeof engine.coerceImportedBook === 'function'
          ? engine.coerceImportedBook(payload)
          : Object.assign({}, payload);
        const id = String(incoming.id || payload.id || makeId('lb')).trim();
        const existing = (await idbGet('lorebooks', id)) || {};
        const now = Date.now();
        const entryList = Array.isArray(incoming.entries)
          ? incoming.entries
            .filter((e) => e && typeof e === 'object')
            .map((e, i) => Object.assign({}, e, { uid: e.uid === undefined ? i : e.uid }))
          : (Array.isArray(existing.entries) ? existing.entries : []);
        const record = {
          id,
          name: String(incoming.name || existing.name || '未命名世界书').trim().slice(0, 120) || '未命名世界书',
          scope: (incoming.scope || existing.scope) === 'character' ? 'character' : 'global',
          character_ids: Array.isArray(incoming.character_ids)
            ? incoming.character_ids.map(String)
            : (Array.isArray(existing.character_ids) ? existing.character_ids : []),
          source_card_id: String(
            incoming.source_card_id || existing.source_card_id || ''
          ).trim().slice(0, 80),
          enabled: 'enabled' in incoming ? Boolean(incoming.enabled) : (existing.enabled !== false),
          scan_depth: Number.isFinite(Number(incoming.scan_depth))
            ? Math.max(0, Math.min(64, Number(incoming.scan_depth)))
            : (Number(existing.scan_depth) >= 0 ? Number(existing.scan_depth) : 4),
          // 0 = 不限制（酒馆约定），别用 `|| 2048` 把 0 吞掉
          token_budget: Number.isFinite(Number(incoming.token_budget))
            ? Math.max(0, Math.min(1000000, Number(incoming.token_budget)))
            : (Number.isFinite(Number(existing.token_budget)) ? Number(existing.token_budget) : 2048),
          recursive_scanning: 'recursive_scanning' in incoming
            ? Boolean(incoming.recursive_scanning)
            : (existing.recursive_scanning !== false),
          entries: entryList,
          raw: (incoming.raw && typeof incoming.raw === 'object') ? incoming.raw : (existing.raw || {}),
          created_at: Number(existing.created_at || incoming.created_at || now),
          updated_at: now,
          deleted: false,
        };
        await idbPut('lorebooks', record);
        return record;
      },

      async deleteLorebook(id) {
        const existing = await idbGet('lorebooks', id);
        if (!existing) return false;
        existing.deleted = true;
        existing.updated_at = Date.now();
        await idbPut('lorebooks', existing);
        return true;
      },

      async putRawLorebook(record) {
        if (!record || !record.id) return false;
        const existing = await idbGet('lorebooks', record.id);
        const inTs = Number(record.updated_at) || 0;
        if (existing && (Number(existing.updated_at) || 0) > inTs) return false;
        await idbPut('lorebooks', record);
        return true;
      },

      // ── 酒馆预设（Chat Completion Preset）──
      async listPresets(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('presets');
        return all
          .filter((p) => p && p.id && (includeDeleted || !p.deleted))
          .sort((a, b) => (Number(b.updated_at) || 0) - (Number(a.updated_at) || 0));
      },

      async savePreset(payload) {
        if (!payload || typeof payload !== 'object') throw new Error('预设数据无效');
        const engine = (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.preset) || null;
        const incoming = engine && typeof engine.coercePreset === 'function'
          ? engine.coercePreset(payload)
          : Object.assign({}, payload);
        const id = String(incoming.id || payload.id || makeId('ps')).trim();
        const existing = (await idbGet('presets', id)) || {};
        const now = Date.now();
        const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : null);
        const optNum = (v) => (v !== undefined && v !== null && String(v).trim() !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
        const normStops = (v) => {
          if (Array.isArray(v)) {
            const arr = v.map((s) => String(s == null ? '' : s).trim()).filter(Boolean);
            return arr.length ? arr.slice(0, 16) : null;
          }
          if (typeof v === 'string' && v.trim()) {
            const arr = v.split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean);
            return arr.length ? arr.slice(0, 16) : null;
          }
          return null;
        };
        const record = {
          id,
          name: String(incoming.name || existing.name || '导入预设').trim().slice(0, 120) || '导入预设',
          temperature: num(incoming.temperature),
          top_p: num(incoming.top_p),
          top_k: optNum(incoming.top_k),
          min_p: optNum(incoming.min_p),
          repetition_penalty: optNum(incoming.repetition_penalty),
          frequency_penalty: optNum(incoming.frequency_penalty),
          presence_penalty: optNum(incoming.presence_penalty),
          seed: optNum(incoming.seed),
          stop_strings: normStops(incoming.stop_strings ?? incoming.stop),
          max_tokens: optNum(incoming.max_tokens),
          max_context: optNum(incoming.max_context),
          prompts: Array.isArray(incoming.prompts) ? incoming.prompts : (existing.prompts || []),
          prompt_order: Array.isArray(incoming.prompt_order) ? incoming.prompt_order : (existing.prompt_order || []),
          raw: (incoming.raw && typeof incoming.raw === 'object') ? incoming.raw : (existing.raw || {}),
          created_at: Number(existing.created_at || incoming.created_at || now),
          updated_at: now,
          deleted: false,
        };
        await idbPut('presets', record);
        return record;
      },

      async deletePreset(id) {
        const existing = await idbGet('presets', id);
        if (!existing) return false;
        existing.deleted = true;
        existing.updated_at = Date.now();
        await idbPut('presets', existing);
        return true;
      },

      async putRawPreset(record) {
        if (!record || !record.id) return false;
        const existing = await idbGet('presets', record.id);
        const inTs = Number(record.updated_at) || 0;
        if (existing && (Number(existing.updated_at) || 0) > inTs) return false;
        await idbPut('presets', record);
        return true;
      },

      // ── Git 扩展离线包（PC 安装 → 同步 → 手机本地加载）──
      async listExtensions(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const all = await idbGetAll('extensions');
        return all
          .filter((e) => e && e.id && (includeDeleted || !e.deleted))
          .sort((a, b) => (Number((a.meta || {}).loading_order) || 100) - (Number((b.meta || {}).loading_order) || 100));
      },

      async putExtension(record) {
        if (!record || !record.id) return false;
        const existing = await idbGet('extensions', record.id);
        const inTs = Number(record.updated_at) || 0;
        if (existing && (Number(existing.updated_at) || 0) > inTs) return false;
        await idbPut('extensions', record);
        return true;
      },

      async deleteExtension(id) {
        const db = await openDb();
        return new Promise((resolve, reject) => {
          const tx = db.transaction('extensions', 'readwrite');
          const req = tx.objectStore('extensions').delete(id);
          req.onsuccess = () => resolve(true);
          req.onerror = () => reject(req.error || new Error('删除扩展缓存失败'));
        });
      },

      async setExtensionEnabled(id, enabled) {
        const existing = await idbGet('extensions', id);
        if (!existing) return false;
        existing.enabled = Boolean(enabled);
        existing.meta = Object.assign({}, existing.meta || {}, { enabled: Boolean(enabled) });
        await idbPut('extensions', existing);
        return true;
      },

      async putRawCard(record) {
        if (!record || !record.id) return false;
        const existing = await idbGet('cards', record.id);
        const inTs = Number(record.updated_at) || 0;
        if (existing && (Number(existing.updated_at) || 0) > inTs) return false;
        await idbPut('cards', record);
        return true;
      },

      async putRawSession(record) {
        if (!record || !record.id) return false;
        const existing = await idbGet('sessions', record.id);
        const inTs = Number(record.updated_at) || 0;
        if (existing && (Number(existing.updated_at) || 0) > inTs) return false;
        await idbPut('sessions', record);
        return true;
      },

      async getConfig() {
        const saved = await idbGet('meta', 'config');
        const merged = Object.assign({}, DEFAULT_OFFLINE_CONFIG, (saved && saved.value) || {});
        merged.use_companion_api = false;
        delete merged.api_key;
        delete merged.mvu_api_key;
        // 一项凭据不可读时，仍允许打开剧场、替换密钥或使用另一项配置。
        const [apiKey, mvuKey] = await Promise.all([
          secretStore.getKey().catch(() => null), secretStore.getMvuKey().catch(() => null),
        ]);
        return Object.assign({}, merged, {
          has_api_key: Boolean(apiKey),
          api_key_masked: maskSecret(apiKey),
          api_key_error: credentialWarning('main', apiKey),
          has_mvu_api_key: Boolean(mvuKey),
          mvu_api_key_masked: maskSecret(mvuKey),
          mvu_api_key_error: credentialWarning('mvu', mvuKey),
        });
      },

      async saveConfig(payload) {
        const saved = await idbGet('meta', 'config');
        const cur = Object.assign({}, DEFAULT_OFFLINE_CONFIG, (saved && saved.value) || {});
        const next = Object.assign({}, cur, {
          use_companion_api: false,
          base_url: 'base_url' in payload ? String(payload.base_url || '').trim() : cur.base_url,
          model: 'model' in payload ? String(payload.model || '').trim() : cur.model,
          provider: ('provider' in payload && payload.provider !== undefined)
            ? String(payload.provider || '').trim() : (cur.provider || ''),
          api_protocol: (() => {
            const adapter = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
              || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
            if (!('api_protocol' in payload)) return cur.api_protocol || 'auto';
            const raw = String(payload.api_protocol || 'auto').trim().toLowerCase();
            const allowed = adapter && Array.isArray(adapter.ALLOWED_PROTOCOLS)
              ? adapter.ALLOWED_PROTOCOLS : ['auto', 'openai', 'anthropic', 'gemini'];
            return allowed.includes(raw) ? raw : 'auto';
          })(),
          temperature: 'temperature' in payload ? Number(payload.temperature) : cur.temperature,
          top_p: 'top_p' in payload ? Number(payload.top_p) : cur.top_p,
          max_tokens: 'max_tokens' in payload
            ? ((payload.max_tokens === '' || payload.max_tokens === null || payload.max_tokens === undefined)
              ? 0
              : Math.max(0, Math.trunc(Number(payload.max_tokens) || 0)))
            : cur.max_tokens,
          user_name: 'user_name' in payload ? (String(payload.user_name || '').trim() || '你') : cur.user_name,
          user_persona: 'user_persona' in payload ? String(payload.user_persona || '') : cur.user_persona,
          system_override: 'system_override' in payload ? String(payload.system_override || '') : cur.system_override,
          prefer_character_prompt: (payload.prefer_character_prompt ?? cur.prefer_character_prompt) !== false,
          prefer_character_jailbreak: (payload.prefer_character_jailbreak ?? cur.prefer_character_jailbreak) !== false,
          pin_examples: ('pin_examples' in payload && payload.pin_examples !== undefined)
            ? Boolean(payload.pin_examples)
            : Boolean(cur.pin_examples),
          regex_scripts: Array.isArray(payload.regex_scripts) ? payload.regex_scripts : cur.regex_scripts,
          active_preset_id: 'active_preset_id' in payload
            ? String(payload.active_preset_id || '').trim()
            : (cur.active_preset_id || ''),
          personas: Array.isArray(payload.personas)
            ? payload.personas.filter((item) => item && typeof item === 'object')
            : cur.personas,
          default_persona_id: 'default_persona_id' in payload
            ? String(payload.default_persona_id || '').trim()
            : (cur.default_persona_id || ''),
          tavern_scripts: Array.isArray(payload.tavern_scripts)
            ? payload.tavern_scripts.filter((item) => item && typeof item === 'object')
            : (Array.isArray(cur.tavern_scripts) ? cur.tavern_scripts : []),
          tavern_scripts_enabled: 'tavern_scripts_enabled' in payload
            ? Boolean(payload.tavern_scripts_enabled)
            : (cur.tavern_scripts_enabled !== false),
          preset_scripts_enabled: 'preset_scripts_enabled' in payload
            ? Boolean(payload.preset_scripts_enabled)
            : (cur.preset_scripts_enabled !== false),
          mvu_settings: (payload && typeof payload.mvu_settings === 'object' && payload.mvu_settings)
            ? payload.mvu_settings
            : (cur.mvu_settings && typeof cur.mvu_settings === 'object' ? cur.mvu_settings : DEFAULT_MVU_SETTINGS),
          world_info_use_global_budget: ('world_info_use_global_budget' in payload && payload.world_info_use_global_budget !== undefined)
            ? Boolean(payload.world_info_use_global_budget)
            : Boolean(cur.world_info_use_global_budget),
          world_info_recursive: ('world_info_recursive' in payload && payload.world_info_recursive !== undefined)
            ? Boolean(payload.world_info_recursive)
            : cur.world_info_recursive !== false,
          world_info_case_sensitive: ('world_info_case_sensitive' in payload && payload.world_info_case_sensitive !== undefined)
            ? Boolean(payload.world_info_case_sensitive)
            : Boolean(cur.world_info_case_sensitive),
          world_info_match_whole_words: ('world_info_match_whole_words' in payload && payload.world_info_match_whole_words !== undefined)
            ? Boolean(payload.world_info_match_whole_words)
            : Boolean(cur.world_info_match_whole_words),
          world_info_use_group_scoring: ('world_info_use_group_scoring' in payload && payload.world_info_use_group_scoring !== undefined)
            ? Boolean(payload.world_info_use_group_scoring)
            : Boolean(cur.world_info_use_group_scoring),
          world_info_include_names: ('world_info_include_names' in payload && payload.world_info_include_names !== undefined)
            ? Boolean(payload.world_info_include_names)
            : cur.world_info_include_names !== false,
          world_info_overflow_alert: ('world_info_overflow_alert' in payload && payload.world_info_overflow_alert !== undefined)
            ? Boolean(payload.world_info_overflow_alert)
            : Boolean(cur.world_info_overflow_alert),
          ...(() => {
            const out = {};
            const ranges = {
              world_info_budget: [0, 100],
              world_info_budget_cap: [0, 2000000],
              world_info_min_activations: [0, 100000],
              world_info_min_activations_depth_max: [0, 100000],
              world_info_max_recursion_steps: [0, 10000],
              world_info_character_strategy: [0, 2],
            };
            for (const [key, range] of Object.entries(ranges)) {
              if (!(key in payload) || payload[key] === undefined) continue;
              const raw = payload[key];
              if (raw === '' || raw === null) {
                out[key] = DEFAULT_OFFLINE_CONFIG[key];
              } else {
                const n = Math.trunc(Number(raw));
                out[key] = Number.isFinite(n)
                  ? Math.max(range[0], Math.min(range[1], n))
                  : DEFAULT_OFFLINE_CONFIG[key];
              }
            }
            return out;
          })(),
        });
        delete next.api_key;
        delete next.mvu_api_key;
        const records = [{ key:'config', value:next }];
        for (const [field,slot] of [['api_key','main'],['mvu_api_key','mvu']]) {
          const raw = String(payload[field] || '').trim();
          if (!raw) continue;
          const value = raw === '__CLEAR__' ? '' : raw;
          const encrypted = await sealCredential(slot, value);
          if (await openCredential(slot, encrypted) !== value) throw new Error('密钥加密校验失败');
          records.push(encrypted);
        }
        await writeMeta(records);
        return this.getConfig();
      },

      async getExtensionSettings() {
        try {
          const saved = await idbGet('meta', 'extension_settings');
          if (saved && saved.value && typeof saved.value === 'object') {
            return saved.value;
          }
        } catch (_) { /* 退回 localStorage */ }
        try {
          const raw = localStorage.getItem('veyra_theater_ext_settings');
          if (raw) {
            const parsed = JSON.parse(raw);
            if (parsed && typeof parsed === 'object') return parsed;
          }
        } catch (_) { /* 忽略 */ }
        return {};
      },

      async saveExtensionSettings(settings) {
        const obj = (settings && typeof settings === 'object') ? settings : {};
        try {
          localStorage.setItem('veyra_theater_ext_settings', JSON.stringify(obj));
        } catch (_) { /* 配额满时仍继续写 IndexedDB */ }
        await idbPut('meta', { key: 'extension_settings', value: obj });
        return obj;
      },

      async listModels(payload) {
        const opts = (payload && typeof payload === 'object') ? payload : {};
        const cfg = await this.getConfig();
        const baseUrl = String(opts.base_url || cfg.base_url || '').trim().replace(/\/+$/, '');
        const apiKey = String(opts.api_key || '').trim() || (await secretStore.getKey());
        if (!baseUrl) return { ok: false, error: '请先填写 API 地址', models: [] };
        if (!apiKey) return { ok: false, error: '请先填写 API Key', models: [] };
        const adapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
          || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
        const protocol = adapters ? adapters.resolveProtocol(baseUrl, opts.provider || cfg.provider || '', opts.api_protocol || cfg.api_protocol || 'auto') : 'openai';
        let url = `${baseUrl}/models`;
        let headers = {
          Authorization: `Bearer ${apiKey}`,
          Accept: 'application/json',
        };
        if (protocol !== 'openai' && adapters) {
          const spec = adapters.modelsRequest(protocol, baseUrl, apiKey);
          url = spec.url;
          headers = spec.headers;
        } else if (baseUrl.toLowerCase().includes('opencode.ai')) {
          headers['x-opencode-session'] = 'veyra';
        }
        const nativePlugin = capPlugin('NativeLlm');
        let status = 0;
        let rawText = '';
        try {
          if (nativePlugin && typeof nativePlugin.request === 'function') {
            const res = await nativePlugin.request({ url, method: 'GET', headers });
            status = Number(res && res.status) || 0;
            rawText = String((res && res.body) || '');
          } else {
            const resp = await fetch(url, { method: 'GET', headers });
            status = resp.status;
            rawText = await resp.text();
          }
        } catch (err) {
          return { ok: false, error: `连接失败：${(err && err.message) || err}`, models: [] };
        }
        if (status >= 400) {
          return { ok: false, error: `HTTP ${status}：${rawText.trim().slice(0, 140) || '拉取失败'}`, models: [] };
        }
        let data = null;
        try { data = rawText ? JSON.parse(rawText) : null; } catch (_) {
          return { ok: false, error: '接口返回的不是有效 JSON', models: [] };
        }
        let rawItems = Array.isArray(data) ? data : (data && Array.isArray(data.data) ? data.data : (data && Array.isArray(data.models) ? data.models : null));
        if (protocol !== 'openai' && adapters) {
          const models = adapters.parseModels(protocol, data);
          if (!models.length) return { ok: false, error: '接口未返回模型列表', models: [] };
          return { ok: true, models };
        }
        if (!Array.isArray(rawItems)) return { ok: false, error: '接口未返回模型列表', models: [] };
        const seen = new Set();
        const models = [];
        for (const item of rawItems) {
          const mid = typeof item === 'string' ? item : (item && (item.id || item.name));
          const clean = String(mid || '').trim();
          if (clean && !seen.has(clean)) {
            seen.add(clean);
            models.push(clean);
          }
        }
        models.sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()));
        return { ok: true, models };
      },

      async testConnection(payload) {
        const opts = (payload && typeof payload === 'object') ? payload : {};
        const cfg = await this.getConfig();
        const baseUrl = String(opts.base_url || cfg.base_url || '').trim();
        let apiKey = String(opts.api_key || '').trim();
        if (!apiKey) {
          apiKey = String(opts.key_source || '').trim().toLowerCase() === 'mvu'
            ? await secretStore.getMvuKey()
            : await secretStore.getKey();
        }
        const model = String(opts.model || cfg.model || '').trim();
        if (!baseUrl) return { ok: false, error: '请先填写 API 地址' };
        if (!apiKey) return { ok: false, error: '请先填写 API Key' };
        if (!model) return { ok: false, error: '请先填写模型名' };

        const probeAdapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
          || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
        const probeProtocol = probeAdapters
          ? probeAdapters.resolveProtocol(baseUrl, opts.provider || cfg.provider || '', opts.api_protocol || cfg.api_protocol || 'auto')
          : 'openai';
        if (probeProtocol !== 'openai') {
          return nativeProbe(cfg, probeProtocol, baseUrl, apiKey, model);
        }

        const url = completionsUrl(baseUrl);
        const headers = {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${apiKey}`,
          Accept: 'text/event-stream, application/json, */*',
        };
        if (baseUrl.toLowerCase().includes('opencode.ai')) {
          headers['x-opencode-session'] = 'veyra';
        }
        const reqBody = JSON.stringify({
          model,
          messages: [{ role: 'user', content: '请只回复 OK' }],
          max_tokens: 512,
          stream: true,
        });

        const t0 = Date.now();
        const nativePlugin = capPlugin('NativeLlm');
        let status = 0;
        let rawText = '';
        let via = 'fetch';
        try {
          if (nativePlugin && typeof nativePlugin.request === 'function') {
            via = 'native';
            const res = await nativePlugin.request({ url, method: 'POST', headers, body: reqBody });
            status = Number(res && res.status) || 0;
            rawText = String((res && res.body) || '');
          } else {
            const resp = await fetch(url, { method: 'POST', headers, body: reqBody });
            status = resp.status;
            rawText = await resp.text();
          }
        } catch (err) {
          return {
            ok: false,
            status,
            elapsed_ms: Date.now() - t0,
            url,
            model,
            via,
            error: `连接失败：${(err && err.message) || err}`,
          };
        }

        const elapsed_ms = Date.now() - t0;
        const trimmedRaw = rawText.trim();
        if (status >= 400) {
          return {
            ok: false,
            status,
            elapsed_ms,
            url,
            model,
            via,
            error: `HTTP ${status}：${trimmedRaw.slice(0, 260) || '请求失败'}`,
            raw_sample: trimmedRaw.slice(0, 320),
          };
        }

        let sse_chunks = 0;
        let contentText = '';
        let reasoningText = '';
        let finish_reason = '';
        let streamErr = '';
        const lines = rawText.split(/\r?\n/);
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line || line.startsWith(':') || !line.startsWith('data:')) continue;
          const dataStr = line.slice(5).trim();
          if (dataStr === '[DONE]') break;
          sse_chunks += 1;
          try {
            const chunk = JSON.parse(dataStr);
            if (chunk && chunk.error) {
              streamErr = typeof chunk.error === 'string'
                ? chunk.error
                : String(chunk.error.message || JSON.stringify(chunk.error));
              break;
            }
            const c0 = chunk && Array.isArray(chunk.choices) ? chunk.choices[0] : null;
            if (c0 && c0.finish_reason) finish_reason = String(c0.finish_reason);
            const delta = c0 && (c0.delta || c0.message);
            if (delta && typeof delta === 'object') {
              if (typeof delta.content === 'string') contentText += delta.content;
              if (typeof delta.reasoning_content === 'string') reasoningText += delta.reasoning_content;
              else if (typeof delta.reasoning === 'string') reasoningText += delta.reasoning;
            }
          } catch (_) { /* 跳过非 JSON 心跳 */ }
        }

        if (sse_chunks === 0 && trimmedRaw) {
          try {
            const obj = JSON.parse(trimmedRaw);
            if (obj && obj.error) {
              streamErr = typeof obj.error === 'string'
                ? obj.error
                : String(obj.error.message || JSON.stringify(obj.error));
            } else {
              const c0 = obj && Array.isArray(obj.choices) ? obj.choices[0] : null;
              if (c0 && c0.finish_reason) finish_reason = String(c0.finish_reason);
              const msg = c0 && (c0.message || c0.delta);
              if (msg && typeof msg === 'object') {
                if (typeof msg.content === 'string') contentText += msg.content;
                if (typeof msg.reasoning_content === 'string') reasoningText += msg.reasoning_content;
                else if (typeof msg.reasoning === 'string') reasoningText += msg.reasoning;
              }
            }
          } catch (_) { /* 保留原始样本给用户诊断 */ }
        }

        const cleanContent = contentText.trim();
        const cleanReasoning = reasoningText.trim();
        if (streamErr && !cleanContent) {
          return {
            ok: false,
            status,
            elapsed_ms,
            url,
            model,
            via,
            sse_chunks,
            error: `上游报错：${streamErr}`,
            raw_sample: trimmedRaw.slice(0, 320),
          };
        }
        if (!cleanContent && !cleanReasoning) {
          return {
            ok: false,
            status,
            elapsed_ms,
            url,
            model,
            via,
            sse_chunks,
            finish_reason,
            error: '连接成功但模型返回了空内容',
            raw_sample: trimmedRaw.slice(0, 320) || '（响应体完全为空，0 字节）',
          };
        }
        return {
          ok: true,
          status,
          elapsed_ms,
          url,
          model,
          via,
          sse_chunks,
          finish_reason,
          content_preview: cleanContent.slice(0, 120),
          reasoning_len: cleanReasoning.length,
        };
      },
    };
  }

  const THINK_BLOCK_RE = /<(?:think|thinking|thought|reasoning)\b[^>]*>[\s\S]*?<\/(?:think|thinking|thought|reasoning)>/gi;
  const THINK_OPEN_TAIL_RE = /<(?:think|thinking|thought|reasoning)\b[^>]*>[\s\S]*$/i;

  function stripThinkBlocks(text) {
    const value = String(text == null ? '' : text);
    if (!value) return '';
    let cleaned = value.replace(THINK_BLOCK_RE, '');
    cleaned = cleaned.replace(THINK_OPEN_TAIL_RE, '');
    return cleaned !== value ? cleaned.trim() : value;
  }

  function sanitizeMessagesForLlm(rawMessages, preservePresetTools) {
    if (!Array.isArray(rawMessages)) {
      return [];
    }
    const preserve = Boolean(preservePresetTools);
    const allowedRoles = preserve
      ? new Set(['system', 'user', 'assistant', 'tool'])
      : new Set(['system', 'user', 'assistant']);
    const out = [];
    for (const item of rawMessages) {
      if (!item || typeof item !== 'object') continue;
      const role = String(item.role || '').trim().toLowerCase();
      if (!allowedRoles.has(role)) continue;
      const hasToolCalls = preserve && Array.isArray(item.tool_calls) && item.tool_calls.length > 0;
      const hasThoughtSig = preserve && Boolean(item.thoughtSignature);
      let content = item.content == null ? '' : String(item.content);
      if (role === 'assistant' && !hasThoughtSig && !hasToolCalls) {
        content = stripThinkBlocks(content);
      }
      if (!content && role === 'system' && !hasToolCalls) continue;
      const msg = { role };
      if (content || !hasToolCalls) {
        msg.content = content;
      }
      if (typeof item.name === 'string' && /^[a-zA-Z0-9_]{1,64}$/.test(item.name)) {
        msg.name = item.name;
      }
      if (preserve) {
        if (hasToolCalls) msg.tool_calls = item.tool_calls;
        if (item.tool_call_id) msg.tool_call_id = String(item.tool_call_id);
        if (item.name) msg.name = String(item.name);
        if (item.thoughtSignature) msg.thoughtSignature = String(item.thoughtSignature);
      }
      out.push(msg);
    }
    return out;
  }

  // ── 原生流式传输桥（Android NativeLlmPlugin，绕过 WebView CORS）──────────
  function buildDirectRequest(cfg, apiKey, messages, sampling, stream) {
    const baseUrl = String((cfg && cfg.base_url) || '').trim();
    const model = String((sampling && sampling.model) || (cfg && cfg.model) || '').trim();
    if (!baseUrl || !model) {
      throw new Error('请先在「剧场设置」中填写 API 地址、API Key 和模型名');
    }
    const preservePresetTools = Boolean(sampling && Array.isArray(sampling.tools) && sampling.tools.length);
    const cleanMessages = sanitizeMessagesForLlm(messages, preservePresetTools);
    const adapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
      || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters)
      || null;
    const protocol = adapters ? adapters.resolveProtocol(baseUrl, (cfg && cfg.provider) || '', (cfg && cfg.api_protocol) || 'auto') : 'openai';
    if (protocol !== 'openai') {
      const effectiveSampling = Object.assign({
        temperature: cfg && cfg.temperature,
        top_p: cfg && cfg.top_p,
        max_tokens: cfg && cfg.max_tokens,
      }, sampling || {});
      const spec = adapters.buildRequest(protocol, {
        base_url: baseUrl,
        model,
        max_tokens: cfg && cfg.max_tokens,
      }, apiKey, cleanMessages, effectiveSampling, stream !== false, model);
      return { url: spec.url, headers: spec.headers, body: spec.body, protocol };
    }
    const url = completionsUrl(baseUrl);
    const headers = { 'Content-Type': 'application/json' };
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
    if (baseUrl.toLowerCase().includes('opencode.ai')) {
      headers['x-opencode-session'] = 'veyra';
    }
    const body = {
      model,
      messages: cleanMessages,
      temperature: Number.isFinite(Number(sampling && sampling.temperature)) ? Number(sampling.temperature) : 0.9,
      top_p: Number.isFinite(Number(sampling && sampling.top_p)) ? Number(sampling.top_p) : 0.95,
      stream: stream !== false,
    };
    const rawMaxTok = sampling && sampling.max_tokens !== undefined ? sampling.max_tokens : cfg.max_tokens;
    const maxTokNum = (rawMaxTok === '' || rawMaxTok === null || rawMaxTok === undefined) ? 0 : Math.trunc(Number(rawMaxTok));
    if (Number.isFinite(maxTokNum) && maxTokNum > 0) {
      body.max_tokens = Math.max(64, Math.min(1000000, maxTokNum));
    }
    // 酒馆预设带来的可选采样参数：按渠道白名单裁剪，只传非空值
    const pipelineRef = (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.promptPipeline)
      || (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.promptPipeline)
      || null;
    const rawExtras = {};
    for (const key of ['min_p', 'top_k', 'repetition_penalty', 'frequency_penalty', 'presence_penalty', 'seed', 'stop', 'stop_strings', 'stop_sequences']) {
      const val = sampling && sampling[key] !== undefined ? sampling[key] : (cfg && cfg[key]);
      if (val === undefined || val === null || val === '') continue;
      if (key === 'stop' || key === 'stop_strings' || key === 'stop_sequences') {
        const list = Array.isArray(val)
          ? val.map((s) => String(s || '').trim()).filter(Boolean)
          : String(val).split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean);
        if (list.length) rawExtras[key] = list.slice(0, 16);
      } else if (Number.isFinite(Number(val))) {
        rawExtras[key] = (key === 'top_k' || key === 'seed') ? Math.trunc(Number(val)) : Number(val);
      }
    }
    const mergedForFilter = Object.assign({
      model,
      temperature: body.temperature,
      top_p: body.top_p,
      max_tokens: body.max_tokens,
    }, rawExtras);
    if (pipelineRef && typeof pipelineRef.filterSamplingForProvider === 'function') {
      const filtered = pipelineRef.filterSamplingForProvider(mergedForFilter, {
        provider: (cfg && cfg.provider) || '',
        apiProtocol: (cfg && cfg.api_protocol) || 'auto',
        baseUrl,
        model,
      });
      const keep = filtered.sampling || {};
      for (const k of ['temperature', 'top_p', 'max_tokens']) {
        if (keep[k] === undefined) delete body[k];
      }
      for (const [k, v] of Object.entries(keep)) {
        if (k === 'model' || k === 'tools' || k === 'tool_choice' || k === 'reasoning_effort') continue;
        body[k] = v;
      }
    } else {
      for (const [k, v] of Object.entries(rawExtras)) {
        body[k === 'stop_strings' ? 'stop' : k] = v;
      }
    }
    if (sampling && typeof sampling.reasoning_effort === 'string' && sampling.reasoning_effort.trim()) {
      body.reasoning_effort = sampling.reasoning_effort.trim();
    }
    if (sampling && Array.isArray(sampling.tools) && sampling.tools.length) {
      body.tools = sampling.tools;
      if (sampling.tool_choice !== undefined) body.tool_choice = sampling.tool_choice;
    }
    return { url, headers, body, protocol };
  }

  async function nativeProbe(baseCfg, protocol, baseUrl, apiKey, model) {
    const adapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
      || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
    if (!adapters) return { ok: false, error: '缺少原生协议适配器' };
    const spec = adapters.buildRequest(protocol, {
      base_url: baseUrl, model, max_tokens: baseCfg.max_tokens,
    }, apiKey, [{ role: 'user', content: '请只回复 OK' }], {
      model, max_tokens: 512, temperature: 0.1, top_p: 1, include_reasoning: true,
    }, true, model);
    const t0 = Date.now();
    let status = 0;
    let rawText = '';
    let via = 'fetch';
    try {
      const nativePlugin = capPlugin('NativeLlm');
      if (nativePlugin && typeof nativePlugin.request === 'function') {
        via = 'native';
        const res = await nativePlugin.request({ url: spec.url, method: 'POST', headers: spec.headers, body: JSON.stringify(spec.body) });
        status = Number(res && res.status) || 0;
        rawText = String((res && res.body) || '');
      } else {
        const resp = await fetch(spec.url, { method: 'POST', headers: spec.headers, body: JSON.stringify(spec.body) });
        status = resp.status;
        rawText = await resp.text();
      }
    } catch (err) {
      return { ok: false, status, elapsed_ms: Date.now() - t0, url: spec.url, model, via, error: `连接失败：${(err && err.message) || err}` };
    }
    const elapsed = Date.now() - t0;
    if (status >= 400) {
      return { ok: false, status, elapsed_ms: elapsed, url: spec.url, model, via, error: `HTTP ${status}：${rawText.trim().slice(0, 260) || '请求失败'}`, raw_sample: rawText.slice(0, 320) };
    }
    let sseChunks = 0;
    let content = '';
    let reasoning = '';
    for (const rawLine of rawText.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line.startsWith('data:')) continue;
      const dataStr = line.slice(5).trim();
      if (!dataStr || dataStr === '[DONE]') continue;
      sseChunks += 1;
      let chunk;
      try { chunk = JSON.parse(dataStr); } catch (_) { continue; }
      for (const ev of adapters.parseStreamData(protocol, chunk)) {
        if (ev.type === 'error') return { ok: false, status, elapsed_ms: elapsed, url: spec.url, model, via, error: `上游报错：${ev.error}` };
        if (ev.type === 'delta') content += ev.text || '';
        else if (ev.type === 'reasoning') reasoning += ev.text || '';
      }
    }
    if (!sseChunks) {
      try {
        const parsed = adapters.parseResponse(protocol, JSON.parse(rawText));
        content = String(parsed.text || '');
        reasoning = String(parsed.reasoning || '');
      } catch (_) { /* ignore */ }
    }
    if (!content && !reasoning) {
      return { ok: false, status, elapsed_ms: elapsed, url: spec.url, model, via, sse_chunks: sseChunks, error: '连接成功但模型返回了空内容', raw_sample: rawText.slice(0, 320) };
    }
    return { ok: true, status, elapsed_ms: elapsed, url: spec.url, model, via, protocol, sse_chunks: sseChunks, content_preview: content.slice(0, 120), reasoning_len: reasoning.length };
  }

  /**
   * 手机离线的一次性补全（非流式）：给 MVU / 酒馆助手的 generateRaw 与扩展副 API 用。
   * 走 NativeLlm 原生桥接绕过 WebView 的 CORS；没有插件时退回浏览器 fetch。
   */
  async function completeWithNative(storage, messages, sampling, options) {
    const opts = options && typeof options === 'object' ? options : {};
    const timeoutMs = Math.max(1000, Math.min(180000, Number(opts.timeoutMs) || 60000));
    const ctrl = new AbortController();
    const extSignal = opts.signal;
    let onExtAbort = null;
    if (extSignal) {
      if (extSignal.aborted) {
        const abortErr = new Error('离线模型补全已取消');
        abortErr.name = 'AbortError';
        throw abortErr;
      }
      onExtAbort = () => ctrl.abort();
      extSignal.addEventListener('abort', onExtAbort, { once: true });
    }
    let timer = null;
    const timeoutPromise = new Promise((_, reject) => {
      timer = setTimeout(() => {
        const tErr = new Error(`离线模型补全超时（${Math.round(timeoutMs / 1000)}s）`);
        tErr.name = 'TimeoutError';
        reject(tErr);
        ctrl.abort();
      }, timeoutMs);
    });

    try {
      const cfg = opts.cfgOverride || await storage.getConfig();
      const apiKey = opts.apiKey != null ? String(opts.apiKey) : await secretStore.getKey();
      const spec = buildDirectRequest(cfg, apiKey, messages, sampling, false);
      const body = spec.body;
      const payload = JSON.stringify(body);
      const plugin = capPlugin('NativeLlm');

      let raw = '';
      if (plugin && typeof plugin.request === 'function') {
        const res = await Promise.race([
          plugin.request({
            url: spec.url,
            method: 'POST',
            headers: spec.headers,
            body: payload,
          }),
          timeoutPromise,
        ]);
        const status = Number(res && res.status) || 0;
        raw = String((res && res.body) || '');
        if (status >= 400) {
          throw new Error(`模型接口返回错误（HTTP ${status}）${raw ? `：${raw.slice(0, 200)}` : ''}`);
        }
      } else {
        const resp = await Promise.race([
          fetch(spec.url, { method: 'POST', headers: spec.headers, body: payload, signal: ctrl.signal }),
          timeoutPromise,
        ]);
        raw = await resp.text();
        if (!resp.ok) {
          throw new Error(`模型接口返回错误（HTTP ${resp.status}）${raw ? `：${raw.slice(0, 200)}` : ''}`);
        }
      }

      let data = null;
      try {
        data = JSON.parse(raw);
      } catch (_) {
        return '';
      }
      if (spec.protocol && spec.protocol !== 'openai') {
        const adapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
          || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
        return adapters ? String(adapters.parseResponse(spec.protocol, data).text || '') : '';
      }
      const choice = data && Array.isArray(data.choices) ? data.choices[0] : null;
      if (!choice) return '';
      if (choice.message && typeof choice.message.content === 'string') return choice.message.content;
      return String(choice.text || '');
    } finally {
      if (timer) clearTimeout(timer);
      if (extSignal && onExtAbort) extSignal.removeEventListener('abort', onExtAbort);
    }
  }

  function createNativeLlmTransport(storage) {
    const listeners = new Map();
    const fetchAborts = new Map();
    let nativeBound = false;

    function ensureNativeListener(plugin) {
      if (nativeBound || !plugin || typeof plugin.addListener !== 'function') return;
      nativeBound = true;
      plugin.addListener('llmChunk', (ev) => {
        if (!ev || !ev.requestId) return;
        const cb = listeners.get(ev.requestId);
        if (!cb) return;
        if (ev.type === 'delta' && typeof ev.text === 'string') {
          cb.acc += ev.text;
          if (cb.onDelta) cb.onDelta(ev.text, cb.acc);
        } else if (ev.type === 'reasoning' && typeof ev.text === 'string') {
          cb.accReasoning += ev.text;
          if (cb.onReasoning) cb.onReasoning(ev.text, cb.accReasoning);
        } else if (ev.type === 'tool_calls') {
          let list = ev.tool_calls;
          if (typeof list === 'string') {
            try { list = JSON.parse(list); } catch (_) { list = null; }
          }
          if (Array.isArray(list) && list.length && cb.onToolCalls) {
            cb.onToolCalls(list);
          }
        } else if (ev.type === 'rawData' && typeof ev.data === 'string') {
          if (cb.onRawData) cb.onRawData(ev.data);
        } else if (ev.type === 'done') {
          if (cb.failed) {
            listeners.delete(ev.requestId);
            return;
          }
          listeners.delete(ev.requestId);
          if (typeof ev.reasoning === 'string' && ev.reasoning) cb.accReasoning = ev.reasoning;
          const finalText = (cb.rawMode && !(typeof ev.text === 'string' && ev.text))
            ? cb.acc
            : (typeof ev.text === 'string' ? ev.text : cb.acc);
          if (cb.onDone) cb.onDone(finalText, Boolean(ev.aborted), cb.accReasoning);
        } else if (ev.type === 'error') {
          listeners.delete(ev.requestId);
          cb.failed = true;
          if (cb.onError) cb.onError(new Error(ev.error || '模型接口错误'));
        }
      });
    }

    const transport = {
      kind: 'native-llm',
      async stream({ messages, sampling, requestId, onDelta, onReasoning, onToolCalls, onDone, onError }) {
        const rid = requestId || makeId('mth');
        let reqSpec;
        try {
          const cfg = await storage.getConfig();
          const apiKey = await secretStore.getKey();
          reqSpec = buildDirectRequest(cfg, apiKey, messages, sampling);
        } catch (err) {
          if (onError) onError(err instanceof Error ? err : new Error(String(err)));
          return rid;
        }

        const nativePlugin = capPlugin('NativeLlm');
        const protocol = reqSpec.protocol || 'openai';
        const adapters = (typeof globalThis !== 'undefined' && globalThis.VeyraTheater && globalThis.VeyraTheater.providerAdapters)
          || (typeof window !== 'undefined' && window.VeyraTheater && window.VeyraTheater.providerAdapters) || null;
        if (nativePlugin && typeof nativePlugin.stream === 'function') {
          ensureNativeListener(nativePlugin);
          const listenerEntry = { acc: '', accReasoning: '', onDelta, onReasoning, onToolCalls, onDone, onError, failed: false };
          if (protocol !== 'openai') {
            listenerEntry.rawMode = true;
            listenerEntry.acc = '';
            listenerEntry.accReasoning = '';
            let finished = false;
            const finishRaw = (aborted) => {
              if (finished) return;
              finished = true;
              listeners.delete(rid);
              if (typeof onDone === 'function') onDone(listenerEntry.acc, Boolean(aborted), listenerEntry.accReasoning);
            };
            listenerEntry.onRawData = (dataStr) => {
              if (finished) return;
              if (dataStr === '[DONE]') { finishRaw(false); return; }
              let chunk;
              try { chunk = JSON.parse(dataStr); } catch (_) { return; }
              const events = adapters ? adapters.parseStreamData(protocol, chunk) : [];
              for (const ev of events) {
                if (ev.type === 'error') {
                  listenerEntry.failed = true;
                  listeners.delete(rid);
                  if (typeof onError === 'function') onError(new Error(ev.error || '模型接口错误'));
                  return;
                }
                if (ev.type === 'delta' && ev.text) {
                  listenerEntry.acc += ev.text;
                  if (typeof onDelta === 'function') onDelta(ev.text, listenerEntry.acc);
                } else if (ev.type === 'reasoning' && ev.text) {
                  listenerEntry.accReasoning += ev.text;
                  if (typeof onReasoning === 'function') onReasoning(ev.text, listenerEntry.accReasoning);
                } else if (ev.type === 'tool_calls' && Array.isArray(ev.tool_calls) && typeof onToolCalls === 'function') {
                  onToolCalls(ev.tool_calls);
                }
              }
            };
            listenerEntry.onDone = (text, aborted, reasoning) => {
              if (finished) return;
              finished = true;
              if (typeof reasoning === 'string' && reasoning) listenerEntry.accReasoning = reasoning;
              listeners.delete(rid);
              if (typeof onDone === 'function') {
                onDone(typeof text === 'string' && text ? text : listenerEntry.acc, Boolean(aborted), listenerEntry.accReasoning);
              }
            };
          }
          listeners.set(rid, listenerEntry);
          try {
            await nativePlugin.stream({
              url: reqSpec.url,
              headers: reqSpec.headers,
              body: JSON.stringify(reqSpec.body),
              requestId: rid,
              raw: protocol !== 'openai',
            });
          } catch (err) {
            listeners.delete(rid);
            if (onError) onError(err instanceof Error ? err : new Error(String(err)));
          }
          return rid;
        }

        // 浏览器预览兜底（非 APK 环境直接走 fetch SSE）
        const ctrl = new AbortController();
        fetchAborts.set(rid, ctrl);
        let acc = '';
        let accReasoning = '';
        let finished = false;
        try {
          const resp = await fetch(reqSpec.url, {
            method: 'POST',
            headers: reqSpec.headers,
            body: JSON.stringify(reqSpec.body),
            signal: ctrl.signal,
          });
          if (!resp.ok) {
            const detail = (await resp.text()).slice(0, 260);
            throw new Error(`模型接口返回错误（HTTP ${resp.status}）${detail ? '：' + detail : ''}`);
          }
          const reader = resp.body.getReader();
          const decoder = new TextDecoder('utf-8');
          let buf = '';
          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            const lines = buf.split('\n');
            buf = lines.pop() || '';
            for (const rawLine of lines) {
              const line = rawLine.trim();
              if (!line.startsWith('data:')) continue;
              const dataStr = line.slice(5).trim();
              if (dataStr === '[DONE]') {
                finished = true;
                if (onDone) onDone(acc, false, accReasoning);
                return rid;
              }
              if (protocol !== 'openai') {
                try {
                  const nativeChunk = JSON.parse(dataStr);
                  const nativeEvents = adapters ? adapters.parseStreamData(protocol, nativeChunk) : [];
                  for (const ev of nativeEvents) {
                    if (ev.type === 'error') {
                      throw new Error(`模型接口返回错误：${ev.error || '模型接口错误'}`);
                    }
                    if (ev.type === 'delta' && ev.text) {
                      acc += ev.text;
                      if (onDelta) onDelta(ev.text, acc);
                    } else if (ev.type === 'reasoning' && ev.text) {
                      accReasoning += ev.text;
                      if (onReasoning) onReasoning(ev.text, accReasoning);
                    } else if (ev.type === 'tool_calls' && Array.isArray(ev.tool_calls) && onToolCalls) {
                      onToolCalls(ev.tool_calls);
                    }
                  }
                } catch (nativeErr) {
                  if (nativeErr && nativeErr.message && nativeErr.message.startsWith('模型接口返回错误：')) throw nativeErr;
                }
                continue;
              }
              try {
                const chunk = JSON.parse(dataStr);
                if (chunk && chunk.error) {
                  const errMsg = typeof chunk.error === 'string'
                    ? chunk.error
                    : String((chunk.error && chunk.error.message) || JSON.stringify(chunk.error));
                  throw new Error(`模型接口返回错误：${errMsg}`);
                }
                const choice0 = chunk && chunk.choices && chunk.choices[0];
                const delta = choice0 && (choice0.delta || choice0.message);
                if (delta && typeof delta === 'object') {
                  const reasoning = typeof delta.reasoning_content === 'string' && delta.reasoning_content
                    ? delta.reasoning_content
                    : (typeof delta.reasoning === 'string' ? delta.reasoning : '');
                  if (reasoning) {
                    accReasoning += reasoning;
                    if (onReasoning) onReasoning(reasoning, accReasoning);
                  }
                  const piece = delta.content;
                  if (typeof piece === 'string' && piece) {
                    acc += piece;
                    if (onDelta) onDelta(piece, acc);
                  }
                  if (Array.isArray(delta.tool_calls) && delta.tool_calls.length && onToolCalls) {
                    onToolCalls(delta.tool_calls);
                  } else if (delta.function_call && typeof delta.function_call === 'object' && onToolCalls) {
                    onToolCalls([{ index: 0, function: delta.function_call }]);
                  }
                }
              } catch (parseErr) {
                if (parseErr && parseErr.message && parseErr.message.startsWith('模型接口返回错误：')) {
                  throw parseErr;
                }
                /* 跳过心跳 */
              }
            }
          }
          if (!finished && onDone) onDone(acc, false, accReasoning);
        } catch (err) {
          if (err && err.name === 'AbortError') {
            if (!finished && onDone) onDone(acc, true, accReasoning);
          } else if (onError) {
            onError(err instanceof Error ? err : new Error(String(err)));
          }
        } finally {
          fetchAborts.delete(rid);
        }
        return rid;
      },

      async complete({ messages, sampling, requestId, endpoint }) {
        if (endpoint && typeof endpoint === 'object') {
          return (async () => {
            const baseCfg = await storage.getConfig();
            const source = String(endpoint.source || 'same').trim().toLowerCase();
            const cfgOverride = Object.assign({}, baseCfg);
            let apiKey = '';
            if (source === 'custom') {
              cfgOverride.base_url = String(endpoint.base_url || '').trim();
              cfgOverride.provider = String(endpoint.provider || '').trim();
              cfgOverride.api_protocol = String(endpoint.api_protocol || 'auto');
              cfgOverride.model = String(endpoint.model || '').trim();
              cfgOverride.temperature = 0.2;
              apiKey = await secretStore.getMvuKey();
              if (!cfgOverride.base_url) throw new Error('请先填写额外模型 API 地址');
              if (!apiKey) throw new Error('请先填写额外模型 API Key');
              if (!cfgOverride.model) throw new Error('请填写额外模型名称');
            } else {
              cfgOverride.model = String(endpoint.model || baseCfg.model || '').trim();
              apiKey = await secretStore.getKey();
            }
            return completeWithNative(storage, messages, sampling, { cfgOverride, apiKey });
          })();
        }
        return new Promise((resolve, reject) => {
          let settled = false;
          let acc = '';
          const finishResolve = (val) => {
            if (settled) return;
            settled = true;
            resolve(val);
          };
          const finishReject = (err) => {
            if (settled) return;
            settled = true;
            reject(err instanceof Error ? err : new Error(String(err || '生成失败')));
          };
          Promise.resolve(transport.stream({
            messages,
            sampling,
            requestId,
            onDelta(_piece, full) {
              if (typeof full === 'string') acc = full;
            },
            onDone(fullText, aborted) {
              if (aborted) finishReject(new Error('请求已取消'));
              else finishResolve(typeof fullText === 'string' ? fullText : acc);
            },
            onError(err) {
              finishReject(err);
            },
          })).catch(finishReject);
        });
      },

      async abort(requestId) {
        const nativePlugin = capPlugin('NativeLlm');
        if (nativePlugin && typeof nativePlugin.abort === 'function') {
          try {
            await nativePlugin.abort({ requestId });
          } catch (_) { /* 忽略 */ }
        }
        const ctrl = fetchAborts.get(requestId);
        if (ctrl) {
          ctrl.abort();
          fetchAborts.delete(requestId);
        }
      },
    };
    return transport;
  }

  // ── Phase 3：与电脑端双向增量同步 + 一键导入电脑端剧场 API 配置 ──────────
  function parsePcServerUrl(rawUrl) {
    const text = String(rawUrl || '').trim();
    if (!text) throw new Error('请先填写电脑端 Veyra 连接地址（含 ?t= 令牌）');
    let u;
    try {
      u = new URL(text);
    } catch (_) {
      throw new Error('电脑端地址格式不正确，需要以 http:// 或 https:// 开头');
    }
    const token = (u.searchParams.get('t') || '').trim();
    if (!token) throw new Error('电脑端地址缺少 ?t= 访问令牌');
    return { baseUrl: `${u.protocol}//${u.host}`, token };
  }

  async function getSavedPcServerUrl() {
    const keys = ['server_url', 'server_url_lan', 'server_url_ts'];
    const pref = capPlugin('Preferences');
    for (const k of keys) {
      if (pref && pref.get) {
        try {
          const r = await pref.get({ key: k });
          if (r && r.value && String(r.value).trim()) return String(r.value).trim();
        } catch (_) { /* 降级 */ }
      }
      try {
        const v = localStorage.getItem(k);
        if (v && v.trim()) return v.trim();
      } catch (_) { /* 忽略 */ }
    }
    return '';
  }

  async function nativeJsonRequest({ url, method, token, body }) {
    const headers = { 'X-Auth-Token': token };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const nativePlugin = capPlugin('NativeLlm');
    let status = 0;
    let rawText = '';

    if (nativePlugin && typeof nativePlugin.request === 'function') {
      const res = await nativePlugin.request({
        url,
        method: method || 'GET',
        headers,
        body: body !== undefined ? JSON.stringify(body) : '',
      });
      status = Number(res && res.status) || 0;
      rawText = String((res && res.body) || '');
    } else {
      const resp = await fetch(url, {
        method: method || 'GET',
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
      status = resp.status;
      rawText = await resp.text();
    }

    let data = {};
    try {
      data = rawText ? JSON.parse(rawText) : {};
    } catch (_) {
      data = {};
    }
    if (status < 200 || status >= 300 || data.ok === false) {
      throw new Error(data.error || `电脑端返回错误（HTTP ${status}）`);
    }
    return data;
  }

  /**
   * 扩展同步计划（纯函数）：比对 PC 的 extensions_meta 与手机本地缓存，
   * 得出需要拉取的 id、需要清理的 id，以及要沿用的启用状态。
   */
  function planExtensionSync(remoteMeta, localRecords) {
    const remotes = Array.isArray(remoteMeta) ? remoteMeta : [];
    const locals = Array.isArray(localRecords) ? localRecords : [];
    const localTs = new Map(locals.map((item) => [String(item.id), Number(item.updated_at) || 0]));
    const remoteIds = new Set();
    const pull = [];
    for (const meta of remotes) {
      const id = String((meta && meta.id) || '').trim();
      if (!id) continue;
      remoteIds.add(id);
      const remoteTs = Number(meta.updated_at) || 0;
      if (localTs.has(id) && localTs.get(id) >= remoteTs) continue;
      pull.push({
        id,
        enabled: meta.enabled !== false,
        updated_at: remoteTs,
        meta: Object.assign({}, meta, { id }),
      });
    }
    const remove = locals
      .map((item) => String(item.id))
      .filter((id) => id && !remoteIds.has(id));
    return { pull, remove };
  }

  /**
   * 把 `/bundle` 或原生插件返回的 { meta, files } 整理成 IndexedDB 里的一条扩展记录。
   * PC 同步与手机直装共用同一套字段，避免两边记录长得不一样。
   */
  function buildExtensionRecord(bundle, options) {
    const opts = options || {};
    const payload = (bundle && typeof bundle === 'object') ? bundle : {};
    const meta = Object.assign({}, (payload.meta && typeof payload.meta === 'object') ? payload.meta : {});
    const id = String(meta.id || opts.id || '').trim();
    if (!id) return null;
    const enabled = opts.enabled === undefined ? meta.enabled !== false : Boolean(opts.enabled);
    return {
      id,
      meta: Object.assign({}, meta, { id, enabled }),
      files: (payload.files && typeof payload.files === 'object') ? payload.files : {},
      enabled,
      updated_at: Number(opts.updated_at || meta.updated_at) || Date.now(),
      deleted: false,
    };
  }

  async function syncWithPc(storage, rawServerUrl) {
    const { baseUrl, token } = parsePcServerUrl(rawServerUrl);
    const allCards = await storage.listCards({ includeDeleted: true });
    const allSessions = await storage.listRawSessions({ includeDeleted: true });
    const allLorebooks = await storage.listLorebooks({ includeDeleted: true });
    const allPresets = await storage.listPresets({ includeDeleted: true });

    const manifest = {
      cards: allCards.map((c) => ({ id: c.id, updated_at: Number(c.updated_at) || 0, deleted: Boolean(c.deleted) })),
      sessions: allSessions.map((s) => ({ id: s.id, updated_at: Number(s.updated_at) || 0, deleted: Boolean(s.deleted) })),
      lorebooks: allLorebooks.map((b) => ({ id: b.id, updated_at: Number(b.updated_at) || 0, deleted: Boolean(b.deleted) })),
      presets: allPresets.map((p) => ({ id: p.id, updated_at: Number(p.updated_at) || 0, deleted: Boolean(p.deleted) })),
    };

    const diff = await nativeJsonRequest({
      url: `${baseUrl}/api/theater/sync/diff`,
      method: 'POST',
      token,
      body: manifest,
    });

    const pullCards = (diff.pull && Array.isArray(diff.pull.cards)) ? diff.pull.cards : [];
    const pullSessions = (diff.pull && Array.isArray(diff.pull.sessions)) ? diff.pull.sessions : [];
    const pullLorebooks = (diff.pull && Array.isArray(diff.pull.lorebooks)) ? diff.pull.lorebooks : [];
    const pullPresets = (diff.pull && Array.isArray(diff.pull.presets)) ? diff.pull.presets : [];
    let pulledCards = 0;
    let pulledSessions = 0;
    let pulledLorebooks = 0;
    let pulledPresets = 0;
    for (const c of pullCards) {
      if (await storage.putRawCard(c)) pulledCards++;
    }
    for (const s of pullSessions) {
      if (await storage.putRawSession(s)) pulledSessions++;
    }
    for (const b of pullLorebooks) {
      if (await storage.putRawLorebook(b)) pulledLorebooks++;
    }
    for (const p of pullPresets) {
      if (await storage.putRawPreset(p)) pulledPresets++;
    }

    // 同步 PC 当前启用的预设 ID 与全局正则（不覆盖用户手动已选，但若本地为空或刚拉到新预设则自动对齐）
    if (diff.pc_config && typeof diff.pc_config === 'object') {
      try {
        const localCfg = (await storage.getConfig()) || {};
        const patch = {};
        const pcPresetId = String(diff.pc_config.active_preset_id || '').trim();
        if (pcPresetId && (!localCfg.active_preset_id || pulledPresets > 0)) {
          patch.active_preset_id = pcPresetId;
        }
        const pcRx = Array.isArray(diff.pc_config.regex_scripts) ? diff.pc_config.regex_scripts : [];
        if (pcRx.length && (!Array.isArray(localCfg.regex_scripts) || localCfg.regex_scripts.length === 0)) {
          patch.regex_scripts = pcRx;
        }
        const wiBoolKeys = [
          'world_info_use_global_budget', 'world_info_recursive', 'world_info_case_sensitive',
          'world_info_match_whole_words', 'world_info_use_group_scoring', 'world_info_include_names',
          'world_info_overflow_alert', 'pin_examples',
        ];
        const stringKeys = ['api_protocol', 'provider'];
        const wiNumKeys = [
          'world_info_budget', 'world_info_budget_cap', 'world_info_min_activations',
          'world_info_min_activations_depth_max', 'world_info_max_recursion_steps',
          'world_info_character_strategy',
        ];
        for (const key of [...wiBoolKeys, ...wiNumKeys, ...stringKeys]) {
          if (!(key in diff.pc_config)) continue;
          const pcVal = diff.pc_config[key];
          const localVal = localCfg[key];
          const isDefault = JSON.stringify(localVal) === JSON.stringify(DEFAULT_OFFLINE_CONFIG[key]);
          if (localVal === undefined || isDefault) patch[key] = pcVal;
        }
        const pcMvu = diff.pc_config.mvu_settings;
        if (pcMvu && typeof pcMvu === 'object') {
          const localMvu = localCfg.mvu_settings;
          const isDefault = !localMvu || JSON.stringify(localMvu) === JSON.stringify(DEFAULT_OFFLINE_CONFIG.mvu_settings);
          if (localMvu === undefined || isDefault) patch.mvu_settings = pcMvu;
        }
        if (Object.keys(patch).length > 0) {
          await storage.saveConfig(patch);
        }
      } catch (_) { /* 配置补同步失败不影响主同步 */ }
    }

    const pushCardIds = new Set((diff.need_push && Array.isArray(diff.need_push.cards)) ? diff.need_push.cards : []);
    const pushSessIds = new Set((diff.need_push && Array.isArray(diff.need_push.sessions)) ? diff.need_push.sessions : []);
    const pushBookIds = new Set((diff.need_push && Array.isArray(diff.need_push.lorebooks)) ? diff.need_push.lorebooks : []);
    const pushPresetIds = new Set((diff.need_push && Array.isArray(diff.need_push.presets)) ? diff.need_push.presets : []);
    let pushedCards = 0;
    let pushedSessions = 0;
    let pushedLorebooks = 0;
    let pushedPresets = 0;

    if (pushCardIds.size > 0 || pushSessIds.size > 0 || pushBookIds.size > 0 || pushPresetIds.size > 0) {
      const pushBody = {
        cards: allCards.filter((c) => pushCardIds.has(c.id)),
        sessions: allSessions.filter((s) => pushSessIds.has(s.id)),
        lorebooks: allLorebooks.filter((b) => pushBookIds.has(b.id)),
        presets: allPresets.filter((p) => pushPresetIds.has(p.id)),
      };
      const pushRes = await nativeJsonRequest({
        url: `${baseUrl}/api/theater/sync/push`,
        method: 'POST',
        token,
        body: pushBody,
      });
      pushedCards = Number(pushRes.applied && pushRes.applied.cards) || 0;
      pushedSessions = Number(pushRes.applied && pushRes.applied.sessions) || 0;
      pushedLorebooks = Number(pushRes.applied && pushRes.applied.lorebooks) || 0;
      pushedPresets = Number(pushRes.applied && pushRes.applied.presets) || 0;
    }

    // ── Git 扩展离线包：PC 装了哪些就同步哪些，PC 删了就清本地 ──
    let pulledExtensions = 0;
    let removedExtensions = 0;
    const extMeta = Array.isArray(diff.extensions_meta) ? diff.extensions_meta : null;
    if (extMeta) {
      const localExts = typeof storage.listExtensions === 'function'
        ? await storage.listExtensions({ includeDeleted: true })
        : [];
      const plan = planExtensionSync(extMeta, localExts);
      for (const item of plan.pull) {
        try {
          const bundle = await nativeJsonRequest({
            url: `${baseUrl}/api/theater/extensions/${encodeURIComponent(item.id)}/bundle`,
            method: 'GET',
            token,
          });
          const record = buildExtensionRecord(bundle, {
            id: item.id,
            enabled: item.enabled,
            updated_at: item.updated_at,
          });
          if (!record) continue;
          await storage.putExtension(record);
          pulledExtensions += 1;
        } catch (_) {
          // 单个扩展拉取失败不影响其它同步
        }
      }
      for (const id of plan.remove) {
        try {
          await storage.deleteExtension(id);
          removedExtensions += 1;
        } catch (_) { /* 忽略 */ }
      }
    }

    return {
      pulledCards,
      pulledSessions,
      pulledLorebooks,
      pulledPresets,
      pulledExtensions,
      removedExtensions,
      pushedCards,
      pushedSessions,
      pushedLorebooks,
      pushedPresets,
    };
  }

  async function importApiFromPc(storage, rawServerUrl) {
    const { baseUrl, token } = parsePcServerUrl(rawServerUrl);
    const res = await nativeJsonRequest({
      url: `${baseUrl}/api/theater/sync/export-api`,
      method: 'GET',
      token,
    });
    const remote = res.config || {};
    if (!remote.base_url && !remote.api_key && !remote.model) {
      throw new Error('电脑端尚未配置可用的模型 API');
    }
    return storage.saveConfig({
      base_url: remote.base_url || '',
      api_key: remote.api_key || '',
      model: remote.model || '',
      api_protocol: remote.api_protocol,
      provider: remote.provider,
      temperature: remote.temperature,
      top_p: remote.top_p,
      max_tokens: remote.max_tokens,
      user_name: remote.user_name,
      user_persona: remote.user_persona,
      system_override: remote.system_override,
      regex_scripts: Array.isArray(remote.regex_scripts) ? remote.regex_scripts : undefined,
      pin_examples: remote.pin_examples,
      world_info_use_global_budget: remote.world_info_use_global_budget,
      world_info_budget: remote.world_info_budget,
      world_info_budget_cap: remote.world_info_budget_cap,
      world_info_min_activations: remote.world_info_min_activations,
      world_info_min_activations_depth_max: remote.world_info_min_activations_depth_max,
      world_info_max_recursion_steps: remote.world_info_max_recursion_steps,
      world_info_recursive: remote.world_info_recursive,
      world_info_case_sensitive: remote.world_info_case_sensitive,
      world_info_match_whole_words: remote.world_info_match_whole_words,
      world_info_use_group_scoring: remote.world_info_use_group_scoring,
      world_info_include_names: remote.world_info_include_names,
      world_info_character_strategy: remote.world_info_character_strategy,
      world_info_overflow_alert: remote.world_info_overflow_alert,
      mvu_settings: remote.mvu_settings,
      mvu_api_key: remote.mvu_api_key || '',
    });
  }

  return {
    DB_NAME,
    PREF_API_KEY,
    DEFAULT_OFFLINE_CONFIG,
    completionsUrl,
    sanitizeMessagesForLlm,
    buildDirectRequest,
    completeWithNative,
    planExtensionSync,
    buildExtensionRecord,
    ensureTheaterModeClass,
    installKeyboardInsetWatcher,
    parsePcServerUrl,
    getSavedPcServerUrl,
    syncWithPc,
    importApiFromPc,
    createIndexedDbStorage,
    createNativeLlmTransport,
  };
});
