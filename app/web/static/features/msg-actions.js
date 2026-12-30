// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：消息右键菜单、长按多选删除与气泡快捷操作
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.msgActions = function (ctx) {
    const {
      log,
      anchorScroll,
      loadHistory,
      refreshMeta,
      confirmDialog,
      addSystemNote,
      regenerateLast,
      openEditLastUser,
    } = ctx;

    // id 就是这条消息在服务端 turns 里的下标（/api/history 给的），
    // 所以删完必须整页重建：下标会变。
    let picking = false;
    let suppressClick = false;
    let pressTimer = null;
    const feedback = window.VeyraFeatures.feedback;
    let menuText = '';
    // 删完服务端会推 session 事件；我们自己在删完时已经重建过一次，
    // 再重建一次等于把滚动位置又演一遍，所以跳过那一次。
    let skipSessionReload = false;
    const picked = new Set();

    const ICON_PICK =
      '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="m8 12.2 2.6 2.6 5.4-5.6"/></svg>';
    const ICON_DELETE =
      '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M4 7h16"/><path d="M9.5 7V4.5h5V7"/><path d="m6.5 7 .8 12.5h9.4L17.5 7"/><path d="M10 11v5"/><path d="M14 11v5"/></svg>';
    const ICON_CHECK =
      '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="m5 12.5 4.2 4.2L19 7"/></svg>';

    function appRoot() {
      return (log.closest && log.closest('.app')) || document.querySelector('.app');
    }

    function pickFooter() {
      return document.querySelector('footer') || appRoot() || document.body;
    }

    function ensureMsgMenu() {
      let menu = document.getElementById('msgMenu');
      if (menu) return menu;
      menu = document.createElement('div');
      menu.id = 'msgMenu';
      menu.className = 'msg-menu';
      menu.hidden = true;
      menu.innerHTML =
        '<button type="button" class="turn-copy" data-act="copy">复制消息</button>' +
        '<button type="button" data-act="pick">' +
          `<span class="mi" aria-hidden="true">${ICON_PICK}</span>多选` +
        '</button>' +
        '<div class="msg-menu-sep" role="separator"></div>' +
        '<button type="button" data-act="del">' +
          `<span class="mi" aria-hidden="true">${ICON_DELETE}</span>删除` +
        '</button>';
      menu.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-act]');
        if (!btn) return;
        if (btn.dataset.act === 'copy') {
          void feedback.copy(btn, menuText);
          return;
        }
        const id = menu.dataset.target || '';
        hideMsgMenu();
        if (btn.dataset.act === 'pick') void enterPickMode(id);
        else if (id) void deleteMessages([id]);
      });
      document.body.append(menu);
      return menu;
    }

    function hideMsgMenu() {
      const menu = document.getElementById('msgMenu');
      if (menu) menu.hidden = true;
      menuText = '';
    }

    function rowsInLog() {
      // 消息行 + 事件行（reminder 之类）都算一行：锚点、右键、多选都要覆盖
      return Array.from(log.children).filter(
        (el) => el.classList.contains('row') || el.classList.contains('sysnote')
      );
    }

    // 右键/长按只认真正的消息气泡（以及图片附件与系统事件气泡），
    // 不再把整条 .row 的空白区域都当成消息，否则鼠标移到气泡旁边也会弹出菜单。
    function messageRowAt(target) {
      const hit = target && typeof target.closest === 'function'
        ? target.closest('.bubble, .sysnote, .shot, .attach-thumb')
        : null;
      return hit ? hit.closest('.row, .sysnote') : null;
    }

    async function openMsgMenu(row, x, y) {
      if (picking || !row) return;
      if (!row.dataset.id) {
        // 刚发/刚收到的行还没编号：先按服务端历史重建，再按原来的位置找回
        const index = rowsInLog().indexOf(row);
        if (index < 0) return;
        if (!await loadHistory()) return;
        row = rowsInLog()[index];
        if (!row || !row.dataset.id) return;
      }
      const menu = ensureMsgMenu();
      menuText = feedback.messageText.get(row) || '';
      const copy = menu.querySelector('.turn-copy');
      feedback.clear(copy);
      copy.hidden = !menuText;
      menu.dataset.target = row.dataset.id;
      menu.hidden = false;
      const box = menu.getBoundingClientRect();
      menu.style.left = Math.max(8, Math.min(x, window.innerWidth - box.width - 8)) + 'px';
      menu.style.top = Math.max(8, Math.min(y, window.innerHeight - box.height - 8)) + 'px';
    }

    function ensurePickBar() {
      let bar = document.getElementById('pickBar');
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'pickBar';
        bar.className = 'pick-bar';
        bar.hidden = true;
        bar.innerHTML =
          '<div class="pick-bar-left">' +
            '<span id="pickCount">已选 0 条</span>' +
            '<button type="button" id="pickToggleAll" class="pick-all">全选</button>' +
          '</div>' +
          '<div class="pick-bar-right">' +
            '<button type="button" id="pickCancel">取消</button>' +
            '<button type="button" id="pickDel" class="danger">删除</button>' +
          '</div>';
        bar.querySelector('#pickDel').onclick = () => {
          const ids = Array.from(picked);
          if (ids.length) void deleteMessages(ids);
        };
        bar.querySelector('#pickCancel').onclick = () => exitPickMode();
        bar.querySelector('#pickToggleAll').onclick = () => togglePickAll();
      }
      // 原地挂进 footer：不再 fixed + left:50%，避免相对聊天区偏左和盖住输入框
      const host = pickFooter();
      if (host && bar.parentElement !== host) {
        if (typeof host.append === 'function') host.append(bar);
        else host.appendChild(bar);
      }
      return bar;
    }

    function allPickIds() {
      const ids = [];
      const seen = new Set();
      rowsInLog().forEach((row) => {
        const id = row.dataset.id || '';
        if (!id || seen.has(id)) return;
        seen.add(id);
        ids.push(id);
      });
      return ids;
    }

    function syncPickedClass(id) {
      const on = picked.has(id);
      rowsInLog().forEach((row) => {
        if ((row.dataset.id || '') === id) row.classList.toggle('picked', on);
      });
    }

    function paintPickBar() {
      const count = document.getElementById('pickCount');
      if (count) count.textContent = `已选 ${picked.size} 条`;
      const del = document.getElementById('pickDel');
      if (del) {
        del.disabled = picked.size === 0;
        del.textContent = picked.size > 0 ? `删除 (${picked.size})` : '删除';
      }
      const allBtn = document.getElementById('pickToggleAll');
      if (allBtn) {
        const ids = allPickIds();
        const allSelected = ids.length > 0 && ids.every((id) => picked.has(id));
        allBtn.textContent = allSelected ? '取消全选' : '全选';
        allBtn.disabled = ids.length === 0;
      }
    }

    function togglePick(row) {
      const id = (row && row.dataset && row.dataset.id) || '';
      if (!id) return;
      if (picked.has(id)) picked.delete(id);
      else picked.add(id);
      // 同一 data-id 的多段气泡一起勾/取消，视觉与「已选 N 条」保持一致
      syncPickedClass(id);
      paintPickBar();
    }

    function togglePickAll() {
      const ids = allPickIds();
      if (!ids.length) return;
      const allSelected = ids.every((id) => picked.has(id));
      picked.clear();
      if (!allSelected) ids.forEach((id) => picked.add(id));
      rowsInLog().forEach((row) => {
        const id = row.dataset.id || '';
        if (id) row.classList.toggle('picked', picked.has(id));
      });
      paintPickBar();
    }

    function addPickMark(row) {
      if (!row) return;
      const exists = Array.from(row.children || []).some(
        (el) => el.classList && el.classList.contains('pick')
      );
      if (exists) return;
      const mark = document.createElement('span');
      mark.className = 'pick';
      mark.setAttribute('aria-hidden', 'true');
      mark.innerHTML = ICON_CHECK;
      if (typeof row.prepend === 'function') row.prepend(mark);
      else row.appendChild(mark);
    }

    async function enterPickMode(targetId = '') {
      if (picking) return;
      anchorScroll(); // 进多选要重建历史，别把人从当前位置拽到底部
      if (!await loadHistory()) return; // 只对成功重建、带有消息 ID 的历史开启多选
      picking = true;
      picked.clear();
      log.classList.add('selecting');
      const app = appRoot();
      if (app) app.classList.add('is-selecting');
      const seen = new Set();
      rowsInLog().forEach((row) => {
        row.classList.remove('picked');
        const id = row.dataset.id || '';
        if (!id || seen.has(id)) return;
        seen.add(id);
        // 同 data-id 的连续多气泡只在第一行放选框
        addPickMark(row);
      });
      const bar = ensurePickBar();
      if (bar) bar.hidden = false;
      if (targetId) {
        const target = rowsInLog().find((row) => row.dataset.id === String(targetId));
        if (target) togglePick(target);
      }
      paintPickBar();
    }

    function exitPickMode() {
      picking = false;
      picked.clear();
      log.classList.remove('selecting');
      const app = appRoot();
      if (app) app.classList.remove('is-selecting');
      log.querySelectorAll('.pick').forEach((el) => el.remove());
      log.querySelectorAll('.row.picked, .sysnote.picked').forEach((el) => el.classList.remove('picked'));
      const bar = document.getElementById('pickBar');
      if (bar) bar.hidden = true;
      hideMsgMenu();
      paintPickBar();
    }

    async function deleteMessages(ids) {
      const list = Array.from(new Set(Array.from(ids, String))).filter((v) => v !== '');
      if (!list.length) return;
      const ok = await confirmDialog(
        list.length === 1
          ? '删掉这条消息？删了就找不回来，她也会忘记这句。'
          : `删掉选中的 ${list.length} 条消息？删了就找不回来，她也会忘记这些。`
      );
      if (!ok) return;
      // 删完要重建整页，先记下现在看的是哪一条，重建后按它对齐（不然会跳到底）
      anchorScroll();
      skipSessionReload = true;
      window.setTimeout(() => { skipSessionReload = false; }, 2500);
      try {
        const resp = await fetch('/api/messages/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: list }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) {
          skipSessionReload = false;
          addSystemNote('删除失败', data.error || `HTTP ${resp.status}`);
          return;
        }
        exitPickMode();
        await loadHistory();
        refreshMeta();
      } catch (err) {
        skipSessionReload = false;
        addSystemNote('删除失败', String(err));
      }
    }

    log.addEventListener('contextmenu', (e) => {
      const row = messageRowAt(e.target);
      if (!row) return;
      e.preventDefault();
      hideMsgMenu();
      void openMsgMenu(row, e.clientX, e.clientY);
    });

    // 触屏没有右键：长按 550ms 当右键（鼠标不走这条，免得和拖选打架）
    const cancelPress = () => {
      if (pressTimer) { clearTimeout(pressTimer); pressTimer = null; }
    };
    log.addEventListener('pointerdown', (e) => {
      if (picking || e.pointerType === 'mouse') return;
      const row = messageRowAt(e.target);
      if (!row) return;
      cancelPress();
      pressTimer = setTimeout(() => {
        pressTimer = null;
        suppressClick = true;
        void openMsgMenu(row, e.clientX, e.clientY);
      }, 550);
    });
    log.addEventListener('pointermove', cancelPress);
    log.addEventListener('pointerup', cancelPress);
    log.addEventListener('pointercancel', cancelPress);

    // 捕获阶段：多选时压过「点一下听她念」，长按后的那次 click 也一并吃掉
    log.addEventListener('click', (e) => {
      if (suppressClick) {
        suppressClick = false;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (!picking) return;
      const row = e.target.closest('.row, .sysnote');
      if (!row) return;
      e.preventDefault();
      e.stopPropagation();
      togglePick(row);
    }, true);

    log.addEventListener('click', (e) => {
      const copyBtn = e.target.closest('.md-copy, .turn-copy');
      if (copyBtn) {
        e.preventDefault();
        e.stopPropagation();
        const raw = copyBtn.classList.contains('md-copy')
          ? copyBtn.closest('.md-code-wrap')?.querySelector('.md-code code')?.textContent
          : feedback.messageText.get(copyBtn.closest('.row'));
        void feedback.copy(copyBtn, raw);
        return;
      }
      const actBtn = e.target.closest('.turn-act');
      if (actBtn) {
        e.preventDefault();
        e.stopPropagation();
        if (actBtn.dataset.act === 'regen') void regenerateLast();
        else if (actBtn.dataset.act === 'edit') openEditLastUser(actBtn.closest('.row.user'));
      }
    });

    document.addEventListener('click', (e) => {
      const menu = document.getElementById('msgMenu');
      if (menu && !menu.hidden && !menu.contains(e.target)) hideMsgMenu();
    }, true);

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      hideMsgMenu();
      if (picking) exitPickMode();
    });
    log.addEventListener('scroll', hideMsgMenu, { passive: true });
    // 历史被整页重建（重载/切会话等）时，旧的选框已经随 DOM 没了，清掉多选态
    document.addEventListener('veyra:history-rendered', () => {
      if (picking) exitPickMode();
    });

    return {
      rowsInLog,
      hideMsgMenu,
      enterPickMode,
      exitPickMode,
      togglePick,
      togglePickAll,
      paintPickBar,
      getPicking: () => picking,
      getSkipSessionReload: () => skipSessionReload,
      setSkipSessionReload: (v) => { skipSessionReload = v; },
    };
  };
})();
