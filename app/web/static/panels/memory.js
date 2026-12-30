// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.memory = function (ctx) {
    const { panelEl, confirmDialog, escapeHtml, prettyKey } = ctx;
    let noteRequest = 0;

    // —— 记忆面板：对话记忆 / 文件与版本 / 策略与调试 ——
    async function renderMemory(noteTarget = null) {
      const requestId = ++noteRequest;
      // 重画整块面板时重置档案状态，避免再次打开记忆面板时卡在骨架屏
      profileKey = '';
      profileBusy = false;
      panelEl.innerHTML =
        '<h2>记忆</h2>' +
        '<div class="mm-stats" id="mMeta">读取中…</div>' +
        '<div id="mPaneSession" role="tabpanel" aria-labelledby="mTab-session">' +
          '<div class="form-card mm-card">' +
            '<div class="mm-sess-bar">' +
              '<label class="ps-sess-wrap"><span>当前查看对话</span><select id="mPick" title="选一个对话，看它的记忆"></select></label>' +
              '<span class="mm-pill" id="mBodyHint">读取中…</span>' +
            '</div>' +
            '<div class="mm-search-row">' +
              '<input type="text" id="mQ" class="mm-search-input" placeholder="搜索全部对话与记忆笔记关键词…" />' +
              '<button type="button" class="primary" id="mGo">搜索</button>' +
              '<button type="button" id="mQClear" hidden>清空</button>' +
            '</div>' +
            '<div class="mem-body mm-results" id="mResults"></div>' +
          '</div>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>长期档案</h3><span class="mm-pill" id="mProfHint"></span></div>' +
              '<div class="mm-card-actions">' +
                '<button type="button" id="mProfAdd">新增一条</button>' +
                '<button type="button" class="primary" id="mProfSave" data-feedback="save">保存</button>' +
              '</div>' +
            '</div>' +
            '<div class="mm-status-line"><span class="status" id="mProfStatus"></span></div>' +
            '<div class="mem-list" id="mProfList"><div class="mm-skel" aria-label="读取中"><i></i><i></i><i></i></div></div>' +
            '<p class="mm-note">每轮自动带入系统提示，不会被摘要压缩覆盖；钉住的条目模型不会自动改写。</p>' +
          '</div>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>当前摘要</h3><span class="mm-pill" id="mSumEditHint"></span></div>' +
            '</div>' +
            '<textarea id="mSumEditText" class="note-editor mm-sum-editor" spellcheck="false" placeholder="读取中…"></textarea>' +
            '<div class="mm-card-foot">' +
              '<button type="button" class="primary" id="mSumEditSave" data-feedback="save">保存摘要</button>' +
              '<span class="status" id="mSumEditStatus"></span>' +
            '</div>' +
            '<p class="mm-note">摘要会在下一次归档压缩时作为底稿重写；想长期留住的内容请写入上面的长期档案。</p>' +
          '</div>' +
          '<div class="form-card mm-card mm-fold-card">' +
            '<details class="mm-fold" id="mBodyFold">' +
              '<summary><span>对话内容记录</span><span class="mm-fold-tip">点击展开查看最近对话与已归档记录</span></summary>' +
              '<div class="mem-body" id="mBody"></div>' +
            '</details>' +
          '</div>' +
        '</div>' +
        '<div id="mPaneKb" role="tabpanel" aria-labelledby="mTab-kb" hidden>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>挂载本地文件夹</h3><span class="mm-pill" id="kbScopePill">只读索引</span></div>' +
            '</div>' +
            '<div class="form-grid">' +
              '<label>知识库名称<input type="text" id="kbName" placeholder="例如：我的 Obsidian 笔记" autocomplete="off" /></label>' +
              '<label>作用域<select id="kbScope"><option value="global">全局（所有人格共用）</option></select></label>' +
              '<label class="span-2">本地文件夹路径<input type="text" id="kbPath" placeholder="例如：D:/Notes/Obsidian" autocomplete="off" spellcheck="false" /></label>' +
            '</div>' +
            '<div class="mm-card-foot">' +
              '<button type="button" class="primary" id="kbAdd">挂载并索引</button>' +
              '<span class="status" id="kbAddStatus"></span>' +
            '</div>' +
            '<p class="mm-note">只读索引 .md / .txt / .docx / .doc / .xlsx / .pdf 等文档，绝不改动原文件；自动跳过 .git / .obsidian / node_modules 与系统敏感目录。</p>' +
          '</div>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>已挂载知识库</h3><span class="mm-pill" id="kbCountHint">读取中…</span></div>' +
              '<div class="mm-card-actions">' +
                '<button type="button" id="kbRefresh">刷新</button>' +
              '</div>' +
            '</div>' +
            '<div class="mem-list" id="kbList"><p class="muted">读取中…</p></div>' +
          '</div>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>试搜知识库</h3><span class="mm-pill">FTS5 / 混合检索</span></div>' +
            '</div>' +
            '<div class="mm-search-row">' +
              '<input type="text" id="kbTestQ" class="mm-search-input" placeholder="输入关键词或问题，实时预览命中切片与出处…" />' +
              '<select id="kbTestTarget" style="max-width:160px"><option value="">全部知识库</option></select>' +
              '<button type="button" class="primary" id="kbTestGo">试搜</button>' +
            '</div>' +
            '<div class="mm-status-line"><span class="status" id="kbTestStatus"></span></div>' +
            '<div class="mem-body mm-results" id="kbTestOut"></div>' +
          '</div>' +
        '</div>' +
        '<div id="mPaneFiles" role="tabpanel" aria-labelledby="mTab-files" hidden>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>记忆文件</h3><span class="mm-pill" id="mNoteHint"></span></div>' +
              '<div class="mm-card-actions">' +
                '<button type="button" id="mNoteNew">新建</button>' +
                '<button type="button" id="mNoteExport">导出当前对话</button>' +
              '</div>' +
            '</div>' +
            '<div class="mem-list mm-note-list" id="mNotes"></div>' +
            '<div class="mm-note-bar">' +
              '<input type="text" id="mNoteName" class="mm-note-name" placeholder="文件名（新建或选中上方文件）" />' +
              '<button type="button" class="primary" id="mNoteSave" data-feedback="save">保存</button>' +
              '<button type="button" class="danger" id="mNoteDelete">删除</button>' +
              '<span class="status" id="mNoteStatus"></span>' +
            '</div>' +
            '<textarea id="mNoteText" class="note-editor" spellcheck="false" placeholder="新建或点选上方文件开始编辑……"></textarea>' +
            '<p class="mm-note">手写笔记会在对话中自动参与检索注入；导出的会话笔记按人格隔离。</p>' +
          '</div>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>版本历史</h3><span class="mm-pill" id="mSnapHint"></span></div>' +
              '<div class="mm-card-actions">' +
                '<button type="button" class="primary" id="mSnapNow">立即存档</button>' +
              '</div>' +
            '</div>' +
            '<div class="mm-status-line"><span class="status" id="mSnapStatus"></span></div>' +
            '<div class="mem-list" id="mVersions"><p class="muted">读取中…</p></div>' +
          '</div>' +
        '</div>' +
        '<div id="mPanePolicy" role="tabpanel" aria-labelledby="mTab-policy" hidden>' +
          '<div class="form-card mm-card">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>记忆注入预览</h3><span class="mm-pill" id="mPrevKey">跟随当前聊天</span></div>' +
            '</div>' +
            '<div class="mm-search-row">' +
              '<input type="text" id="mPrevText" class="mm-search-input" placeholder="输入一句模拟消息，例如：上次那家餐厅叫什么" />' +
              '<button type="button" class="primary" id="mPrevGo">预览注入</button>' +
            '</div>' +
            '<div class="mm-status-line"><span class="status" id="mPrevStatus"></span></div>' +
            '<div class="mem-body mm-prev-out" id="mPrevOut"></div>' +
            '<p class="mm-note">只读调试工具，不会改动档案或写入聊天记录；预览作用于当前聊天窗口的人格。</p>' +
          '</div>' +
          '<div class="form-card mm-card mm-fold-card">' +
            '<details class="mm-fold" id="mAdvFold">' +
              '<summary><span>高级记忆参数与摘要 API</span><span class="mm-fold-tip">默认已调优，需要微调归档阈值或独立摘要接口时展开</span></summary>' +
              '<div class="mm-fold-body">' +
                '<div class="mm-card-head">' +
                  '<div class="mm-card-title"><h3>归档与上下文</h3><span class="mm-pill" id="mArchHint"></span></div>' +
                '</div>' +
                '<div class="form-grid">' +
                  '<label>每 N 条消息压一次摘要<input type="number" id="mEvery" min="2" max="1000" step="1" /></label>' +
                  '<label>摘要字数上限（字）<input type="number" id="mSummaryChars" min="80" max="8000" step="50" /></label>' +
                '</div>' +
                '<div class="mm-card-foot">' +
                  '<button type="button" class="primary" id="mEverySave" data-feedback="save">保存归档设置</button>' +
                  '<span class="status" id="mEveryStatus"></span>' +
                '</div>' +
                '<p class="mm-note">攒够指定条数后把旧消息压成摘要并保留最近一半，修改后立即生效。</p>' +
                '<div class="mm-sub-section">' +
                  '<h4 class="mm-sub-title">上下文保险丝</h4>' +
                  '<div class="form-grid">' +
                    '<label>每轮最多带入（轮）<input type="number" id="mRounds" min="1" max="10000" step="10" /></label>' +
                    '<label>历史字数上限<input type="number" id="mChars" min="0" max="1000000" step="1000" /></label>' +
                  '</div>' +
                  '<div class="mm-card-foot">' +
                    '<button type="button" id="mFuseSave" data-feedback="save">保存保险丝</button>' +
                    '<span class="status" id="mFuseStatus"></span>' +
                  '</div>' +
                '</div>' +
                '<div class="mm-sub-section">' +
                  '<div class="mm-card-head">' +
                    '<div class="mm-card-title"><h3>摘要专用 API</h3><span class="mm-pill" id="mSumHint"></span></div>' +
                  '</div>' +
                  '<div class="form-grid">' +
                    '<label>接口地址<input type="text" id="mSumBase" placeholder="留空则复用主聊天接口" autocomplete="off" spellcheck="false" /></label>' +
                    '<label>模型名称<input type="text" id="mSumModel" placeholder="留空则复用主聊天模型" autocomplete="off" spellcheck="false" /></label>' +
                    '<label class="span-2">API Key<input type="password" id="mSumKey" placeholder="sk-..." autocomplete="off" /></label>' +
                  '</div>' +
                  '<div class="mm-card-foot">' +
                    '<button type="button" class="primary" id="mSumSave" data-feedback="save">保存</button>' +
                    '<button type="button" id="mSumTest">测试摘要 API</button>' +
                    '<span class="status" id="mSumStatus"></span>' +
                  '</div>' +
                '</div>' +
              '</div>' +
            '</details>' +
          '</div>' +
        '</div>';

      // 二级页签统一挂到顶栏居中的 #panelSubtabs，与「外观」「设置」同一套样式与滑动胶囊。
      // app.js 的 renderSubtabs 在离开记忆面板时会清空或按 data-group 重建这条栏。
      const M_TABS = [
        { id: 'session', label: '对话记忆', pane: 'mPaneSession' },
        { id: 'kb', label: '知识库', pane: 'mPaneKb' },
        { id: 'files', label: '文件与版本', pane: 'mPaneFiles' },
        { id: 'policy', label: '策略与调试', pane: 'mPanePolicy' },
      ];
      const subtabsBar = document.getElementById('panelSubtabs');
      let mTabBtns = [];
      if (subtabsBar) {
        subtabsBar.hidden = false;
        subtabsBar.innerHTML =
          '<div class="vp-subtabs" data-group="memory" role="tablist" aria-label="记忆分类">' +
          M_TABS.map((t, i) =>
            '<button type="button" id="mTab-' + t.id + '" data-tab="' + t.id + '" role="tab"' +
            ' aria-controls="' + t.pane + '" aria-selected="' + (i === 0 ? 'true' : 'false') + '"' +
            (i === 0 ? ' class="active"' : '') + '>' + t.label + '</button>'
          ).join('') +
          '</div>';
        mTabBtns = Array.from(subtabsBar.querySelectorAll('button[data-tab]'));
      }
      const mPanes = {
        session: document.getElementById('mPaneSession'),
        kb: document.getElementById('mPaneKb'),
        files: document.getElementById('mPaneFiles'),
        policy: document.getElementById('mPanePolicy'),
      };
      function showTab(target) {
        mTabBtns.forEach((b) => {
          const on = b.dataset.tab === target;
          b.classList.toggle('active', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        Object.entries(mPanes).forEach(([k, el]) => {
          if (el) el.hidden = k !== target;
        });
        if (target === 'kb') loadKbs();
      }
      mTabBtns.forEach(btn => btn.addEventListener('click', () => showTab(btn.dataset.tab)));
      if (noteTarget) {
        showTab('files');
        document.getElementById('mNoteStatus').textContent = '正在定位笔记…';
      }
      const stillHere = () => !panelEl.hidden && panelEl.contains(mPanes.files);

      // —— 知识库面板事件 ——
      let kbPollTimer = null;
      const clearKbPoll = () => {
        if (kbPollTimer) {
          clearTimeout(kbPollTimer);
          kbPollTimer = null;
        }
      };

      const kbAddBtn = document.getElementById('kbAdd');
      const kbAddStatus = document.getElementById('kbAddStatus');
      if (kbAddBtn) {
        kbAddBtn.onclick = async () => {
          const name = (document.getElementById('kbName').value || '').trim();
          const path = (document.getElementById('kbPath').value || '').trim();
          const scope = (document.getElementById('kbScope').value || 'global').trim();
          if (!path) {
            kbAddStatus.className = 'status err';
            kbAddStatus.textContent = '请先填写本地文件夹路径';
            return;
          }
          kbAddBtn.disabled = true;
          kbAddStatus.className = 'status';
          kbAddStatus.textContent = '校验目录并开始索引…';
          try {
            const resp = await fetch('/api/kb', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ name, path, scope, enabled: true }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              kbAddStatus.className = 'status err';
              kbAddStatus.textContent = data.error || '挂载失败';
              return;
            }
            document.getElementById('kbName').value = '';
            document.getElementById('kbPath').value = '';
            kbAddStatus.className = 'status ok';
            kbAddStatus.textContent = '已挂载，正在后台建立索引…';
            renderKbView(data);
          } catch (err) {
            kbAddStatus.className = 'status err';
            kbAddStatus.textContent = '挂载失败：' + err;
          } finally {
            kbAddBtn.disabled = false;
          }
        };
      }

      const kbRefreshBtn = document.getElementById('kbRefresh');
      if (kbRefreshBtn) kbRefreshBtn.onclick = () => loadKbs();

      const kbTestQ = document.getElementById('kbTestQ');
      const kbTestGo = document.getElementById('kbTestGo');
      const runKbSearch = async () => {
        const query = (kbTestQ.value || '').trim();
        const kb = (document.getElementById('kbTestTarget').value || '').trim();
        const status = document.getElementById('kbTestStatus');
        const out = document.getElementById('kbTestOut');
        if (!query) {
          out.innerHTML = '';
          status.textContent = '';
          return;
        }
        status.className = 'status';
        status.textContent = '检索中…';
        out.innerHTML = '';
        try {
          const resp = await fetch('/api/kb/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query, kb, limit: 5 }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || !data.ok) {
            status.className = 'status err';
            status.textContent = data.error || '检索失败';
            return;
          }
          const hits = data.hits || [];
          status.className = 'status ok';
          status.textContent = hits.length ? `命中 ${hits.length} 条切片` : '没有命中相关内容';
          if (!hits.length) {
            out.innerHTML = '<p class="muted">没有找到匹配切片，请确认对应知识库已启用且完成同步。</p>';
            return;
          }
          out.innerHTML = hits.map((h, i) => {
            const loc = `${h.kb_name || h.kb_id} / ${h.rel_path}` + (h.heading ? ` § ${h.heading}` : '');
            const meta = `chunk #${h.chunk_index} · score ${h.score}` + (h.semantic_sim ? ` · sim ${h.semantic_sim}` : '') + ` · ${h.match_type || 'fts'}`;
            return (
              `<div class="mem-turn assistant">` +
                `<div class="mem-role">${i + 1}. ${escapeHtml(loc)} <span class="mem-tag">${escapeHtml(meta)}</span></div>` +
                `<div class="mem-text">${escapeHtml(h.content || '')}</div>` +
              `</div>`
            );
          }).join('');
        } catch (err) {
          status.className = 'status err';
          status.textContent = '检索失败：' + err;
        }
      };
      if (kbTestGo) kbTestGo.onclick = runKbSearch;
      if (kbTestQ) {
        kbTestQ.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') { e.preventDefault(); runKbSearch(); }
        });
      }

      function renderKbView(data) {
        const listEl = document.getElementById('kbList');
        const hintEl = document.getElementById('kbCountHint');
        const scopeSel = document.getElementById('kbScope');
        const targetSel = document.getElementById('kbTestTarget');
        if (!listEl) {
          clearKbPoll();
          return;
        }
        const activeScope = data.active_scope || 'web:main';
        if (scopeSel) {
          const prev = scopeSel.value || 'global';
          scopeSel.innerHTML =
            '<option value="global">全局（所有人格共用）</option>' +
            `<option value="${escapeHtml(activeScope)}">仅当前人格（${escapeHtml(prettyKey ? prettyKey(activeScope) : activeScope)}）</option>`;
          scopeSel.value = prev === activeScope ? activeScope : 'global';
        }
        const bases = data.bases || [];
        if (targetSel) {
          const prevT = targetSel.value || '';
          targetSel.innerHTML = '<option value="">全部知识库</option>' +
            bases.map((b) => `<option value="${escapeHtml(b.id)}">${escapeHtml(b.name || b.id)}</option>`).join('');
          targetSel.value = bases.some((b) => b.id === prevT) ? prevT : '';
        }
        if (hintEl) {
          const enabledN = bases.filter((b) => b.enabled).length;
          hintEl.textContent = bases.length ? `${enabledN}/${bases.length} 个已启用` : '尚未挂载';
        }
        if (!bases.length) {
          listEl.innerHTML = '<p class="muted">还没有挂载本地知识库。在上方填入 Obsidian 或文档目录即可开始只读索引。</p>';
          clearKbPoll();
          return;
        }
        listEl.innerHTML = '';
        let anySyncing = false;
        bases.forEach((b) => {
          const sync = b.sync || {};
          const isSyncing = sync.state === 'syncing';
          if (isSyncing) anySyncing = true;
          const badge = !b.enabled
            ? '已停用'
            : isSyncing
              ? `同步中（已扫描 ${sync.scanned || 0}）`
              : sync.state === 'error'
                ? `同步失败：${sync.error || '未知错误'}`
                : '就绪';
          const lastAt = sync.finished_at
            ? new Date(sync.finished_at * 1000).toLocaleString('zh-CN', { hour12: false })
            : (b.updated_at ? new Date(b.updated_at * 1000).toLocaleString('zh-CN', { hour12: false }) : '未同步');
          const scopeLabel = b.scope === 'global' ? '全局' : (prettyKey ? prettyKey(b.scope) : b.scope);
          const vecNote = b.vec_count > 0 ? ` · 向量 ${b.vec_count}/${b.chunk_count}` : '';

          const row = document.createElement('div');
          row.className = 'version-row';
          row.innerHTML =
            '<div class="vhead">' +
              `<b>${escapeHtml(b.name || b.id)}</b>` +
              `<span class="mem-tag">${escapeHtml(scopeLabel)}</span> ` +
              `<span class="mem-tag">${escapeHtml(badge)}</span>` +
            '</div>' +
            `<div class="vnote">${escapeHtml(b.path || '')}<br>` +
              `${b.file_count || 0} 个文件 · ${b.chunk_count || 0} 个切片${escapeHtml(vecNote)} · 最近更新 ${escapeHtml(lastAt)}</div>` +
            '<div class="vactions">' +
              `<button type="button" data-act="sync"${isSyncing ? ' disabled' : ''}>立即同步</button>` +
              `<button type="button" data-act="rebuild"${isSyncing ? ' disabled' : ''}>全量重建</button>` +
              `<button type="button" data-act="toggle">${b.enabled ? '停用' : '启用'}</button>` +
              '<button type="button" class="danger" data-act="remove">移除</button>' +
            '</div>';

          row.querySelector('[data-act="sync"]').onclick = async () => {
            await fetch(`/api/kb/${encodeURIComponent(b.id)}/sync`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ rebuild: false }),
            });
            loadKbs();
          };
          row.querySelector('[data-act="rebuild"]').onclick = async () => {
            await fetch(`/api/kb/${encodeURIComponent(b.id)}/sync`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ rebuild: true }),
            });
            loadKbs();
          };
          row.querySelector('[data-act="toggle"]').onclick = async () => {
            await fetch(`/api/kb/${encodeURIComponent(b.id)}/toggle`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ enabled: !b.enabled }),
            });
            loadKbs();
          };
          row.querySelector('[data-act="remove"]').onclick = async () => {
            const ok = await confirmDialog(`移除知识库「${b.name || b.id}」？\n\n只会清理本地检索索引，绝不会删除你磁盘上的原文件。`);
            if (!ok) return;
            await fetch(`/api/kb/${encodeURIComponent(b.id)}`, { method: 'DELETE' });
            loadKbs();
          };
          listEl.appendChild(row);
        });

        clearKbPoll();
        if (anySyncing && document.getElementById('kbList')) {
          kbPollTimer = setTimeout(() => loadKbs(), 1500);
        }
      }

      async function loadKbs() {
        try {
          const resp = await fetch('/api/kb');
          const data = await resp.json().catch(() => ({}));
          if (data && data.ok) renderKbView(data);
        } catch (err) {
          const listEl = document.getElementById('kbList');
          if (listEl) listEl.innerHTML = `<p class="muted">读取知识库失败：${escapeHtml(String(err))}</p>`;
        }
      }

      const mQ = document.getElementById('mQ');
      const mQClear = document.getElementById('mQClear');
      const mResults = document.getElementById('mResults');
      const syncClearBtn = () => {
        if (mQClear) mQClear.hidden = !(mQ.value.trim() || (mResults && mResults.innerHTML.trim()));
      };
      const go = async () => {
        await searchMemory();
        syncClearBtn();
      };
      document.getElementById('mGo').onclick = go;
      mQ.addEventListener('input', syncClearBtn);
      mQ.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); go(); }
      });
      if (mQClear) {
        mQClear.onclick = () => {
          mQ.value = '';
          mResults.innerHTML = '';
          syncClearBtn();
          mQ.focus();
        };
      }

      // —— 摘要 API 与归档上下文（一次请求读完配置）——
      const sumBase = document.getElementById('mSumBase');
      const sumModel = document.getElementById('mSumModel');
      const sumKey = document.getElementById('mSumKey');
      const sumStatus = document.getElementById('mSumStatus');
      const everyEl = document.getElementById('mEvery');
      const everyStatus = document.getElementById('mEveryStatus');
      const charsEl = document.getElementById('mSummaryChars');
      const paintSumKey = (cfgView) => {
        sumKey.placeholder = cfgView.has_summary_key ? cfgView.summary_api_key : 'sk-...';
      };
      try {
        const mcfg = await (await fetch('/api/config')).json();
        if (!stillHere()) return;
        sumBase.value = mcfg.summary_base_url || '';
        sumModel.value = mcfg.summary_model || '';
        paintSumKey(mcfg);
        const hint = document.getElementById('mSumHint');
        if (hint) {
          hint.textContent = mcfg.summary_base_url
            ? `副 API · ${mcfg.summary_model || mcfg.model}`
            : '用聊天那套';
        }
        everyEl.value = mcfg.memory_summary_every || 20;
        charsEl.value = mcfg.summary_max_chars || 400;
        document.getElementById('mRounds').value = mcfg.max_history_turns;
        document.getElementById('mChars').value = mcfg.history_char_budget;
        const archHint = document.getElementById('mArchHint');
        if (archHint) archHint.textContent = `每 ${mcfg.memory_summary_every || 20} 条`;
      } catch (_) { /* 读不到就手填 */ }

      const everyButton = document.getElementById('mEverySave');
      everyButton.onclick = async () => {
        const el = everyStatus;
        const value = Math.min(1000, Math.max(2, Number(everyEl.value) || 20));
        const chars = Math.min(8000, Math.max(80, Number(charsEl.value) || 400));
        el.className = 'status';
        el.textContent = '保存中…';
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              memory_summary_every: value,
              summary_max_chars: chars,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `保存失败（${resp.status}）`;
            return;
          }
          everyEl.value = value;
          charsEl.value = chars;
          el.className = 'status good';
          window.VeyraFeatures.feedback.saved(everyButton);
          el.textContent = `已保存：每 ${value} 条压一次，摘要 ≤ ${chars} 字`;
          const archHint = document.getElementById('mArchHint');
          if (archHint) archHint.textContent = `每 ${value} 条`;
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '保存失败：' + err;
        }
      };

      const fuseButton = document.getElementById('mFuseSave');
      fuseButton.onclick = async () => {
        const el = document.getElementById('mFuseStatus');
        el.className = 'status';
        el.textContent = '保存中…';
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              max_history_turns: document.getElementById('mRounds').value,
              history_char_budget: document.getElementById('mChars').value,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `保存失败（${resp.status}）`;
            return;
          }
          el.className = 'status good';
          window.VeyraFeatures.feedback.saved(fuseButton);
          el.textContent = '已保存';
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '保存失败：' + err;
        }
      };

      const sumButton = document.getElementById('mSumSave');
      sumButton.onclick = async () => {
        sumStatus.className = 'status';
        sumStatus.textContent = '保存中…';
        const payload = {
          summary_base_url: sumBase.value.trim(),
          summary_model: sumModel.value.trim(),
        };
        const typed = sumKey.value.trim();
        if (typed) payload.summary_api_key = typed;
        try {
          const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            sumStatus.className = 'status bad';
            sumStatus.textContent = data.error || '保存失败';
            return;
          }
          window.VeyraFeatures.feedback.saved(sumButton);
          sumKey.value = '';
          paintSumKey(data.config || {});
          sumStatus.className = 'status good';
          const view = data.config || {};
          sumStatus.textContent = view.summary_base_url
            ? '已保存，摘要走副 API'
            : '已保存，摘要用聊天那套';
          const hint = document.getElementById('mSumHint');
          if (hint) {
            hint.textContent = view.summary_base_url
              ? `副 API · ${view.summary_model || view.model}`
              : '用聊天那套';
          }
        } catch (err) {
          sumStatus.className = 'status bad';
          sumStatus.textContent = '保存失败：' + err;
        }
      };

      document.getElementById('mSumTest').onclick = async () => {
        sumStatus.className = 'status';
        sumStatus.textContent = '测试中…（用已保存的配置）';
        try {
          const resp = await fetch('/api/memory/summary-test', { method: 'POST' });
          const data = await resp.json().catch(() => ({}));
          if (!data.ok) {
            sumStatus.className = 'status bad';
            sumStatus.textContent = data.error || '测试失败';
            return;
          }
          sumStatus.className = 'status good';
          sumStatus.textContent = `${data.via} · ${data.model} · ${data.chars} 字：${data.preview}`;
        } catch (err) {
          sumStatus.className = 'status bad';
          sumStatus.textContent = '测试失败：' + err;
        }
      };

      await Promise.all([loadNotes(), loadVersions()]);
      if (!stillHere()) return;

      document.getElementById('mSnapNow').onclick = async () => {
        const status = document.getElementById('mSnapStatus');
        status.className = 'status'; status.textContent = '存档中…';
        try {
          const data = await (await fetch('/api/versions/snapshot', { method: 'POST' })).json();
          status.className = 'status ' + (data.saved ? 'good' : '');
          status.textContent = data.saved ? '已存一份' : '和上次一样，没变化就不存了';
          loadVersions();
        } catch (err) {
          status.className = 'status bad'; status.textContent = '存档失败：' + err;
        }
      };

      const noteButton = document.getElementById('mNoteSave');
      noteButton.onclick = async () => {
        const status = document.getElementById('mNoteStatus');
        const name = document.getElementById('mNoteName').value.trim();
        if (!name) { status.className = 'status bad'; status.textContent = '先填个文件名'; return; }
        status.className = 'status'; status.textContent = '保存中…';
        try {
          const resp = await fetch('/api/memory/note', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, text: document.getElementById('mNoteText').value }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) { status.className = 'status bad'; status.textContent = data.error || '保存失败'; return; }
          window.VeyraFeatures.feedback.saved(noteButton);
          status.className = 'status good'; status.textContent = '已保存';
          loadNotes();
        } catch (err) { status.className = 'status bad'; status.textContent = '保存失败：' + err; }
      };
      document.getElementById('mNoteNew').onclick = () => {
        noteRequest++;
        document.getElementById('mNoteName').value = '';
        document.getElementById('mNoteText').value = '';
        document.getElementById('mNoteStatus').textContent = '新建：填名字后保存';
      };
      document.getElementById('mNoteDelete').onclick = async () => {
        const status = document.getElementById('mNoteStatus');
        const name = document.getElementById('mNoteName').value.trim();
        if (!name) { status.className = 'status bad'; status.textContent = '先选中一个文件'; return; }
        if (!(await confirmDialog(`删除记忆文件「${name}」？`))) return;
        const resp = await fetch('/api/memory/note', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ delete: true, name }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) { status.className = 'status bad'; status.textContent = data.error || '删除失败'; return; }
        document.getElementById('mNoteName').value = '';
        document.getElementById('mNoteText').value = '';
        status.className = 'status good'; status.textContent = '已删除';
        loadNotes();
      };
      let activeSessionKey = 'web:main';
      document.getElementById('mNoteExport').onclick = async () => {
        const status = document.getElementById('mNoteStatus');
        status.className = 'status'; status.textContent = '导出中…';
        try {
          const resp = await fetch('/api/memory/export', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key: activeSessionKey || 'web:main', limit: 200 }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) { status.className = 'status bad'; status.textContent = data.error || '导出失败'; return; }
          status.className = 'status good';
          status.textContent = `已导出：${data.note.name}.md（${data.note.chars} 字）`;
          loadNotes();
          loadNote(data.note.name);
        } catch (err) { status.className = 'status bad'; status.textContent = '导出失败：' + err; }
      };

      const noteLoad = noteTarget && requestId === noteRequest && !mPanes.files.hidden
        ? loadNote('随手记', noteTarget) : null;
      const paintSessions = async (keepKey) => {
        const d = await (await fetch('/api/memory')).json();
        if (!stillHere()) return;
        const metaEl = document.getElementById('mMeta');
        if (metaEl) {
          metaEl.innerHTML =
            `<span class="mm-stat">${d.sessions.length} 个会话</span>` +
            `<span class="mm-stat">共 ${d.total_turns} 轮</span>` +
            (d.architecture ? `<span class="mm-path" title="${escapeHtml(d.architecture)}">${escapeHtml(d.architecture)}</span>` : '');
        }
        const activeItem = (d.sessions || []).find((s) => s.active);
        activeSessionKey = (activeItem && activeItem.key) || d.active_key || 'web:main';
        const pick = document.getElementById('mPick');
        const prevKey = document.getElementById('mPrevKey');
        if (prevKey) {
          const prevTitle = (activeItem && (activeItem.title || prettyKey(activeItem.key))) || prettyKey(d.active_key) || '?';
          prevKey.textContent = `当前聊天：${prevTitle}`;
        }
        pick.innerHTML = (d.sessions || []).map((s) => {
          const title = escapeHtml(s.title || prettyKey(s.key));
          return `<option value="${escapeHtml(s.key)}" data-title="${title}">` +
            `${title}${s.active ? '（当前）' : ''}</option>`;
        }).join('');
        const known = new Set((d.sessions || []).map((s) => s.key));
        const target = keepKey && known.has(keepKey)
          ? keepKey
          : ((d.sessions || []).find((s) => s.active) || (d.sessions || [])[0] || {}).key || '';
        if (target) {
          pick.value = target;
          loadMemory(target, null);
        }
      };
      // —— 注入预览：不发消息也能看这句话会带出什么 ——
      const runPreview = async () => {
        const text = document.getElementById('mPrevText').value.trim();
        const status = document.getElementById('mPrevStatus');
        const out = document.getElementById('mPrevOut');
        if (!text) {
          out.innerHTML = '<p class="muted">先写一句话</p>';
          return;
        }
        status.className = 'status';
        status.textContent = '算中…（要调一次小模型，一两秒）';
        out.innerHTML = '';
        try {
          const d = await (await fetch('/api/memory/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text }),
          })).json();
          if (d.error) throw new Error(d.error);
          status.className = 'status good';
          status.textContent = `注入 ${d.chars} 字`;
          out.innerHTML =
            `<div class="mem-turn"><div class="mem-role">长期档案</div><div class="mem-text">` +
            (d.profile ? escapeHtml(d.profile) : '（没有命中：只给常驻项，或者这个人格还没有档案）') +
            `</div></div>` +
            `<div class="mem-turn"><div class="mem-role">翻旧账</div><div class="mem-text">` +
            (d.recall ? escapeHtml(d.recall) : '（没触发，或者翻不到）') +
            `</div></div>`;
        } catch (err) {
          status.className = 'status bad';
          status.textContent = '失败：' + err;
        }
      };
      document.getElementById('mPrevGo').onclick = runPreview;
      document.getElementById('mPrevText').addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); runPreview(); }
      });

      document.getElementById('mPick').onchange = (e) => loadMemory(e.target.value, null);

      // —— 长期档案：编辑 / 钉住 / 删除（按人格）——
      const profStatus = () => document.getElementById('mProfStatus');
      document.getElementById('mProfAdd').onclick = () => {
        const box = document.getElementById('mProfList');
        if (box.querySelector('p.muted')) box.innerHTML = '';
        box.append(profileRow(null));
        const status = profStatus();
        status.className = 'status';
        status.textContent = '有新条目（未保存）';
      };
      const profileButton = document.getElementById('mProfSave');
      profileButton.onclick = () => saveProfileItems(profileButton);

      const mSumArea = document.getElementById('mSumEditText');
      if (mSumArea) mSumArea.addEventListener('input', () => fitSummaryEditor(mSumArea));
      // —— 改摘要（会被下次压缩重写，所以只算"可改"）——
      const summaryButton = document.getElementById('mSumEditSave');
      summaryButton.onclick = async () => {
        const status = document.getElementById('mSumEditStatus');
        const area = document.getElementById('mSumEditText');
        status.className = 'status';
        status.textContent = '保存中…';
        try {
          const resp = await fetch('/api/memory/summary', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key: area.dataset.key || undefined, text: area.value }),
          });
          const data = await resp.json();
          if (data.error) throw new Error(data.error);
          status.className = 'status good';
          window.VeyraFeatures.feedback.saved(summaryButton);
          status.textContent = `已保存 ${data.chars} 字`;
          if (area.dataset.key) loadMemory(area.dataset.key, null);
        } catch (err) {
          status.className = 'status bad';
          status.textContent = '保存失败：' + err;
        }
      };
      try {
        await Promise.all([paintSessions(null), noteLoad]);
      } catch (err) {
        if (stillHere()) document.getElementById('mMeta').textContent = '读不到记忆：' + err;
      }
    }

    // —— 长期档案：一条一行（槽位 / 文本 / 钉住 / 删除）——
    const PROFILE_SLOTS = ['关系', '偏好', '约定', '进行中'];
    let profileKey = '';

    function profileRow(item) {
      const row = document.createElement('div');
      row.className = 'prof-row';
      const slot = document.createElement('select');
      slot.className = 'prof-slot';
      PROFILE_SLOTS.forEach((name) => {
        const opt = document.createElement('option');
        opt.value = name;
        opt.textContent = name;
        if (name === (item && item.slot)) opt.selected = true;
        slot.append(opt);
      });
      const text = document.createElement('input');
      text.className = 'prof-text';
      text.type = 'text';
      text.maxLength = 60;
      text.spellcheck = false;
      text.placeholder = '一句话，比如：怕冷，喜欢热水泡脚';
      text.value = (item && item.text) || '';
      const pin = document.createElement('label');
      pin.className = 'prof-pin';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'prof-pinned';
      box.checked = Boolean(item && item.pinned);
      pin.append(box, document.createTextNode(' 钉住'));
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'prof-del';
      del.textContent = '删除';
      // 点了就删并立刻落盘（不再要求再点「保存」）
      del.onclick = () => {
        row.remove();
        void saveProfileItems();
      };
      const dirty = () => {
        const status = document.getElementById('mProfStatus');
        if (status) {
          status.className = 'status';
          status.textContent = '有改动（未保存）';
        }
      };
      text.addEventListener('input', dirty);
      slot.addEventListener('change', dirty);
      // 钉住是个开关，点一下就该生效（和删除同理：一格开关没有"改一半"的状态，
      // 让用户再点保存只会制造"以为改了"的错觉 —— 2026-11-19 的教训）
      box.addEventListener('change', () => {
        void saveProfileItems();
      });
      row.append(slot, text, pin, del);
      return row;
    }

    // 渲染中途不许保存：`loadProfile` 是一条条 append 的，要是重画到一半
    // 触发了保存，collect 只会拿到已经追加的那几行 —— 2026-11-19 档案从 4 条
    // 掉到 1 条，怀疑就是这个竞态（也可能是手动删除，但先堵上这条路）。
    let profileBusy = false;

    async function loadProfile(key) {
      const box = document.getElementById('mProfList');
      if (!box) return;
      profileKey = key || '';
      profileBusy = true;
      box.innerHTML = '<p class="muted">读取中…</p>';
      try {
        const d = await (await fetch(
          '/api/memory/profile?key=' + encodeURIComponent(profileKey)
        )).json();
        const items = d.items || [];
        const hint = document.getElementById('mProfHint');
        if (hint) hint.textContent = `${items.length} 条`;
        box.innerHTML = items.length ? '' : '<p class="muted">这个人格还没有档案条目</p>';
        items.forEach((item) => box.append(profileRow(item)));
      } catch (err) {
        box.innerHTML = '<p class="muted">读不到档案：' + err + '</p>';
      } finally {
        profileBusy = false;
      }
    }

    function collectProfile() {
      return Array.from(document.querySelectorAll('#mProfList .prof-row'))
        .map((row) => ({
          slot: row.querySelector('.prof-slot').value,
          text: row.querySelector('.prof-text').value.trim(),
          pinned: row.querySelector('.prof-pinned').checked,
        }))
        .filter((item) => item.text);
    }

    // 保存档案（「保存」按钮和「删除」都用它——删除必须立刻落盘，
    // 2026-11-19 用户点了删除以为删了，其实还得再点保存，错数据就留在档案里了）
    async function saveProfileItems(profileButton) {
      const status = document.getElementById('mProfStatus');
      if (!status) return;
      if (profileBusy) {
        status.className = 'status';
        status.textContent = '正在读取，稍等一下再保存';
        return;
      }
      status.className = 'status';
      status.textContent = '保存中…';
      try {
        const resp = await fetch('/api/memory/profile', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ key: profileKey || undefined, items: collectProfile() }),
        });
        const data = await resp.json();
        if (data.error) throw new Error(data.error);
        status.className = 'status good';
        window.VeyraFeatures.feedback.saved(profileButton);
        status.textContent = `已保存 ${data.items.length} 条`;
        profileKey = data.key || profileKey;
        loadProfile(profileKey);
      } catch (err) {
        status.className = 'status bad';
        status.textContent = '保存失败：' + err;
      }
    }

    function fitSummaryEditor(area) {
      if (!area) return;
      area.style.height = 'auto';
      area.style.height = Math.min(320, Math.max(120, area.scrollHeight + 4)) + 'px';
    }

    function paintSummaryEditor(key, text) {
      const area = document.getElementById('mSumEditText');
      if (!area) return;
      area.value = text || '';
      area.dataset.key = key || '';
      fitSummaryEditor(area);
      const hint = document.getElementById('mSumEditHint');
      if (hint) hint.textContent = `${(text || '').length} 字`;
    }

    // 切会话时把记忆面板下拉里的「（当前）」挪过去（2026-11-19：以前写死 web:main，
    // 标签永远贴在 veyra 后面）。只改选项文字，不动档案编辑区。
    function refreshMemoryActive(activeKey) {
      const pick = document.getElementById('mPick');
      if (!pick || !activeKey) return;
      Array.from(pick.options).forEach((opt) => {
        const base = opt.dataset.title || opt.textContent.replace('（当前）', '');
        opt.dataset.title = base;
        opt.textContent = opt.value === activeKey ? `${base}（当前）` : base;
      });
      const prevKey = document.getElementById('mPrevKey');
      if (prevKey) {
        const activeOpt = Array.from(pick.options).find((o) => o.value === activeKey);
        const label = activeOpt ? (activeOpt.dataset.title || prettyKey(activeKey)) : prettyKey(activeKey);
        prevKey.textContent = `当前聊天：${label}`;
      }
    }

    async function loadMemory(key, node) {
      document.querySelectorAll('.mem-item').forEach((el) => el.classList.remove('active'));
      if (node) node.classList.add('active');
      const body = document.getElementById('mBody');
      body.innerHTML = '<p class="muted">读取中…</p>';
      try {
        const d = await (await fetch('/api/memory/session?key=' + encodeURIComponent(key))).json();
        if (d.error) { body.innerHTML = `<p class="muted">${d.error}</p>`; return; }
        // 折叠标题上只留一行摘要：多少轮、摘要多长、归档多少（内容展开才看，别一进来就刷屏）
        const hint = document.getElementById('mBodyHint');
        if (hint) {
          const parts = [`${d.turns_total} 轮`];
          if (d.summary) parts.push(`摘要 ${String(d.summary).length} 字`);
          if (d.archived_turns) parts.push(`已归档 ${d.archived_turns} 条`);
          else if (d.archived) parts.push(`归档 ${d.archived} 批`);
          hint.textContent = parts.join(' · ');
        }
        const turns = (d.turns || []).map((t) =>
          `<div class="mem-turn ${t.role}${t.archived ? ' archived' : ''}"><div class="mem-role">${t.role === 'user' ? '你' : '她'}${t.archived ? ' · 已归档' : ''}</div>` +
          `<div class="mem-text">${escapeHtml(t.text)}</div></div>`).join('');
        body.innerHTML =
          (d.summary ? `<div class="mem-turn"><div class="mem-role">摘要</div><div class="mem-text">${escapeHtml(d.summary)}</div></div>` : '') +
          `<p class="muted">${d.turns_total} 轮（显示最近 ${d.turns.length} 轮）` +
          (d.archived_turns ? '　已归档 ' + d.archived_turns + ' 条' : '') +
          (d.archived ? '　归档 ' + d.archived + ' 批' : '') + `</p>` +
          turns;
        paintSummaryEditor(key, d.summary || '');
        // 只在切换会话或仍停在骨架屏时重画档案，免得"改了一半切去改摘要"把未保存的编辑冲掉
        if (profileKey !== key || document.querySelector('#mProfList .mm-skel')) loadProfile(key);
      } catch (err) {
        body.innerHTML = `<p class="muted">读取失败：${err}</p>`;
      }
    }

    async function loadNotes() {
      const box = document.getElementById('mNotes');
      if (!box) return;
      try {
        const d = await (await fetch('/api/memory/notes')).json();
        const hint = document.getElementById('mNoteHint');
        if (!d.items || !d.items.length) {
          if (hint) hint.textContent = '';
          box.innerHTML = '<p class="muted">还没有记忆文件</p>';
          return;
        }
        if (hint) hint.textContent = `${d.items.length} 个`;
        box.innerHTML = '';
        d.items.forEach((n) => {
          const item = document.createElement('div');
          item.className = 'mem-item';
          const when = n.updated_at ? new Date(n.updated_at * 1000).toLocaleString() : '—';
          item.innerHTML =
            `<span class="key">${escapeHtml(n.title)}</span>` +
            `<span class="meta">${escapeHtml(n.name)}.md · ${n.chars} 字<br>${when}</span>`;
          item.onclick = () => loadNote(n.name);
          box.appendChild(item);
        });
      } catch (err) {
        box.innerHTML = '<p class="muted">读不到笔记：' + err + '</p>';
      }
    }

    // —— 版本历史：看、存、回滚 ——
    async function loadVersions() {
      const box = document.getElementById('mVersions');
      if (!box) return;
      try {
        const d = await (await fetch('/api/versions?limit=20')).json();
        const items = d.snapshots || [];
        const hint = document.getElementById('mSnapHint');
        if (!items.length) {
          if (hint) hint.textContent = '';
          box.innerHTML = '<p class="muted">还没有版本</p>';
          return;
        }
        if (hint) hint.textContent = `${items.length} 个快照`;
        box.innerHTML = '';
        items.forEach((snap) => {
          const when = new Date(snap.ts * 1000).toLocaleString();
          const changed = (snap.changes || [])
            .map((c) => `<span class="mem-tag">${c.path.split('/').pop()} ${c.state === 'added' ? '新增' : c.state === 'removed' ? '删除' : '改'}</span>`)
            .join(' ');
          const row = document.createElement('div');
          row.className = 'version-row';
          row.innerHTML =
            '<div class="vhead">' +
            `<b>${escapeHtml(snap.label || snap.reason)}</b>` +
            `<span>${when}</span>` +
            '</div>' +
            `<div class="vnote">${snap.files} 个文件` +
            `${snap.changed_count > (snap.changes || []).length ? `　本次改动 ${snap.changed_count} 处` : ''}` +
            `${changed ? `<br>${changed}` : ''}</div>` +
            (snap.reason === 'before-restore'
              ? ''
              : '<div class="vactions"><button class="rollback" data-restore="1">回滚到这版</button></div>');
          const btn = row.querySelector('button[data-restore]');
          if (btn) {
            btn.onclick = async (event) => {
              event.stopPropagation();
              const ok = await confirmDialog(
                `把人设、笔记、会话回到 ${when} 那一份？\n\n只覆盖那一份里有的文件，之后新加的不动；回滚前会先给现在存一份。`
              );
              if (!ok) return;
              btn.disabled = true;
              btn.textContent = '回滚中…';
              try {
                const resp = await fetch('/api/versions/restore', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ id: snap.id }),
                });
                const data = await resp.json().catch(() => ({}));
                if (!resp.ok || data.error) {
                  btn.textContent = data.error || '回滚失败';
                  return;
                }
                btn.textContent = `已写回 ${data.restored.length} 个文件`;
                loadNotes();
                loadVersions();
              } catch (err) {
                btn.textContent = '回滚失败：' + err;
              }
            };
          }
          box.appendChild(row);
        });
      } catch (err) {
        box.innerHTML = '<p class="muted">读不到版本历史：' + err + '</p>';
      }
    }

    // 随手记逐条追加。使用写入回执的本地时刻和原文，避免后续追加后跳到最后一条。
    function locateEntry(value, target) {
      const headers = Array.from(value.matchAll(/^- (\d{4}-\d\d-\d\d \d\d:\d\d)：/gm));
      const matches = [];
      for (const [index, match] of headers.entries()) {
        const stamp = match[1];
        if (target.stamp && stamp.slice(5) !== target.stamp) continue;
        const start = match.index + match[0].length;
        const entry = value.slice(start, headers[index + 1]?.index).trimEnd();
        // 旧聊天记录里的工具参数最长 800 字，只在被截断时允许按前缀定位。
        if (target.clipped ? entry.startsWith(target.text) : entry === target.text) {
          matches.push({ start, end: start + entry.length, stamp });
        }
      }
      if (matches.length === 1) return matches[0];
      const year = new Date(target.at * 1000).getFullYear();
      const sameYear = matches.filter(m => m.stamp.startsWith(year + '-'));
      return sameYear.length === 1 ? sameYear[0] : null;
    }

    function selectEntry(editor, range) {
      // 用同宽文本框测量自动换行后的高度，长笔记也能直接看到选区开头。
      const measure = document.createElement('textarea');
      measure.className = editor.className;
      measure.style.cssText = `position:absolute;visibility:hidden;height:0;min-height:0;width:${editor.offsetWidth}px;`;
      measure.value = editor.value.slice(0, range.start);
      editor.parentElement.appendChild(measure);
      const top = measure.scrollHeight;
      measure.remove();
      editor.focus({ preventScroll: true });
      editor.setSelectionRange(range.start, range.end, 'backward');
      editor.scrollTop = Math.max(0, top - editor.clientHeight / 3);
    }

    async function loadNote(name, target = null) {
      const id = ++noteRequest;
      const editor = document.getElementById('mNoteText');
      const status = document.getElementById('mNoteStatus');
      const current = () => id === noteRequest && !panelEl.hidden && panelEl.contains(editor);
      try {
        const d = await (await fetch('/api/memory/note?name=' + encodeURIComponent(name))).json();
        if (!current()) return;
        if (d.error || typeof d.text !== 'string') throw new Error(d.error || '读取笔记失败');
        document.getElementById('mNoteName').value = d.name;
        editor.value = d.text;
        status.className = 'status';
        status.textContent = `${d.chars} 字`;
        if (!target || document.getElementById('mPaneFiles').hidden) return;
        const range = locateEntry(editor.value, target);
        if (range) {
          selectEntry(editor, range);
          status.textContent = `已定位到 ${range.stamp} 的笔记`;
        } else {
          status.textContent = '已打开随手记，无法唯一定位原文，内容可能已修改或删除。';
        }
        editor.scrollIntoView({ block: 'center' });
      } catch (err) {
        if (!current()) return;
        status.className = 'status bad';
        status.textContent = err.message;
        if (target) status.scrollIntoView({ block: 'center' });
      }
    }

    async function searchMemory() {
      const q = document.getElementById('mQ').value.trim();
      const box = document.getElementById('mResults');
      if (!q) { box.innerHTML = ''; return; }
      box.innerHTML = '<p class="muted">搜索中…</p>';
      try {
        const d = await (await fetch('/api/memory/search?q=' + encodeURIComponent(q))).json();
        if (!d.results.length) { box.innerHTML = `<p class="muted">没有命中（扫描 ${d.scanned_turns} 轮）</p>`; return; }
        box.innerHTML = `<p class="muted">命中 ${d.results.length} 条（扫描 ${d.scanned_turns} 轮）</p>` +
          d.results.map((r) =>
            `<div class="mem-turn ${r.role}"><div class="mem-role">${r.source} · ${r.key}</div>` +
            `<div class="mem-text">${escapeHtml(r.text)}</div></div>`).join('');
      } catch (err) {
        box.innerHTML = `<p class="muted">搜索失败：${err}</p>`;
      }
    }

    // 纯函数抽到 ui-utils.js（浏览器和 node 共用，node 侧有单测）

    return { render: renderMemory, refreshActive: refreshMemoryActive };
  };
})();
