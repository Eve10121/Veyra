// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.persona = function (ctx) {
    const { panelEl, confirmDialog, escapeHtml, loadHistory, prettyKey, refreshMeta, requestChatBottom } = ctx;

    function pStatus(text, kind) {
      const el = document.getElementById('pStatus');
      if (!el) return;
      el.className = 'status' + (kind ? ' ' + kind : '');
      el.textContent = text;
    }

    // —— 人格面板：人设编辑 + 可用工具分栏 ——
    async function renderPersona() {
      panelEl.innerHTML =
        '<h2>人格</h2>' +
        '<div class="hb-tabs" id="pTabs" role="tablist">' +
          '<button type="button" class="hb-tab active" data-tab="editor" role="tab" aria-selected="true">人设编辑</button>' +
          '<button type="button" class="hb-tab" data-tab="tools" role="tab" aria-selected="false">可用工具<span class="ps-tab-count" id="pToolCount"></span></button>' +
        '</div>' +
        '<div id="pPaneEditor">' +
          '<div class="form-card ps-card">' +
            '<div class="ps-toolbar">' +
              '<div class="ps-toolbar-left">' +
                '<label class="ps-sess-wrap"><span>当前对话</span><select id="pSess" title="切换对话（人格跟着对话走）"></select></label>' +
                '<span class="ps-badge" id="pBadge">读取中…</span>' +
              '</div>' +
              '<div style="display:flex;align-items:center;gap:8px">' +
                '<button type="button" id="pCardExport" title="导出不含记忆与密钥的分享卡片">导出卡片</button>' +
                '<button type="button" id="pCardImportBtn" title="导入 *.veyra-card.json 角色卡片">导入卡片</button>' +
                '<input type="file" id="pCardFile" accept=".json,application/json" hidden />' +
                '<span class="ps-meta" id="pMeta">0 字</span>' +
              '</div>' +
            '</div>' +
            '<div id="pCardPreview" class="form-card" style="margin:10px 0;padding:12px" hidden>' +
              '<div class="mm-card-head">' +
                '<div class="mm-card-title"><h3 id="pCardName">卡片预览</h3><span class="mm-pill" id="pCardAuthor"></span></div>' +
                '<button type="button" id="pCardClose">取消</button>' +
              '</div>' +
              '<div style="display:flex;gap:12px;align-items:flex-start;margin:8px 0">' +
                '<img id="pCardImg" alt="" style="width:56px;height:56px;border-radius:10px;object-fit:cover" hidden />' +
                '<div style="flex:1;min-width:0">' +
                  '<div id="pCardTagline" class="muted"></div>' +
                  '<div id="pCardTags" style="margin-top:4px"></div>' +
                '</div>' +
              '</div>' +
              '<textarea id="pCardText" readonly rows="6" style="width:100%;margin:6px 0"></textarea>' +
              '<div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:8px 0">' +
                '<label class="check-inline"><input type="radio" name="pCardMode" value="new" checked /> 新建独立人格</label>' +
                '<label class="check-inline"><input type="radio" name="pCardMode" value="overwrite" /> 覆盖当前人格</label>' +
                '<label class="check-inline"><input type="checkbox" id="pCardApp" /> 同步应用主题外观</label>' +
              '</div>' +
              '<div class="form-actions">' +
                '<button type="button" class="primary" id="pCardConfirm">确认导入</button>' +
                '<span class="status" id="pCardStatus"></span>' +
              '</div>' +
            '</div>' +
            '<textarea id="pText" spellcheck="false" placeholder="这里是她的系统提示 / 人设……"></textarea>' +
            '<div class="ps-actions">' +
              '<div class="ps-actions-left">' +
                '<button type="button" class="primary" id="pSave" data-feedback="save">保存并生效</button>' +
                '<button type="button" id="pGlobal">设为全局默认</button>' +
                '<button type="button" id="pReset">恢复全局默认</button>' +
              '</div>' +
              '<span class="status" id="pStatus"></span>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<div id="pPaneTools" hidden>' +
          '<div class="form-card ps-tools-card">' +
            '<div class="ps-tools-head">' +
              '<input type="text" id="pToolSearch" class="ps-tool-search" inputmode="search" placeholder="搜索工具名、说明或参数…" autocomplete="off" />' +
              '<span class="ps-tools-count" id="pToolsCount">读取中…</span>' +
            '</div>' +
            '<div class="ps-cats" id="pToolCats"></div>' +
            '<div id="pTools" class="muted">读取中…</div>' +
          '</div>' +
        '</div>';

      const tabBtns = Array.from(document.querySelectorAll('#pTabs .hb-tab'));
      const paneEditor = document.getElementById('pPaneEditor');
      const paneTools = document.getElementById('pPaneTools');
      tabBtns.forEach((btn) => {
        btn.addEventListener('click', () => {
          const target = btn.dataset.tab;
          tabBtns.forEach((b) => {
            const on = b.dataset.tab === target;
            b.classList.toggle('active', on);
            b.setAttribute('aria-selected', on ? 'true' : 'false');
          });
          paneEditor.hidden = target !== 'editor';
          paneTools.hidden = target !== 'tools';
        });
      });

      const pText = document.getElementById('pText');
      const pSave = document.getElementById('pSave');
      const pReset = document.getElementById('pReset');
      const pGlobal = document.getElementById('pGlobal');
      const pSess = document.getElementById('pSess');
      const pBadge = document.getElementById('pBadge');
      const pMeta = document.getElementById('pMeta');
      let savedText = '';
      let hasOwn = false;

      function syncEditorState() {
        const val = pText.value || '';
        const chars = val.length;
        const lines = val ? val.split(/\r?\n/).length : 0;
        pMeta.textContent = chars ? `${chars} 字 · ${lines} 行` : '0 字';
        const dirty = val !== savedText;
        pSave.classList.toggle('is-dirty', dirty);
        pBadge.textContent = hasOwn ? '当前对话独立' : '跟随全局';
        pBadge.classList.toggle('is-own', hasOwn);
        pReset.disabled = !hasOwn;
        pReset.title = hasOwn
          ? '删除当前对话的独立人设，改回跟随全局'
          : '当前已在跟随全局默认';
      }

      pText.addEventListener('input', () => {
        syncEditorState();
      });
      pText.addEventListener('keydown', (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
          event.preventDefault();
          pSave.click();
        }
      });

      // —— 人设卡片导出 / 预览 / 导入 ——
      let pendingCard = null;
      const pCardExport = document.getElementById('pCardExport');
      const pCardImportBtn = document.getElementById('pCardImportBtn');
      const pCardFile = document.getElementById('pCardFile');
      const pCardPreview = document.getElementById('pCardPreview');
      const pCardClose = document.getElementById('pCardClose');
      const pCardConfirm = document.getElementById('pCardConfirm');
      const pCardStatus = document.getElementById('pCardStatus');

      if (pCardExport) {
        pCardExport.onclick = async () => {
          let dirHandle = null;
          let useHostPicker = false;
          if (typeof window.showDirectoryPicker === 'function') {
            try {
              dirHandle = await window.showDirectoryPicker({ mode: 'readwrite' });
            } catch (err) {
              if (err && err.name === 'AbortError') {
                pStatus('已取消导出');
                return;
              }
              // WebView2 等环境不支持 showDirectoryPicker 时，改用宿主原生文件夹选择框
              useHostPicker = true;
            }
          } else {
            useHostPicker = true;
          }
          pStatus(useHostPicker ? '请在弹出的文件夹窗口中选择导出路径…' : '正在导出人设卡片…');
          try {
            const resp = await fetch('/api/persona/card/export', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                session_key: pSess ? pSess.value : '',
                include_avatar: true,
                include_appearance: true,
                pick_folder: useHostPicker,
              }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              pStatus(data.error || '导出失败', 'bad');
              return;
            }
            if (data.cancelled) {
              pStatus('已取消导出');
              return;
            }
            const warn = (data.warnings || []).length ? `（${data.warnings.join('；')}）` : '';
            if (data.saved_path) {
              pStatus(`已导出到：${data.saved_path}${warn}`, 'good');
              return;
            }
            const filename = data.filename || 'veyra-card.json';
            const content = JSON.stringify(data.card, null, 2) + '\n';
            if (dirHandle) {
              const fh = await dirHandle.getFileHandle(filename, { create: true });
              const writable = await fh.createWritable();
              await writable.write(content);
              await writable.close();
              pStatus(`已导出到所选文件夹：${filename}${warn}`, 'good');
              return;
            }
            const blob = new Blob([content], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);
            pStatus(`已导出人设卡片（不含任何聊天记录或密钥）${warn}`, 'good');
          } catch (err) {
            pStatus('导出失败：' + err, 'bad');
          }
        };
      }

      if (pCardImportBtn && pCardFile) {
        pCardImportBtn.onclick = () => {
          pCardFile.value = '';
          pCardFile.click();
        };
        pCardFile.onchange = async () => {
          const file = pCardFile.files && pCardFile.files[0];
          if (!file) return;
          if (file.size > 2 * 1024 * 1024) {
            pStatus('卡片文件超过 2 MB 上限', 'bad');
            return;
          }
          try {
            const rawText = await file.text();
            const parsedJson = JSON.parse(rawText);
            const resp = await fetch('/api/persona/card/preview', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ card: parsedJson }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              pStatus(data.error || '卡片校验失败', 'bad');
              return;
            }
            pendingCard = parsedJson;
            const c = data.card;
            document.getElementById('pCardName').textContent = (c.meta && c.meta.name) || '导入人设';
            document.getElementById('pCardAuthor').textContent = (c.meta && c.meta.author) ? `作者：${c.meta.author}` : '社区分享卡片';
            document.getElementById('pCardTagline').textContent = (c.meta && c.meta.tagline) || '请先核对下方完整人设正文后再确认导入。';
            const tagsEl = document.getElementById('pCardTags');
            tagsEl.innerHTML = ((c.meta && c.meta.tags) || []).map((t) => `<span class="mem-tag">${escapeHtml(t)}</span>`).join(' ');
            const imgEl = document.getElementById('pCardImg');
            if (c.avatar && c.avatar.data_base64 && c.avatar.mime) {
              imgEl.src = `data:${c.avatar.mime};base64,${c.avatar.data_base64}`;
              imgEl.hidden = false;
            } else {
              imgEl.hidden = true;
            }
            document.getElementById('pCardText').value = c.persona_text || '';
            pCardStatus.textContent = '';
            pCardPreview.hidden = false;
          } catch (err) {
            pStatus('无法解析卡片文件：' + err, 'bad');
          }
        };
      }

      if (pCardClose) {
        pCardClose.onclick = () => {
          pendingCard = null;
          pCardPreview.hidden = true;
        };
      }

      if (pCardConfirm) {
        pCardConfirm.onclick = async () => {
          if (!pendingCard) return;
          const modeEl = panelEl.querySelector('input[name="pCardMode"]:checked');
          const mode = modeEl ? modeEl.value : 'new';
          const applyApp = Boolean(document.getElementById('pCardApp') && document.getElementById('pCardApp').checked);
          pCardConfirm.disabled = true;
          pCardStatus.className = 'status';
          pCardStatus.textContent = '导入中…';
          try {
            const resp = await fetch('/api/persona/card/import', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                card: pendingCard,
                mode,
                session_key: pSess ? pSess.value : '',
                apply_appearance: applyApp,
              }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              pCardStatus.className = 'status bad';
              pCardStatus.textContent = data.error || '导入失败';
              return;
            }
            pendingCard = null;
            pCardPreview.hidden = true;
            pStatus(
              mode === 'new'
                ? `已新建独立人格「${data.name}」，可在会话列表中切换使用`
                : `已覆盖当前人格（覆盖前已自动留存快照）`,
              'good'
            );
            if (mode === 'overwrite') {
              await renderPersona();
            }
            if (typeof refreshMeta === 'function') refreshMeta();
          } catch (err) {
            pCardStatus.className = 'status bad';
            pCardStatus.textContent = '导入失败：' + err;
          } finally {
            pCardConfirm.disabled = false;
          }
        };
      }

      try {
        const d = await (await fetch('/api/persona')).json();
        pText.value = d.text || '';
        savedText = pText.value;
        hasOwn = Boolean(d.has_own);
        syncEditorState();
        try {
          const s = await (await fetch('/api/sessions')).json();
          pSess.innerHTML = (s.items || []).map((item) =>
            `<option value="${escapeHtml(item.key)}">` +
            `${escapeHtml(item.title || prettyKey(item.key))}</option>`
          ).join('');
          pSess.value = d.session_key;
        } catch (_) {
          pSess.innerHTML = `<option value="${escapeHtml(d.session_key)}">` +
            `${escapeHtml(d.session_title || prettyKey(d.session_key))}</option>`;
        }
      } catch (err) {
        pBadge.textContent = '读取失败';
        pStatus('读不到人设：' + err, 'bad');
      }

      // 「当前对话」切换：换对话 = 换人设（顺带把主界面也切过去）
      pSess.onchange = async (e) => {
        const key = e.target.value;
        e.target.disabled = true;
        try {
          const resp = await fetch('/api/sessions/switch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          await loadHistory();
          refreshMeta();
          requestChatBottom();
          renderPersona();
        } catch (err) {
          e.target.disabled = false;
          pStatus('切换失败：' + err.message, 'bad');
        }
      };

      const CAT_DEFS = [
        { id: 'all', label: '全部' },
        { id: 'memory', label: '记忆与对话' },
        { id: 'web', label: '联网与媒体' },
        { id: 'doc', label: '文档与文件' },
        { id: 'desktop', label: '电脑与应用' },
        { id: 'game', label: '游戏自动化' },
        { id: 'other', label: '其他' },
      ];
      function toolCategoryOf(name) {
        const s = String(name || '');
        if (/^(search_memory|get_time|memory|note|bond|recall|profile)/i.test(s)) return 'memory';
        if (/^(web_|fetch_|watch_|search_|browse)/i.test(s)) return 'web';
        if (/^(write_doc|check_doc|inspect_template|doc_|file_|read_|write_|export_)/i.test(s)) return 'doc';
        if (/^(app_|open_|close_|window_|screen|desktop|pet_|clipboard|system_|hotkey|launch)/i.test(s)) return 'desktop';
        if (/^(m7a_|maa_|game_|emu_|adb_|phone_|tap|swipe|press_|power_)/i.test(s)) return 'game';
        return 'other';
      }
      function cleanToolText(text) {
        return String(text || '')
          .replace(/\*\*([^*]+)\*\*/g, '$1')
          .replace(/`([^`]+)`/g, '$1')
          .trim();
      }

      const toolBox = document.getElementById('pTools');
      const toolCountBadge = document.getElementById('pToolCount');
      const toolsCountEl = document.getElementById('pToolsCount');
      const toolSearch = document.getElementById('pToolSearch');
      const toolCats = document.getElementById('pToolCats');
      let allTools = [];
      let activeCat = 'all';

      function renderToolGrid() {
        const q = (toolSearch.value || '').trim().toLowerCase();
        const filtered = allTools.filter((tool) => {
          if (activeCat !== 'all' && tool._cat !== activeCat) return false;
          if (!q) return true;
          if (tool._haystack.includes(q)) return true;
          return false;
        });
        toolsCountEl.textContent = q || activeCat !== 'all'
          ? `显示 ${filtered.length} / ${allTools.length} 个工具`
          : `共 ${allTools.length} 个工具`;

        if (!filtered.length) {
          toolBox.innerHTML = '<div class="tool-empty">没有匹配的工具</div>';
          return;
        }

        toolBox.innerHTML = filtered.map((tool) => {
          const entries = Object.entries(tool.parameters || {});
          const pCount = entries.length;
          const cleanDesc = cleanToolText(tool.description);
          const expandable = pCount > 0 || cleanDesc.length > 52;
          const paramsHtml = pCount
            ? '<div class="tool-params">' + entries.map(([k, v]) =>
                '<div class="tool-param-row">' +
                  `<span class="tool-param-key">${escapeHtml(k)}</span>` +
                  `<span class="tool-param-val">${escapeHtml(cleanToolText(v) || '无额外说明')}</span>` +
                '</div>'
              ).join('') + '</div>'
            : '';
          return `<div class="tool-item" data-expandable="${expandable ? '1' : '0'}">` +
            '<div class="tool-head">' +
              `<div class="tool-name">${escapeHtml(tool.name)}</div>` +
              `<span class="tool-pcount">${pCount ? pCount + ' 个参数' : '无参数'}</span>` +
            '</div>' +
            `<div class="tool-desc">${escapeHtml(cleanDesc)}</div>` +
            paramsHtml +
            (expandable ? '<div class="tool-more">展开详情</div>' : '') +
          '</div>';
        }).join('');

        toolBox.querySelectorAll('.tool-item[data-expandable="1"]').forEach((card) => {
          card.addEventListener('click', () => {
            const open = card.classList.toggle('is-open');
            const more = card.querySelector('.tool-more');
            if (more) more.textContent = open ? '收起' : '展开详情';
          });
        });
      }

      function renderToolCats() {
        const present = new Set(allTools.map((t) => t._cat));
        const cats = CAT_DEFS.filter((c) => c.id === 'all' || present.has(c.id));
        toolCats.innerHTML = cats.map((c) =>
          `<button type="button" class="ps-cat${activeCat === c.id ? ' on' : ''}" data-cat="${c.id}">${c.label}</button>`
        ).join('');
        toolCats.querySelectorAll('.ps-cat').forEach((btn) => {
          btn.addEventListener('click', () => {
            activeCat = btn.dataset.cat;
            renderToolCats();
            renderToolGrid();
          });
        });
      }

      toolSearch.addEventListener('input', renderToolGrid);

      try {
        const t = await (await fetch('/api/tools')).json();
        allTools = (t.tools || []).map((tool) => {
          const paramText = Object.entries(tool.parameters || {})
            .map(([k, v]) => k + ' ' + cleanToolText(v)).join(' ');
          return Object.assign({}, tool, {
            _cat: toolCategoryOf(tool.name),
            _haystack: (tool.name + ' ' + cleanToolText(tool.description) + ' ' + paramText).toLowerCase(),
          });
        });
        const count = typeof t.count === 'number' ? t.count : allTools.length;
        toolCountBadge.textContent = String(count);
        renderToolCats();
        renderToolGrid();
      } catch (err) {
        toolsCountEl.textContent = '读取失败';
        toolBox.textContent = '读不到工具表：' + err;
      }

      pSave.onclick = async () => {
        const nextText = pText.value;
        pStatus('保存中…');
        try {
          const resp = await fetch('/api/persona', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: nextText }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            pStatus(data.error || `保存失败（${resp.status}）`, 'bad');
            return;
          }
          savedText = nextText;
          hasOwn = true;
          syncEditorState();
          refreshMeta();
          window.VeyraFeatures.feedback.saved(pSave);
          pStatus('已保存并生效', 'good');
        } catch (err) {
          pStatus('保存失败：' + err, 'bad');
        }
      };
      pReset.onclick = async () => {
        const yes = await confirmDialog('让这个会话回到全局人设？（会删掉它自己那份文件，全局那份不动）');
        if (!yes) return;
        pStatus('恢复中…');
        try {
          const resp = await fetch('/api/persona', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reset: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) { pStatus(data.error || '恢复失败', 'bad'); return; }
          const fresh = await (await fetch('/api/persona')).json();
          pText.value = fresh.text || '';
          savedText = pText.value;
          hasOwn = Boolean(fresh.has_own);
          syncEditorState();
          refreshMeta();
          pStatus('已恢复为全局默认', 'good');
        } catch (err) {
          pStatus('恢复失败：' + err, 'bad');
        }
      };
      pGlobal.onclick = async () => {
        const yes = await confirmDialog(
          '把框里这份设成「全局默认」？\n\n以后新建的会话都从它开始；当前会话自己那份不受影响。'
        );
        if (!yes) return;
        pStatus('保存中…');
        try {
          const resp = await fetch('/api/persona', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: pText.value, global: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) { pStatus(data.error || '保存失败', 'bad'); return; }
          pStatus('已设为全局默认', 'good');
        } catch (err) {
          pStatus('保存失败：' + err, 'bad');
        }
      };
    }

    return renderPersona;
  };
})();
