// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：主题预设、外观内联变量与界面偏好同步
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.appearanceRuntime = function (ctx) {
    const { UIT, I18N, setI18nPacks, applyI18n, mergeVoicePrefs } = ctx;

    // 配色预设：浅色/深色各一张卡，id 和 CSS 的 :root[data-theme=...] 对齐
    const THEMES = [
      { id: 'studio', name: '靛蓝', light: { bg: '#f4f5f8', panel: '#ffffff', accent: '#61bee7', text: '#141821' }, dark: { bg: '#0a0b0e', panel: '#15171d', accent: '#61bee7', text: '#f2f4f8' } },
      { id: 'original', name: '玫红', light: { bg: '#f8f0f8', panel: '#ffffff', accent: '#d63384', text: '#2a1420' }, dark: { bg: '#130a15', panel: '#1e1322', accent: '#d63384', text: '#f6eaf4' } },
      { id: 'canopy', name: '橄榄', light: { bg: '#f1f5ec', panel: '#ffffff', accent: '#8a8a2e', text: '#1c2114' }, dark: { bg: '#0b120c', panel: '#151f16', accent: '#8a8a2e', text: '#eef6e7' } },
      { id: 'current', name: '青碧', light: { bg: '#edf5f5', panel: '#ffffff', accent: '#0f9b8e', text: '#0f2424' }, dark: { bg: '#071315', panel: '#0f1f21', accent: '#0f9b8e', text: '#e6f8f8' } },
      { id: 'hearth', name: '赭石', light: { bg: '#f8f1e8', panel: '#ffffff', accent: '#c2410c', text: '#2a1a10' }, dark: { bg: '#150d08', panel: '#201610', accent: '#c2410c', text: '#f9ede3' } },
      { id: 'orchid', name: '紫罗兰', light: { bg: '#f7effb', panel: '#ffffff', accent: '#c026d3', text: '#26122c' }, dark: { bg: '#130a18', panel: '#1e1325', accent: '#c026d3', text: '#f6e9fa' } },
      { id: 'classic', name: '藕荷', light: { bg: '#f6eff4', panel: '#ffffff', accent: '#9d5c8f', text: '#2a1624' }, dark: { bg: '#130c12', panel: '#1e151e', accent: '#9d5c8f', text: '#f8eaf3' } },
    ];

    let lastUiValues = {};

    // 用户选择的图片只存在当前浏览器，不进入服务端偏好、角色卡或导出数据。
    let photoUrl;
    function photoStore(value) {
      return new Promise((resolve, reject) => {
        const request = indexedDB.open('veyra-chat-appearance', 1);
        request.onupgradeneeded = () => request.result.createObjectStore('local');
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const db = request.result;
          const read = value === undefined;
          const tx = db.transaction('local', read ? 'readonly' : 'readwrite');
          const store = tx.objectStore('local');
          const op = read ? store.get('photo') : (value ? store.put(value, 'photo') : store.delete('photo'));
          tx.oncomplete = () => resolve(read ? op.result : value);
          tx.onabort = () => reject(tx.error);
          db.close();
        };
      });
    }
    function showPhoto(blob) {
      if (photoUrl) URL.revokeObjectURL(photoUrl);
      photoUrl = blob ? URL.createObjectURL(blob) : '';
      const root = document.documentElement;
      root.toggleAttribute('data-local-photo', !!photoUrl);
      if (photoUrl) root.style.setProperty('--chat-photo', 'url("' + photoUrl + '")');
      else root.style.removeProperty('--chat-photo');
    }
    const chatPhoto = {
      get active() { return !!photoUrl; },
      ready: photoStore().then(showPhoto).catch(() => {}),
      async set(file) {
        if (file) {
          if (!/^image\/(png|jpeg|webp)$/.test(file.type) || file.size > 8 * 1024 * 1024) {
            throw new Error('请选择不超过 8 MB 的 JPG、PNG 或 WebP 图片。');
          }
          const img = new Image();
          img.src = URL.createObjectURL(file);
          try {
            await img.decode();
            if (img.naturalWidth * img.naturalHeight > 24000000) throw new Error();
          } catch (_) {
            throw new Error('图片无法读取或超过 2400 万像素，请换一张。');
          } finally { URL.revokeObjectURL(img.src); }
        }
        await this.ready;
        try { showPhoto(await photoStore(file)); }
        catch (_) { throw new Error('本机存储不可用或空间不足，未更改图片。'); }
      },
    };

    function effectiveThemeMode(values) {
      const mode = values.theme_mode || 'light';
      if (mode !== 'system') return mode === 'dark' ? 'dark' : 'light';
      return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
        ? 'dark'
        : 'light';
    }

    function notifyHostTheme(mode, palette) {
      // WebView2 宿主收到后把原生标题栏一起切深/浅；浏览器里没有这个对象，静默跳过。
      // 颜色从 THEMES 的已知 hex 取，不读 color-mix 的计算值（WebView2/Chrome
      // 可能返回 color(srgb ...)，解析出来会把标题栏染成怪色）。
      try {
        if (!(window.chrome && window.chrome.webview && window.chrome.webview.postMessage)) {
          return;
        }
        const theme = THEMES.find((item) => item.id === palette);
        const hex = theme
          ? theme[mode].bg
          : (mode === 'dark' ? '#0b0c10' : '#ffffff');
        window.chrome.webview.postMessage('theme|' + mode + '|' + hex);
      } catch (_) { /* ignore */ }
    }

    function applyAppearance(values) {
      const root = document.documentElement;
      const mode = effectiveThemeMode(values);
      const palette = mode === 'dark'
        ? (values.theme_dark || 'studio')
        : (values.theme_light || 'studio');
      root.dataset.mode = mode;
      root.dataset.theme = palette;
      const color = String(values.theme_accent || '').trim();
      if (/^#[0-9a-fA-F]{6}$/.test(color)) {
        // 自定义主色压过预设：直接写内联变量（优先级最高）
        const r = parseInt(color.slice(1, 3), 16);
        const g = parseInt(color.slice(3, 5), 16);
        const b = parseInt(color.slice(5, 7), 16);
        const lum = 0.299 * r + 0.587 * g + 0.114 * b;
        root.style.setProperty('--tint', color);
        root.style.setProperty('--accent', color);
        root.style.setProperty('--accent-fill', color);
        root.style.setProperty('--accent-2', color);
        root.style.setProperty('--accent-bright', color);
        root.style.setProperty('--accent-glow', color + '2e');
        root.style.setProperty('--on-accent', lum > 150 ? `color-mix(in srgb, ${color} 18%, #111827)` : '#ffffff');
      } else {
        ['--tint', '--accent', '--accent-fill', '--accent-2', '--accent-bright', '--accent-glow', '--on-accent'].forEach((k) =>
          root.style.removeProperty(k)
        );
      }
      // 聊天气泡（2026-11-28）：跟主题就不写内联变量，交给 styles/chat.css；
      // 单色/渐变与主题预设保持同一套柔和低饱和质感（浅底配黑字、深底配白字）。
      function softenBubblePaint(paint, themeMode) {
        const pct = themeMode === 'dark' ? 24 : 16;
        const base = themeMode === 'dark' ? 'var(--card-bg)' : '#ffffff';
        return paint.replace(/#[0-9a-fA-F]{6}/g, (hex) => `color-mix(in srgb, ${hex} ${pct}%, ${base})`);
      }
      const accentNow = /^#[0-9a-fA-F]{6}$/.test(color)
        ? color
        : getComputedStyle(root).getPropertyValue('--accent').trim();
      const bubblePaint = UIT.bubblePaint(
        values.bubble_style,
        values.bubble_color,
        values.bubble_stops,
        accentNow,
        values.bubble_angle
      );
      if (bubblePaint) {
        root.style.setProperty('--user', softenBubblePaint(bubblePaint, mode));
        root.style.setProperty('--on-user', mode === 'dark' ? '#ffffff' : '#111827');
      } else {
        root.style.removeProperty('--user');
        root.style.removeProperty('--on-user');
      }
      // 聊天纹理：id 走属性选择器（见 styles/themes.css 的 --tex-*），透明度换算成 0~1
      root.dataset.texture = String(values.chat_texture || '');
      const textureAlpha = Number(values.chat_texture_opacity);
      const alpha = Number.isFinite(textureAlpha)
        ? Math.max(0, Math.min(80, textureAlpha)) / 100
        : 0.3;
      root.style.setProperty('--tex-alpha', String(alpha));
      // 聊天背景：跟主题就不写内联变量
      const chatBg = UIT.bgPaint(
        values.chat_bg_style,
        values.chat_bg_color,
        values.chat_bg_stops,
        accentNow,
        values.chat_bg_angle
      );
      if (chatBg) root.style.setProperty('--chat-bg', chatBg);
      else root.style.removeProperty('--chat-bg');
      root.toggleAttribute('data-chat-gradient', !!chatBg && values.chat_bg_style === 'gradient');
      root.dataset.chatCanvas = chatBg ? 'custom' : 'theme';
      lastUiValues = Object.assign({}, values);
      notifyHostTheme(mode, palette);
    }

    if (window.matchMedia) {
      const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');
      const onChange = () => {
        if ((lastUiValues.theme_mode || 'light') === 'system') applyAppearance(lastUiValues);
      };
      if (darkQuery.addEventListener) darkQuery.addEventListener('change', onChange);
      else if (darkQuery.addListener) darkQuery.addListener(onChange);
    }

    const DEFAULT_FONT_SANS = '"Inter", "Segoe UI Variable Text", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", "Microsoft YaHei", system-ui, sans-serif';

    function applyCustomFont(filename) {
      const name = String(filename || '').trim();
      const root = document.documentElement;
      let tag = document.getElementById('veyraCustomFont');
      if (!name) {
        if (tag) tag.remove();
        root.style.removeProperty('--font-sans');
        return;
      }
      if (!tag) {
        tag = document.createElement('style');
        tag.id = 'veyraCustomFont';
        document.head.appendChild(tag);
      }
      const url = '/api/fonts/' + encodeURIComponent(name);
      const css = `@font-face { font-family: "VeyraCustomFont"; src: url("${url}"); font-display: swap; }`;
      if (tag.textContent !== css) tag.textContent = css;
      root.style.setProperty('--font-sans', '"VeyraCustomFont", ' + DEFAULT_FONT_SANS);
    }

    async function applyUi(prefs) {
      const values = (prefs && prefs.values) || {};
      // 语言下拉的选项来自装了哪些语言包（后端扫描目录后给）
      if (prefs && prefs.i18n && Array.isArray(prefs.i18n.packs) && prefs.i18n.packs.length) {
        setI18nPacks(prefs.i18n.packs);
      }
      lastUiValues = Object.assign({}, values);
      applyAppearance(values);
      applyCustomFont(values.font_family || '');
      const sizeKey = { small: 'small', normal: 'normal', large: 'large' }[values.font_size] || 'normal';
      const scale = { small: '0.9', normal: '1', large: '1.12' }[sizeKey];
      document.documentElement.dataset.fontSize = sizeKey;
      document.documentElement.style.setProperty('--font-scale', scale);
      const shell = document.querySelector('.shell');
      if (shell) shell.style.zoom = '';
      // 语音开关决定按钮露不露；模式决定按钮提示与 pointer 交互方式
      const mic = document.getElementById('micBtn');
      if (mic) {
        mic.hidden = !values.voice_enabled;
        mic.title = values.voice_mode === 'toggle'
          ? '点一下开始收音，再点一下停止'
          : '按住说话';
      }
      // zh 之外的语言（en / ja / ko / zh-Hant 等）均由语言包引擎接管；等切换完成再返回
      await applyI18n(values.language || 'zh');
    }

    async function loadUi() {
      try {
        const data = await (await fetch('/api/ui')).json();
        await applyUi(data);
        mergeVoicePrefs(data.values || {});
      } catch (_) { /* 偏好读不到不影响使用 */ }
    }

    async function saveUi(patch) {
      const resp = await fetch('/api/ui', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.error) throw new Error(data.error || `保存失败（${resp.status}）`);
      await applyUi(data);
      mergeVoicePrefs(data.values || {});
      return data;
    }

    return {
      THEMES,
      chatPhoto,
      applyAppearance,
      applyUi,
      loadUi,
      saveUi,
    };
  };
})();
