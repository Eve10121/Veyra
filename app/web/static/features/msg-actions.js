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
    // 删完服务端会推 session 事件；我们自己在删完时已经重建过一次，
    // 再重建一次等于把滚动位置又演一遍，所以跳过那一次。
    let skipSessionReload = false;
    const picked = new Set();

    function ensureMsgMenu() {
      let menu = document.getElementById('msgMenu');
      if (menu) return menu;
      menu = document.createElement('div');
      menu.id = 'msgMenu';
      menu.className = 'msg-menu';
      menu.hidden = true;
      menu.innerHTML =
        '<button type="button" data-act="pick"><span class="mi">☑</span>多选</button>' +
        '<button type="button" data-act="del"><span class="mi">🗑</span>删除</button>';
      menu.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-act]');
        if (!btn) return;
        const id = menu.dataset.target || '';
        hideMsgMenu();
        if (btn.dataset.act === 'pick') void enterPickMode();
        else if (id) void deleteMessages([id]);
      });
      document.body.append(menu);
      return menu;
    }

    function hideMsgMenu() {
      const menu = document.getElementById('msgMenu');
      if (menu) menu.hidden = true;
    }

    function rowsInLog() {
      // 消息行 + 事件行（reminder 之类）都算一行：锚点、右键、多选都要覆盖
      return Array.from(log.children).filter(
        (el) => el.classList.contains('row') || el.classList.contains('sysnote')
      );
    }

    async function openMsgMenu(row, x, y) {
      if (picking || !row) return;
      if (!row.dataset.id) {
        // 刚发/刚收到的行还没编号：先按服务端历史重建，再按原来的位置找回
        const index = rowsInLog().indexOf(row);
        if (index < 0) return;
        await loadHistory();
        row = rowsInLog()[index];
        if (!row || !row.dataset.id) return;
      }
      const menu = ensureMsgMenu();
      menu.dataset.target = row.dataset.id;
      menu.hidden = false;
      const box = menu.getBoundingClientRect();
      menu.style.left = Math.max(8, Math.min(x, window.innerWidth - box.width - 8)) + 'px';
      menu.style.top = Math.max(8, Math.min(y, window.innerHeight - box.height - 8)) + 'px';
    }

    function ensurePickBar() {
      let bar = document.getElementById('pickBar');
      if (bar) return bar;
      bar = document.createElement('div');
      bar.id = 'pickBar';
      bar.className = 'pick-bar';
      bar.hidden = true;
      bar.innerHTML =
        '<span id="pickCount">已选 0 条</span>' +
        '<button type="button" id="pickDel" class="primary">删除</button>' +
        '<button type="button" id="pickCancel">取消</button>';
      bar.querySelector('#pickDel').onclick = () => {
        const ids = Array.from(picked);
        if (ids.length) void deleteMessages(ids);
      };
      bar.querySelector('#pickCancel').onclick = () => exitPickMode();
      document.body.append(bar);
      return bar;
    }

    function paintPickBar() {
      const count = document.getElementById('pickCount');
      if (count) count.textContent = `已选 ${picked.size} 条`;
      const del = document.getElementById('pickDel');
      if (del) del.disabled = picked.size === 0;
    }

    function togglePick(row) {
      const id = row.dataset.id;
      if (!id) return;
      if (picked.has(id)) {
        picked.delete(id);
        row.classList.remove('picked');
      } else {
        picked.add(id);
        row.classList.add('picked');
      }
      paintPickBar();
    }

    async function enterPickMode() {
      if (picking) return;
      anchorScroll(); // 进多选要重建历史，别把人从当前位置拽到底部
      await loadHistory(); // 保证每一行都带 id
      picking = true;
      picked.clear();
      log.classList.add('selecting');
      rowsInLog().forEach((row) => {
        row.classList.remove('picked');
        if (!row.dataset.id) return;
        const mark = document.createElement('span');
        mark.className = 'pick';
        row.prepend(mark);
      });
      ensurePickBar();
      const bar = document.getElementById('pickBar');
      if (bar) bar.hidden = false;
      paintPickBar();
    }

    function exitPickMode() {
      picking = false;
      picked.clear();
      log.classList.remove('selecting');
      log.querySelectorAll('.pick').forEach((el) => el.remove());
      log.querySelectorAll('.row.picked').forEach((el) => el.classList.remove('picked'));
      const bar = document.getElementById('pickBar');
      if (bar) bar.hidden = true;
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
      const row = e.target.closest('.row, .sysnote');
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
      const row = e.target.closest('.row, .sysnote');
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
      const copyBtn = e.target.closest('.md-copy');
      if (copyBtn) {
        e.preventDefault();
        e.stopPropagation();
        const wrap = copyBtn.closest('.md-code-wrap');
        const codeEl = wrap ? wrap.querySelector('.md-code code') : null;
        const raw = codeEl ? codeEl.textContent : '';
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
          navigator.clipboard.writeText(raw).catch(() => {});
        }
        copyBtn.textContent = '已复制';
        setTimeout(() => { copyBtn.textContent = '复制'; }, 1400);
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

    return {
      rowsInLog,
      hideMsgMenu,
      exitPickMode,
      getPicking: () => picking,
      getSkipSessionReload: () => skipSessionReload,
      setSkipSessionReload: (v) => { skipSessionReload = v; },
    };
  };
})();
