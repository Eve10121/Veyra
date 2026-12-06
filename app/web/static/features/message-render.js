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
    let scrollAnchor = null;
    let scrollAnchorUntil = 0;

    // 她一条回复里如果带空行，就当成「分成了几条消息」发出来 —— QQ 时代就是这么发的，
    // 现在这套分段也照做，免得一个气泡里凭空多出一行空白。只拆她（bot），主人的原样。
    // 同一轮回复被拆成多条气泡时，记下「整段文本 + 情绪」：
    // 点任意一条都能按整段朗读（tts.click_scope = reply 时），情绪也统一（2026-12-01）
    const replyGroups = new Map();
    let replyGroupSeq = 0;
    let activeTurnLog = [];

    function nearBottom() {
      return UIT.isNearBottom(log.scrollHeight, log.scrollTop, log.clientHeight, 140);
    }

    function toBottom(force = false) {
      if (force || nearBottom()) log.scrollTop = log.scrollHeight;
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

    // 空会话什么都不显示（以前是一张大图 + 「在这里」，用户嫌多余，2026-11-16 去掉）
    function emptyState() {
      log.innerHTML = '';
    }

    function addSystemNote(source, text) {
      // 事件行的正文带「（事件·来源）」前缀，页面上只显示内容本身
      const body = String(text || '').replace(/^（事件·[^）]+）/, '');
      const note = document.createElement('div');
      note.className = 'sysnote';
      note.innerHTML =
        `<span class="sysnote-tag">${esc(source)}</span>` + `<span>${esc(body)}</span>`;
      log.append(note);
      if (!bulkLoading) log.scrollTop = log.scrollHeight;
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

    function makeStepRow(step, index) {
      const item = normalizeStep(step, index);
      const row = document.createElement('div');
      row.className = 'proc-step' + (item.status ? ` is-${item.status}` : '');
      const icon = document.createElement('span');
      icon.className = 'proc-icon';
      icon.textContent = STEP_ICONS[item.kind] || STEP_ICONS.tool;
      const body = document.createElement('div');
      body.className = 'proc-body';
      const head = document.createElement('div');
      head.className = 'proc-head';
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
      if (item.status === 'running') meta.textContent = '进行中…';
      else if (item.elapsed) meta.textContent = `${item.elapsed}s`;
      else if (item.status === 'error') meta.textContent = '失败';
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
      sum.textContent = `过程 · ${stepsList.length} 步` + (elapsed ? ` · ${elapsed}s` : '');
      det.appendChild(sum);
      stepsList.forEach((step, index) => det.appendChild(makeStepRow(step, index)));
      det.open = wasOpen;
    }

    function addRow(role, text, opts = {}) {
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
      return addRowOne(role, text, opts);
    }

    function addRowOne(role, text, opts = {}) {
      const wrap = document.createElement('div');
      wrap.className = 'row ' + (role === 'user' ? 'user' : 'bot');
      if (role === 'user' && text) wrap.dataset.rawText = String(text);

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
          img.alt = '';
          img.onload = () => toBottom();
          strip.appendChild(img);
        });
        box.appendChild(strip);
      }
      if (opts.actions && opts.actions.length) {
        const meta = document.createElement('div');
        meta.className = 'meta-line';
        opts.actions.slice(-6).forEach(([name]) => {
          const chip = document.createElement('span');
          chip.className = 'chip';
          chip.textContent = name;
          meta.appendChild(chip);
        });
        box.appendChild(meta);
      }
      if (opts.cancelled) {
        const meta = document.createElement('div');
        meta.className = 'meta-line cancelled';
        meta.textContent = '已停止';
        box.appendChild(meta);
      } else if (opts.elapsed) {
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

    function showTyping(on, doing = '') {
      if (!on) {
        // 之前的写法只删「当前这一个」，SSE 重连/多轮会把旧的占位行留在列表里，
        // 表现就是对话里每条消息之间夹着一条空白（2026-11-10 实测）。
        document.querySelectorAll('#log > .row.typing').forEach((el) => el.remove());
        typingRow = null;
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
          const wasOpen = det ? Boolean(det.open) : true;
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
          }
          det.open = wasOpen;
          const doingEl = det.querySelector('.doing');
          const countEl = det.querySelector('.live-count');
          const stepsEl = det.querySelector('.live-steps');
          if (doingEl) doingEl.textContent = label || '处理中…';
          if (countEl) countEl.textContent = `第 ${activeTurnLog.length} 步`;
          if (stepsEl) {
            stepsEl.innerHTML = '';
            activeTurnLog.forEach((entry, idx) => {
              stepsEl.appendChild(makeStepRow(entry, idx));
            });
          }
        } else {
          let doingEl = bubble.querySelector('.doing');
          if (!doingEl) {
            bubble.innerHTML = `<span class="dots"><i></i><i></i><i></i></span><span class="doing"></span>`;
            doingEl = bubble.querySelector('.doing');
          }
          if (doingEl) doingEl.textContent = label || '';
        }
      }
      toBottom(true);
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
        else activeTurnLog.push(item);
      } else if (!activeTurnLog.some(
        (entry) => entry && entry.detail === item.detail && entry.label === item.label
      )) {
        activeTurnLog.push(item);
      }
    }

    function pushTurnProgress(label) {
      const clean = String(label || '').trim();
      if (!clean) return;
      pushTurnStep(clean);
      showTyping(true, clean);
    }

    function clearStreamRow() {
      document.querySelectorAll('#log > .row.streaming').forEach((el) => el.remove());
      streamRow = null;
      streamRaw = '';
    }

    function appendStreamDelta(chunk) {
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
      const botRows = Array.from(log.querySelectorAll('#log > .row.bot')).filter(
        (el) => !el.classList.contains('typing') && !el.classList.contains('streaming')
      );
      const lastBot = botRows[botRows.length - 1];
      if (lastBot) {
        const box = lastBot.querySelector('.box');
        if (box) {
          const bar = document.createElement('div');
          bar.className = 'turn-actions';
          bar.innerHTML = '<button type="button" class="turn-act" data-act="regen" title="重新生成上一轮回复">↻ 重新生成</button>';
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
          bar.innerHTML = '<button type="button" class="turn-act" data-act="edit" title="编辑这句话并重新发送">✎ 编辑重发</button>';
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
      log.innerHTML = '';
      replyGroups.clear();   // 消息行重建了，旧分组号作废（2026-12-01）
      typingRow = null;
      if (!items.length) {
        bulkLoading = false;
        log.classList.remove('bulk');
        emptyState();
        log.style.scrollBehavior = prevBehavior;
        return;
      }
      for (const item of items) {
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
      // 下一帧再恢复平滑滚动，免得刚设好的位置又被动画带一下
      window.requestAnimationFrame(() => {
        log.style.scrollBehavior = prevBehavior;
      });
    }

    async function loadHistory() {
      let items = [];
      try {
        items = (await (await fetch('/api/history')).json()).items || [];
      } catch (_) { /* ignore */ }
      renderHistoryItems(items);
    }

    return {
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
      getActiveTurnLog: () => activeTurnLog,
      setActiveTurnLog: (v) => { activeTurnLog = v; },
      clearTypingRow: () => { typingRow = null; },
    };
  };
})();
