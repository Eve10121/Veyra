// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.games = function (ctx) {
    const { panelEl, escapeHtml } = ctx;

    // —— 游戏：游戏脚本扩展 + 一键停（共用 game-auto.lock，同一时间只跑一个）——
    let gamesTimer = null;

    function stopGamesPoll() {
      if (gamesTimer) { clearInterval(gamesTimer); gamesTimer = null; }
    }

    async function gamesRequest(url, body) {
      const opts = body === undefined ? {} : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      };
      const resp = await fetch(url, opts);
      return await resp.json().catch(() => ({}));
    }

    async function renderGames() {
      panelEl.innerHTML =
        '<div class="game-head">' +
          '<h2>游戏</h2>' +
          '<div class="game-head-right">' +
            '<span class="game-status-pill" id="gameMeta">读取中…</span>' +
            '<span id="gameStopAllSlot"></span>' +
          '</div>' +
        '</div>' +
        '<div id="gameList"><p class="muted">读取中…</p></div>';

      const list = document.getElementById('gameList');
      const meta = document.getElementById('gameMeta');
      const stopAllSlot = document.getElementById('gameStopAllSlot');

      async function paint() {
        let data;
        try {
          data = await gamesRequest('/api/games');
        } catch (err) {
          list.innerHTML = '<p class="muted">读不到游戏列表：' + escapeHtml(String(err)) + '</p>';
          return;
        }
        const items = data.items || [];
        meta.classList.toggle('is-running', Boolean(data.running));
        meta.textContent = data.running
          ? '正在跑：' + (data.holder || '未知') +
            (data.pid ? ' · pid ' + data.pid : '') +
            (data.started ? ' · ' + data.started : '')
          : '当前空闲，无运行中脚本';
        if (stopAllSlot) {
          stopAllSlot.innerHTML = '';
          if (data.running) {
            const all = document.createElement('button');
            all.type = 'button';
            all.id = 'gameStopAll';
            all.className = 'danger';
            all.textContent = '全部停止';
            all.onclick = async () => {
              all.disabled = true;
              const res = await gamesRequest('/api/games/stop', {});
              if (res && res.message) meta.textContent = res.message;
              await paint();
            };
            stopAllSlot.append(all);
          }
        }
        if (!items.length) {
          list.innerHTML = '<p class="muted">还没有游戏脚本。装一个 manifest 里写了 ' +
            '<code>game</code> 的扩展，这里就会出现。</p>';
          return;
        }
        list.innerHTML = '';
        // 重绘会把 <details> 的展开状态和没保存的输入一起冲掉，
        // 而这里每 2 秒重绘一次（刷新"正在跑"状态）——先记下哪些卡片的参数区是开着的
        const openConfig = new Set(
          Array.from(list.querySelectorAll('.game-card'))
            .filter((card) => card.querySelector('.game-config[open]'))
            .map((card) => card.dataset.name || ''),
        );
        items.forEach((item) => {
          const card = document.createElement('div');
          card.className = 'form-card game-card';
          card.dataset.name = item.name;
          const badge = item.error
            ? '<span class="status bad">' + escapeHtml(item.error) + '</span>'
            : item.running
              ? '<span class="status good">正在跑' + (item.pid ? ' · pid ' + item.pid : '') + '</span>'
              : '';

          // 上半：说明（可换行） + 运行态停止按钮或状态胶囊
          const top = document.createElement('div');
          top.className = 'game-top';
          const text = document.createElement('div');
          text.className = 'game-text';
          text.innerHTML =
            '<div class="ext-title-row">' +
              '<span class="ext-name">' + escapeHtml(item.name) + '</span>' +
              '<span class="mem-tag">' + escapeHtml(item.game) + '</span>' +
            '</div>' +
            '<div class="game-desc">' + escapeHtml(item.description || '') + '</div>' +
            '<div class="game-line">' +
              (badge ? badge + ' · ' : '') +
              '工具：' + escapeHtml((item.tools || []).join('、') || '—') +
            '</div>';

          // 没检测到本机安装：给官网链接，别让用户对着一排开关猜
          if (item.installed === false && item.homepage) {
            const hint = document.createElement('div');
            hint.className = 'game-install-hint';
            hint.append(document.createTextNode('未检测到安装：去 '));
            const link = document.createElement('a');
            link.href = item.homepage;
            link.target = '_blank';
            link.rel = 'noopener';
            link.textContent = item.name + ' 官网';
            hint.append(link);
            hint.append(document.createTextNode(' 下载安装，装好后到「扩展」页填写安装目录。'));
            text.append(hint);
          }

          top.append(text);
          if (item.running) {
            const stopBtn = document.createElement('button');
            stopBtn.type = 'button';
            stopBtn.className = 'danger';
            stopBtn.textContent = '停止运行';
            stopBtn.onclick = async () => {
              stopBtn.disabled = true;
              stopBtn.textContent = '停止中…';
              const res = await gamesRequest('/api/games/stop', { name: item.name });
              if (res && res.message) meta.textContent = res.message;
              await paint();
            };
            top.append(stopBtn);
          } else {
            const pill = document.createElement('span');
            pill.className = 'mm-pill';
            pill.textContent = item.enabled ? '空闲中' : '未启用';
            top.append(pill);
          }
          card.append(top);

          // 下半：功能开关（manifest 的 features），改完立刻重建 agent
          if (!item.error && (item.features || []).length) {
            const box = document.createElement('div');
            box.className = 'game-features';
            item.features.forEach((feat) => {
              const label = document.createElement('label');
              label.className = 'game-switch';
              if (feat.hint) label.title = feat.hint;
              const input = document.createElement('input');
              input.type = 'checkbox';
              input.checked = !!feat.value;
              input.onchange = async () => {
                input.disabled = true;
                try {
                  const resp = await fetch('/api/extensions/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                      name: item.name,
                      values: { [feat.key]: input.checked },
                    }),
                  });
                  const data = await resp.json().catch(() => ({}));
                  if (!resp.ok || data.error) {
                    throw new Error(data.error || ('保存失败（' + resp.status + '）'));
                  }
                } catch (err) {
                  input.checked = !input.checked;
                  meta.textContent = '没存上：' + String(err);
                } finally {
                  input.disabled = false;
                  await paint();
                }
              };
              label.append(input);
              label.append(document.createTextNode(feat.label || feat.key));
              box.append(label);
            });
            card.append(box);
          }

          // 下半之二：任务参数（manifest 里标了 game_panel 的配置项）。
          if (!item.error && (item.config || []).length) {
            const box = document.createElement('details');
            box.className = 'game-config';
            if (openConfig.has(item.name)) box.open = true;
            const summary = document.createElement('summary');
            summary.textContent = item.name === 'maa'
              ? '任务参数（留空跟随 MAA 设置）'
              : '任务参数（留空使用默认设置）';
            box.append(summary);
            const grid = document.createElement('div');
            grid.className = 'ext-config';
            const inputs = {};
            item.config.forEach((field) => {
              const label = document.createElement('label');
              if (field.hint) label.title = field.hint;
              label.append(document.createTextNode(field.label || field.key));
              const input = document.createElement('input');
              if (field.type === 'number') {
                input.type = 'number';
                input.value = field.value ?? '';
              } else if (field.type === 'bool') {
                input.type = 'checkbox';
                input.checked = !!field.value;
              } else {
                input.type = 'text';
                input.value = field.value ?? '';
              }
              inputs[field.key] = { input, type: field.type };
              label.append(input);
              grid.append(label);
            });
            const save = document.createElement('button');
            save.type = 'button';
            save.className = 'primary';
            save.textContent = '保存参数';
            save.onclick = async () => {
              const values = {};
              Object.entries(inputs).forEach(([key, { input, type }]) => {
                values[key] = type === 'bool' ? input.checked : input.value;
              });
              save.disabled = true;
              try {
                const resp = await fetch('/api/extensions/config', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ name: item.name, values }),
                });
                const data = await resp.json().catch(() => ({}));
                if (!resp.ok || data.error) {
                  throw new Error(data.error || ('保存失败（' + resp.status + '）'));
                }
                meta.textContent = '参数已保存';
                await paint();
              } catch (err) {
                meta.textContent = '没存上：' + String(err);
                save.disabled = false;
              }
            };
            grid.append(save);
            box.append(grid);
            card.append(box);
          }

          list.append(card);
        });
      }

      await paint();
      stopGamesPoll();
      // 参数区开着的时候不要自动重绘：会把没保存的输入冲掉，折叠也会被收回去
      gamesTimer = setInterval(() => {
        if (!list.querySelector('.game-config[open]')) paint();
      }, 2000);
    }

    // 一键安装：轮询 /api/extensions/install，把进度写在按钮旁边
    async function pollInstall(note, btn, name) {
      for (let i = 0; i < 3600; i += 1) {
        await new Promise((r) => setTimeout(r, 1000));
        let st = {};
        try {
          const data = await (await fetch('/api/extensions/install')).json();
          st = data.status || {};
        } catch (_) {
          continue;
        }
        if (st.name && st.name !== name) {
          note.textContent = '另一个安装任务在跑…';
          continue;
        }
        if (st.state === 'running') {
          note.textContent = st.message || '安装中…';
          continue;
        }
        if (st.state === 'done') {
          note.textContent = st.message || '装好了';
          btn.hidden = true;
          setTimeout(() => renderExtensions(), 1200);
          return;
        }
        if (st.state === 'error') {
          note.textContent = '安装失败：' + (st.message || '原因不明');
          btn.disabled = false;
          return;
        }
        note.textContent = '任务好像已经结束了，刷新面板看看';
        btn.disabled = false;
        return;
      }
      note.textContent = '等太久了，刷新面板看看进度';
      btn.disabled = false;
    }

    return { render: renderGames, stopPoll: stopGamesPoll };
  };
})();
