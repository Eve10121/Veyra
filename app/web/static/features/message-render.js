// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：聊天气泡 DOM 构建、流式渲染、历史加载与滚动锚定
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.messageRender = function (ctx) {
    const {
      log,
      UIT,
      esc,
      miniNode,
      rowsInLog,
      speak,
      stopSpeaking,
      setBusy,
      getBusy,
      getPicking,
      getPlayingBubble,
      getTtsClickScope,
      setPendingLocalUser,
    } = ctx;

    let typingRow = null;
    let streamRow = null;
    let streamRaw = '';
    // bulkLoading 期间 addRow / addSystemNote 不滚；重建完只滚一次（或回到原来的位置）。
    let bulkLoading = false;
    let historyRevision = 0;
    let scrollAnchor = null;
    let scrollAnchorUntil = 0;

    // 她一条回复里如果带空行，就当成「分成了几条消息」发出来 —— QQ 时代就是这么发的，
    // 现在这套分段也照做，免得一个气泡里凭空多出一行空白。只拆她（bot），主人的原样。
    // 同一轮回复被拆成多条气泡时，记下「整段文本 + 情绪」：
    // 点任意一条都能按整段朗读（tts.click_scope = reply 时），情绪也统一（2026-12-01）
    const replyGroups = new Map();
    let replyGroupSeq = 0;
    let activeTurnLog = [];
    // 流式防抢滚动：用户向上翻看时不再强行拉回底部，只保留「回到底部」按钮。
    const FOLLOW_THRESHOLD = 48;
    let autoFollow = true;
    const scrollBottomBtn = document.getElementById('chatScrollBottom');
    // 过程栏展开状态记忆与实时秒表（不跨回合丢失用户手动展开）。
    let liveProgressOpen = true;
    let liveProgressTimer = 0;
    const stepStartedAt = new Map();
    // 后台长任务顶部运行条。
    const bgTaskBar = document.getElementById('bgTaskBar');
    const bgTaskPill = bgTaskBar ? (bgTaskBar.querySelector('.bg-task-pill') || bgTaskBar) : null;
    const bgTasks = new Map();
    let bgTaskTimer = 0;
    let bgTaskLeaveTimer = 0;
    let bgRevision = 0;
    let bgTaskHeaderObserver = null;

    // 顶栏高度会随断点、安全区和头衔换行变化；把实际高度同步给悬浮胶囊的 top。
    function syncBgTaskHeaderOffset() {
      if (!bgTaskBar || typeof bgTaskBar.closest !== 'function') return;
      const app = bgTaskBar.closest('.app');
      if (!app) return;
      const header = app.querySelector(':scope > header');
      if (!header || typeof header.getBoundingClientRect !== 'function') return;
      const height = header.getBoundingClientRect().height;
      if (height > 0) app.style.setProperty('--app-header-h', `${height}px`);
    }
    if (bgTaskBar) {
      syncBgTaskHeaderOffset();
      const app = typeof bgTaskBar.closest === 'function' ? bgTaskBar.closest('.app') : null;
      const header = app?.querySelector?.(':scope > header');
      if (header && typeof ResizeObserver !== 'undefined') {
        bgTaskHeaderObserver = new ResizeObserver(syncBgTaskHeaderOffset);
        bgTaskHeaderObserver.observe(header);
      }
      window.addEventListener?.('resize', syncBgTaskHeaderOffset, { passive: true });
    }

    function distanceFromBottom() {
      return Math.max(0, log.scrollHeight - log.scrollTop - log.clientHeight);
    }

    function nearBottom() {
      return distanceFromBottom() <= FOLLOW_THRESHOLD;
    }

    function syncScrollBottomBtn() {
      if (!scrollBottomBtn) return;
      const show = !autoFollow && log.scrollHeight > log.clientHeight + 1;
      scrollBottomBtn.hidden = !show;
      scrollBottomBtn.classList.toggle('is-show', show);
    }

    function syncAutoFollow() {
      autoFollow = nearBottom();
      syncScrollBottomBtn();
    }

    function toBottom(force = false) {
      if (!force && !autoFollow) return;
      if (force) autoFollow = true;
      log.scrollTop = log.scrollHeight;
      syncScrollBottomBtn();
    }

    log.addEventListener('scroll', syncAutoFollow, { passive: true });
    log.addEventListener('wheel', () => {
      window.requestAnimationFrame(syncAutoFollow);
    }, { passive: true });
    log.addEventListener('touchmove', () => {
      window.requestAnimationFrame(syncAutoFollow);
    }, { passive: true });
    if (scrollBottomBtn) {
      scrollBottomBtn.addEventListener('click', () => {
        autoFollow = true;
        log.scrollTop = log.scrollHeight;
        syncScrollBottomBtn();
      });
    }
    syncScrollBottomBtn();

    // —— 后台任务运行条 ——
    function formatBgElapsed(startedAt, fallbackSeconds) {
      let secs = Number(fallbackSeconds) || 0;
      const started = Number(startedAt);
      if (Number.isFinite(started) && started > 0) {
        secs = Math.max(secs, Date.now() / 1000 - started);
      }
      const total = Math.max(0, Math.floor(secs));
      const mm = String(Math.floor(total / 60)).padStart(2, '0');
      const ss = String(total % 60).padStart(2, '0');
      return `${mm}:${ss}`;
    }

    function activeBgTask() {
      return Array.from(bgTasks.values())
        .filter((task) => task && task.status === 'running')
        .sort((a, b) => Number(a.started_at || 0) - Number(b.started_at || 0))[0] || null;
    }

    function syncBgTaskTimer() {
      if (activeBgTask()) {
        if (!bgTaskTimer) bgTaskTimer = setInterval(renderBgTaskBar, 1000);
      } else if (bgTaskTimer) {
        clearInterval(bgTaskTimer);
        bgTaskTimer = 0;
      }
    }

    function renderBgTaskBar() {
      if (!bgTaskBar || !bgTaskPill) return;
      const task = activeBgTask();
      if (!task) {
        if (!bgTaskBar.hidden && !bgTaskLeaveTimer) {
          const finish = () => {
            bgTaskLeaveTimer = 0;
            bgTaskBar.hidden = true;
            bgTaskBar.classList.remove('is-leaving');
            bgTaskPill.innerHTML = '';
            delete bgTaskBar.dataset.taskId;
          };
          if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) finish();
          else {
            bgTaskBar.classList.add('is-leaving');
            bgTaskLeaveTimer = setTimeout(finish, 160);
          }
        }
        return;
      }
      if (bgTaskLeaveTimer) {
        clearTimeout(bgTaskLeaveTimer);
        bgTaskLeaveTimer = 0;
      }
      bgTaskBar.classList.remove('is-leaving');
      const id = String(task.task_id || '');
      if (bgTaskBar.dataset.taskId !== id) {
        bgTaskBar.dataset.taskId = id;
        bgTaskPill.innerHTML =
          '<span class="bg-task-icon" aria-hidden="true">⏳</span>' +
          '<span class="bg-task-title"></span>' +
          '<span class="bg-task-stage"></span>' +
          '<span class="bg-task-time"></span>' +
          '<button type="button" class="bg-task-stop">停止</button>';
      }
      const titleEl = bgTaskPill.querySelector('.bg-task-title');
      const stageEl = bgTaskPill.querySelector('.bg-task-stage');
      const timeEl = bgTaskPill.querySelector('.bg-task-time');
      if (titleEl) titleEl.textContent = task.title || '后台任务';
      if (stageEl) stageEl.textContent = task.stage || '执行中…';
      if (timeEl) timeEl.textContent = formatBgElapsed(task.started_at, task.elapsed_s);
      const stop = bgTaskPill.querySelector('.bg-task-stop');
      if (stop) {
        stop.dataset.taskId = id;
        stop.title = `停止${task.title || '后台任务'}`;
        stop.disabled = !!task.stopping || !!stop.dataset.submitting;
        stop.textContent = task.stopping ? '停止中' : '停止';
      }
      bgTaskBar.hidden = false;
    }

    function syncBgTasks(tasks) {
      bgRevision++;
      bgTasks.clear();
      for (const task of Array.isArray(tasks) ? tasks : []) {
        if (task && task.task_id && task.status === 'running') {
          bgTasks.set(String(task.task_id), task);
        }
      }
      renderBgTaskBar();
      syncBgTaskTimer();
    }

    async function loadBgTasks() {
      const revision = ++bgRevision;
      try {
        const resp = await fetch('/api/bg-tasks');
        if (!resp.ok) return;
        const data = await resp.json();
        if (revision === bgRevision && data && Array.isArray(data.tasks)) syncBgTasks(data.tasks);
      } catch (_) { /* 拿不到就等 SSE 事件，不打扰聊天 */ }
    }

    function handleBgTaskEvent(ev) {
      if (!ev || !ev.task) return;
      bgRevision++;
      const action = String(ev.action || '');
      const task = ev.task;
      const id = String(task.task_id || '');
      if (!id) return;
      if (action === 'start' || action === 'update' || action === 'started' || action === 'progress') {
        if (task.status && task.status !== 'running') return;
        bgTasks.set(id, { ...task, status: 'running' });
      } else if (action === 'finished' || action === 'stopped') {
        bgTasks.delete(id);
      }
      renderBgTaskBar();
      syncBgTaskTimer();
    }

    if (bgTaskBar) {
      bgTaskBar.addEventListener('click', async (event) => {
        const btn = event.target && event.target.closest
          ? event.target.closest('.bg-task-stop')
          : null;
        if (!btn) return;
        const id = String(btn.dataset.taskId || '');
        if (!id) return;
        btn.dataset.submitting = '1';
        btn.disabled = true;
        const revision = bgRevision;
        try {
          const resp = await fetch(`/api/bg-tasks/${encodeURIComponent(id)}/stop`, { method: 'POST' });
          const data = await resp.json().catch(() => ({}));
          if (revision !== bgRevision) return;
          if (data && Array.isArray(data.tasks)) syncBgTasks(data.tasks);
          else if (resp.ok && data?.ok) {
            bgTasks.delete(id);
            renderBgTaskBar();
            syncBgTaskTimer();
          }
        } catch (_) { /* 网络错误保留任务，允许重试 */ }
        finally {
          delete btn.dataset.submitting;
          btn.disabled = !!bgTasks.get(id)?.stopping;
        }
      });
    }

    // 触屏设备（手机/平板）：软键盘会盖住刚到的回复。
    // 用「粗指针」判断比用屏幕宽度可靠——横屏手机也能认出来。
    function touchLike() {
      try {
        return window.matchMedia('(pointer: coarse)').matches;
      } catch (_) {
        return 'ontouchstart' in window;
      }
    }

    const CHAT_GAP_MS = 5 * 60 * 1000;
    let lastChatTime = null;
    let dateTimer = 0;

    function scheduleDateRefresh() {
      const now = new Date();
      const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
      dateTimer = window.setTimeout(() => {
        log.querySelectorAll('.chat-time').forEach((label) => {
          label.textContent = UIT.fmtWhen(Date.parse(label.dateTime) / 1000, null, true);
        });
        scheduleDateRefresh();
      }, midnight - now);
    }

    // 按整条消息计时，拆成多段气泡、附图、流式占位都不额外插入分隔。
    function appendChatTime(at) {
      const when = new Date(at * 1000);
      const previous = lastChatTime;
      if (!(at > 0) || !Number.isFinite(when.getTime())) {
        lastChatTime = null;
        return;
      }
      lastChatTime = when;
      if (previous && when.toDateString() === previous.toDateString() && when - previous < CHAT_GAP_MS) return;
      const label = document.createElement('time');
      label.className = 'chat-time';
      label.dateTime = when.toISOString();
      label.textContent = UIT.fmtWhen(at, null, true);
      log.appendChild(label);
      if (!dateTimer) scheduleDateRefresh();
    }

    // 空会话什么都不显示（以前是一张大图 + 「在这里」，用户嫌多余，2026-11-16 去掉）
    function emptyState() {
      historyRevision++;
      log.innerHTML = '';
      replyGroups.clear();
      typingRow = streamRow = null;
      streamRaw = '';
      stepStartedAt.clear();
      stopLiveTimer();
      lastChatTime = null;
      window.clearTimeout(dateTimer);
      dateTimer = 0;
      autoFollow = true;
      syncScrollBottomBtn();
    }

    function addSystemNote(source, text, at) {
      if (!bulkLoading) historyRevision++;
      if (!bulkLoading && at) appendChatTime(at);
      // 事件行的正文带「（事件·来源）」前缀，页面上只显示内容本身
      const body = String(text || '').replace(/^（事件·[^）]+）/, '');
      const note = document.createElement('div');
      note.className = 'sysnote';
      note.innerHTML =
        `<span class="sysnote-tag">${esc(source)}</span>` + `<span>${esc(body)}</span>`;
      log.append(note);
      if (!bulkLoading) toBottom();
      return note;
    }

    const STEP_ICONS = {
      think: '💭', shell: '⌘', file: '📄', web: '🌐',
      desktop: '🖱', game: '🎮', memory: '🧠', tool: '🔧',
    };

    function normalizeStep(step, index) {
      if (typeof step === 'string') {
        return { id: `s${index}`, kind: 'think', label: '思考', detail: step, status: 'done' };
      }
      return step && typeof step === 'object' ? step : {};
    }

    function stepStartSeconds(item, nowMs = Date.now()) {
      const id = item && item.id !== undefined && item.id !== null ? String(item.id) : '';
      if (id && stepStartedAt.has(id)) return stepStartedAt.get(id);
      const at = Number(item && item.at);
      const value = Number.isFinite(at) && at > 0 ? at : nowMs / 1000;
      if (id) stepStartedAt.set(id, value);
      return value;
    }

    function stepElapsedSeconds(item, nowMs = Date.now()) {
      if (!item) return 0;
      if (item.elapsed !== undefined && item.elapsed !== null && item.elapsed !== '') {
        const done = Number(item.elapsed);
        if (Number.isFinite(done)) return Math.max(0, done);
      }
      if (item.status === 'running') {
        return Math.max(0, nowMs / 1000 - stepStartSeconds(item, nowMs));
      }
      return 0;
    }

    function turnElapsedSeconds(stepsList, nowMs = Date.now()) {
      const list = Array.isArray(stepsList) ? stepsList : [];
      let earliest = Infinity;
      let maxDone = 0;
      let running = false;
      for (const item of list) {
        if (!item || typeof item !== 'object') continue;
        let at = Number(item.at);
        if (item.status === 'running') {
          running = true;
          // 缺 at 的 running 步骤用本地记录的开始时刻，和子步骤秒表保持同一基准
          if (!Number.isFinite(at) || at <= 0) at = stepStartSeconds(item, nowMs);
        }
        if (Number.isFinite(at) && at > 0 && at < earliest) earliest = at;
        if (item.status !== 'running' && item.elapsed !== undefined && item.elapsed !== null && item.elapsed !== '') {
          const done = Number(item.elapsed);
          if (Number.isFinite(done)) maxDone = Math.max(maxDone, done);
        }
      }
      if (running && Number.isFinite(earliest)) {
        return Math.max(0, nowMs / 1000 - earliest);
      }
      return maxDone;
    }

    function stepMetaText(item, nowMs = Date.now()) {
      if (!item) return '';
      if (item.status === 'running') {
        const who = item.name || item.label || '工具';
        return `正在执行 ${who} · ${stepElapsedSeconds(item, nowMs).toFixed(1)}s`;
      }
      if (item.elapsed !== undefined && item.elapsed !== null && item.elapsed !== '') {
        const secs = Number(item.elapsed);
        if (Number.isFinite(secs)) return `${secs.toFixed(1)}s`;
      }
      if (item.status === 'error') return '失败';
      if (item.status === 'done') return '完成';
      return '';
    }

    function recallSourceLabel(item) {
      const source = String((item && item.source) || '');
      if (source === 'profile') {
        const slot = String((item && item.slot) || '').trim();
        return slot ? `档案·${slot}` : '档案';
      }
      if (source === 'recall') return '往事';
      if (source === 'kb') return '知识库';
      return source || '记忆';
    }

    function recallRowText(item) {
      if (!item) return '';
      if (item.source === 'profile') return String(item.text || '');
      if (item.source === 'kb') {
        const title = String(item.title || '').trim();
        const snippet = String(item.snippet || '').trim();
        return title ? `${title}：${snippet}` : snippet;
      }
      const snippet = String(item.snippet || '').trim();
      const date = String(item.date || '').trim();
      return date ? `${snippet}${snippet ? ' · ' : ''}${date}` : snippet;
    }

    function setRecallForgetButton(actions, item) {
      if (!actions) return;
      actions.textContent = '';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'recall-forget';
      btn.textContent = '忘掉';
      btn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        void forgetRecallItem(actions, item, btn);
      });
      actions.appendChild(btn);
    }

    async function postRecallForget(item, undo) {
      const body = {
        key: String((item && item.key) || ''),
        slot: String((item && item.slot) || ''),
        text: String((item && item.text) || ''),
      };
      if (undo) body.undo = true;
      const resp = await fetch('/api/memory/profile/forget', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data || !data.ok) {
        throw new Error((data && data.error) || `HTTP ${resp.status}`);
      }
      return data;
    }

    async function forgetRecallItem(actions, item, btn) {
      if (btn) btn.disabled = true;
      try {
        await postRecallForget(item, false);
        const row = actions.closest ? actions.closest('.recall-row') : null;
        if (row) row.classList.add('is-forgotten');
        actions.textContent = '';
        const tag = document.createElement('span');
        tag.className = 'recall-forgotten';
        tag.textContent = '已忘掉';
        const undo = document.createElement('button');
        undo.type = 'button';
        undo.className = 'recall-undo';
        undo.textContent = '撤销';
        undo.addEventListener('click', (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          void undoRecallForget(actions, item, undo);
        });
        actions.appendChild(tag);
        actions.appendChild(undo);
      } catch (_) {
        if (btn) btn.disabled = false;
      }
    }

    async function undoRecallForget(actions, item, btn) {
      if (btn) btn.disabled = true;
      try {
        await postRecallForget(item, true);
        const row = actions.closest ? actions.closest('.recall-row') : null;
        if (row) row.classList.remove('is-forgotten');
        setRecallForgetButton(actions, item);
      } catch (_) {
        if (btn) btn.disabled = false;
      }
    }

    function renderRecallList(items) {
      const list = Array.isArray(items) ? items : [];
      const wrap = document.createElement('div');
      wrap.className = 'proc-recall';
      list.forEach((raw) => {
        const item = raw && typeof raw === 'object' ? raw : {};
        const row = document.createElement('div');
        row.className = 'recall-row' + (item.source === 'profile' ? ' is-profile' : '');
        row.dataset.source = String(item.source || '');
        const badge = document.createElement('span');
        badge.className = 'recall-source';
        badge.textContent = recallSourceLabel(item);
        const text = document.createElement('span');
        text.className = 'recall-text';
        text.textContent = recallRowText(item);
        row.appendChild(badge);
        row.appendChild(text);
        if (item.source === 'profile') {
          const actions = document.createElement('span');
          actions.className = 'recall-actions';
          setRecallForgetButton(actions, item);
          row.appendChild(actions);
        }
        wrap.appendChild(row);
      });
      return wrap;
    }

    function makeStepRow(step, index) {
      const item = normalizeStep(step, index);
      const row = document.createElement('div');
      row.className = 'proc-step' + (item.status ? ` is-${item.status}` : '');
      row.dataset.stepIndex = String(index);
      if (item.id !== undefined && item.id !== null) row.dataset.stepId = String(item.id);
      const icon = document.createElement('span');
      icon.className = 'proc-icon';
      icon.textContent = STEP_ICONS[item.kind] || STEP_ICONS.tool;
      const body = document.createElement('div');
      body.className = 'proc-body';
      const head = document.createElement('div');
      head.className = 'proc-head';
      const state = document.createElement('span');
      state.className = 'proc-state';
      if (item.status === 'running') {
        const dot = document.createElement('span');
        dot.className = 'proc-dot';
        dot.setAttribute('aria-hidden', 'true');
        state.appendChild(dot);
      } else if (item.status === 'error') {
        state.textContent = '✗';
        state.setAttribute('aria-label', '失败');
      } else if (['pending', 'unknown', 'paused'].includes(item.status)) {
        state.textContent = item.status === 'paused' ? 'Ⅱ' : '?';
        state.setAttribute('aria-label', item.status === 'paused' ? '已暂停' : '待核实');
      } else if (item.status === 'done') {
        state.textContent = '✓';
        state.setAttribute('aria-label', '完成');
      }
      head.appendChild(state);
      const label = document.createElement('span');
      label.className = 'proc-label';
      label.textContent = item.label || '过程';
      head.appendChild(label);
      if (item.name && item.name !== item.label) {
        const name = document.createElement('span');
        name.className = 'proc-name';
        name.textContent = item.name;
        head.appendChild(name);
      }
      const meta = document.createElement('span');
      meta.className = 'proc-meta';
      meta.textContent = stepMetaText(item);
      head.appendChild(meta);
      body.appendChild(head);
      if (item.detail) {
        const detail = document.createElement('div');
        detail.className = 'proc-detail';
        detail.textContent = item.detail;
        body.appendChild(detail);
      }
      if (item.summary) {
        const result = document.createElement('div');
        result.className = 'proc-result';
        result.textContent = item.summary;
        body.appendChild(result);
      }
      if (Array.isArray(item.recalled) && item.recalled.length) {
        // 本轮命中的长期档案 / 往事 / 知识库条目：默认随过程栏折叠，展开可见
        body.appendChild(renderRecallList(item.recalled));
      }
      const moreText = [item.detail_full, item.summary].filter(Boolean).join('\n\n');
      if (moreText && (item.detail_full || item.summary)) {
        const more = document.createElement('div');
        more.className = 'proc-more';
        more.textContent = moreText;
        body.appendChild(more);
        row.classList.add('has-more');
        row.addEventListener('click', () => row.classList.toggle('open'));
      }
      row.append(icon, body);
      return row;
    }

    function stepsSummaryText(stepsList, elapsed) {
      const list = Array.isArray(stepsList) ? stepsList : [];
      const runningIndex = list.findIndex((item) => item && item.status === 'running');
      if (runningIndex >= 0) {
        return `过程 · 第 ${runningIndex + 1} 步进行中 · ${turnElapsedSeconds(list).toFixed(1)}s`;
      }
      return `过程 · ${list.length} 步` + (elapsed ? ` · ${elapsed}s` : '');
    }

    function syncTurnStepsBlock(box, stepsList, elapsed) {
      if (!box || !stepsList || !stepsList.length) return;
      let det = box.querySelector('details.steps');
      if (!det) {
        det = document.createElement('details');
        det.className = 'steps';
        const bubble = box.querySelector('.bubble');
        if (bubble) box.insertBefore(det, bubble);
        else box.appendChild(det);
      }
      const wasOpen = Boolean(det.open);
      det.innerHTML = '';
      const sum = document.createElement('summary');
      sum.textContent = stepsSummaryText(stepsList, elapsed);
      det.appendChild(sum);
      stepsList.forEach((step, index) => det.appendChild(makeStepRow(step, index)));
      det.open = wasOpen;
    }

    // 实时回复和历史都保留 steps。只认随手记扩展的写入回执，不根据聊天正文猜测。
    function savedNotes(steps) {
      const notes = [];
      for (const step of Array.isArray(steps) ? steps : []) {
        if (step?.name !== 'remember' || step.status !== 'done') continue;
        const receipt = /^(?:【查询于 (\d{2}-\d{2} \d{2}:\d{2}):\d{2}】)?记到「随手记」里了：/.exec(step.summary || '');
        const args = step.detail_full || '';
        if (!receipt || typeof args !== 'string' || !args.startsWith('text: ')) continue;
        const text = args.slice(6).replace(/\r\n?/g, '\n').trim();
        if (text) notes.push({ text, stamp: receipt[1], at: step.at, clipped: Array.from(args).length >= 800 });
      }
      return notes;
    }

    function addRow(role, text, opts = {}) {
      if (!bulkLoading) historyRevision++;
      if (!bulkLoading && !opts.error) appendChatTime(opts.at ?? Math.floor(Date.now() / 1000));
      const notes = role === 'bot' ? savedNotes(opts.steps) : [];
      const raw = String(text ?? '');
      const isRich = role !== 'user' && typeof UIT.hasRichMarkdown === 'function' && UIT.hasRichMarkdown(raw);
      if (role !== 'user' && raw.trim() && !isRich) {
        // 和内核 split_messages 同一条规则：换行就是另一条消息，最多 4 条（富文本代码块保持完整）
        const parts = UIT.splitBubbles(raw, 4);
        if (parts.length > 1) {
          const gid = 'rg' + (++replyGroupSeq);
          replyGroups.set(gid, { text: raw, emotion: opts.emotion || '' });
          const head = { ...opts, msg: gid };
          delete head.elapsed;  // 耗时与已停止标记挂最后一条上
          delete head.cancelled;
          delete head.actions;
          delete head.recalled;
          let last = null;
          parts.forEach((part, index) => {
            // 情绪（和分组号）跟着**每一条**走：以前只给第一条，
            // 点第二、三条时 /api/tts 收到空情绪，就用回主音色（2026-12-01 修）
            const extra = index === 0 ? head : { emotion: opts.emotion, msg: gid };
            if (index === parts.length - 1) {
              extra.notes = notes;
              if (opts.elapsed) extra.elapsed = opts.elapsed;
              if (opts.cancelled) extra.cancelled = opts.cancelled;
              if (opts.actions) extra.actions = opts.actions;
              if (opts.recalled) extra.recalled = opts.recalled;
            }
            last = addRowOne(role, part, extra);
          });
          return last;
        }
      }
      return addRowOne(role, text, { ...opts, notes });
    }

    function addRowOne(role, text, opts = {}) {
      const wrap = document.createElement('div');
      wrap.className = 'row ' + (role === 'user' ? 'user' : 'bot');
      if (role === 'user' && text) wrap.dataset.rawText = String(text);
      if (text) window.VeyraFeatures.feedback.messageText.set(wrap, String(text));

      const mini = miniNode(role);

      const box = document.createElement('div');
      box.className = 'box';
      const bubble = document.createElement('div');
      const isRich = role !== 'user' && typeof UIT.hasRichMarkdown === 'function' && UIT.hasRichMarkdown(text);
      bubble.className = 'bubble' + (opts.error ? ' err' : '') + (isRich ? ' is-md' : '');
      // 情绪只来自模型标签（[[emotion:…]]），点朗读时带给 /api/tts 选音色（2026-11-30）
      bubble.dataset.emotion = String(opts.emotion || '');
      // 同一轮回复的分组号：决定「点一条念整段」时读哪一段（2026-12-01）
      bubble.dataset.msg = String(opts.msg || '');
      if (text) {
        bubble.innerHTML = (role !== 'user' && typeof UIT.renderMarkdown === 'function')
          ? UIT.renderMarkdown(text)
          : esc(text);
      } else if (!opts.image && !(opts.images && opts.images.length)) {
        bubble.textContent = '（没说话）';
      }
      box.appendChild(bubble);
      if (opts.steps && opts.steps.length) {
        // 她这一轮每步的判断/工具调用，默认收起来，想看再点开
        syncTurnStepsBlock(box, opts.steps, opts.elapsed);
      }
      if (role !== 'user' && text) {
        // 点她的消息才念：点复制按钮、外链或代码块时不触发朗读
        bubble.classList.add('speakable');
        bubble.title = '点一下听她念';
        bubble.addEventListener('click', (event) => {
          if (event.target && event.target.closest('.md-copy, .md-link, pre, code')) return;
          if (window.getSelection && String(window.getSelection()).length) return;
          if (getPlayingBubble() === bubble) { stopSpeaking(); return; }
          // 念整段（tts.click_scope = reply）：同一轮拆出来的气泡共用一段文本和一个情绪
          const gid = bubble.dataset.msg || '';
          const group = gid ? replyGroups.get(gid) : null;
          if (getTtsClickScope() === 'reply' && group && group.text) {
            speak(group.text, bubble, group.emotion || bubble.dataset.emotion || '');
            return;
          }
          speak(text, bubble, bubble.dataset.emotion || '');
        });
      }
      if (opts.image) {
        const img = document.createElement('img');
        img.className = 'shot';
        img.alt = '查看对话图片';
        img.tabIndex = 0;
        img.setAttribute('role', 'button');
        img.src = opts.image;
        img.onload = () => toBottom();
        box.appendChild(img);
      }
      if (opts.images && opts.images.length) {
        const strip = document.createElement('div');
        strip.className = 'attach-strip' + (role === 'user' ? ' mine' : '');
        opts.images.forEach((src) => {
          const img = document.createElement('img');
          img.className = 'attach-thumb';
          img.src = src;
          img.alt = '查看附件图片';
          img.tabIndex = 0;
          img.setAttribute('role', 'button');
          img.onload = () => toBottom();
          strip.appendChild(img);
        });
        box.appendChild(strip);
      }
      if (opts.actions?.length || opts.notes?.length) {
        const meta = document.createElement('div');
        meta.className = 'meta-line';
        (opts.actions || []).slice(-6).forEach(([name]) => {
          const chip = document.createElement('span');
          chip.className = 'chip';
          chip.textContent = name;
          meta.appendChild(chip);
        });
        (opts.notes || []).forEach((note, i) => {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'note-link';
          button.textContent = opts.notes.length === 1 ? '查看笔记' : `查看笔记 ${i + 1}`;
          button.title = note.text.slice(0, 60);
          button.onclick = () => { if (!getPicking()) ctx.openNote(note); };
          meta.appendChild(button);
        });
        box.appendChild(meta);
      }
      if (opts.cancelled) {
        const meta = document.createElement('div');
        meta.className = 'meta-line cancelled';
        meta.textContent = '已停止';
        box.appendChild(meta);
      } else if (opts.elapsed && !(opts.steps && opts.steps.length)) {
        // 过程块已经显示本轮耗时，气泡下方不再重复同一时长。
        const meta = document.createElement('div');
        meta.className = 'meta-line';
        meta.textContent = `${opts.elapsed}s`;
        box.appendChild(meta);
      }
      if (opts.recalled && (opts.recalled.archive || opts.recalled.digests || (opts.recalled.notes && opts.recalled.notes.length))) {
        const strip = buildRecallStrip(opts.recalled);
        if (strip) box.appendChild(strip);
      }

      // 带图的消息行：头像要跟第一行走，不然一张大图会把头像顶到底部，
      // 看起来就像这条消息没有头像（2026-11-18 用户实机反馈）。
      if (opts.image || (opts.images && opts.images.length)) {
        wrap.classList.add('has-media');
      }
      wrap.appendChild(mini);
      wrap.appendChild(box);
      log.appendChild(wrap);
      if (!bulkLoading) {
        refreshTurnActions();
        toBottom();
      }
      return wrap;
    }

    function buildRecallStrip(recalled) {
      if (!recalled) return null;
      const parts = [];
      const total = Number(recalled.archive || 0) + Number(recalled.digests || 0);
      if (total > 0) parts.push(`${total} 条记录`);
      if (Array.isArray(recalled.notes) && recalled.notes.length) {
        parts.push('笔记：' + recalled.notes.slice(0, 2).join('、'));
      }
      if (!parts.length) return null;
      const strip = document.createElement('div');
      strip.className = 'mem-strip';
      const badge = document.createElement('span');
      badge.className = 'mem-badge recalled';
      badge.textContent = '想起旧事 · ' + parts.join(' · ');
      strip.appendChild(badge);
      return strip;
    }

    function appendMemorySavedBadge(key, items) {
      const list = Array.isArray(items) ? items.slice(0, 3) : [];
      if (!list.length) return;
      const boxes = log.querySelectorAll('.row.bot:not(.typing):not(.streaming) .box');
      const targetBox = boxes.length ? boxes[boxes.length - 1] : null;
      if (!targetBox) return;
      const strip = document.createElement('div');
      strip.className = 'mem-strip saved';
      list.forEach((item) => {
        const text = String((item && item.text) || '').trim();
        if (!text) return;
        const slot = String((item && item.slot) || '').trim();
        const badge = document.createElement('span');
        badge.className = 'mem-badge saved';
        const label = document.createElement('span');
        label.textContent = '已记住：' + (slot ? `${slot} · ` : '') + text;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'mem-undo';
        btn.textContent = '撤销';
        btn.addEventListener('click', async () => {
          btn.disabled = true;
          try {
            const res = await fetch('/api/memory/profile/undo', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ key: key || '', slot, text }),
            });
            if (!res.ok) throw new Error('undo failed');
            badge.classList.add('undone');
            label.textContent = '已撤销记忆';
            btn.remove();
          } catch (_) {
            btn.disabled = false;
          }
        });
        badge.appendChild(label);
        badge.appendChild(btn);
        strip.appendChild(badge);
      });
      if (strip.childNodes.length) {
        targetBox.appendChild(strip);
        toBottom();
      }
    }

    function refreshLiveProgress(det, label) {
      if (!det) return;
      // 已存在的 details 以用户当前展开状态为准（手动展开后绝不再折叠回去）
      liveProgressOpen = Boolean(det.open);
      if (det.open !== liveProgressOpen) det.open = liveProgressOpen;
      const doingEl = det.querySelector('.doing');
      const countEl = det.querySelector('.live-count');
      const stepsEl = det.querySelector('.live-steps');
      if (doingEl) doingEl.textContent = label || '处理中…';
      if (countEl) {
        const runningIdx = activeTurnLog.findIndex((item) => item && item.status === 'running');
        countEl.textContent =
          `过程 · 第 ${Math.max(1, runningIdx >= 0 ? runningIdx + 1 : activeTurnLog.length)} 步进行中 · ` +
          `${turnElapsedSeconds(activeTurnLog).toFixed(1)}s`;
      }
      if (stepsEl) {
        stepsEl.innerHTML = '';
        activeTurnLog.forEach((entry, idx) => {
          stepsEl.appendChild(makeStepRow(entry, idx));
        });
      }
    }

    function tickLiveProgress() {
      const hasRunning = activeTurnLog.some((item) => item && item.status === 'running');
      if (!hasRunning) {
        stopLiveTimer();
        return;
      }
      const nowMs = Date.now();
      if (typingRow) {
        const det = typingRow.querySelector('details.live-progress');
        if (det) {
          const countEl = det.querySelector('.live-count');
          if (countEl) {
            const runningIdx = activeTurnLog.findIndex((item) => item && item.status === 'running');
            countEl.textContent =
              `过程 · 第 ${Math.max(1, runningIdx + 1)} 步进行中 · ` +
              `${turnElapsedSeconds(activeTurnLog, nowMs).toFixed(1)}s`;
          }
          const rows = det.querySelectorAll('.live-steps .proc-step');
          activeTurnLog.forEach((item, idx) => {
            const row = rows[idx];
            if (!row || !item || item.status !== 'running') return;
            const meta = row.querySelector('.proc-meta');
            if (meta) meta.textContent = stepMetaText(item, nowMs);
          });
        }
      }
      document.querySelectorAll('#log > .row.streaming details.steps').forEach((det) => {
        const summary = det.querySelector('summary');
        if (summary) summary.textContent = stepsSummaryText(activeTurnLog, 0);
      });
      document.querySelectorAll('#log details.steps .proc-step.is-running').forEach((row) => {
        const id = row.dataset.stepId;
        const idx = Number(row.dataset.stepIndex);
        const item = id !== undefined
          ? activeTurnLog.find((entry) => entry && String(entry.id) === id)
          : activeTurnLog[idx];
        if (!item || item.status !== 'running') return;
        const meta = row.querySelector('.proc-meta');
        if (meta) meta.textContent = stepMetaText(item, nowMs);
      });
    }

    function startLiveTimer() {
      if (liveProgressTimer) return;
      liveProgressTimer = setInterval(tickLiveProgress, 1000);
    }

    function stopLiveTimer() {
      if (!liveProgressTimer) return;
      clearInterval(liveProgressTimer);
      liveProgressTimer = 0;
    }

    function showTyping(on, doing = '') {
      if (!on) {
        // 之前的写法只删「当前这一个」，SSE 重连/多轮会把旧的占位行留在列表里，
        // 表现就是对话里每条消息之间夹着一条空白（2026-11-10 实测）。
        const liveDet = document.querySelector('#log > .row.typing details.live-progress');
        if (liveDet) liveProgressOpen = Boolean(liveDet.open);
        document.querySelectorAll('#log > .row.typing').forEach((el) => el.remove());
        typingRow = null;
        stopLiveTimer();
        return;
      }
      if (!typingRow) {
        typingRow = document.createElement('div');
        typingRow.className = 'row bot typing';
        const bubble = document.createElement('div');
        bubble.className = 'bubble';
        bubble.innerHTML = `<span class="dots"><i></i><i></i><i></i></span><span class="doing"></span>`;
        typingRow.appendChild(miniNode('bot'));
        typingRow.appendChild(bubble);
        log.appendChild(typingRow);
      }
      const last = activeTurnLog.length ? activeTurnLog[activeTurnLog.length - 1] : '';
      const label = doing || (last
        ? (typeof last === 'string' ? last : (last.detail || last.label || ''))
        : '');
      const bubble = typingRow.querySelector('.bubble');
      if (bubble) {
        if (activeTurnLog.length > 0) {
          let det = bubble.querySelector('details.live-progress');
          if (!det) {
            bubble.innerHTML =
              '<details class="live-progress">' +
                '<summary>' +
                  '<span class="dots"><i></i><i></i><i></i></span>' +
                  '<span class="doing"></span>' +
                  '<span class="live-count"></span>' +
                '</summary>' +
                '<div class="live-steps"></div>' +
              '</details>';
            det = bubble.querySelector('details.live-progress');
            det.open = liveProgressOpen;
            det.addEventListener('toggle', () => {
              liveProgressOpen = Boolean(det.open);
            });
          }
          refreshLiveProgress(det, label);
        } else {
          let doingEl = bubble.querySelector('.doing');
          if (!doingEl) {
            bubble.innerHTML = `<span class="dots"><i></i><i></i><i></i></span><span class="doing"></span>`;
            doingEl = bubble.querySelector('.doing');
          }
          if (doingEl) doingEl.textContent = label || '';
        }
      }
      if (activeTurnLog.some((item) => item && item.status === 'running')) {
        startLiveTimer();
      }
      toBottom();
    }

    function pushTurnStep(step) {
      let item = step;
      if (typeof item === 'string') {
        item = { kind: 'think', label: '思考', detail: item, status: 'done' };
      }
      if (!item || typeof item !== 'object') return;
      const id = item.id;
      if (id !== undefined && id !== null) {
        const idx = activeTurnLog.findIndex((entry) => entry && entry.id === id);
        if (idx >= 0) activeTurnLog[idx] = { ...activeTurnLog[idx], ...item };
        else {
          activeTurnLog.push(item);
          if (item.status === 'running') stepStartSeconds(item);
        }
      } else if (!activeTurnLog.some(
        (entry) => entry && entry.detail === item.detail && entry.label === item.label
      )) {
        activeTurnLog.push(item);
      }
      if (item.status === 'running') startLiveTimer();
      else if (!activeTurnLog.some((entry) => entry && entry.status === 'running')) stopLiveTimer();
    }

    function clearStreamRow() {
      document.querySelectorAll('#log > .row.streaming').forEach((el) => el.remove());
      streamRow = null;
      streamRaw = '';
    }

    function appendStreamDelta(chunk) {
      historyRevision++;
      streamRaw += String(chunk || '');
      const cleanFn = UIT.cleanStreamPreview;
      const preview = typeof cleanFn === 'function' ? cleanFn(streamRaw) : streamRaw;
      if (!preview && !streamRow) return;
      if (!streamRow) {
        showTyping(false);
        const wrap = document.createElement('div');
        wrap.className = 'row bot streaming';
        const box = document.createElement('div');
        box.className = 'box';
        const bubble = document.createElement('div');
        bubble.className = 'bubble';
        box.appendChild(bubble);
        wrap.appendChild(miniNode('bot'));
        wrap.appendChild(box);
        log.appendChild(wrap);
        streamRow = wrap;
      }
      const box = streamRow.querySelector('.box');
      if (box && activeTurnLog.length) syncTurnStepsBlock(box, activeTurnLog);
      const bubble = streamRow.querySelector('.bubble');
      if (bubble) {
        const isRich = typeof UIT.hasRichMarkdown === 'function' && UIT.hasRichMarkdown(preview);
        bubble.classList.toggle('is-md', Boolean(isRich));
        bubble.innerHTML = typeof UIT.renderMarkdown === 'function'
          ? UIT.renderMarkdown(preview, { streaming: true })
          : esc(preview);
      }
      toBottom();
    }

    // 记住「现在视口最上面那条消息」，重建后按它对齐；找不到就退回记 scrollTop
    // 一律用 getBoundingClientRect 算相对位置，免得 offsetParent 不同导致算错
    function anchorScroll() {
      const anchor = { top: log.scrollTop, text: '', offset: 0 };
      const logTop = log.getBoundingClientRect().top;
      for (const row of rowsInLog()) {
        const rect = row.getBoundingClientRect();
        if (rect.bottom > logTop + 4) {
          const text = (row.textContent || '').trim();
          if (text.length >= 4) {
            anchor.text = text.slice(0, 60);
            anchor.offset = rect.top - logTop;
          }
          break;
        }
      }
      scrollAnchor = anchor;
      scrollAnchorUntil = Date.now() + 3000;
    }

    function restoreScroll() {
      const anchor = scrollAnchor && Date.now() < scrollAnchorUntil ? scrollAnchor : null;
      if (!anchor) {
        toBottom(true);
        return;
      }
      let top = anchor.top;
      if (anchor.text) {
        const match = rowsInLog().find((row) =>
          (row.textContent || '').trim().startsWith(anchor.text)
        );
        if (match) {
          const logTop = log.getBoundingClientRect().top;
          const rect = match.getBoundingClientRect();
          top = log.scrollTop + (rect.top - logTop) - anchor.offset;
        }
      }
      log.scrollTop = Math.max(0, Math.min(top, log.scrollHeight - log.clientHeight));
    }

    function refreshTurnActions() {
      log.querySelectorAll('.turn-actions').forEach((el) => el.remove());
      if (getBusy() || getPicking()) return;
      const copy = '<button type="button" class="turn-act turn-copy" title="复制消息">复制</button>';
      const botRows = Array.from(log.querySelectorAll('#log > .row.bot')).filter(
        (el) => !el.classList.contains('typing') && !el.classList.contains('streaming')
      );
      const lastBot = botRows[botRows.length - 1];
      if (lastBot) {
        const box = lastBot.querySelector('.box');
        if (box) {
          const bar = document.createElement('div');
          bar.className = 'turn-actions';
          bar.innerHTML = (window.VeyraFeatures.feedback.messageText.has(lastBot) ? copy : '') +
            '<button type="button" class="turn-act" data-act="regen" title="重新生成上一轮回复">↻ 重新生成</button>';
          box.appendChild(bar);
        }
      }
      const userRows = Array.from(log.querySelectorAll('#log > .row.user'));
      const lastUser = userRows[userRows.length - 1];
      if (lastUser && lastUser.dataset.rawText) {
        const box = lastUser.querySelector('.box');
        if (box) {
          const bar = document.createElement('div');
          bar.className = 'turn-actions mine';
          bar.innerHTML = copy + '<button type="button" class="turn-act" data-act="edit" title="编辑这句话并重新发送">✎ 编辑重发</button>';
          box.appendChild(bar);
        }
      }
    }

    function openEditLastUser(row) {
      if (getBusy() || !row || !row.dataset.rawText) return;
      const box = row.querySelector('.box');
      const bubble = box ? box.querySelector('.bubble') : null;
      if (!box || !bubble || box.querySelector('.inline-edit')) return;
      const editor = document.createElement('div');
      editor.className = 'inline-edit';
      const area = document.createElement('textarea');
      area.rows = 2;
      area.value = row.dataset.rawText;
      const actions = document.createElement('div');
      actions.className = 'inline-edit-actions';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'primary';
      saveBtn.textContent = '重发';
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.textContent = '取消';
      const closeEditor = () => {
        editor.remove();
        bubble.hidden = false;
        refreshTurnActions();
      };
      const submitEdit = () => {
        const nextText = area.value.trim();
        if (!nextText) return;
        closeEditor();
        void regenerateLast(nextText);
      };
      saveBtn.onclick = submitEdit;
      cancelBtn.onclick = closeEditor;
      area.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' && !ev.shiftKey) {
          ev.preventDefault();
          submitEdit();
        } else if (ev.key === 'Escape') {
          ev.preventDefault();
          closeEditor();
        }
      });
      actions.append(cancelBtn, saveBtn);
      editor.append(area, actions);
      bubble.hidden = true;
      const oldBar = box.querySelector('.turn-actions');
      if (oldBar) oldBar.remove();
      box.appendChild(editor);
      area.focus();
    }

    async function regenerateLast(editedText = null) {
      if (getBusy()) return;
      activeTurnLog = [];
      setBusy(true);
      try {
        const body = editedText != null ? { text: editedText } : {};
        const resp = await fetch('/api/regenerate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) {
          setBusy(false);
          addSystemNote('无法重试', data.error || `HTTP ${resp.status}`);
          refreshTurnActions();
          return;
        }
        renderHistoryItems(data.history || []);
        if (data.text) {
          addRow('user', data.text);
          setPendingLocalUser(data.text);
        }
        showTyping(true, '');
      } catch (err) {
        setBusy(false);
        addSystemNote('无法重试', String(err));
        refreshTurnActions();
      }
    }

    function renderHistoryItems(items) {
      // main 上有 scroll-behavior:smooth，赋值 scrollTop 会变成一条动画。
      // 重建时先清空（scrollTop 掉回 0）再设回目标位置，浏览器就把「0 → 目标」
      // 演成从第一条一路滚到底。重建期间必须临时改成 auto。
      const prevBehavior = log.style.scrollBehavior;
      log.style.scrollBehavior = 'auto';
      bulkLoading = true;
      log.classList.add('bulk');
      emptyState();
      liveProgressOpen = true;
      for (const item of items) {
        appendChatTime(item.at);
        if (item.role === 'event') {
          const note = addSystemNote(item.source || '扩展', item.text);
          // 事件行（reminder 之类）也是会话里的 turn，同样带 id、也能右键删
          if (note && item.id !== undefined && item.id !== null) {
            note.dataset.id = String(item.id);
          }
          continue;
        }
        // 只发图时服务端在正文里留了「[图片]」占位；历史里已经有缩略图，
        // 就别再显示一个重复的「[图片]」气泡。
        const text = item.text === '[图片]' && item.images && item.images.length
          ? ''
          : item.text;
        const before = log.childElementCount;
        if (item.role === 'user') {
          addRow('user', text, { images: item.images || [] });
        } else {
          // 她发的图（截图）单独成一条消息：跟实时那条一样有自己的头像。
          // 以前挂在文字气泡里当缩略图，看起来就像"图片不是一条消息"（2026-11-18 用户反馈）。
          // 顺序也照实时来：图是干活过程中发的，文字是最后说的，所以图在前、话在后。
          (item.images || []).forEach((src) => addRow('bot', '', { image: src }));
          if (text || !(item.images && item.images.length)) {
            addRow('bot', text, {
              emotion: item.emotion,
              steps: item.steps,
              elapsed: item.elapsed,
            });
          }
        }
        // 一条 turn 可能被拆成好几个气泡：**每一行**都要带 id，右键/多选删除才对得上
        if (item.id !== undefined && item.id !== null) {
          for (let i = before; i < log.childElementCount; i += 1) {
            const row = log.children[i];
            if (row) row.dataset.id = String(item.id);
          }
        }
      }
      bulkLoading = false;
      log.classList.remove('bulk');
      refreshTurnActions();
      restoreScroll();
      try {
        document.dispatchEvent(new CustomEvent('veyra:history-rendered'));
      } catch (_) { /* 自定义事件不可用不影响渲染 */ }
      // 下一帧再恢复平滑滚动，免得刚设好的位置又被动画带一下
      window.requestAnimationFrame(() => {
        log.style.scrollBehavior = prevBehavior;
      });
    }

    async function loadHistory() {
      const revision = ++historyRevision;
      let items;
      try {
        const resp = await fetch('/api/history');
        if (!resp.ok) return false;
        items = (await resp.json()).items;
      } catch (_) { return false; }
      // 会话切换、清空或新消息到达后，旧请求不能再覆盖当前列表。
      if (revision !== historyRevision || !Array.isArray(items)) return false;
      renderHistoryItems(items);
      return true;
    }

    return {
      toBottom,
      touchLike,
      emptyState,
      addSystemNote,
      addRow,
      appendMemorySavedBadge,
      showTyping,
      pushTurnStep,
      clearStreamRow,
      appendStreamDelta,
      anchorScroll,
      refreshTurnActions,
      openEditLastUser,
      regenerateLast,
      renderHistoryItems,
      loadHistory,
      handleBgTaskEvent,
      syncBgTasks,
      loadBgTasks,
      syncScrollBottomBtn,
      getActiveTurnLog: () => activeTurnLog,
      setActiveTurnLog: (v) => {
        activeTurnLog = Array.isArray(v) ? v : [];
        if (!activeTurnLog.length) {
          stepStartedAt.clear();
          stopLiveTimer();
        }
      },
    };
  };
})();
