// ── 宿主适配层 ─────────────────────────────────────────────────────────
// 页面只认这一个入口：默认全是空实现，Chrome 应用窗口 / 普通浏览器都能跑。
// 换 WebView2 / pywebview 时由宿主注入（例如 pywebview 的 js_api、
// WebView2 的 postMessage），页面代码不用改：
//     window.host.mic = () => ...      录音/识别（P5）
//     window.host.notify = (t) => ...  系统通知
//     window.host.pickFile = () => ... 原生文件选择
window.host = Object.assign(
  { mic: null, notify: null, pickFile: null },
  window.host || {}
);

// ── 访问令牌 ───────────────────────────────────────────────────────────
// 窗口 URL 带 ?t=<token>；换成 cookie 后立刻从地址栏抹掉，之后所有请求自动带 cookie。
(function bootstrapToken() {
  try {
    const url = new URL(window.location.href);
    const token = url.searchParams.get('t');
    if (!token) return;
    document.cookie =
      'ma_token=' + encodeURIComponent(token) + '; Path=/; SameSite=Strict';
    url.searchParams.delete('t');
    window.history.replaceState(null, '', url.pathname + (url.search || '') + url.hash);
  } catch (_) { /* file:// 或老浏览器：当作没有令牌 */ }
})();

// ── PWA：HTTPS 下注册 service worker ────────────────────────────────
// Chrome 只有在安全上下文（HTTPS）里才允许安装成独立窗口（无地址栏）。
// 局域网/Tailscale 的 http:// 地址会注册失败，这里静默跳过；
// 走 Tailscale Serve 的 https://...ts.net 地址时才会真正装上。
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}

