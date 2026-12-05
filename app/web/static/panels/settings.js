// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.settings = function (ctx) {
    const { panelEl, UIT, confirmDialog, escapeHtml, loadHistory, refreshMeta } = ctx;
    const fmtBytes = (value) => (UIT && UIT.fmtBytes ? UIT.fmtBytes(value) : String(value || 0));
    const fmtWhen = (ts) => (UIT && UIT.fmtWhen ? UIT.fmtWhen(ts) : String(ts || ''));

    async function renderSettings() {
      panelEl.innerHTML =
        '<h2>设置</h2>' +
        '<div class="cache-card">' +
          '<div class="cache-head">' +
            '<div>' +
              '<div class="cache-title">缓存</div>' +
              '<div class="cache-summary" id="cacheSummary">读取中…</div>' +
            '</div>' +
            '<button type="button" class="cache-toggle" id="cacheToggle" aria-expanded="false">清理</button>' +
          '</div>' +
          '<div class="cache-body" id="cacheBody" hidden>' +
            '<div class="cache-row">' +
              '<span class="cache-label">图片</span>' +
              '<span class="cache-meta" id="cacheImageMeta">—</span>' +
              '<button type="button" class="danger" id="cacheClearImages">删除</button>' +
            '</div>' +
            '<div class="cache-row">' +
              '<span class="cache-label">文字</span>' +
              '<span class="cache-meta" id="cacheTextMeta">—</span>' +
              '<button type="button" class="danger" id="cacheClearText">删除</button>' +
            '</div>' +
            '<div class="cache-row">' +
              '<span class="cache-label">语音</span>' +
              '<span class="cache-meta" id="cacheTtsMeta">—</span>' +
              '<button type="button" class="danger" id="cacheClearTts">删除</button>' +
            '</div>' +
            '<p class="cache-note">图片缓存清理聊天媒体文件；文字记录清理会删除全部会话、摘要和归档且不可撤销；' +
            '语音缓存为已合成音频，删除后下次朗读会重新生成。' +
            '人设、长期笔记和导入记忆会保留。</p>' +
            '<div class="cache-status-row"><span class="status" id="cacheStatus"></span></div>' +
          '</div>' +
        '</div>' +
        '<div class="cache-card">' +
          '<div class="cache-head">' +
            '<div>' +
              '<div class="cache-title">备份</div>' +
              '<div class="cache-summary" id="backupSummary">读取中…</div>' +
            '</div>' +
            '<button type="button" class="primary" id="backupNow">立即备份</button>' +
          '</div>' +
          '<div class="cache-body">' +
            '<div class="backup-pick-row">' +
              '<select id="backupPick"></select>' +
              '<button type="button" id="backupDownload">下载</button>' +
              '<button type="button" class="danger" id="backupRestore">恢复</button>' +
            '</div>' +
            '<p class="cache-note">备份包含记忆、人设、配置与扩展状态，不含 API Key、聊天图片和缓存。' +
            '恢复前会自动另存当前状态副本方便回退，恢复后需重启 Veyra 生效。</p>' +
            '<div class="cache-status-row"><span class="status" id="backupStatus"></span></div>' +
          '</div>' +
        '</div>' +
        '<div class="cache-card cache-paths-card">' +
          '<details class="mm-fold cache-paths">' +
            '<summary><span>存储位置</span><span class="mm-fold-tip">查看图片、文字与语音缓存目录</span></summary>' +
            '<div class="cache-paths-body"><p class="cache-path" id="cachePaths"></p></div>' +
          '</details>' +
        '</div>' +
        '<div class="cache-card">' +
          '<div class="cache-head">' +
            '<div>' +
              '<div class="cache-title">版本与更新</div>' +
              '<div class="cache-summary" id="updateSummary">当前版本读取中…</div>' +
            '</div>' +
            '<button type="button" class="cache-toggle" id="updateCheck">检查更新</button>' +
          '</div>' +
          '<div class="cache-body">' +
            '<p class="cache-note" id="updateNote">从 GitHub Releases 取最新版本号；有新版会给出下载链接。</p>' +
            '<div class="cache-status-row"><span class="status" id="updateStatus"></span></div>' +
          '</div>' +
        '</div>';

      const summary = document.getElementById('cacheSummary');
      const imageMeta = document.getElementById('cacheImageMeta');
      const textMeta = document.getElementById('cacheTextMeta');
      const ttsMeta = document.getElementById('cacheTtsMeta');
      const paths = document.getElementById('cachePaths');
      const status = document.getElementById('cacheStatus');
      const body = document.getElementById('cacheBody');
      const toggle = document.getElementById('cacheToggle');

      toggle.onclick = () => {
        const open = body.hidden;
        body.hidden = !open;
        toggle.textContent = open ? '收起' : '清理';
        toggle.setAttribute('aria-expanded', String(open));
      };

      async function refresh() {
        const resp = await fetch('/api/cache');
        if (!resp.ok) throw new Error(`读取失败（${resp.status}）`);
        const data = await resp.json();
        const images = data.images || {};
        const text = data.text || {};
        const tts = data.tts || {};
        summary.textContent = `图片 ${images.count || 0} 张 · 文字 ${text.sessions || 0} 段会话 · 语音 ${tts.count || 0} 句`;
        imageMeta.textContent = `${images.count || 0} 张 · ${fmtBytes(images.bytes)}`;
        textMeta.textContent = `${text.sessions || 0} 段会话 · 归档 ${text.archive || 0} · ${fmtBytes(text.bytes)}`;
        ttsMeta.textContent = `${tts.count || 0} 句 · ${fmtBytes(tts.bytes)}`;
        paths.textContent = '图片：' + (images.path || '—') +
          String.fromCharCode(10) + '文字：' +
          ((text.paths || []).join(' ; ') || '—') +
          String.fromCharCode(10) + '语音：' +
          ((tts.paths || []).join(' ; ') || '—');
      }

      async function clear(kind) {
        status.className = 'status';
        status.textContent = '清理中…';
        try {
          const resp = await fetch('/api/cache/clear', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kind }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          await refresh();
          if (kind !== 'tts') {
            await loadHistory();
            refreshMeta();
          }
          status.className = 'status good';
          status.textContent = kind === 'images'
            ? `已删 ${data.removed || 0} 张图片`
            : (kind === 'tts'
                ? `已删 ${(data.removed && data.removed.count) || 0} 句语音`
                : `已删 ${data.sessions_removed || 0} 段会话`);
        } catch (err) {
          status.className = 'status bad';
          status.textContent = String(err.message || err);
        }
      }

      document.getElementById('cacheClearImages').onclick = async () => {
        if (!(await confirmDialog('删除所有图片缓存？聊天文字、人设、笔记都不会动，但历史里的图片会消失。'))) return;
        await clear('images');
      };
      document.getElementById('cacheClearText').onclick = async () => {
        const ok = await confirmDialog(
          '删除所有会话的文字记录？包括摘要和归档，且不能撤销。' +
          String.fromCharCode(10) +
          '人设、长期笔记、导入记忆和图片缓存会保留。'
        );
        if (!ok) return;
        await clear('text');
      };
      document.getElementById('cacheClearTts').onclick = async () => {
        const ok = await confirmDialog(
          '删除合成过的语音缓存？聊天记录和人设都不会动，只是下次念同一句要重新合成一遍。'
        );
        if (!ok) return;
        await clear('tts');
      };

      // —— 备份 / 恢复（记忆、人设、配置、扩展状态；不含密钥和图片）——
      const backupSummary = document.getElementById('backupSummary');
      const backupPick = document.getElementById('backupPick');
      const backupStatus = document.getElementById('backupStatus');
      let backupItems = [];

      function renderBackup(payload) {
        backupItems = payload.items || [];
        const newest = payload.newest;
        backupSummary.textContent = newest
          ? `最近一份 ${fmtWhen(newest.ts)} · ${newest.mb} MB · 共 ${payload.count || 0} 份`
          : '还没有备份';
        if (!backupPick) return;
        if (!backupItems.length) {
          backupPick.innerHTML = '<option>还没有备份</option>';
          backupPick.disabled = true;
          return;
        }
        backupPick.disabled = false;
        const keep = backupPick.value;
        backupPick.innerHTML = backupItems.slice(0, 10).map((item) =>
          '<option value="' + escapeHtml(item.id) + '">' +
            escapeHtml(fmtWhen(item.ts)) + ' · ' + escapeHtml(String(item.mb)) + ' MB · ' +
            escapeHtml(item.reason || '') +
          '</option>'
        ).join('');
        if (backupItems.some((row) => row.id === keep)) backupPick.value = keep;
      }

      async function refreshBackup() {
        const resp = await fetch('/api/backup');
        if (!resp.ok) throw new Error(`读取备份失败（${resp.status}）`);
        renderBackup(await resp.json());
      }

      document.getElementById('backupNow').onclick = async () => {
        backupStatus.className = 'status';
        backupStatus.textContent = '备份中…';
        try {
          const resp = await fetch('/api/backup', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: 'manual' }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          renderBackup(data);
          const made = data.created;
          backupStatus.className = 'status good';
          backupStatus.textContent = made
            ? `已备份 ${made.name}（${made.mb} MB，${made.files || 0} 个文件）`
            : '已备份';
        } catch (err) {
          backupStatus.className = 'status bad';
          backupStatus.textContent = String(err.message || err);
        }
      };

      // 恢复之后的一键重启：先打 /api/restart，再盯着 /api/health 等它回来
      async function doRestart() {
        backupStatus.className = 'status';
        backupStatus.textContent = '正在重启，窗口会自动回来…';
        try {
          await fetch('/api/restart', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}',
          });
        } catch (_) { /* 服务可能已经退了，正常 */ }
        const started = Date.now();
        const timer = setInterval(async () => {
          try {
            const resp = await fetch('/api/health', { cache: 'no-store' });
            if (resp.ok) {
              clearInterval(timer);
              location.reload();
              return;
            }
          } catch (_) { /* 还没起来 */ }
          if (Date.now() - started > 60000) {
            clearInterval(timer);
            backupStatus.className = 'status bad';
            backupStatus.textContent = '重启超时了，手动双击 Veyra.exe';
          }
        }, 1000);
      }

      function offerRestart(text) {
        backupStatus.className = 'status good';
        backupStatus.textContent = text;
        if (document.getElementById('backupRestart')) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.id = 'backupRestart';
        btn.textContent = '立即重启';
        btn.style.marginLeft = '8px';
        btn.onclick = doRestart;
        backupStatus.parentElement.appendChild(btn);
      }

      // 下载：交给浏览器，后端带 Content-Disposition，默认存到下载目录
      document.getElementById('backupDownload').onclick = () => {
        const id = backupPick.value;
        if (!id || backupPick.disabled) return;
        backupStatus.className = 'status';
        backupStatus.textContent = '开始下载 ' + id + '.zip…';
        window.location.href = '/api/backup/download?id=' + encodeURIComponent(id);
      };

      document.getElementById('backupRestore').onclick = async () => {
        const id = backupPick.value;
        if (!id || backupPick.disabled) return;
        const item = backupItems.find((row) => row.id === id);
        const ok = await confirmDialog(
          '用这份备份覆盖现在的记忆、人设、配置和扩展状态？' +
          String.fromCharCode(10) +
          `（${item ? item.when : id}）` +
          String.fromCharCode(10) +
          '当前状态会先另存一份 before-restore，恢复完要重启 Veyra 才生效。'
        );
        if (!ok) return;
        backupStatus.className = 'status';
        backupStatus.textContent = '恢复中…';
        try {
          const resp = await fetch('/api/backup/restore', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) throw new Error(data.error || `失败（${resp.status}）`);
          renderBackup(data);
          offerRestart('已恢复 ' + (data.restored || 0) + ' 个文件' +
            ((data.dirs || []).length ? `（${data.dirs.join(' / ')}）` : '') +
            '，重启后生效');
        } catch (err) {
          backupStatus.className = 'status bad';
          backupStatus.textContent = String(err.message || err);
        }
      };

      try {
        await refreshBackup();
      } catch (err) {
        backupSummary.textContent = '读不到备份';
        if (backupPick) backupPick.innerHTML = '<option>读不到备份</option>';
      }

      try {
        await refresh();
      } catch (err) {
        summary.textContent = '读不到缓存';
        imageMeta.textContent = '—';
        textMeta.textContent = '—';
        paths.textContent = String(err.message || err);
      }

      // —— 版本与更新（跟 GitHub Releases 的最新 tag 比）——
      const updateSummary = document.getElementById('updateSummary');
      const updateNote = document.getElementById('updateNote');
      const updateStatus = document.getElementById('updateStatus');
      const updateCheck = document.getElementById('updateCheck');

      function paintVersion(data) {
        if (!data) return;
        if (data.current) updateSummary.textContent = `当前版本 v${data.current}`;
        if (data.has_update) {
          updateStatus.className = 'status';
          updateStatus.textContent = '';
          updateStatus.appendChild(document.createTextNode(`发现新版 v${data.latest}：`));
          const link = document.createElement('a');
          link.href = data.url || '#';
          link.target = '_blank';
          link.rel = 'noopener';
          link.textContent = '去 GitHub 下载';
          updateStatus.appendChild(link);
          if (data.published_at) updateNote.textContent = `最新发布：${String(data.published_at).slice(0, 10)}`;
        } else if (data.latest) {
          updateStatus.className = 'status good';
          updateStatus.textContent = `已是最新（v${data.latest}）`;
        }
      }

      async function checkUpdate() {
        updateCheck.disabled = true;
        updateStatus.className = 'status';
        updateStatus.textContent = '检查中…';
        try {
          const resp = await fetch('/api/app/update?refresh=1', { cache: 'no-store' });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || !data.ok) throw new Error(data.error || `失败（${resp.status}）`);
          paintVersion(data);
          if (!data.has_update) {
            updateStatus.className = 'status good';
            updateStatus.textContent = `已是最新（v${data.latest || data.current}）`;
          }
        } catch (err) {
          updateStatus.className = 'status bad';
          updateStatus.textContent = '检查失败：' + String(err.message || err);
        } finally {
          updateCheck.disabled = false;
        }
      }

      updateCheck.onclick = checkUpdate;
      // 打开设置时静默看一次（后端缓存 10 分钟，不会一直打 GitHub）
      fetch('/api/app/update', { cache: 'no-store' })
        .then((resp) => (resp.ok ? resp.json() : null))
        .then((data) => {
          if (data && data.ok) paintVersion(data);
        })
        .catch(() => {});
    }

    return renderSettings;
  };
})();
