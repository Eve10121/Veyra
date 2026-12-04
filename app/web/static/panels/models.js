// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.models = function (ctx) {
    const { panelEl, saveUi } = ctx;

    // —— 形象：当前形象摘要 + 桌面开关 + 桌宠大小 + 形象卡片网格 + 互动与气泡 ——
    async function renderModels() {
      panelEl.innerHTML =
        '<h2>形象</h2>' +
        '<div class="md-wrap">' +
          '<section class="md-hero" id="mdHero">' +
            '<div class="md-hero-top" id="mdHeroTop">' +
              '<div class="md-hero-thumb" id="mdHeroThumb"></div>' +
              '<div class="md-hero-info">' +
                '<div class="md-hero-title-row">' +
                  '<span class="md-hero-name" id="mdHeroName">读取中…</span>' +
                  '<span class="md-pill is-kind" id="mdHeroKind" hidden></span>' +
                  '<span class="md-pill is-active" id="mdHeroBadge" hidden>使用中</span>' +
                  '<span class="md-pill is-warn" id="mdHeroWarn" hidden></span>' +
                '</div>' +
                '<p class="md-hero-about" id="mdHeroAbout"></p>' +
                '<div class="md-hero-meta" id="mdHeroMeta"></div>' +
              '</div>' +
              '<div class="md-hero-actions">' +
                '<label class="md-pet-switch">' +
                  '<input type="checkbox" id="hbPet" />' +
                  '<span>在桌面上显示形象</span>' +
                '</label>' +
              '</div>' +
            '</div>' +
            '<div class="md-size-bar">' +
              '<div class="md-size-head">' +
                '<div class="md-size-title">' +
                  '<label class="md-size-label" for="mdSize">桌宠大小</label>' +
                  '<span class="md-size-tip">松手生效，桌宠原地重载</span>' +
                '</div>' +
                '<div class="md-size-right">' +
                  '<div class="md-presets" id="mdPresets">' +
                    '<button type="button" class="md-preset" data-size="320">小</button>' +
                    '<button type="button" class="md-preset" data-size="420">中</button>' +
                    '<button type="button" class="md-preset" data-size="560">大</button>' +
                  '</div>' +
                  '<b class="md-size-val" id="mdSizeVal">420px</b>' +
                '</div>' +
              '</div>' +
              '<div class="md-size-track-row">' +
                '<span class="md-size-bound" id="mdSizeMin">240px</span>' +
                '<input type="range" class="md-size-range" id="mdSize" min="240" max="720" step="20" value="420" />' +
                '<span class="md-size-bound" id="mdSizeMax">720px</span>' +
              '</div>' +
              '<span class="status md-status" id="mdStatus" role="status" aria-live="polite"></span>' +
            '</div>' +
          '</section>' +
          '<section class="md-gallery">' +
            '<div class="md-section-head">' +
              '<span class="md-section-title">可选形象 <span class="md-count" id="mdCount"></span></span>' +
              '<div class="md-section-right">' +
                '<span class="md-section-hint">点击卡片即可切换</span>' +
                '<button type="button" class="md-refresh" id="mdRefresh">刷新列表</button>' +
              '</div>' +
            '</div>' +
            '<div class="model-grid" id="mdGrid"><p class="muted">读取中…</p></div>' +
          '</section>' +
          '<section class="md-pet-card" id="mdPetCard">' +
            '<div class="md-pet-card-head">' +
              '<div class="md-pet-card-title">' +
                '<span class="md-section-title">互动与气泡</span>' +
                '<span class="md-size-tip">即时生效，气泡调整松手后原地重载</span>' +
              '</div>' +
              '<div class="md-pet-card-actions">' +
                '<span class="status md-pet-status" id="mdPetStatus" role="status" aria-live="polite"></span>' +
                '<button type="button" class="md-reset-bubble" id="mdResetBubble" hidden>恢复默认</button>' +
              '</div>' +
            '</div>' +
            '<div class="md-interact-row">' +
              '<label class="md-pet-field-label" for="hbInteract">被戳/摸头/甩出时</label>' +
              '<select id="hbInteract">' +
                '<option value="poke">只在被戳时回应</option>' +
                '<option value="all">戳 / 摸头 / 甩出 都回应</option>' +
                '<option value="silent">只做动作，不开口</option>' +
              '</select>' +
            '</div>' +
            '<div class="md-bubble-grid">' +
              '<div class="md-slider-box">' +
                '<div class="md-slider-head">' +
                  '<label class="md-slider-label" for="hbFont">气泡字号</label>' +
                  '<b class="md-size-val" id="hbFontVal">1.00×</b>' +
                '</div>' +
                '<div class="md-size-track-row">' +
                  '<span class="md-size-bound" id="hbFontMin">0.70×</span>' +
                  '<input type="range" class="md-size-range" id="hbFont" min="0.7" max="1.6" step="0.05" value="1" />' +
                  '<span class="md-size-bound" id="hbFontMax">1.60×</span>' +
                '</div>' +
              '</div>' +
              '<div class="md-slider-box">' +
                '<div class="md-slider-head">' +
                  '<label class="md-slider-label" for="hbWidth">气泡宽度</label>' +
                  '<b class="md-size-val" id="hbWidthVal">1.00×</b>' +
                '</div>' +
                '<div class="md-size-track-row">' +
                  '<span class="md-size-bound" id="hbWidthMin">0.70×</span>' +
                  '<input type="range" class="md-size-range" id="hbWidth" min="0.7" max="1.6" step="0.05" value="1" />' +
                  '<span class="md-size-bound" id="hbWidthMax">1.60×</span>' +
                '</div>' +
              '</div>' +
            '</div>' +
          '</section>' +
          '<details class="md-paths" id="mdPaths">' +
            '<summary>本地形象目录与格式说明</summary>' +
            '<div class="md-paths-body">' +
              '<div class="md-path-row">' +
                '<span class="md-path-label">Live2D 形象</span>' +
                '<code>assets\\live2d\\</code>' +
                '<span class="md-path-desc">放入含 model3.json 的子目录后点击上方「刷新列表」</span>' +
              '</div>' +
              '<div class="md-path-row">' +
                '<span class="md-path-label">分件形象</span>' +
                '<code>assets\\pet\\rig\\pet.data.json</code>' +
                '<span class="md-path-desc">内置分件骨骼配置文件</span>' +
              '</div>' +
            '</div>' +
          '</details>' +
        '</div>';

      const grid = document.getElementById('mdGrid');
      const heroTop = document.getElementById('mdHeroTop');
      const heroThumb = document.getElementById('mdHeroThumb');
      const heroName = document.getElementById('mdHeroName');
      const heroKind = document.getElementById('mdHeroKind');
      const heroBadge = document.getElementById('mdHeroBadge');
      const heroWarn = document.getElementById('mdHeroWarn');
      const heroAbout = document.getElementById('mdHeroAbout');
      const heroMeta = document.getElementById('mdHeroMeta');
      const petToggle = document.getElementById('hbPet');
      const refreshBtn = document.getElementById('mdRefresh');
      const sizeEl = document.getElementById('mdSize');
      const sizeVal = document.getElementById('mdSizeVal');
      const sizeMin = document.getElementById('mdSizeMin');
      const sizeMax = document.getElementById('mdSizeMax');
      const presetsEl = document.getElementById('mdPresets');
      const statusEl = document.getElementById('mdStatus');
      const countEl = document.getElementById('mdCount');
      const petCard = document.getElementById('mdPetCard');
      const petStatusEl = document.getElementById('mdPetStatus');
      const resetBubbleBtn = document.getElementById('mdResetBubble');
      const interactEl = document.getElementById('hbInteract');
      const fontEl = document.getElementById('hbFont');
      const fontVal = document.getElementById('hbFontVal');
      const fontMin = document.getElementById('hbFontMin');
      const fontMax = document.getElementById('hbFontMax');
      const widthEl = document.getElementById('hbWidth');
      const widthVal = document.getElementById('hbWidthVal');
      const widthMin = document.getElementById('hbWidthMin');
      const widthMax = document.getElementById('hbWidthMax');
      const pathsEl = document.getElementById('mdPaths');

      refreshBtn.onclick = async () => {
        refreshBtn.disabled = true;
        refreshBtn.textContent = '刷新中…';
        await renderModels();
      };

      let data;
      try {
        data = await (await fetch('/api/ui')).json();
      } catch (_) {
        heroTop.hidden = true;
        petCard.hidden = true;
        grid.innerHTML = '';
        const errMsg = document.createElement('p');
        errMsg.className = 'muted';
        errMsg.textContent = '读不到形象列表';
        grid.appendChild(errMsg);
        return;
      }

      const models = data.models || [];
      const values = data.values || {};
      const ranges = data.ranges || {};
      let currentId = values.pet_model || '';
      let switching = false;
      const previewStamp = Date.now();
      const previewUrl = (id) =>
        '/api/pet/preview?id=' + encodeURIComponent(id) + '&v=' + previewStamp;
      const modelKind = (id) =>
        id === '__rig__' ? '分件' : id === '__static__' ? '静态' : 'Live2D';
      const modelKindFull = (id) =>
        id === '__rig__' ? '分件形象' : id === '__static__' ? '静态图' : 'Live2D';
      const modelSubline = (m) => {
        const authors = (m.credits || []).map((c) => c.name).filter(Boolean);
        if (authors.length) return authors.join(' · ');
        const posesCount = m.poses && m.poses.length ? m.poses.length : 0;
        if (m.expressions > 0 && posesCount > 0) {
          return m.expressions + ' 套表情 · ' + posesCount + ' 种姿势';
        }
        if (m.expressions > 0) return m.expressions + ' 套表情';
        return modelKindFull(m.id);
      };
      const buildTip = (m) => {
        const authors = (m.credits || []).map((c) => c.name).filter(Boolean);
        const heavy = Number(m.megapixels || 0) > 30;
        const tip = [];
        if (m.about) tip.push(m.about);
        if (authors.length) {
          tip.push((m.credits || []).map((c) => (c.role ? c.role + '：' : '') + c.name).join('\n'));
        }
        if (m.license) tip.push('协议：' + m.license);
        if (m.expressions) tip.push('表情 ' + m.expressions + ' 个');
        if (m.poses && m.poses.length) tip.push('姿势：' + m.poses.join(' / '));
        if (m.megapixels) {
          tip.push('贴图合计 ' + m.megapixels + ' 百万像素' + (heavy ? '（软件渲染会掉帧，建议用 2048 贴图版）' : ''));
        }
        return tip.join('\n');
      };

      const renderHero = (m) => {
        if (!m) {
          heroTop.hidden = true;
          return;
        }
        heroTop.hidden = false;
        heroThumb.innerHTML = '';
        const img = document.createElement('img');
        img.alt = '';
        img.src = previewUrl(m.id);
        img.onerror = () => {
          heroThumb.innerHTML = '';
          const empty = document.createElement('span');
          empty.className = 'md-thumb-empty';
          empty.textContent = '无预览';
          heroThumb.appendChild(empty);
        };
        heroThumb.appendChild(img);

        heroName.textContent = m.name || m.id;
        heroKind.textContent = modelKindFull(m.id);
        heroKind.hidden = false;
        heroBadge.hidden = false;

        const heavy = Number(m.megapixels || 0) > 30;
        if (heavy) {
          heroWarn.textContent = '贴图 ' + Math.round(m.megapixels) + 'MP · 较卡';
          heroWarn.hidden = false;
        } else {
          heroWarn.textContent = '';
          heroWarn.hidden = true;
        }

        heroAbout.textContent = m.about || '当前桌宠正在使用的形象。';

        heroMeta.innerHTML = '';
        const addMeta = (text) => {
          const span = document.createElement('span');
          span.className = 'md-meta-item';
          span.textContent = text;
          heroMeta.appendChild(span);
        };
        if (m.expressions > 0) addMeta('表情 ' + m.expressions + ' 个');
        if (m.poses && m.poses.length) addMeta('姿势：' + m.poses.join(' / '));
        if (m.megapixels > 0) addMeta('贴图 ' + m.megapixels + ' MP');
        const creditsText = (m.credits || [])
          .filter((c) => c && c.name)
          .map((c) => (c.role ? c.role + '：' : '') + c.name)
          .join(' · ');
        if (creditsText) addMeta('作者：' + creditsText);
        if (m.license) addMeta('协议：' + m.license);
      };

      // —— 桌面显示总开关 ——
      const petSupported = data.pet_supported !== false;
      if (!petSupported) {
        petToggle.checked = false;
        petToggle.disabled = true;
        statusEl.className = 'status md-status';
        statusEl.textContent = '桌宠窗口目前仅支持 Windows，Linux / macOS 暂未上线';
      } else {
        petToggle.disabled = false;
        petToggle.checked = !!values.pet_enabled;
        petToggle.onchange = async () => {
          const wantPet = petToggle.checked;
          statusEl.className = 'status md-status';
          statusEl.textContent = wantPet ? '正在开启桌面形象…' : '正在关闭桌面形象…';
          try {
            const saved = await saveUi({ pet_enabled: wantPet });
            const shown = saved && saved.values && saved.values.pet_shown;
            if (wantPet && shown === false) {
              statusEl.className = 'status md-status bad';
              statusEl.textContent = '已保存，但桌宠没起来（看 data\\logs\\chat_web.log）';
            } else {
              statusEl.className = 'status md-status good';
              statusEl.textContent = wantPet ? '已开启桌面形象' : '已关闭桌面形象';
            }
          } catch (err) {
            petToggle.checked = !wantPet;
            statusEl.className = 'status md-status bad';
            statusEl.textContent = '没改成：' + err;
          }
        };
      }

      // —— 大小：和形象放一起。拖完松手就生效（不用点保存），桌宠会重开一下 ——
      if (ranges.pet_width) {
        sizeEl.min = ranges.pet_width.min;
        sizeEl.max = ranges.pet_width.max;
      }
      if (values.pet_width) sizeEl.value = values.pet_width;
      const minWidth = Number(sizeEl.min);
      const maxWidth = Number(sizeEl.max);
      sizeMin.textContent = Math.round(minWidth) + 'px';
      sizeMax.textContent = Math.round(maxWidth) + 'px';

      const syncSizeUi = () => {
        const val = Number(sizeEl.value);
        sizeVal.textContent = Math.round(val) + 'px';
        const pct = maxWidth > minWidth
          ? Math.max(0, Math.min(100, ((val - minWidth) / (maxWidth - minWidth)) * 100))
          : 0;
        sizeEl.style.setProperty('--md-pct', pct + '%');
        presetsEl.querySelectorAll('.md-preset').forEach((btn) => {
          const target = Number(btn.dataset.size);
          btn.classList.toggle('is-on', target === Math.round(val));
        });
      };

      const commitSize = async (nextVal) => {
        const clamped = Math.max(minWidth, Math.min(maxWidth, nextVal));
        sizeEl.value = clamped;
        syncSizeUi();
        statusEl.className = 'status md-status';
        statusEl.textContent = '正在按新尺寸重开桌宠…';
        try {
          const saved = await saveUi({ pet_width: Number(sizeEl.value) });
          const restarted = saved && saved.values && saved.values.pet_restarted;
          statusEl.className = 'status md-status good';
          statusEl.textContent = restarted ? '已按新尺寸重开（位置不变）' : '已记下：下次开桌宠生效';
        } catch (err) {
          statusEl.className = 'status md-status bad';
          statusEl.textContent = '没改成：' + err;
        }
      };

      presetsEl.querySelectorAll('.md-preset').forEach((btn) => {
        const target = Number(btn.dataset.size);
        if (target < minWidth || target > maxWidth) {
          btn.hidden = true;
          return;
        }
        btn.onclick = () => {
          if (Math.round(Number(sizeEl.value)) === target) return;
          commitSize(target);
        };
      });
      syncSizeUi();
      sizeEl.oninput = syncSizeUi;
      sizeEl.onchange = () => commitSize(Number(sizeEl.value));

      // —— 互动与气泡：即时保存 ——
      interactEl.value = values.pet_interact_mode || 'poke';
      if (ranges.pet_bubble_font) {
        fontEl.min = ranges.pet_bubble_font.min;
        fontEl.max = ranges.pet_bubble_font.max;
      }
      if (ranges.pet_bubble_width) {
        widthEl.min = ranges.pet_bubble_width.min;
        widthEl.max = ranges.pet_bubble_width.max;
      }
      if (values.pet_bubble_font) fontEl.value = values.pet_bubble_font;
      if (values.pet_bubble_width) widthEl.value = values.pet_bubble_width;
      fontMin.textContent = Number(fontEl.min).toFixed(2) + '×';
      fontMax.textContent = Number(fontEl.max).toFixed(2) + '×';
      widthMin.textContent = Number(widthEl.min).toFixed(2) + '×';
      widthMax.textContent = Number(widthEl.max).toFixed(2) + '×';

      const syncBubbleUi = () => {
        const setRangePct = (el) => {
          const mn = Number(el.min);
          const mx = Number(el.max);
          const v = Number(el.value);
          const pct = mx > mn ? Math.max(0, Math.min(100, ((v - mn) / (mx - mn)) * 100)) : 0;
          el.style.setProperty('--md-pct', pct + '%');
        };
        fontVal.textContent = Number(fontEl.value).toFixed(2) + '×';
        widthVal.textContent = Number(widthEl.value).toFixed(2) + '×';
        setRangePct(fontEl);
        setRangePct(widthEl);
        const dirtyDefault =
          Math.abs(Number(fontEl.value) - 1) > 0.001 ||
          Math.abs(Number(widthEl.value) - 1) > 0.001;
        resetBubbleBtn.hidden = !dirtyDefault;
      };

      const commitBubble = async (patch) => {
        petStatusEl.className = 'status md-pet-status';
        petStatusEl.textContent = '正在按新气泡设置重开桌宠…';
        try {
          const saved = await saveUi(patch);
          const restarted = saved && saved.values && saved.values.pet_restarted;
          petStatusEl.className = 'status md-pet-status good';
          petStatusEl.textContent = restarted ? '已更新气泡并重开桌宠（位置不变）' : '已记下：下次开桌宠生效';
        } catch (err) {
          petStatusEl.className = 'status md-pet-status bad';
          petStatusEl.textContent = '没改成：' + err;
        }
      };

      interactEl.onchange = async () => {
        petStatusEl.className = 'status md-pet-status';
        petStatusEl.textContent = '正在保存…';
        try {
          await saveUi({ pet_interact_mode: interactEl.value });
          petStatusEl.className = 'status md-pet-status good';
          petStatusEl.textContent = '已更新互动方式';
        } catch (err) {
          petStatusEl.className = 'status md-pet-status bad';
          petStatusEl.textContent = '没改成：' + err;
        }
      };

      syncBubbleUi();
      fontEl.oninput = syncBubbleUi;
      widthEl.oninput = syncBubbleUi;
      fontEl.onchange = () => commitBubble({ pet_bubble_font: Number(fontEl.value) });
      widthEl.onchange = () => commitBubble({ pet_bubble_width: Number(widthEl.value) });
      resetBubbleBtn.onclick = () => {
        fontEl.value = 1;
        widthEl.value = 1;
        syncBubbleUi();
        commitBubble({ pet_bubble_font: 1, pet_bubble_width: 1 });
      };

      const applyActiveCard = (targetId) => {
        grid.querySelectorAll('.model-card').forEach((c) => {
          const isOn = c.dataset.id === targetId;
          c.classList.toggle('active', isOn);
          c.setAttribute('aria-pressed', isOn ? 'true' : 'false');
          const activeBadge = c.querySelector('.md-badge-active');
          if (activeBadge) activeBadge.hidden = !isOn;
        });
        renderHero(models.find((x) => x.id === targetId) || models[0]);
      };

      grid.innerHTML = '';
      countEl.textContent = models.length ? models.length + ' 套' : '';
      models.forEach((m) => {
        const isCurrent = m.id === currentId;
        const heavy = Number(m.megapixels || 0) > 30;
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 'model-card' + (isCurrent ? ' active' : '');
        card.dataset.id = m.id;
        card.setAttribute('aria-pressed', isCurrent ? 'true' : 'false');
        const tip = buildTip(m);
        if (tip) card.title = tip;

        const stage = document.createElement('div');
        stage.className = 'md-stage';

        const kindBadge = document.createElement('span');
        kindBadge.className = 'md-badge-kind';
        kindBadge.textContent = modelKind(m.id);

        const activeBadge = document.createElement('span');
        activeBadge.className = 'md-badge-active';
        activeBadge.textContent = '✓ 使用中';
        activeBadge.hidden = !isCurrent;

        const thumb = document.createElement('img');
        thumb.alt = '';
        thumb.loading = 'lazy';
        thumb.src = previewUrl(m.id);
        thumb.onerror = () => {
          stage.classList.add('nopreview');
          thumb.remove();
        };

        stage.appendChild(kindBadge);
        stage.appendChild(activeBadge);
        stage.appendChild(thumb);

        const body = document.createElement('div');
        body.className = 'md-card-body';

        const nameEl = document.createElement('span');
        nameEl.className = 'mname';
        nameEl.textContent = m.name;

        const tagEl = document.createElement('span');
        tagEl.className = 'mtag';
        tagEl.textContent = heavy ? '⚠ 贴图 ' + Math.round(m.megapixels) + 'MP，较卡' : '';

        const byEl = document.createElement('span');
        byEl.className = 'mby';
        byEl.textContent = modelSubline(m);

        body.appendChild(nameEl);
        body.appendChild(tagEl);
        body.appendChild(byEl);

        card.appendChild(stage);
        card.appendChild(body);

        card.onclick = async () => {
          if (switching || m.id === currentId) return;
          const prevId = currentId;
          switching = true;
          applyActiveCard(m.id);
          grid.classList.add('is-busy');
          statusEl.className = 'status md-status';
          statusEl.textContent = '正在换上「' + m.name + '」…';
          try {
            const saved = await saveUi({ pet_model: m.id });
            currentId = m.id;
            const restarted = saved && saved.values && saved.values.pet_restarted;
            statusEl.className = 'status md-status good';
            statusEl.textContent = restarted
              ? '已换上「' + m.name + '」：桌宠正在重开（位置不变）'
              : '已换上「' + m.name + '」：下次开桌宠时生效';
          } catch (err) {
            applyActiveCard(prevId);
            statusEl.className = 'status md-status bad';
            statusEl.textContent = '没换成：' + err;
          } finally {
            switching = false;
            grid.classList.remove('is-busy');
          }
        };
        grid.appendChild(card);
      });

      if (!models.length) {
        heroTop.hidden = true;
        pathsEl.open = true;
        const emptyMsg = document.createElement('p');
        emptyMsg.className = 'muted';
        emptyMsg.textContent = 'assets\\live2d 里还没有模型';
        grid.appendChild(emptyMsg);
        return;
      }

      renderHero(models.find((x) => x.id === currentId) || models[0]);
    }

    return renderModels;
  };
})();
