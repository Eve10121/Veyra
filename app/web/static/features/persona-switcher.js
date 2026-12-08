// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：人格/会话切换联动、头像与顶栏模式菜单
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.personaSwitcher = function (ctx) {
    const {
      banner,
      botNameEl,
      modelEl,
      turnsEl,
      modeBtn,
      modeMenu,
      log,
      state,
      getPanelEl,
      pickAvatar,
      addSystemNote,
      loadHistory,
      confirmDialog,
      setPanel,
    } = ctx;

    // 头像地址：带上会话 key 和时间戳
    function avatarUrl() {
      const q = [];
      if (state.avatarKey) q.push('key=' + encodeURIComponent(state.avatarKey));
      if (state.avatarStamp) q.push('t=' + state.avatarStamp);
      return '/avatar.png' + (q.length ? '?' + q.join('&') : '');
    }

    // 主人头像地址（换图后加时间戳，避免吃旧缓存）
    function userAvatarUrl() {
      return '/user-avatar.png' + (state.userAvatarStamp ? '?t=' + state.userAvatarStamp : '');
    }

    // —— 点顶栏头像：看大图，下面一个「更改图片」——
    function openAvatarDialog() {
      const mask = document.getElementById('avatarMask');
      const big = document.getElementById('avatarBig');
      if (!mask || !big) return;
      big.src = avatarUrl();
      mask.hidden = false;
    }

    function closeAvatarDialog() {
      const mask = document.getElementById('avatarMask');
      if (mask) mask.hidden = true;
    }

    (function wireAvatarDialog() {
      const el = document.getElementById('avatar');
      const mask = document.getElementById('avatarMask');
      if (el) el.addEventListener('click', openAvatarDialog);
      if (!mask) return;
      mask.addEventListener('click', (event) => {
        if (event.target === mask) closeAvatarDialog();
      });
      document.getElementById('avatarClose').onclick = closeAvatarDialog;
      document.getElementById('avatarChange').onclick = () => {
        // 走习惯里那套裁剪 + 上传；没有作用域下拉时默认「当前对话」
        pickAvatar(() => {
          state.hasAvatar = true;
          state.avatarStamp = Date.now();
          syncHeaderAvatar();
          refreshAvatarImages();
          const big = document.getElementById('avatarBig');
          if (big) big.src = avatarUrl();
        });
      };
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && !mask.hidden) closeAvatarDialog();
      });
    })();

    function avatarNode(cls) {
      const img = document.createElement('img');
      img.className = cls;
      img.src = avatarUrl();
      img.alt = '';
      return img;
    }

    function miniNode(role) {
      const mini = document.createElement('div');
      mini.className = 'mini';
      if (role === 'user') {
        if (state.hasUserAvatar) {
          const im = document.createElement('img');
          // 单独一个类：refreshAvatarImages() 只该改「她」的头像，
          // 否则一切会话就会把主人的头像也刷成她的（2026-11-30 用户实机踩到）
          im.className = 'mini-img user-mini-img';
          im.alt = '';
          im.src = userAvatarUrl();
          mini.appendChild(im);
        } else {
          mini.textContent = '🐾';
        }
      } else if (state.hasAvatar) {
        mini.appendChild(avatarNode('mini-img'));
      } else {
        mini.textContent = '🐟';
      }
      return mini;
    }

    function syncHeaderAvatar() {
      const box = document.getElementById('avatar');
      if (!box) return;
      if (state.hasAvatar) {
        // 每次都重建：换头像后要拿到带新时间戳的图，别用缓存
        box.innerHTML = '';
        box.appendChild(avatarNode('avatar-img'));
      } else {
        box.textContent = '🐟';
      }
    }

    // 悬浮球用她的头像（2026-11-30 用户提议）；没有头像就保持默认那颗心
    function syncBondBall() {
      const ballEl = document.getElementById('bondBall');
      if (!ballEl || !state.hasAvatar) return;
      const img = ballEl.querySelector('img.bond-ball-img');
      if (img) {
        img.src = avatarUrl();
        return;
      }
      ballEl.innerHTML = '';
      const im = document.createElement('img');
      im.className = 'bond-ball-img';
      im.alt = '';
      im.src = avatarUrl();
      // 图片默认可以被浏览器「原生拖拽」，会把我们的 pointer 拖动顶掉（球拖到一半就不动了）
      im.draggable = false;
      ballEl.appendChild(im);
    }

    // 换头像后，**已经渲染出来的**消息行也要跟着换。
    // （syncHeaderAvatar 只管顶栏；历史消息里的 <img> 是当时建的，src 还指着旧的。）
    // 只动「她」的头像：主人的那个带 user-mini-img，别一起刷（2026-11-30 实机踩到）。
    function refreshAvatarImages() {
      document.querySelectorAll('img.mini-img:not(.user-mini-img), img.avatar-img').forEach((img) => {
        img.src = avatarUrl();
      });
      if (!state.hasAvatar) return;
      // 之前没有头像时，消息行里放的是 🐟 文字；现在有了就替换成图片（🐾 是主人的，别动）
      document.querySelectorAll('.mini').forEach((mini) => {
        if (!mini.querySelector('img') && mini.textContent.trim() === '🐟') {
          mini.textContent = '';
          mini.appendChild(avatarNode('mini-img'));
        }
      });
    }

    // 主人头像换了之后，把已经渲染出来的「我」那一侧的头像一起换掉
    function refreshUserAvatars() {
      document.querySelectorAll('#log > .row.user .mini').forEach((mini) => {
        mini.innerHTML = '';
        if (state.hasUserAvatar) {
          const im = document.createElement('img');
          im.className = 'mini-img user-mini-img';
          im.alt = '';
          im.src = userAvatarUrl();
          mini.appendChild(im);
        } else {
          mini.textContent = '🐾';
        }
      });
    }

    // —— 会话模式：对话 / 工作任务 ——
    // 服务端按模式收窄工具表（ext_tools.CHAT_CORE_TOOLS + 扩展 manifest 的 chat_safe），
    // 这里只负责显示和切换；切完刷新 meta，顶栏状态跟着变。
    function applyMode(mode) {
      state.sessionMode = mode === 'chat' ? 'chat' : 'work';
      if (!modeBtn) return;
      modeBtn.textContent = state.sessionMode === 'chat' ? '对话' : '工作任务';
      modeBtn.dataset.mode = state.sessionMode;
      if (modeMenu) {
        modeMenu.querySelectorAll('button[data-mode]').forEach((btn) => {
          btn.classList.toggle('on', btn.dataset.mode === state.sessionMode);
        });
      }
    }

    // 把下拉夹进视口：手机竖屏只有 390 左右，右对齐胶囊会伸到屏幕外（2026-11-18 实机截图）。
    // 坐标相对 .mode-wrap 算（它和胶囊一样大），所以用 absolute；用 fixed 会被 header 的
    // backdrop-filter 带偏（filter 祖先会让 fixed 变成相对它定位）。
    function placeModeMenu() {
      if (!modeBtn || !modeMenu) return;
      const rect = modeBtn.getBoundingClientRect();
      const margin = 12;
      const gap = 8;
      const width = Math.min(260, window.innerWidth - margin * 2);
      modeMenu.style.width = width + 'px';
      let left = rect.right - width;
      left = Math.max(margin, Math.min(left, window.innerWidth - width - margin));
      modeMenu.style.left = left - rect.left + 'px';
      let top = rect.height + gap;
      const height = modeMenu.offsetHeight || 0;
      // 下面放不下就翻到胶囊上面（小窗 / 横屏）
      if (height && rect.bottom + gap + height > window.innerHeight - margin) {
        top = -(height + gap);
      }
      modeMenu.style.top = top + 'px';
    }

    function closeModeMenu() {
      if (!modeMenu || modeMenu.hidden) return;
      modeMenu.hidden = true;
      if (modeBtn) modeBtn.setAttribute('aria-expanded', 'false');
    }

    async function switchMode(mode) {
      closeModeMenu();
      if (mode === state.sessionMode || !modeBtn) return;
      modeBtn.disabled = true;
      try {
        const resp = await fetch('/api/sessions/mode', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
        applyMode(mode);
        refreshMeta();
      } catch (err) {
        addSystemNote('模式', String((err && err.message) || err));
      } finally {
        modeBtn.disabled = false;
      }
    }

    async function refreshMeta() {
      try {
        const resp = await fetch('/api/meta');
        if (resp.status === 401) {
          banner.textContent = '缺少访问令牌：请用桌面快捷方式打开，或用带 ?t= 的链接';
          banner.classList.add('show');
          return;
        }
        const meta = await resp.json();
        applyMode(meta.mode || 'work');
        const prevAvatarKey = state.avatarKey;
        state.avatarKey = meta.session || '';
        if (meta.bot) {
          state.botName = meta.bot;
          // 顶栏名字：会话起了名字就用它（跟对话名统一），否则用习惯里的名字
          // 窗口标题保持固定：打字热键是按标题找窗口的，标题不能跟着变。
          botNameEl.textContent = meta.title || meta.bot;
          // 模型名不再显示在顶栏（顶栏只留名字 + 条数），想知道是什么模型就悬停在名字上
          botNameEl.title = meta.model ? '模型：' + meta.model : '';
          if (!document.title) document.title = 'Veyra · 本地对话';
        }
        if (state.avatarKey !== prevAvatarKey && typeof state.onBondSessionChange === 'function') {
          state.onBondSessionChange(state.avatarKey);
        }
        if (modelEl) modelEl.textContent = meta.model || '…';
        turnsEl.textContent = `${meta.turns} 条对话` + (meta.summary ? ` · 摘要 ${meta.summary} 字` : '');
        state.hasAvatar = !!meta.avatar;
        // 用头像文件的 mtime 当版本号：换图（全局或某个会话）后地址会变，不会吃旧缓存
        if (meta.avatar_mtime) state.avatarStamp = Number(meta.avatar_mtime) || state.avatarStamp;
        syncHeaderAvatar();
        syncBondBall();
        refreshAvatarImages();
        // 主人头像（2026-11-30）：没有自定义图就一直用 🐾
        const nextUserAvatar = !!meta.user_avatar;
        const nextUserStamp = Number(meta.user_avatar_mtime) || 0;
        if (nextUserAvatar !== state.hasUserAvatar || (nextUserStamp && nextUserStamp !== state.userAvatarStamp)) {
          state.hasUserAvatar = nextUserAvatar;
          if (nextUserStamp) state.userAvatarStamp = nextUserStamp;
          refreshUserAvatars();
        }
        // 页面还空着、但服务端已经有消息了（比如手机上发的）→ 补一次重载，
        // 否则会出现「顶栏写 2 条对话、正文一片空白」。
        if (meta.turns > 0 && !log.querySelector('.row') && !log.querySelector('.sysnote')) {
          loadHistory();
        }
      } catch (_) { /* 页面还能用 */ }
    }

    // —— 顶栏模式切换与更多操作菜单 ——
    const moreBtn = document.getElementById('moreBtn');
    const moreMenu = document.getElementById('moreMenu');
    function closeMoreMenu() {
      if (!moreMenu || !moreBtn) return;
      moreMenu.hidden = true;
      moreBtn.setAttribute('aria-expanded', 'false');
    }
    if (modeBtn && modeMenu) {
      modeBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        closeMoreMenu();
        const open = modeMenu.hidden;
        modeMenu.hidden = !open;
        if (open) placeModeMenu();
        modeBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      modeMenu.addEventListener('click', (event) => {
        const btn = event.target.closest('button[data-mode]');
        event.stopPropagation();
        if (btn) switchMode(btn.dataset.mode);
      });
      document.addEventListener('click', () => closeModeMenu());
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeModeMenu();
      });
      window.addEventListener('resize', closeModeMenu);
    }
    if (moreBtn && moreMenu) {
      moreBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        closeModeMenu();
        const open = moreMenu.hidden;
        moreMenu.hidden = !open;
        moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      document.addEventListener('click', () => closeMoreMenu());
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeMoreMenu();
      });
      window.addEventListener('resize', closeMoreMenu);
    }

    const resetBtn = document.getElementById('reset');
    if (resetBtn) {
      resetBtn.addEventListener('click', async () => {
        closeMoreMenu();
        if (!(await confirmDialog('清空这段对话？摘要也会一起清掉。'))) return;
        await fetch('/api/reset', { method: 'POST' });
      });
    }

    const sessionsBtn = document.getElementById('sessionsBtn');
    if (sessionsBtn) {
      sessionsBtn.addEventListener('click', () => {
        closeMoreMenu();
        const panelEl = getPanelEl();
        const open = panelEl && !panelEl.hidden && panelEl.dataset.panel === 'sessions';
        setPanel(open ? 'chat' : 'sessions');
      });
    }

    const reloadBtn = document.getElementById('reload');
    if (reloadBtn) {
      reloadBtn.addEventListener('click', async () => {
        closeMoreMenu();
        await loadHistory();
        refreshMeta();
      });
    }

    return {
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
    };
  };
})();
