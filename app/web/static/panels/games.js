// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.games = function (ctx) {
    const { panelEl, escapeHtml } = ctx;

    let gamesTimer = null;
    let autoScanTriggered = false;

    function stopGamesPoll() {
      if (gamesTimer) {
        clearInterval(gamesTimer);
        gamesTimer = null;
      }
    }

    async function gamesRequest(url, body, method) {
      const opts = {};
      if (method) opts.method = method;
      if (body !== undefined) {
        opts.method = method || 'POST';
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify(body);
      }
      const resp = await fetch(url, opts);
      return await resp.json().catch(() => ({}));
    }

    const STATUS_LABELS = {
      running: { text: '运行中', cls: 'good' },
      done: { text: '今日已完成', cls: 'good' },
      pending: { text: '待执行', cls: 'idle' },
      failed: { text: '上次失败', cls: 'bad' },
      needs_setup: { text: '待初始化', cls: 'warn' },
      not_installed: { text: '未安装', cls: 'warn' },
    };

    const MODE_LABELS = {
      extension: '深度扩展',
      link: '本地目录',
      managed: '托管安装',
      custom: '自定义脚本',
    };

    async function renderGames() {
      panelEl.innerHTML =
        '<div class="game-head">' +
          '<div>' +
            '<h2>游戏管家</h2>' +
            '<div class="game-progress-row" id="gameProgressRow"></div>' +
          '</div>' +
          '<div class="game-head-right">' +
            '<span class="game-status-pill" id="gameMeta">读取中…</span>' +
            '<span class="game-head-actions" id="gameHeadActions"></span>' +
          '</div>' +
        '</div>' +
        '<div id="gameInstallBox" class="form-card game-install-box" hidden></div>' +
        '<div id="gameAddDrawer" class="form-card game-drawer" hidden></div>' +
        '<div id="gameReportsDrawer" class="form-card game-drawer" hidden></div>' +
        '<div id="gameLiveBox" class="form-card game-live-box" hidden></div>' +
        '<div id="gameList"><p class="muted">读取中…</p></div>';

      const list = document.getElementById('gameList');
      const meta = document.getElementById('gameMeta');
      const progressRow = document.getElementById('gameProgressRow');
      const headActions = document.getElementById('gameHeadActions');
      const installBox = document.getElementById('gameInstallBox');
      const addDrawer = document.getElementById('gameAddDrawer');
      const reportsDrawer = document.getElementById('gameReportsDrawer');
      const liveBox = document.getElementById('gameLiveBox');

      let dragging = null;
      let orderRevision = 0;
      let savingOrder = false;
      const shifts = new WeakMap();
      const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
      const ease = getComputedStyle(list).getPropertyValue('--ease-out-expo').trim() || 'ease-out';

      function slide(card, dy) {
        if (!dy || motion?.matches || !card.animate) return;
        shifts.set(card, card.animate([
          { transform: 'translateY(' + dy + 'px)' },
          { transform: 'none' },
        ], { duration: 230, easing: ease }));
      }

      // 只在跨过卡片中线时换序。按实际卡高做 FLIP，连续拖动从当前画面续上。
      function moveBefore(before) {
        const card = dragging.card;
        if (before === card || before === card.nextElementSibling) return;
        const animate = !motion?.matches && card.animate;
        const peers = animate ? Array.from(list.children).filter(el => el !== card) : [];
        const from = peers.map(el => el.getBoundingClientRect().top);
        peers.forEach(el => shifts.get(el)?.cancel());
        list.insertBefore(card, before);
        const deltas = peers.map((el, i) => from[i] - el.getBoundingClientRect().top);
        peers.forEach((el, i) => slide(el, deltas[i]));
      }

      // 捕获放在不会被移位的列表上。手机仅手柄接管手势，卡片正文仍可滚动。
      list.addEventListener('pointerdown', event => {
        if (dragging || savingOrder || !event.isPrimary || event.button !== 0) return;
        const card = event.target.closest('.game-card');
        if (!card || event.target.closest('button,input,select,textarea,label,a,details')) return;
        if (event.pointerType !== 'mouse' && !event.target.closest('.game-drag-handle')) return;
        event.preventDefault();
        list.setPointerCapture(event.pointerId);
        orderRevision++;
        const grabY = event.clientY - card.getBoundingClientRect().top;
        dragging = { card, next: card.nextElementSibling, id: event.pointerId, grabY, start: event.clientY };
        document.addEventListener('keydown', cancelOnEscape);
      });

      function cancelOnEscape(event) {
        if (event.key === 'Escape') finishDrag(false);
      }

      function positionCard() {
        const { card, y, grabY } = dragging;
        // 用指针越过邻卡中线来换位，手机上长卡片拖到短卡片前也不用越出列表。
        const pointer = y - list.getBoundingClientRect().top;
        const before = Array.from(list.children).find(el =>
          el !== card && pointer < el.offsetTop + el.offsetHeight / 2);
        moveBefore(before || null);
        card.style.transform = 'translateY(' + (pointer - grabY - card.offsetTop) + 'px)';
      }

      function dragFrame() {
        if (!dragging?.active) return;
        dragging.frame = null;
        const { top, bottom } = panelEl.getBoundingClientRect();
        const y = dragging.y;
        const step = Math.max(-12, Math.min(12, Math.min(0, y - top - 36) + Math.max(0, y - bottom + 36)));
        const scroll = panelEl.scrollTop;
        if (step) panelEl.scrollTop += step;
        positionCard();
        if (scroll !== panelEl.scrollTop) dragging.frame = window.requestAnimationFrame(dragFrame);
      }

      list.addEventListener('pointermove', event => {
        if (event.pointerId !== dragging?.id) return;
        if (!dragging.active) {
          if (Math.abs(event.clientY - dragging.start) < 4) return;
          dragging.active = true;
          shifts.get(dragging.card)?.cancel();
          dragging.card.classList.add('is-dragging');
        }
        dragging.y = event.clientY;
        if (dragging.frame == null) dragging.frame = window.requestAnimationFrame(dragFrame);
      });

      async function finishDrag(commit) {
        if (!dragging) return;
        const { card, next, id, active, frame } = dragging;
        if (frame != null) window.cancelAnimationFrame(frame);
        document.removeEventListener('keydown', cancelOnEscape);
        if (list.hasPointerCapture(id)) list.releasePointerCapture(id);
        if (active) {
          const y = card.getBoundingClientRect().top;
          if (!commit) moveBefore(next);
          card.style.transform = '';
          card.classList.remove('is-dragging');
          slide(card, y - card.getBoundingClientRect().top);
        }
        dragging = null;
        if (!commit || next === card.nextElementSibling) return;
        savingOrder = true;
        try {
          await saveCurrentOrder();
        } catch (err) {
          list.insertBefore(card, next);
          setMeta('队列顺序未保存：' + String(err));
        } finally {
          savingOrder = false;
        }
      }

      list.addEventListener('pointerup', event => {
        if (event.pointerId !== dragging?.id) return;
        const rect = list.getBoundingClientRect();
        const inside = event.clientX >= rect.left && event.clientX <= rect.right &&
          event.clientY >= rect.top && event.clientY <= rect.bottom;
        if (inside && dragging.active) {
          dragging.y = event.clientY;
          positionCard();
        }
        finishDrag(inside);
      });
      for (const type of ['pointercancel', 'lostpointercapture']) {
        list.addEventListener(type, event => {
          if (event.pointerId === dragging?.id) finishDrag(false);
        });
      }

      function setMeta(msg) {
        if (meta && msg) meta.textContent = msg;
      }

      async function openAddDrawer() {
        reportsDrawer.hidden = true;
        addDrawer.hidden = !addDrawer.hidden;
        if (addDrawer.hidden) return;
        addDrawer.innerHTML = '<p class="muted">正在加载游戏清单…</p>';
        let catalog = [];
        let mcInfo = { configured: false, masked: '' };
        let managedDefault = '';
        let workspaceRoot = '';
        try {
          const [catRes, mcRes] = await Promise.all([
            gamesRequest('/api/games/catalog'),
            gamesRequest('/api/games/mirrorchyan').catch(() => ({})),
          ]);
          catalog = catRes.items || [];
          mcInfo = { configured: Boolean(mcRes.configured), masked: mcRes.masked || '' };
          managedDefault = catRes.managed_dir || '';
          workspaceRoot = (catRes.workspace || '').toLowerCase();
        } catch (err) {
          addDrawer.innerHTML = '<p class="muted">加载清单失败：' + escapeHtml(String(err)) + '</p>';
          return;
        }

        const optionsHtml = catalog.map((c) => {
          const suffix = c.added ? '（已添加）' : '';
          return '<option value="' + escapeHtml(c.id) + '">' + escapeHtml(c.name + suffix) + '</option>';
        }).join('');

        addDrawer.innerHTML =
          '<div class="game-drawer-head">' +
            '<strong>添加游戏</strong>' +
            '<button type="button" id="gameAddClose">关闭</button>' +
          '</div>' +
          '<div class="game-add-form">' +
            '<label>添加方式' +
              '<select id="gameAddMode">' +
                '<option value="install">在线自动安装</option>' +
                '<option value="link">绑定本地目录</option>' +
                '<option value="custom">自定义本地脚本</option>' +
              '</select>' +
            '</label>' +
            '<label id="gameAddSelectWrap">选择游戏' +
              '<select id="gameAddSelect">' + optionsHtml + '</select>' +
            '</label>' +
            '<label id="gameAddDirWrap" hidden>安装目录' +
              '<div class="game-mc-row">' +
                '<input type="text" id="gameAddDir" placeholder="例如 D:\\Games\\Veyra" />' +
                '<button type="button" id="gameAddDirPick">选择…</button>' +
              '</div>' +
            '</label>' +
            '<div id="gameAddCustomWrap" class="game-add-form" hidden>' +
              '<label>游戏名称' +
                '<input type="text" id="gameAddCustomName" placeholder="例如 蔚蓝档案（BAAS）或 尘白禁区（SAA）" />' +
              '</label>' +
              '<label>命令行入口文件名' +
                '<input type="text" id="gameAddCustomCli" placeholder="例如 run.cmd 或 script.exe" />' +
              '</label>' +
              '<label>命令行参数' +
                '<input type="text" id="gameAddCustomArgs" placeholder="例如 --daily" />' +
              '</label>' +
              '<label>图形界面程序名' +
                '<input type="text" id="gameAddCustomGui" placeholder="例如 launcher.exe" />' +
              '</label>' +
              '<label class="game-switch">' +
                '<input type="checkbox" id="gameAddCustomAdmin" />' +
                '启动 GUI 时需要管理员权限' +
              '</label>' +
            '</div>' +
            '<label id="gameAddPathWrap" hidden>本地脚本目录路径' +
              '<input type="text" id="gameAddPath" placeholder="例如 D:\\Games\\ok-ww" />' +
            '</label>' +
            '<label class="game-switch">' +
              '<input type="checkbox" id="gameAddInQueue" checked />' +
              '加入每日自动队列' +
            '</label>' +
            '<div class="game-drawer-hint" id="gameAddHint"></div>' +
            '<div class="game-drawer-btns">' +
              '<button type="button" class="primary" id="gameAddSubmit">开始在线安装</button>' +
            '</div>' +
            '<details class="game-mc-box">' +
              '<summary>可选：Mirror酱高速源 CDK（' + (mcInfo.configured ? '已配置 ' + escapeHtml(mcInfo.masked) : '未配置，默认走 GitHub Releases') + '）</summary>' +
              '<div class="game-mc-row">' +
                '<input type="password" id="gameMcCdk" placeholder="填入 Mirror酱 CDK，留空保存可清除" />' +
                '<button type="button" id="gameMcSave" data-feedback="save">保存 CDK</button>' +
              '</div>' +
              '<div class="game-drawer-hint" id="gameMcHint">CDK 单独存放在本机 secret.json，不会进入备份。</div>' +
            '</details>' +
          '</div>';

        const sel = document.getElementById('gameAddSelect');
        const selWrap = document.getElementById('gameAddSelectWrap');
        const customWrap = document.getElementById('gameAddCustomWrap');
        const customName = document.getElementById('gameAddCustomName');
        const customCli = document.getElementById('gameAddCustomCli');
        const customArgs = document.getElementById('gameAddCustomArgs');
        const customGui = document.getElementById('gameAddCustomGui');
        const customAdmin = document.getElementById('gameAddCustomAdmin');
        const modeSel = document.getElementById('gameAddMode');
        const pathWrap = document.getElementById('gameAddPathWrap');
        const pathInput = document.getElementById('gameAddPath');
        const dirWrap = document.getElementById('gameAddDirWrap');
        const dirInput = document.getElementById('gameAddDir');
        const dirPickBtn = document.getElementById('gameAddDirPick');
        const queueChk = document.getElementById('gameAddInQueue');
        const hint = document.getElementById('gameAddHint');
        const closeBtn = document.getElementById('gameAddClose');
        const submitBtn = document.getElementById('gameAddSubmit');
        const mcInput = document.getElementById('gameMcCdk');
        const mcSave = document.getElementById('gameMcSave');
        const mcHint = document.getElementById('gameMcHint');
        const mcBox = addDrawer.querySelector('.game-mc-box');

        const LAST_DIR_KEY = 'veyra_game_install_dir';
        let savedInstallDir = '';
        try {
          savedInstallDir = (window.localStorage && localStorage.getItem(LAST_DIR_KEY)) || '';
        } catch (_err) {}
        function rememberInstallDir(val) {
          const cleaned = String(val || '').trim();
          if (!cleaned) return;
          savedInstallDir = cleaned;
          try {
            if (window.localStorage) localStorage.setItem(LAST_DIR_KEY, cleaned);
          } catch (_err) {}
        }

        function updateModeUi() {
          const mode = modeSel.value;
          const isInstall = mode === 'install';
          const isCustom = mode === 'custom';
          const needPath = mode === 'link' || isCustom;
          selWrap.hidden = !isInstall;
          customWrap.hidden = !isCustom;
          pathWrap.hidden = !needPath;
          dirWrap.hidden = !isInstall;
          if (isInstall && !dirInput.value.trim()) dirInput.value = savedInstallDir || managedDefault;
          if (mcBox) mcBox.hidden = !isInstall;
          submitBtn.textContent = isInstall
            ? '开始在线安装'
            : (isCustom ? '添加自定义脚本' : '确认绑定');
          updateHint();
        }

        function updateHint() {
          if (modeSel.value !== 'install') {
            hint.textContent = '';
            hint.hidden = true;
            return;
          }
          const dirVal = dirInput.value.trim().toLowerCase();
          const inWorkspace = Boolean(workspaceRoot) && (
            dirVal === workspaceRoot ||
            dirVal.startsWith(workspaceRoot + '\\') ||
            dirVal.startsWith(workspaceRoot + '/')
          );
          if (inWorkspace) {
            hint.textContent = '⚠ 该目录在工作区内，部分脚本可能无法正常写入日志或更新，建议换到工作区外。';
            hint.hidden = false;
          } else {
            hint.textContent = '';
            hint.hidden = true;
          }
        }
        modeSel.onchange = updateModeUi;
        sel.onchange = updateHint;
        dirInput.oninput = () => {
          rememberInstallDir(dirInput.value);
          updateHint();
        };
        updateModeUi();

        dirPickBtn.onclick = async () => {
          const original = dirPickBtn.textContent;
          dirPickBtn.disabled = true;
          dirPickBtn.textContent = '选择中…';
          try {
            const res = await gamesRequest('/api/games/pick-dir', {
              title: '选择游戏安装目录',
              initial_dir: dirInput.value.trim(),
            });
            if (res && res.path) {
              dirInput.value = res.path;
              rememberInstallDir(res.path);
              updateHint();
            } else if (res && res.ok === false) {
              hint.textContent = (res.error || '没能打开文件夹选择框') + '；也可以直接手填路径。';
              hint.hidden = false;
            }
          } catch (err) {
            hint.textContent = '打开文件夹选择框失败：' + String(err) + '；也可以直接手填路径。';
            hint.hidden = false;
          } finally {
            dirPickBtn.disabled = false;
            dirPickBtn.textContent = original;
          }
        };

        mcSave.onclick = async () => {
          mcSave.disabled = true;
          try {
            const res = await gamesRequest('/api/games/mirrorchyan', { cdk: mcInput.value.trim() });
            if (!res?.ok || res.error) throw new Error(res?.error || res?.message || '未能保存 CDK');
            window.VeyraFeatures.feedback.saved(mcSave);
            mcHint.textContent = (res && res.message) || '已保存';
            mcInput.value = '';
          } catch (err) {
            mcHint.textContent = '保存失败：' + String(err);
          } finally {
            mcSave.disabled = false;
          }
        };

        closeBtn.onclick = () => {
          addDrawer.hidden = true;
        };

        submitBtn.onclick = async () => {
          submitBtn.disabled = true;
          const mode = modeSel.value;
          const body = mode === 'custom'
            ? {
                mode: 'custom',
                name: customName.value.trim(),
                path: pathInput.value.trim(),
                cli_exe: customCli.value.trim(),
                cli_args: customArgs.value.trim(),
                gui_exe: customGui.value.trim(),
                requires_admin: customAdmin.checked,
                in_queue: queueChk.checked,
              }
            : {
                id: mode === 'install' ? sel.value : '',
                mode: mode,
                path: mode === 'link' ? pathInput.value.trim() : '',
                dir: mode === 'install' ? dirInput.value.trim() : '',
                in_queue: queueChk.checked,
              };
          try {
            const res = await gamesRequest('/api/games/add', body);
            if (!res || !res.ok) {
              hint.textContent = '操作失败：' + (res && (res.error || res.message) ? (res.error || res.message) : '请检查参数');
              hint.hidden = false;
              submitBtn.disabled = false;
              return;
            }
            setMeta(res.message || '操作已开始');
            addDrawer.hidden = true;
            await paint();
          } catch (err) {
            hint.textContent = '请求出错：' + String(err);
            hint.hidden = false;
            submitBtn.disabled = false;
          }
        };
      }

      async function openReportsDrawer(id = '') {
        const gameId = String(id);
        addDrawer.hidden = true;
        if (!reportsDrawer.hidden && reportsDrawer.dataset.game === gameId) {
          reportsDrawer.hidden = true;
          return;
        }
        reportsDrawer.dataset.game = gameId;
        reportsDrawer.hidden = false;
        reportsDrawer.innerHTML = '<p class="muted">正在加载最近 7 天战报…</p>';

        const isCurrent = () => !reportsDrawer.hidden && reportsDrawer.dataset.game === gameId &&
          panelEl.contains(reportsDrawer);
        let items;
        try {
          const q = gameId ? '?game_id=' + encodeURIComponent(gameId) : '';
          const res = await gamesRequest('/api/games/reports' + q);
          if (!isCurrent()) return;
          items = res.items || [];
        } catch (err) {
          if (!isCurrent()) return;
          reportsDrawer.innerHTML = '<p class="muted">加载战报失败：' + escapeHtml(String(err)) + '</p>';
          return;
        }

        const title = gameId ? ('运行战报：' + gameId) : '最近 7 天运行战报';
        reportsDrawer.innerHTML =
          '<div class="game-drawer-head">' +
            '<strong>' + escapeHtml(title) + '</strong>' +
            '<button type="button" id="gameReportsClose">关闭</button>' +
          '</div>' +
          '<div id="gameReportsBody"></div>';

        document.getElementById('gameReportsClose').onclick = () => {
          reportsDrawer.hidden = true;
        };

        const body = document.getElementById('gameReportsBody');
        if (!items.length) {
          body.innerHTML = '<p class="muted">最近 7 天还没有跑过日常。</p>';
          return;
        }
        items.forEach((rep) => {
          const row = document.createElement('div');
          row.className = 'game-report-item';
          const badge = rep.ok
            ? '<span class="status good">成功</span>'
            : '<span class="status bad">失败</span>';
          const logs = (rep.tail_logs || []).join('\n');
          row.innerHTML =
            '<div class="game-report-top">' +
              '<span><strong>' + escapeHtml(rep.name || rep.game_id) + '</strong> ' + badge + '</span>' +
              '<span class="muted">' + escapeHtml(rep.started_at || '') + ' · ' + escapeHtml(String(rep.duration_s || 0)) + 's</span>' +
            '</div>' +
            '<div class="game-report-summary">' + escapeHtml(rep.summary || rep.error || '无摘要') + '</div>' +
            (logs
              ? '<details class="game-report-logs"><summary>查看尾部日志（' + (rep.tail_logs || []).length + ' 行）</summary><pre>' + escapeHtml(logs) + '</pre></details>'
              : '');
          body.append(row);
        });
      }

      async function saveCurrentOrder() {
        const cards = Array.from(list.querySelectorAll('.game-card[data-id]'));
        const payload = cards.map((card) => {
          const chk = card.querySelector('.game-queue-chk');
          return {
            id: card.dataset.id,
            in_queue: chk ? chk.checked : true,
          };
        });
        const res = await gamesRequest('/api/games/queue/order', { items: payload });
        if (!res?.ok) throw new Error(res?.error || res?.message || '保存失败');
        setMeta('队列顺序已保存');
      }

      async function paint(savedId) {
        const revision = orderRevision;
        let data;
        try {
          data = await gamesRequest('/api/games');
        } catch (err) {
          if (dragging || revision !== orderRevision) return;
          list.innerHTML = '<p class="muted">读不到游戏列表：' + escapeHtml(String(err)) + '</p>';
          return;
        }
        if (dragging || revision !== orderRevision) return;
        const queue = data.queue || {};
        const managerItems = Array.isArray(data.manager)
          ? data.manager
          : (data.items || []).map((it) => ({
              id: it.name || it.game || '',
              name: it.name || it.game || '',
              ext_name: it.name || '',
              game: it.game || '',
              description: it.description || '',
              homepage: it.homepage || '',
              mode: 'extension',
              path: '',
              version: '',
              in_queue: true,
              order: 0,
              last_done_date: '',
              done_today: false,
              status: it.running ? 'running' : (it.installed === false ? 'not_installed' : 'pending'),
              requires_admin: false,
              extension_adapter: it.name || '',
              has_gui: false,
              installed: it.installed !== false,
              enabled: it.enabled !== false,
              error: it.error || '',
              tools: it.tools || [],
              features: it.features || [],
              config: it.config || [],
              running: Boolean(it.running),
              pid: it.pid || 0,
              started: it.started || '',
            }));
        const doneToday = Number(queue.done_today || 0);
        const totalQueue = Number(queue.total_in_queue || 0);
        const pct = totalQueue > 0 ? Math.round((doneToday * 100) / totalQueue) : 0;

        const autoCleanup = queue.auto_cleanup !== false;
        // 轮询只更新内容，保留拨杆焦点、进度过渡和流光的播放位置。
        if (!progressRow.querySelector('.game-progress-bar')) {
          progressRow.innerHTML =
            '<span class="muted"></span>' +
            '<label class="game-queue-toggle" title="每款日常跑完、失败或超时后自动关闭脚本界面、对应游戏进程，队列末尾按需关闭模拟器">' +
              '<input type="checkbox" id="gameAutoCleanup" />' +
              '<span>跑完自动关脚本和游戏</span>' +
            '</label>' +
            '<div class="game-progress-bar" role="progressbar" aria-label="今日日常">' +
              '<div class="game-progress-fill"></div></div>';
        }
        progressRow.querySelector('.muted').textContent = '今日日常 ' + doneToday + '/' + totalQueue +
          ' · 业务日 ' + (queue.business_date || '') +
          '（' + String(queue.reset_hour ?? 5).padStart(2, '0') + ':00 刷新）';
        const progress = progressRow.querySelector('.game-progress-bar');
        const percent = Math.min(100, Math.max(0, pct));
        progress.classList.toggle('is-running', Boolean(queue.running || data.running));
        progress.setAttribute('aria-valuenow', String(percent));
        progress.querySelector('.game-progress-fill').style.transform = 'scaleX(' + percent / 100 + ')';
        const autoCleanupBox = progressRow.querySelector('#gameAutoCleanup');
        if (autoCleanupBox) {
          if (!autoCleanupBox.disabled) autoCleanupBox.checked = autoCleanup;
          autoCleanupBox.onchange = async () => {
            autoCleanupBox.disabled = true;
            try {
              const res = await gamesRequest('/api/games/queue/order', {
                items: [],
                auto_cleanup: Boolean(autoCleanupBox.checked),
              });
              if (res && res.ok) {
                setMeta(autoCleanupBox.checked ? '已开启：每款跑完自动关闭脚本和游戏' : '已关闭：跑完后保留脚本和游戏窗口');
              }
            } finally {
              autoCleanupBox.disabled = false;
            }
          };
        }

        meta.classList.toggle('is-running', Boolean(data.running));
        if (queue.running) {
          meta.textContent = '队列运行中：' + (queue.current_name || queue.current_id || '准备中');
        } else if (data.running) {
          meta.textContent = '正在跑：' + (data.holder || '未知') +
            (data.pid ? ' · pid ' + data.pid : '') +
            (data.started ? ' · ' + data.started : '');
        } else {
          meta.textContent = queue.last_summary || '当前空闲，无运行中脚本';
        }

        headActions.innerHTML = '';
        if (queue.running) {
          const skipBtn = document.createElement('button');
          skipBtn.type = 'button';
          skipBtn.textContent = '跳过当前';
          skipBtn.onclick = async () => {
            skipBtn.disabled = true;
            const res = await gamesRequest('/api/games/queue/skip', {});
            if (res && res.message) setMeta(res.message);
            await paint();
          };
          const stopBtn = document.createElement('button');
          stopBtn.type = 'button';
          stopBtn.className = 'danger';
          stopBtn.textContent = '停止队列';
          stopBtn.onclick = async () => {
            stopBtn.disabled = true;
            const res = await gamesRequest('/api/games/queue/stop', {});
            if (res && res.message) setMeta(res.message);
            await paint();
          };
          headActions.append(skipBtn, stopBtn);
        } else {
          const startBtn = document.createElement('button');
          startBtn.type = 'button';
          startBtn.className = 'primary';
          startBtn.textContent = '开始队列';
          startBtn.onclick = async () => {
            startBtn.disabled = true;
            const res = await gamesRequest('/api/games/queue/start', {});
            if (res && res.message) setMeta(res.message);
            await paint();
          };
          headActions.append(startBtn);
          if (data.running) {
            const stopAll = document.createElement('button');
            stopAll.type = 'button';
            stopAll.id = 'gameStopAll';
            stopAll.className = 'danger';
            stopAll.textContent = '全部停止';
            stopAll.onclick = async () => {
              stopAll.disabled = true;
              const res = await gamesRequest('/api/games/stop', {});
              if (res && res.message) setMeta(res.message);
              await paint();
            };
            headActions.append(stopAll);
          }
        }

        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.textContent = '+ 添加游戏';
        addBtn.onclick = openAddDrawer;

        const scanBtn = document.createElement('button');
        scanBtn.type = 'button';
        scanBtn.textContent = '扫描本机';
        scanBtn.title = '自动扫描本机已安装的 15 款内置游戏脚本并绑定进队列';
        scanBtn.onclick = async () => {
          scanBtn.disabled = true;
          scanBtn.textContent = '扫描中…';
          try {
            const res = await gamesRequest('/api/games/scan', {});
            if (res && res.message) setMeta(res.message);
            await paint();
          } finally {
            scanBtn.disabled = false;
            scanBtn.textContent = '扫描本机';
          }
        };

        const checkUpdBtn = document.createElement('button');
        checkUpdBtn.type = 'button';
        checkUpdBtn.textContent = '检查全部更新';
        checkUpdBtn.onclick = async () => {
          checkUpdBtn.disabled = true;
          checkUpdBtn.textContent = '检查中…';
          try {
            const res = await gamesRequest('/api/games/check-updates', {});
            if (res && res.message) setMeta(res.message);
            await paint();
          } finally {
            checkUpdBtn.disabled = false;
            checkUpdBtn.textContent = '检查全部更新';
          }
        };

        const repBtn = document.createElement('button');
        repBtn.type = 'button';
        repBtn.textContent = '战报';
        repBtn.onclick = () => openReportsDrawer();

        headActions.append(addBtn, scanBtn, checkUpdBtn, repBtn);

        if (data.queue && data.queue.auto_scanned === false && !autoScanTriggered) {
          autoScanTriggered = true;
          gamesRequest('/api/games/scan', {})
            .then((res) => {
              if (res && res.added && res.added.length) {
                if (res.message) setMeta(res.message);
                paint();
              }
            })
            .catch(() => {});
        }

        const inst = data.install || {};
        if (installBox) {
          const activeInst = ['checking', 'downloading', 'extracting'].includes(inst.state);
          if (activeInst || inst.state === 'failed' || inst.state === 'done') {
            installBox.hidden = false;
            const pctVal = Math.max(0, Math.min(100, Number(inst.percent || 0)));
            installBox.innerHTML =
              '<div class="game-drawer-head">' +
                '<strong>' + escapeHtml((inst.game_name || inst.game_id || '游戏') + ' · ' + (inst.message || inst.state)) + '</strong>' +
                (activeInst
                  ? '<button type="button" class="danger" id="gameInstallCancel">' +
                    (inst.state === 'extracting' ? '取消解压' : '取消下载') +
                    '</button>'
                  : '') +
              '</div>' +
              (activeInst
                ? '<div class="game-progress-bar game-install-bar"><div class="game-progress-fill" style="width:' + pctVal + '%"></div></div>'
                : '');
            const cancelBtn = document.getElementById('gameInstallCancel');
            if (cancelBtn) {
              cancelBtn.onclick = async () => {
                cancelBtn.disabled = true;
                const res = await gamesRequest('/api/games/install-cancel', {});
                if (res && res.message) setMeta(res.message);
                await paint();
              };
            }
          } else {
            installBox.hidden = true;
          }
        }

        const liveLogs = queue.live_logs || [];
        if (queue.running && liveLogs.length) {
          liveBox.hidden = false;
          liveBox.innerHTML =
            '<div class="game-drawer-head"><strong>实时日志（' + escapeHtml(queue.current_name || queue.current_id || '') + '）</strong></div>' +
            '<pre class="game-live-pre">' + escapeHtml(liveLogs.slice(-25).join('\n')) + '</pre>';
        } else {
          liveBox.hidden = true;
        }

        if (!managerItems.length) {
          list.innerHTML = '<p class="muted">还没有交给我的游戏，点上面的「+ 添加游戏」绑定本地脚本目录，或启用 MAA / M7A 扩展。</p>';
          return;
        }

        const openConfig = new Set(
          Array.from(list.querySelectorAll('.game-card'))
            .filter((card) => card.querySelector('.game-config[open]'))
            .map((card) => card.dataset.id || ''),
        );

        list.innerHTML = '';

        managerItems.forEach((item) => {
          const card = document.createElement('div');
          card.className = 'form-card game-card';
          card.dataset.id = item.id;
          card.dataset.name = item.ext_name || item.id;

          const stMeta = STATUS_LABELS[item.status] || { text: item.status || '未知', cls: 'idle' };
          const modeLabel = MODE_LABELS[item.mode] || item.mode;
          const badgeHtml = item.error
            ? '<span class="status bad">' + escapeHtml(item.error) + '</span>'
            : '<span class="status ' + stMeta.cls + '">' + escapeHtml(stMeta.text) +
              (item.running && item.pid ? ' · pid ' + item.pid : '') + '</span>';

          const top = document.createElement('div');
          top.className = 'game-top';

          const text = document.createElement('div');
          text.className = 'game-text';

          const titleRow = document.createElement('div');
          titleRow.className = 'ext-title-row';

          const dragHandle = document.createElement('span');
          dragHandle.className = 'game-drag-handle';
          dragHandle.title = '拖拽调整队列顺序';
          dragHandle.textContent = '⋮⋮';

          const qLabel = document.createElement('label');
          qLabel.className = 'game-queue-toggle';
          qLabel.title = '勾选后纳入「开始队列」自动执行';
          const qChk = document.createElement('input');
          qChk.type = 'checkbox';
          qChk.className = 'game-queue-chk';
          qChk.checked = !!item.in_queue;
          qChk.onchange = async () => {
            try {
              await saveCurrentOrder();
              await paint();
            } catch (err) {
              qChk.checked = !qChk.checked;
              setMeta('队列设置未保存：' + String(err));
            }
          };
          qLabel.append(qChk);

          const nameSpan = document.createElement('span');
          nameSpan.className = 'ext-name';
          nameSpan.textContent = item.name;

          const modeTag = document.createElement('span');
          modeTag.className = 'mem-tag';
          modeTag.textContent = modeLabel;

          titleRow.append(dragHandle, qLabel, nameSpan, modeTag);
          if (item.version) {
            const verTag = document.createElement('span');
            verTag.className = 'mem-tag';
            verTag.textContent = item.version.startsWith('v') ? item.version : ('v' + item.version);
            titleRow.append(verTag);
          }
          if (item.has_update) {
            const updTag = document.createElement('span');
            updTag.className = 'status warn game-update-dot';
            updTag.textContent = '有新版 ' + (item.latest_version || '');
            titleRow.append(updTag);
          }
          text.append(titleRow);

          const desc = document.createElement('div');
          desc.className = 'game-desc';
          desc.textContent = item.description || '';
          text.append(desc);

          const line = document.createElement('div');
          line.className = 'game-line';
          line.innerHTML = badgeHtml +
            (item.last_done_date ? ' · 最近完成：' + escapeHtml(item.last_done_date) : '') +
            (item.path ? ' · 目录：' + escapeHtml(item.path) : '');
          text.append(line);

          if (!item.installed && item.homepage) {
            const hint = document.createElement('div');
            hint.className = 'game-install-hint';
            hint.append(document.createTextNode('未检测到可执行文件：可前往 '));
            const link = document.createElement('a');
            link.href = item.homepage;
            link.target = '_blank';
            link.rel = 'noopener';
            link.textContent = item.name + ' 主页';
            hint.append(link);
            hint.append(document.createTextNode(' 下载，或检查绑定目录。'));
            text.append(hint);
          } else if (item.needs_setup) {
            const setupHint = document.createElement('div');
            setupHint.className = 'game-install-hint';
            setupHint.textContent = item.setup_hint || '首次使用需先点击「初始化环境」完成环境部署，再点击「启动 GUI」配置游戏路径。';
            text.append(setupHint);
          }

          top.append(text);

          const actions = document.createElement('div');
          actions.className = 'game-card-actions';

          if (item.running) {
            const stopBtn = document.createElement('button');
            stopBtn.type = 'button';
            stopBtn.className = 'danger';
            stopBtn.textContent = '停止运行';
            stopBtn.onclick = async () => {
              stopBtn.disabled = true;
              const res = item.ext_name
                ? await gamesRequest('/api/games/stop', { name: item.ext_name })
                : await gamesRequest('/api/games/queue/stop', {});
              if (res && res.message) setMeta(res.message);
              await paint();
            };
            actions.append(stopBtn);
          } else {
            if (item.needs_setup && item.has_setup) {
              const setupBtn = document.createElement('button');
              setupBtn.type = 'button';
              setupBtn.className = 'primary';
              setupBtn.textContent = '初始化环境';
              setupBtn.onclick = async () => {
                setupBtn.disabled = true;
                const res = await gamesRequest('/api/games/' + encodeURIComponent(item.id) + '/setup', {});
                if (res && res.message) setMeta(res.message);
                setupBtn.disabled = false;
              };
              actions.append(setupBtn);
            }
            const runBtn = document.createElement('button');
            runBtn.type = 'button';
            // 顶部「开始队列」已是本页唯一主按钮；卡片里的单跑改成次要样式（2026-12-08）。
            runBtn.textContent = '单跑日常';
            runBtn.onclick = async () => {
              runBtn.disabled = true;
              const res = await gamesRequest('/api/games/' + encodeURIComponent(item.id) + '/run', { force: true });
              if (res && res.message) setMeta(res.message);
              await paint();
            };
            actions.append(runBtn);
          }

          if (item.has_gui) {
            const guiBtn = document.createElement('button');
            guiBtn.type = 'button';
            guiBtn.textContent = '启动 GUI';
            guiBtn.onclick = async () => {
              guiBtn.disabled = true;
              const res = await gamesRequest('/api/games/' + encodeURIComponent(item.id) + '/gui', {});
              if (res && res.message) setMeta(res.message);
              guiBtn.disabled = false;
            };
            actions.append(guiBtn);
          }

          if (item.mode === 'managed') {
            const updBtn = document.createElement('button');
            updBtn.type = 'button';
            updBtn.textContent = item.has_update ? '更新到新版' : '更新';
            updBtn.onclick = async () => {
              updBtn.disabled = true;
              const res = await gamesRequest('/api/games/' + encodeURIComponent(item.id) + '/update', {});
              if (res && res.message) setMeta(res.message);
              await paint();
            };
            actions.append(updBtn);
          }

          const cardRepBtn = document.createElement('button');
          cardRepBtn.type = 'button';
          cardRepBtn.textContent = '战报';
          cardRepBtn.onclick = () => openReportsDrawer(item.id);
          actions.append(cardRepBtn);

          if (item.mode !== 'extension') {
            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.textContent = '移除';
            delBtn.title = item.mode === 'managed'
              ? '移除记录，可选清理托管安装目录'
              : '仅移除记录，不删除本地磁盘文件';
            delBtn.onclick = async () => {
              delBtn.disabled = true;
              let deleteFiles = false;
              if (item.mode === 'managed' && typeof window.confirm === 'function') {
                const delMsg = '是否同时删除托管安装目录？点「取消」则仅移除记录保留文件。';
                deleteFiles = window.confirm(window.VeyraI18n ? window.VeyraI18n.t(delMsg) : delMsg);
              }
              const q = deleteFiles ? '?delete_files=1' : '';
              const res = await gamesRequest('/api/games/' + encodeURIComponent(item.id) + q, {}, 'DELETE');
              if (res && res.message) setMeta(res.message);
              await paint();
            };
            actions.append(delBtn);
          }

          top.append(actions);
          card.append(top);

          // 保留原有 maa / m7a 功能开关
          if (!item.error && item.ext_name && (item.features || []).length) {
            const box = document.createElement('div');
            box.className = 'game-features';
            item.features.forEach((feat) => {
              const label = document.createElement('label');
              label.className = 'game-switch';
              if (feat.hint) label.title = feat.hint;
              const input = document.createElement('input');
              input.type = 'checkbox';
              input.checked = !!feat.value;
              input.onchange = async () => {
                input.disabled = true;
                try {
                  const resp = await fetch('/api/extensions/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                      name: item.ext_name,
                      values: { [feat.key]: input.checked },
                    }),
                  });
                  const rdata = await resp.json().catch(() => ({}));
                  if (!resp.ok || rdata.error) {
                    throw new Error(rdata.error || ('保存失败（' + resp.status + '）'));
                  }
                } catch (err) {
                  input.checked = !input.checked;
                  setMeta('没存上：' + String(err));
                } finally {
                  input.disabled = false;
                  await paint();
                }
              };
              label.append(input);
              label.append(document.createTextNode(feat.label || feat.key));
              box.append(label);
            });
            card.append(box);
          }

          // 保留原有 maa / m7a 精细参数区
          if (!item.error && item.ext_name && (item.config || []).length) {
            const box = document.createElement('details');
            box.className = 'game-config';
            if (openConfig.has(item.id)) box.open = true;
            const summary = document.createElement('summary');
            summary.textContent = '任务参数';
            box.append(summary);
            const grid = document.createElement('div');
            grid.className = 'ext-config';
            const inputs = {};
            item.config.forEach((field) => {
              const label = document.createElement('label');
              if (field.hint) label.title = field.hint;
              label.append(document.createTextNode(field.label || field.key));
              const input = document.createElement('input');
              if (field.type === 'number') {
                input.type = 'number';
                input.value = field.value ?? '';
              } else if (field.type === 'bool') {
                input.type = 'checkbox';
                input.checked = !!field.value;
              } else {
                input.type = 'text';
                input.value = field.value ?? '';
              }
              inputs[field.key] = { input, type: field.type };
              label.append(input);
              grid.append(label);
            });
            const save = document.createElement('button');
            save.type = 'button';
            save.className = 'primary';
            save.dataset.feedback = 'save';
            save.textContent = '保存参数';
            save.onclick = async () => {
              const values = {};
              Object.entries(inputs).forEach(([key, { input, type }]) => {
                values[key] = type === 'bool' ? input.checked : input.value;
              });
              save.disabled = true;
              try {
                const resp = await fetch('/api/extensions/config', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ name: item.ext_name, values }),
                });
                const rdata = await resp.json().catch(() => ({}));
                if (!resp.ok || rdata.error) {
                  throw new Error(rdata.error || ('保存失败（' + resp.status + '）'));
                }
                setMeta('参数已保存');
                await paint(item.id);
              } catch (err) {
                setMeta('没存上：' + String(err));
                save.disabled = false;
              }
            };
            grid.append(save);
            box.append(grid);
            card.append(box);
          }

          list.append(card);
          if (savedId === item.id) window.VeyraFeatures.feedback.saved(card.querySelector('[data-feedback="save"]'));
        });
      }

      await paint();
      stopGamesPoll();
      gamesTimer = setInterval(() => {
        if (dragging || savingOrder || !addDrawer.hidden || !reportsDrawer.hidden) return;
        if (list.querySelector('.game-config[open]')) return;
        paint();
      }, 2000);
    }

    return { render: renderGames, stopPoll: stopGamesPoll };
  };
})();