(() => {
  /* 分区索引（脚本）：
       1. 元素与状态
       2. 渲染：消息、正在输入、空状态
       3. 发送 / 事件流 / 连接
       4. 页内确认框
       5. 设置：开始（模型）、习惯、界面偏好
       6. 面板：人格（上下文/人设/工具表）、记忆（会话/检索/笔记）、语音、扩展
       7. 启动：套偏好 + 门禁
  */
  const log = document.getElementById('log');
  const input = document.getElementById('input');
  const sendBtn = document.getElementById('send');
  const attachBtn = document.getElementById('attachBtn');
  const fileInput = document.getElementById('fileInput');
  const docInput = document.getElementById('docInput');
  const attachSheet = document.getElementById('attachSheet');
  const footer = document.querySelector('footer');

  // 附件面板与拖放/粘贴事件监听已迁入 static/features/composer.js

  // —— 侧边栏收起 / 展开（收起后只剩图标，悬停临时展开；状态记在本地）——
  (function initRailToggle() {
    const btn = document.getElementById('railToggle');
    const rail = document.querySelector('.rail');
    if (!btn || !rail) return;
    // 收起时文字是 font-size:0，靠 title 提示每个入口是什么
    document.querySelectorAll('.rail-item').forEach((item) => {
      if (!item.title) item.title = (item.textContent || '').trim();
    });
    const apply = (mini) => {
      rail.classList.toggle('mini', mini);
      document.body.classList.toggle('rail-mini', mini);
      const label = mini ? '展开侧边栏' : '收起侧边栏';
      btn.title = label;
      btn.setAttribute('aria-label', label);
      const text = btn.querySelector('.rail-label');
      if (text) text.textContent = mini ? '展开' : '收起';
      // 通知分段胶囊立即重算（收起后 .mode-switch 改竖排，宽度变化大）
      document.dispatchEvent(new CustomEvent('veyra:rail-change'));
    };
    let mini = false;
    try { mini = localStorage.getItem('ma_rail_mini') === '1'; } catch (_) { /* 隐私模式 */ }
    apply(mini);
    btn.onclick = () => {
      mini = !rail.classList.contains('mini');
      rail.classList.toggle('just-collapsed', mini);
      apply(mini);
      try { localStorage.setItem('ma_rail_mini', mini ? '1' : '0'); } catch (_) { /* 忽略 */ }
    };
    rail.addEventListener('mouseleave', () => {
      rail.classList.remove('just-collapsed');
    });
  })();

  // —— 语音输入：按住说话，松手出字（识别在本地跑，见 voice.js）——
  const micBtn = document.getElementById('micBtn');
  // 手机端：侧栏改成抽屉（2026-11-28）。桌面端完全不生效。
  // 另外手机上没有「收起成图标条」这回事，顺手把 rail-mini 摘掉，
  // 否则抽屉里的文字会被 .rail.mini 的 font-size:0 压没。
  (function initMobileRailDrawer() {
    const sheet = document.querySelector('.shell');
    const openBtn = document.getElementById('railOpen');
    const scrim = document.getElementById('railScrim');
    const rail = document.querySelector('.rail');
    const mobile = window.matchMedia('(max-width: 600px)');
    if (!sheet || !openBtn || !scrim || !rail) return;

    const dropMiniOnMobile = () => {
      if (!mobile.matches) return;
      rail.classList.remove('mini');
      document.body.classList.remove('rail-mini');
    };
    dropMiniOnMobile();

    const setOpen = (open) => {
      sheet.classList.toggle('rail-open', open);
      openBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      rail.inert = mobile.matches && !open;
      if (open) rail.querySelector('.rail-item.active')?.focus();
      else if (rail.contains(document.activeElement)) (document.getElementById('thRailToggle') || openBtn).focus();
    };
    openBtn.setAttribute('aria-controls', rail.id);
    rail.inert = mobile.matches;
    const close = () => setOpen(false);
    // 给返回键逻辑用：手机端抽屉开着时，返回键先关抽屉
    window.__veyraRail = {
      isOpen: () => sheet.classList.contains('rail-open'),
      close,
    };

    openBtn.onclick = () => setOpen(!sheet.classList.contains('rail-open'));
    scrim.onclick = close;
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') close();
    });
    // 手机上选完面板就把抽屉收起来
    sheet.querySelectorAll('.rail-item, #modeSwitch button').forEach((item) => {
      item.addEventListener('click', () => {
        if (mobile.matches) close();
      });
    });
    const onViewportChange = () => {
      dropMiniOnMobile();
      close();
    };
    if (mobile.addEventListener) mobile.addEventListener('change', onViewportChange);
  })();

  // 侧边栏拖宽（2026-11-28，桌面端）：右边缘把手，拖动改宽度，双击复位
  (function initRailResize() {
    const rail = document.querySelector('.rail');
    const grip = document.getElementById('railResizer');
    if (!rail || !grip) return;
    const KEY = 'ma_rail_width';
    const MIN = 150;
    const MAX = 340;
    const mobile = window.matchMedia('(max-width: 600px)');
    const clamp = (w) => Math.max(MIN, Math.min(MAX, Math.round(w)));

    const restore = () => {
      rail.style.removeProperty('width');
      let saved = 0;
      try { saved = Number(localStorage.getItem(KEY)) || 0; } catch (_) { /* 忽略 */ }
      if (saved) rail.style.setProperty('--rail-w', clamp(saved) + 'px');
      else rail.style.removeProperty('--rail-w');
    };
    restore();

    grip.addEventListener('pointerdown', (event) => {
      if (mobile.matches) return;
      event.preventDefault();
      // 收起状态下拖动就先展开，同步更新按钮文案与本地状态
      if (rail.classList.contains('mini')) {
        rail.classList.remove('mini');
        document.body.classList.remove('rail-mini');
        try { localStorage.setItem('ma_rail_mini', '0'); } catch (_) { /* 忽略 */ }
        const tbtn = document.getElementById('railToggle');
        if (tbtn) {
          tbtn.title = '收起侧边栏';
          tbtn.setAttribute('aria-label', '收起侧边栏');
          const lbl = tbtn.querySelector('.rail-label');
          if (lbl) lbl.textContent = '收起';
        }
        document.dispatchEvent(new CustomEvent('veyra:rail-change'));
      }
      document.body.classList.add('rail-resizing');
      const startX = event.clientX;
      const startWidth = rail.getBoundingClientRect().width;

      const move = (ev) => {
        rail.style.setProperty('--rail-w', clamp(startWidth + (ev.clientX - startX)) + 'px');
      };
      const end = () => {
        document.body.classList.remove('rail-resizing');
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', end);
        try {
          localStorage.setItem(KEY, String(Math.round(rail.getBoundingClientRect().width)));
        } catch (_) { /* 忽略 */ }
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', end);
    });

    // 双击把手 = 回到默认宽度
    grip.addEventListener('dblclick', () => {
      rail.style.removeProperty('--rail-w');
      try { localStorage.removeItem(KEY); } catch (_) { /* 忽略 */ }
    });

    // 手机端抽屉有固定宽度，别让内联变量把它顶掉
    const onViewportChange = () => {
      if (mobile.matches) {
        rail.style.removeProperty('--rail-w');
      } else {
        restore();
      }
    };
    if (mobile.addEventListener) mobile.addEventListener('change', onViewportChange);
  })();

  // 选项卡滑动指示胶囊（2026-12-10）：自动托管所有分段选项卡，无需各面板手写位移
  (function initSegmentedGlider() {
    const root = document.querySelector('.shell') || document.getElementById('panel');
    if (!root) return;
    const SELECTOR = '.hb-tabs, .ext-tabs, .appearance-mode, .bubble-styles, .mode-switch, .vp-subtabs';
    let rafId = 0;
    let pendingImmediate = false;
    const ro = typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(() => scheduleSync(true))
      : null;
    // 每个分段容器只 observe 一次；容器自身尺寸变了（侧栏收起 / 悬停展开 / 字号切换）就重算
    const observed = new WeakSet();
    const watch = (el) => {
      if (!ro || !el || observed.has(el)) return;
      observed.add(el);
      ro.observe(el);
    };

    const place = (container, immediate) => {
      watch(container);
      let glider = container.querySelector(':scope > .tab-glider');
      if (!glider) {
        glider = document.createElement('span');
        glider.className = 'tab-glider';
        glider.setAttribute('aria-hidden', 'true');
        container.insertBefore(glider, container.firstChild);
        container.classList.add('has-tab-glider');
        immediate = true;
      }
      const active = container.querySelector(':scope > button.active, :scope > button.on');
      if (!active || !active.offsetWidth) {
        glider.style.opacity = '0';
        return;
      }
      const x = active.offsetLeft;
      const y = active.offsetTop;
      const w = active.offsetWidth;
      const h = active.offsetHeight;
      if (immediate || !glider.classList.contains('is-ready')) {
        glider.classList.remove('is-ready');
        glider.style.transform = 'translate3d(' + x + 'px, ' + y + 'px, 0)';
        glider.style.width = w + 'px';
        glider.style.height = h + 'px';
        glider.style.opacity = '1';
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            if (glider.isConnected) glider.classList.add('is-ready');
          });
        });
      } else {
        glider.style.transform = 'translate3d(' + x + 'px, ' + y + 'px, 0)';
        glider.style.width = w + 'px';
        glider.style.height = h + 'px';
        glider.style.opacity = '1';
      }
    };

    const syncAll = (immediate) => {
      root.querySelectorAll(SELECTOR).forEach((el) => place(el, immediate));
    };

    // immediate 有粘性：同一帧里只要有一次要求瞬时贴位，就不走动画，避免拖尾错位
    const scheduleSync = (immediate) => {
      pendingImmediate = pendingImmediate || Boolean(immediate);
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        const now = pendingImmediate;
        pendingImmediate = false;
        syncAll(now);
      });
    };

    if (typeof MutationObserver !== 'undefined') {
      const obs = new MutationObserver((mutations) => {
        for (const m of mutations) {
          if (m.target && m.target.classList && m.target.classList.contains('tab-glider')) continue;
          if (m.type === 'childList') {
            let ownOnly = true;
            for (const n of m.addedNodes) {
              if (!n.classList || !n.classList.contains('tab-glider')) { ownOnly = false; break; }
            }
            if (ownOnly && m.removedNodes.length === 0) continue;
          }
          scheduleSync(false);
          return;
        }
      });
      obs.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'hidden'] });
    }

    const rail = document.querySelector('.rail');
    watch(root);
    watch(rail);
    if (rail) {
      rail.addEventListener('transitionend', (ev) => {
        if (ev.target === rail && (ev.propertyName === 'width' || ev.propertyName === 'padding-left')) {
          scheduleSync(true);
        }
      });
    }
    document.addEventListener('veyra:rail-change', () => scheduleSync(true));
    window.addEventListener('resize', () => scheduleSync(true));
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => scheduleSync(true));
    }
    scheduleSync(true);
  })();

  // 搜索框按需清除按钮（2026-12-10）：有字时平滑浮现，点 × 清空并触发 input 事件
  (function initSearchClear() {
    const panel = document.getElementById('panel');
    if (!panel) return;
    const SELECTOR = 'input.mm-search-input, input.ps-tool-search';

    const enhance = (input) => {
      if (!input || !input.parentNode) return;
      if (input.parentNode.classList && input.parentNode.classList.contains('search-wrap')) return;
      const wrap = document.createElement('span');
      wrap.className = 'search-wrap' + (input.classList.contains('ps-tool-search') ? ' is-tool-search' : '');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'search-clear';
      btn.setAttribute('aria-label', '清空');
      btn.tabIndex = -1;
      btn.textContent = '\u00d7';

      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      wrap.appendChild(btn);

      const sync = () => {
        const has = input.value.length > 0;
        wrap.classList.toggle('has-value', has);
        btn.tabIndex = has ? 0 : -1;
      };
      input.addEventListener('input', sync);
      input.addEventListener('change', sync);
      btn.addEventListener('click', () => {
        input.value = '';
        sync();
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
      });
      sync();
    };

    const scan = () => {
      panel.querySelectorAll(SELECTOR).forEach(enhance);
    };

    if (typeof MutationObserver !== 'undefined') {
      const obs = new MutationObserver((mutations) => {
        for (const m of mutations) {
          if (m.type === 'childList' && m.addedNodes.length > 0) {
            scan();
            return;
          }
        }
      });
      obs.observe(panel, { childList: true, subtree: true });
    }
    scan();
  })();

  const hintEl = document.querySelector('.hint');
  const hotkeyStatus = document.getElementById('hotkeyStatus');
  const hotkeyStatusText = document.getElementById('hotkeyStatusText');
  const hotkeyCancel = document.getElementById('hotkeyCancel');
  let voicePrefs = {
    voice_mode: 'hold',
    voice_auto_send: true,
    talk_hotkey: 'LeftAlt*2',
    type_hotkey: 'LeftCtrl*2',
  };
  // —— 语音输入与热键（源码拆分在 static/features/voice-input.js） ——
  let voiceCall;
  const { handleHotkey, micInUse, flashHint } = window.VeyraFeatures.voiceInput({
    inCall: () => voiceCall?.active(),
    input,
    micBtn,
    hintEl,
    hotkeyStatus,
    hotkeyStatusText,
    hotkeyCancel,
    getVoicePrefs: () => voicePrefs,
    getBusy: () => busy,
    getPanelEl: () => panelEl,
    setPanel: (name) => setPanel(name),
    send: () => send(),
  });
  const banner = document.getElementById('banner');
  const botNameEl = document.getElementById('botName');
  const modelEl = document.getElementById('model');
  const turnsEl = document.getElementById('turns');
  const modeBtn = document.getElementById('modeBtn');
  const modeMenu = document.getElementById('modeMenu');

  // 纯函数抽到 ui-utils.js（浏览器和 node 共用，node 侧有单测）。
  // 放在最前面声明：下面的 nearBottom() 等工具函数会用到它，不能等到文件末尾才赋值。
  const UIT = window.UiUtils || {};

  let busy = false;
  let botName = '';
  let hasAvatar = false;
  let avatarStamp = 0;   // 换成新头像后加时间戳，避免浏览器拿缓存的旧图
  let avatarKey = '';    // 当前会话 key：头像按会话取（/avatar.png?key=…），没设就回落全局立绘
  let hasUserAvatar = false;   // 主人自己的头像（没有就用 🐾）
  let userAvatarStamp = 0;
  let onBondSessionChange = null;
  let sessionMode = 'work';  // 会话模式：chat = 只聊天，work = 允许动手（服务端按它收窄工具表）

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  // —— 人格/会话切换联动、头像与顶栏模式菜单（源码拆分在 static/features/persona-switcher.js） ——
  const personaState = {
    get botName() { return botName; },
    set botName(v) { botName = v; },
    get hasAvatar() { return hasAvatar; },
    set hasAvatar(v) { hasAvatar = v; },
    get avatarStamp() { return avatarStamp; },
    set avatarStamp(v) { avatarStamp = v; },
    get avatarKey() { return avatarKey; },
    set avatarKey(v) {
      if (v !== avatarKey) voiceCall?.end();
      avatarKey = v;
    },
    get hasUserAvatar() { return hasUserAvatar; },
    set hasUserAvatar(v) { hasUserAvatar = v; },
    get userAvatarStamp() { return userAvatarStamp; },
    set userAvatarStamp(v) { userAvatarStamp = v; },
    get onBondSessionChange() { return onBondSessionChange; },
    set onBondSessionChange(v) { onBondSessionChange = v; },
    get sessionMode() { return sessionMode; },
    set sessionMode(v) { sessionMode = v; },
  };
  const {
    avatarUrl,
    userAvatarUrl,
    openAvatarDialog,
    closeAvatarDialog,
    avatarNode,
    miniNode,
    syncHeaderAvatar,
    syncBondBall,
    refreshAvatarImages,
    refreshUserAvatars,
    applyMode,
    placeModeMenu,
    closeModeMenu,
    switchMode,
    refreshMeta,
    closeMoreMenu,
  } = window.VeyraFeatures.personaSwitcher({
    banner,
    botNameEl,
    modelEl,
    turnsEl,
    modeBtn,
    modeMenu,
    log,
    state: personaState,
    getPanelEl: () => panelEl,
    pickAvatar: (onDone) => pickAvatar(onDone),
    addSystemNote: (source, text) => addSystemNote(source, text),
    loadHistory: () => loadHistory(),
    confirmDialog: (text) => confirmDialog(text),
    setPanel: (name) => setPanel(name),
  });

  // —— 聊天气泡渲染、流式进度、历史加载与滚动锚定（源码拆分在 static/features/message-render.js） ——
  const {
    nearBottom,
    toBottom,
    touchLike,
    emptyState,
    addSystemNote,
    syncTurnStepsBlock,
    addRow,
    addRowOne,
    buildRecallStrip,
    appendMemorySavedBadge,
    showTyping,
    pushTurnProgress,
    pushTurnStep,
    clearStreamRow,
    appendStreamDelta,
    anchorScroll,
    restoreScroll,
    refreshTurnActions,
    openEditLastUser,
    regenerateLast,
    renderHistoryItems,
    loadHistory,
    handleBgTaskEvent,
    syncBgTasks,
    loadBgTasks,
    syncScrollBottomBtn,
    getActiveTurnLog,
    setActiveTurnLog,
    clearTypingRow,
  } = window.VeyraFeatures.messageRender({
    log,
    UIT,
    esc,
    openNote: (note) => setPanel('memory', { note }),
    miniNode: (role) => miniNode(role),
    rowsInLog: () => rowsInLog(),
    speak: (text, bubble, emotion) => speak(text, bubble, emotion),
    stopSpeaking: () => stopSpeaking(),
    setBusy: (on) => setBusy(on),
    getBusy: () => busy,
    getPicking: () => getPicking(),
    getPlayingBubble: () => getPlayingBubble(),
    getTtsClickScope: () => ttsClickScope,
    setPendingLocalUser: (v) => setPendingLocalUser(v),
  });

  // 会话模式与 refreshMeta 已迁入 static/features/persona-switcher.js

  // 历史加载、滚动锚定与轮次操作已迁入 static/features/message-render.js

  // —— 消息右键菜单、多选删除与气泡快捷操作（源码拆分在 static/features/msg-actions.js） ——
  const {
    rowsInLog,
    getPicking,
    exitPickMode,
    getSkipSessionReload,
    setSkipSessionReload,
  } = window.VeyraFeatures.msgActions({
    log,
    anchorScroll,
    loadHistory,
    refreshMeta,
    confirmDialog: (text) => confirmDialog(text),
    addSystemNote,
    regenerateLast,
    openEditLastUser,
  });

  // —— 输入框、附件预览、发送锁与流式中断（源码拆分在 static/features/composer.js） ——
  const {
    setBusy,
    cancelTurn,
    closeSheet,
    renderAttachments,
    addImageFiles,
    addDocFiles,
    autosize,
    send,
    getPendingLocalUser,
    setPendingLocalUser,
  } = window.VeyraFeatures.composer({
    input,
    sendBtn,
    attachBtn,
    fileInput,
    docInput,
    attachSheet,
    footer,
    getBusy: () => busy,
    setBusyState: (v) => { busy = v; },
    addRow,
    clearStreamRow,
    showTyping,
    refreshTurnActions,
    touchLike,
    setActiveTurnLog,
    toBottom: (force) => toBottom(force),
    getPanelEl: () => panelEl,
    setPanel: (name) => setPanel(name),
  });

  // —— 手机端长按桌面图标快捷入口（语音速记 / 今日简报 / 清游戏日常）——
  function runShortcutAction(action) {
    const key = String(action || '').trim();
    if (!key) return false;
    if (key === 'voice') {
      void handleHotkey('voice_toggle');
      return true;
    }
    if (key === 'briefing') {
      setPanel('chat');
      if (!busy) {
        input.value = '帮我整理一份今日简报，汇总今天的待办、提醒和重要约定。';
        autosize();
        void send();
      }
      return true;
    }
    if (key === 'game_queue') {
      setPanel('games');
      return true;
    }
    return false;
  }

  function checkPendingAction() {
    const bridge = window.VeyraAndroidShare;
    if (!bridge || typeof bridge.consumePendingAction !== 'function') return false;
    let action = '';
    try {
      action = bridge.consumePendingAction() || '';
    } catch (_) {
      return false;
    }
    return action ? runShortcutAction(action) : false;
  }

  window.veyraRunShortcutAction = runShortcutAction;
  window.veyraCheckPendingAction = checkPendingAction;
  setTimeout(checkPendingAction, 200);

  // —— SSE 长连接与服务端事件分发（源码拆分在 static/features/sse-client.js） ——
  const { handle, dropEvents, connect, reloadIfFrontendChanged, resync } =
    window.VeyraFeatures.sseClient({
      onCallEvent: ev => voiceCall?.handle(ev),
      inCall: () => voiceCall?.active(),
      banner,
      log,
      input,
      handleHotkey: (action) => handleHotkey(action),
      setPanel: (name) => setPanel(name),
      showCuaConfirm: (id, question) => showCuaConfirm(id, question),
      showToolConfirm: (ev) => showToolConfirm(ev),
      resolveToolConfirm: (id, decision) => resolveToolConfirm(id, decision),
      addRow: (role, text, opts) => addRow(role, text, opts),
      addSystemNote,
      clearStreamRow: () => clearStreamRow(),
      setBusy: (on) => setBusy(on),
      showTyping: (on, doing) => showTyping(on, doing),
      refreshMemoryActive: (key) => refreshMemoryActive(key),
      refreshMeta: () => refreshMeta(),
      loadHistory: () => loadHistory(),
      refreshTurnActions: () => refreshTurnActions(),
      appendStreamDelta: (chunk) => appendStreamDelta(chunk),
      pushTurnProgress: (label) => pushTurnProgress(label),
      pushTurnStep: (step) => pushTurnStep(step),
      speak: (text, bubble, emotion) => speak(text, bubble, emotion),
      touchLike: () => touchLike(),
      toBottom: (force) => toBottom(force),
      appendMemorySavedBadge: (key, items) => appendMemorySavedBadge(key, items),
      emptyState: () => emptyState(),
      getPendingLocalUser,
      setPendingLocalUser,
      getActiveTurnLog,
      setActiveTurnLog,
      getSkipSessionReload,
      setSkipSessionReload,
      getTtsMode: () => ttsMode,
      clearTypingRow,
      handleBgTask: (ev) => {
        handleBgTaskEvent(ev);
        if (ev.task?.kind === 'game_queue') void tasksPanel.onTask();
      },
      handleTaskCard: (ev) => void tasksPanel.onTask(ev),
      resetTasks: () => {
        tasksPanel.close();
        syncBgTasks([]);
        void loadBgTasks();
        if (panelEl.dataset.panel === 'tasks') void tasksPanel.render();
        else void tasksPanel.restore();
      },
      loadBgTasks: () => {
        void tasksPanel.onTask();
        return loadBgTasks();
      },
      exitPickMode: () => exitPickMode(),
      getActiveKey: () => avatarKey || '',
    });

  // —— 朗读（源码拆分在 static/features/tts-player.js） ——
  let ttsBackend = 'off';
  let ttsMode = 'click';
  let ttsClickScope = 'line';   // 点消息时：line = 只念这条 / reply = 念整段回复
  const { stopSpeaking, speak, getPlayingBubble } = window.VeyraFeatures.ttsPlayer({
    state: {
      get ttsBackend() { return ttsBackend; },
      set ttsBackend(v) { ttsBackend = v; },
      get ttsMode() { return ttsMode; },
      set ttsMode(v) { ttsMode = v; },
      get ttsClickScope() { return ttsClickScope; },
      set ttsClickScope(v) { ttsClickScope = v; },
    },
  });

  voiceCall = window.VeyraFeatures.voiceCall({
    canStart() {
      if (appMode !== 'companion' || log.hidden || getPicking()) return false;
      if (micInUse() || busy) {
        flashHint('请先结束当前录音或等伙伴回复后再通话');
        return false;
      }
      return true;
    },
    getName: () => botName,
    getKey: () => avatarKey,
    getAvatar: () => hasAvatar ? avatarUrl() : '',
    busy: () => busy,
    speak, stopSpeaking,
    settings: () => setPanel('voice'),
  });

  // 页内确认框，返回 Promise<boolean>；Esc/点遮罩算取消，Enter 算确定
  function confirmDialog(text) {
    return new Promise((resolve) => {
      const mask = document.getElementById('modalMask');
      const okBtn = document.getElementById('modalOk');
      const cancelBtn = document.getElementById('modalCancel');
      document.getElementById('modalText').textContent = text;
      const finish = (value) => {
        mask.hidden = true;
        document.removeEventListener('keydown', onKey, true);
        okBtn.onclick = cancelBtn.onclick = mask.onclick = null;
        resolve(value);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') { e.preventDefault(); finish(false); }
        else if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      };
      okBtn.onclick = () => finish(true);
      cancelBtn.onclick = () => finish(false);
      mask.onclick = (e) => { if (e.target === mask) finish(false); };
      document.addEventListener('keydown', onKey, true);
      mask.hidden = false;
      cancelBtn.focus();
    });
  }

  // —— 多语言翻译引擎（源码拆分在 static/features/i18n-runtime.js） ——
  const { I18N, setPacks: setI18nPacks, applyI18n, i18nOptionsHtml } =
    window.VeyraFeatures.i18nRuntime({
      UIT,
      escapeHtml: (text) => escapeHtml(text),
    });

  // 开始页的服务商展示信息（后端只给 id/name/base_url/models）
  const PROVIDER_META = {
    deepseek: { mark: 'D', tone: '#3b6ef6', short: 'DeepSeek' },
    qwen: { mark: 'Q', tone: '#7c5cff', short: '通义千问' },
    kimi: { mark: 'K', tone: '#111827', short: 'Kimi' },
    glm: { mark: 'G', tone: '#3b82f6', short: '智谱 GLM' },
    doubao: { mark: 'd', tone: '#3b6ef6', short: '豆包' },
    minimax: { mark: 'M', tone: '#ef4444', short: 'MiniMax' },
    stepfun: { mark: 'S', tone: '#2563eb', short: '阶跃星辰' },
    qianfan: { mark: 'Q', tone: '#dc2626', short: '百度千帆' },
    openrouter: { mark: 'O', tone: '#111827', short: 'OpenRouter' },
    opencode: { mark: 'OC', tone: '#334155', short: 'OpenCode' },
    openai: { mark: '◎', tone: '#111827', short: 'OpenAI' },
    gemini: { mark: '✦', tone: '#8b5cf6', short: 'Gemini' },
    xai: { mark: 'x', tone: '#111827', short: 'xAI' },
    custom: { mark: '⚙', tone: '#6b7280', short: '自定义配置' },
  };
  const PROVIDER_KEY_URLS = {
    deepseek: 'https://platform.deepseek.com/api_keys',
    qwen: 'https://bailian.console.aliyun.com/?apiKey=1',
    kimi: 'https://platform.moonshot.cn/console/api-keys',
    glm: 'https://open.bigmodel.cn/usercenter/apikeys',
    doubao: 'https://console.volcengine.com/ark',
    minimax: 'https://platform.minimaxi.com/user-center/basic-information/interface-key',
    stepfun: 'https://platform.stepfun.com/interface-key',
    qianfan: 'https://console.bce.baidu.com/qianfan/ais/console/applicationConsole/application',
    openrouter: 'https://openrouter.ai/keys',
    opencode: 'https://opencode.ai/console',
    openai: 'https://platform.openai.com/api-keys',
    gemini: 'https://aistudio.google.com/apikey',
    xai: 'https://console.x.ai/',
  };

  // —— 主题预设、外观变量与界面偏好（源码拆分在 static/features/appearance-runtime.js） ——
  const { THEMES, chatPhoto, applyAppearance, applyUi, loadUi, saveUi } =
    window.VeyraFeatures.appearanceRuntime({
      UIT,
      I18N,
      setI18nPacks,
      applyI18n,
      mergeVoicePrefs: (values) => { voicePrefs = Object.assign({}, voicePrefs, values); },
    });

  // 电脑操作要主人点头（Phase 4）：桌宠没开时用这个模态框。
  // 超时（45 秒）自动收起 —— 服务端等不到答复就当"不同意"，不会默认放行。
  function showCuaConfirm(id, question) {
    if (!id) return;
    const old = document.getElementById('cuaConfirmMask');
    if (old) old.remove();
    const mask = document.createElement('div');
    mask.id = 'cuaConfirmMask';
    mask.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:9999;' +
      'display:flex;align-items:center;justify-content:center';
    const box = document.createElement('div');
    box.style.cssText = 'max-width:420px;background:#1b2230;color:#e8eef6;border:2px solid #4a6c8c;' +
      'border-radius:14px;padding:18px 20px;font-size:15px;line-height:1.6;box-shadow:0 10px 30px rgba(0,0,0,.5)';
    const title = document.createElement('div');
    title.textContent = '她想操作你的电脑';
    title.style.cssText = 'font-weight:700;font-size:16px;margin-bottom:8px';
    const text = document.createElement('div');
    text.textContent = question || '允许我操作你的鼠标键盘吗？';
    const hint = document.createElement('div');
    hint.textContent = '你一动鼠标键盘她会立刻停手；任何时候都能在「习惯」里关掉。';
    hint.style.cssText = 'margin-top:10px;opacity:.7;font-size:13px';
    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:10px;margin-top:16px;justify-content:flex-end';
    const finish = async (allow) => {
      mask.remove();
      try {
        await fetch('/api/cua/confirm', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, allow }),
        });
      } catch (_) { /* 服务端等超时也会自己收手 */ }
    };
    const no = document.createElement('button');
    no.textContent = '先不要';
    no.onclick = () => finish(false);
    const yes = document.createElement('button');
    yes.textContent = '允许';
    yes.className = 'primary';
    yes.onclick = () => finish(true);
    row.append(no, yes);
    box.append(title, text, hint, row);
    mask.append(box);
    document.body.append(mask);
    setTimeout(() => { if (mask.isConnected) mask.remove(); }, 45000);
  }

  // 高危工具人工确认卡片（HITL）：直接在对话流里渲染轻量确认条。
  const toolConfirmCards = new Map();
  const TOOL_CONFIRM_LABELS = {
    allow: '已允许本次执行',
    allow_session: '已允许（本会话同类自动放行）',
    deny: '已拒绝执行',
    timeout: '确认超时，已自动拒绝',
    disconnected: '连接中断，已取消',
    cancelled: '已取消操作',
  };

  function resolveToolConfirm(id, decision) {
    if (!id) return;
    const rec = toolConfirmCards.get(id);
    if (!rec) return;
    toolConfirmCards.delete(id);
    if (rec.timer) clearInterval(rec.timer);
    rec.card.classList.add('resolved');
    rec.buttons.forEach((btn) => { btn.disabled = true; });
    rec.statusEl.textContent = TOOL_CONFIRM_LABELS[decision] || '已处理';
  }

  function showToolConfirm(ev) {
    const id = String((ev && ev.id) || '');
    const tool = String((ev && ev.tool) || '');
    if (!id || !tool || !log) return;
    if (toolConfirmCards.has(id)) return;

    const card = document.createElement('div');
    card.className = 'tool-confirm-card';
    card.dataset.confirmId = id;

    const head = document.createElement('div');
    head.className = 'tc-head';
    const title = document.createElement('span');
    title.className = 'tc-title';
    title.textContent = `确认执行高危工具：${tool}`;
    const statusEl = document.createElement('span');
    statusEl.className = 'tc-status';
    let left = Math.max(1, Number((ev && ev.timeout) || 60));
    statusEl.textContent = `${left}s`;
    head.append(title, statusEl);

    const argsEl = document.createElement('div');
    argsEl.className = 'tc-args';
    argsEl.textContent = `参数：${String((ev && ev.args_summary) || '（无参数）')}`;

    const actions = document.createElement('div');
    actions.className = 'tc-actions';
    let submitted = false;
    const submitDecision = async (decision) => {
      if (submitted) return;
      submitted = true;
      resolveToolConfirm(id, decision);
      try {
        await fetch('/api/tool/confirm', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, decision }),
        });
      } catch (_) { /* 服务端超时后也会自动拒绝 */ }
    };

    const denyBtn = document.createElement('button');
    denyBtn.type = 'button';
    denyBtn.textContent = '拒绝';
    denyBtn.onclick = () => submitDecision('deny');

    const sessionBtn = document.createElement('button');
    sessionBtn.type = 'button';
    sessionBtn.textContent = '本会话同类放行';
    sessionBtn.onclick = () => submitDecision('allow_session');

    const allowBtn = document.createElement('button');
    allowBtn.type = 'button';
    allowBtn.className = 'primary';
    allowBtn.textContent = '本次允许';
    allowBtn.onclick = () => submitDecision('allow');

    actions.append(denyBtn, sessionBtn, allowBtn);
    card.append(head, argsEl, actions);
    log.appendChild(card);
    toBottom(true);

    const timer = setInterval(() => {
      left -= 1;
      if (left <= 0) {
        resolveToolConfirm(id, 'timeout');
      } else {
        statusEl.textContent = `${left}s`;
      }
    }, 1000);

    toolConfirmCards.set(id, {
      card,
      statusEl,
      buttons: [denyBtn, sessionBtn, allowBtn],
      timer,
    });
  }


  // —— 习惯：语言 / 字号 / 桌宠 ——
  // —— 头像裁剪与上传（源码拆分在 static/features/avatar-crop.js） ——
  const F = window.VeyraFeatures || {};
  const { uploadUserAvatar, pickAvatar } = typeof F.avatarCrop === 'function'
    ? F.avatarCrop({ getAvatarKey: () => avatarKey })
    : { uploadUserAvatar: async () => {}, pickAvatar: () => {} };

  // —— 左侧栏：对话 / 人格 / 记忆 ——
  const panelEl = document.getElementById('panel');
  const logEl = document.getElementById('log');
  const footerEl = document.querySelector('footer');


  // 纯函数抽到 ui-utils.js（浏览器和 node 共用，node 侧有单测）
  function escapeHtml(text) {
    return UIT.escapeHtml(text);
  }

  // —— 会话列表：切换 / 新建 ——
  function prettyKey(key) {
    return String(key || '').replace(/^web:/, '');
  }


  // —— 各功能面板装配（源码拆分在 static/panels/*.js） ——
  const panelState = {
    get hasAvatar() { return hasAvatar; },
    set hasAvatar(v) { hasAvatar = v; },
    get hasUserAvatar() { return hasUserAvatar; },
    set hasUserAvatar(v) { hasUserAvatar = v; },
    get avatarStamp() { return avatarStamp; },
    set avatarStamp(v) { avatarStamp = v; },
    get userAvatarStamp() { return userAvatarStamp; },
    set userAvatarStamp(v) { userAvatarStamp = v; },
    get botName() { return botName; },
    get voicePrefs() { return voicePrefs; },
    set voicePrefs(v) { voicePrefs = v; },
    get ttsBackend() { return ttsBackend; },
    set ttsBackend(v) { ttsBackend = v; },
    get ttsMode() { return ttsMode; },
    set ttsMode(v) { ttsMode = v; },
    get ttsClickScope() { return ttsClickScope; },
    set ttsClickScope(v) { ttsClickScope = v; },
  };
  const panelCtx = {
    panelEl,
    botNameEl,
    state: panelState,
    PROVIDER_META,
    PROVIDER_KEY_URLS,
    THEMES,
    chatPhoto,
    UIT,
    esc,
    escapeHtml,
    prettyKey,
    confirmDialog,
    saveUi,
    applyUi,
    applyAppearance,
    refreshMeta,
    loadHistory,
    setPanel,
    requestChatBottom,
    i18nOptionsHtml,
    pickAvatar,
    uploadUserAvatar,
    avatarUrl,
    userAvatarUrl,
    syncHeaderAvatar,
    syncBondBall,
    refreshAvatarImages,
    refreshUserAvatars,
  };
  const P = window.VeyraPanels || {};
  const noopPanel = () => {};
  const renderStart = P.start ? P.start(panelCtx) : noopPanel;
  const renderModels = P.models ? P.models(panelCtx) : noopPanel;
  const renderHabits = P.habits ? P.habits(panelCtx) : noopPanel;
  const renderVoice = P.voice ? P.voice(panelCtx) : noopPanel;
  const renderUsage = P.usage ? P.usage(panelCtx) : noopPanel;
  const gamesPanel = P.games ? P.games(panelCtx) : { render: noopPanel, stopPoll: noopPanel };
  const tasksPanel = P.tasks(panelCtx);
  const renderGames = gamesPanel.render;
  const stopGamesPoll = gamesPanel.stopPoll;
  const renderExtensions = P.extensions ? P.extensions(panelCtx) : noopPanel;
  const renderAppearance = P.appearance ? P.appearance(panelCtx) : noopPanel;
  const renderSettings = P.settings ? P.settings(panelCtx) : noopPanel;
  const renderPersona = P.persona ? P.persona(panelCtx) : noopPanel;
  const memoryPanel = P.memory ? P.memory(panelCtx) : { render: noopPanel, refreshActive: noopPanel };
  const renderMemory = memoryPanel.render;
  const refreshMemoryActive = memoryPanel.refreshActive;
  const renderSessions = P.sessions ? P.sessions(panelCtx) : noopPanel;

  function openSettings() {
    setPanel('settings');
  }

  if (panelEl) {
    panelEl.addEventListener('animationend', (e) => {
      if (e.target === panelEl) panelEl.classList.remove('is-entering');
    });
  }

  // 切会话时聊天区可能正被面板挡住（display:none）：此时写 scrollTop 会被忽略，
  // 浏览器还会在重新显示时恢复旧偏移 —— 所以先记标记，等回到聊天界面再贴底。
  // 2026-12-04 用户反馈：从 188 轮的会话切到 398 轮的会话，停在上一段的位置。
  let chatBottomPending = false;
  let mobileBack = null;
  function requestChatBottom() {
    chatBottomPending = true;
  }

  // 2026-12-08：窗口标题随当前面板变化；候选列表与后端 idle_watchdog.MAIN_WINDOW_TITLES 对齐，
  // 保持明确枚举，绝不放宽成通用前缀，避免和「Veyra · 桌宠」撞标题。
  const PANEL_TITLES = {
    chat: 'Veyra · 本地对话',
    start: 'Veyra · 开始',
    habits: 'Veyra · 习惯',
    appearance: 'Veyra · 外观',
    models: 'Veyra · 形象',
    voice: 'Veyra · 语音',
    usage: 'Veyra · 用量',
    persona: 'Veyra · 人格',
    memory: 'Veyra · 记忆',
    extensions: 'Veyra · 扩展',
    games: 'Veyra · 游戏',
    tasks: 'Veyra · 任务',
    settings: 'Veyra · 设置',
    sessions: 'Veyra · 会话',
    'theater-chat': 'Veyra · 剧场对话',
    'theater-cards': 'Veyra · 角色卡库',
    'theater-lorebooks': 'Veyra · 世界书',
    'theater-settings': 'Veyra · 剧场设置',
  };

  // 伙伴侧边栏 4+1 收口后的二级页签映射（保持原有 12 个面板 ID 全部兼容）
  const SUBTAB_GROUPS = {
    appearance: [
      { id: 'appearance', label: '主题与气泡' },
      { id: 'models', label: '形象与桌宠' },
    ],
    settings: [
      { id: 'settings', label: '常规与备份' },
      { id: 'start', label: '模型连接' },
      { id: 'persona', label: '人格' },
      { id: 'voice', label: '语音' },
      { id: 'habits', label: '习惯与定时' },
      { id: 'extensions', label: '扩展与 MCP' },
      { id: 'usage', label: '用量' },
    ],
  };

  const PANEL_PARENT_RAIL = {
    models: 'appearance',
    start: 'settings',
    persona: 'settings',
    voice: 'settings',
    habits: 'settings',
    extensions: 'settings',
    usage: 'settings',
  };

  const subtabsBarEl = document.getElementById('panelSubtabs');
  const modeSwitchEl = document.getElementById('modeSwitch');
  let appMode = 'companion';

  const theaterCtrl = (window.VeyraTheater && typeof window.VeyraTheater.createController === 'function')
    ? window.VeyraTheater.createController({ panelEl, setPanel, confirmDialog })
    : null;

  function isTheaterPanel(name) {
    return typeof name === 'string' && name.startsWith('theater-');
  }

  function renderSubtabs(panelName) {
    if (!subtabsBarEl) return;
    const parent = PANEL_PARENT_RAIL[panelName] || panelName;
    const tabs = SUBTAB_GROUPS[parent];
    if (!tabs || isTheaterPanel(panelName)) {
      subtabsBarEl.hidden = true;
      subtabsBarEl.innerHTML = '';
      return;
    }
    subtabsBarEl.hidden = false;
    let wrap = subtabsBarEl.querySelector('.vp-subtabs');
    if (!wrap || wrap.dataset.group !== parent) {
      subtabsBarEl.innerHTML =
        `<div class="vp-subtabs" data-group="${parent}" role="tablist">` +
        tabs.map((t) => `<button type="button" data-subpanel="${t.id}" role="tab">${t.label}</button>`).join('') +
        '</div>';
      wrap = subtabsBarEl.querySelector('.vp-subtabs');
      wrap.addEventListener('click', (ev) => {
        const btn = ev.target.closest('button[data-subpanel]');
        if (btn) setPanel(btn.dataset.subpanel);
      });
    }
    wrap.querySelectorAll('button[data-subpanel]').forEach((btn) => {
      const on = btn.dataset.subpanel === panelName;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
      if (on && wrap.scrollWidth > wrap.clientWidth) {
        btn.scrollIntoView({ inline: 'nearest', block: 'nearest' });
      }
    });
  }

  function setAppMode(nextMode, options = {}) {
    const mode = nextMode === 'theater' ? 'theater' : 'companion';
    appMode = mode;
    document.body.classList.toggle('mode-theater', mode === 'theater');
    try { localStorage.setItem('veyra_app_mode', mode); } catch (_) { /* 忽略 */ }

    if (modeSwitchEl) {
      modeSwitchEl.querySelectorAll('button[data-app-mode]').forEach((btn) => {
        const on = btn.dataset.appMode === mode;
        btn.classList.toggle('active', on);
        btn.setAttribute('aria-selected', on ? 'true' : 'false');
      });
    }
    document.querySelectorAll('.rail-item[data-mode-group]').forEach((btn) => {
      btn.hidden = btn.dataset.modeGroup !== mode;
    });

    if (mode === 'theater') {
      // 剧场专用：本地打包的 jQuery 3.7.1（伙伴模式一行都不加载）。
      // 这里只负责“一进剧场就开始拉”，等它挂好再跑扩展的时序在 theater-ui / theater-extensions 里。
      const jq = window.VeyraTheater && window.VeyraTheater.jquery;
      if (jq && typeof jq.ensure === 'function') {
        jq.ensure().catch((err) => console.warn('[Theater] 本地 jQuery 加载失败：', err));
      }
    }

    if (!options.skipPanel) {
      const cur = panelEl.dataset.panel || 'chat';
      if (mode === 'theater' && !isTheaterPanel(cur)) {
        setPanel('theater-chat');
      } else if (mode === 'companion' && isTheaterPanel(cur)) {
        if (theaterCtrl && typeof theaterCtrl.destroyRunners === 'function') {
          theaterCtrl.destroyRunners();
        }
        setPanel('chat');
      }
      if (mode === 'companion' && typeof loadBgTasks === 'function') void loadBgTasks();
    }
  }

  if (modeSwitchEl) {
    modeSwitchEl.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-app-mode]');
      if (btn) setAppMode(btn.dataset.appMode);
    });
  }

  function setPanel(name, options = {}) {
    if (name !== 'chat') voiceCall?.end();
    document.getElementById('voiceCallBtn').hidden = name !== 'chat';
    // 切走对话面板时确保退出多选：清掉 .is-selecting 并恢复输入框
    if (name !== 'chat' && typeof exitPickMode === 'function') exitPickMode();
    if (isTheaterPanel(name) && appMode !== 'theater') {
      setAppMode('theater', { skipPanel: true });
    } else if (!isTheaterPanel(name) && appMode !== 'companion') {
      setAppMode('companion', { skipPanel: true });
    }
    if (mobileBack) mobileBack.notePanel(name, Boolean(options && options.fromBack));
    stopGamesPoll();
    tasksPanel.close();
    panelEl.dataset.panel = name;
    if (name !== 'theater-chat') panelEl.classList.remove('panel-theater-stage');
    document.title = PANEL_TITLES[name] || 'Veyra · 本地对话';
    const railTarget = PANEL_PARENT_RAIL[name] || name;
    document.querySelectorAll('.rail-item[data-panel]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.panel === railTarget);
      if (btn.dataset.panel === railTarget) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
    });
    const chat = name === 'chat';
    if (chat) void tasksPanel.restore();
    logEl.hidden = !chat;
    footerEl.hidden = !chat;
    panelEl.hidden = chat;
    renderSubtabs(name);
    if (chat) {
      panelEl.classList.remove('is-entering');
      if (chatBottomPending) {
        chatBottomPending = false;
        // 显示后等一帧再贴底（布局与图片还会长高），连滚两帧确保真的到底
        requestAnimationFrame(() => {
          toBottom(true);
          requestAnimationFrame(() => toBottom(true));
        });
      }
      input.focus();
      if (typeof loadBgTasks === 'function') void loadBgTasks();
      if (typeof syncScrollBottomBtn === 'function') syncScrollBottomBtn();
      return;
    }
    panelEl.classList.remove('is-entering');
    void panelEl.offsetWidth;
    panelEl.classList.add('is-entering');
    if (name === 'theater-chat') return theaterCtrl && theaterCtrl.renderTheaterChat();
    if (name === 'theater-cards') return theaterCtrl && theaterCtrl.renderTheaterCards();
    if (name === 'theater-lorebooks') return theaterCtrl && theaterCtrl.renderTheaterLorebooks();
    if (name === 'theater-settings') return theaterCtrl && theaterCtrl.renderTheaterSettings();
    if (name === 'start') return renderStart();
    if (name === 'habits') return renderHabits();
    if (name === 'appearance') return renderAppearance();
    if (name === 'models') return renderModels();
    if (name === 'voice') return renderVoice();
    if (name === 'usage') return renderUsage();
    if (name === 'extensions') return renderExtensions();
    if (name === 'games') return renderGames();
    if (name === 'tasks') return tasksPanel.render();
    if (name === 'settings') return renderSettings();
    if (name === 'persona') return renderPersona();
    if (name === 'memory') return renderMemory(options.note);
    if (name === 'sessions') return renderSessions();
  }

  document.querySelectorAll('.rail-item[data-panel]').forEach((btn) => {
    btn.addEventListener('click', () => setPanel(btn.dataset.panel));
  });

  const quick = window.VeyraInterface?.mount({
    current: () => panelEl.dataset.panel || 'chat',
    navigate: (name) => {
      if (appMode === 'theater' && !isTheaterPanel(name)) theaterCtrl?.destroyRunners?.();
      return setPanel(name);
    },
  });
  document.getElementById('chatWelcome')?.addEventListener('click', (event) => {
    const key = event.target.closest('[data-welcome]')?.dataset.welcome;
    if (key === 'attach') attachBtn.click();
    if (key === 'tasks' || key === 'sessions') setPanel(key);
  });

  // —— 手机返回键：先关侧边栏，再回上一个面板，别一退就回连接页 ——
  if (typeof F.mobileBack === 'function') {
    mobileBack = F.mobileBack({
      isRailOpen: () => Boolean(window.__veyraRail && window.__veyraRail.isOpen()),
      closeRail: () => {
        if (window.__veyraRail) window.__veyraRail.close();
      },
      getPanel: () => panelEl.dataset.panel || 'chat',
      setPanel: (name) => setPanel(name, { fromBack: true }),
    });
  }
  window.veyraHandleBack = () => quick?.close() || closeSheet() || viewer?.closeViewer() || voiceCall.end() || Boolean(mobileBack?.handle());


  // 启动：先套界面偏好；没接模型就直接停在「开始」
  (async () => {
    await loadUi();    try {
      const o = await (await fetch('/api/onboarding')).json();
      if (!o.configured) setPanel('start');
    } catch (_) { /* 连不上就留在对话 */ }
  })();

  // 顶栏模式切换与更多操作菜单已迁入 static/features/persona-switcher.js

  // —— 心跳：桌面版靠它判断窗口还在不在 ——
  // 窗口一关就没人报到了，服务端 15 秒后自己退出（命令行版没开这个功能）。
  function ping() {
    fetch('/api/ping', { method: 'POST', keepalive: true }).catch(() => {});
  }
  setInterval(ping, 2000);
  document.addEventListener('visibilitychange', () => {
    ping();
    // 从后台回来：后台期间连接多半已经死了，这里主动重建一次
    if (!document.hidden) resync();
  });
  // bfcache 恢复、网络回来，同样要补一次
  window.addEventListener('pageshow', (e) => { if (e.persisted) resync(); });
  window.addEventListener('online', () => resync());
  // Capacitor 壳里 WebView 不一定给 visibilitychange，用原生前后台事件兜一层
  const capApp = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.App;
  if (capApp) {
    capApp.addListener('appStateChange', (state) => {
      if (state && state.isActive) resync();
    });
  }

  // —— 点图片看大图（源码拆分在 static/features/image-viewer.js） ——
  const viewer = F.imageViewer?.({ log, isPicking: () => getPicking() });

  // —— 生物钟（2026-11-29）：30 分钟没有输入就当她在打盹（样式见 styles/polish-and-motion.css 20.5）——
  // 只切 `body.is-idle` 一个类：呼吸放慢、头像压暗，别的一概不动。
  // 用「上次输入时间 + 定时比对」而不是 setTimeout：机器休眠、时钟跳变之后仍然是对。
  const IDLE_AFTER_MS = 30 * 60 * 1000;
  let lastInputAt = Date.now();
  let idleShown = false;
  const noteInput = () => {
    lastInputAt = Date.now();
    if (idleShown) {
      idleShown = false;
      document.body.classList.remove('is-idle');
    }
  };
  ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'].forEach((name) => {
    window.addEventListener(name, noteInput, { passive: true });
  });
  // 从后台切回来也算「动了」：切走期间收不到任何输入事件
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) noteInput();
  });
  setInterval(() => {
    const idle = UIT.isIdle(lastInputAt, Date.now(), IDLE_AFTER_MS);
    if (idle !== idleShown) {
      idleShown = idle;
      document.body.classList.toggle('is-idle', idle);
    }
  }, 15000);

  // —— 夜间色温（2026-11-29）：本地 22:00–06:00 给整个界面盖一层暖色（样式见 styles/polish-and-motion.css 20.6）——
  // 只看本地小时；每分钟对一次表，从后台切回来也对一次（跨过 22:00 的那一分钟不能漏）。
  const NIGHT_START = 22;
  const NIGHT_END = 6;
  const syncNight = () => {
    const night = UIT.isNightHour(new Date().getHours(), NIGHT_START, NIGHT_END);
    document.body.classList.toggle('is-night', night);
  };
  syncNight();
  setInterval(syncNight, 60000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) syncNight();
  });

  // —— 羁绊档案悬浮球（源码拆分在 static/features/bond-drawer.js） ——
  if (typeof F.bondDrawer === 'function') {
    onBondSessionChange = F.bondDrawer({
      getAvatarKey: () => avatarKey,
      escapeHtml,
      UIT,
      botNameEl,
    }) || null;
  }

  // —— 手机软键盘（2026-11-29，五修）——
  // 目标：键盘拉起来的过程中，聊天内容**跟着一起平滑上移**，不能先顿一下再跳。
  // 做法：
  //   1) 只缩了「可视视口」时，把整个壳的高度锁到看得见的那块；
  //   2) 每一次高度变化都立刻处理（不再等 260ms 结算 —— 那就是用户看到的「顿一下」）：
  //      · 贴底 → 每帧钉到 scrollHeight，跟着键盘一起走
  //      · 没贴底 → 这一步矮了多少，scrollTop 就顶多少（底部内容原地不动）
  //   3) 键盘动画期间开一个 rAF 跟随窗口，覆盖「不发 resize 的 WebView」。
  const vv = window.visualViewport;
  let lastLogH = log.clientHeight;
  let logAtBottom = true;      // 用户是不是贴着底（跟着滚动实时更新）
  let followUntil = 0;

  log.addEventListener('scroll', () => {
    logAtBottom = UIT.isNearBottom(log.scrollHeight, log.scrollTop, log.clientHeight, 140);
  }, { passive: true });

  function followKeyboard() {
    const h = log.clientHeight;
    const step = lastLogH - h;
    if (!step) return;
    if (logAtBottom) {
      // 贴底：直接钉到新的底部；每帧都钉，视觉上是跟着键盘一起上移
      log.scrollTop = log.scrollHeight;
    } else {
      // 没贴底：这一步矮了多少就顶多少，底部那段内容原地不动
      log.scrollTop = UIT.anchorScrollTop(log.scrollTop, step, log.scrollHeight - h);
    }
    lastLogH = h;
  }

  function tick() {
    if (performance.now() > followUntil) return;
    followKeyboard();
    requestAnimationFrame(tick);
  }

  function startFollow(ms) {
    followUntil = performance.now() + ms;
    requestAnimationFrame(tick);
  }

  function syncKeyboard() {
    const root = document.documentElement;
    const full = window.innerHeight;
    const visible = vv ? vv.height : full;
    if (vv && visible < full - 80) {
      root.style.setProperty('--app-h', Math.round(visible) + 'px');
      // offsetTop 只在 iOS 那种「可视视口被推下去」的情况非 0；夹一下，别让它把壳推歪
      root.style.setProperty('--app-top', Math.round(Math.max(0, Math.min(64, vv.offsetTop || 0))) + 'px');
    } else {
      root.style.removeProperty('--app-h');
      root.style.removeProperty('--app-top');
    }
    followKeyboard();
  }

  syncKeyboard();
  window.addEventListener('resize', () => {
    syncKeyboard();
    startFollow(700);   // resize 之后继续跟一小段：键盘动画可能还在跑
  });
  if (vv) vv.addEventListener('resize', syncKeyboard);
  // 键盘从 focus 开始拉起：跟 1.2 秒，覆盖动画 + 不发 resize 的 WebView
  input.addEventListener('focus', () => startFollow(1200));

  (async () => {
    await loadUi();    await refreshMeta();
    await loadHistory();
    connect();
    ping();
    input.focus();
    // 支持用 #settings / #theater 直接打开对应模式（也方便截图/排查）
    let savedMode = 'companion';
    try { savedMode = localStorage.getItem('veyra_app_mode') || 'companion'; } catch (_) { /* 忽略 */ }
    if (location.hash === '#settings') openSettings();
    else if (location.hash === '#theater' || savedMode === 'theater') setAppMode('theater');
  })();
})();
