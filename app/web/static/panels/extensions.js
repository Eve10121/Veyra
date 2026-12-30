// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.extensions = function (ctx) {
    const { panelEl, escapeHtml } = ctx;

    // —— 扩展：给 agent 加工具（P4） ——
    // 「扩展」页每张卡片里设置区的展开状态（重绘后要保住，见 renderExtensions）
    const openExtConfig = new Set();

    async function renderExtensions(savedName) {
      panelEl.innerHTML =
        '<h2>扩展</h2>' +
        '<div class="ext-tabs">' +
          '<button type="button" class="ext-tab active" data-exttab="builtin">内置扩展</button>' +
          '<button type="button" class="ext-tab" data-exttab="mcp">MCP 服务</button>' +
        '</div>' +
        '<div id="extPane">' +
          '<div class="ext-banner">启用扩展即允许它在本机运行代码，仅启用你信任的来源。</div>' +
          '<div id="extList"><p class="muted">读取中…</p></div>' +
          '<div class="form-card ext-foot-card">' +
            '<div class="ext-dir" id="extDir"></div>' +
            '<details class="ext-manifest-fold"><summary>查看 manifest 示例</summary>' +
              '<pre class="ext-example" id="extExample"></pre>' +
            '</details>' +
          '</div>' +
        '</div>' +
        '<div id="mcpPane" hidden>' +
          '<div class="ext-banner">接入任意外部 MCP Server（文件系统、Obsidian、Playwright、GitHub…）。<b>运行 MCP 服务等于允许它在你这台机器上执行命令，只接可信来源。</b>stdio 直接复用 Veyra 的 MCP 客户端；测试连接后才会把工具挂给模型。</div>' +
          '<div class="mcp-templates">模板：' +
            '<button type="button" data-mcp-template="filesystem">文件系统</button>' +
            '<button type="button" data-mcp-template="fetch">网页抓取</button>' +
            '<button type="button" data-mcp-template="playwright">Playwright 浏览器</button>' +
          '</div>' +
          '<div class="form-card">' +
            '<div class="mcp-grid">' +
              '<label>名称<input id="mcpName" type="text" placeholder="filesystem" autocomplete="off" /></label>' +
              '<label>传输<select id="mcpTransport"><option value="stdio">stdio</option><option value="http">HTTP</option></select></label>' +
              '<label class="mcp-wide">命令<input id="mcpCommand" type="text" placeholder="npx" autocomplete="off" /></label>' +
              '<label class="mcp-wide">参数<textarea id="mcpArgs" rows="3" placeholder="每行一个参数，例如：&#10;-y&#10;@modelcontextprotocol/server-filesystem&#10;D:/Notes"></textarea></label>' +
              '<label>工作目录<input id="mcpCwd" type="text" placeholder="可选，留空为当前目录" /></label>' +
              '<label>超时（秒）<input id="mcpTimeout" type="number" min="1" max="600" value="60" /></label>' +
              '<label>URL<input id="mcpUrl" type="text" placeholder="HTTP 模式填写，如 https://example.com/mcp" /></label>' +
              '<label>风险级别<select id="mcpRisk"><option value="safe">safe</option><option value="confirm" selected>确认后执行</option></select></label>' +
              '<label class="check-inline mcp-wide"><input type="checkbox" id="mcpChatSafe" /> 对话模式也允许</label>' +
              '<label class="mcp-wide">环境变量 JSON<textarea id="mcpEnv" rows="2" placeholder="{&quot;TOKEN&quot;: &quot;${MCP_TOKEN}&quot;}" ></textarea></label>' +
              '<label class="mcp-wide">Headers JSON<textarea id="mcpHeaders" rows="2" placeholder="{&quot;Authorization&quot;: &quot;Bearer ${MCP_TOKEN}&quot;}" ></textarea></label>' +
            '</div>' +
            '<div class="row mcp-actions"><button type="button" class="primary" id="mcpSave" data-feedback="save">保存服务</button><span class="status" id="mcpStatus"></span></div>' +
            '<details class="mcp-import"><summary>从 mcpServers JSON 导入</summary>' +
              '<textarea id="mcpJson" rows="6" placeholder=\'{"mcpServers": {"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/Notes"]}}}\'></textarea>' +
              '<div class="row"><button type="button" id="mcpImport">导入 JSON</button></div>' +
            '</details>' +
          '</div>' +
          '<div id="mcpList"><p class="muted">读取中…</p></div>' +
        '</div>';

      panelEl.querySelectorAll('[data-exttab]').forEach((btn) => {
        btn.onclick = () => {
          const tab = btn.dataset.exttab;
          panelEl.querySelectorAll('[data-exttab]').forEach((other) => {
            other.classList.toggle('active', other === btn);
          });
          const extPane = document.getElementById('extPane');
          const mcpPane = document.getElementById('mcpPane');
          if (extPane) extPane.hidden = tab !== 'builtin';
          if (mcpPane) mcpPane.hidden = tab !== 'mcp';
          if (tab === 'mcp') renderMcp();
        };
      });
      panelEl.querySelectorAll('[data-mcp-template]').forEach((btn) => {
        btn.onclick = () => fillMcpTemplate(btn.dataset.mcpTemplate);
      });

      const list = document.getElementById('extList');
      let data = null;
      try {
        const response = await fetch('/api/extensions');
        data = await response.json();
        if (!response.ok || !Array.isArray(data?.items)) {
          throw new Error(data?.error || '扩展列表暂时不可用，请稍后重试');
        }
      } catch (err) {
        list.innerHTML = '<p class="status bad" role="alert">读不到扩展：' + escapeHtml(err.message || String(err)) + '</p>';
        return;
      }
      if (list !== document.getElementById('extList')) return;
      document.getElementById('extDir').textContent = data.dir ? '扩展目录：' + data.dir : '';
      const example = document.getElementById('extExample');
      if (example && data.manifest_example) {
        example.textContent = JSON.stringify(data.manifest_example, null, 2);
      }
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
          save.dataset.feedback = 'save';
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
              await renderExtensions(item.name);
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
        if (savedName === item.name) window.VeyraFeatures.feedback.saved(card.querySelector('[data-feedback="save"]'));
      });
    }

    function mcpServerPayload(server) {
      return {
        enabled: !!server.enabled,
        transport: server.transport || 'stdio',
        command: server.command || '',
        args: server.args || [],
        cwd: server.cwd || '',
        url: server.url || '',
        timeout_seconds: server.timeout_seconds || 60,
        risk: server.risk || 'safe',
        chat_safe: !!server.chat_safe,
        env: server.env || {},
        headers: server.headers || {},
        disabled_tools: server.disabled_tools || [],
      };
    }

    function fillMcpForm(server) {
      const set = (id, value) => {
        const el = document.getElementById(id);
        if (el) el.value = value == null ? '' : value;
      };
      set('mcpName', server.name || '');
      set('mcpTransport', server.transport || 'stdio');
      set('mcpCommand', server.command || '');
      set('mcpArgs', (server.args || []).join('\n'));
      set('mcpCwd', server.cwd || '');
      set('mcpUrl', server.url || '');
      set('mcpTimeout', server.timeout_seconds || 60);
      set('mcpRisk', server.risk || 'safe');
      set('mcpEnv', Object.keys(server.env || {}).length ? JSON.stringify(server.env, null, 2) : '');
      set('mcpHeaders', Object.keys(server.headers || {}).length ? JSON.stringify(server.headers, null, 2) : '');
      const safe = document.getElementById('mcpChatSafe');
      if (safe) safe.checked = !!server.chat_safe;
      const pane = document.getElementById('mcpPane');
      if (pane) pane.scrollIntoView({ block: 'start' });
    }

    function parseMcpJson(id) {
      const el = document.getElementById(id);
      const text = (el && el.value || '').trim();
      if (!text) return {};
      const value = JSON.parse(text);
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error(id + ' 必须是一个 JSON 对象');
      }
      return value;
    }

    function fillMcpTemplate(kind) {
      const templates = {
        filesystem: {
          name: 'filesystem',
          command: 'npx',
          args: ['-y', '@modelcontextprotocol/server-filesystem', 'D:/Notes'],
          risk: 'confirm',
          chat_safe: true,
        },
        fetch: {
          name: 'fetch',
          command: 'uvx',
          args: ['mcp-server-fetch'],
          risk: 'safe',
          chat_safe: true,
        },
        playwright: {
          name: 'playwright',
          command: 'npx',
          args: ['-y', '@playwright/mcp@latest'],
          risk: 'confirm',
          chat_safe: false,
        },
      };
      const spec = templates[kind];
      if (!spec) return;
      fillMcpForm({
        name: spec.name,
        transport: 'stdio',
        command: spec.command,
        args: spec.args,
        cwd: '',
        url: '',
        timeout_seconds: 60,
        risk: spec.risk,
        chat_safe: spec.chat_safe,
        env: {},
        headers: {},
      });
    }

    async function saveMcp() {
      const status = document.getElementById('mcpStatus');
      const btn = document.getElementById('mcpSave');
      const name = (document.getElementById('mcpName').value || '').trim();
      try {
        if (!/^[a-zA-Z0-9_-]{1,32}$/.test(name)) throw new Error('名称只能包含字母、数字、下划线、短横线，最长 32 字');
        const args = (document.getElementById('mcpArgs').value || '')
          .split('\n').map((line) => line.trim()).filter(Boolean);
        const payload = {
          enabled: true,
          transport: document.getElementById('mcpTransport').value,
          command: (document.getElementById('mcpCommand').value || '').trim(),
          args,
          cwd: (document.getElementById('mcpCwd').value || '').trim(),
          url: (document.getElementById('mcpUrl').value || '').trim(),
          timeout_seconds: Number(document.getElementById('mcpTimeout').value || 60),
          risk: document.getElementById('mcpRisk').value,
          chat_safe: document.getElementById('mcpChatSafe').checked,
          env: parseMcpJson('mcpEnv'),
          headers: parseMcpJson('mcpHeaders'),
        };
        if (btn) btn.disabled = true;
        const resp = await fetch('/api/mcp/servers', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, ...payload }),
        });
        const result = await resp.json().catch(() => ({}));
        if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
        if (status) {
          status.className = 'status good';
          window.VeyraFeatures.feedback.saved(btn);
          status.textContent = '已保存。点卡片上的「测试连接」拉取工具。';
        }
        await renderMcp();
      } catch (err) {
        if (status) {
          status.className = 'status bad';
          status.textContent = String(err.message || err);
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    async function importMcp() {
      const status = document.getElementById('mcpStatus');
      const btn = document.getElementById('mcpImport');
      try {
        const parsed = parseMcpJson('mcpJson');
        const servers = parsed.mcpServers && typeof parsed.mcpServers === 'object'
          ? parsed.mcpServers : parsed;
        if (!Object.keys(servers).length) throw new Error('JSON 里没有 mcpServers');
        if (btn) btn.disabled = true;
        const resp = await fetch('/api/mcp/servers', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ servers }),
        });
        const result = await resp.json().catch(() => ({}));
        if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
        if (status) {
          status.className = 'status good';
          status.textContent = '导入成功。点各服务卡片上的「测试连接」拉取工具。';
        }
        await renderMcp();
      } catch (err) {
        if (status) {
          status.className = 'status bad';
          status.textContent = String(err.message || err);
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    async function updateMcpServer(server, payload) {
      const resp = await fetch('/api/mcp/servers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: server.name, ...payload }),
      });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
      await renderMcp();
    }

    async function renderMcp() {
      const list = document.getElementById('mcpList');
      if (!list) return;
      const saveBtn = document.getElementById('mcpSave');
      const importBtn = document.getElementById('mcpImport');
      if (saveBtn) saveBtn.onclick = saveMcp;
      if (importBtn) importBtn.onclick = importMcp;

      let data = null;
      try {
        data = await (await fetch('/api/mcp/servers', { cache: 'no-store' })).json();
      } catch (err) {
        list.innerHTML = '<p class="muted">读不到 MCP 配置：' + escapeHtml(String(err)) + '</p>';
        return;
      }
      const servers = (data && data.servers) || [];
      if (!servers.length) {
        list.innerHTML = '<p class="muted">还没有 MCP 服务。用上面的表单或 JSON 导入一个；先点「测试连接」才会挂工具。</p>';
        return;
      }
      list.innerHTML = '';
      servers.forEach((server) => {
        const card = document.createElement('div');
        card.className = 'form-card mcp-card';
        const running = server.state === 'running';
        const stateText = running ? '运行中' : (server.state === 'error' ? '异常' : '未启动');
        const command = server.transport === 'http'
          ? server.url
          : [server.command, ...(server.args || [])].join(' ');

        const head = document.createElement('div');
        head.className = 'ext-top';
        head.innerHTML =
          '<div class="ext-info">' +
            '<div class="ext-title-row">' +
              '<span class="ext-name">' + escapeHtml(server.name) + '</span>' +
              '<span class="mem-tag">' + escapeHtml(server.transport || 'stdio') + '</span>' +
              '<span class="mem-tag' + (running ? ' on' : '') + '">' + escapeHtml(stateText) + '</span>' +
              (server.risk === 'confirm' ? '<span class="mem-tag">执行前询问</span>' : '') +
            '</div>' +
            '<div class="ext-desc">' + escapeHtml(command || '（未配置命令）') + '</div>' +
            '<div class="ext-meta">工具 ' + (server.tools || []).length + ' 个' +
              (server.chat_safe ? ' · 对话模式可见' : '') + '</div>' +
          '</div>';

        const actions = document.createElement('div');
        actions.className = 'ext-action';
        const mk = (label, cls, fn) => {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = cls || '';
          b.textContent = label;
          b.onclick = fn;
          actions.append(b);
          return b;
        };
        mk('编辑', '', () => fillMcpForm(server));
        mk('测试连接', 'primary', async () => {
          const b = actions.querySelectorAll('button')[1];
          if (b) b.disabled = true;
          try {
            const resp = await fetch('/api/mcp/servers/' + encodeURIComponent(server.name) + '/test', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: '{}',
            });
            const result = await resp.json().catch(() => ({}));
            if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
            await renderMcp();
          } catch (err) {
            const tip = document.createElement('div');
            tip.className = 'status bad';
            tip.textContent = String(err.message || err);
            card.append(tip);
          }
        });
        mk(server.enabled ? '停用' : '启用', '', async () => {
          try {
            const resp = await fetch('/api/mcp/servers/' + encodeURIComponent(server.name) + '/toggle', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ enabled: !server.enabled }),
            });
            const result = await resp.json().catch(() => ({}));
            if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
            await renderMcp();
          } catch (err) {
            const tip = document.createElement('div');
            tip.className = 'status bad';
            tip.textContent = String(err.message || err);
            card.append(tip);
          }
        });
        mk('删除', '', async () => {
          const delMsg = '删除 MCP 服务「' + server.name + '」？';
          if (!window.confirm(window.VeyraI18n ? window.VeyraI18n.t(delMsg) : delMsg)) return;
          try {
            const resp = await fetch('/api/mcp/servers/' + encodeURIComponent(server.name), {
              method: 'DELETE',
            });
            const result = await resp.json().catch(() => ({}));
            if (!resp.ok || !result.ok) throw new Error(result.error || ('HTTP ' + resp.status));
            await renderMcp();
          } catch (err) {
            const tip = document.createElement('div');
            tip.className = 'status bad';
            tip.textContent = String(err.message || err);
            card.append(tip);
          }
        });
        head.append(actions);
        card.append(head);

        if (server.error) {
          const err = document.createElement('div');
          err.className = 'status bad mcp-error';
          err.textContent = server.error + (server.stderr ? '\n' + server.stderr : '');
          card.append(err);
        }

        const tools = server.tools || [];
        const details = document.createElement('details');
        details.className = 'mcp-tools';
        const summary = document.createElement('summary');
        summary.textContent = '工具清单（' + tools.length + '）';
        details.append(summary);
        if (!tools.length) {
          details.append(document.createTextNode('测试连接后这里会列出工具。'));
        }
        tools.forEach((tool) => {
          const row = document.createElement('label');
          row.className = 'check-inline mcp-tool-row';
          const box = document.createElement('input');
          box.type = 'checkbox';
          box.checked = !tool.disabled;
          box.onchange = async () => {
            const disabled = new Set(server.disabled_tools || []);
            if (box.checked) disabled.delete(tool.name);
            else disabled.add(tool.name);
            try {
              await updateMcpServer(server, {
                ...mcpServerPayload(server),
                disabled_tools: [...disabled],
                enabled: server.enabled,
              });
            } catch (err) {
              box.checked = !box.checked;
              const tip = document.createElement('div');
              tip.className = 'status bad';
              tip.textContent = String(err.message || err);
              card.append(tip);
            }
          };
          row.append(box, document.createTextNode(tool.name + (tool.description ? ' · ' + tool.description : '')));
          details.append(row);
        });
        card.append(details);
        list.append(card);
      });
    }

    return renderExtensions;
  };
})();
