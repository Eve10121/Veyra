// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.start = function (ctx) {
    const { panelEl, PROVIDER_META, PROVIDER_KEY_URLS, escapeHtml, refreshMeta, setPanel } = ctx;

    // —— 开始：第一次接模型 ——
    async function renderStart() {
      panelEl.innerHTML =
        '<div class="start-head">' +
          '<h2>开始</h2>' +
          '<button type="button" class="link-btn" id="stGuide">使用向导</button>' +
        '</div>' +
        '<div class="start-guide form-card" id="stGuideBox" hidden>' +
          '<b>三步连接</b>' +
          '<ol><li>选一家服务商。</li>' +
          '<li>填它的 API Key；模型可以留默认，也可以改。</li>' +
          '<li>点「保存并开始」。</li></ol>' +
        '</div>' +
        '<div class="form-card">' +
          '<h3 class="sub">连接模型</h3>' +
          '<div class="start-connected">已连接的模型：<span id="stConnected">读取中…</span></div>' +
          '<div class="start-provider-label">可选择的模型：</div>' +
          '<div class="provider-chips" id="stChips"></div>' +
        '</div>' +
        '<div class="form-card">' +
          '<div class="form-grid">' +
            '<div class="start-field">' +
              '<div class="st-field-head">' +
                '<label class="st-field-label" for="stModel">模型</label>' +
                '<span class="st-model-meta">' +
                  '<span class="st-model-badge" id="stModelBadge"></span>' +
                  '<button type="button" class="st-model-refresh" id="stModelRefresh" title="从服务商重新拉取该 Key 可调用的模型">刷新</button>' +
                '</span>' +
              '</div>' +
              '<div class="st-combo" id="stModelCombo">' +
                '<input type="text" id="stModel" placeholder="deepseek-flash" autocomplete="off" spellcheck="false" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="stModelMenu" />' +
                '<button type="button" class="st-combo-toggle" id="stModelToggle" tabindex="-1" aria-label="展开全部可用模型">▾</button>' +
                '<div class="st-combo-menu" id="stModelMenu" role="listbox" hidden></div>' +
              '</div>' +
            '</div>' +
            '<label class="start-field"><span id="stKeyLabel">DeepSeek 的 API Key</span>' +
            '<input type="password" id="stKey" placeholder="sk-..." autocomplete="off" /></label>' +
            '<div class="start-field">' +
              '<label class="st-field-label" for="stVision">识图模型</label>' +
              '<div class="st-combo" id="stVisionCombo">' +
                '<input type="text" id="stVision" placeholder="跟聊天模型一样" autocomplete="off" spellcheck="false" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="stVisionMenu" />' +
                '<button type="button" class="st-combo-toggle" id="stVisionToggle" tabindex="-1" aria-label="展开全部可用模型">▾</button>' +
                '<div class="st-combo-menu" id="stVisionMenu" role="listbox" hidden></div>' +
              '</div>' +
            '</div>' +
            '<label class="start-toggle start-think check-inline" title="跑脚本、多步操作这类复杂任务建议打开">' +
              '<input type="checkbox" id="stThinkQuick" />' +
              '<span class="start-toggle-track"></span>' +
              '<span>思考模式</span>' +
            '</label>' +
            '<label class="start-field"><span>网络代理</span>' +
              '<select id="stProxyMode">' +
                '<option value="system">跟随系统代理</option>' +
                '<option value="direct">直连</option>' +
                '<option value="custom">自定义代理</option>' +
              '</select>' +
            '</label>' +
            '<label class="start-field" id="stProxyUrlWrap" hidden><span>代理地址</span>' +
              '<input type="text" id="stProxyUrl" placeholder="http://127.0.0.1:7897" autocomplete="off" spellcheck="false" />' +
            '</label>' +
          '</div>' +
          '<div class="form-actions">' +
            '<button type="button" class="primary start-submit" id="stSave" data-feedback="save">保存并开始</button>' +
            '<button type="button" class="start-test" id="stTest">测试连接</button>' +
            '<span class="status" id="stStatus"></span>' +
          '</div>' +
          '<div class="start-links">' +
            '<a href="#" id="stKeyLink" target="_blank" rel="noopener">前往 DeepSeek 申请 Key</a>' +
            '<button type="button" class="link-btn" id="stManualBtn">没找到？手动设置其他模型</button>' +
          '</div>' +
        '</div>' +
        '<div class="start-manual form-card" id="stManual" hidden>' +
          '<div class="start-url-head">' +
            '<span>API 请求地址</span>' +
            '<label class="start-toggle" title="已经填到 /chat/completions 时打开">' +
              '<input type="checkbox" id="stFullUrl" />' +
              '<span class="start-toggle-track"></span>' +
              '<span>完整 URL</span>' +
            '</label>' +
          '</div>' +
          '<input type="text" id="stBase" class="start-url-input" placeholder="https://your-api-endpoint.com/v1" autocomplete="off" spellcheck="false" />' +
          '<details><summary class="muted">高级参数</summary>' +
            '<div class="form-grid">' +
              '<label>temperature<input type="number" id="stTemp" step="0.1" min="0" max="2" /></label>' +
              '<label>max_tokens<input type="number" id="stMax" step="128" min="1" max="32768" /></label>' +
              '<label class="span-2">思考模式<select id="stThink"><option value="disabled">关闭</option><option value="enabled">开启</option><option value="auto">默认</option></select></label>' +
            '</div>' +
          '</details>' +
        '</div>' +
        '<div class="form-card" id="stDecisionCard">' +
          '<div class="start-url-head">' +
            '<h3 class="sub" style="margin:0">决策小模型（Jev）</h3>' +
            '<label class="start-toggle" title="开启后由 Jev 判断本轮是否思考、搜索或调用工具；失败自动回退关键词规则">' +
              '<input type="checkbox" id="stDecisionEnabled" />' +
              '<span class="start-toggle-track"></span>' +
              '<span>启用</span>' +
            '</label>' +
          '</div>' +
          '<p class="muted" style="margin:6px 0 12px;font-size:12px">通过 OpenRouter 或自定义中转站调用 Jev（System One 接口），替代关键词表做每轮路由决策；超时或异常自动回退旧规则。</p>' +
          '<div class="form-grid" id="stDecisionFields" hidden>' +
            '<label class="start-field span-2"><span>决策接口地址</span>' +
              '<input type="text" id="stDecisionBase" placeholder="https://openrouter.ai/api/v1" autocomplete="off" spellcheck="false" />' +
            '</label>' +
            '<label class="start-field"><span>决策模型</span>' +
              '<input type="text" id="stDecisionModel" placeholder="typesafe/jev-1.14" autocomplete="off" spellcheck="false" />' +
            '</label>' +
            '<label class="start-field"><span>决策 API Key</span>' +
              '<input type="password" id="stDecisionKey" placeholder="留空则保持当前 Key 或复用同地址主 Key" autocomplete="off" />' +
            '</label>' +
            '<label class="start-field"><span>置信度阈值（0.1–0.95）</span>' +
              '<input type="number" id="stDecisionThreshold" step="0.05" min="0.1" max="0.95" />' +
            '</label>' +
            '<label class="start-field"><span>超时秒数（0.5–30）</span>' +
              '<input type="number" id="stDecisionTimeout" step="0.5" min="0.5" max="30" />' +
            '</label>' +
          '</div>' +
          '<div class="form-actions">' +
            '<button type="button" id="stDecisionSave" data-feedback="save">保存决策设置</button>' +
            '<button type="button" class="start-test" id="stDecisionTest">测试决策</button>' +
            '<span class="status" id="stDecisionStatus"></span>' +
          '</div>' +
        '</div>' +
        '<p class="start-hint muted" id="stHint"></p>';

      let cfg = {};
      try {
        cfg = await (await fetch('/api/config')).json();
      } catch (err) {
        document.getElementById('stHint').textContent = '读不到配置：' + err;
      }
      const rawProviders = Array.isArray(cfg.providers) ? cfg.providers : [];
      // 「自定义」也放进 chips：中转站/自建网关都走它，URL 由用户自己填
      const providers = (rawProviders.length ? rawProviders : [
        { id: 'deepseek', name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', models: ['deepseek-flash', 'deepseek-v4-pro'] },
      ]).filter((item) => item && item.id);
      const chips = document.getElementById('stChips');
      const modelInput = document.getElementById('stModel');
      const visionInput = document.getElementById('stVision');
      const modelBadge = document.getElementById('stModelBadge');
      const refreshModelsBtn = document.getElementById('stModelRefresh');
      const baseInput = document.getElementById('stBase');
      const keyInput = document.getElementById('stKey');
      const keyLabel = document.getElementById('stKeyLabel');
      const keyLink = document.getElementById('stKeyLink');
      const proxyModeEl = document.getElementById('stProxyMode');
      const proxyUrlEl = document.getElementById('stProxyUrl');
      const proxyUrlWrap = document.getElementById('stProxyUrlWrap');
      const manual = document.getElementById('stManual');
      const statusEl = document.getElementById('stStatus');
      const guideBox = document.getElementById('stGuideBox');
      let selected = '';

      const systemOpt = proxyModeEl.querySelector('option[value="system"]');
      if (systemOpt) {
        systemOpt.textContent = cfg.detected_system_proxy
          ? `跟随系统代理（${cfg.detected_system_proxy}）`
          : '跟随系统代理（未检测到，将直连）';
      }
      proxyModeEl.value = cfg.proxy_mode || 'system';
      proxyUrlEl.value = cfg.proxy_url || '';
      const syncProxyUi = () => {
        proxyUrlWrap.hidden = proxyModeEl.value !== 'custom';
      };
      const currentProxy = () => ({
        proxy_mode: proxyModeEl.value || 'system',
        proxy_url: proxyUrlEl.value.trim(),
      });
      syncProxyUi();
      // 「完整 URL」开关只改占位符：后端两种写法都认（见 agent_core/config.completions_url）
      const fullUrl = document.getElementById('stFullUrl');
      const syncUrlUi = () => {
        const on = fullUrl.checked;
        baseInput.placeholder = on
          ? 'https://your-api-endpoint.com/v1/chat/completions'
          : 'https://your-api-endpoint.com/v1';
      };
      fullUrl.onchange = syncUrlUi;
      syncUrlUi();
      const status = (text, kind) => {
        statusEl.className = 'status' + (kind ? ' ' + kind : '');
        statusEl.textContent = text;
      };
      const metaOf = (provider) => PROVIDER_META[provider.id] || {
        mark: String(provider.name || '?').slice(0, 1),
        tone: '#64748b',
        short: provider.name || provider.id,
      };
      const normUrl = (value) => String(value || '').trim().replace(/\/+$/, '').replace(/\/v1$/, '');
      // 档案的键 = 地址去掉尾部斜杠（和 config_overlay.profile_key 保持一致）
      const keyOf = (value) => String(value || '').trim().replace(/\/+$/, '');
      const profileOf = (base) => {
        const table = (cfg && cfg.profiles) || {};
        return table[keyOf(base)] || null;
      };

      // 自定义模式下的输入：切到别家再切回来要还原成自己填的，而不是上一家的
      let customDraft = null;
      const CUSTOM_KEY = 'ma_custom_config';
      const loadCustomDraft = () => {
        try {
          const raw = JSON.parse(window.localStorage.getItem(CUSTOM_KEY) || 'null');
          return raw && raw.base ? { base: String(raw.base), model: String(raw.model || '') } : null;
        } catch (_) {
          return null;
        }
      };
      const saveCustomDraft = (draft) => {
        try {
          window.localStorage.setItem(CUSTOM_KEY, JSON.stringify(draft));
        } catch (_) {
          /* 隐私模式写不进去就只留在内存里 */
        }
      };
      const looksCustom = (base) => !!base && !providers.some(
        (item) => item.base_url && normUrl(item.base_url) === normUrl(base)
      );
      const rememberCustom = () => {
        if (selected !== 'custom') return;
        customDraft = { base: baseInput.value.trim(), model: modelInput.value.trim() };
        saveCustomDraft(customDraft);
      };
      const syncUrlToggle = () => {
        fullUrl.checked = /\/chat\/completions\/?$/i.test(baseInput.value.trim());
        syncUrlUi();
      };
      // 自定义模式下的 Key 提示：存过就直接摆掩码，没有就是 sk-...
      const syncManualKeyHint = () => {
        const saved = profileOf(baseInput.value);
        const mask = (saved && saved.has_key && saved.masked_key)
          || (normUrl(baseInput.value) === normUrl(cfg.base_url) && cfg.has_key ? cfg.api_key : '');
        keyInput.placeholder = mask || 'sk-...';
      };

      // 模型列表：先摆代码里的静态快照，填 Key 或切服务商就向 /api/models 拉取全部可用模型
      const modelCache = {};
      let modelSeq = 0;

      function normalizeModels(list) {
        if (!Array.isArray(list)) return [];
        const seen = new Set();
        const out = [];
        list.forEach((item) => {
          const id = typeof item === 'string' ? item : (item && item.id);
          const cleanId = String(id || '').trim();
          if (!cleanId || seen.has(cleanId)) return;
          seen.add(cleanId);
          const name = typeof item === 'object' && item ? String(item.name || '').trim() : '';
          const context = typeof item === 'object' && item && typeof item.context === 'number'
            ? item.context
            : null;
          out.push({ id: cleanId, name: name && name !== cleanId ? name : '', context });
        });
        return out;
      }

      function formatContext(n) {
        if (!n || n <= 0) return '';
        if (n >= 1000000) {
          const m = n / 1000000;
          return (Number.isInteger(m) ? m : m.toFixed(1)) + 'M';
        }
        if (n >= 1000) return Math.round(n / 1000) + 'K';
        return String(n);
      }

      function createModelCombo({ comboEl, inputEl, toggleEl, menuEl, allowFollowChat }) {
        let items = [];
        let isOpen = false;
        let filtering = false;
        let activeIndex = -1;
        let visibleItems = [];

        const close = () => {
          if (!isOpen && menuEl.hidden) return;
          isOpen = false;
          filtering = false;
          activeIndex = -1;
          menuEl.hidden = true;
          inputEl.setAttribute('aria-expanded', 'false');
        };

        const pick = (item) => {
          inputEl.value = item.isFollow ? '' : item.id;
          close();
          inputEl.dispatchEvent(new Event('change', { bubbles: true }));
        };

        const renderMenu = () => {
          const query = filtering ? inputEl.value.trim().toLowerCase() : '';
          const matched = query
            ? items.filter((it) =>
                it.id.toLowerCase().includes(query) ||
                (it.name && it.name.toLowerCase().includes(query)))
            : items.slice();
          visibleItems = allowFollowChat && !query
            ? [{ id: '', name: '跟聊天模型一样', context: null, isFollow: true }, ...matched]
            : matched;

          menuEl.replaceChildren();
          if (!visibleItems.length) {
            const empty = document.createElement('div');
            empty.className = 'st-combo-empty';
            empty.textContent = items.length ? '没有匹配项，可直接手动输入模型名' : '暂无预设模型，可填 Key 刷新或手动输入';
            menuEl.appendChild(empty);
            activeIndex = -1;
            return;
          }

          if (items.length) {
            const head = document.createElement('div');
            head.className = 'st-combo-head';
            head.textContent = query
              ? `匹配 ${matched.length} / ${items.length} 个模型`
              : `全部 ${items.length} 个可用模型`;
            menuEl.appendChild(head);
          }

          const currentVal = inputEl.value.trim();
          visibleItems.forEach((item, idx) => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'st-combo-item';
            btn.setAttribute('role', 'option');
            const selectedItem = item.isFollow ? currentVal === '' : item.id === currentVal;
            if (selectedItem) btn.classList.add('is-selected');
            if (idx === activeIndex) btn.classList.add('is-active');
            btn.setAttribute('aria-selected', selectedItem ? 'true' : 'false');

            const main = document.createElement('div');
            main.className = 'st-combo-item-main';

            const idSpan = document.createElement('span');
            idSpan.className = 'st-combo-id';
            idSpan.textContent = item.isFollow ? '跟聊天模型一样' : item.id;
            main.appendChild(idSpan);

            if (item.name) {
              const nameSpan = document.createElement('span');
              nameSpan.className = 'st-combo-name';
              nameSpan.textContent = item.name;
              main.appendChild(nameSpan);
            }
            btn.appendChild(main);

            const right = document.createElement('div');
            right.className = 'st-combo-item-right';
            if (item.context) {
              const ctxSpan = document.createElement('span');
              ctxSpan.className = 'st-combo-ctx';
              ctxSpan.textContent = formatContext(item.context);
              right.appendChild(ctxSpan);
            }
            if (selectedItem) {
              const check = document.createElement('span');
              check.className = 'st-combo-check';
              check.textContent = '✓';
              right.appendChild(check);
            }
            if (right.childNodes.length) btn.appendChild(right);

            btn.addEventListener('mousedown', (e) => {
              e.preventDefault();
              pick(item);
            });
            btn.addEventListener('mouseenter', () => {
              activeIndex = idx;
              menuEl.querySelectorAll('.st-combo-item').forEach((n, i) => {
                n.classList.toggle('is-active', i === activeIndex);
              });
            });
            menuEl.appendChild(btn);
          });
        };

        const open = (filterMode) => {
          filtering = !!filterMode;
          isOpen = true;
          activeIndex = -1;
          renderMenu();
          menuEl.hidden = false;
          inputEl.setAttribute('aria-expanded', 'true');
        };

        inputEl.addEventListener('focus', () => open(false));
        inputEl.addEventListener('click', () => {
          if (!isOpen) open(false);
        });
        inputEl.addEventListener('input', () => open(true));
        inputEl.addEventListener('keydown', (e) => {
          if (e.key === 'Escape') {
            close();
            return;
          }
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            if (!isOpen) {
              open(false);
              return;
            }
            if (!visibleItems.length) return;
            activeIndex = (activeIndex + 1) % visibleItems.length;
            renderMenu();
            const activeEl = menuEl.querySelectorAll('.st-combo-item')[activeIndex];
            if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
            return;
          }
          if (e.key === 'ArrowUp') {
            e.preventDefault();
            if (!isOpen) {
              open(false);
              return;
            }
            if (!visibleItems.length) return;
            activeIndex = activeIndex <= 0 ? visibleItems.length - 1 : activeIndex - 1;
            renderMenu();
            const activeEl = menuEl.querySelectorAll('.st-combo-item')[activeIndex];
            if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
            return;
          }
          if (e.key === 'Enter' && isOpen && activeIndex >= 0 && visibleItems[activeIndex]) {
            e.preventDefault();
            pick(visibleItems[activeIndex]);
          }
        });

        toggleEl.addEventListener('mousedown', (e) => {
          e.preventDefault();
          if (isOpen) {
            close();
          } else {
            inputEl.focus();
            open(false);
          }
        });

        const onDocMouseDown = (e) => {
          if (!document.body.contains(comboEl)) {
            document.removeEventListener('mousedown', onDocMouseDown);
            return;
          }
          if (!comboEl.contains(e.target)) close();
        };
        document.addEventListener('mousedown', onDocMouseDown);

        return {
          setItems(list) {
            items = normalizeModels(list);
            if (isOpen) renderMenu();
          },
          open,
          close,
          isOpen: () => isOpen,
        };
      }

      const modelCombo = createModelCombo({
        comboEl: document.getElementById('stModelCombo'),
        inputEl: modelInput,
        toggleEl: document.getElementById('stModelToggle'),
        menuEl: document.getElementById('stModelMenu'),
        allowFollowChat: false,
      });
      const visionCombo = createModelCombo({
        comboEl: document.getElementById('stVisionCombo'),
        inputEl: visionInput,
        toggleEl: document.getElementById('stVisionToggle'),
        menuEl: document.getElementById('stVisionMenu'),
        allowFollowChat: true,
      });

      function setModelBadge(text, kind, title) {
        if (!modelBadge) return;
        modelBadge.className = 'st-model-badge' + (kind ? ' ' + kind : '');
        modelBadge.textContent = text || '';
        modelBadge.title = title || text || '';
      }

      function activeBaseUrl() {
        if (selected === 'custom') return baseInput.value.trim();
        const provider = providers.find((item) => item.id === selected);
        return (provider && provider.base_url) || baseInput.value.trim();
      }

      function hasSavedKeyFor(base) {
        const saved = profileOf(base);
        const sameAsActive = normUrl(base) === normUrl(cfg.base_url);
        return Boolean((saved && saved.has_key) || (sameAsActive && cfg.has_key));
      }

      function applyModelList(list, preferFirst) {
        const normalized = normalizeModels(list);
        modelCombo.setItems(normalized);
        visionCombo.setItems(normalized);
        const ids = normalized.map((m) => m.id);
        if (preferFirst && ids.length && !ids.includes(modelInput.value.trim())) {
          modelInput.value = ids[0];
        }
        if (ids.length) modelInput.placeholder = ids[0];
      }

      async function loadProviderModels(providerId, baseUrl, opts) {
        const { preferFirst = false, force = false, quiet = false, openAfter = false } = opts || {};
        const base = String(baseUrl || '').trim();
        if (!/^https?:\/\//i.test(base)) {
          if (!quiet) setModelBadge('请先填有效地址', 'is-bad');
          return;
        }
        const key = keyInput.value.trim();
        const proxy = currentProxy();
        const cacheKey = [
          base,
          key ? 'k:' + key : 'saved',
          proxy.proxy_mode,
          proxy.proxy_mode === 'custom' ? proxy.proxy_url : '',
        ].join('::');
        if (!force && modelCache[cacheKey]) {
          const cached = modelCache[cacheKey];
          applyModelList(cached, preferFirst);
          setModelBadge(`共 ${cached.length} 个可用`, 'is-good');
          if (openAfter) modelCombo.open(false);
          return;
        }
        const seq = ++modelSeq;
        setModelBadge('拉取可用模型…', 'is-loading');
        if (refreshModelsBtn) refreshModelsBtn.disabled = true;
        try {
          const resp = await fetch('/api/models', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              base_url: base,
              api_key: key,
              proxy_mode: proxy.proxy_mode,
              proxy_url: proxy.proxy_url,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (seq !== modelSeq || selected !== providerId) return;
          if (!data.ok || !Array.isArray(data.models) || !data.models.length) {
            if (!quiet) {
              setModelBadge(data.error || '拉取失败', 'is-bad', data.error || '拉取失败');
            } else {
              setModelBadge(hasSavedKeyFor(base) || key ? '默认列表' : '填 Key 拉取全部', '');
            }
            return;
          }
          modelCache[cacheKey] = data.models;
          applyModelList(data.models, preferFirst || !modelInput.value.trim());
          setModelBadge(`共 ${data.models.length} 个可用`, 'is-good');
          if (openAfter || modelCombo.isOpen()) modelCombo.open(false);
        } catch (_) {
          if (seq !== modelSeq || selected !== providerId) return;
          if (!quiet) setModelBadge('拉取失败', 'is-bad');
          else setModelBadge(hasSavedKeyFor(base) || key ? '默认列表' : '填 Key 拉取全部', '');
        } finally {
          if (seq === modelSeq && refreshModelsBtn) refreshModelsBtn.disabled = false;
        }
      }

      // 各服务商单色矢量图标（2026-12-08：替换字母占位方块，未命中时退回 meta.mark）
      const PROVIDER_ICONS = {
        deepseek: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M19.8 11.2c-.8-3.4-3.7-5.7-7.4-5.7-3.4 0-6.2 2.1-7.2 5.2-.9-.4-1.8-.3-2.5.3-.5.4-.7 1.1-.4 1.7.4.8 1.4 1.2 2.4 1.1.8 2.9 3.6 4.7 7.2 4.7 4.4 0 8.1-3.1 8.1-7 0-.1 0-.2-.2-.3zm-5.6 1.1a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4z"/></svg>',
        qwen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><polygon points="12 3 20 7.5 20 16.5 12 21 4 16.5 4 7.5"/><path d="M12 8.5 15.5 10.5 15.5 14.5 12 16.5 8.5 14.5 8.5 10.5Z" fill="currentColor" stroke="none"/></svg>',
        kimi: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M15.2 4.2a7.8 7.8 0 1 0 5.6 13.1 6.4 6.4 0 0 1-5.6-13.1z"/><path d="M18 4l.7 1.8L20.5 6.5l-1.8.7L18 9l-.7-1.8-1.8-.7 1.8-.7z"/></svg>',
        glm: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 6h14l-14 12h14"/><circle cx="19" cy="6" r="1.4" fill="currentColor" stroke="none"/></svg>',
        doubao: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 4C7.3 4 4 7.1 4 11.2c0 2.2 1 4.1 2.7 5.4l-.8 3.2 3.3-1.4c.9.3 1.8.4 2.8.4 4.7 0 8-3.1 8-7.6C20 7.1 16.7 4 12 4zm-2.4 8a1.3 1.3 0 1 1 0-2.6 1.3 1.3 0 0 1 0 2.6zm4.8 0a1.3 1.3 0 1 1 0-2.6 1.3 1.3 0 0 1 0 2.6z"/></svg>',
        minimax: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 16V8.5l4.2 5 4.3-6 4.3 6 4.2-5V16"/></svg>',
        stepfun: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 18h5v-4h5v-4h6"/><path d="M16 4l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="currentColor" stroke="none"/></svg>',
        qianfan: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12.5 4 5.5 16h7V4zm1.8 3.5V16h4.7l-4.7-8.5zM4 17.8c1.5 1.4 4.5 2.2 8 2.2s6.5-.8 8-2.2H4z"/></svg>',
        openrouter: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="6" cy="12" r="2.2" fill="currentColor" stroke="none"/><circle cx="18" cy="6.5" r="2.2" fill="currentColor" stroke="none"/><circle cx="18" cy="17.5" r="2.2" fill="currentColor" stroke="none"/><path d="M8.2 11.2 16 7.3M8.2 12.8 16 16.7"/></svg>',
        opencode: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="8 7 3.5 12 8 17"/><polyline points="16 7 20.5 12 16 17"/><line x1="13.5" y1="6" x2="10.5" y2="18"/></svg>',
        openai: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3.1"/><path d="M12 4.2a3.8 3.8 0 0 1 6.4 2.7l-3.2 5.5M18.7 8.1a3.8 3.8 0 0 1-1.9 6.7H10.4M18.7 15.9a3.8 3.8 0 0 1-6.7 1.9l-3.2-5.5M12 19.8a3.8 3.8 0 0 1-6.4-2.7l3.2-5.5M5.3 15.9a3.8 3.8 0 0 1 1.9-6.7h6.4M5.3 8.1A3.8 3.8 0 0 1 12 6.2l3.2 5.5"/></svg>',
        gemini: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2.5C12.8 8.1 15.9 11.2 21.5 12c-5.6.8-8.7 3.9-9.5 9.5-.8-5.6-3.9-8.7-9.5-9.5 5.6-.8 8.7-3.9 9.5-9.5z"/></svg>',
        xai: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M4.5 4h3.2l5 6.8L17.4 4H20l-6 8.2L20.2 20H17l-5.2-7.1L6.7 20H4.1l6.2-8.5L4.5 4z"/></svg>',
        custom: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="4" y1="7" x2="20" y2="7"/><circle cx="9" cy="7" r="2.2" fill="var(--panel)"/><line x1="4" y1="12" x2="20" y2="12"/><circle cx="15" cy="12" r="2.2" fill="var(--panel)"/><line x1="4" y1="17" x2="20" y2="17"/><circle cx="11" cy="17" r="2.2" fill="var(--panel)"/></svg>',
      };

      function paintChips() {
        chips.innerHTML = providers.map((provider) => {
          const meta = metaOf(provider);
          const icon = PROVIDER_ICONS[provider.id] || escapeHtml(meta.mark);
          return `<button type="button" class="provider-chip${selected === provider.id ? ' on' : ''}" data-id="${provider.id}" style="--mark:${meta.tone}">` +
            `<span class="provider-mark">${icon}</span><span>${escapeHtml(meta.short)}</span></button>`;
        }).join('');
        chips.querySelectorAll('.provider-chip').forEach((btn) => {
          btn.onclick = () => {
            const provider = providers.find((item) => item.id === btn.dataset.id);
            if (!provider) return;
            if (provider.id === 'custom') openManual();
            else selectProvider(provider, true);
          };
        });
      }

      function updateKeyUi(provider) {
        const meta = metaOf(provider);
        keyLabel.textContent = `${meta.short} 的 API Key`;
        const saved = profileOf(provider.base_url);
        const sameAsActive = normUrl(provider.base_url) === normUrl(cfg.base_url);
        // 存过 key 就把掩码直接摆在框里（不留解释文字）
        const mask = (saved && saved.has_key && saved.masked_key)
          || (sameAsActive && cfg.has_key ? cfg.api_key : '');
        keyInput.placeholder = mask || 'sk-...';
        const url = PROVIDER_KEY_URLS[provider.id];
        if (url) {
          keyLink.href = url;
          keyLink.textContent = `前往 ${meta.short} 申请 Key`;
          keyLink.hidden = false;
        } else {
          keyLink.hidden = true;
        }
      }

      function selectProvider(provider, useDefaultModel) {
        rememberCustom();  // 离开自定义模式前，先把自己填的存下来
        selected = provider.id;
        paintChips();
        const models = Array.isArray(provider.models) ? provider.models : [];
        // 这家存过档案就还原档案里的地址/模型，没有才用静态快照
        const saved = profileOf(provider.base_url);
        if (provider.base_url) baseInput.value = (saved && saved.base_url) || provider.base_url;
        if (useDefaultModel) {
          if (saved && saved.model) modelInput.value = saved.model;
          else if (models.length) modelInput.value = models[0];
        }
        applyModelList(models, false);
        modelInput.placeholder = models[0] || '自定义模型名';
        updateKeyUi(provider);
        manual.hidden = true;
        const base = baseInput.value.trim();
        setModelBadge(hasSavedKeyFor(base) || keyInput.value.trim() ? '读取模型列表…' : '填 Key 拉取全部', '');
        // 静态列表先顶上，再问一次服务商「现在到底有哪些模型」
        loadProviderModels(provider.id, base, { preferFirst: useDefaultModel, quiet: true });
      }

      function openManual() {
        const wasCustom = selected === 'custom';
        selected = 'custom';
        paintChips();
        manual.hidden = false;
        keyLabel.textContent = 'API Key';
        keyLink.hidden = true;
        if (!wasCustom) {
          // 从别家切过来：内存草稿 > 上次保存过的自定义（localStorage）> 这家的档案 > 当前配置
          const saved = profileOf(cfg.base_url);
          const draft = customDraft
            || loadCustomDraft()
            || (saved && saved.base_url ? { base: saved.base_url, model: saved.model } : null)
            || (looksCustom(cfg.base_url) ? { base: cfg.base_url, model: cfg.model || '' } : null);
          if (draft) {
            if (draft.base) baseInput.value = draft.base;
            if (draft.model) modelInput.value = draft.model;
          }
          modelCombo.setItems([]);  // 别把上一家的模型名留着当建议
          visionCombo.setItems([]);
          syncUrlToggle();
          const base = baseInput.value.trim();
          if (/^https?:\/\//i.test(base)) {
            loadProviderModels('custom', base, { preferFirst: false, quiet: true });
          } else {
            setModelBadge('填地址与 Key 拉取', '');
          }
        }
        modelInput.placeholder = '自定义模型名';
        syncManualKeyHint();
        window.setTimeout(() => baseInput.focus(), 30);
      }

      paintChips();
      const current = providers.find((provider) =>
        provider.base_url && normUrl(provider.base_url) === normUrl(cfg.base_url)
      );
      if (cfg.base_url && !current) {
        modelInput.value = cfg.model || '';
        baseInput.value = cfg.base_url;
        openManual();
      } else {
        const provider = current || providers.find((item) => item.id === 'deepseek') || providers[0];
        if (provider) {
          modelInput.value = cfg.model || (Array.isArray(provider.models) ? provider.models[0] : '') || '';
          selectProvider(provider, false);
        }
      }
      if (!selected || selected === 'custom') {
        syncManualKeyHint();  // 自定义模式下按「这家存没存过 key」给提示
      }
      // 刚填/刚粘贴/刚改完 key：自动用新 key 拉取它真正可调用的模型列表
      let keyFetchTimer = 0;
      const scheduleKeyFetch = (delayMs, quiet) => {
        window.clearTimeout(keyFetchTimer);
        keyFetchTimer = window.setTimeout(() => {
          const key = keyInput.value.trim();
          const base = activeBaseUrl();
          if (!base || (!key && !hasSavedKeyFor(base))) return;
          loadProviderModels(selected, base, { preferFirst: false, quiet: !!quiet });
        }, delayMs);
      };
      keyInput.addEventListener('input', () => {
        if (keyInput.value.trim().length >= 8) scheduleKeyFetch(450, false);
      });
      keyInput.addEventListener('paste', () => scheduleKeyFetch(20, false));
      keyInput.addEventListener('change', () => {
        if (keyInput.value.trim()) scheduleKeyFetch(0, false);
      });
      if (refreshModelsBtn) {
        refreshModelsBtn.addEventListener('click', () => {
          loadProviderModels(selected, activeBaseUrl(), {
            preferFirst: false,
            force: true,
            quiet: false,
            openAfter: true,
          });
        });
      }
      // 自定义地址改完（切走焦点）也试一次，中转站同样能列模型
      baseInput.addEventListener('change', () => {
        syncManualKeyHint();
        if (selected !== 'custom') return;
        const base = baseInput.value.trim();
        if (!/^https?:\/\//i.test(base)) return;
        loadProviderModels('custom', base, { preferFirst: false, quiet: false });
      });
      const refreshModelsOnProxyChange = () => {
        const base = activeBaseUrl();
        if (!/^https?:\/\//i.test(base)) return;
        if (!keyInput.value.trim() && !hasSavedKeyFor(base)) return;
        loadProviderModels(selected, base, { preferFirst: false, force: true, quiet: false });
      };
      proxyModeEl.addEventListener('change', () => {
        syncProxyUi();
        if (proxyModeEl.value === 'custom') {
          if (proxyUrlEl.value.trim()) refreshModelsOnProxyChange();
          else window.setTimeout(() => proxyUrlEl.focus(), 20);
          return;
        }
        refreshModelsOnProxyChange();
      });
      proxyUrlEl.addEventListener('change', () => {
        if (proxyModeEl.value !== 'custom') return;
        if (/^https?:\/\//i.test(proxyUrlEl.value.trim())) refreshModelsOnProxyChange();
      });
      document.getElementById('stTemp').value = cfg.temperature ?? 0.7;
      document.getElementById('stMax').value = cfg.max_tokens ?? 4096;
      document.getElementById('stThink').value = cfg.thinking || 'disabled';
      // 开始页上的「思考模式」开关：改完立刻存，不用等「保存并开始」。
      // 跑脚本 / 多步操作这类任务，关着思考模式模型容易半路跑偏。
      const thinkQuick = document.getElementById('stThinkQuick');
      thinkQuick.checked = (cfg.thinking || 'disabled') === 'enabled';
      thinkQuick.addEventListener('change', async () => {
        const mode = thinkQuick.checked ? 'enabled' : 'disabled';
        document.getElementById('stThink').value = mode;
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ thinking: mode }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `保存失败（${resp.status}）`);
          status(thinkQuick.checked ? '思考模式已开启' : '思考模式已关闭', 'good');
        } catch (err) {
          thinkQuick.checked = !thinkQuick.checked; // 存不上就退回去，别让人以为开了
          document.getElementById('stThink').value = thinkQuick.checked ? 'enabled' : 'disabled';
          status('保存失败：' + err, 'bad');
        }
      });
      // 识图模型：和聊天模型一样就留空（placeholder 会说明）
      visionInput.value = cfg.vision_model && cfg.vision_model !== cfg.model ? cfg.vision_model : '';

      const connected = document.getElementById('stConnected');
      try {
        const onboarding = await (await fetch('/api/onboarding')).json();
        if (onboarding.configured) {
          const active = providers.find((item) => item.id === selected);
          const label = active ? metaOf(active).short : '自定义接口';
          connected.textContent = cfg.model ? `${label} · ${cfg.model}` : label;
          document.getElementById('stHint').textContent = '';
        } else {
          connected.textContent = '暂未连接';
          document.getElementById('stHint').textContent =
            onboarding.hint || '填好 API Key 和模型名就能开始。';
        }
      } catch (_) {
        connected.textContent = cfg.api_key ? (cfg.model || '已配置') : '暂未连接';
      }

      document.getElementById('stGuide').onclick = () => {
        guideBox.hidden = !guideBox.hidden;
      };
      document.getElementById('stManualBtn').onclick = () => {
        if (manual.hidden) openManual();
        else manual.hidden = true;
      };
      const testBtn = document.getElementById('stTest');
      testBtn.onclick = async () => {
        const model = modelInput.value.trim();
        const base = baseInput.value.trim();
        const key = keyInput.value.trim();
        if (!model) {
          status('请填模型名', 'bad');
          modelInput.focus();
          return;
        }
        if (!base) {
          status('请填接口地址，或点「手动设置其他模型」', 'bad');
          manual.hidden = false;
          baseInput.focus();
          return;
        }
        const proxy = currentProxy();
        if (proxy.proxy_mode === 'custom' && !proxy.proxy_url) {
          status('请填写自定义代理地址（例如 http://127.0.0.1:7897）', 'bad');
          proxyUrlEl.focus();
          return;
        }
        const payload = {
          model,
          base_url: base,
          proxy_mode: proxy.proxy_mode,
          proxy_url: proxy.proxy_url,
        };
        if (key) payload.api_key = key;
        testBtn.disabled = true;
        status('测试中…');
        try {
          const resp = await fetch('/api/onboarding/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          status(data.message || (data.ok ? '连接正常' : '连接失败'), data.ok ? 'good' : 'bad');
        } catch (err) {
          status('测试失败：' + err, 'bad');
        } finally {
          testBtn.disabled = false;
        }
      };
      const startButton = document.getElementById('stSave');
      startButton.onclick = async () => {
        const model = modelInput.value.trim();
        const base = baseInput.value.trim();
        const key = keyInput.value.trim();
        if (!model) {
          status('请填模型名', 'bad');
          modelInput.focus();
          return;
        }
        if (!base) {
          status('请填接口地址，或点「手动设置其他模型」', 'bad');
          manual.hidden = false;
          baseInput.focus();
          return;
        }
        // 能不能直接保存，看「这一家有没有能用的 key」：
        // 页面填了 / 就是当前这家（沿用） / 这家存过档案
        const saved = profileOf(base);
        const sameAsActive = normUrl(base) === normUrl(cfg.base_url);
        const hasUsableKey = Boolean(key) || (sameAsActive && Boolean(cfg.has_key)) || Boolean(saved && saved.has_key);
        if (!hasUsableKey) {
          status(sameAsActive ? '请填 API Key' : '换了服务商，请填这一家的 API Key', 'bad');
          keyInput.focus();
          return;
        }
        const proxy = currentProxy();
        if (proxy.proxy_mode === 'custom' && !/^https?:\/\//i.test(proxy.proxy_url)) {
          status('请填写 http:// 或 https:// 开头的代理地址', 'bad');
          proxyUrlEl.focus();
          return;
        }
        const payload = {
          model,
          // 留空 = 跟聊天模型一样（后端要求非空，所以这里补上）
          vision_model: visionInput.value.trim() || model,
          base_url: base,
          temperature: document.getElementById('stTemp').value,
          max_tokens: document.getElementById('stMax').value,
          thinking: document.getElementById('stThink').value,
          proxy_mode: proxy.proxy_mode,
          proxy_url: proxy.proxy_url,
        };
        if (key) payload.api_key = key;
        status('保存中…');
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            status(data.error || `保存失败（${resp.status}）`, 'bad');
            return;
          }
          window.VeyraFeatures.feedback.saved(startButton);
          status('已保存，正在开始…', 'good');
          if (selected === 'custom') {
            customDraft = { base, model };
            saveCustomDraft(customDraft);  // 下次切回来（哪怕重启过）都能还原
          }
          refreshMeta();
          window.setTimeout(() => setPanel('chat'), 200);
        } catch (err) {
          status('保存失败：' + err, 'bad');
        }
      };

      // —— Jev 决策小模型设置（独立保存，热重载） ——
      const decEnabled = document.getElementById('stDecisionEnabled');
      const decFields = document.getElementById('stDecisionFields');
      const decBase = document.getElementById('stDecisionBase');
      const decModel = document.getElementById('stDecisionModel');
      const decKey = document.getElementById('stDecisionKey');
      const decThreshold = document.getElementById('stDecisionThreshold');
      const decTimeout = document.getElementById('stDecisionTimeout');
      const decSave = document.getElementById('stDecisionSave');
      const decTest = document.getElementById('stDecisionTest');
      const decStatusEl = document.getElementById('stDecisionStatus');
      const decStatus = (text, kind) => {
        decStatusEl.className = 'status' + (kind ? ' ' + kind : '');
        decStatusEl.textContent = text;
      };
      const syncDecisionUi = () => {
        decFields.hidden = !decEnabled.checked;
      };
      decEnabled.checked = Boolean(cfg.decision_enabled);
      decBase.value = cfg.decision_base_url || 'https://openrouter.ai/api/v1';
      decModel.value = cfg.decision_model || 'typesafe/jev-1.14';
      decThreshold.value = cfg.decision_threshold ?? 0.65;
      decTimeout.value = cfg.decision_timeout ?? 3.0;
      if (cfg.has_decision_key && cfg.decision_api_key) {
        decKey.placeholder = `已保存（${cfg.decision_api_key}），留空保持不变`;
      }
      syncDecisionUi();
      decEnabled.addEventListener('change', syncDecisionUi);
      decSave.onclick = async () => {
        const enabled = decEnabled.checked;
        const base = decBase.value.trim();
        const model = decModel.value.trim() || 'typesafe/jev-1.14';
        const key = decKey.value.trim();
        if (enabled && base && !/^https?:\/\//i.test(base)) {
          decStatus('决策接口地址要以 http:// 或 https:// 开头', 'bad');
          decBase.focus();
          return;
        }
        const payload = {
          decision_enabled: enabled,
          decision_base_url: base || 'https://openrouter.ai/api/v1',
          decision_model: model,
          decision_threshold: decThreshold.value || 0.65,
          decision_timeout: decTimeout.value || 3.0,
        };
        if (key) payload.decision_api_key = key;
        decSave.disabled = true;
        decStatus('保存中…');
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            decStatus(data.error || `保存失败（${resp.status}）`, 'bad');
            return;
          }
          const nextCfg = data.config || {};
          cfg = { ...cfg, ...nextCfg };
          decKey.value = '';
          if (cfg.has_decision_key && cfg.decision_api_key) {
            decKey.placeholder = `已保存（${cfg.decision_api_key}），留空保持不变`;
          }
          window.VeyraFeatures.feedback.saved(decSave);
          decStatus(enabled ? '已启用并热重载' : '已关闭并热重载', 'good');
        } catch (err) {
          decStatus('保存失败：' + err, 'bad');
        } finally {
          decSave.disabled = false;
        }
      };
      decTest.onclick = async () => {
        const base = decBase.value.trim() || 'https://openrouter.ai/api/v1';
        const model = decModel.value.trim() || 'typesafe/jev-1.14';
        const key = decKey.value.trim();
        if (!/^https?:\/\//i.test(base)) {
          decStatus('决策接口地址要以 http:// 或 https:// 开头', 'bad');
          decBase.focus();
          return;
        }
        const proxy = currentProxy();
        if (proxy.proxy_mode === 'custom' && !proxy.proxy_url) {
          decStatus('请填写自定义代理地址（例如 http://127.0.0.1:7897）', 'bad');
          proxyUrlEl.focus();
          return;
        }
        const payload = {
          decision_base_url: base,
          decision_model: model,
          decision_threshold: decThreshold.value || 0.65,
          decision_timeout: decTimeout.value || 3.0,
          proxy_mode: proxy.proxy_mode,
          proxy_url: proxy.proxy_url,
        };
        if (key) payload.decision_api_key = key;
        decTest.disabled = true;
        decStatus('测试中…');
        try {
          const resp = await fetch('/api/config/decision/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          decStatus(data.message || (data.ok ? '连接正常' : '连接失败'), data.ok ? 'good' : 'bad');
        } catch (err) {
          decStatus('测试失败：' + err, 'bad');
        } finally {
          decTest.disabled = false;
        }
      };
    }

    return renderStart;
  };
})();
