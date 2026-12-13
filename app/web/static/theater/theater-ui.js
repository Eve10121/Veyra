// 剧场模式界面控制器：剧场对话 / 角色卡库 / 剧场设置
// 零伙伴全局变量耦合，PC 与 Phase 2 手机离线环境共用。
(function (root) {
  'use strict';

  const T = (root.VeyraTheater = root.VeyraTheater || {});

  function createController(ctx) {
    const { panelEl, setPanel, confirmDialog, offlineMode } = ctx;
    const parser = T.cardParser;
    const pipeline = T.promptPipeline;
    const transforms = T.displayTransforms;
    const regexRenderer = T.regexRenderer;
    const stCompat = T.stCompat;
    const varUtils = T.variables || (stCompat && stCompat.variables) || null;
    const runnerMgr = (T.scriptRunner && typeof T.scriptRunner.createRunnerManager === 'function')
      ? T.scriptRunner.createRunnerManager()
      : null;
    const extLoader = T.extensions;
    const storeMod = T.store;
    const jqueryLoader = T.jquery || null;

    // 手机离线页保险：确保 <body class="mode-theater">，否则 ST 扩展挂点会被 CSS 藏掉
    if (offlineMode && typeof document !== 'undefined' && document.body) {
      try { document.body.classList.add('mode-theater'); } catch (_) { /* 忽略 */ }
    }

    // 本地 jQuery 3.7.1：只有进剧场才会被调用，伙伴模式一行都不拉（加载器在 jquery-loader.js）。
    async function ensureTheaterJQuery() {
      if (!jqueryLoader || typeof jqueryLoader.ensure !== 'function') return null;
      try {
        return await jqueryLoader.ensure();
      } catch (err) {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn('[Theater] 本地 jQuery 加载失败（状态栏/扩展可能拿不到 $）：', err);
        }
        return null;
      }
    }

    if (regexRenderer && typeof regexRenderer.installIframeResizeListener === 'function') {
      regexRenderer.installIframeResizeListener();
    }

    // 有些状态栏 / MVU 脚本直接用全局 Vue / YAML：先读进缓存，渲染时才能内联进 iframe
    let theaterVuePromise = null;
    let theaterYamlPromise = null;
    function ensureTheaterVue() {
      if (!regexRenderer || typeof regexRenderer.loadVueSource !== 'function') return Promise.resolve(null);
      if (theaterVuePromise) return theaterVuePromise;
      theaterVuePromise = regexRenderer.loadVueSource().catch((err) => {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn('[Theater] 本地 Vue 加载失败（状态栏可能拿不到 Vue）：', err);
        }
        return null;
      });
      return theaterVuePromise;
    }
    function ensureTheaterYaml() {
      if (!regexRenderer || typeof regexRenderer.loadYamlSource !== 'function') return Promise.resolve(null);
      if (theaterYamlPromise) return theaterYamlPromise;
      theaterYamlPromise = regexRenderer.loadYamlSource().catch((err) => {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn('[Theater] 本地 YAML 加载失败（状态栏可能拿不到 YAML）：', err);
        }
        return null;
      });
      return theaterYamlPromise;
    }

    // 持久化的 ST 扩展挂载锚点，避免切换剧场子面板重绘时销毁插件已挂载的按钮
    const persistentTopHolder = (typeof document !== 'undefined') ? document.createElement('div') : null;
    const persistentExtMenu = (typeof document !== 'undefined') ? document.createElement('div') : null;
    if (persistentTopHolder) {
      persistentTopHolder.id = 'top-settings-holder';
      persistentTopHolder.className = 'th-st-anchors';
    }
    if (persistentExtMenu) {
      persistentExtMenu.id = 'extensionsMenu';
      persistentExtMenu.className = 'th-st-ext-menu';
    }

    const esc = (s) => transforms.escapeHtml(s);
    const storage = () => storeMod.getStorage();
    const transport = () => storeMod.getTransport();

    const state = {
      cards: [],
      sessions: [],
      config: null,
      lorebooks: [],
      presets: [],
      activePresetId: '',
      selectedLorebookId: '',
      lbSearch: '',
      lbFilter: 'all',
      lbPage: 1,
      activeCardId: '',
      activeSession: null,
      streaming: false,
      activeRequestId: '',
      editingCard: null, // null | card object
      editingMsgId: '',
      rawViewIds: new Set(),
    };

    function getCardRegexScripts(card) {
      const ext = card && card.data && card.data.extensions;
      return (ext && Array.isArray(ext.regex_scripts)) ? ext.regex_scripts : [];
    }

    function collectRegexScripts(card) {
      const globalList = (state.config && Array.isArray(state.config.regex_scripts))
        ? state.config.regex_scripts
        : [];
      const cardList = getCardRegexScripts(card);
      // 三层：全局剧场正则 → 预设内嵌正则（社区预设常见）→ 角色卡正则
      const presetEngine = T.preset;
      if (presetEngine && typeof presetEngine.mergeRegexScripts === 'function') {
        return presetEngine.mergeRegexScripts(globalList, activePreset(), cardList);
      }
      return globalList.concat(cardList);
    }

    // 世界书快照按「卡 + 书库版本」缓存：iframes 在流式期间会被频繁重建快照
    let worldbookSnapshotCache = { key: '', value: null };
    function worldbookSnapshotFor(card) {
      const engine = T.lorebook;
      if (!engine || typeof engine.buildWorldbookSnapshot !== 'function') return null;
      const books = Array.isArray(state.lorebooks) ? state.lorebooks : [];
      const key = `${(card && card.id) || ''}|${books.map((b) => `${b.id}:${b.updated_at}`).join(',')}`;
      if (worldbookSnapshotCache.key === key && worldbookSnapshotCache.value) {
        return worldbookSnapshotCache.value;
      }
      const value = engine.buildWorldbookSnapshot(books, card);
      worldbookSnapshotCache = { key, value };
      return value;
    }

    function buildThSnapshot(card, session, currentIndex) {
      const charName = (card && card.data && card.data.name) || '角色';
      const userName = userDisplayName(card, session);
      const rawMsgs = Array.isArray(session && session.messages) ? session.messages : [];
      const messages = rawMsgs.map((m, i) => {
        const sw = Array.isArray(m.swipes) && m.swipes.length ? m.swipes.slice() : [String(m.content || '')];
        const si = Math.max(0, Math.min(sw.length - 1, Number(m.swipe_id) || 0));
        const vars = (m.variables && typeof m.variables === 'object') ? m.variables : {};
        return {
          message_id: i,
          name: m.name || (m.role === 'user' ? userName : charName),
          role: m.role === 'user' ? 'user' : (m.role === 'system' ? 'system' : 'assistant'),
          is_hidden: false,
          message: sw[si],
          swipe_id: si,
          swipes: sw,
          data: vars,
          swipes_data: sw.map((_, idx) => (idx === si ? vars : {})),
          swipes_info: sw.map(() => ({})),
        };
      });
      const chatVars = (session && session.chat_metadata && typeof session.chat_metadata.variables === 'object')
        ? session.chat_metadata.variables
        : {};
      const lastId = Math.max(0, messages.length - 1);
      const curId = Number.isFinite(currentIndex) ? Math.max(0, Math.min(lastId, currentIndex)) : lastId;
      return {
        messages,
        currentMessageId: curId,
        lastMessageId: lastId,
        chatVariables: chatVars,
        globalVariables: {},
        charName,
        userName,
        cardId: (card && card.id) || '',
        worldbooks: worldbookSnapshotFor(card),
      };
    }

    function getFloorVariablesBefore(session, idx) {
      const msgs = Array.isArray(session && session.messages) ? session.messages : [];
      for (let i = Math.min(idx - 1, msgs.length - 1); i >= 0; i--) {
        if (msgs[i] && msgs[i].variables && typeof msgs[i].variables === 'object' && Object.keys(msgs[i].variables).length) {
          return msgs[i].variables;
        }
      }
      return (session && session.chat_metadata && session.chat_metadata.variables) || {};
    }

    function renderBubbleHtml(expandedText, opts) {
      const { card, session, msg, index, isStreaming } = opts;
      if (msg && state.rawViewIds.has(msg.id)) {
        return `<pre class="th-raw-text">${esc(expandedText)}</pre>`;
      }
      const total = Array.isArray(session && session.messages) ? session.messages.length : 1;
      const depth = Math.max(0, total - 1 - (Number.isFinite(index) ? index : total - 1));
      const mdRender = (md) => transforms.applyDisplayTransforms(md, { card, session, msg, index });

      // 思维链折叠：正文里的 <think>… 与流式回来的 reasoning 一起收进 <details>
      let displayText = expandedText;
      let thinkHtml = '';
      if (msg && msg.role !== 'user' && transforms && typeof transforms.extractThinkBlocks === 'function') {
        const split = transforms.extractThinkBlocks(expandedText);
        const streamed = String((msg.reasoning || (msg.extra && msg.extra.reasoning)) || '').trim();
        const reasoningText = [streamed, split.reasoning].filter(Boolean).join('\n\n').trim();
        displayText = split.body || expandedText;
        if (reasoningText) {
          const label = (isStreaming || split.streaming) && !split.body
            ? '深度思考（生成中…）'
            : `深度思考（约 ${reasoningText.length} 字）`;
          thinkHtml = '<details class="theater-think-block">' +
            `<summary>${label}</summary>` +
            `<div class="theater-think-body">${esc(reasoningText)}</div>` +
          '</details>';
        }
      }

      if (regexRenderer && typeof regexRenderer.renderMessageWithRegex === 'function') {
        const charName = (card && card.data && card.data.name) || '';
        const userName = userDisplayName(card, session);
        const allowSameOrigin = Boolean(card && card.data && card.data.extensions && card.data.extensions.veyra_trusted);
        return thinkHtml + regexRenderer.renderMessageWithRegex(displayText, {
          scripts: collectRegexScripts(card),
          role: (msg && msg.role) || 'assistant',
          depth,
          charName,
          userName,
          allowSameOrigin,
          isStreaming: Boolean(isStreaming),
          renderMarkdown: mdRender,
          thSnapshot: isStreaming ? null : buildThSnapshot(card, session, index),
          cardId: (card && card.id) || '',
        });
      }
      return thinkHtml + mdRender(displayText);
    }

    try {
      state.activeCardId = localStorage.getItem('veyra_theater_card_id') || '';
    } catch (_) { /* 忽略 */ }

    function rememberCard(id) {
      state.activeCardId = id || '';
      try {
        if (id) localStorage.setItem('veyra_theater_card_id', id);
        else localStorage.removeItem('veyra_theater_card_id');
      } catch (_) { /* 忽略 */ }
    }

    function rememberSession(id) {
      try {
        if (id) localStorage.setItem('veyra_theater_session_id', id);
        else localStorage.removeItem('veyra_theater_session_id');
      } catch (_) { /* 忽略 */ }
    }

    function getSavedSessionId() {
      try {
        return localStorage.getItem('veyra_theater_session_id') || '';
      } catch (_) {
        return '';
      }
    }

    async function ensureLoaded() {
      const [cards, config, lorebooks, presets] = await Promise.all([
        storage().listCards(),
        storage().getConfig(),
        (typeof storage().listLorebooks === 'function'
          ? storage().listLorebooks({ includeDeleted: true })
          : Promise.resolve([])),
        (typeof storage().listPresets === 'function' ? storage().listPresets() : Promise.resolve([])),
      ]);
      state.cards = cards;
      state.config = config;
      state.lorebooks = Array.isArray(lorebooks) ? lorebooks : [];
      state.presets = Array.isArray(presets) ? presets : [];
      state.activePresetId = String((config && config.active_preset_id) || '');
      // 老卡补提取：已导入但还没对应世界书的内嵌 character_book，进剧场时自动补上
      await syncEmbeddedLorebooks(state.cards);
      if (stCompat) {
        stCompat.configureHost({
          lorebooks: state.lorebooks,
          // 手机离线：扩展的 generateRaw 走原生桥接，不依赖任何服务端接口
          completeFn: (offlineMode && T.offline && typeof T.offline.completeWithNative === 'function')
            ? (msgs, sampling) => T.offline.completeWithNative(storage(), msgs, sampling)
            : null,
          saveSessionFn: async (sess) => {
            const saved = await storage().saveSession(sess);
            state.activeSession = saved;
            return saved;
          },
          reloadChatFn: async () => {
            if (state.activeSession && state.activeSession.id) {
              state.activeSession = await storage().getSession(state.activeSession.id);
              const c = findCard(state.activeCardId) || state.cards[0];
              if (c) paintTheaterStage(c, state.activeSession);
            }
          },
        });
      }
    }

    /**
     * 把角色卡内嵌 character_book 提取成世界书（幂等）：
     * - 已存在 source_card_id === card.id 的记录（含软删除）就跳过；
     * - 并发调用排队，避免两个面板同时渲染把同一张卡提取两遍；
     * - 单张卡失败不影响其他卡。
     */
    let embedSyncPromise = null;
    async function syncEmbeddedLorebooks(cards) {
      if (embedSyncPromise) return embedSyncPromise;
      embedSyncPromise = (async () => {
        const engine = T.lorebook;
        if (!engine || typeof engine.extractCardLorebook !== 'function') return [];
        const list = Array.isArray(cards) ? cards : [];
        if (!list.length) return [];
        const pending = (typeof engine.findCardsNeedingExtraction === 'function')
          ? engine.findCardsNeedingExtraction(list, state.lorebooks || [])
          : [];
        const added = [];
        for (const card of pending) {
          const payload = engine.extractCardLorebook(card);
          if (!payload) continue;
          try {
            added.push(await storage().saveLorebook(payload));
          } catch (_) { /* 跳过失败的卡，下次再补 */ }
        }
        if (added.length) await reloadLorebooks();
        return added;
      })().finally(() => { embedSyncPromise = null; });
      return embedSyncPromise;
    }

    async function reloadLorebooks() {
      if (typeof storage().listLorebooks !== 'function') {
        state.lorebooks = [];
      } else {
        // 带上软删除：引擎靠它判断「这张卡的内嵌世界书已经被提取过」，避免重复注入
        state.lorebooks = await storage().listLorebooks({ includeDeleted: true });
      }
      if (stCompat) stCompat.configureHost({ lorebooks: state.lorebooks });
      return state.lorebooks;
    }

    function visibleLorebooks() {
      return (state.lorebooks || []).filter((b) => b && !b.deleted);
    }

    function lorebookCardName(book) {
      const ids = Array.isArray(book && book.character_ids) ? book.character_ids.map(String) : [];
      const sourceId = String((book && book.source_card_id) || '');
      const cardId = sourceId || ids[0] || '';
      const card = (state.cards || []).find((c) => c && c.id === cardId);
      return card ? String((card.data && card.data.name) || '角色') : '';
    }


    async function reloadPresets() {
      state.presets = (typeof storage().listPresets === 'function')
        ? (await storage().listPresets())
        : [];
      return state.presets;
    }

    function activePreset() {
      if (!state.activePresetId) return null;
      return (state.presets || []).find((p) => p && p.id === state.activePresetId) || null;
    }

    /** Capacitor 原生扩展安装器（只有 APK 里才有，浏览器预览为空）。 */
    function nativeExtInstaller() {
      const cap = (typeof window !== 'undefined') ? window.Capacitor : null;
      const plugins = cap && cap.Plugins ? cap.Plugins : null;
      return (plugins && plugins.NativeExtInstaller) || null;
    }

    /** 当前会话该用哪个马甲：会话显式 → 绑定当前卡 → 默认马甲 → null。 */
    function activePersonaFor(card, session) {
      const engine = T.persona;
      if (!engine || typeof engine.resolveActivePersona !== 'function') return null;
      const cfg = state.config || {};
      return engine.resolveActivePersona({
        personas: cfg.personas,
        defaultPersonaId: cfg.default_persona_id,
        sessionPersonaId: session && session.persona_id,
        cardId: card && card.id,
      });
    }

    /** 显示用的玩家名：马甲优先，回落剧场设置里的全局昵称。 */
    function userDisplayName(card, session) {
      const persona = activePersonaFor(card, session);
      const fallback = (state.config && state.config.user_name) || '你';
      if (persona && T.persona && typeof T.persona.personaDisplayName === 'function') {
        return T.persona.personaDisplayName(persona, fallback);
      }
      return fallback || '你';
    }

    function syncStContext(card, session, emitChatChanged) {
      if (!stCompat) return;
      const persona = activePersonaFor(card, session);
      stCompat.configureHost({
        persona: persona ? { name: persona.name, description: persona.description } : null,
      });
      stCompat.syncFromSession(session, card, state.cards, state.config);
      if (emitChatChanged && session) {
        stCompat.emit(stCompat.EVENT_TYPES.CHAT_CHANGED, session.id);
      }
    }

    function findCard(id) {
      return state.cards.find((c) => c.id === id) || null;
    }

    function makeGreetingMessages(card, initialVars) {
      const data = (card && card.data) || {};
      const first = String(data.first_mes || '').trim();
      const alts = Array.isArray(data.alternate_greetings)
        ? data.alternate_greetings.map((s) => String(s || '').trim()).filter(Boolean)
        : [];
      const swipes = [];
      if (first) swipes.push(first);
      for (const a of alts) swipes.push(a);
      if (!swipes.length) return [];
      const vars = (initialVars && typeof initialVars === 'object') ? initialVars : {};
      return [{
        id: `m_greet_${Date.now()}`,
        role: 'assistant',
        content: swipes[0],
        swipes,
        swipe_id: 0,
        is_greeting: true,
        variables: vars,
        created_at: Date.now(),
      }];
    }

    function createInitialSessionPayload(card, title) {
      const initVars = varUtils ? varUtils.extractInitialCardVariables(card) : {};
      return {
        card_id: card.id,
        title,
        chat_metadata: Object.keys(initVars).length ? { variables: initVars } : {},
        messages: makeGreetingMessages(card, initVars),
      };
    }

    /**
     * MVU 兜底：第 0 楼没有 stat_data，但卡绑定的世界书里有 [InitVar] 词条时，
     * 把初始状态补进第 0 楼的 variables/extra.variables 与 chat_metadata，再照常挂状态栏与脚本。
     * 已有 live 变量（chat_metadata.variables.stat_data 非空）时绝不覆盖，免得洗掉进度。
     */
    async function applyInitVarFallback(card, session) {
      const engine = T.lorebook;
      if (!engine || typeof engine.extractInitVarFromWorldbooks !== 'function') return session;
      const messages = (session && Array.isArray(session.messages)) ? session.messages : [];
      const floor0 = messages[0];
      if (!floor0 || floor0.role === 'user') return session;

      const vars0 = (floor0.variables && typeof floor0.variables === 'object') ? floor0.variables : {};
      const stat0 = vars0.stat_data;
      if (stat0 && typeof stat0 === 'object' && Object.keys(stat0).length) return session;

      let initVar = null;
      try {
        initVar = engine.extractInitVarFromWorldbooks(state.lorebooks, card);
      } catch (_) {
        initVar = null;
      }
      if (!initVar) return session;

      floor0.variables = Object.assign({}, vars0, { stat_data: initVar });
      const extra = (floor0.extra && typeof floor0.extra === 'object') ? floor0.extra : {};
      const extraVars = (extra.variables && typeof extra.variables === 'object') ? extra.variables : {};
      floor0.extra = Object.assign({}, extra, {
        variables: Object.assign({}, extraVars, { stat_data: initVar }),
      });

      const meta = (session.chat_metadata && typeof session.chat_metadata === 'object') ? session.chat_metadata : {};
      const metaVars = (meta.variables && typeof meta.variables === 'object') ? meta.variables : {};
      const liveStat = metaVars.stat_data;
      if (!liveStat || typeof liveStat !== 'object' || !Object.keys(liveStat).length) {
        session.chat_metadata = Object.assign({}, meta, {
          variables: Object.assign({}, metaVars, { stat_data: initVar }),
        });
      }

      try {
        return await storage().saveSession(session);
      } catch (_) {
        return session;
      }
    }

    async function openCardChat(cardId, forceNew) {
      const card = findCard(cardId);
      if (!card) return;
      rememberCard(card.id);
      const list = await storage().listSessions(card.id);
      state.sessions = list;

      if (!forceNew && list.length > 0) {
        const savedId = getSavedSessionId();
        const pick = list.find((s) => s.id === savedId) || list[0];
        state.activeSession = await storage().getSession(pick.id);
        // 老会话没有 stat_data 时用 [InitVar] 补一次
        state.activeSession = await applyInitVarFallback(card, state.activeSession);
        rememberSession(state.activeSession.id);
      } else {
        const title = `${card.data.name} · 剧场 ${list.length + 1}`;
        const created = await storage().saveSession(createInitialSessionPayload(card, title));
        state.activeSession = await applyInitVarFallback(card, created);
        rememberSession(state.activeSession.id);
        state.sessions = await storage().listSessions(card.id);
      }
      setPanel('theater-chat');
    }

    async function importCardFiles(files, onStatus) {
      const imported = [];
      for (const file of Array.from(files || [])) {
        const name = String(file.name || '').toLowerCase();
        try {
          let cardObj = null;
          if (name.endsWith('.png') || file.type === 'image/png') {
            const buf = await file.arrayBuffer();
            const avatarDataUrl = await parser.fileToResizedDataUrl(file, 512, 0.86);
            cardObj = parser.parsePngCard(buf, { avatarDataUrl });
          } else if (name.endsWith('.json') || file.type === 'application/json') {
            const text = await file.text();
            cardObj = parser.parseJsonCard(text);
          } else {
            throw new Error(`不支持的文件类型：${file.name}（请导入 PNG 或 JSON 角色卡）`);
          }
          const saved = await storage().saveCard(cardObj);
          imported.push(saved);
          // 导入即把内嵌 character_book 提取成世界书（幂等，已提取过会跳过）
          if (saved && saved.id) await syncEmbeddedLorebooks([saved]);
        } catch (err) {
          if (onStatus) onStatus(err.message || String(err), true);
        }
      }
      if (imported.length) {
        state.cards = await storage().listCards();
        if (onStatus) onStatus(`已导入 ${imported.length} 张角色卡`, false);
      }
      return imported;
    }

    // ── 视图 1：剧场对话 ────────────────────────────────────────────────────

    async function renderTheaterChat() {
      panelEl.classList.add('panel-theater-stage');
      panelEl.innerHTML = '<div class="th-loading">正在进入剧场…</div>';

      try {
        await ensureLoaded();
      } catch (err) {
        panelEl.innerHTML = `<div class="th-empty"><p>读取剧场数据失败：${esc(err.message)}</p></div>`;
        return;
      }

      if (!state.cards.length) {
        renderEmptyTheater();
        return;
      }

      let card = findCard(state.activeCardId) || state.cards[0];
      rememberCard(card.id);
      state.sessions = await storage().listSessions(card.id);

      if (!state.activeSession || state.activeSession.card_id !== card.id) {
        if (state.sessions.length > 0) {
          const savedId = getSavedSessionId();
          const pick = state.sessions.find((s) => s.id === savedId) || state.sessions[0];
          state.activeSession = await storage().getSession(pick.id);
        } else {
          state.activeSession = await storage().saveSession(
            createInitialSessionPayload(card, `${card.data.name} · 剧场 1`)
          );
          state.sessions = await storage().listSessions(card.id);
        }
        rememberSession(state.activeSession.id);
      }

      // 每次进剧场都补一次：第 0 楼已有 stat_data 会立刻返回，不会动玩家的实时进度
      state.activeSession = await applyInitVarFallback(card, state.activeSession);

      // 严格顺序：st-compat-shim（静态脚本，早已挂载）→ 本地 jQuery → 第三方剧场扩展。
      // 必须在画消息之前挂好：状态栏 iframe 要用加载器缓存的那份源码做内联注入。
      await ensureTheaterJQuery();
      // 状态栏 / MVU 脚本可能在任何位置用到 Vue：每次进剧场都确保源码已缓存（只读一次）
      await ensureTheaterVue();
      await ensureTheaterYaml();
      paintTheaterStage(card, state.activeSession);
      syncStContext(card, state.activeSession, true);
      if (extLoader) {
        // 离线端也走扩展加载器（从 IndexedDB 缓存用 Blob URL import）
        extLoader.bootOnce({ offlineMode: Boolean(offlineMode) });
      }
    }

    function renderEmptyTheater() {
      panelEl.innerHTML =
        '<div class="th-empty">' +
          '<div class="th-empty-card">' +
            '<div class="th-empty-icon">🎭</div>' +
            '<h2>欢迎来到剧场模式</h2>' +
            '<p>纯粹的虚拟角色扮演空间。零现实工具注入、零桌宠打扰，与伙伴主记忆完全隔离。</p>' +
            '<div class="th-empty-actions">' +
              '<button type="button" class="primary" id="thQuickImport">导入酒馆 PNG / JSON 角色卡</button>' +
              '<button type="button" id="thGoCards">前往角色卡库 / 新建角色</button>' +
            '</div>' +
            '<input type="file" id="thQuickFile" accept=".png,.json,image/png,application/json" multiple hidden />' +
            '<p class="status" id="thEmptyStatus"></p>' +
          '</div>' +
        '</div>';

      const fileIn = document.getElementById('thQuickFile');
      const statusEl = document.getElementById('thEmptyStatus');
      document.getElementById('thQuickImport').onclick = () => fileIn.click();
      document.getElementById('thGoCards').onclick = () => setPanel('theater-cards');
      fileIn.onchange = async () => {
        if (!fileIn.files || !fileIn.files.length) return;
        const imported = await importCardFiles(fileIn.files, (msg, isErr) => {
          statusEl.textContent = msg;
          statusEl.className = 'status' + (isErr ? ' err' : ' ok');
        });
        fileIn.value = '';
        if (imported.length) {
          await openCardChat(imported[0].id, true);
        }
      };
    }

    /**
     * 「⋯」菜单的落点：桌面端贴着顶栏，手机端挂到 <body>。
     * 原因：.th-topbar 带 backdrop-filter，会创建 fixed 定位的包含块，
     * 抽屉留在里面就会以顶栏为基准定位于屏幕外（贴不到底部）。
     */
    function placeSheetForViewport(panel) {
      if (typeof document === 'undefined' || !document.body) return;
      const actions = document.getElementById('thTopActions');
      const mask = document.getElementById('thSheetMask');
      const scope = panel || document.getElementById('panel');
      const topbar = scope ? scope.querySelector('.th-topbar') : null;
      const moreBtn = document.getElementById('thMoreToggle');
      const mobile = (typeof window !== 'undefined' && typeof window.matchMedia === 'function')
        && window.matchMedia('(max-width: 680px)').matches;

      if (mask && mask.parentNode !== document.body) document.body.appendChild(mask);
      if (!actions) return;
      if (mobile) {
        if (actions.parentNode !== document.body) document.body.appendChild(actions);
      } else if (topbar) {
        if (actions.parentNode !== topbar) {
          const before = (moreBtn && moreBtn.parentNode === topbar) ? moreBtn : null;
          topbar.insertBefore(actions, before);
        }
      }
    }

    /** 关掉「⋯」抽屉（手机端是底部抽屉，桌面端是顶栏下拉）。 */
    function closeTheaterSheet() {
      if (typeof document === 'undefined') return;
      const actions = document.getElementById('thTopActions');
      const mask = document.getElementById('thSheetMask');
      const moreBtn = document.getElementById('thMoreToggle');
      if (actions) actions.classList.remove('is-open');
      if (mask) mask.hidden = true;
      if (moreBtn) moreBtn.setAttribute('aria-expanded', 'false');
      if (document.body) document.body.classList.remove('sheet-open');
    }

    /** 切面板/销毁时连带清理：抽屉可能挂在 body 上，不清会留在新面板上面。 */
    function disposeTheaterSheet() {
      closeTheaterSheet();
      if (typeof document === 'undefined') return;
      ['thTopActions', 'thSheetMask'].forEach((id) => {
        const el = document.getElementById(id);
        if (el && el.parentNode === document.body) el.remove();
      });
    }

    function paintTheaterStage(card, session) {
      const charName = (card.data && card.data.name) || '角色';
      const userName = userDisplayName(card, session);
      const avatarHtml = card.avatar_data_url
        ? `<img class="th-avatar-img" src="${card.avatar_data_url}" alt="${esc(charName)}" />`
        : `<span class="th-avatar-fallback">${esc(charName.slice(0, 1))}</span>`;

      const sessionOpts = state.sessions
        .map((s) => `<option value="${esc(s.id)}"${s.id === session.id ? ' selected' : ''}>${esc(s.title)}（${s.message_count} 条）</option>`)
        .join('');

      const bgStyle = session.bg_data_url
        ? ` style="--th-bg-img: url('${session.bg_data_url}')"`
        : '';

      // 手机 App 注入的原生桥：离线页能「连回电脑」，电脑页能「切到手机离线剧场」
      const androidNet = (typeof window !== 'undefined' && window.VeyraAndroidNet) ? window.VeyraAndroidNet : null;
      const canGoPc = Boolean(offlineMode && androidNet && typeof androidNet.openPcEndpoint === 'function');

      const cardScripts = varUtils ? varUtils.parseTavernHelperExtension(card).scripts : [];
      const reloadScriptBtn = cardScripts.length
        ? `<button type="button" class="th-btn-sm" id="thReloadScripts" title="重新加载角色卡内嵌脚本（共 ${cardScripts.length} 条）">重载脚本</button>`
        : '';

      // 顶栏紧凑的预设选择器（空 = 默认无预设）
      const presetOpts = ['<option value="">默认无预设</option>']
        .concat((state.presets || []).map((p) => (
          `<option value="${esc(p.id)}"${p.id === state.activePresetId ? ' selected' : ''}>${esc(p.name || '未命名预设')}</option>`
        )))
        .join('');

      // 顶栏马甲切换（没有马甲就不显示）
      const personaEngine = T.persona;
      const personaList = (personaEngine && typeof personaEngine.listPersonas === 'function')
        ? personaEngine.listPersonas((state.config && state.config.personas) || [])
        : [];
      const autoPersonaName = userDisplayName(card, session);
      const personaSelectHtml = personaList.length
        ? '<select class="th-session-select" id="thPersonaSelect" title="切换当前会话的玩家马甲">' +
            [`<option value="">跟随自动（${esc(autoPersonaName)}）</option>`]
              .concat(personaList.map((p) => (
                `<option value="${esc(p.id)}"${String(session.persona_id || '') === p.id ? ' selected' : ''}>${esc(p.name)}</option>`
              )))
              .join('') +
          '</select>'
        : '';

      // 上一次重绘遗留在 body 上的抽屉/遮罩先清掉，避免越堆越多
      ['thTopActions', 'thSheetMask'].forEach((id) => {
        const stale = document.getElementById(id);
        if (stale && stale.parentNode === document.body) stale.remove();
      });

      panelEl.innerHTML =
        `<div class="th-stage${session.bg_data_url ? ' has-bg' : ''}" id="thStage"${bgStyle}>` +
          '<div class="th-bg-scrim" aria-hidden="true"></div>' +
          '<div class="th-topbar">' +
            // 手机端把侧栏汉堡键并进剧场顶栏，外层顶栏整条收起后仍是单层
            (offlineMode
              ? ''
              : '<button type="button" class="th-rail-toggle" id="thRailToggle" aria-label="展开侧边栏" title="展开侧边栏">☰</button>') +
            '<div class="th-char-head">' +
              `<div class="th-avatar">${avatarHtml}</div>` +
              '<div class="th-char-meta">' +
                `<div class="th-char-name">${esc(charName)}</div>` +
                '<div class="th-char-sub">独立剧场 · 零工具 · 记忆隔离</div>' +
              '</div>' +
            '</div>' +
            '<div class="th-topbar-actions" id="thTopActions">' +
              '<div class="th-sheet-handle" aria-hidden="true"></div>' +
              '<div class="th-sheet-group th-sheet-selects">' +
                '<label class="th-sheet-row"><span class="th-sheet-label">预设</span>' +
                  `<select class="th-session-select" id="thPresetSelect" title="酒馆预设（采样参数与提示词顺序）">${presetOpts}</select>` +
                '</label>' +
                (personaSelectHtml
                  ? '<label class="th-sheet-row"><span class="th-sheet-label">马甲</span>' + personaSelectHtml + '</label>'
                  : '') +
                '<label class="th-sheet-row"><span class="th-sheet-label">存档</span>' +
                  `<select class="th-session-select" id="thSessionSelect" title="切换剧场存档">${sessionOpts}</select>` +
                '</label>' +
              '</div>' +
              '<div class="th-sheet-grid">' +
                '<button type="button" class="th-btn-sm" id="thNewSession" title="开启新剧本">新剧本</button>' +
                reloadScriptBtn +
                '<button type="button" class="th-btn-sm" id="thBgBtn" title="设置或清除聊天背景图">背景</button>' +
                `<button type="button" class="th-btn-sm" id="thBgClear"${session.bg_data_url ? '' : ' hidden'}>清除背景</button>` +
                '<button type="button" class="th-btn-sm" id="thSwitchCard">换角色</button>' +
              '</div>' +
              '<div class="th-sheet-grid2">' +
                '<button type="button" class="th-btn-sm" id="thImportJsonl">导入 .jsonl</button>' +
                '<button type="button" class="th-btn-sm" id="thExportJsonl">导出 .jsonl</button>' +
              '</div>' +
              (canGoPc
                ? '<button type="button" class="th-btn-sm th-sheet-connect" id="thGoPc">连回电脑 / 伙伴模式</button>'
                : '') +
              '<div class="th-sheet-danger">' +
                '<button type="button" class="th-btn-sm th-more-del" id="thDelSessionMenu">删除当前存档</button>' +
              '</div>' +
              '<input type="file" id="thBgFile" accept="image/png,image/jpeg,image/webp" hidden />' +
              '<input type="file" id="thJsonlFile" accept=".jsonl,application/jsonl,text/plain" hidden />' +
            '</div>' +
            '<button type="button" class="th-btn-sm th-more-toggle" id="thMoreToggle" aria-expanded="false" aria-label="剧场操作">⋯</button>' +
          '</div>' +
          '<div class="th-sheet-mask" id="thSheetMask" hidden></div>' +
          '<div class="th-log" id="thLog"></div>' +
          '<div class="th-composer-wrap">' +
            '<div class="th-composer">' +
              '<textarea id="send_textarea" rows="1" placeholder="输入台词或动作（*动作*）…"></textarea>' +
              '<button type="button" class="th-send primary" id="thSend">发送</button>' +
            '</div>' +
            '<div class="th-composer-hint">' +
              '<span id="thStreamStatus">Enter 发送 · Shift+Enter 换行</span>' +
              '<button type="button" class="th-link-btn" id="thDelSession">删除当前存档</button>' +
            '</div>' +
          '</div>' +
        '</div>';

      const topActions = document.getElementById('thTopActions');
      if (topActions) {
        const sheetGrid = topActions.querySelector('.th-sheet-grid');
        if (persistentExtMenu && sheetGrid) sheetGrid.appendChild(persistentExtMenu);
        else if (persistentExtMenu) topActions.appendChild(persistentExtMenu);
      }
      // 扩展的高频图标位放顶栏（手机端不用每次点开抽屉），桌面端同样是一枚紧凑按钮
      if (persistentTopHolder) {
        const topbar = panelEl.querySelector('.th-topbar');
        const moreBtn = document.getElementById('thMoreToggle');
        if (topbar && moreBtn && moreBtn.parentNode === topbar) {
          topbar.insertBefore(persistentTopHolder, moreBtn);
        } else if (topActions) {
          topActions.appendChild(persistentTopHolder);
        }
      }

      // 手机端把抽屉/遮罩挪到 body（顶栏的 backdrop-filter 会把 fixed 困在里面）
      placeSheetForViewport(panelEl);

      renderMessages(card, session, { charName, userName });
      bindStageEvents(card, session);
      if (runnerMgr) {
        const snap = buildThSnapshot(card, session, Math.max(0, (session.messages || []).length - 1));
        runnerMgr.mountForSession(card, session, snap, false);
      }
      if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
        regexRenderer.broadcastToIframes(
          'chat_id_changed',
          session.id,
          buildThSnapshot(card, session, Math.max(0, (session.messages || []).length - 1))
        );
      }
    }

    function renderMessages(card, session, vars) {
      const logEl = document.getElementById('thLog');
      if (!logEl) return;
      const msgs = Array.isArray(session.messages) ? session.messages : [];
      if (!msgs.length) {
        logEl.innerHTML = '<div class="th-log-empty">发送第一句话，开启这段剧场故事…</div>';
        return;
      }

      const charName = vars.charName;
      const userName = vars.userName;
      const html = msgs.map((msg, idx) => {
        const isUser = msg.role === 'user';
        const swipes = Array.isArray(msg.swipes) && msg.swipes.length ? msg.swipes : null;
        const swipeIdx = swipes ? Math.max(0, Math.min(swipes.length - 1, Number(msg.swipe_id) || 0)) : 0;
        const rawText = swipes ? swipes[swipeIdx] : (msg.content || '');
        const expanded = pipeline.replaceMacros(rawText, { charName, userName });
        const isRaw = state.rawViewIds.has(msg.id);
        const editHint = isUser ? 'Ctrl/⌘+Enter 保存并重新生成 · Esc 取消' : 'Ctrl/⌘+Enter 保存 · Esc 取消';
        const bodyHtml = state.editingMsgId === msg.id
          ? '<div class="th-edit-box">' +
              `<textarea class="th-edit-area" data-edit-id="${esc(msg.id)}" rows="4" spellcheck="false">${esc(rawText)}</textarea>` +
              '<div class="th-edit-actions">' +
                '<button type="button" class="th-edit-btn is-ghost" data-act="cancel-edit">取消</button>' +
                (isUser
                  ? `<button type="button" class="th-edit-btn is-ghost" data-act="save-edit" data-idx="${idx}">仅保存</button>` +
                    `<button type="button" class="th-edit-btn is-primary" data-act="save-regen-edit" data-idx="${idx}">保存并重新生成</button>`
                  : `<button type="button" class="th-edit-btn is-primary" data-act="save-edit" data-idx="${idx}">保存</button>`) +
              '</div>' +
              `<div class="th-edit-hint">${editHint}</div>` +
            '</div>'
          : `<div class="th-bubble-body">${renderBubbleHtml(expanded, { card, session, msg, index: idx, isStreaming: false })}</div>`;

        const swipeHtml = (!isUser && swipes && swipes.length > 1)
          ? `<span class="th-swipe-ctrl"><button type="button" data-act="swipe-prev" data-idx="${idx}" title="上一版">‹</button><span>${swipeIdx + 1}/${swipes.length}</span><button type="button" data-act="swipe-next" data-idx="${idx}" title="下一版">›</button></span>`
          : '';

        const regenBtn = (!isUser && !msg.is_greeting)
          ? `<button type="button" data-act="regen" data-idx="${idx}" title="重新生成并保留原候选">重生成</button>`
          : '';

        return (
          `<div class="th-row ${isUser ? 'is-user' : 'is-char'}" data-msg-id="${esc(msg.id)}" data-idx="${idx}">` +
            `<div class="th-row-speaker">${esc(isUser ? userName : charName)}</div>` +
            `<div class="th-bubble">${bodyHtml}</div>` +
            '<div class="th-msg-bar">' +
              swipeHtml +
              `<button type="button" data-act="toggle-raw" data-idx="${idx}" title="在原文与渲染视图间切换">${isRaw ? '渲染' : '原文'}</button>` +
              `<button type="button" data-act="edit" data-idx="${idx}">编辑</button>` +
              regenBtn +
              `<button type="button" data-act="branch" data-idx="${idx}" title="从这一层分叉出新存档">分支</button>` +
              `<button type="button" data-act="rewind" data-idx="${idx}" title="回溯到此层并删除后续楼层">回溯</button>` +
            '</div>' +
          '</div>'
        );
      }).join('');

      logEl.innerHTML = html;
      logEl.scrollTop = logEl.scrollHeight;
    }

    function bindStageEvents(card, session) {
      const charName = (card.data && card.data.name) || '角色';
      const userName = userDisplayName(card, session);
      const logEl = document.getElementById('thLog');
      const inputEl = document.getElementById('send_textarea');
      const sendBtn = document.getElementById('thSend');
      const statusEl = document.getElementById('thStreamStatus');
      const selectEl = document.getElementById('thSessionSelect');
      const bgFile = document.getElementById('thBgFile');

      // 顶栏预设切换：只改配置里的 active_preset_id，下一次生成就用新预设
      const presetSelectEl = document.getElementById('thPresetSelect');
      if (presetSelectEl) {
        presetSelectEl.onchange = async () => {
          state.activePresetId = String(presetSelectEl.value || '');
          try {
            const saved = await storage().saveConfig({ active_preset_id: state.activePresetId });
            state.config = saved || state.config;
          } catch (err) {
            if (statusEl) statusEl.textContent = `预设保存失败：${err.message || err}`;
          }
        };
      }

      // 顶栏马甲切换：写进会话（persona_id），立刻刷新 {{user}} 显示与提示词注入
      const personaSelectEl = document.getElementById('thPersonaSelect');
      if (personaSelectEl) {
        personaSelectEl.onchange = async () => {
          session.persona_id = String(personaSelectEl.value || '');
          state.activeSession = await storage().saveSession(session);
          session = state.activeSession;
          syncStContext(card, session, false);
          paintTheaterStage(card, session);
        };
      }

      function updateSendBtn() {
        if (!sendBtn) return;
        if (state.streaming) {
          sendBtn.textContent = '停止';
          sendBtn.classList.add('is-stop');
        } else {
          sendBtn.textContent = '发送';
          sendBtn.classList.remove('is-stop');
        }
      }

      async function runGeneration(targetMsgIndex) {
        if (state.streaming) return;
        const genType = typeof targetMsgIndex === 'number' ? 'regenerate' : 'normal';
        syncStContext(card, session, false);

        // 在发起生成前按 loading_order 执行已启用扩展的 generate_interceptor
        if (stCompat && extLoader && !offlineMode) {
          const interceptors = extLoader.getEnabledInterceptors();
          if (interceptors.length) {
            const interceptRes = await stCompat.runGenerateInterceptors(interceptors, genType);
            if (interceptRes && interceptRes.aborted) {
              if (statusEl) statusEl.textContent = '已由剧场扩展中止本次生成';
              return;
            }
          }
        }

        state.streaming = true;
        updateSendBtn();
        if (statusEl) statusEl.textContent = `${charName} 正在演绎…`;
        if (stCompat) stCompat.emit(stCompat.EVENT_TYPES.GENERATION_STARTED, genType, {}, false);
        if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
          regexRenderer.broadcastToIframes(
            'generation_started',
            [genType, {}, false],
            buildThSnapshot(card, session, Math.max(0, (session.messages || []).length - 1))
          );
        }

        // 构造用于请求的临时历史（如果 targetMsgIndex 是已有楼层重生成，则截断到其之前）
        const historyBefore = typeof targetMsgIndex === 'number'
          ? session.messages.slice(0, targetMsgIndex)
          : session.messages.slice();

        const req = pipeline.buildTheaterRequest({
          card,
          session: { ...session, messages: historyBefore },
          settings: state.config || {},
          userPersona: (function () {
            const persona = activePersonaFor(card, session);
            return persona ? { name: persona.name, description: persona.description } : undefined;
          })(),
          lorebooks: state.lorebooks,
          preset: activePreset(),
          extensionPrompts: stCompat ? stCompat.getExtensionPrompts() : [],
        });

        let targetMsg = null;
        if (typeof targetMsgIndex === 'number') {
          targetMsg = session.messages[targetMsgIndex];
          if (!Array.isArray(targetMsg.swipes)) {
            targetMsg.swipes = [targetMsg.content || ''];
          }
          targetMsg.swipes.push('');
          targetMsg.swipe_id = targetMsg.swipes.length - 1;
          targetMsg.content = '';
        } else {
          targetMsg = {
            id: `m_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
            role: 'assistant',
            content: '',
            swipes: [''],
            swipe_id: 0,
            created_at: Date.now(),
          };
          session.messages.push(targetMsg);
        }

        renderMessages(card, session, { charName, userName });
        const bubbleBody = logEl.querySelector(`.th-row[data-msg-id="${targetMsg.id}"] .th-bubble-body`);

        const rid = `th_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        state.activeRequestId = rid;

        await transport().stream({
          messages: req.messages,
          sampling: req.sampling,
          requestId: rid,
          onDelta(_piece, full) {
            targetMsg.content = full;
            if (Array.isArray(targetMsg.swipes)) {
              targetMsg.swipes[targetMsg.swipe_id] = full;
            }
            if (bubbleBody) {
              const expanded = pipeline.replaceMacros(full, { charName, userName });
              const curIdx = session.messages.indexOf(targetMsg);
              bubbleBody.innerHTML = renderBubbleHtml(expanded, {
                card,
                session,
                msg: targetMsg,
                index: curIdx >= 0 ? curIdx : session.messages.length - 1,
                isStreaming: true,
              });
              logEl.scrollTop = logEl.scrollHeight;
            }
          },
          onReasoning(_piece, fullReasoning) {
            // 思考过程单独存，气泡里折叠展示，不拼进正文
            targetMsg.reasoning = fullReasoning;
            if (bubbleBody) {
              const expanded = pipeline.replaceMacros(targetMsg.content || '', { charName, userName });
              const curIdx = session.messages.indexOf(targetMsg);
              bubbleBody.innerHTML = renderBubbleHtml(expanded, {
                card,
                session,
                msg: targetMsg,
                index: curIdx >= 0 ? curIdx : session.messages.length - 1,
                isStreaming: true,
              });
            }
          },
          async onDone(finalText, aborted, finalReasoning) {
            state.streaming = false;
            state.activeRequestId = '';
            updateSendBtn();
            targetMsg.content = finalText;
            if (finalReasoning) targetMsg.reasoning = finalReasoning;
            if (Array.isArray(targetMsg.swipes)) {
              targetMsg.swipes[targetMsg.swipe_id] = finalText;
            }
            // 若完全为空且被中断，移除空候选
            if (!finalText && typeof targetMsgIndex !== 'number') {
              session.messages.pop();
            } else if (varUtils) {
              const floorIdx = session.messages.indexOf(targetMsg);
              const prevVars = getFloorVariablesBefore(session, floorIdx >= 0 ? floorIdx : session.messages.length);
              const updated = varUtils.applyUpdateVariableBlock(prevVars, finalText);
              targetMsg.variables = updated.variables;
              if (!session.chat_metadata || typeof session.chat_metadata !== 'object') {
                session.chat_metadata = {};
              }
              session.chat_metadata.variables = updated.variables;
            }
            state.activeSession = await storage().saveSession(session);
            session = state.activeSession;
            state.sessions = await storage().listSessions(card.id);
            renderMessages(card, session, { charName, userName });
            syncStContext(card, session, false);
            if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
              const snap = buildThSnapshot(card, session, session.messages.length - 1);
              regexRenderer.broadcastToIframes('message_received', session.messages.length - 1, snap);
              regexRenderer.broadcastToIframes('generation_ended', session.messages.length, snap);
              regexRenderer.broadcastToIframes(
                'variable_updated',
                (session.chat_metadata && session.chat_metadata.variables) || {},
                snap
              );
            }
            if (stCompat) {
              const msgIdx = Math.max(0, session.messages.length - 1);
              stCompat.emit(stCompat.EVENT_TYPES.CHARACTER_MESSAGE_RENDERED, msgIdx);
              stCompat.emit(stCompat.EVENT_TYPES.GENERATION_ENDED, session.messages.length);
            }
            if (statusEl) {
              statusEl.textContent = aborted ? '已停止生成' : 'Enter 发送 · Shift+Enter 换行';
            }
          },
          async onError(err) {
            state.streaming = false;
            state.activeRequestId = '';
            updateSendBtn();
            if (!targetMsg.content && typeof targetMsgIndex !== 'number') {
              session.messages.pop();
            }
            renderMessages(card, session, { charName, userName });
            if (statusEl) statusEl.textContent = `生成失败：${err.message || err}`;
          },
        });
      }

      async function handleSend() {
        if (state.streaming) {
          if (state.activeRequestId) await transport().abort(state.activeRequestId);
          return;
        }
        const text = (inputEl.value || '').trim();
        if (!text) return;
        inputEl.value = '';
        inputEl.style.height = '';
        session.messages.push({
          id: `m_${Date.now()}_u`,
          role: 'user',
          content: text,
          created_at: Date.now(),
        });
        state.activeSession = await storage().saveSession(session);
        session = state.activeSession;
        renderMessages(card, session, { charName, userName });
        syncStContext(card, session, false);
        if (stCompat) {
          const uIdx = Math.max(0, session.messages.length - 1);
          stCompat.emit(stCompat.EVENT_TYPES.MESSAGE_SENT, uIdx);
          stCompat.emit(stCompat.EVENT_TYPES.USER_MESSAGE_RENDERED, uIdx);
        }
        await runGeneration(null);
      }

      sendBtn.onclick = handleSend;
      inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
          e.preventDefault();
          handleSend();
        }
      });

      // 注册沙盒 iframe 的 TavernHelper 变量写回与 triggerSlash 父页面回调
      if (regexRenderer && typeof regexRenderer.setIframeBridgeHandlers === 'function') {
        regexRenderer.setIframeBridgeHandlers({
          // 脚本侧 replaceWorldbook / setLorebookEntries 发过来：按名字找到世界书，写回词条并落盘
          async onWorldbookReplace(name, entries) {
            const bookName = String(name || '').trim();
            if (!bookName || !Array.isArray(entries)) return;
            const books = Array.isArray(state.lorebooks) ? state.lorebooks : [];
            const book = books.find((b) => b && !b.deleted && String(b.name || '').trim() === bookName);
            if (!book) return;
            const nextEntries = entries.map((item, index) => {
              const src = (item && typeof item === 'object') ? item : {};
              const name2 = String(src.comment || src.name || '').trim();
              // 按标题（无标题时按下标）对齐到本地词条，只同步脚本关心的三个字段
              const existing = book.entries && book.entries.find
                ? book.entries.find((e, i) => (name2
                  ? String((e && (e.comment || e.name)) || '').trim() === name2
                  : i === index))
                : null;
              const merged = Object.assign({}, existing || {}, src, { uid: (existing && existing.uid) || src.uid || index + 1 });
              if (typeof src.enabled === 'boolean') merged.enabled = src.enabled;
              if (typeof src.content === 'string') merged.content = src.content;
              if (Array.isArray(src.keys)) merged.keys = src.keys.slice();
              return merged;
            });
            try {
              const saved = await storage().saveLorebook(Object.assign({}, book, { entries: nextEntries }));
              state.lorebooks = (await storage().listLorebooks()) || state.lorebooks;
              // 广播最新快照，其它状态栏 iframe 也跟着刷新
              if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
                const snap = buildThSnapshot(card, session, Math.max(0, (session.messages || []).length - 1));
                regexRenderer.broadcastToIframes({ type: 'snapshot', snapshot: snap });
              }
              if (statusEl) statusEl.textContent = `世界书「${bookName}」已更新`;
              return saved;
            } catch (err) {
              if (statusEl) statusEl.textContent = `世界书更新失败：${err && err.message ? err.message : err}`;
              throw err;
            }
          },
          async onVarsUpdate(data) {
            if (!session) return;
            const opt = (data && data.option && typeof data.option === 'object') ? data.option : { type: 'chat' };
            const scope = String(opt.type || 'chat').toLowerCase();
            if (!session.chat_metadata || typeof session.chat_metadata !== 'object') session.chat_metadata = {};
            const mode = data.mode === 'assign' ? 'assign' : 'replace';
            const applyPatch = (cur) => (mode === 'assign' && varUtils
              ? varUtils.mergeDeep(varUtils.cloneDeep(cur || {}), data.vars || {})
              : (varUtils ? varUtils.cloneDeep(data.vars || {}) : Object.assign({}, data.vars || {})));

            if (scope === 'message') {
              const rawId = opt.message_id;
              const n = Number(rawId);
              const idx = Number.isFinite(n)
                ? (n < 0 ? Math.max(0, session.messages.length + n) : Math.max(0, Math.min(session.messages.length - 1, Math.floor(n))))
                : Math.max(0, session.messages.length - 1);
              const target = session.messages[idx];
              if (target) {
                const nextVars = applyPatch(target.variables);
                const mirror = varUtils ? varUtils.cloneDeep(nextVars) : Object.assign({}, nextVars);
                target.variables = nextVars;
                // 酒馆助手有一半实现从 extra.variables 读，两份都写，MVU 才不会「开场状态尚未建立」
                if (!target.extra || typeof target.extra !== 'object') target.extra = {};
                target.extra.variables = varUtils ? varUtils.cloneDeep(mirror) : Object.assign({}, mirror);
                // 第 0 楼是 MVU 的初始状态楼层：同时同步聊天级变量（最新楼层沿用老行为）
                if (idx === 0 || idx === session.messages.length - 1) {
                  session.chat_metadata.variables = mirror;
                }
              }
            } else {
              session.chat_metadata.variables = applyPatch(session.chat_metadata.variables);
            }
            state.activeSession = await storage().saveSession(session);
            session = state.activeSession;
            syncStContext(card, session, false);
            regexRenderer.broadcastToIframes(
              'variable_updated',
              session.chat_metadata.variables || {},
              buildThSnapshot(card, session, session.messages.length - 1)
            );
          },
          async onTriggerSlash(command) {
            const cmd = String(command || '').trim();
            if (!cmd) return;
            const sendMatch = cmd.match(/^\/send\s+([\s\S]+)$/i);
            if (sendMatch) {
              inputEl.value = sendMatch[1].trim();
              await handleSend();
              return;
            }
            const setMatch = cmd.match(/^\/setinput\s+([\s\S]*)$/i);
            if (setMatch) {
              inputEl.value = setMatch[1];
              inputEl.dispatchEvent(new Event('input', { bubbles: true }));
              inputEl.focus();
              return;
            }
            const echoMatch = cmd.match(/^\/echo\s+([\s\S]+)$/i);
            if (echoMatch && statusEl) {
              statusEl.textContent = echoMatch[1].trim();
            }
          },
          onScriptError(errData) {
            if (runnerMgr && errData && errData.scriptId) {
              runnerMgr.recordError(errData.scriptId, errData.error || '脚本运行异常');
            }
            if (statusEl && errData && errData.error) {
              statusEl.textContent = `脚本异常（${errData.scriptName || errData.scriptId || ''}）：${String(errData.error).slice(0, 80)}`;
            }
          },
          async onSetChatMessages(data) {
            if (!session || !Array.isArray(data && data.messages)) return;
            for (const u of data.messages) {
              if (!u || typeof u !== 'object') continue;
              const n = Number(u.message_id);
              const idx = Number.isFinite(n)
                ? (n < 0 ? Math.max(0, session.messages.length + n) : Math.max(0, Math.min(session.messages.length - 1, Math.floor(n))))
                : Math.max(0, session.messages.length - 1);
              const m = session.messages[idx];
              if (!m) continue;
              if (typeof u.message === 'string') {
                m.content = u.message;
                if (Array.isArray(m.swipes) && m.swipes.length) {
                  m.swipes[Number(m.swipe_id) || 0] = u.message;
                }
              }
              if (u.data && typeof u.data === 'object') {
                m.variables = varUtils ? varUtils.cloneDeep(u.data) : Object.assign({}, u.data);
                if (idx === session.messages.length - 1) {
                  if (!session.chat_metadata || typeof session.chat_metadata !== 'object') session.chat_metadata = {};
                  session.chat_metadata.variables = varUtils ? varUtils.cloneDeep(u.data) : Object.assign({}, u.data);
                }
              }
            }
            state.activeSession = await storage().saveSession(session);
            session = state.activeSession;
            syncStContext(card, session, false);
            if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
              regexRenderer.broadcastToIframes(
                'message_updated',
                session.messages.length - 1,
                buildThSnapshot(card, session, session.messages.length - 1)
              );
            }
          },
          onInjectPrompts(data) {
            if (!stCompat || !data) return;
            const ctx = stCompat.getContext();
            if (data.action === 'uninject' && Array.isArray(data.ids)) {
              for (const id of data.ids) ctx.setExtensionPrompt(String(id), '');
            } else if (data.action === 'inject' && Array.isArray(data.prompts)) {
              for (const p of data.prompts) {
                if (!p || !p.id) continue;
                const pos = p.position === 'before_prompt' ? 2 : (p.position === 'in_prompt' ? 0 : 1);
                const role = p.role === 'user' ? 1 : (p.role === 'assistant' ? 2 : 0);
                ctx.setExtensionPrompt(String(p.id), String(p.content || ''), pos, Number(p.depth) || 0, Boolean(p.should_scan), role);
              }
            }
          },
        });
      }

      const reloadScBtn = document.getElementById('thReloadScripts');
      if (reloadScBtn && runnerMgr) {
        reloadScBtn.onclick = () => {
          const snap = buildThSnapshot(card, session, Math.max(0, (session.messages || []).length - 1));
          const n = runnerMgr.mountForSession(card, session, snap, true);
          if (statusEl) statusEl.textContent = `已重新加载 ${n} 条角色卡内嵌脚本`;
        };
      }
      inputEl.addEventListener('input', () => {
        inputEl.style.height = 'auto';
        inputEl.style.height = Math.min(140, inputEl.scrollHeight) + 'px';
      });

      selectEl.onchange = async () => {
        const picked = await storage().getSession(selectEl.value);
        // 切到老存档时也补一次 [InitVar]，保证状态栏有初始数据
        state.activeSession = await applyInitVarFallback(card, picked);
        rememberSession(state.activeSession.id);
        paintTheaterStage(card, state.activeSession);
        syncStContext(card, state.activeSession, true);
      };

      document.getElementById('thNewSession').onclick = () => openCardChat(card.id, true);
      const goPcBtn = document.getElementById('thGoPc');
      if (goPcBtn) {
        goPcBtn.onclick = () => {
          try {
            window.VeyraAndroidNet.openPcEndpoint();
          } catch (_) { /* 非 Android 环境忽略 */ }
        };
      }
      document.getElementById('thSwitchCard').onclick = () => setPanel('theater-cards');
      document.getElementById('thBgBtn').onclick = () => bgFile.click();
      bgFile.onchange = async () => {
        const f = bgFile.files && bgFile.files[0];
        if (!f) return;
        const dataUrl = await parser.fileToResizedDataUrl(f, 1600, 0.84);
        session.bg_data_url = dataUrl;
        state.activeSession = await storage().saveSession(session);
        bgFile.value = '';
        paintTheaterStage(card, state.activeSession);
      };
      document.getElementById('thBgClear').onclick = async () => {
        session.bg_data_url = '';
        state.activeSession = await storage().saveSession(session);
        paintTheaterStage(card, state.activeSession);
      };
      const deleteCurrentSession = async () => {
        const ok = confirmDialog
          ? await confirmDialog('确定删除当前剧场存档吗？不会影响角色卡和伙伴记忆。')
          : window.confirm('确定删除当前剧场存档吗？');
        if (!ok) return;
        await storage().deleteSession(session.id);
        state.activeSession = null;
        rememberSession('');
        await renderTheaterChat();
      };
      document.getElementById('thDelSession').onclick = deleteCurrentSession;
      const delMenuBtn = document.getElementById('thDelSessionMenu');
      if (delMenuBtn) delMenuBtn.onclick = deleteCurrentSession;

      // 酒馆 .jsonl 记录导入 / 导出
      const jsonlFileEl = document.getElementById('thJsonlFile');
      const importJsonlBtn = document.getElementById('thImportJsonl');
      if (importJsonlBtn && jsonlFileEl) {
        importJsonlBtn.onclick = () => jsonlFileEl.click();
        jsonlFileEl.onchange = async () => {
          const file = (jsonlFileEl.files || [])[0];
          if (!file) return;
          try {
            const text = await file.text();
            const parser = T.stJsonl;
            if (!parser || typeof parser.parseSillyTavernJsonl !== 'function') {
              throw new Error('缺少 .jsonl 解析模块');
            }
            const parsed = parser.parseSillyTavernJsonl(text);
            if (!parsed.messages.length) throw new Error('文件里没有可用消息');
            const title = `${charName} · 导入 ${new Date().toLocaleString('zh-CN', { hour12: false })}`;
            const created = await storage().saveSession({
              card_id: card.id,
              title,
              messages: parsed.messages,
              chat_metadata: parsed.chatMeta || {},
            });
            state.sessions = await storage().listSessions(card.id);
            state.activeSession = created;
            rememberSession(created.id);
            paintTheaterStage(card, created);
            syncStContext(card, created, true);
            if (statusEl) statusEl.textContent = `已导入 ${parsed.messages.length} 条记录`;
          } catch (err) {
            if (statusEl) statusEl.textContent = `导入失败：${err.message || err}`;
          } finally {
            jsonlFileEl.value = '';
          }
        };
      }

      const exportJsonlBtn = document.getElementById('thExportJsonl');
      if (exportJsonlBtn) {
        exportJsonlBtn.onclick = async () => {
          try {
            const builder = T.stJsonl;
            if (!builder || typeof builder.buildSillyTavernJsonl !== 'function') {
              throw new Error('缺少 .jsonl 导出模块');
            }
            const text = builder.buildSillyTavernJsonl({
              card,
              session,
              config: state.config || {},
              userName,
            });
            const filename = `${String(charName || 'theater').replace(/[\\/:*?"<>|]/g, '_')}-${Date.now()}.jsonl`;
            const canDownload = typeof document !== 'undefined'
              && typeof URL !== 'undefined'
              && typeof URL.createObjectURL === 'function';
            if (canDownload) {
              const blob = new Blob([text], { type: 'application/jsonl' });
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              a.download = filename;
              document.body.appendChild(a);
              a.click();
              a.remove();
              setTimeout(() => { try { URL.revokeObjectURL(url); } catch (_) {} }, 5000);
            } else if (navigator && navigator.clipboard && navigator.clipboard.writeText) {
              await navigator.clipboard.writeText(text);
            }
            if (statusEl) statusEl.textContent = `已导出 ${filename}`;
          } catch (err) {
            if (statusEl) statusEl.textContent = `导出失败：${err.message || err}`;
          }
        };
      }

      const moreBtn = document.getElementById('thMoreToggle');
      const actionsBox = document.getElementById('thTopActions');
      const sheetMask = document.getElementById('thSheetMask');

      // 剧场顶栏的汉堡键：直接复用主页面现成的侧栏开关
      const railToggleBtn = document.getElementById('thRailToggle');
      if (railToggleBtn) {
        railToggleBtn.onclick = () => {
          const globalBtn = document.getElementById('railOpen');
          if (globalBtn) {
            globalBtn.click();
            return;
          }
          const shell = document.querySelector('.shell');
          if (shell) shell.classList.toggle('rail-open');
        };
      }
      if (moreBtn && actionsBox) {
        const setSheetOpen = (open) => {
          actionsBox.classList.toggle('is-open', open);
          moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
          if (sheetMask) sheetMask.hidden = !open;
          document.body.classList.toggle('sheet-open', open);
        };
        moreBtn.onclick = (ev) => {
          ev.stopPropagation();
          setSheetOpen(!actionsBox.classList.contains('is-open'));
        };
        // 点遮罩关闭（手机端抽屉），桌面端点空白处也照旧收起
        if (sheetMask) {
          sheetMask.onclick = () => setSheetOpen(false);
        }
        document.getElementById('thStage').addEventListener('click', (ev) => {
          if (actionsBox.classList.contains('is-open') && !actionsBox.contains(ev.target) && ev.target !== moreBtn) {
            setSheetOpen(false);
          }
        });
        // 点抽屉里的任何按钮都先收起抽屉，避免「点了换角色，抽屉还压在新面板上」
        actionsBox.addEventListener('click', (ev) => {
          if (ev.target && ev.target.closest && ev.target.closest('button')) closeTheaterSheet();
        });
        // 选完东西就收起抽屉，省一次手动关闭
        actionsBox.addEventListener('change', (ev) => {
          if (ev.target && ev.target.matches('select')) setSheetOpen(false);
        });
        document.addEventListener('keydown', (ev) => {
          if (ev.key === 'Escape' && actionsBox.classList.contains('is-open')) setSheetOpen(false);
        });
      }

      // 编辑消息：先按 msg-edit.js 的纯逻辑算好「改完之后的会话」，再落盘 / 可选重新生成
      async function commitMessageEdit(editIndex, mode) {
        const target = session.messages[editIndex];
        if (!target) return null;
        const area = logEl.querySelector(`textarea[data-edit-id="${target.id}"]`);
        const nextText = area ? area.value : '';
        const engine = T.msgEdit;
        const result = engine && typeof engine.applyMessageEdit === 'function'
          ? engine.applyMessageEdit({ messages: session.messages, index: editIndex, content: nextText, mode })
          : null;
        if (!result || !result.ok) return null;

        state.editingMsgId = '';
        if (result.shouldRegenerate) {
          // 后续楼层已删：聊天级变量回滚到编辑楼层，别把删掉楼层的变量带进新回复
          if (!session.chat_metadata || typeof session.chat_metadata !== 'object') session.chat_metadata = {};
          session.chat_metadata.variables = result.variables || {};
        }
        state.activeSession = await storage().saveSession(session);
        session = state.activeSession;
        renderMessages(card, session, { charName, userName });
        syncStContext(card, session, false);
        if (stCompat) stCompat.emit(stCompat.EVENT_TYPES.MESSAGE_EDITED, editIndex);
        if (regexRenderer && typeof regexRenderer.broadcastToIframes === 'function') {
          regexRenderer.broadcastToIframes('message_updated', editIndex, buildThSnapshot(card, session, editIndex));
        }
        // 「保存并重新生成」：回复刚改好的这条用户消息
        if (result.shouldRegenerate) {
          if (statusEl) {
            statusEl.textContent = result.removedCount
              ? `已删除后 ${result.removedCount} 条并重新生成…`
              : '正在重新生成…';
          }
          await runGeneration();
        }
        return result;
      }

      // 编辑框快捷键：Ctrl/⌘+Enter 主按钮（用户=保存并重新生成，AI=保存），Esc 取消
      logEl.onkeydown = (e) => {
        const area = e.target && e.target.closest ? e.target.closest('textarea[data-edit-id]') : null;
        if (!area) return;
        if (e.key === 'Escape') {
          e.preventDefault();
          state.editingMsgId = '';
          renderMessages(card, session, { charName, userName });
          return;
        }
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          const row = area.closest('.th-row');
          const idx = row ? Number(row.dataset.idx) : NaN;
          if (!Number.isFinite(idx)) return;
          const msg = session.messages[idx];
          if (!msg) return;
          commitMessageEdit(idx, msg.role === 'user' ? 'regenerate' : 'save');
        }
      };

      logEl.onclick = async (e) => {
        const btn = e.target.closest('button[data-act]');
        if (!btn) return;
        const act = btn.dataset.act;
        const idx = Number(btn.dataset.idx);
        const msg = session.messages[idx];

        if (act === 'toggle-raw' && msg) {
          if (state.rawViewIds.has(msg.id)) state.rawViewIds.delete(msg.id);
          else state.rawViewIds.add(msg.id);
          renderMessages(card, session, { charName, userName });
          return;
        }
        if (act === 'edit' && msg) {
          state.editingMsgId = msg.id;
          renderMessages(card, session, { charName, userName });
          return;
        }
        if (act === 'cancel-edit') {
          state.editingMsgId = '';
          renderMessages(card, session, { charName, userName });
          return;
        }

        if (act === 'save-edit' && msg) {
          await commitMessageEdit(idx, 'save');
          return;
        }
        if (act === 'save-regen-edit' && msg) {
          await commitMessageEdit(idx, 'regenerate');
          return;
        }
        if ((act === 'swipe-prev' || act === 'swipe-next') && msg && Array.isArray(msg.swipes)) {
          const len = msg.swipes.length;
          const cur = Number(msg.swipe_id) || 0;
          msg.swipe_id = act === 'swipe-prev' ? (cur - 1 + len) % len : (cur + 1) % len;
          msg.content = msg.swipes[msg.swipe_id];
          state.activeSession = await storage().saveSession(session);
          session = state.activeSession;
          renderMessages(card, session, { charName, userName });
          syncStContext(card, session, false);
          if (stCompat) stCompat.emit(stCompat.EVENT_TYPES.MESSAGE_SWIPED, idx);
          return;
        }
        if (act === 'regen' && msg) {
          await runGeneration(idx);
          return;
        }
        if (act === 'branch' && msg) {
          const cloned = session.messages.slice(0, idx + 1).map((m) => JSON.parse(JSON.stringify(m)));
          const created = await storage().saveSession({
            card_id: card.id,
            title: `${session.title} · 分支`,
            messages: cloned,
            bg_data_url: session.bg_data_url || '',
          });
          state.activeSession = created;
          rememberSession(created.id);
          state.sessions = await storage().listSessions(card.id);
          paintTheaterStage(card, created);
          return;
        }
        if (act === 'rewind' && msg) {
          const ok = confirmDialog
            ? await confirmDialog('回溯到这一层会删除后面的所有对话楼层，确定继续吗？')
            : window.confirm('回溯到这一层会删除后面的所有对话楼层，确定继续吗？');
          if (!ok) return;
          session.messages = session.messages.slice(0, idx + 1);
          // 回溯时自动将 chat_metadata.variables 回滚到目标楼层快照
          if (varUtils) {
            const rolled = getFloorVariablesBefore(session, session.messages.length);
            if (!session.chat_metadata || typeof session.chat_metadata !== 'object') session.chat_metadata = {};
            session.chat_metadata.variables = varUtils.cloneDeep(rolled);
          }
          state.activeSession = await storage().saveSession(session);
          session = state.activeSession;
          renderMessages(card, session, { charName, userName });
          syncStContext(card, session, false);
          if (stCompat) stCompat.emit(stCompat.EVENT_TYPES.MESSAGE_DELETED, session.messages.length);
        }
      };
    }

    // ── 视图 2：角色卡库 ────────────────────────────────────────────────────

    async function renderTheaterCards() {
      disposeTheaterSheet();
      panelEl.classList.remove('panel-theater-stage');
      panelEl.innerHTML = '<h2>角色卡库</h2><p class="muted">读取中…</p>';
      try {
        await ensureLoaded();
      } catch (err) {
        panelEl.innerHTML = `<h2>角色卡库</h2><p class="status err">读取失败：${esc(err.message)}</p>`;
        return;
      }

      if (state.editingCard) {
        paintCardEditor(state.editingCard);
        return;
      }

      const cardsHtml = state.cards.length
        ? state.cards.map((card) => {
            const d = card.data || {};
            const bookEntries = (function () {
              const book = d.character_book;
              if (!book || typeof book !== 'object') return [];
              if (Array.isArray(book.entries)) return book.entries;
              if (book.entries && typeof book.entries === 'object') return Object.values(book.entries);
              return [];
            })();
            const hasBook = bookEntries.length > 0;
            const hasAlts = Array.isArray(d.alternate_greetings) && d.alternate_greetings.length > 0;
            const rxCount = getCardRegexScripts(card).length;
            const bookPreview = hasBook
              ? bookEntries.slice(0, 6).map((e) => {
                const keys = Array.isArray(e && e.keys) ? e.keys : (e && e.key ? [].concat(e.key) : []);
                const text = String((e && (e.content || e.entry || '')) || '').replace(/\s+/g, ' ').trim();
                return `${keys.slice(0, 3).join(' / ') || '无关键词'}：${text.slice(0, 40)}`;
              }).join('\n')
              : '';
            const badges = [
              `<span class="th-badge">${card.spec === 'chara_card_v3' ? 'Card V3' : 'Card V2'}</span>`,
              hasBook ? `<span class="th-badge is-good" title="${esc(bookPreview)}">含世界书 · ${bookEntries.length} 条</span>` : '',
              hasAlts ? `<span class="th-badge is-good">${d.alternate_greetings.length + 1} 开场白</span>` : '',
              rxCount ? `<span class="th-badge is-good">${rxCount} 条正则</span>` : '',
            ].filter(Boolean).join('');
            const thumb = card.avatar_data_url
              ? `<img src="${card.avatar_data_url}" alt="${esc(d.name)}" />`
              : `<div class="th-card-placeholder">${esc((d.name || '?').slice(0, 1))}</div>`;
            const rawPreview = [
              d.description,
              d.creator_notes,
              d.scenario,
              d.first_mes,
              d.personality,
              Array.isArray(d.alternate_greetings) ? d.alternate_greetings[0] : '',
            ].map((s) => String(s || '').replace(/<(style|script|ap_status)[^>]*>[\s\S]*?<\/\1>/gi, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()).find(Boolean) || '暂无简介';
            const desc = rawPreview.slice(0, 140);
            return (
              `<article class="th-card-item" data-card-id="${esc(card.id)}">` +
                `<div class="th-card-cover">${thumb}</div>` +
                '<div class="th-card-body">' +
                  `<div class="th-card-title">${esc(d.name || '未命名')}</div>` +
                  `<div class="th-card-badges">${badges}</div>` +
                  `<p class="th-card-desc" title="${esc(desc)}">${esc(desc)}</p>` +
                  '<div class="th-card-actions">' +
                    `<button type="button" class="primary th-card-play" data-card-act="chat" data-id="${esc(card.id)}">开始剧场</button>` +
                    (hasBook
                      ? `<button type="button" class="th-card-icon-btn" data-card-act="lorebook" data-id="${esc(card.id)}" title="查看角色世界书" aria-label="查看角色世界书"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5a2 2 0 0 1 2-2h11v18H6a2 2 0 0 1-2-2z"/><path d="M8 8h6"/><path d="M8 12h4"/></svg></button>`
                      : '') +
                    `<button type="button" class="th-card-icon-btn" data-card-act="edit" data-id="${esc(card.id)}" title="编辑角色卡" aria-label="编辑角色卡"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg></button>` +
                    `<button type="button" class="th-card-icon-btn is-danger" data-card-act="delete" data-id="${esc(card.id)}" title="删除角色卡" aria-label="删除角色卡"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg></button>` +
                  '</div>' +
                '</div>' +
              '</article>'
            );
          }).join('')
        : '<div class="th-cards-empty">还没有角色卡。把 SillyTavern PNG 角色卡拖进上方区域，或点击「新建角色卡」。</div>';

      panelEl.innerHTML =
        '<div class="th-head-row">' +
          '<div><h2>角色卡库</h2><p class="muted">兼容 SillyTavern Character Card V1 / V2 / V3，无损保留世界书与扩展字段。</p></div>' +
          '<div class="th-head-actions">' +
            '<button type="button" id="thImportBtn">导入 PNG / JSON</button>' +
            '<button type="button" class="primary" id="thCreateBtn">新建角色卡</button>' +
          '</div>' +
        '</div>' +
        '<div class="th-dropzone" id="thDropzone">' +
          '<span>拖拽 SillyTavern PNG 或 JSON 角色卡到这里导入</span>' +
          '<input type="file" id="thCardFile" accept=".png,.json,image/png,application/json" multiple hidden />' +
        '</div>' +
        '<div class="status" id="thCardsStatus"></div>' +
        `<div class="th-card-grid" id="thCardGrid">${cardsHtml}</div>`;

      const fileIn = document.getElementById('thCardFile');
      const drop = document.getElementById('thDropzone');
      const statusEl = document.getElementById('thCardsStatus');

      const setStatus = (msg, isErr) => {
        statusEl.textContent = msg;
        statusEl.className = 'status' + (isErr ? ' err' : ' ok');
      };

      document.getElementById('thImportBtn').onclick = () => fileIn.click();
      drop.onclick = () => fileIn.click();
      fileIn.onchange = async () => {
        if (!fileIn.files || !fileIn.files.length) return;
        const list = await importCardFiles(fileIn.files, setStatus);
        fileIn.value = '';
        if (list.length) await renderTheaterCards();
      };

      drop.addEventListener('dragover', (e) => {
        e.preventDefault();
        drop.classList.add('is-over');
      });
      drop.addEventListener('dragleave', () => drop.classList.remove('is-over'));
      drop.addEventListener('drop', async (e) => {
        e.preventDefault();
        drop.classList.remove('is-over');
        const files = e.dataTransfer && e.dataTransfer.files;
        if (!files || !files.length) return;
        const list = await importCardFiles(files, setStatus);
        if (list.length) await renderTheaterCards();
      });

      document.getElementById('thCreateBtn').onclick = () => {
        state.editingCard = {
          spec: 'chara_card_v2',
          spec_version: '2.0',
          avatar_data_url: '',
          data: {
            name: '',
            description: '',
            personality: '',
            scenario: '',
            first_mes: '',
            mes_example: '',
            system_prompt: '',
            post_history_instructions: '',
            tags: [],
            alternate_greetings: [],
            extensions: {},
          },
        };
        paintCardEditor(state.editingCard);
      };

      document.getElementById('thCardGrid').onclick = async (e) => {
        const btn = e.target.closest('button[data-card-act]');
        if (!btn) return;
        const act = btn.dataset.cardAct;
        const id = btn.dataset.id;
        if (act === 'chat') {
          await openCardChat(id, false);
        } else if (act === 'lorebook') {
          await openCardLorebook(id);
        } else if (act === 'edit') {
          const found = findCard(id);
          if (found) {
            state.editingCard = JSON.parse(JSON.stringify(found));
            paintCardEditor(state.editingCard);
          }
        } else if (act === 'delete') {
          const ok = confirmDialog
            ? await confirmDialog('确定删除这张角色卡吗？（不会影响伙伴模式数据）')
            : window.confirm('确定删除这张角色卡吗？');
          if (!ok) return;
          await storage().deleteCard(id);
          if (state.activeCardId === id) rememberCard('');
          await renderTheaterCards();
        }
      };
    }

    function paintCardEditor(card) {
      const d = card.data || {};
      const isEdit = Boolean(card.id);
      panelEl.innerHTML =
        '<div class="th-head-row">' +
          `<h2>${isEdit ? '编辑角色卡' : '新建角色卡'}</h2>` +
          '<button type="button" id="thEditBack">返回角色卡库</button>' +
        '</div>' +
        '<div class="form-card th-editor-form">' +
          '<div class="th-editor-avatar-row">' +
            `<div class="th-editor-avatar" id="thEdAvatar">${card.avatar_data_url ? `<img src="${card.avatar_data_url}" alt="" />` : '🎭'}</div>` +
            '<div>' +
              '<button type="button" id="thEdPickAvatar">选择角色卡图 / 头像</button>' +
              '<input type="file" id="thEdAvatarFile" accept="image/png,image/jpeg,image/webp" hidden />' +
              '<p class="muted">支持 PNG / JPEG / WebP，自动本地压缩保存。</p>' +
            '</div>' +
          '</div>' +
          '<div class="form-grid">' +
            `<label>角色名 *<input type="text" id="thEdName" value="${esc(d.name || '')}" placeholder="例如：银月酒馆的调酒师" /></label>` +
            `<label>标签（逗号分隔）<input type="text" id="thEdTags" value="${esc((d.tags || []).join(', '))}" placeholder="奇幻, 悬疑, 日常" /></label>` +
          '</div>' +
          `<label class="th-field-block"><span>角色设定（Description）</span><textarea id="thEdDesc" rows="4" placeholder="外貌、背景故事、身份与世界观…">${esc(d.description || '')}</textarea></label>` +
          `<label class="th-field-block"><span>性格特征（Personality）</span><textarea id="thEdPers" rows="2" placeholder="说话风格、核心性格…">${esc(d.personality || '')}</textarea></label>` +
          `<label class="th-field-block"><span>当前场景（Scenario）</span><textarea id="thEdScen" rows="2" placeholder="故事发生的时间、地点与开局情境…">${esc(d.scenario || '')}</textarea></label>` +
          `<label class="th-field-block"><span>开场白（First Message，支持 {{char}} 与 {{user}}）</span><textarea id="thEdFirst" rows="4" placeholder="*玻璃杯轻碰吧台* 这么晚才推门进来，{{user}}？">${esc(d.first_mes || '')}</textarea></label>` +
          '<details class="th-fold"><summary>高级酒馆字段（示例对话 / System Prompt / 末尾指令）</summary>' +
            `<label class="th-field-block"><span>对话示例（mes_example）</span><textarea id="thEdExample" rows="3">${esc(d.mes_example || '')}</textarea></label>` +
            `<label class="th-field-block"><span>卡片系统指令（system_prompt）</span><textarea id="thEdSys" rows="2">${esc(d.system_prompt || '')}</textarea></label>` +
            `<label class="th-field-block"><span>末尾历史指令（post_history_instructions）</span><textarea id="thEdPost" rows="2">${esc(d.post_history_instructions || '')}</textarea></label>` +
          '</details>' +
          '<div class="th-rx-section">' +
            '<div class="th-rx-head">' +
              '<span>正则脚本（Regex · 仅作用于前端显示，不污染上下文）</span>' +
              '<button type="button" class="th-btn-sm" id="thEdImportRx">导入酒馆正则 .json</button>' +
              '<input type="file" id="thEdRxFile" accept=".json,application/json" multiple hidden />' +
            '</div>' +
            '<div class="th-rx-list" id="thEdRxList"></div>' +
          '</div>' +
          '<div class="th-rx-section" id="thEdThScriptsWrap" hidden>' +
            '<div class="th-rx-head">' +
              '<span>内嵌酒馆助手脚本（tavern_helper · 隐藏沙盒运行）</span>' +
              '<button type="button" class="th-btn-sm" id="thEdReloadThScripts">重新加载脚本</button>' +
            '</div>' +
            '<div class="th-rx-list" id="thEdThScriptsList"></div>' +
          '</div>' +
          '<div class="th-rx-section">' +
            '<label class="th-rx-toggle">' +
              `<input type="checkbox" id="thEdTrusted"${(d.extensions && d.extensions.veyra_trusted) ? ' checked' : ''} />` +
              '<span>信任此角色卡（启用同源桥接，支持 TavernWeave / 复杂 MVU 机制卡）</span>' +
            '</label>' +
            '<p class="muted" style="margin-top:6px">默认严格沙盒隔离。仅对确认来源可信的角色卡开启，开启后该卡状态栏与内嵌脚本可共享桥接对象与 Mvu 接口。</p>' +
          '</div>' +
          '<div class="form-actions">' +
            '<button type="button" class="primary" id="thEdSave">保存角色卡</button>' +
            '<span class="status" id="thEdStatus"></span>' +
          '</div>' +
        '</div>';

      let avatarUrl = card.avatar_data_url || '';
      let cardRegexScripts = JSON.parse(JSON.stringify(getCardRegexScripts(card)));

      function renderCardRxList() {
        const box = document.getElementById('thEdRxList');
        if (!box) return;
        if (!cardRegexScripts.length) {
          box.innerHTML = '<p class="muted">暂无角色卡正则。可直接导入酒馆导出的单个或数组形式 .json 正则文件。</p>';
          return;
        }
        box.innerHTML = cardRegexScripts.map((rx, i) => (
          `<div class="th-rx-item" data-rx-idx="${i}">` +
            `<label class="th-rx-toggle"><input type="checkbox" data-rx-act="toggle" data-rx-idx="${i}"${rx.disabled ? '' : ' checked'} />` +
            `<span class="th-rx-name">${esc(rx.scriptName || `正则 ${i + 1}`)}</span></label>` +
            `<span class="th-rx-meta">${esc(String(rx.findRegex || '').slice(0, 42))}</span>` +
            `<button type="button" class="th-btn-sm danger" data-rx-act="del" data-rx-idx="${i}">删除</button>` +
          '</div>'
        )).join('');
      }
      renderCardRxList();

      // 渲染角色卡内嵌 tavern_helper 脚本列表（启停与重载）
      const thScriptsWrap = document.getElementById('thEdThScriptsWrap');
      const thScriptsList = document.getElementById('thEdThScriptsList');
      const parsedTh = varUtils ? varUtils.parseTavernHelperExtension(card) : { scripts: [] };
      if (thScriptsWrap && thScriptsList && parsedTh.scripts.length) {
        thScriptsWrap.hidden = false;
        const paintThScripts = () => {
          const cur = varUtils.parseTavernHelperExtension(card).scripts;
          thScriptsList.innerHTML = cur.map((sc) => {
            const errMsg = runnerMgr ? runnerMgr.getError(sc.id) : '';
            const errTag = errMsg ? `<span class="th-ext-err" title="${esc(errMsg)}">报错：${esc(errMsg.slice(0, 50))}</span>` : '';
            return (
              `<div class="th-rx-item">` +
                `<label class="th-rx-toggle"><input type="checkbox" data-th-sc-id="${esc(sc.id)}"${sc.enabled ? ' checked' : ''} />` +
                `<span class="th-rx-name">${esc(sc.name)}</span></label>` +
                `<span class="th-rx-meta">${esc(sc.info || `${sc.content.length} 字符`)}</span>` +
                errTag +
              '</div>'
            );
          }).join('');
        };
        paintThScripts();
        thScriptsList.addEventListener('change', (ev) => {
          const cb = ev.target.closest('input[data-th-sc-id]');
          if (cb && varUtils) {
            varUtils.updateCardScriptEnabled(card, cb.dataset.thScId, cb.checked);
          }
        });
        const reloadBtn = document.getElementById('thEdReloadThScripts');
        if (reloadBtn) {
          reloadBtn.onclick = () => {
            const st = document.getElementById('thEdStatus');
            if (runnerMgr && state.activeSession && card.id === state.activeCardId) {
              const snap = buildThSnapshot(card, state.activeSession, Math.max(0, (state.activeSession.messages || []).length - 1));
              const n = runnerMgr.mountForSession(card, state.activeSession, snap, true);
              if (st) { st.textContent = `已重新加载 ${n} 条内嵌脚本`; st.className = 'status ok'; }
            } else if (st) {
              st.textContent = '请先保存角色卡并进入该角色的剧场对话以加载脚本';
              st.className = 'status';
            }
          };
        }
      }

      const rxFile = document.getElementById('thEdRxFile');
      document.getElementById('thEdImportRx').onclick = () => rxFile.click();
      rxFile.onchange = async () => {
        const st = document.getElementById('thEdStatus');
        let added = 0;
        for (const f of Array.from(rxFile.files || [])) {
          try {
            const parsed = JSON.parse(await f.text());
            const items = regexRenderer ? regexRenderer.normalizeRegexScripts(parsed) : [];
            if (!items.length) throw new Error(`${f.name} 未包含有效的正则规则`);
            cardRegexScripts = cardRegexScripts.concat(items);
            added += items.length;
          } catch (err) {
            st.textContent = err.message || String(err);
            st.className = 'status err';
          }
        }
        rxFile.value = '';
        if (added) {
          renderCardRxList();
          st.textContent = `已导入 ${added} 条正则规则，点击「保存角色卡」后生效`;
          st.className = 'status ok';
        }
      };
      document.getElementById('thEdRxList').addEventListener('click', (ev) => {
        const del = ev.target.closest('button[data-rx-act="del"]');
        if (del) {
          cardRegexScripts.splice(Number(del.dataset.rxIdx), 1);
          renderCardRxList();
        }
      });
      document.getElementById('thEdRxList').addEventListener('change', (ev) => {
        const cb = ev.target.closest('input[data-rx-act="toggle"]');
        if (cb) {
          const item = cardRegexScripts[Number(cb.dataset.rxIdx)];
          if (item) item.disabled = !cb.checked;
        }
      });

      const avatarFile = document.getElementById('thEdAvatarFile');
      document.getElementById('thEdPickAvatar').onclick = () => avatarFile.click();
      avatarFile.onchange = async () => {
        const f = avatarFile.files && avatarFile.files[0];
        if (!f) return;
        avatarUrl = await parser.fileToResizedDataUrl(f, 512, 0.86);
        document.getElementById('thEdAvatar').innerHTML = `<img src="${avatarUrl}" alt="" />`;
      };

      document.getElementById('thEditBack').onclick = () => {
        state.editingCard = null;
        renderTheaterCards();
      };

      document.getElementById('thEdSave').onclick = async () => {
        const st = document.getElementById('thEdStatus');
        const name = (document.getElementById('thEdName').value || '').trim();
        if (!name) {
          st.textContent = '角色名不能为空';
          st.className = 'status err';
          return;
        }
        // 在原 card.data 与 extensions 上合并，无损保留 character_book、alternate_greetings 等未知字段
        const prevExt = (card.data && card.data.extensions && typeof card.data.extensions === 'object')
          ? card.data.extensions
          : {};
        const trustedCb = document.getElementById('thEdTrusted');
        const nextExt = Object.assign({}, prevExt, {
          regex_scripts: cardRegexScripts,
          veyra_trusted: Boolean(trustedCb && trustedCb.checked),
        });
        const nextData = Object.assign({}, card.data || {}, {
          name,
          tags: (document.getElementById('thEdTags').value || '')
            .split(/[,，]+/).map((s) => s.trim()).filter(Boolean),
          description: document.getElementById('thEdDesc').value || '',
          personality: document.getElementById('thEdPers').value || '',
          scenario: document.getElementById('thEdScen').value || '',
          first_mes: document.getElementById('thEdFirst').value || '',
          mes_example: document.getElementById('thEdExample').value || '',
          system_prompt: document.getElementById('thEdSys').value || '',
          post_history_instructions: document.getElementById('thEdPost').value || '',
          extensions: nextExt,
        });
        try {
          await storage().saveCard({
            id: card.id,
            spec: card.spec || 'chara_card_v2',
            spec_version: card.spec_version || '2.0',
            data: nextData,
            avatar_data_url: avatarUrl,
          });
          state.editingCard = null;
          await renderTheaterCards();
        } catch (err) {
          st.textContent = err.message || String(err);
          st.className = 'status err';
        }
      };
    }

    // ── 视图 3：世界书库 ────────────────────────────────────────────────────

    function toKeywordList(raw) {
      if (raw === undefined || raw === null) return [];
      const list = Array.isArray(raw) ? raw : String(raw).split(',');
      return list.map((s) => String(s || '').trim()).filter(Boolean);
    }

    function rawBookEntries(book) {
      const raw = book && book.entries;
      if (Array.isArray(raw)) return raw;
      if (raw && typeof raw === 'object') return Object.values(raw);
      return [];
    }

    async function openCardLorebook(cardId) {
      await reloadLorebooks();
      const book = visibleLorebooks().find((b) => String(b.source_card_id || '') === String(cardId || ''));
      state.selectedLorebookId = book ? String(book.id) : '';
      state.lbPage = 1;
      state.lbSearch = '';
      state.lbFilter = 'all';
      setPanel('theater-lorebooks');
      return book;
    }

    async function renderTheaterLorebooks() {
      disposeTheaterSheet();
      panelEl.classList.remove('panel-theater-stage');
      panelEl.innerHTML = '<h2>世界书</h2><p class="muted">读取中…</p>';

      try {
        await ensureLoaded();
      } catch (err) {
        panelEl.innerHTML = `<h2>世界书</h2><p class="status err">读取失败：${esc(err.message)}</p>`;
        return;
      }

      const lbEngine = T.lorebook || null;
      if (!state.lorebookEntryOpen) state.lorebookEntryOpen = new Set();
      const openEntries = state.lorebookEntryOpen;
      if (typeof state.lbSearch !== 'string') state.lbSearch = '';
      if (!state.lbFilter) state.lbFilter = 'all';
      if (!Number.isFinite(Number(state.lbPage)) || Number(state.lbPage) < 1) state.lbPage = 1;

      const bookList = visibleLorebooks();
      const selectedId = String(state.selectedLorebookId || '');
      if (!selectedId || !bookList.some((b) => String(b.id) === selectedId)) {
        state.selectedLorebookId = bookList.length ? String(bookList[0].id) : '';
      }

      panelEl.innerHTML =
        '<div class="th-head-row">' +
          '<div><h2>世界书</h2>' +
            '<p class="muted">角色卡内嵌的世界书会自动提取到这里，可通过下拉框切换管理每本世界书与词条。</p>' +
          '</div>' +
        '</div>' +
        '<div class="th-lb-toolbar">' +
          `<select class="th-lb-select" id="thLbSelect" aria-label="切换世界书"${bookList.length ? '' : ' disabled'}></select>` +
          '<button type="button" class="primary" id="thLbImport">导入酒馆世界书 .json</button>' +
          '<input type="file" id="thLbFile" accept=".json,application/json" multiple hidden />' +
        '</div>' +
        '<div class="status" id="thLbStatus"></div>' +
        '<div id="thLbDetail"></div>';

      const detailEl = document.getElementById('thLbDetail');
      const statusEl = document.getElementById('thLbStatus');
      const selectEl = document.getElementById('thLbSelect');

      const setStatus = (text, isErr) => {
        if (!statusEl) return;
        statusEl.textContent = text || '';
        statusEl.className = 'status' + (isErr ? ' err' : ' ok');
      };

      function findBook(id) {
        return (state.lorebooks || []).find((b) => b && String(b.id) === String(id)) || null;
      }

      const PAGE_SIZE = 25;

      function currentBook() {
        return findBook(state.selectedLorebookId);
      }

      function entryMatches(raw, keyword, filter) {
        const norm = (lbEngine && typeof lbEngine.normalizeEntry === 'function')
          ? lbEngine.normalizeEntry(raw, 0)
          : null;
        const constant = Boolean(raw && raw.constant);
        const enabledNow = norm ? norm.enabled : !(raw && raw.disable === true);
        if (filter === 'enabled' && !enabledNow) return false;
        if (filter === 'const' && !constant) return false;
        if (filter === 'key' && constant) return false;
        if (!keyword) return true;
        const title = (lbEngine && typeof lbEngine.entryTitle === 'function') ? lbEngine.entryTitle(raw, 0) : '';
        const keys = toKeywordList(raw && (raw.keys !== undefined ? raw.keys : raw.key)).join(' ');
        const secondary = toKeywordList(raw && (raw.secondary_keys !== undefined
          ? raw.secondary_keys : raw.keysecondary)).join(' ');
        const content = String((raw && raw.content) || '');
        return `${title}\n${keys}\n${secondary}\n${content}`.toLowerCase().indexOf(keyword) >= 0;
      }

      function renderSelect() {
        if (!selectEl) return;
        const books = visibleLorebooks();
        if (!books.length) {
          selectEl.innerHTML = '<option value="">还没有世界书</option>';
          selectEl.disabled = true;
          return;
        }
        selectEl.disabled = false;
        selectEl.innerHTML = books.map((book) => {
          const count = rawBookEntries(book).length;
          const cardName = lorebookCardName(book);
          const scopeText = book.scope === 'character'
            ? `绑定角色${cardName ? `：${cardName}` : ''}`
            : '全局';
          const flag = book.enabled === false ? '关' : '开';
          const selected = String(book.id) === String(state.selectedLorebookId) ? ' selected' : '';
          return `<option value="${esc(book.id)}"${selected}>[${flag}] ${esc(book.name || '未命名世界书')}（${count} 条 · ${esc(scopeText)}）</option>`;
        }).join('');
      }

      function entryRowHtml(book, rawEntry, idx) {
        const norm = (lbEngine && typeof lbEngine.normalizeEntry === 'function')
          ? lbEngine.normalizeEntry(rawEntry, idx)
          : { enabled: true, constant: false, position: 'before_char', depth: 4, order: 100, keys: [], content: '' };
        const title = (lbEngine && typeof lbEngine.entryTitle === 'function')
          ? lbEngine.entryTitle(rawEntry, idx)
          : String((rawEntry && (rawEntry.comment || rawEntry.name)) || '未命名词条');
        const posLabel = (lbEngine && typeof lbEngine.entryPositionLabel === 'function')
          ? lbEngine.entryPositionLabel(rawEntry)
          : '';
        const keys = toKeywordList(rawEntry && (rawEntry.keys !== undefined ? rawEntry.keys : rawEntry.key));
        const secondary = toKeywordList(rawEntry && (rawEntry.secondary_keys !== undefined
          ? rawEntry.secondary_keys : rawEntry.keysecondary));
        const dotClass = norm.constant ? 'is-const' : 'is-key';
        const dotTitle = norm.constant ? '常驻（constant）' : '关键词触发';
        const bodyOpen = openEntries.has(`${book.id}:${idx}`);
        return (
          `<div class="th-lb-entry${bodyOpen ? ' is-open' : ''}" data-lb-entry-row="${idx}">` +
            `<input type="checkbox" class="th-lb-entry-check" data-lb-entry="${idx}"${norm.enabled ? ' checked' : ''} aria-label="启用词条" />` +
            `<span class="th-lb-dot ${dotClass}" title="${dotTitle}" aria-label="${dotTitle}"></span>` +
            `<span class="th-lb-entry-name" title="${esc(title)}">${esc(title)}</span>` +
            `<span class="th-lb-entry-meta">${esc(posLabel)}</span>` +
            `<button type="button" class="th-btn-sm" data-lb-entry-act="edit" data-lb-entry="${idx}">${bodyOpen ? '收起' : '编辑'}</button>` +
          '</div>' +
          `<div class="th-lb-entry-body"${bodyOpen ? '' : ' hidden'}>` +
            '<label class="th-field-block"><span>关键词（逗号分隔，支持 /正则/i）</span>' +
              `<input type="text" data-lb-entry-keys="${idx}" value="${esc(keys.join(', '))}" /></label>` +
            '<label class="th-field-block"><span>次级关键词（可选，配合 selective 判定）</span>' +
              `<input type="text" data-lb-entry-sec="${idx}" value="${esc(secondary.join(', '))}" /></label>` +
            '<label class="th-field-block"><span>正文</span>' +
              `<textarea rows="4" data-lb-entry-content="${idx}" spellcheck="false">${esc(String((rawEntry && rawEntry.content) || ''))}</textarea></label>` +
          '</div>'
        );
      }

      function renderEntries(options) {
        const keepScroll = Boolean(options && options.keepScroll);
        const box = document.getElementById('thLbEntriesScroll');
        const info = document.getElementById('thLbPageInfo');
        const book = currentBook();
        if (!book || !box) return;
        const prevScroll = box.scrollTop;

        const keyword = String(state.lbSearch || '').trim().toLowerCase();
        const filter = state.lbFilter || 'all';
        const matched = rawBookEntries(book)
          .map((raw, idx) => ({ raw, idx }))
          .filter(({ raw }) => entryMatches(raw, keyword, filter));

        const total = matched.length;
        const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
        const page = Math.max(1, Math.min(pages, Number(state.lbPage) || 1));
        state.lbPage = page;
        const start = (page - 1) * PAGE_SIZE;
        const slice = matched.slice(start, start + PAGE_SIZE);

        box.innerHTML = slice.length
          ? slice.map(({ raw, idx }) => entryRowHtml(book, raw, idx)).join('')
          : '<p class="muted">没有符合条件的词条。</p>';
        box.scrollTop = keepScroll ? prevScroll : 0;

        if (info) {
          info.textContent = total
            ? `第 ${start + 1}-${Math.min(start + PAGE_SIZE, total)} / 共 ${total} 条`
            : '共 0 条';
        }
        const prevBtn = document.getElementById('thLbPrev');
        const nextBtn = document.getElementById('thLbNext');
        if (prevBtn) prevBtn.disabled = page <= 1;
        if (nextBtn) nextBtn.disabled = page >= pages;
      }

      function bookBudgetLabel(book) {
        const value = Number(book && book.token_budget);
        return Number.isFinite(value) && value > 0 ? `预算 ${value}` : '预算 不限制';
      }

      function detailHtml(book) {
        const entries = rawBookEntries(book);
        const cardName = lorebookCardName(book);
        const budgetValue = Number.isFinite(Number(book.token_budget)) ? Number(book.token_budget) : 2048;
        const scopeTag = book.scope === 'character'
          ? `<span class="th-lb-tag is-bound">绑定角色：${esc(cardName || '未知角色')}</span>`
          : '<span class="th-lb-tag is-global">全局生效</span>';
        const filterOptions = [
          ['all', '全部'],
          ['enabled', '仅已启用'],
          ['const', '蓝灯常驻'],
          ['key', '绿灯关键词'],
        ].map(([value, label]) => (
          `<option value="${value}"${(state.lbFilter || 'all') === value ? ' selected' : ''}>${label}</option>`
        )).join('');
        return (
          `<section class="th-lb-card" data-lb-id="${esc(book.id)}">` +
            '<div class="th-lb-card-row1">' +
              `<input type="checkbox" class="th-lb-book-check" data-lb-act="toggle"${book.enabled === false ? '' : ' checked'} aria-label="启用世界书" />` +
              `<span class="th-lb-book-name" title="${esc(book.name || '')}">${esc(book.name || '未命名世界书')}</span>` +
              scopeTag +
              `<span class="th-lb-tag">${entries.length} 条词条</span>` +
              `<span class="th-lb-tag">${bookBudgetLabel(book)}</span>` +
            '</div>' +
            '<div class="th-lb-card-row2">' +
              `<button type="button" class="th-btn-sm" data-lb-act="scope">${book.scope === 'character' ? '改为全局' : '仅绑角色'}</button>` +
              '<button type="button" class="th-btn-sm danger" data-lb-act="del">删除当前世界书</button>' +
              '<label class="th-lb-num">扫描深度' +
                `<input type="number" min="0" max="64" step="1" data-lb-field="scan_depth" value="${Number.isFinite(Number(book.scan_depth)) ? Number(book.scan_depth) : 4}" />` +
              '</label>' +
              '<label class="th-lb-num">Token 预算' +
                `<input type="number" min="0" max="1000000" step="256" data-lb-field="token_budget" value="${budgetValue}" />` +
                '<span class="th-lb-num-hint">0 = 不限制</span>' +
              '</label>' +
            '</div>' +
          '</section>' +
          '<div class="th-lb-entries-toolbar">' +
            `<input type="search" id="thLbSearch" class="th-lb-search" placeholder="搜索标题 / 关键词 / 正文…" value="${esc(state.lbSearch || '')}" autocomplete="off" />` +
            `<select id="thLbFilter" class="th-lb-filter" aria-label="筛选词条">${filterOptions}</select>` +
            '<span class="th-lb-page-info" id="thLbPageInfo"></span>' +
            '<button type="button" class="th-btn-sm" id="thLbPrev" data-lb-act="prev">上一页</button>' +
            '<button type="button" class="th-btn-sm" id="thLbNext" data-lb-act="next">下一页</button>' +
          '</div>' +
          '<div class="th-lb-entries-scroll" id="thLbEntriesScroll"></div>'
        );
      }

      function renderDetail(options) {
        if (!detailEl) return;
        const book = currentBook();
        if (!book) {
          detailEl.innerHTML = '<p class="muted">还没有世界书。导入带世界书的角色卡，或点右上角导入酒馆世界书 .json。</p>';
          return;
        }
        detailEl.innerHTML = detailHtml(book);
        renderEntries(options);
      }

      function renderAll(options) {
        renderSelect();
        renderDetail(options);
      }

      async function persistBook(book, okText) {
        try {
          await storage().saveLorebook(book);
          await reloadLorebooks();
          renderAll({ keepScroll: true });
          setStatus(okText || '已保存', false);
        } catch (err) {
          setStatus(err && err.message ? err.message : String(err), true);
        }
      }

      function withEntries(book, mutate) {
        const next = Object.assign({}, book);
        const entries = rawBookEntries(book).map((e) => Object.assign({}, e));
        mutate(entries, next);
        next.entries = entries;
        return next;
      }

      renderAll();

      const fileEl = document.getElementById('thLbFile');
      const importBtn = document.getElementById('thLbImport');
      if (importBtn && fileEl) {
        importBtn.onclick = () => fileEl.click();
        fileEl.onchange = async () => {
          let added = 0;
          let lastId = '';
          for (const file of Array.from(fileEl.files || [])) {
            try {
              const parsed = JSON.parse(await file.text());
              const saved = await storage().saveLorebook(parsed);
              if (saved && saved.id) {
                lastId = String(saved.id);
                added += 1;
              }
            } catch (err) {
              setStatus(`${file.name}：${err && err.message ? err.message : String(err)}`, true);
            }
          }
          fileEl.value = '';
          if (added) {
            await reloadLorebooks();
            // 导入后自动切到刚导入的那本
            if (lastId) {
              state.selectedLorebookId = lastId;
              state.lbPage = 1;
              state.lbSearch = '';
              state.lbFilter = 'all';
            }
            renderAll();
            setStatus(`已导入 ${added} 本世界书`, false);
          }
        };
      }

      if (selectEl) {
        selectEl.onchange = () => {
          state.selectedLorebookId = String(selectEl.value || '');
          state.lbPage = 1;
          renderDetail();
        };
      }

      if (detailEl) {
        detailEl.addEventListener('input', (ev) => {
          if (!ev.target || ev.target.id !== 'thLbSearch') return;
          state.lbSearch = ev.target.value || '';
          state.lbPage = 1;
          renderEntries();
        });

        detailEl.addEventListener('click', async (ev) => {
          const book = currentBook();
          if (!book) return;

          const entryBtn = ev.target.closest('button[data-lb-entry-act]');
          if (entryBtn) {
            const idx = Number(entryBtn.dataset.lbEntry);
            const key = `${book.id}:${idx}`;
            if (openEntries.has(key)) openEntries.delete(key);
            else openEntries.add(key);
            renderEntries({ keepScroll: true });
            return;
          }

          const btn = ev.target.closest('button[data-lb-act]');
          if (!btn) return;
          const act = btn.dataset.lbAct;
          if (act === 'prev') {
            state.lbPage = Math.max(1, (Number(state.lbPage) || 1) - 1);
            renderEntries();
            return;
          }
          if (act === 'next') {
            state.lbPage = (Number(state.lbPage) || 1) + 1;
            renderEntries();
            return;
          }
          if (act === 'del') {
            if (!(await confirmDialog(`确定删除世界书「${book.name || '未命名'}」？词条内容会一起移除。`))) return;
            try {
              await storage().deleteLorebook(book.id);
              await reloadLorebooks();
              const rest = visibleLorebooks();
              state.selectedLorebookId = rest.length ? String(rest[0].id) : '';
              state.lbPage = 1;
              renderAll();
              setStatus('已删除', false);
            } catch (err) {
              setStatus(err && err.message ? err.message : String(err), true);
            }
            return;
          }
          if (act === 'scope') {
            const next = Object.assign({}, book);
            if (book.scope === 'character') {
              next.scope = 'global';
              next.character_ids = [];
            } else {
              const target = state.activeCardId || String(book.source_card_id || '')
                || String((state.cards[0] && state.cards[0].id) || '');
              next.scope = 'character';
              next.character_ids = target ? [target] : [];
            }
            await persistBook(next, book.scope === 'character' ? '已改为全局生效' : '已绑定角色卡');
          }
        });

        detailEl.addEventListener('change', async (ev) => {
          const book = currentBook();
          if (!book) return;

          if (ev.target && ev.target.id === 'thLbFilter') {
            state.lbFilter = String(ev.target.value || 'all');
            state.lbPage = 1;
            renderEntries();
            return;
          }

          // 扫描深度 / Token 预算：失焦或回车时自动保存
          const field = ev.target.closest('input[data-lb-field]');
          if (field) {
            const key = field.dataset.lbField;
            const raw = String(field.value || '').trim();
            const num = raw === '' ? null : Number(raw);
            const next = Object.assign({}, book);
            if (key === 'scan_depth') {
              next.scan_depth = Number.isFinite(num) ? Math.max(0, Math.min(64, Math.trunc(num))) : 4;
            } else if (key === 'token_budget') {
              // 0 = 不限制，千万别写 `num || 2048`（会把 0 吞掉）
              next.token_budget = Number.isFinite(num) && num >= 0
                ? Math.min(1000000, Math.floor(num))
                : 2048;
            } else {
              return;
            }
            await persistBook(next, key === 'scan_depth' ? '扫描深度已保存' : 'Token 预算已保存');
            return;
          }

          const bookToggle = ev.target.closest('input[data-lb-act="toggle"]');
          if (bookToggle) {
            await persistBook(Object.assign({}, book, { enabled: bookToggle.checked }),
              bookToggle.checked ? '已启用这本世界书' : '已停用它，词条不再注入');
            return;
          }

          const entryToggle = ev.target.closest('input[data-lb-entry]');
          if (entryToggle) {
            const idx = Number(entryToggle.dataset.lbEntry);
            const next = withEntries(book, (entries) => {
              if (!entries[idx]) return;
              // 酒馆用 disable，本项目也认 enabled，两个一起写保证两边读到的一致
              entries[idx].disable = !entryToggle.checked;
              entries[idx].enabled = entryToggle.checked;
            });
            await persistBook(next, entryToggle.checked ? '词条已启用' : '词条已停用');
            return;
          }

          const keysInput = ev.target.closest('input[data-lb-entry-keys]');
          if (keysInput) {
            const idx = Number(keysInput.dataset.lbEntryKeys);
            const list = toKeywordList(keysInput.value);
            const next = withEntries(book, (entries) => {
              if (!entries[idx]) return;
              entries[idx].keys = list;
              entries[idx].key = list;
            });
            await persistBook(next, '关键词已保存');
            return;
          }

          const secInput = ev.target.closest('input[data-lb-entry-sec]');
          if (secInput) {
            const idx = Number(secInput.dataset.lbEntrySec);
            const list = toKeywordList(secInput.value);
            const next = withEntries(book, (entries) => {
              if (!entries[idx]) return;
              entries[idx].secondary_keys = list;
              entries[idx].keysecondary = list;
              entries[idx].selective = list.length > 0;
            });
            await persistBook(next, '次级关键词已保存');
            return;
          }

          const contentInput = ev.target.closest('textarea[data-lb-entry-content]');
          if (contentInput) {
            const idx = Number(contentInput.dataset.lbEntryContent);
            const next = withEntries(book, (entries) => {
              if (!entries[idx]) return;
              entries[idx].content = contentInput.value;
            });
            await persistBook(next, '正文已保存');
          }
        });
      }
    }

    // ── 视图 4：剧场设置 ────────────────────────────────────────────────────

    async function renderTheaterSettings() {
      disposeTheaterSheet();
      panelEl.classList.remove('panel-theater-stage');
      panelEl.innerHTML = '<h2>剧场设置</h2><p class="muted">读取中…</p>';
      let cfg = {};
      try {
        cfg = await storage().getConfig();
        state.config = cfg;
      } catch (err) {
        panelEl.innerHTML = `<h2>剧场设置</h2><p class="status err">读取失败：${esc(err.message)}</p>`;
        return;
      }

      const useComp = offlineMode ? false : (cfg.use_companion_api !== false);
      const savedPcUrl = (offlineMode && T.offline && T.offline.getSavedPcServerUrl)
        ? await T.offline.getSavedPcServerUrl()
        : '';
      const syncCardHtml = offlineMode
        ? '<div class="form-card">' +
            '<h3 class="sub">与电脑端双向增量同步</h3>' +
            '<p class="muted">连回电脑（局域网或远程）后，可一键同步角色卡与剧场会话，或直接导入电脑端剧场 API 配置。</p>' +
            `<label class="th-field-block"><span>电脑端连接地址（自动读取已保存的局域网/远程地址）</span><input type="url" id="thSyncUrl" value="${esc(savedPcUrl)}" placeholder="http://192.168.x.x:8766/?t=…" autocomplete="off" spellcheck="false" /></label>` +
            '<div class="form-actions" style="flex-wrap:wrap">' +
              '<button type="button" class="primary" id="thSyncNow">立即双向同步</button>' +
              '<button type="button" class="th-btn-sm" id="thImportPcApi">一键导入电脑端 API 配置</button>' +
              '<span class="status" id="thSyncStatus"></span>' +
            '</div>' +
          '</div>'
        : '';
      const isoNotice = offlineMode
        ? '当前为手机离线独立剧场：所有角色卡与记录存在本机，通过原生桥接直连大模型 API，无需电脑在线。'
        : '剧场模式强制关闭所有现实工具与桌宠气泡，绝不读写伙伴主记忆。';
      const useCompRow = offlineMode
        ? ''
        : '<label class="check-inline th-check-row">' +
            `<input type="checkbox" id="thCfgUseComp"${useComp ? ' checked' : ''} />` +
            '<span>默认复用伙伴模式已配置的 API 接口（关闭后可填写剧场专用接口）</span>' +
          '</label>';
      // 手机端是否能直接装扩展：需要 Capacitor 的 NativeExtInstaller 原生插件
      const directInstaller = offlineMode ? nativeExtInstaller() : null;
      // Android App 注入的 VeyraAndroidNet：电脑在线时也能一键横跳到本地离线剧场
      const androidNet = (typeof window !== 'undefined' && window.VeyraAndroidNet) ? window.VeyraAndroidNet : null;
      const canGoOfflineTheater = Boolean(!offlineMode && androidNet
        && typeof androidNet.openOfflineTheater === 'function');
      // 手机离线模式：设置页最顶部给一条「连回电脑」出口，顶栏收起时也能一键回去
      const canGoPcEndpoint = Boolean(offlineMode && androidNet
        && typeof androidNet.openPcEndpoint === 'function');
      panelEl.innerHTML =
        '<h2>剧场设置</h2>' +
        (canGoPcEndpoint
          ? '<div class="form-card th-device-switch">' +
              '<h3 class="sub">手机离线独立模式</h3>' +
              '<p class="muted">当前剧场跑在手机本地。电脑在线时可一键切回电脑端（数据各自独立，需要同步请用「同步剧场」）。</p>' +
              '<div class="form-actions">' +
                '<button type="button" class="primary" id="thGoPcEndpoint">连回电脑 / 伙伴模式</button>' +
              '</div>' +
            '</div>'
          : '') +
        (canGoOfflineTheater
          ? '<div class="form-card th-device-switch">' +
              '<h3 class="sub">手机本地剧场</h3>' +
              '<p class="muted">当前是手机 App 打开的电脑页面；点下面可直接切到手机内置的离线剧场（电脑在线时也能用，随时能切回来）。</p>' +
              '<div class="form-actions">' +
                '<button type="button" class="primary" id="thGoOfflineTheater">切换至手机离线剧场</button>' +
              '</div>' +
            '</div>'
          : '') +
        syncCardHtml +
        '<div class="form-card">' +
          `<p class="th-iso-note">${isoNotice}</p>` +
          useCompRow +
          `<div id="thCfgApiBox"${useComp ? ' hidden' : ''}>` +
            '<div class="form-grid">' +
              `<label>剧场 API 地址<input type="text" id="thCfgBase" value="${esc(cfg.base_url || '')}" placeholder="https://api.openai.com/v1" /></label>` +
              `<label>剧场 API Key（${cfg.has_api_key ? `已保存 ${esc(cfg.api_key_masked)}` : '未设置'}）<input type="password" id="thCfgKey" placeholder="留空保持不变" autocomplete="off" /></label>` +
            '</div>' +
          '</div>' +
          '<div class="form-grid">' +
            `<label>模型名（留空则沿用接口默认模型）<input type="text" id="thCfgModel" value="${esc(cfg.model || '')}" placeholder="例如：deepseek-v4-pro" /></label>` +
            `<label>Temperature<input type="number" id="thCfgTemp" step="0.05" min="0" max="2" value="${esc(cfg.temperature ?? 0.9)}" /></label>` +
            `<label>Top P<input type="number" id="thCfgTopP" step="0.05" min="0.05" max="1" value="${esc(cfg.top_p ?? 0.95)}" /></label>` +
            `<label>Max Tokens<input type="number" id="thCfgMaxTok" step="128" min="64" max="32768" value="${esc(cfg.max_tokens ?? 2048)}" /></label>` +
          '</div>' +
        '</div>' +
        '<div class="form-card">' +
          '<h3 class="sub">我的剧场身份（用于 {{user}} 替换）</h3>' +
          '<div class="form-grid">' +
            `<label>我的称呼<input type="text" id="thCfgUserName" value="${esc(cfg.user_name || '你')}" placeholder="你" /></label>` +
          '</div>' +
          `<label class="th-field-block"><span>我的剧场人设（可选）</span><textarea id="thCfgUserBio" rows="3" placeholder="例如：旅途中的流浪学者…">${esc(cfg.user_persona || '')}</textarea></label>` +
          `<label class="th-field-block"><span>全局剧场系统提示词覆盖（可选，留空用默认与角色卡设定）</span><textarea id="thCfgSys" rows="3" placeholder="留空使用默认剧场规则…">${esc(cfg.system_override || '')}</textarea></label>` +
          '<div class="th-rx-section">' +
            '<div class="th-rx-head">' +
              '<span>全局剧场正则（按「全局正则 → 角色卡正则」顺序执行）</span>' +
              '<button type="button" class="th-btn-sm" id="thCfgImportRx">导入全局正则 .json</button>' +
              '<input type="file" id="thCfgRxFile" accept=".json,application/json" multiple hidden />' +
            '</div>' +
            '<div class="th-rx-list" id="thCfgRxList"></div>' +
          '</div>' +
          '<div class="form-actions">' +
            '<button type="button" class="primary" id="thCfgSave">保存剧场设置</button>' +
            '<span class="status" id="thCfgStatus"></span>' +
          '</div>' +
        '</div>' +
        '<div class="form-card">' +
          '<div class="th-rx-head">' +
            '<span>世界书（Lorebook / World Info）</span>' +
            '<button type="button" class="th-btn-sm" id="thOpenLorebooks">打开世界书库</button>' +
          '</div>' +
          '<p class="muted">角色卡内嵌的 character_book 导入时会自动提取成世界书（来源卡记在 source_card_id 上，不会重复注入）；外部世界书按关键词触发。管理、词条开关与编辑都在「世界书」页面。</p>' +
        '</div>' +
        '<div class="form-card">' +
          '<div class="th-rx-head">' +
            '<span>玩家马甲（User Persona）</span>' +
            '<button type="button" class="th-btn-sm" id="thPersonaAdd">新建马甲</button>' +
          '</div>' +
          '<p class="muted">取名字与人设的顺序：会话显式选择 → 绑定当前角色卡 → 默认马甲 → 上面的全局昵称。</p>' +
          '<div class="th-rx-list" id="thPersonaList"></div>' +
          '<span class="status" id="thPersonaStatus"></span>' +
        '</div>' +
        '<div class="form-card">' +
          '<div class="th-rx-head">' +
            '<span>酒馆预设（Chat Completion Preset）</span>' +
            '<button type="button" class="th-btn-sm" id="thPsImport">导入酒馆预设 .json</button>' +
            '<input type="file" id="thPsFile" accept=".json,application/json" multiple hidden />' +
          '</div>' +
          '<p class="muted">选中预设后，按酒馆的提示词顺序与采样参数生成；「默认无预设」则用上面这套默认管线。</p>' +
          '<label class="th-field-block"><span>当前预设</span><select id="thPsSelect"></select></label>' +
          '<div id="thPsEditor"></div>' +
          '<span class="status" id="thPsStatus"></span>' +
        '</div>' +
        (offlineMode
          ? '<div class="form-card">' +
              '<h3 class="sub">扩展程序（SillyTavern Git 扩展）</h3>' +
              (directInstaller
                ? '<p class="muted">直接粘贴 GitHub / gh-proxy 的 <code>.git</code> 链接即可在手机上离线安装（走原生下载解压）；也可以连回电脑点「同步剧场」一键同步电脑端已装扩展。</p>' +
                  '<div class="th-ext-install-row">' +
                    '<input type="url" id="thExtUrl" placeholder="https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book.git" autocomplete="off" spellcheck="false" />' +
                    '<button type="button" class="primary" id="thExtInstall">安装扩展</button>' +
                  '</div>'
                : '<p class="muted">手机离线模式下暂不支持直接 Git 克隆；连上电脑后点「同步剧场」，即可自动同步电脑端已安装的扩展离线使用。</p>') +
              '<div class="status" id="thExtStatus"></div>' +
              '<div class="th-rx-list" id="thExtList">读取中…</div>' +
            '</div>'
          : (extLoader
            ? '<div class="form-card">' +
                '<h3 class="sub">扩展程序（SillyTavern Git 扩展）</h3>' +
                '<p class="muted">粘贴 SillyTavern 扩展的 Git 仓库链接（支持 gh-proxy 等代理前缀），自动安装并按顺序加载到剧场模式。</p>' +
                '<div class="th-ext-install-row">' +
                  '<input type="url" id="thExtUrl" placeholder="https://gh-proxy.org/https://github.com/baibai-git/ST-BaiBai-Book.git" autocomplete="off" spellcheck="false" />' +
                  '<button type="button" class="primary" id="thExtInstall">安装扩展</button>' +
                '</div>' +
                '<div class="status" id="thExtStatus"></div>' +
                '<div class="th-rx-list" id="thExtList">读取中…</div>' +
              '</div>'
            : ''));

      let globalRegexScripts = JSON.parse(JSON.stringify(Array.isArray(cfg.regex_scripts) ? cfg.regex_scripts : []));
      function renderGlobalRxList() {
        const box = document.getElementById('thCfgRxList');
        if (!box) return;
        if (!globalRegexScripts.length) {
          box.innerHTML = '<p class="muted">暂无全局剧场正则。</p>';
          return;
        }
        box.innerHTML = globalRegexScripts.map((rx, i) => (
          `<div class="th-rx-item" data-rx-idx="${i}">` +
            `<label class="th-rx-toggle"><input type="checkbox" data-rx-act="toggle" data-rx-idx="${i}"${rx.disabled ? '' : ' checked'} />` +
            `<span class="th-rx-name">${esc(rx.scriptName || `全局正则 ${i + 1}`)}</span></label>` +
            `<span class="th-rx-meta">${esc(String(rx.findRegex || '').slice(0, 42))}</span>` +
            `<button type="button" class="th-btn-sm danger" data-rx-act="del" data-rx-idx="${i}">删除</button>` +
          '</div>'
        )).join('');
      }
      renderGlobalRxList();

      const cfgRxFile = document.getElementById('thCfgRxFile');
      document.getElementById('thCfgImportRx').onclick = () => cfgRxFile.click();
      cfgRxFile.onchange = async () => {
        const st = document.getElementById('thCfgStatus');
        let added = 0;
        for (const f of Array.from(cfgRxFile.files || [])) {
          try {
            const parsed = JSON.parse(await f.text());
            const items = regexRenderer ? regexRenderer.normalizeRegexScripts(parsed) : [];
            if (!items.length) throw new Error(`${f.name} 未包含有效的正则规则`);
            globalRegexScripts = globalRegexScripts.concat(items);
            added += items.length;
          } catch (err) {
            st.textContent = err.message || String(err);
            st.className = 'status err';
          }
        }
        cfgRxFile.value = '';
        if (added) {
          renderGlobalRxList();
          st.textContent = `已导入 ${added} 条全局正则，点击「保存剧场设置」后生效`;
          st.className = 'status ok';
        }
      };
      document.getElementById('thCfgRxList').addEventListener('click', (ev) => {
        const del = ev.target.closest('button[data-rx-act="del"]');
        if (del) {
          globalRegexScripts.splice(Number(del.dataset.rxIdx), 1);
          renderGlobalRxList();
        }
      });
      document.getElementById('thCfgRxList').addEventListener('change', (ev) => {
        const cb = ev.target.closest('input[data-rx-act="toggle"]');
        if (cb) {
          const item = globalRegexScripts[Number(cb.dataset.rxIdx)];
          if (item) item.disabled = !cb.checked;
        }
      });

      const useCompCb = document.getElementById('thCfgUseComp');
      const apiBox = document.getElementById('thCfgApiBox');
      if (useCompCb) {
        useCompCb.onchange = () => {
          apiBox.hidden = useCompCb.checked;
        };
      }

      const openLorebooksBtn = document.getElementById('thOpenLorebooks');
      if (openLorebooksBtn) {
        openLorebooksBtn.onclick = () => setPanel('theater-lorebooks');
      }

      const goOfflineBtn = document.getElementById('thGoOfflineTheater');
      if (goOfflineBtn && androidNet) {
        goOfflineBtn.onclick = () => {
          try {
            androidNet.openOfflineTheater();
          } catch (_) { /* 非 Android 环境忽略 */ }
        };
      }

      const goPcEndpointBtn = document.getElementById('thGoPcEndpoint');
      if (goPcEndpointBtn && androidNet) {
        goPcEndpointBtn.onclick = () => {
          try {
            androidNet.openPcEndpoint();
          } catch (_) { /* 非 Android 环境忽略 */ }
        };
      }

      // ── 玩家马甲管理 ────────────────────────────────────────────────────
      const personaListEl = document.getElementById('thPersonaList');
      const personaStatusEl = document.getElementById('thPersonaStatus');
      const personaEngine = T.persona || null;

      function setPersonaStatus(text, isErr) {
        if (!personaStatusEl) return;
        personaStatusEl.textContent = text || '';
        personaStatusEl.className = 'status' + (isErr ? ' err' : ' ok');
      }

      function currentPersonas() {
        const cfgPersonas = (state.config && Array.isArray(state.config.personas)) ? state.config.personas : [];
        return personaEngine ? personaEngine.listPersonas(cfgPersonas) : [];
      }

      function renderPersonaList() {
        if (!personaListEl) return;
        const personas = currentPersonas();
        const defaultId = String((state.config && state.config.default_persona_id) || '');
        if (!personas.length) {
          personaListEl.innerHTML = '<p class="muted">还没有马甲。点「新建马甲」给不同角色卡配不同的玩家身份。</p>';
          return;
        }
        personaListEl.innerHTML = personas.map((persona) => {
          const bindOptions = (state.cards || []).map((card) => {
            const cardName = (card.data && card.data.name) || card.id;
            const sel = persona.bound_card_ids.indexOf(String(card.id)) >= 0 ? ' selected' : '';
            return `<option value="${esc(card.id)}"${sel}>${esc(cardName)}</option>`;
          }).join('');
          return (
            `<div class="th-persona-item" data-persona-id="${esc(persona.id)}">` +
              '<div class="th-persona-head">' +
                `<input type="text" class="th-persona-name" data-persona-field="name" value="${esc(persona.name)}" placeholder="马甲名字" />` +
                `<label class="check-inline"><input type="radio" name="thPersonaDefault" data-persona-act="default"${persona.id === defaultId ? ' checked' : ''} /> 默认</label>` +
                '<button type="button" class="th-btn-sm danger" data-persona-act="del">删除</button>' +
              '</div>' +
              `<textarea rows="2" data-persona-field="description" placeholder="这个马甲的设定 / 身份（会进 {{persona}} 与预设的玩家人设槽）">${esc(persona.description)}</textarea>` +
              `<label class="th-persona-bind"><span>绑定角色卡（可多选）</span>` +
                `<select multiple size="3" data-persona-field="bound_card_ids">${bindOptions}</select>` +
              '</label>' +
            '</div>'
          );
        }).join('');
      }

      async function persistPersonas(nextPersonas, nextDefaultId, okText) {
        try {
          const saved = await storage().saveConfig({
            personas: nextPersonas,
            default_persona_id: nextDefaultId === undefined
              ? String((state.config && state.config.default_persona_id) || '')
              : nextDefaultId,
          });
          state.config = saved || state.config;
          renderPersonaList();
          if (stCompat) stCompat.configureHost({ config: state.config });
          setPersonaStatus(okText || '马甲已保存', false);
        } catch (err) {
          setPersonaStatus(err && err.message ? err.message : String(err), true);
        }
      }

      renderPersonaList();

      const personaAddBtn = document.getElementById('thPersonaAdd');
      if (personaAddBtn) {
        personaAddBtn.onclick = async () => {
          const personas = currentPersonas();
          const next = personas.concat([{
            id: `persona_${Date.now().toString(36)}`,
            name: `马甲 ${personas.length + 1}`,
            description: '',
            avatar: '',
            bound_card_ids: [],
            updated_at: Date.now(),
            deleted: false,
          }]);
          await persistPersonas(next, undefined, '已新建马甲');
        };
      }

      if (personaListEl) {
        personaListEl.addEventListener('change', async (ev) => {
          const item = ev.target.closest('.th-persona-item');
          if (!item) return;
          const personaId = item.dataset.personaId;
          const personas = currentPersonas();
          const target = personas.find((p) => p.id === personaId);
          if (!target) return;

          const act = ev.target.closest('input[data-persona-act="default"]');
          if (act) {
            await persistPersonas(personas, personaId, '已设为默认马甲');
            return;
          }

          const field = ev.target.closest('[data-persona-field]');
          if (!field) return;
          const key = field.dataset.personaField;
          if (key === 'bound_card_ids') {
            const selected = Array.from(field.selectedOptions || []).map((opt) => String(opt.value));
            target.bound_card_ids = selected;
          } else if (key === 'name') {
            target.name = String(field.value || '').trim();
          } else if (key === 'description') {
            target.description = String(field.value || '');
          } else {
            return;
          }
          target.updated_at = Date.now();
          await persistPersonas(personas, undefined, '马甲已保存');
        });

        personaListEl.addEventListener('click', async (ev) => {
          const btn = ev.target.closest('button[data-persona-act="del"]');
          if (!btn) return;
          const item = btn.closest('.th-persona-item');
          const personaId = item ? item.dataset.personaId : '';
          const personas = currentPersonas();
          const target = personas.find((p) => p.id === personaId);
          if (!target) return;
          if (!(await confirmDialog(`删除马甲「${target.name || '未命名'}」？`))) return;
          const next = personas.filter((p) => p.id !== personaId);
          const defaultId = String((state.config && state.config.default_persona_id) || '');
          await persistPersonas(next, defaultId === personaId ? '' : defaultId, '马甲已删除');
        });
      }

      // ── 酒馆预设管理 ────────────────────────────────────────────────────
      const psSelectEl = document.getElementById('thPsSelect');
      const psEditorEl = document.getElementById('thPsEditor');
      const psStatusEl = document.getElementById('thPsStatus');
      const psImportBtn = document.getElementById('thPsImport');
      const psFileEl = document.getElementById('thPsFile');
      const presetEngine = T.preset || null;

      if (cfg.active_preset_id) state.activePresetId = String(cfg.active_preset_id);

      function setPsStatus(text, isErr) {
        if (!psStatusEl) return;
        psStatusEl.textContent = text || '';
        psStatusEl.className = 'status' + (isErr ? ' err' : ' ok');
      }

      function findPreset(id) {
        return (state.presets || []).find((p) => p && p.id === id) || null;
      }

      function presetOrder(preset) {
        if (presetEngine && typeof presetEngine.resolvePromptOrder === 'function') {
          return presetEngine.resolvePromptOrder(preset || {});
        }
        return Array.isArray(preset && preset.prompt_order) ? preset.prompt_order.slice() : [];
      }

      function presetEditorHtml(preset) {
        if (!preset) {
          return (state.presets || []).length
            ? '<p class="muted">在上方选择一个预设，就能在这里编辑采样参数与提示词块。</p>'
            : '<p class="muted">还没有预设。点上面的按钮导入一个酒馆 Chat Completion 预设 JSON。</p>';
        }
        const prompts = Array.isArray(preset.prompts) ? preset.prompts : [];
        const map = new Map(prompts.map((p) => [String((p && (p.identifier || p.id)) || ''), p]));
        const order = presetOrder(preset);
        const rows = order.map((item, idx) => {
          const prompt = map.get(item.identifier) || {};
          const content = String(prompt.content || '');
          const pos = Number(prompt.injection_position) === 1 ? `@depth ${Number(prompt.injection_depth) || 4}` : '相对顺序';
          // 标题：prompts[].name → marker 中文名 → identifier（导入预设的自定义块 identifier 是 UUID）
          const title = (presetEngine && typeof presetEngine.presetPromptTitle === 'function')
            ? presetEngine.presetPromptTitle(preset, item.identifier)
            : (String(prompt.name || '').trim() || item.identifier);
          return (
            `<div class="th-ps-row" data-ps-idx="${idx}">` +
              `<input type="checkbox" class="th-ps-check" data-ps-act="toggle"` +
                `${item.enabled === false ? '' : ' checked'} aria-label="启用 ${esc(title)}" />` +
              `<span class="th-ps-name" title="${esc(title)}">${esc(title)}</span>` +
              `<span class="th-ps-role">${esc(String(prompt.role || 'system'))} · ${esc(pos)}</span>` +
              '<button type="button" class="th-btn-sm" data-ps-act="up" title="上移">↑</button>' +
              '<button type="button" class="th-btn-sm" data-ps-act="down" title="下移">↓</button>' +
              '<button type="button" class="th-btn-sm" data-ps-act="edit">正文</button>' +
            '</div>' +
            `<div class="th-ps-body" hidden><textarea data-ps-body="${idx}" rows="4" spellcheck="false">${esc(content)}</textarea></div>`
          );
        }).join('');
        const val = (key, fallback) => (preset[key] === null || preset[key] === undefined ? '' : String(preset[key]));
        return (
          '<div class="form-grid">' +
            `<label>Temperature<input type="number" id="thPsTemp" step="0.05" min="0" max="2" placeholder="${esc(String(cfg.temperature ?? 0.9))}" value="${esc(val('temperature'))}" /></label>` +
            `<label>Top P<input type="number" id="thPsTopP" step="0.05" min="0.05" max="1" placeholder="${esc(String(cfg.top_p ?? 0.95))}" value="${esc(val('top_p'))}" /></label>` +
            `<label>最大回复 Token<input type="number" id="thPsMaxTok" step="128" min="64" max="32768" placeholder="${esc(String(cfg.max_tokens ?? 2048))}" value="${esc(val('max_tokens'))}" /></label>` +
            `<label>上下文上限<input type="number" id="thPsMaxCtx" step="1024" min="512" max="1000000" placeholder="32768" value="${esc(val('max_context'))}" /></label>` +
          '</div>' +
          `<div class="th-ps-list">${rows || '<p class="muted">这个预设没有提示词块。</p>'}</div>` +
          '<div class="form-actions">' +
            '<button type="button" class="primary" id="thPsSaveParams">保存预设参数</button>' +
            `<button type="button" class="th-btn-sm danger" id="thPsDelete">删除这个预设</button>` +
            '<span class="status" id="thPsState"></span>' +
          '</div>'
        );
      }

      function renderPresetSection() {
        if (!psSelectEl) return;
        const presets = state.presets || [];
        psSelectEl.innerHTML = ['<option value="">默认无预设</option>']
          .concat(presets.map((p) => (
            `<option value="${esc(p.id)}"${p.id === state.activePresetId ? ' selected' : ''}>${esc(p.name || '未命名预设')}（${Array.isArray(p.prompts) ? p.prompts.length : 0} 块）</option>`
          )))
          .join('');
        if (psEditorEl) psEditorEl.innerHTML = presetEditorHtml(findPreset(state.activePresetId));
      }

      async function persistPreset(preset, okText) {
        try {
          await storage().savePreset(preset);
          await reloadPresets();
          renderPresetSection();
          setPsStatus(okText || '预设已保存', false);
        } catch (err) {
          setPsStatus(err && err.message ? err.message : String(err), true);
        }
      }

      async function setActivePreset(id) {
        state.activePresetId = String(id || '');
        try {
          const saved = await storage().saveConfig({ active_preset_id: state.activePresetId });
          if (saved) state.config = saved;
        } catch (_) { /* 配置保存失败不影响本次选择 */ }
        renderPresetSection();
      }

      // 设置页打开时先拉一遍预设列表
      try {
        await reloadPresets();
      } catch (_) { /* 离线端可能还没有 presets store 之外的实现 */ }
      renderPresetSection();

      if (psSelectEl) {
        psSelectEl.onchange = () => { setActivePreset(psSelectEl.value); };
      }

      if (psImportBtn && psFileEl) {
        psImportBtn.onclick = () => psFileEl.click();
        psFileEl.onchange = async () => {
          let added = 0;
          const files = Array.from(psFileEl.files || []);
          for (const file of files) {
            try {
              const parsed = JSON.parse(await file.text());
              // 酒馆预设 JSON 本身没有 name 字段，用文件名兜底，免得全叫「导入预设」
              const engine = T.preset;
              const named = (engine && typeof engine.applyImportFileName === 'function')
                ? engine.applyImportFileName(parsed, file.name)
                : parsed;
              await storage().savePreset(named);
              added += 1;
            } catch (err) {
              setPsStatus(`${file.name}：${err && err.message ? err.message : String(err)}`, true);
            }
          }
          psFileEl.value = '';
          if (added) {
            await reloadPresets();
            renderPresetSection();
            setPsStatus(`已导入 ${added} 个预设`, false);
          }
        };
      }

      if (psEditorEl) {
        psEditorEl.addEventListener('click', async (ev) => {
          const preset = findPreset(state.activePresetId);
          if (!preset) return;
          const saveBtn = ev.target.closest('#thPsSaveParams');
          if (saveBtn) {
            const readNum = (id) => {
              const el = document.getElementById(id);
              if (!el) return null;
              const raw = String(el.value || '').trim();
              return raw === '' ? null : Number(raw);
            };
            const next = Object.assign({}, preset, {
              temperature: readNum('thPsTemp'),
              top_p: readNum('thPsTopP'),
              max_tokens: readNum('thPsMaxTok'),
              max_context: readNum('thPsMaxCtx'),
            });
            await persistPreset(next, '采样参数已保存');
            return;
          }
          const delBtn = ev.target.closest('#thPsDelete');
          if (delBtn) {
            if (!(await confirmDialog(`删除预设「${preset.name || '未命名'}」？`))) return;
            try {
              await storage().deletePreset(preset.id);
              await reloadPresets();
              if (!findPreset(state.activePresetId)) await setActivePreset('');
              renderPresetSection();
              setPsStatus('预设已删除', false);
            } catch (err) {
              setPsStatus(err && err.message ? err.message : String(err), true);
            }
            return;
          }
          const actBtn = ev.target.closest('button[data-ps-act]');
          if (!actBtn) return;
          const row = actBtn.closest('.th-ps-row');
          const idx = Number(row && row.dataset.psIdx);
          const act = actBtn.dataset.psAct;
          const order = presetOrder(preset);
          if (act === 'up' && idx > 0) {
            const tmp = order[idx - 1];
            order[idx - 1] = order[idx];
            order[idx] = tmp;
            await persistPreset(Object.assign({}, preset, { prompt_order: order }), '已上移');
          } else if (act === 'down' && idx < order.length - 1) {
            const tmp = order[idx + 1];
            order[idx + 1] = order[idx];
            order[idx] = tmp;
            await persistPreset(Object.assign({}, preset, { prompt_order: order }), '已下移');
          } else if (act === 'edit') {
            const body = row.nextElementSibling;
            if (body) body.hidden = !body.hidden;
          }
        });

        psEditorEl.addEventListener('change', async (ev) => {
          const preset = findPreset(state.activePresetId);
          if (!preset) return;
          const toggle = ev.target.closest('input[data-ps-act="toggle"]');
          if (toggle) {
            const row = toggle.closest('.th-ps-row');
            const idx = Number(row && row.dataset.psIdx);
            const order = presetOrder(preset);
            if (!order[idx]) return;
            order[idx] = Object.assign({}, order[idx], { enabled: toggle.checked });
            await persistPreset(Object.assign({}, preset, { prompt_order: order }),
              toggle.checked ? '已启用该提示词块' : '已停用该提示词块');
            return;
          }
          const area = ev.target.closest('textarea[data-ps-body]');
          if (area) {
            const idx = Number(area.dataset.psBody);
            const order = presetOrder(preset);
            const identifier = order[idx] && order[idx].identifier;
            if (!identifier) return;
            const prompts = (Array.isArray(preset.prompts) ? preset.prompts : []).map((p) => {
              const pid = String((p && (p.identifier || p.id)) || '');
              return pid === identifier ? Object.assign({}, p, { content: area.value }) : p;
            });
            await persistPreset(Object.assign({}, preset, { prompts }), '正文已保存');
          }
        });
      }


      // ── 扩展列表：手机离线读 IndexedDB 缓存，PC 读服务端注册表 ──
      if (offlineMode) {
        const extListEl = document.getElementById('thExtList');
        const extStatusEl = document.getElementById('thExtStatus');
        const extStorage = storage();
        const installer = directInstaller;
        const canInstall = Boolean(installer && typeof installer.installFromGitUrl === 'function');

        const setExtStatus = (text, isErr) => {
          if (!extStatusEl) return;
          extStatusEl.textContent = text || '';
          extStatusEl.className = 'status' + (isErr ? ' err' : ' ok');
        };

        const renderCachedExtList = async () => {
          if (!extListEl) return;
          let records = [];
          try {
            records = extStorage && typeof extStorage.listExtensions === 'function'
              ? await extStorage.listExtensions()
              : [];
          } catch (err) {
            extListEl.innerHTML = `<p class="status err">读取已安装扩展失败：${esc(err.message || String(err))}</p>`;
            return;
          }
          if (!records.length) {
            extListEl.innerHTML = canInstall
              ? '<p class="muted">还没有扩展。粘贴上方 Git 链接即可在手机上直接离线安装，或连电脑后点「同步剧场」。</p>'
              : '<p class="muted">手机里还没有扩展。连上电脑后点「同步剧场」，电脑端已安装的扩展会自动同步过来。</p>';
            return;
          }
          extListEl.innerHTML = records.map((record) => {
            const meta = record.meta || {};
            const enabledNow = record.enabled !== false && meta.enabled !== false;
            const canUpdate = canInstall && Boolean(String(meta.repo_url || '').trim());
            const loadErr = (extLoader && typeof extLoader.getLoadError === 'function')
              ? extLoader.getLoadError(record.id)
              : '';
            const isLoaded = (extLoader && typeof extLoader.isLoaded === 'function')
              ? extLoader.isLoaded(record.id)
              : false;
            const stateText = !enabledNow
              ? '未启用'
              : (loadErr ? `加载失败：${loadErr}` : (isLoaded ? '已加载' : '未加载'));
            const stateCls = !enabledNow ? 'muted' : (loadErr ? 'err' : (isLoaded ? 'ok' : 'muted'));
            return (
              `<div class="th-rx-item" data-ext-id="${esc(record.id)}">` +
                `<label class="th-rx-toggle"><input type="checkbox" data-ext-act="toggle" data-ext-id="${esc(record.id)}"${enabledNow ? ' checked' : ''} />` +
                `<span class="th-rx-name">${esc(meta.display_name || record.id)}</span></label>` +
                `<span class="th-rx-meta">v${esc(meta.version || '0.0.0')}${meta.author ? ' · ' + esc(meta.author) : ''} · 离线包</span>` +
                `<span class="th-ext-state ${stateCls}" data-ext-state="${esc(record.id)}">${esc(stateText)}</span>` +
                `<button type="button" class="th-btn-sm" data-ext-act="reload" data-ext-id="${esc(record.id)}">重载</button>` +
                `<button type="button" class="th-btn-sm" data-ext-act="update" data-ext-id="${esc(record.id)}"${canUpdate ? '' : ' disabled title="这条是随电脑同步来的，缺少仓库地址"'}">更新</button>` +
                `<button type="button" class="th-btn-sm danger" data-ext-act="uninstall" data-ext-id="${esc(record.id)}">卸载</button>` +
              '</div>'
            );
          }).join('');
        };

        const installFromUrl = async (url, okPrefix) => {
          const target = String(url || '').trim();
          if (!target) throw new Error('请先粘贴 Git 仓库链接');
          const result = await installer.installFromGitUrl({ url: target });
          const record = (T.offline && typeof T.offline.buildExtensionRecord === 'function')
            ? T.offline.buildExtensionRecord(result, { enabled: true })
            : null;
          if (!record) throw new Error('安装包缺少扩展 id');
          await extStorage.putExtension(record);
          let hotLoaded = false;
          if (extLoader && typeof extLoader.loadCachedExtension === 'function') {
            hotLoaded = await extLoader.loadCachedExtension(record.id);
          }
          await renderCachedExtList();
          const name = (record.meta && record.meta.display_name) || record.id;
          const version = (record.meta && record.meta.version) || '0.0.0';
          setExtStatus(`${okPrefix || '已安装'} ${name}（v${version}）${hotLoaded ? '，已热加载生效' : '，重新进入剧场后加载'}`, false);
          return record;
        };

        renderCachedExtList();

        const extUrlEl = document.getElementById('thExtUrl');
        const extInstallBtn = document.getElementById('thExtInstall');
        if (extInstallBtn && extUrlEl && canInstall) {
          extInstallBtn.onclick = async () => {
            extInstallBtn.disabled = true;
            setExtStatus('正在下载并解压扩展（可能需要几秒）…', false);
            try {
              const record = await installFromUrl(extUrlEl.value, '已安装');
              extUrlEl.value = '';
              return record;
            } catch (err) {
              setExtStatus(err && err.message ? err.message : String(err), true);
            } finally {
              extInstallBtn.disabled = false;
            }
          };
        }

        if (extListEl) {
          extListEl.addEventListener('change', async (ev) => {
            const cb = ev.target.closest('input[data-ext-act="toggle"]');
            if (!cb) return;
            try {
              await extStorage.setExtensionEnabled(cb.dataset.extId, cb.checked);
              setExtStatus(cb.checked
                ? '已启用（重新进入剧场后生效）'
                : '已禁用（重新进入剧场后生效）', false);
            } catch (err) {
              setExtStatus(err.message || String(err), true);
            }
          });

          extListEl.addEventListener('click', async (ev) => {
            const btn = ev.target.closest('button[data-ext-act]');
            if (!btn) return;
            const act = btn.dataset.extAct;
            const id = btn.dataset.extId;
            if (act === 'uninstall') {
              const records = await extStorage.listExtensions({ includeDeleted: true });
              const record = records.find((item) => String(item.id) === String(id));
              const label = record && record.meta && record.meta.display_name ? record.meta.display_name : id;
              if (!(await confirmDialog(`卸载扩展「${label}」？离线包会从手机里删除。`))) return;
              try {
                await extStorage.deleteExtension(id);
                if (extLoader && typeof extLoader.unloadCachedExtension === 'function') {
                  extLoader.unloadCachedExtension(id);
                }
                await renderCachedExtList();
                setExtStatus('已卸载', false);
              } catch (err) {
                setExtStatus(err.message || String(err), true);
              }
              return;
            }
            if (act === 'reload') {
              if (!extLoader || typeof extLoader.reloadExtension !== 'function') {
                setExtStatus('当前版本不支持重载，请更新 App', true);
                return;
              }
              btn.disabled = true;
              setExtStatus('正在重新加载扩展…', false);
              try {
                const ok = await extLoader.reloadExtension(id);
                await renderCachedExtList();
                if (ok) setExtStatus('已重新加载，展开「⋯」菜单确认按钮', false);
                else {
                  const reason = typeof extLoader.getLoadError === 'function' ? extLoader.getLoadError(id) : '';
                  setExtStatus(reason || '重载失败，扩展没有挂载成功', true);
                }
              } catch (err) {
                setExtStatus(err && err.message ? err.message : String(err), true);
              } finally {
                btn.disabled = false;
              }
              return;
            }
            if (act === 'update') {
              if (!canInstall) return;
              const records = await extStorage.listExtensions({ includeDeleted: true });
              const record = records.find((item) => String(item.id) === String(id));
              const repoUrl = String((record && record.meta && record.meta.repo_url) || '').trim();
              if (!repoUrl) {
                setExtStatus('这条扩展是随电脑同步来的，缺少仓库地址；请在电脑端更新后重新同步', true);
                return;
              }
              btn.disabled = true;
              setExtStatus('正在重新下载扩展…', false);
              try {
                await installFromUrl(repoUrl, '已更新');
              } catch (err) {
                setExtStatus(err && err.message ? err.message : String(err), true);
              } finally {
                btn.disabled = false;
              }
            }
          });
        }
      }

      if (!offlineMode && extLoader) {
        const extListEl = document.getElementById('thExtList');
        const extUrlEl = document.getElementById('thExtUrl');
        const extInstallBtn = document.getElementById('thExtInstall');
        const extStatusEl = document.getElementById('thExtStatus');

        const renderExtList = async () => {
          if (!extListEl) return;
          try {
            const list = await extLoader.fetchList();
            if (!list.length) {
              extListEl.innerHTML = '<p class="muted">尚未安装剧场扩展。粘贴上方 Git 链接即可一键安装。</p>';
              return;
            }
            extListEl.innerHTML = list.map((ext) => {
              const err = extLoader.getLoadError(ext.id);
              const errBadge = err ? `<span class="th-ext-err" title="${esc(err)}">加载异常：${esc(err.slice(0, 60))}</span>` : '';
              return (
                `<div class="th-rx-item" data-ext-id="${esc(ext.id)}">` +
                  `<label class="th-rx-toggle"><input type="checkbox" data-ext-act="toggle" data-ext-id="${esc(ext.id)}"${ext.enabled ? ' checked' : ''} />` +
                  `<span class="th-rx-name">${esc(ext.display_name || ext.id)}</span></label>` +
                  `<span class="th-rx-meta">v${esc(ext.version || '0.0.0')}${ext.author ? ' · ' + esc(ext.author) : ''}</span>` +
                  errBadge +
                  `<button type="button" class="th-btn-sm" data-ext-act="update" data-ext-id="${esc(ext.id)}">更新</button>` +
                  `<button type="button" class="th-btn-sm danger" data-ext-act="uninstall" data-ext-id="${esc(ext.id)}">卸载</button>` +
                '</div>'
              );
            }).join('');
          } catch (err) {
            extListEl.innerHTML = `<p class="status err">读取扩展列表失败：${esc(err.message)}</p>`;
          }
        };
        renderExtList();

        if (extInstallBtn) {
          extInstallBtn.onclick = async () => {
            const url = (extUrlEl.value || '').trim();
            if (!url) {
              extStatusEl.textContent = '请先粘贴 Git 仓库链接';
              extStatusEl.className = 'status err';
              return;
            }
            extInstallBtn.disabled = true;
            extStatusEl.textContent = '正在拉取并安装扩展（可能需要几秒）…';
            extStatusEl.className = 'status';
            try {
              const ext = await extLoader.install(url);
              extUrlEl.value = '';
              extStatusEl.textContent = `已安装：${ext.display_name}（v${ext.version}）`;
              extStatusEl.className = 'status ok';
              await renderExtList();
            } catch (err) {
              extStatusEl.textContent = err.message || String(err);
              extStatusEl.className = 'status err';
            } finally {
              extInstallBtn.disabled = false;
            }
          };
        }

        if (extListEl) {
          extListEl.addEventListener('change', async (ev) => {
            const cb = ev.target.closest('input[data-ext-act="toggle"]');
            if (!cb) return;
            try {
              await extLoader.toggle(cb.dataset.extId, cb.checked);
              extStatusEl.textContent = cb.checked ? '已启用扩展' : '已禁用扩展（刷新页面完全卸载脚本）';
              extStatusEl.className = 'status ok';
            } catch (err) {
              extStatusEl.textContent = err.message || String(err);
              extStatusEl.className = 'status err';
            }
          });
          extListEl.addEventListener('click', async (ev) => {
            const btn = ev.target.closest('button[data-ext-act]');
            if (!btn) return;
            const act = btn.dataset.extAct;
            const id = btn.dataset.extId;
            if (act === 'update') {
              btn.disabled = true;
              extStatusEl.textContent = '正在更新扩展…';
              extStatusEl.className = 'status';
              try {
                const updated = await extLoader.update(id);
                extStatusEl.textContent = `已更新至 v${updated.version}，刷新页面生效`;
                extStatusEl.className = 'status ok';
                await renderExtList();
              } catch (err) {
                extStatusEl.textContent = err.message || String(err);
                extStatusEl.className = 'status err';
              } finally {
                btn.disabled = false;
              }
            } else if (act === 'uninstall') {
              const ok = confirmDialog
                ? await confirmDialog('确定卸载这个剧场扩展吗？')
                : window.confirm('确定卸载这个剧场扩展吗？');
              if (!ok) return;
              try {
                await extLoader.uninstall(id);
                extStatusEl.textContent = '已卸载扩展';
                extStatusEl.className = 'status ok';
                await renderExtList();
              } catch (err) {
                extStatusEl.textContent = err.message || String(err);
                extStatusEl.className = 'status err';
              }
            }
          });
        }
      }

      if (offlineMode && T.offline) {
        const syncBtn = document.getElementById('thSyncNow');
        const importApiBtn = document.getElementById('thImportPcApi');
        const syncUrlInput = document.getElementById('thSyncUrl');
        const syncSt = document.getElementById('thSyncStatus');
        if (syncBtn) {
          syncBtn.onclick = async () => {
            syncBtn.disabled = true;
            syncSt.textContent = '正在与电脑端比对同步…';
            syncSt.className = 'status';
            try {
              const r = await T.offline.syncWithPc(storage(), syncUrlInput.value);
              state.cards = await storage().listCards();
              state.activeSession = null;
              syncSt.textContent = `同步完成：拉取 ${r.pulledCards} 张卡 / ${r.pulledSessions} 段会话，上传 ${r.pushedCards} 张卡 / ${r.pushedSessions} 段会话`;
              syncSt.className = 'status ok';
            } catch (err) {
              syncSt.textContent = err.message || String(err);
              syncSt.className = 'status err';
            } finally {
              syncBtn.disabled = false;
            }
          };
        }
        if (importApiBtn) {
          importApiBtn.onclick = async () => {
            importApiBtn.disabled = true;
            syncSt.textContent = '正在从电脑端导入剧场 API 配置…';
            syncSt.className = 'status';
            try {
              state.config = await T.offline.importApiFromPc(storage(), syncUrlInput.value);
              await renderTheaterSettings();
              const nextSt = document.getElementById('thSyncStatus');
              if (nextSt) {
                nextSt.textContent = '已成功导入电脑端剧场 API、人设与全局正则配置';
                nextSt.className = 'status ok';
              }
            } catch (err) {
              syncSt.textContent = err.message || String(err);
              syncSt.className = 'status err';
            } finally {
              importApiBtn.disabled = false;
            }
          };
        }
      }

      document.getElementById('thCfgSave').onclick = async () => {
        const st = document.getElementById('thCfgStatus');
        const payload = {
          use_companion_api: useCompCb ? useCompCb.checked : false,
          base_url: (document.getElementById('thCfgBase').value || '').trim(),
          model: (document.getElementById('thCfgModel').value || '').trim(),
          temperature: Number(document.getElementById('thCfgTemp').value || 0.9),
          top_p: Number(document.getElementById('thCfgTopP').value || 0.95),
          max_tokens: Number(document.getElementById('thCfgMaxTok').value || 2048),
          user_name: (document.getElementById('thCfgUserName').value || '').trim() || '你',
          user_persona: document.getElementById('thCfgUserBio').value || '',
          system_override: document.getElementById('thCfgSys').value || '',
          regex_scripts: globalRegexScripts,
        };
        const rawKey = (document.getElementById('thCfgKey').value || '').trim();
        if (rawKey) payload.api_key = rawKey;
        try {
          state.config = await storage().saveConfig(payload);
          st.textContent = '已保存';
          st.className = 'status ok';
        } catch (err) {
          st.textContent = err.message || String(err);
          st.className = 'status err';
        }
      };
    }

    // 横竖屏 / 窗口宽度跨过 680px 时重新摆放抽屉，避免两端布局串味
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      const mq = window.matchMedia('(max-width: 680px)');
      const onBreakpoint = () => placeSheetForViewport(panelEl);
      if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onBreakpoint);
      else if (typeof mq.addListener === 'function') mq.addListener(onBreakpoint);
    }

    return {
      renderTheaterChat,
      renderTheaterCards,
      renderTheaterLorebooks,
      renderTheaterSettings,
      openCardChat,
      openCardLorebook,
      destroyRunners: () => {
        disposeTheaterSheet();
        if (runnerMgr) runnerMgr.destroyAll();
      },
    };
  }

  T.createController = createController;
})(typeof globalThis !== 'undefined' ? globalThis : this);
