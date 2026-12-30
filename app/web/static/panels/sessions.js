// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.sessions = function (ctx) {
    const { panelEl, state, confirmDialog, escapeHtml, loadHistory, prettyKey, refreshMeta, setPanel, requestChatBottom } = ctx;

    // 会话改名：行内编辑（回车 / 失焦保存，Esc 取消）。两个列表共用。
    function inlineRename(row, key, current, after) {
      if (row.querySelector('.rename-input')) return;
      const titleEl = row.querySelector('.sess-title');
      if (!titleEl) return;
      const input = document.createElement('input');
      input.className = 'rename-input';
      input.value = current || '';
      input.placeholder = '给这个会话起个名字';
      input.maxLength = 40;
      titleEl.replaceWith(input);
      input.focus();
      input.select();
      let done = false;
      const finish = async (save) => {
        if (done) return;
        done = true;
        const value = input.value.trim();
        const span = document.createElement('span');
        span.className = 'sess-title';
        span.textContent = value || prettyKey(key);
        input.replaceWith(span);
        if (!save || value === (current || '')) return;
        try {
          const resp = await fetch('/api/sessions/rename', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key, title: value }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          if (after) await after();
        } catch (err) {
          span.textContent = current || prettyKey(key);
          span.classList.add('rename-failed');
          span.title = '改名失败：' + err.message;
        }
      };
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        if (e.key === 'Escape') { e.preventDefault(); finish(false); }
      });
      input.addEventListener('blur', () => finish(true));
    }

    async function renderSessions() {
      panelEl.innerHTML =
        '<div class="sess-head">' +
          '<h2>会话</h2>' +
          '<div class="sess-head-right">' +
            '<span class="status" id="sStatus"></span>' +
            '<button type="button" class="primary" id="sNew">新建会话</button>' +
          '</div>' +
        '</div>' +
        '<div class="form-card new-sess sess-new-card" id="sNewBox" hidden>' +
          '<input type="text" id="sNewName" maxlength="40" placeholder="给这段会话起个名字" />' +
          '<textarea id="sNewPersona" rows="3" spellcheck="false" placeholder="人设（留空则沿用全局默认）"></textarea>' +
          '<div class="sess-new-actions">' +
            '<button type="button" class="primary" id="sNewGo">确定</button>' +
            '<button type="button" id="sNewCancel">取消</button>' +
          '</div>' +
        '</div>' +
        '<div id="sList"><p class="muted">读取中…</p></div>';
      const status = document.getElementById('sStatus');
      const createSession = async (title, persona) => {
        status.className = 'status';
        status.textContent = '新建中…';
        try {
          const resp = await fetch('/api/sessions/new', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title, persona }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          await loadHistory();
          refreshMeta();
          setPanel('chat');
        } catch (err) {
          status.className = 'status bad';
          status.textContent = err.message;
        }
      };
      const newBox = document.getElementById('sNewBox');
      const newName = document.getElementById('sNewName');
      const newPersona = document.getElementById('sNewPersona');
      document.getElementById('sNew').onclick = () => {
        newBox.hidden = !newBox.hidden;
        if (!newBox.hidden) {
          newName.value = '';
          newPersona.value = '';
          newName.focus();
        }
      };
      document.getElementById('sNewCancel').onclick = () => {
        newBox.hidden = true;
      };
      newName.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); createSession(newName.value.trim(), newPersona.value); }
        if (e.key === 'Escape') { e.preventDefault(); newBox.hidden = true; }
      });
      document.getElementById('sNewGo').onclick = () => createSession(newName.value.trim(), newPersona.value);

      const EDIT_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>';
      const TRASH_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>';

      const list = document.getElementById('sList');
      try {
        const d = await (await fetch('/api/sessions')).json();
        if (!Array.isArray(d?.items)) throw new Error(d?.error || '会话列表暂时不可用，请稍后重试');
        if (!d.items.length) {
          list.innerHTML = '<p class="muted">还没有会话。点「新建会话」选择人格，开始第一段对话。</p>';
          return;
        }
        let pro = null;
        try { pro = await (await fetch('/api/proactive')).json(); } catch (_) { pro = null; }
        const proactiveOn = (key) => {
          if (!pro || !pro.enabled) return false;
          const map = pro.sessions || {};
          // 没单独打开过的会话算关：打开一个 ≠ 全开
          return !!map[key];
        };
        if (list !== document.getElementById('sList')) return;
        list.innerHTML = '';
        d.items.forEach((item) => {
          const row = document.createElement('div');
          row.className = 'form-card sess-card' + (item.active ? ' is-active' : '');
          const displayName = item.title || prettyKey(item.key);
          const when = item.updated_at ? new Date(item.updated_at * 1000).toLocaleString() : '—';

          const avatarWrap = document.createElement('div');
          avatarWrap.className = 'sess-avatar';
          const avatarImg = document.createElement('img');
          avatarImg.alt = '';
          avatarImg.src = '/avatar.png?key=' + encodeURIComponent(item.key) + (state.avatarStamp ? '&t=' + state.avatarStamp : '');
          avatarImg.onerror = () => {
            const fb = document.createElement('span');
            fb.className = 'sess-avatar-fb';
            fb.textContent = String(displayName || '?').slice(0, 1).toUpperCase();
            avatarWrap.replaceChildren(fb);
          };
          avatarWrap.append(avatarImg);

          const info = document.createElement('div');
          info.className = 'sess-info';
          info.innerHTML =
            '<div class="sess-title-row">' +
              `<span class="sess-title" title="会话标识：${escapeHtml(item.key)}">${escapeHtml(displayName)}</span>` +
              (item.active ? '<span class="mem-tag on">当前</span>' : '') +
              (item.unread ? `<span class="mem-tag on">未读 ${item.unread}</span>` : '') +
              (item.imported ? '<span class="mem-tag">导入</span>' : '') +
            '</div>' +
            `<div class="sess-meta">${item.turns} 轮 · ${escapeHtml(when)}</div>`;

          const actions = document.createElement('div');
          actions.className = 'sess-actions';

          let switching = false;
          const switchToSession = async (btn) => {
            if (item.active || switching) return;
            switching = true;
            if (btn) btn.disabled = true;
            try {
              const resp = await fetch('/api/sessions/switch', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ key: item.key }),
              });
              const data = await resp.json().catch(() => ({}));
              if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
              await loadHistory();
              refreshMeta();
              requestChatBottom();
              setPanel('chat');
            } catch (err) {
              switching = false;
              if (btn) btn.disabled = false;
              status.className = 'status bad';
              status.textContent = err.message;
            }
          };

          if (!item.active) {
            row.onclick = (event) => {
              if (event.target.closest('button, input, textarea, select, a') || row.querySelector('.rename-input')) return;
              switchToSession(switchBtn);
            };
            var switchBtn = document.createElement('button');
            switchBtn.type = 'button';
            switchBtn.className = 'sess-switch-btn';
            switchBtn.textContent = '切换';
            switchBtn.onclick = (event) => {
              event.stopPropagation();
              switchToSession(switchBtn);
            };
            actions.append(switchBtn);
          }

          const renameBtn = document.createElement('button');
          renameBtn.type = 'button';
          renameBtn.className = 'sess-icon-btn';
          renameBtn.title = '改名';
          renameBtn.setAttribute('aria-label', '改名');
          renameBtn.innerHTML = EDIT_SVG;
          renameBtn.onclick = (event) => {
            event.stopPropagation();
            inlineRename(row, item.key, item.title || '', () => renderSessions());
          };
          actions.append(renameBtn);

          const proOn = proactiveOn(item.key);
          const proBtn = document.createElement('button');
          proBtn.type = 'button';
          proBtn.className = 'sess-pro-btn' + (proOn ? ' is-on' : '');
          proBtn.textContent = proOn ? '主动·开' : '主动·关';
          proBtn.title = '让她在这段会话里主动搭话（早晚问候 / 你太久没说话时）';
          proBtn.onclick = async (event) => {
            event.stopPropagation();
            proBtn.disabled = true;
            try {
              const resp = await fetch('/api/proactive', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ key: item.key, session: !proOn, view: item.key }),
              });
              const data = await resp.json().catch(() => ({}));
              if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
              status.className = 'status good';
              status.textContent = `${displayName}：主动消息已${data.session_enabled ? '打开' : '关闭'}`;
              await renderSessions();
            } catch (err) {
              proBtn.disabled = false;
              status.className = 'status bad';
              status.textContent = String(err.message || err);
            }
          };
          actions.append(proBtn);

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'sess-icon-btn is-danger';
          delBtn.title = '删除这段对话';
          delBtn.setAttribute('aria-label', '删除这段对话');
          delBtn.innerHTML = TRASH_SVG;
          delBtn.onclick = async (event) => {
            event.stopPropagation();
            const ok = await confirmDialog(
              `删除「${displayName}」？\n\n正文、摘要、归档，还有它自己那份人设，` +
              '都会一起删掉，删了找不回来。'
            );
            if (!ok) return;
            delBtn.disabled = true;
            try {
              const resp = await fetch('/api/sessions/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ key: item.key }),
              });
              const data = await resp.json().catch(() => ({}));
              if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
              await renderSessions();
            } catch (err) {
              delBtn.disabled = false;
              status.className = 'status bad';
              status.textContent = err.message;
            }
          };
          actions.append(delBtn);

          row.append(avatarWrap, info, actions);
          list.appendChild(row);
        });
      } catch (err) {
        list.innerHTML =
          '<p class="muted">读不到会话：' + escapeHtml(String(err)) + '</p>';
      }
    }

    return renderSessions;
  };
})();
