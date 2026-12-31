// 两个入口共用的页面导航。索引不含聊天记录、卡片内容或远程查询。
(() => {
  const pages = [
    ['chat', '对话', 'chat 伙伴 消息'],
    ['sessions', '会话', 'sessions 切换 新建 历史'],
    ['tasks', '任务', 'tasks 提醒 委托 待办'],
    ['memory', '记忆', 'memory 笔记 档案'],
    ['games', '游戏', 'games 队列'],
    ['appearance', '外观', 'appearance 主题 气泡 深色 浅色'],
    ['models', '形象与桌宠', 'pet avatar 立绘'],
    ['settings', '常规与备份', 'settings 设置 语言 字号'],
    ['start', '模型连接', 'model api 开始'],
    ['persona', '人格', 'persona 人设'],
    ['voice', '语音', 'voice tts asr 朗读 通话'],
    ['habits', '习惯与定时', 'habits 手机访问'],
    ['extensions', '扩展与 MCP', 'extensions 工具'],
    ['usage', '用量', 'usage 消费 统计 token 费用'],
    ['theater-chat', '剧场对话', 'theater chat 扮演'],
    ['theater-cards', '角色卡库', 'theater cards 导入 角色卡'],
    ['theater-lorebooks', '世界书', 'theater lorebook 词条'],
    ['theater-settings', '剧场设置', 'theater settings 模型连接 预设 扩展 外观 主题 配色 明暗'],
  ];
  const paths = {
    search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
    light: 'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
    dark: 'M20.8 13.5A9 9 0 0 1 10.5 3.2a9 9 0 1 0 10.3 10.3Z',
    system: 'M4 4h16q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM12 17v3m-4 0h8',
    attach: 'M19 12l-7 7a6 6 0 0 1-8.5-8.5l7-7a4 4 0 1 1 5.6 5.6l-7 7a2 2 0 0 1-2.8-2.8l6-6',
    tasks: 'M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2',
    sessions: 'M3 5h15v11H9l-5 4v-4H3ZM21 8v11H11',
    enter: 'M20 5v9H4m5-5-5 5 5 5',
  };
  const icon = (key) => '<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' + paths[key] + '"/></svg>';
  const isStage = (id) => id.startsWith('theater-');
  function findPages(text, current) {
    const query = text.trim().toLowerCase();
    return pages.map(([id, label, terms]) => {
      const group = isStage(id) ? '剧场' : '伙伴';
      const haystack = [label, group, terms].join(' ').toLowerCase();
      const matches = query.split(/\s+/).every(word => haystack.includes(word));
      const score = (label.startsWith(query) ? 4 : 0) + (isStage(id) === isStage(current) ? 2 : 0) + (id !== current ? 1 : 0);
      return { id, label, group, score, matches };
    }).filter(item => item.matches).sort((a, b) => b.score - a.score);
  }

  function installLocalTheme() {
    const themeKey = 'veyra_offline_theme';
    const modeKey = 'veyra_offline_mode';
    const themes = new Map([
      ['studio', '靛蓝'], ['original', '粉玫'], ['canopy', '苔绿'], ['current', '青碧'],
      ['hearth', '暖橙'], ['orchid', '兰紫'], ['classic', '雾梅'],
    ]);
    const modes = new Map([['light', '浅色'], ['dark', '深色'], ['system', '跟随系统']]);
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const root = document.documentElement;
    const meta = document.querySelector('meta[name="theme-color"]');
    let theme = 'studio';
    let mode = 'system';
    function save() {
      try {
        localStorage.setItem(modeKey, mode);
        localStorage.setItem(themeKey, theme);
      } catch (_) { /* 禁用存储时仍可在当前页面切换。 */ }
    }
    function restore() {
      try {
        const saved = localStorage.getItem(themeKey);
        const preference = localStorage.getItem(modeKey);
        // 旧版本把明暗存进了主题键。先保存明暗，再覆盖旧键。
        theme = themes.has(saved) ? saved : 'studio';
        mode = modes.has(preference) ? preference : modes.has(saved) ? saved : 'system';
        if (modes.has(saved)) save();
      } catch (_) {}
      sync();
    }
    function sync() {
      root.dataset.theme = theme;
      root.dataset.mode = mode === 'system' ? (media.matches ? 'dark' : 'light') : mode;
      root.style.colorScheme = root.dataset.mode;
      if (meta) meta.content = getComputedStyle(root).backgroundColor;
    }
    restore();
    const followSystem = () => { if (mode === 'system') sync(); };
    if (media.addEventListener) media.addEventListener('change', followSystem);
    else media.addListener(followSystem);
    // 从剧场返回缓存的连接页时，重新读入刚选的配色。
    window.addEventListener('pageshow', event => {
      if (event.persisted) {
        restore();
        const pane = document.getElementById('offlineAppearance');
        if (pane) paint(pane);
      }
    });
    function paint(pane) {
      pane.querySelectorAll('button[data-choice]').forEach(btn => {
        btn.setAttribute('aria-pressed', String(btn.dataset.choice === mode));
      });
      pane.querySelectorAll('button[data-palette]').forEach(btn => {
        btn.setAttribute('aria-pressed', String(btn.dataset.palette === theme));
      });
    }
    // 设置页会重建，只在当前面板绑定控件。系统监听器不持有已卸载的按钮。
    return (pane) => {
      pane.querySelector('.appearance-mode').innerHTML = Array.from(modes, ([key, label]) =>
        `<button type="button" data-choice="${key}">${icon(key)}${label}</button>`).join('');
      pane.querySelector('.offline-themes').innerHTML = Array.from(themes, ([key, label]) =>
        `<button type="button" data-palette="${key}"><span aria-hidden="true" data-swatch="${key}"></span>${label}</button>`).join('');
      pane.onclick = event => {
        const button = event.target.closest('button');
        if (!button) return;
        const { choice, palette } = button.dataset;
        if (modes.has(choice)) mode = choice;
        else if (themes.has(palette)) theme = palette;
        else return;
        sync();
        save();
        paint(pane);
      };
      paint(pane);
    };
  }

  function mount({ current, navigate, offline = false, onOpenChange }) {
    // 离线端只有四个底栏页面，不再创建查找按钮和弹窗；桌面/在线端保留原来的快速查找。
    let close = () => false;
    let open = () => {};

    if (!offline) {
      const trigger = document.getElementById('quickOpen');
      const dialog = document.createElement('dialog');
      dialog.className = 'quick-dialog';
      dialog.setAttribute('aria-label', '快速查找');
      dialog.innerHTML = '<div class="quick-field">' + icon('search') +
        '<input type="search" autofocus autocomplete="off" role="combobox" aria-label="查找页面或功能" placeholder="查找页面或功能…" aria-autocomplete="list" aria-controls="quickList" aria-expanded="true">' +
        '<button type="button" aria-label="关闭查找">取消</button></div>' +
        '<div id="quickList" role="listbox" aria-label="可用页面"></div>' +
        '<p class="quick-none" role="status" hidden>没有找到，试试更短的关键词</p>' +
        '<div class="quick-help">↑ ↓ 选择　 Enter 打开　 Esc 关闭</div>';
      const field = dialog.querySelector('input');
      const list = dialog.querySelector('#quickList');
      const empty = dialog.querySelector('.quick-none');
      document.body.appendChild(dialog);
      trigger.hidden = false;
      const mac = /Mac|iPhone|iPad/.test(navigator.platform);
      trigger.innerHTML = icon('search');
      trigger.title = '快速查找 (' + (mac ? '⌘ K' : 'Ctrl+K') + ')';
      trigger.setAttribute('aria-keyshortcuts', mac ? 'Meta+K' : 'Control+K');
      document.querySelectorAll('[data-welcome]').forEach(b => b.insertAdjacentHTML('afterbegin', icon(b.dataset.welcome)));
      let index = 0;
      let results = [];
      let previous;
      function select(i, scroll = true) {
        if (!results.length) return;
        index = (i + results.length) % results.length;
        Array.from(list.children).forEach((el, j) => el.setAttribute('aria-selected', String(j === index)));
        const active = list.children[index];
        field.setAttribute('aria-activedescendant', active.id);
        if (scroll) active.scrollIntoView({ block: 'nearest' });
      }
      function paint() {
        results = findPages(field.value, current());
        empty.hidden = results.length > 0;
        field.removeAttribute('aria-activedescendant');
        list.innerHTML = results.map((item, i) =>
          '<div role="option" id="quickItem' + i + '" data-index="' + i + '">' +
          '<span>' + item.label + '</span><small>' + (item.id === current() ? '当前页面' : item.group) +
          '</small>' + icon('enter') + '</div>').join('');
        list.scrollTop = 0;
        select(0, false);
      }
      function closeSearch() {
        if (!dialog.open) return false;
        dialog.close();
        onOpenChange?.(false);
        if (previous?.isConnected) previous.focus({ preventScroll: true });
        return true;
      }
      function openSearch() {
        if (dialog.open || document.querySelector('dialog[open],.modal-mask:not([hidden]),.img-viewer:not([hidden]),.attach-sheet.open,.vd-sheet,.th-modal-mask:not([hidden])')) return;
        window.__veyraRail?.close();
        previous = document.activeElement;
        field.value = '';
        paint();
        dialog.showModal();
        window.VeyraControls?.revealSearch?.(dialog);
        onOpenChange?.(true);
        field.focus();
      }
      function run(i) {
        const target = results[i]?.id;
        if (!target) return;
        closeSearch();
        if (target !== current()) navigate(target);
      }
      trigger.onclick = openSearch;
      const phone = document.getElementById('phoneQuick');
      if (phone) {
        phone.innerHTML = icon('search') + '查找功能';
        phone.onclick = openSearch;
        phone.hidden = false;
      }
      dialog.querySelector('button').onclick = closeSearch;
      dialog.addEventListener('click', e => { if (e.target === dialog) closeSearch(); });
      dialog.addEventListener('cancel', e => { e.preventDefault(); closeSearch(); });
      field.addEventListener('input', paint);
      field.addEventListener('keydown', e => {
        if (e.isComposing || e.keyCode === 229) return;
        if (e.key === 'Enter') run(index);
        else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') select(index + (e.key === 'ArrowUp' ? -1 : 1));
        else return;
        e.preventDefault();
        e.stopPropagation();
      });
      list.addEventListener('pointermove', e => {
        const item = e.target.closest('[data-index]');
        if (item && e.pointerType === 'mouse' && +item.dataset.index !== index) select(+item.dataset.index, false);
      });
      list.addEventListener('click', e => {
        const item = e.target.closest('[data-index]');
        if (item) run(+item.dataset.index);
      });
      document.addEventListener('keydown', e => {
        if (e.isComposing || e.keyCode === 229 || e.defaultPrevented) return;
        if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          if (!e.repeat && !close()) open();
        } else if (dialog.open && e.key === 'Escape') {
          e.preventDefault();
          e.stopImmediatePropagation();
          close();
        }
      }, true);
      close = closeSearch;
      open = openSearch;
    }

    document.addEventListener('keydown', e => {
      if (e.defaultPrevented || e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.target.closest?.('.vd-dock')) return; // 交给 Radix 的 roving focus 处理。
      const group = e.target.closest?.('.mode-switch,.vp-subtabs,.th-set-tabs,.th-helper-subtabs,.appearance-mode,.offline-themes,.m-nav');
      if (!group) return;
      const buttons = Array.from(group.querySelectorAll('button:not([hidden]):not(:disabled)'));
      const i = buttons.indexOf(e.target);
      if (i === -1) return;
      const target = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: buttons.length - 1 }[e.key];
      if (!Number.isInteger(target)) return;
      e.preventDefault();
      const next = buttons[(target + buttons.length) % buttons.length];
      next.focus({ preventScroll: true });
      next.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      next.click();
    });
    // 仅增强静态入口。组件加载期间、未构建或加载失败时保留原生控件。
    let updateDock;
    function enhance() {
      const container = document.querySelector(offline ? '.m-nav' : '.welcome-actions');
      if (!container || !window.VeyraControls) return;
      const buttons = Array.from(container.querySelectorAll('button'));
      updateDock = window.VeyraControls.mountDock({
        container, buttons, offline, current: current(),
        activate(id) {
          if (offline) navigate(id);
          // 其他欢迎操作仍走 app.js 的 data-welcome 事件委托。
          else if (id === 'search') open();
        },
      });
    }
    if (window.VeyraControls) enhance();
    else document.addEventListener('veyra:controls-ready', enhance, { once: true });
    return { close, setActive: id => updateDock?.(id) };
  }
  window.VeyraInterface = { mount, installLocalTheme, findPages, icon };
})();
