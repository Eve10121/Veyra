// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：SSE 长连接、断线重连与服务端事件分发
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.sseClient = function (ctx) {
    const {
      banner,
      log,
      input,
      handleHotkey,
      setPanel,
      showCuaConfirm,
      showToolConfirm,
      resolveToolConfirm,
      addRow,
      addSystemNote,
      clearStreamRow,
      setBusy,
      showTyping,
      refreshMemoryActive,
      refreshMeta,
      loadHistory,
      refreshTurnActions,
      appendStreamDelta,
      pushTurnProgress,
      pushTurnStep,
      speak,
      touchLike,
      toBottom,
      appendMemorySavedBadge,
      emptyState,
      getPendingLocalUser,
      setPendingLocalUser,
      getActiveTurnLog,
      setActiveTurnLog,
      getSkipSessionReload,
      setSkipSessionReload,
      getTtsMode,
      clearTypingRow,
      handleBgTask,
      loadBgTasks,
      exitPickMode,
      getActiveKey,
    } = ctx;

    let lastEventSeq = 0;
    let lastMessageAt = Date.now();
    let turnSyncing = false;

    function noteEventSeq(ev) {
      const raw = ev && ev._seq;
      const seq = Number(raw);
      if (Number.isFinite(seq) && seq > 0) {
        if (seq <= lastEventSeq) return false;
        lastEventSeq = seq;
      }
      lastMessageAt = Date.now();
      return true;
    }

    async function restoreFromTurnState() {
      try {
        const resp = await fetch('/api/turn-state');
        if (!resp.ok) throw new Error('turn-state');
        const state = await resp.json();
        const seq = Number(state && state.latest_seq);
        if (Number.isFinite(seq) && seq > lastEventSeq) lastEventSeq = seq;
        const active = typeof getActiveKey === 'function' ? String(getActiveKey() || '') : '';
        const sameKey = !active || !state.active_key || active === state.active_key;
        if (state && state.busy && sameKey) {
          clearStreamRow();
          showTyping(false);
          const steps = Array.isArray(state.steps) ? state.steps : [];
          setActiveTurnLog(steps);
          setBusy(true);
          showTyping(true, '');
          const streamText = String(state.stream_text || '');
          if (streamText) appendStreamDelta(streamText);
          refreshTurnActions();
          return true;
        }
      } catch (_) { /* 读不到快照就按历史兜底 */ }
      clearStreamRow();
      showTyping(false);
      setActiveTurnLog([]);
      setBusy(false);
      await loadHistory();
      refreshMeta();
      if (typeof loadBgTasks === 'function') await loadBgTasks();
      refreshTurnActions();
      return false;
    }

    function handle(ev) {
      if (!ev || !ev.type) return;
      if (ev.type === 'resync_required') {
        ctx.onCallEvent?.(ev);
        lastMessageAt = Date.now();
        if (!turnSyncing) {
          turnSyncing = true;
          void restoreFromTurnState().finally(() => { turnSyncing = false; });
        }
        return;
      }
      if (!noteEventSeq(ev)) return;
      ctx.onCallEvent?.(ev);
      if (ev.type === 'hotkey') {
        void handleHotkey(ev.action);
        return;
      }
      if (ev.type === 'panel') {
        // 桌宠右键「设置」：直接把主窗切到对应面板
        if (typeof setPanel === 'function') setPanel(ev.name || 'habits');
        return;
      }
      if (ev.type === 'cua_confirm') {
        // 电脑操作要主人点头（Phase 4）：页面没开桌宠时走这条路
        showCuaConfirm(ev.id || '', ev.question || '');
        return;
      }
      if (ev.type === 'tool_confirm_request') {
        if (typeof showToolConfirm === 'function') {
          showToolConfirm(ev);
        }
        return;
      }
      if (ev.type === 'tool_confirm_resolved') {
        if (typeof resolveToolConfirm === 'function') {
          resolveToolConfirm(ev.id || '', ev.decision || '');
        }
        return;
      }
      if (ev.type === 'user') {
        // 服务端把「主人说的这句」也推出来（2026-11-21）：否则不是本页发的消息，
        // 在别的窗口/手机里根本不存在，只能看到她的回复。
        // 本页刚发的那条已经画过了（pendingLocalUser），跳过，别画两遍。
        if (ev.text && ev.text !== getPendingLocalUser()) {
          addRow('user', ev.text, { images: ev.images || [], at: ev.at });
        }
        setPendingLocalUser('');
        return;
      }
      if (ev.type === 'event') {
        // 扩展事件（到点提醒等）：单独一行，再等她用自己的口吻回
        addSystemNote(ev.source || '扩展', ev.text || '', ev.at);
        return;
      }
      if (ev.type === 'task_card') {
        if (ctx.handleTaskCard) ctx.handleTaskCard(ev);
        return;
      }
      if (ev.type === 'bg_task') {
        if (typeof handleBgTask === 'function') handleBgTask(ev);
        return;
      }
      if (ev.type === 'session') {
        if (ctx.resetTasks) ctx.resetTasks();
        if (typeof exitPickMode === 'function') exitPickMode();
        clearStreamRow();
        setActiveTurnLog([]);
        setBusy(false);
        showTyping(false);
        if (ev.key) refreshMemoryActive(ev.key);
        // 删除操作自己已经重建过，这条事件只用来刷新侧栏，别再重建一遍
        if (getSkipSessionReload()) {
          setSkipSessionReload(false);
          refreshMeta();
          return;
        }
        loadHistory();
        refreshMeta();
        return;
      }
      if (ev.type === 'status') {
        if (ev.state === 'thinking') {
          setBusy(true);
          refreshTurnActions();
          showTyping(true, '');
        } else {
          clearStreamRow();
          showTyping(false);
          setBusy(false);
          refreshTurnActions();
          setPendingLocalUser('');  // 这一轮结束，别把标记留到下一次同话重发
        }
        return;
      }
      if (ev.type === 'delta') {
        appendStreamDelta(ev.text || '');
        return;
      }
      if (ev.type === 'stream_reset') {
        clearStreamRow();
        return;
      }
      if (ev.type === 'step') {
        // 任务过程：思考 / 工具调用 / 命令 / 文件…（新事件带 step 对象，老事件只有 text）
        clearStreamRow();
        pushTurnStep(ev.step || ev.text || '');
        showTyping(true);
        return;
      }
      if (ev.type === 'tool') {
        clearStreamRow();
        const name = ev.name || '';
        const active = getActiveTurnLog();
        const already = active.some(
          (entry) => entry && entry.name === name && entry.status === 'running'
        );
        if (!already) {
          pushTurnStep({
            kind: 'tool',
            label: '工具调用',
            name,
            detail: name,
            status: 'running',
            at: Date.now() / 1000,
          });
        }
        showTyping(true);
        return;
      }
      if (ev.type === 'image') {
        addRow('bot', '', { image: ev.url || ev.data, at: ev.at });
        return;
      }
      if (ev.type === 'reply') {
        const stepsToShow = (ev.steps && ev.steps.length) ? ev.steps : getActiveTurnLog().slice();
        setActiveTurnLog([]);
        clearStreamRow();
        showTyping(false);
        setBusy(false);
        addRow('bot', ev.text || '', {
          at: ev.at,
          actions: ev.actions,
          steps: stepsToShow,
          elapsed: ev.elapsed,
          recalled: ev.recalled,
        });
        refreshTurnActions();
        // 通话自行朗读。挂断后迟到的回复也只写入聊天，不重新出声或抢焦点。
        if (ev.call_id || ctx.inCall?.()) {
          refreshMeta();
          return;
        }
        // 保留伙伴历史，剧场中不朗读委托、不抢输入焦点。
        if (ev.task_followup && document.body.classList.contains('mode-theater')) {
          refreshMeta();
          return;
        }
        if (getTtsMode() === 'auto') speak(ev.text || '', null, ev.emotion || '');
        refreshMeta();
        if (touchLike()) {
          // 手机端别 focus：会重新拉起软键盘，把刚到的回复顶到屏幕外
          input.blur();
          setTimeout(() => toBottom(), 120);  // 等键盘收完再按跟随状态贴底
        } else {
          input.focus();
        }
        return;
      }
      if (ev.type === 'cancelled') {
        const stepsToShow = getActiveTurnLog().slice();
        setActiveTurnLog([]);
        clearStreamRow();
        showTyping(false);
        setBusy(false);
        if ((ev.text || '').trim()) {
          addRow('bot', ev.text, { cancelled: true, steps: stepsToShow, at: ev.at });
        } else {
          addSystemNote('系统', '已停止生成');
          refreshTurnActions();
        }
        refreshMeta();
        return;
      }
      if (ev.type === 'error') {
        setActiveTurnLog([]);
        clearStreamRow();
        showTyping(false);
        setBusy(false);
        addRow('bot', ev.text || '出错了', { error: true });
        refreshTurnActions();
        return;
      }
      if (ev.type === 'memory_saved') {
        appendMemorySavedBadge(ev.key || '', ev.items || []);
        return;
      }
      if (ev.type === 'reset') {
        if (typeof exitPickMode === 'function') exitPickMode();
        log.innerHTML = '';
        clearTypingRow();
        setActiveTurnLog([]);
        clearStreamRow();
        setBusy(false);
        emptyState();
        refreshMeta();
      }
    }

    // 手机切后台 / 锁屏时 Chrome 会把页面冻住：SSE 十有八九已经死了，但 readyState
    // 可能还停在 OPEN，onerror 也不一定补发 —— 光等事件是等不到重连的。
    // 所以每次回到前台都无条件换一条新连接，再按服务端历史把后台期间漏掉的回复补齐。
    let es = null;
    let reconnectTimer = 0;
    let resyncing = false;

    function dropEvents() {
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = 0;
      }
      if (es) {
        try { es.close(); } catch (_) { /* 已经关了 */ }
        es = null;
      }
    }

    function connect() {
      dropEvents();
      const url = `/api/events?since=${encodeURIComponent(lastEventSeq)}`;
      const mine = new EventSource(url);
      es = mine;
      mine.onopen = () => {
        lastMessageAt = Date.now();
        banner.classList.remove('show');
        if (typeof loadBgTasks === 'function') void loadBgTasks();
      };
      mine.onmessage = (e) => {
        if (mine !== es) return; // 旧连接残留的帧别往里灌
        try { handle(JSON.parse(e.data)); } catch (_) { /* 忽略坏帧 */ }
      };
      mine.onerror = () => {
        if (mine !== es) return;
        ctx.onCallEvent?.({ type: 'disconnected' });
        banner.classList.add('show');
        dropEvents();
        // 断开期间可能漏了回复：重连时带 since 续传，必要时按 turn-state/历史补全
        reconnectTimer = setTimeout(() => {
          reconnectTimer = 0;
          if (document.hidden) return;
          void resyncFromServer().finally(() => connect());
        }, 1200);
      };
    }

    // 电脑上改了前端（app.js 的 ?v= 变了）时，光补历史不够：
    // 页面里跑的还是旧的 JS。回前台顺手比一下服务端注入的资源版本，变了就整页重载。
    async function reloadIfFrontendChanged() {
      try {
        const resp = await fetch('/chat.html', { cache: 'no-store' });
        if (!resp.ok) return false;
        const html = await resp.text();
        const want = (html.match(/app\.js\?v=([A-Za-z0-9]+)/) || [])[1];
        const script = document.querySelector('script[src*="app.js"]');
        const have = script
          ? ((script.getAttribute('src') || '').match(/[?&]v=([A-Za-z0-9]+)/) || [])[1]
          : '';
        if (want && have && want !== have) {
          location.reload();
          return true;
        }
      } catch (_) { /* 比不了就算了，别拖累重连 */ }
      return false;
    }

    async function resyncFromServer() {
      if (turnSyncing) return;
      turnSyncing = true;
      try {
        await restoreFromTurnState();
      } finally {
        turnSyncing = false;
      }
    }

    // 回前台：先把可能已经死掉的连接换掉，再把后台期间漏掉的东西补齐
    async function resync() {
      if (resyncing) return;
      resyncing = true;
      try {
        if (await reloadIfFrontendChanged()) return;
        banner.classList.remove('show');
        await restoreFromTurnState();
      } finally {
        resyncing = false;
        connect();
      }
    }

    function checkAliveOnForeground() {
      if (document.hidden) return;
      const closed = !es || (typeof EventSource !== 'undefined' && es.readyState === 2);
      const stale = Date.now() - lastMessageAt > 12000;
      if (closed || stale) void resync();
    }

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) checkAliveOnForeground();
    });
    window.addEventListener('pageshow', () => checkAliveOnForeground());

    // 原生壳（Capacitor）回到前台时直接调这个：WebView 里不一定给 visibilitychange
    window.veyraResync = resync;

    return {
      handle,
      dropEvents,
      connect,
      reloadIfFrontendChanged,
      resync,
      restoreFromTurnState,
      getLastEventSeq: () => lastEventSeq,
    };
  };
})();
