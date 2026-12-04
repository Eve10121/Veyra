// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.appearance = function (ctx) {
    const { panelEl, THEMES, UIT, applyAppearance, saveUi } = ctx;

    // —— 自定义 HSV 取色浮窗（替代原生浏览器调色盘）——
    const CP_PRESETS = [
      '#4f6ef7', '#38bdf8', '#14b8a6', '#10b981',
      '#f59e0b', '#f43f5e', '#8b5cf6', '#475569',
    ];
    let cpState = null; // { pop, sv, svThumb, hue, hueThumb, dot, hex, presets, eyedrop, input, h, s, v }

    function hexToHsv(hex) {
      const norm = UIT.normalizeHex(hex) || '#4f6ef7';
      const r = parseInt(norm.slice(1, 3), 16) / 255;
      const g = parseInt(norm.slice(3, 5), 16) / 255;
      const b = parseInt(norm.slice(5, 7), 16) / 255;
      const max = Math.max(r, g, b);
      const min = Math.min(r, g, b);
      const d = max - min;
      let h = 0;
      if (d !== 0) {
        if (max === r) h = 60 * (((g - b) / d) % 6);
        else if (max === g) h = 60 * ((b - r) / d + 2);
        else h = 60 * ((r - g) / d + 4);
        if (h < 0) h += 360;
      }
      return { h, s: max === 0 ? 0 : d / max, v: max };
    }

    function hsvToHex(h, s, v) {
      const hue = ((h % 360) + 360) % 360;
      const c = v * s;
      const x = c * (1 - Math.abs(((hue / 60) % 2) - 1));
      const m = v - c;
      let r1 = 0, g1 = 0, b1 = 0;
      if (hue < 60) { r1 = c; g1 = x; }
      else if (hue < 120) { r1 = x; g1 = c; }
      else if (hue < 180) { g1 = c; b1 = x; }
      else if (hue < 240) { g1 = x; b1 = c; }
      else if (hue < 300) { r1 = x; b1 = c; }
      else { r1 = c; b1 = x; }
      const toHex = (n) => Math.max(0, Math.min(255, Math.round((n + m) * 255))).toString(16).padStart(2, '0');
      return '#' + toHex(r1) + toHex(g1) + toHex(b1);
    }

    function closeColorPicker() {
      if (!cpState) return;
      cpState.pop.hidden = true;
      cpState.input = null;
    }

    function positionColorPicker() {
      if (!cpState || !cpState.input || cpState.pop.hidden) return;
      const rect = cpState.input.getBoundingClientRect();
      if (!rect.width && !rect.height) {
        closeColorPicker();
        return;
      }
      const popRect = cpState.pop.getBoundingClientRect();
      const pad = 12;
      const gap = 8;
      let left = rect.left;
      if (left + popRect.width > window.innerWidth - pad) {
        left = rect.right - popRect.width;
      }
      left = Math.max(pad, Math.min(window.innerWidth - popRect.width - pad, left));
      let top = rect.bottom + gap;
      if (top + popRect.height > window.innerHeight - pad && rect.top - gap - popRect.height >= pad) {
        top = rect.top - gap - popRect.height;
      }
      top = Math.max(pad, Math.min(window.innerHeight - popRect.height - pad, top));
      cpState.pop.style.left = Math.round(left) + 'px';
      cpState.pop.style.top = Math.round(top) + 'px';
    }

    function syncColorPickerUi(skipHexInput) {
      if (!cpState) return;
      const pureHue = hsvToHex(cpState.h, 1, 1);
      const hex = hsvToHex(cpState.h, cpState.s, cpState.v);
      cpState.sv.style.backgroundColor = pureHue;
      cpState.svThumb.style.left = (cpState.s * 100) + '%';
      cpState.svThumb.style.top = ((1 - cpState.v) * 100) + '%';
      cpState.svThumb.style.backgroundColor = hex;
      cpState.hueThumb.style.left = ((cpState.h / 360) * 100) + '%';
      cpState.hueThumb.style.backgroundColor = pureHue;
      cpState.dot.style.backgroundColor = hex;
      if (!skipHexInput) cpState.hex.value = hex;
      cpState.presets.forEach((btn) => {
        btn.classList.toggle('on', btn.dataset.color === hex);
      });
    }

    function emitColorPicker(commit) {
      if (!cpState || !cpState.input) return;
      const hex = hsvToHex(cpState.h, cpState.s, cpState.v);
      cpState.input.value = hex;
      cpState.input.dispatchEvent(new Event('input', { bubbles: true }));
      if (commit) cpState.input.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function ensureColorPicker() {
      if (cpState) return cpState;
      const pop = document.createElement('div');
      pop.id = 'veyraColorPicker';
      pop.className = 'cp-pop';
      pop.setAttribute('role', 'dialog');
      pop.setAttribute('aria-label', '选择颜色');
      pop.hidden = true;
      pop.innerHTML =
        '<div class="cp-sv"><div class="cp-sv-thumb"></div></div>' +
        '<div class="cp-hue"><div class="cp-hue-thumb"></div></div>' +
        '<div class="cp-presets">' +
          CP_PRESETS.map((c) => '<button type="button" class="cp-sw" data-color="' + c + '" style="background:' + c + '" aria-label="预设颜色 ' + c + '"></button>').join('') +
        '</div>' +
        '<div class="cp-foot">' +
          '<span class="cp-dot"></span>' +
          '<input type="text" class="cp-hex" maxlength="7" spellcheck="false" autocomplete="off" aria-label="十六进制色号" />' +
          '<button type="button" class="cp-eyedrop" title="屏幕吸管取色" aria-label="屏幕吸管取色">' +
            '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
              '<path d="m2 22 1-1h3l9-9"/><path d="M3 21v-3l9-9"/><path d="m15 6 3.4-3.4a2.1 2.1 0 1 1 3 3L18 9l.4.4a2.1 2.1 0 1 1-3 3l-3.8-3.8a2.1 2.1 0 1 1 3-3l.4.4Z"/>' +
            '</svg>' +
          '</button>' +
        '</div>';
      document.body.appendChild(pop);

      cpState = {
        pop,
        sv: pop.querySelector('.cp-sv'),
        svThumb: pop.querySelector('.cp-sv-thumb'),
        hue: pop.querySelector('.cp-hue'),
        hueThumb: pop.querySelector('.cp-hue-thumb'),
        presets: Array.from(pop.querySelectorAll('.cp-sw')),
        dot: pop.querySelector('.cp-dot'),
        hex: pop.querySelector('.cp-hex'),
        eyedrop: pop.querySelector('.cp-eyedrop'),
        input: null,
        h: 225,
        s: 0.7,
        v: 0.96,
      };
      if (typeof window.EyeDropper !== 'function') {
        cpState.eyedrop.hidden = true;
      }

      function bindDrag(el, onUpdate) {
        let dragging = false;
        const updateFromEvent = (event) => {
          const rect = el.getBoundingClientRect();
          const rx = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
          const ry = Math.max(0, Math.min(1, (event.clientY - rect.top) / Math.max(1, rect.height)));
          onUpdate(rx, ry);
          syncColorPickerUi(false);
          emitColorPicker(false);
        };
        el.addEventListener('pointerdown', (event) => {
          if (event.button && event.button !== 0) return;
          event.preventDefault();
          dragging = true;
          if (el.setPointerCapture) {
            try { el.setPointerCapture(event.pointerId); } catch (_) { /* 忽略 */ }
          }
          updateFromEvent(event);
        });
        el.addEventListener('pointermove', (event) => {
          if (!dragging) return;
          updateFromEvent(event);
        });
        const finish = (event) => {
          if (!dragging) return;
          dragging = false;
          if (el.releasePointerCapture) {
            try { el.releasePointerCapture(event.pointerId); } catch (_) { /* 忽略 */ }
          }
          emitColorPicker(true);
        };
        el.addEventListener('pointerup', finish);
        el.addEventListener('pointercancel', finish);
      }

      bindDrag(cpState.sv, (rx, ry) => {
        cpState.s = rx;
        cpState.v = 1 - ry;
      });
      bindDrag(cpState.hue, (rx) => {
        cpState.h = Math.round(rx * 360 * 10) / 10;
      });

      cpState.presets.forEach((btn) => {
        btn.addEventListener('click', () => {
          const hsv = hexToHsv(btn.dataset.color);
          cpState.h = hsv.h;
          cpState.s = hsv.s;
          cpState.v = hsv.v;
          syncColorPickerUi(false);
          emitColorPicker(true);
        });
      });

      cpState.hex.addEventListener('input', () => {
        const normalized = UIT.normalizeHex(cpState.hex.value);
        if (!normalized) return;
        const hsv = hexToHsv(normalized);
        cpState.h = hsv.h;
        cpState.s = hsv.s;
        cpState.v = hsv.v;
        syncColorPickerUi(true);
        emitColorPicker(false);
      });
      cpState.hex.addEventListener('change', () => {
        const normalized = UIT.normalizeHex(cpState.hex.value);
        if (!normalized) {
          cpState.hex.value = hsvToHex(cpState.h, cpState.s, cpState.v);
          return;
        }
        const hsv = hexToHsv(normalized);
        cpState.h = hsv.h;
        cpState.s = hsv.s;
        cpState.v = hsv.v;
        syncColorPickerUi(false);
        emitColorPicker(true);
      });
      cpState.hex.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          cpState.hex.dispatchEvent(new Event('change'));
          closeColorPicker();
        } else if (event.key === 'Escape') {
          event.stopPropagation();
          closeColorPicker();
        }
      });

      cpState.eyedrop.addEventListener('click', async () => {
        if (typeof window.EyeDropper !== 'function' || !cpState.input) return;
        try {
          const res = await new window.EyeDropper().open();
          const normalized = UIT.normalizeHex(res && res.sRGBHex);
          if (!normalized) return;
          const hsv = hexToHsv(normalized);
          cpState.h = hsv.h;
          cpState.s = hsv.s;
          cpState.v = hsv.v;
          syncColorPickerUi(false);
          emitColorPicker(true);
        } catch (_) { /* 用户取消吸管 */ }
      });

      document.addEventListener('pointerdown', (event) => {
        if (!cpState || cpState.pop.hidden) return;
        if (cpState.pop.contains(event.target)) return;
        if (cpState.input && (event.target === cpState.input || event.target.closest('.accent-field') && event.target.closest('label') === cpState.input.closest('label') && event.target.tagName !== 'INPUT')) {
          return;
        }
        if (cpState.input && event.target === cpState.input) return;
        closeColorPicker();
      });
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && cpState && !cpState.pop.hidden) closeColorPicker();
      });
      window.addEventListener('resize', () => {
        if (!cpState || cpState.pop.hidden) return;
        if (!cpState.input || !cpState.input.isConnected) closeColorPicker();
        else positionColorPicker();
      });
      if (panelEl) {
        panelEl.addEventListener('scroll', () => {
          if (!cpState || cpState.pop.hidden) return;
          if (!cpState.input || !cpState.input.isConnected) {
            closeColorPicker();
            return;
          }
          const pRect = panelEl.getBoundingClientRect();
          const iRect = cpState.input.getBoundingClientRect();
          if (iRect.bottom < pRect.top || iRect.top > pRect.bottom) closeColorPicker();
          else positionColorPicker();
        }, { passive: true });
      }
      return cpState;
    }

    function openColorPicker(input) {
      if (!input || input.disabled) return;
      const cp = ensureColorPicker();
      if (!cp.pop.hidden && cp.input === input) {
        closeColorPicker();
        return;
      }
      const hsv = hexToHsv(input.value);
      cp.input = input;
      cp.h = hsv.h;
      cp.s = hsv.s;
      cp.v = hsv.v;
      cp.pop.hidden = false;
      syncColorPickerUi(false);
      positionColorPicker();
    }

    function enhanceColorInput(input) {
      if (!input) return;
      input.addEventListener('click', (event) => {
        event.preventDefault();
        openColorPicker(input);
      });
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openColorPicker(input);
        }
      });
    }

    // —— 外观：浅色/深色 + 配色卡片 ——
    async function renderAppearance() {
      closeColorPicker();
      panelEl.innerHTML =
        '<h2>外观</h2>' +
        // 迷你聊天窗预览：直接用主题变量渲染，改主题/主色/气泡样式都实时跟着变
        '<div class="pv-window" aria-hidden="true">' +
          '<div class="pv-rail"><i></i><i></i><i></i></div>' +
          '<div class="pv-panel">' +
            '<div class="pv-head"><b>Veyra</b><em>预览</em></div>' +
            '<div class="pv-log">' +
              '<div class="pv-row bot"><span class="pv-bubble">今天想聊点什么？</span></div>' +
              '<div class="pv-row user"><span class="pv-bubble">随便聊聊</span></div>' +
              '<div class="pv-row user"><span class="pv-bubble">今天忙完了，陪我坐会儿</span></div>' +
            '</div>' +
            '<div class="pv-composer"><i></i></div>' +
          '</div>' +
        '</div>' +
        '<div class="appearance-mode" id="appearanceMode">' +
          '<button type="button" data-mode="light">☀ 浅色</button>' +
          '<button type="button" data-mode="dark">☾ 深色</button>' +
          '<button type="button" data-mode="system">▣ 系统</button>' +
        '</div>' +
        '<div class="theme-section" id="themeSectionLight">' +
          '<h3 class="sub">浅色主题</h3><div class="theme-grid" id="themeLight"></div>' +
        '</div>' +
        '<div class="theme-section" id="themeSectionDark">' +
          '<h3 class="sub">深色主题</h3><div class="theme-grid" id="themeDark"></div>' +
        '</div>' +
        '<div class="form-card ap-custom-card">' +
          '<h3 class="hb-section-title">自定义外观</h3>' +
          '<label class="accent-field ap-row"><span class="k">自定义主色</span>' +
            '<span class="accent-row">' +
              '<input type="color" id="appearanceAccent" value="#3b6ef6" />' +
              '<input type="text" id="appearanceAccentHex" value="#3b6ef6" maxlength="7"' +
                ' spellcheck="false" autocomplete="off" inputmode="text"' +
                ' placeholder="#4f6ef7" aria-label="十六进制颜色码" />' +
            '</span>' +
          '</label>' +
          '<div class="bubble-field"><span class="k">聊天气泡</span>' +
            '<div class="bubble-controls">' +
              '<div class="bubble-styles" id="bubbleStyles">' +
                '<button type="button" data-style="accent">跟主题</button>' +
                '<button type="button" data-style="solid">单色</button>' +
                '<button type="button" data-style="gradient">渐变</button>' +
              '</div>' +
              '<span class="accent-row bubble-color-1">' +
                '<em class="tiny">颜色</em>' +
                '<input type="color" id="bubbleColor" value="#3b6ef6" />' +
                '<input type="text" id="bubbleColorHex" value="#3b6ef6" maxlength="7"' +
                  ' spellcheck="false" autocomplete="off" placeholder="#4f6ef7"' +
                  ' aria-label="气泡颜色" />' +
              '</span>' +
              '<div class="grad-editor">' +
                '<div class="grad-bar" id="gradBar"></div>' +
                '<div class="grad-track" id="gradTrack"></div>' +
                '<div class="grad-hint">拖动圆点改位置 · 双击换色 · 点空白处加一点 · 右键删点</div>' +
                '<div class="grad-angle">' +
                  '<span class="tiny">角度</span>' +
                  '<input type="range" id="gradAngle" min="0" max="360" step="5" value="135" />' +
                  '<output id="gradAngleOut">135°</output>' +
                '</div>' +
                '<div class="grad-popover" id="gradPop">' +
                  '<input type="color" id="gradPopColor" aria-label="颜色" />' +
                  '<input type="text" id="gradPopHex" maxlength="7" spellcheck="false"' +
                    ' autocomplete="off" aria-label="色号" />' +
                '</div>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<div class="bubble-field bg-field"><span class="k">聊天背景</span>' +
            '<div class="bubble-controls">' +
              '<div class="bubble-styles" id="bgStyles">' +
                '<button type="button" data-bg="">跟主题</button>' +
                '<button type="button" data-bg="solid">单色</button>' +
                '<button type="button" data-bg="gradient">渐变</button>' +
              '</div>' +
              '<span class="accent-row">' +
                '<em class="tiny">颜色</em>' +
                '<input type="color" id="bgColor" value="#f6f7f9" />' +
                '<input type="text" id="bgColorHex" value="#f6f7f9" maxlength="7"' +
                  ' spellcheck="false" autocomplete="off" placeholder="#f6f7f9"' +
                  ' aria-label="背景颜色" />' +
              '</span>' +
              '<div class="grad-editor">' +
                '<div class="grad-bar" id="bgBar"></div>' +
                '<div class="grad-track" id="bgTrack"></div>' +
                '<div class="grad-hint">拖动圆点改位置 · 双击换色 · 点空白处加一点 · 右键删点</div>' +
                '<div class="grad-angle">' +
                  '<span class="tiny">角度</span>' +
                  '<input type="range" id="bgAngle" min="0" max="360" step="5" value="135" />' +
                  '<output id="bgAngleOut">135°</output>' +
                '</div>' +
                '<div class="grad-popover" id="bgPop">' +
                  '<input type="color" id="bgPopColor" aria-label="背景颜色" />' +
                  '<input type="text" id="bgPopHex" maxlength="7" spellcheck="false"' +
                    ' autocomplete="off" aria-label="背景色号" />' +
                '</div>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<label class="ap-row"><span class="k">聊天纹理</span>' +
            '<span class="tex-swatches" id="texSwatches">' +
              '<button type="button" class="tex-swatch" data-tex="" title="不要纹理"><span class="tex-fill">无</span></button>' +
              '<button type="button" class="tex-swatch tex-dots" data-tex="dots" title="圆点"><span class="tex-fill"></span></button>' +
              '<button type="button" class="tex-swatch tex-grid" data-tex="grid" title="方格"><span class="tex-fill"></span></button>' +
              '<button type="button" class="tex-swatch tex-diagonal" data-tex="diagonal" title="斜线"><span class="tex-fill"></span></button>' +
              '<button type="button" class="tex-swatch tex-paper" data-tex="paper" title="纸张"><span class="tex-fill"></span></button>' +
            '</span>' +
          '</label>' +
          '<label class="ap-row" id="texOpacityRow"><span class="k">纹理透明度</span>' +
            '<span class="tex-slider" id="texSlider">' +
              '<input type="range" id="texOpacity" min="0" max="80" step="1" value="30" />' +
              '<output id="texOpacityOut">30%</output>' +
            '</span>' +
          '</label>' +
        '</div>' +
        '<span class="status" id="appearanceStatus"></span>';

      const state = {
        theme_mode: 'light',
        theme_light: 'studio',
        theme_dark: 'studio',
        theme_accent: '',
        bubble_style: 'accent',
        bubble_color: '',
        bubble_stops: '',
        chat_texture: '',
        chat_texture_opacity: 30,
        chat_bg_style: '',
        chat_bg_color: '',
        chat_bg_stops: '',
        bubble_angle: 135,
        chat_bg_angle: 135,
      };
      try {
        const d = await (await fetch('/api/ui')).json();
        Object.assign(state, d.values || {});
      } catch (_) { /* 读不到就用默认 */ }

      const modeBox = document.getElementById('appearanceMode');
      const lightBox = document.getElementById('themeLight');
      const darkBox = document.getElementById('themeDark');
      const sectionLight = document.getElementById('themeSectionLight');
      const sectionDark = document.getElementById('themeSectionDark');
      const accent = document.getElementById('appearanceAccent');
      const hex = document.getElementById('appearanceAccentHex');
      const bubbleStyles = document.getElementById('bubbleStyles');
      const bubbleColor = document.getElementById('bubbleColor');
      const bubbleHex = document.getElementById('bubbleColorHex');
      const gradBar = document.getElementById('gradBar');
      const gradTrack = document.getElementById('gradTrack');
      const gradEditor = panelEl.querySelector('.grad-editor');
      const gradPop = document.getElementById('gradPop');
      const gradPopColor = document.getElementById('gradPopColor');
      const gradPopHex = document.getElementById('gradPopHex');
      const bgBar = document.getElementById('bgBar');
      const bgTrack = document.getElementById('bgTrack');
      const bgPop = document.getElementById('bgPop');
      const bgPopColor = document.getElementById('bgPopColor');
      const bgPopHex = document.getElementById('bgPopHex');
      const bgStyles = document.getElementById('bgStyles');
      const bgField = panelEl.querySelector('.bg-field');
      const bgColor = document.getElementById('bgColor');
      const bgColorHex = document.getElementById('bgColorHex');
      const gradAngle = document.getElementById('gradAngle');
      const gradAngleOut = document.getElementById('gradAngleOut');
      const bgAngle = document.getElementById('bgAngle');
      const bgAngleOut = document.getElementById('bgAngleOut');
      const texSwatches = document.getElementById('texSwatches');
      const texSlider = document.getElementById('texSlider');
      const texOpacity = document.getElementById('texOpacity');
      const texOpacityOut = document.getElementById('texOpacityOut');
      const bubbleField = panelEl.querySelector('.bubble-field');
      const status = document.getElementById('appearanceStatus');

      function cardHtml(theme, mode, selected) {
        const p = theme[mode];
        return (
          `<button type="button" class="theme-card${selected ? ' on' : ''}" data-id="${theme.id}" data-mode="${mode}">` +
            `<span class="theme-preview" style="--p-bg:${p.bg};--p-panel:${p.panel};--p-accent:${p.accent};--p-text:${p.text}">` +
              '<i class="p-rail"></i><i class="p-top"></i>' +
              '<i class="p-line l1"></i><i class="p-line l2"></i><i class="p-pill"></i><i class="p-bubble"></i>' +
            '</span>' +
            `<span class="theme-name">${theme.name}</span>` +
            '<span class="theme-check">✓</span>' +
          '</button>'
        );
      }

      async function save(patch) {
        try {
          await saveUi(patch);
          status.textContent = '已保存';
        } catch (err) {
          status.textContent = String(err.message || err);
        }
      }

      function bindCards(box, mode) {
        box.querySelectorAll('.theme-card').forEach((btn) => {
          btn.onclick = () => {
            if (mode === 'light') state.theme_light = btn.dataset.id;
            else state.theme_dark = btn.dataset.id;
            state.theme_accent = '';
            applyAppearance(state);
            paint();
            save({ [mode === 'light' ? 'theme_light' : 'theme_dark']: btn.dataset.id, theme_accent: '' });
          };
        });
      }

      function paint() {
        // 只显示当前模式对应的预设（2026-11-28）：点了「深色」还摆着一排浅色预设太反直觉。
        // 「系统」跟着系统走、两边都可能用到，所以两个都留着。
        const picked = state.theme_mode || 'light';
        const showBoth = picked === 'system';
        sectionLight.hidden = !(showBoth || picked === 'light');
        sectionDark.hidden = !(showBoth || picked === 'dark');
        modeBox.querySelectorAll('button').forEach((btn) => {
          btn.classList.toggle('on', btn.dataset.mode === state.theme_mode);
        });
        lightBox.innerHTML = THEMES.map((t) =>
          cardHtml(t, 'light', state.theme_light === t.id)
        ).join('');
        darkBox.innerHTML = THEMES.map((t) =>
          cardHtml(t, 'dark', state.theme_dark === t.id)
        ).join('');
        // 没设自定义主色时，色板/输入框显示**当前主题的主色**（而不是写死的蓝），
        // 这样一眼能看出现在用的是什么颜色，也方便从它改起
        const shown = state.theme_accent
          || getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()
          || '#3b6ef6';
        accent.value = shown;
        hex.value = shown;
        // 聊天气泡：样式按钮 + 颜色控件（「跟主题」时颜色不生效，置灰）
        const bubbleStyle = state.bubble_style || 'accent';
        bubbleStyles.querySelectorAll('button').forEach((btn) => {
          btn.classList.toggle('on', btn.dataset.style === bubbleStyle);
        });
        const bubbleShown = state.bubble_color || shown;
        bubbleColor.value = bubbleShown;
        bubbleHex.value = bubbleShown;
        const locked = bubbleStyle === 'accent';
        bubbleColor.disabled = locked;
        bubbleHex.disabled = locked;
        if (bubbleField) {
          bubbleField.classList.toggle('muted', locked);
          bubbleField.classList.toggle('solid', bubbleStyle === 'solid');
          bubbleField.classList.toggle('gradient', bubbleStyle === 'gradient');
        }
        renderGradient(stopsOf(EDITORS.bubble), EDITORS.bubble);
        renderGradient(stopsOf(EDITORS.bg), EDITORS.bg);
        // 角度滑块
        const bubbleAngle = Number(state.bubble_angle);
        gradAngle.value = String(Number.isFinite(bubbleAngle) ? bubbleAngle : 135);
        gradAngleOut.textContent = Math.round(Number(gradAngle.value)) + '°';
        const bgAngleVal = Number(state.chat_bg_angle);
        bgAngle.value = String(Number.isFinite(bgAngleVal) ? bgAngleVal : 135);
        bgAngleOut.textContent = Math.round(Number(bgAngle.value)) + '°';
        // 聊天背景：三段按钮 + 颜色（跟主题时置灰）
        bgStyles.querySelectorAll('button').forEach((btn) => {
          btn.classList.toggle('on', (btn.dataset.bg || '') === (state.chat_bg_style || ''));
        });
        const bgShown = state.chat_bg_color || shown;
        bgColor.value = bgShown;
        bgColorHex.value = bgShown;
        const bgLocked = !state.chat_bg_style;
        bgColor.disabled = bgLocked;
        bgColorHex.disabled = bgLocked;
        if (bgField) {
          bgField.classList.toggle('muted', bgLocked);
          bgField.classList.toggle('solid', state.chat_bg_style === 'solid');
          bgField.classList.toggle('gradient', state.chat_bg_style === 'gradient');
        }
        // 聊天纹理：选中态 + 透明度滑块（没选纹理就置灰）
        texSwatches.querySelectorAll('.tex-swatch').forEach((btn) => {
          btn.classList.toggle('on', (btn.dataset.tex || '') === (state.chat_texture || ''));
        });
        const texAlpha = Number(state.chat_texture_opacity);
        const shownAlpha = Number.isFinite(texAlpha) ? texAlpha : 24;
        texOpacity.value = String(shownAlpha);
        texOpacityOut.textContent = Math.round(shownAlpha) + '%';
        const texOff = !state.chat_texture;
        texSlider.classList.toggle('muted', texOff);
        texOpacity.disabled = texOff;
        const texOpacityRow = document.getElementById('texOpacityRow');
        if (texOpacityRow) texOpacityRow.hidden = texOff;
        bindCards(lightBox, 'light');
        bindCards(darkBox, 'dark');
      }

      modeBox.querySelectorAll('button').forEach((btn) => {
        btn.onclick = () => {
          state.theme_mode = btn.dataset.mode;
          applyAppearance(state);
          paint();
          save({ theme_mode: state.theme_mode });
        };
      });
      // 自定义主色：色板 + 十六进制输入框，两边同步（2026-11-28）
      function applyAccent(value, { persist = false } = {}) {
        const normalized = UIT.normalizeHex(value);
        if (!normalized) {
          status.textContent = '色号要像 #4f6ef7 这样（#RGB 或 #RRGGBB）';
          hex.value = state.theme_accent || '#3b6ef6';
          return null;
        }
        state.theme_accent = normalized;
        applyAppearance(state);
        paint();
        if (persist) save({ theme_accent: normalized });
        status.textContent = '已保存';
        return normalized;
      }
      // 拖色板时只实时预览，不重绘主题卡片（每次 paint 都会重建 14 张卡）
      accent.oninput = () => {
        hex.value = accent.value;
        state.theme_accent = accent.value;
        applyAppearance(state);
      };
      accent.onchange = () => applyAccent(accent.value, { persist: true });
      hex.addEventListener('input', () => {
        const normalized = UIT.normalizeHex(hex.value);
        if (normalized) accent.value = normalized;   // 边敲边更新色板
      });
      hex.addEventListener('change', () => applyAccent(hex.value, { persist: true }));
      hex.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          hex.blur();                                 // 触发 change
        }
      });

      // —— 聊天气泡（2026-11-28）：跟主题 / 单色 / 渐变 + 自定义颜色 ——
      function setBubbleStyle(style) {
        closeStopPopover(EDITORS.bubble);
        state.bubble_style = style;
        applyAppearance(state);
        paint();
        save({ bubble_style: style });
      }
      bubbleStyles.querySelectorAll('button').forEach((btn) => {
        btn.onclick = () => setBubbleStyle(btn.dataset.style);
      });

      function applyBubbleColor(value) {
        const normalized = UIT.normalizeHex(value);
        if (!normalized) {
          status.textContent = '气泡颜色也要写成 #4f6ef7 这样';
          paint();
          return null;
        }
        state.bubble_color = normalized;
        // 跟主题时选了颜色 = 想要单色，顺手切过去，免得"选了没反应"
        if ((state.bubble_style || 'accent') === 'accent') state.bubble_style = 'solid';
        applyAppearance(state);
        paint();
        save({ bubble_color: normalized, bubble_style: state.bubble_style });
        status.textContent = '已保存';
        return normalized;
      }
      bubbleColor.oninput = () => {
        bubbleHex.value = bubbleColor.value;
        if ((state.bubble_style || 'accent') === 'accent') return;
        state.bubble_color = bubbleColor.value;
        applyAppearance(state);
      };
      bubbleColor.onchange = () => applyBubbleColor(bubbleColor.value);
      bubbleHex.addEventListener('input', () => {
        const normalized = UIT.normalizeHex(bubbleHex.value);
        if (normalized) bubbleColor.value = normalized;
      });
      bubbleHex.addEventListener('change', () => applyBubbleColor(bubbleHex.value));
      bubbleHex.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          bubbleHex.blur();
        }
      });

      // —— 渐变编辑器（2026-11-28）：渐变条 + 圆点，拖动改位置、双击换色、点空白加点、右键删点 ——
      // 气泡和聊天背景共用这一套，所以都带一个 ed（编辑器上下文）参数。
      let activeEditor = null;
      const EDITORS = {
        bubble: {
          key: 'bubble_stops',
          angleKey: 'bubble_angle',
          seed: () => state.bubble_color,
          tail: (hex) => UIT.mixHex(hex, '#000000', 0.72) || hex,
          bar: gradBar, track: gradTrack, pop: gradPop,
          color: gradPopColor, hex: gradPopHex,
          savePatch: (stops) => save({ bubble_stops: stops }),
        },
        bg: {
          key: 'chat_bg_stops',
          angleKey: 'chat_bg_angle',
          seed: () => state.chat_bg_color,
          tail: (hex) => UIT.mixHex(hex, '#ffffff', 0.28) || hex,
          bar: bgBar, track: bgTrack, pop: bgPop,
          color: bgPopColor, hex: bgPopHex,
          savePatch: (stops) => save({ chat_bg_stops: stops }),
        },
      };

      function stopsOf(ed) {
        const parsed = UIT.parseStops(state[ed.key]);
        if (parsed.length >= 2) return parsed;
        const seed = UIT.normalizeHex(ed.seed())
          || UIT.normalizeHex(getComputedStyle(document.documentElement).getPropertyValue('--accent'))
          || '#3b6ef6';
        return [
          { c: seed, p: 0 },
          { c: ed.tail(seed), p: 100 },
        ];
      }

      function renderGradient(stops, ed) {
        const list = (stops && stops.length >= 2) ? stops : stopsOf(ed);
        const angle = state[ed.angleKey];
        ed.bar.style.background = UIT.gradientCss(list, angle) || 'transparent';
        ed.track.innerHTML = list.map((stop, index) =>
          `<button type="button" class="grad-stop" data-i="${index}"` +
            ` style="left:${stop.p}%;--c:${stop.c}" title="${stop.c}"></button>`
        ).join('');
        ed.track.querySelectorAll('.grad-stop').forEach((el) => {
          const index = Number(el.dataset.i);
          el.addEventListener('pointerdown', (event) => startDrag(event, index, ed));
          el.addEventListener('dblclick', (event) => {
            event.preventDefault();
            openStopPopover(index, ed);
          });
          el.addEventListener('contextmenu', (event) => {
            event.preventDefault();
            removeStop(index, ed);
          });
        });
      }

      function commitStops(stops, ed) {
        const sorted = stops.slice().sort((a, b) => a.p - b.p);
        state[ed.key] = UIT.formatStops(sorted);
        renderGradient(sorted, ed);
        applyAppearance(state);
      }

      function startDrag(event, index, ed) {
        // 2026-11-28：这里**不能** preventDefault()。
        // 在 Chrome/WebView2 里对 pointerdown 调 preventDefault() 会连兼容鼠标事件一起吞掉，
        // 圆点的 click / dblclick 就永远不触发 —— 表现就是"双击换色没反应"。
        const stops = stopsOf(ed);
        if (!stops[index]) return;
        let moved = false;
        const move = (e) => {
          const rect = ed.track.getBoundingClientRect();
          const pct = Math.max(0, Math.min(100,
            Math.round(((e.clientX - rect.left) / Math.max(1, rect.width)) * 100)));
          if (pct === stops[index].p) return;
          moved = true;
          stops[index].p = pct;
          const sorted = stops.slice().sort((a, b) => a.p - b.p);
          state[ed.key] = UIT.formatStops(sorted);
          ed.bar.style.background = UIT.gradientCss(sorted, state[ed.angleKey]) || 'transparent';
          const handle = ed.track.querySelector('.grad-stop[data-i="' + index + '"]');
          if (handle) handle.style.left = pct + '%';
          applyAppearance(state);
        };
        const end = () => {
          window.removeEventListener('pointermove', move);
          window.removeEventListener('pointerup', end);
          if (!moved) return;
          ed.savePatch(state[ed.key]);
          status.textContent = '已保存';
          renderGradient(UIT.parseStops(state[ed.key]), ed);
        };
        window.addEventListener('pointermove', move);
        window.addEventListener('pointerup', end);
      }

      function openStopPopover(index, ed) {
        const stops = stopsOf(ed);
        if (!stops[index]) return;
        ed.popIndex = index;
        ed.color.value = stops[index].c;
        ed.hex.value = stops[index].c;
        const wrapper = ed.bar.parentElement;
        const width = wrapper ? wrapper.clientWidth : 320;
        const left = Math.max(0, Math.min(width - 150, (stops[index].p / 100) * width - 60));
        ed.pop.style.left = Math.round(left) + 'px';
        ed.pop.style.top = '46px';
        ed.pop.classList.add('on');
        activeEditor = ed;
        ed.hex.focus();
        ed.hex.select();
      }

      function closeStopPopover(ed) {
        const target = ed || activeEditor;
        if (target) {
          target.pop.classList.remove('on');
          target.popIndex = -1;
        }
        closeColorPicker();
        activeEditor = null;
      }

      function setStopColor(value, ed) {
        const stops = stopsOf(ed);
        if (ed.popIndex < 0 || !stops[ed.popIndex]) return;
        stops[ed.popIndex].c = value;
        state[ed.key] = UIT.formatStops(stops);
        renderGradient(stops, ed);
        applyAppearance(state);
      }

      function removeStop(index, ed) {
        const stops = stopsOf(ed);
        if (stops.length <= 2) {
          status.textContent = '至少要留两个点';
          return;
        }
        stops.splice(index, 1);
        commitStops(stops, ed);
        ed.savePatch(state[ed.key]);
        status.textContent = '已保存';
      }

      function wireGradientEditor(ed) {
        ed.popIndex = -1;
        ed.color.oninput = () => {
          ed.hex.value = ed.color.value;
          setStopColor(ed.color.value, ed);
        };
        ed.color.onchange = () => {
          ed.savePatch(state[ed.key]);
          status.textContent = '已保存';
        };
        ed.hex.addEventListener('input', () => {
          const normalized = UIT.normalizeHex(ed.hex.value);
          if (!normalized) return;
          ed.color.value = normalized;
          setStopColor(normalized, ed);
        });
        ed.hex.addEventListener('change', () => {
          if (!UIT.normalizeHex(ed.hex.value)) {
            status.textContent = '色号要像 #4f6ef7 这样';
            return;
          }
          ed.savePatch(state[ed.key]);
          status.textContent = '已保存';
        });
        ed.hex.addEventListener('keydown', (event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            ed.hex.blur();
            closeStopPopover(ed);
          } else if (event.key === 'Escape') {
            closeStopPopover(ed);
          }
        });
        ed.track.addEventListener('click', (event) => {
          if (event.target.closest('.grad-stop')) return;
          const stops = stopsOf(ed);
          if (stops.length >= 6) {
            status.textContent = '最多六个点';
            return;
          }
          const rect = ed.track.getBoundingClientRect();
          const pct = Math.max(0, Math.min(100,
            Math.round(((event.clientX - rect.left) / Math.max(1, rect.width)) * 100)));
          stops.push({ c: UIT.stopColorAt(stops, pct) || stops[0].c, p: pct });
          commitStops(stops, ed);
          ed.savePatch(state[ed.key]);
          status.textContent = '已保存';
        });
      }

      wireGradientEditor(EDITORS.bubble);
      wireGradientEditor(EDITORS.bg);

      // —— 渐变角度（2026-11-28）：0~360，拖动实时预览，松手保存 ——
      function wireAngle(input, output, angleKey, styleKey) {
        input.oninput = () => {
          state[angleKey] = Number(input.value);
          output.textContent = input.value + '°';
          applyAppearance(state);
          renderGradient(stopsOf(EDITORS[styleKey]), EDITORS[styleKey]);
        };
        input.onchange = () => {
          save({ [angleKey]: Number(input.value) });
          status.textContent = '已保存';
        };
      }
      wireAngle(gradAngle, gradAngleOut, 'bubble_angle', 'bubble');
      wireAngle(bgAngle, bgAngleOut, 'chat_bg_angle', 'bg');

      // —— 聊天背景（2026-11-28）：跟主题 / 单色 / 渐变 ——
      bgStyles.querySelectorAll('button').forEach((btn) => {
        btn.onclick = () => {
          closeStopPopover(EDITORS.bg);
          state.chat_bg_style = btn.dataset.bg || '';
          applyAppearance(state);
          paint();
          save({ chat_bg_style: state.chat_bg_style });
        };
      });

      function applyBgColor(value, { persist = false } = {}) {
        const normalized = UIT.normalizeHex(value);
        if (!normalized) {
          status.textContent = '背景色也要写成 #f6f7f9 这样';
          paint();
          return null;
        }
        state.chat_bg_color = normalized;
        if (!state.chat_bg_style) state.chat_bg_style = 'solid';
        applyAppearance(state);
        paint();
        if (persist) save({ chat_bg_color: normalized, chat_bg_style: state.chat_bg_style });
        status.textContent = '已保存';
        return normalized;
      }
      bgColor.oninput = () => {
        bgColorHex.value = bgColor.value;
        if (!state.chat_bg_style) return;
        state.chat_bg_color = bgColor.value;
        applyAppearance(state);
      };
      bgColor.onchange = () => applyBgColor(bgColor.value, { persist: true });
      bgColorHex.addEventListener('input', () => {
        const normalized = UIT.normalizeHex(bgColorHex.value);
        if (normalized) bgColor.value = normalized;
      });
      bgColorHex.addEventListener('change', () => applyBgColor(bgColorHex.value, { persist: true }));
      bgColorHex.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          bgColorHex.blur();
        }
      });

      [accent, bubbleColor, bgColor, gradPopColor, bgPopColor].forEach(enhanceColorInput);

      document.addEventListener('mousedown', (event) => {
        if (!activeEditor) return;
        if (activeEditor.pop.contains(event.target) || event.target.closest('.grad-stop') || event.target.closest('.cp-pop')) return;
        closeStopPopover(activeEditor);
      });
      // —— 聊天纹理 + 透明度（2026-11-28）——
      texSwatches.querySelectorAll('.tex-swatch').forEach((btn) => {
        btn.onclick = () => {
          state.chat_texture = btn.dataset.tex || '';
          applyAppearance(state);
          paint();
          save({ chat_texture: state.chat_texture });
        };
      });
      texOpacity.oninput = () => {
        state.chat_texture_opacity = Number(texOpacity.value);
        texOpacityOut.textContent = texOpacity.value + '%';
        applyAppearance(state);
      };
      texOpacity.onchange = () => {
        save({ chat_texture_opacity: Number(texOpacity.value) });
        status.textContent = '已保存';
      };

      applyAppearance(state);
      paint();
    }

    function fmtBytes(value) {
      return UIT.fmtBytes(value);
    }

    // 备份列表里的时间：今天/昨天只给时分，今年给月日，跨年才带年份
    function fmtWhen(ts) {
      return UIT.fmtWhen(ts);
    }

    return renderAppearance;
  };
})();
