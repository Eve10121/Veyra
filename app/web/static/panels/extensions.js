// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.extensions = function (ctx) {
    const { panelEl, escapeHtml } = ctx;

    // —— 扩展：给 agent 加工具（P4） ——
    // 「扩展」页每张卡片里设置区的展开状态（重绘后要保住，见 renderExtensions）
    const openExtConfig = new Set();

    async function renderExtensions() {
      panelEl.innerHTML =
        '<h2>扩展</h2>' +
        '<div class="ext-banner">启用扩展即允许它在本机运行代码，仅启用你信任的来源。</div>' +
        '<div id="extList"><p class="muted">读取中…</p></div>' +
        '<div class="form-card ext-foot-card">' +
          '<div class="ext-dir" id="extDir"></div>' +
          '<details class="ext-manifest-fold"><summary>查看 manifest 示例</summary>' +
            '<pre class="ext-example" id="extExample"></pre>' +
          '</details>' +
        '</div>';

      let data = null;
      try {
        data = await (await fetch('/api/extensions')).json();
      } catch (err) {
        document.getElementById('extList').innerHTML =
          '<p class="muted">读不到扩展：' + escapeHtml(String(err)) + '</p>';
        return;
      }
      document.getElementById('extDir').textContent = '扩展目录：' + data.dir;
      const example = document.getElementById('extExample');
      if (example && data.manifest_example) {
        example.textContent = JSON.stringify(data.manifest_example, null, 2);
      }
      const list = document.getElementById('extList');
      if (!data.items.length) {
        list.innerHTML = '<p class="muted">还没有扩展。把 examples\\extensions\\hello 复制到 data\\extensions\\ 试试。</p>';
        return;
      }
      list.innerHTML = '';
      data.items.forEach((item) => {
        const card = document.createElement('div');
        card.className = 'form-card ext-card';
        const tools = (item.tools || []).join('、') || '—';
        const events = (item.events || [])
          .map((ev) => (ev.type === 'every' ? `每 ${ev.interval} 秒` : ev.type))
          .join('、');

        const chips = [];
        if (events) chips.push(`<span class="ext-chip">事件：${escapeHtml(events)}</span>`);
        if (item.env_prompt) chips.push('<span class="ext-chip">注入环境说明</span>');
        const state = item.error
          ? `<span class="status bad">${escapeHtml(item.error)}</span>`
          : `<span>工具：${escapeHtml(tools)}</span>` + (chips.length ? chips.join('') : '');

        const top = document.createElement('div');
        top.className = 'ext-top';
        const info = document.createElement('div');
        info.className = 'ext-info';
        info.innerHTML =
          '<div class="ext-title-row">' +
            `<span class="ext-name">${escapeHtml(item.name)}</span>` +
            (item.version ? `<span class="mem-tag">v${escapeHtml(item.version)}</span>` : '') +
            (item.enabled ? '<span class="mem-tag on">已启用</span>' : '<span class="mem-tag">未启用</span>') +
          '</div>' +
          `<div class="ext-desc">${escapeHtml(item.description || '')}</div>` +
          `<div class="ext-meta">${state}</div>`;

        const actionWrap = document.createElement('div');
        actionWrap.className = 'ext-action';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = item.enabled ? '停用' : '启用';
        btn.className = item.enabled ? '' : 'primary';
        btn.disabled = !!item.error;
        btn.onclick = async () => {
          btn.disabled = true;
          try {
            const resp = await fetch('/api/extensions/toggle', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ name: item.name, enabled: !item.enabled }),
            });
            const result = await resp.json().catch(() => ({}));
            if (!resp.ok || result.error) throw new Error(result.error || `失败（${resp.status}）`);
            renderExtensions();
          } catch (err) {
            btn.disabled = false;
            const tip = document.createElement('div');
            tip.className = 'status bad';
            tip.textContent = err.message;
            card.appendChild(tip);
          }
        };
        actionWrap.append(btn);
        top.append(info, actionWrap);
        card.append(top);

        // 依赖安装（manifest 的 install 段）：没装就给个按钮，装的时候实时显示进度
        if (item.install) {
          const box = document.createElement('div');
          box.className = 'ext-install';
          const note = document.createElement('span');
          note.className = 'muted';
          const ibtn = document.createElement('button');
          ibtn.type = 'button';
          ibtn.textContent = item.install.label || '下载安装';
          if (item.installed) {
            note.textContent = '✓ 依赖已就绪';
            ibtn.hidden = true;
          } else {
            note.textContent = item.install.hint || '';
          }
          ibtn.onclick = async () => {
            ibtn.disabled = true;
            note.textContent = '正在开始…';
            let resData = {};
            try {
              const resp = await fetch('/api/extensions/install', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: item.name }),
              });
              resData = await resp.json().catch(() => ({}));
              if (!resp.ok || resData.error) throw new Error(resData.error || ('HTTP ' + resp.status));
            } catch (err) {
              note.textContent = '没开始：' + String(err.message || err);
              ibtn.disabled = false;
              return;
            }
            pollInstall(note, ibtn, item.name);
          };
          box.append(ibtn);
          box.append(note);
          card.append(box);
        }

        // 声明式配置：通栏置于顶部信息下方，不再被右侧按钮挤短
        const fields = (item.config || []).filter((field) => !field.hidden && !field.game_panel);
        if (fields.length && !item.error) {
          const wrap = document.createElement('details');
          wrap.className = 'ext-config-box';
          wrap.open = openExtConfig.has(item.name);
          wrap.addEventListener('toggle', () => {
            if (wrap.open) openExtConfig.add(item.name);
            else openExtConfig.delete(item.name);
          });
          const summary = document.createElement('summary');
          summary.textContent = `设置（${fields.length} 项）`;
          wrap.append(summary);
          const box = document.createElement('div');
          box.className = 'ext-config';
          const inputs = {};
          fields.forEach((field) => {
            const label = document.createElement('label');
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
            box.append(label);
          });
          const save = document.createElement('button');
          save.type = 'button';
          save.className = 'primary';
          save.textContent = '保存配置';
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
              const result = await resp.json().catch(() => ({}));
              if (!resp.ok || result.error) throw new Error(result.error || `失败（${resp.status}）`);
              renderExtensions();
            } catch (err) {
              save.disabled = false;
              const tip = document.createElement('div');
              tip.className = 'status bad';
              tip.textContent = err.message;
              box.append(tip);
            }
          };
          box.append(save);
          wrap.append(box);
          card.append(wrap);
        }

        list.append(card);
      });
    }

    return renderExtensions;
  };
})();
