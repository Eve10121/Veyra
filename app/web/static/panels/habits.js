// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.habits = function (ctx) {
    const { panelEl, state, botNameEl, escapeHtml, i18nOptionsHtml, saveUi, pickAvatar, uploadUserAvatar, avatarUrl, userAvatarUrl, syncHeaderAvatar, syncBondBall, refreshAvatarImages, refreshUserAvatars } = ctx;

    async function renderHabits() {
      // 分组用子标签：一屏只显示一组，不再让人从上滚到下（2026-11-22 用户要求）
      // 桌宠相关设置已移入「形象」面板
      const HB_TABS = [
        ['look', '外观与称呼'],
        ['cua', '电脑操作'],
        ['remote', '手机访问'],
      ];
      let hbTab = 'look';
      try { hbTab = localStorage.getItem('veyra.habits.tab') || 'look'; } catch (_) { hbTab = 'look'; }
      if (!HB_TABS.some(([key]) => key === hbTab)) hbTab = 'look';
      const pane = (key) => '<div class="hb-pane form-card" data-hbpane="' + key + '"' +
        (key === hbTab ? '' : ' hidden') + '>';
      panelEl.innerHTML =
        '<h2>习惯</h2>' +
        '<div class="hb-tabs" role="tablist">' +
          HB_TABS.map(([key, label]) =>
            '<button type="button" class="hb-tab' + (key === hbTab ? ' active' : '') +
            '" data-hbtab="' + key + '" role="tab">' + label + '</button>').join('') +
        '</div>' +
        pane('remote') +
        '<div class="form-grid">' +
          '<p class="muted span-2" id="remoteNow">读取中…</p>' +
          '<label class="check-inline span-2">' +
            '<input type="checkbox" id="remoteOn" /> 允许手机/平板连进来' +
          '</label>' +
          '<label class="span-2">手机地址（可自己改）' +
            '<input id="remoteUrl" list="remoteUrlList" spellcheck="false" placeholder="开启后这里显示；探测不对就手动填" />' +
            '<datalist id="remoteUrlList"></datalist>' +
          '</label>' +
        '</div>' +
        '<div class="form-actions">' +
          '<button id="remoteSaveUrl">保存地址</button>' +
          '<button id="remoteAuto">用自动地址</button>' +
          '<button id="remoteCopy">复制地址</button>' +
          '<span class="status" id="remoteStatus"></span>' +
        '</div>' +
        '<p class="muted" id="remoteHint" style="margin-top:12px">外网建议装 Tailscale：电脑和手机登录同一账号。</p>' +
        '</div>' +
        pane('look') +
        '<div class="hb-section">' +
          '<h3 class="hb-section-title">显示设置</h3>' +
          '<div class="form-grid">' +
            '<label>界面语言<select id="hbLang">' + i18nOptionsHtml() + '</select></label>' +
            '<label>字号<select id="hbSize"><option value="small">小</option><option value="normal">标准</option><option value="large">大</option></select></label>' +
          '</div>' +
        '</div>' +
        '<div class="hb-section">' +
          '<h3 class="hb-section-title">称呼设置</h3>' +
          '<div class="form-grid">' +
            '<label class="span-2">顶栏显示的名字<input id="hbName" type="text" maxlength="16" placeholder="留空则使用人设默认名字" /></label>' +
            '<label>她叫你<input id="hbOwnerTitle" type="text" maxlength="16" placeholder="例如：主人、老板（留空按人设）" /></label>' +
            '<label>你的名字<input id="hbOwnerName" type="text" maxlength="16" placeholder="你的常用名（留空不注入）" /></label>' +
          '</div>' +
        '</div>' +
        '<div class="hb-section">' +
          '<h3 class="hb-section-title">头像设置</h3>' +
          '<div class="hb-avatar-grid">' +
            '<div class="hb-avatar-card">' +
              '<div class="hb-avatar-top">' +
                '<div id="hbAvatarBox" class="hb-avatar-preview">🐟</div>' +
                '<div class="hb-avatar-meta">' +
                  '<span class="hb-avatar-name">她的头像</span>' +
                  '<span class="hb-avatar-hint" id="hbAvatarStatus">顶栏与消息同步更新</span>' +
                '</div>' +
              '</div>' +
              '<div class="hb-avatar-actions">' +
                '<button type="button" id="hbAvatarPick">更换头像</button>' +
                '<select id="hbAvatarScope" title="换哪个头像"><option value="session">当前对话</option><option value="global">所有对话</option></select>' +
              '</div>' +
            '</div>' +
            '<div class="hb-avatar-card">' +
              '<div class="hb-avatar-top">' +
                '<div id="hbUserAvatarBox" class="hb-avatar-preview">🐾</div>' +
                '<div class="hb-avatar-meta">' +
                  '<span class="hb-avatar-name">我的头像</span>' +
                  '<span class="hb-avatar-hint" id="hbUserAvatarStatus">所有对话共用</span>' +
                '</div>' +
              '</div>' +
              '<div class="hb-avatar-actions">' +
                '<button type="button" id="hbUserAvatarPick">更换头像</button>' +
                '<button type="button" id="hbUserAvatarReset">恢复默认</button>' +
              '</div>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '</div>' +
        pane('cua') +
        '<div class="form-grid">' +
          '<label class="check-inline">' +
            '<input type="checkbox" id="hbCua" /> 允许她操作这台电脑' +
          '</label>' +
          '<label>什么时候问我<select id="hbCuaMode">' +
            '<option value="off">关掉</option>' +
            '<option value="ask-once">第一次动手前问一次，之后 30 分钟内不再问</option>' +
            '<option value="ask-each-turn">每次看屏 / 动手都问</option>' +
            '<option value="never-ask">不问</option></select></label>' +
        '</div>' +
        '<label class="check-inline" style="display:flex;flex-direction:row;align-items:center;gap:10px;margin-top:12px">' +
          '<input type="checkbox" id="hbToolConfirm" /> ' +
          '<span>执行高危工具前先问我（关程序 / 游戏脚本 / 写文件 / 桌面键鼠等）</span>' +
        '</label>' +
        '</div>' +
        '<div class="row hb-save"' + (hbTab === 'remote' ? ' hidden' : '') + '>' +
          '<span class="status" id="hbStatus"></span>' +
          '<button class="primary" id="hbSave">保存设置</button>' +
        '</div>';

      // 子标签切换（记住上次停在哪一组）
      panelEl.querySelectorAll('.hb-tab').forEach((btn) => {
        btn.onclick = () => {
          const key = btn.getAttribute('data-hbtab') || 'look';
          try { localStorage.setItem('veyra.habits.tab', key); } catch (_) { /* 隐私模式算了 */ }
          panelEl.querySelectorAll('.hb-tab').forEach((other) => {
            other.classList.toggle('active', other === btn);
          });
          panelEl.querySelectorAll('.hb-pane').forEach((node) => {
            node.hidden = node.getAttribute('data-hbpane') !== key;
          });
          const saveRow = panelEl.querySelector('.hb-save');
          if (saveRow) saveRow.hidden = key === 'remote';
        };
      });
      // —— 手机访问：开关 + 复制地址 ——
      const remoteOn = document.getElementById('remoteOn');
      const remoteUrl = document.getElementById('remoteUrl');
      const remoteNow = document.getElementById('remoteNow');
      const remoteHint = document.getElementById('remoteHint');
      const remoteStatus = document.getElementById('remoteStatus');
      async function refreshRemote() {
        try {
          const d = await (await fetch('/api/remote')).json();
          remoteOn.checked = !!d.enabled;
          const urls = d.urls || [];
          const primary = urls[0];
          // 自动探测出来的几个地址放进下拉候选；用户也可以直接手填一个
          const list = document.getElementById('remoteUrlList');
          if (list) {
            list.innerHTML = urls.map((u) =>
              `<option value="${escapeHtml(u.url)}">${escapeHtml(u.label)}</option>`
            ).join('');
          }
          remoteUrl.value = d.custom_url || (primary ? primary.url : '');
          remoteNow.textContent = d.enabled
            ? (d.running ? '已开启' : '开关是开的，但监听没起来：' + (d.error || '未知错误'))
            : '未开启';
          const ts = d.tailscale || {};
          // HTTPS 就绪时只留一句短提示，长说明删掉（用户 2026-11-22 要求）
          remoteHint.hidden = false;
          if (ts.serve_url) {
            remoteHint.textContent = 'HTTPS 已就绪';
          } else if (!ts.installed) {
            remoteHint.textContent = '没检测到 Tailscale。同一 Wi-Fi 可以直接用上面的局域网地址；外网请先装 Tailscale（电脑和手机登录同一账号）。';
          } else if (!ts.ip) {
            remoteHint.textContent = '检测到 Tailscale，但还没登录/没连上。电脑上打开 Tailscale 登录后，这里会出现 100.x 的地址。';
          } else {
            remoteHint.textContent = 'Tailscale 已就绪；想装成无地址栏的应用，需要在电脑上开 Tailscale Serve（HTTPS）。现在先用上面的 http:// 地址。';
          }
        } catch (err) {
          remoteNow.textContent = '读不到远程访问状态：' + err;
        }
      }
      remoteOn.onchange = async () => {
        remoteStatus.textContent = '保存中…';
        try {
          const r = await fetch('/api/remote', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: remoteOn.checked }),
          });
          const d = await r.json();
          if (!r.ok) throw new Error(d.error || '开启失败');
          remoteStatus.textContent = d.running || !d.enabled ? '已保存' : '没起来';
          await refreshRemote();
        } catch (err) {
          remoteStatus.textContent = String(err.message || err);
          remoteOn.checked = !remoteOn.checked;
        }
      };
      remoteUrl.onclick = () => remoteUrl.select();
      const postRemote = async (body) => {
        const r = await fetch('/api/remote', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || d.error) throw new Error(d.error || `失败（${r.status}）`);
        return d;
      };
      document.getElementById('remoteSaveUrl').onclick = async () => {
        remoteStatus.textContent = '保存中…';
        try {
          await postRemote({ url: remoteUrl.value.trim() });
          remoteStatus.textContent = '已保存';
          await refreshRemote();
        } catch (err) {
          remoteStatus.textContent = String(err.message || err);
        }
      };
      document.getElementById('remoteAuto').onclick = async () => {
        remoteStatus.textContent = '恢复中…';
        try {
          await postRemote({ url: '' });
          remoteStatus.textContent = '已恢复自动地址';
          await refreshRemote();
        } catch (err) {
          remoteStatus.textContent = String(err.message || err);
        }
      };
      document.getElementById('remoteCopy').onclick = async () => {
        if (!remoteUrl.value) return;
        try {
          await navigator.clipboard.writeText(remoteUrl.value);
        } catch (_) {
          remoteUrl.select();
          document.execCommand('copy');
        }
        remoteStatus.textContent = '已复制';
      };
      refreshRemote();

      try {
        const d = await (await fetch('/api/ui')).json();
        document.getElementById('hbLang').value = d.values.language;
      document.getElementById('hbName').value = d.values.bot_nickname || '';

      // 头像预览 + 换图
      const avatarBox = document.getElementById('hbAvatarBox');
      const avatarStatus = document.getElementById('hbAvatarStatus');
      function paintAvatarBox() {
        avatarBox.innerHTML = '';
        if (state.hasAvatar) {
          const im = document.createElement('img');
          im.src = avatarUrl();
          im.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block';
          avatarBox.appendChild(im);
        } else {
          avatarBox.textContent = '🐟';
          avatarBox.style.fontSize = '24px';
        }
      }
      paintAvatarBox();
      document.getElementById('hbAvatarPick').onclick = () => pickAvatar(() => {
        state.hasAvatar = true;
        state.avatarStamp = Date.now();
        syncHeaderAvatar();
        syncBondBall();
        refreshAvatarImages();
        paintAvatarBox();
        if (avatarStatus) avatarStatus.textContent = '已更新';
      });

      // —— 主人头像（2026-11-30）：选图 → 裁剪 → 传 /api/user-avatar ——
      const userAvatarBox = document.getElementById('hbUserAvatarBox');
      const userAvatarStatus = document.getElementById('hbUserAvatarStatus');
      function paintUserAvatarBox() {
        if (!userAvatarBox) return;
        userAvatarBox.innerHTML = '';
        if (state.hasUserAvatar) {
          const im = document.createElement('img');
          im.src = userAvatarUrl();
          im.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block';
          userAvatarBox.appendChild(im);
        } else {
          userAvatarBox.textContent = '🐾';
        }
      }
      paintUserAvatarBox();
      const userPickBtn = document.getElementById('hbUserAvatarPick');
      if (userPickBtn) {
        userPickBtn.onclick = () => pickAvatar(() => {
          state.hasUserAvatar = true;
          state.userAvatarStamp = Date.now();
          refreshUserAvatars();
          paintUserAvatarBox();
          if (userAvatarStatus) userAvatarStatus.textContent = '已更新';
        }, uploadUserAvatar);
      }
      const userResetBtn = document.getElementById('hbUserAvatarReset');
      if (userResetBtn) {
        userResetBtn.onclick = async () => {
          try {
            const resp = await fetch('/api/user-avatar', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ reset: true }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || data.error) throw new Error(data.error || ('HTTP ' + resp.status));
            state.hasUserAvatar = false;
            state.userAvatarStamp = Date.now();
            refreshUserAvatars();
            paintUserAvatarBox();
            if (userAvatarStatus) userAvatarStatus.textContent = '已恢复默认';
          } catch (err) {
            if (userAvatarStatus) userAvatarStatus.textContent = '没恢复：' + String(err.message || err);
          }
        };
      }

        document.getElementById('hbSize').value = d.values.font_size;
        const cuaNow = d.values.cua_permission || 'off';
        document.getElementById('hbCuaMode').value = cuaNow;
        document.getElementById('hbCua').checked = cuaNow !== 'off';
        const toolConfirmEl = document.getElementById('hbToolConfirm');
        if (toolConfirmEl) toolConfirmEl.checked = Boolean(d.values.tool_confirm_prompt);
        // 称呼那两个在 data\config（settings.json），不在 ui_prefs 里
        const cfg = await (await fetch('/api/config')).json();
        document.getElementById('hbOwnerTitle').value = cfg.owner_title || '';
        document.getElementById('hbOwnerName').value = cfg.owner_name || '';
      } catch (_) { /* 读不到就用默认 */ }
      const cuaBox = document.getElementById('hbCua');
      const cuaMode = document.getElementById('hbCuaMode');
      cuaBox.onchange = () => {
        if (cuaBox.checked) {
          const ok = window.confirm(
            '把电脑借给她？\n\n她能做的：看你的屏幕、移动鼠标点击、打字、切换窗口。\n' +
            '三道防线：\n' +
            '· 你一动鼠标键盘，她立刻停手；\n' +
            '· 往终端/命令行里打字、按 win+r，一定单独再问你一次；\n' +
            '· 这一页关掉立刻失效。'
          );
          if (!ok) {
            cuaBox.checked = false;
            cuaMode.value = 'off';
            return;
          }
          if (cuaMode.value === 'off') cuaMode.value = 'ask-once';
        } else {
          cuaMode.value = 'off';
        }
      };
      cuaMode.onchange = () => {
        cuaBox.checked = cuaMode.value !== 'off';
      };

      const hbSaveBtn = document.getElementById('hbSave');
      const hbStatusEl = document.getElementById('hbStatus');
      const markDirty = () => {
        if (hbSaveBtn) hbSaveBtn.classList.add('is-dirty');
        if (hbStatusEl) {
          hbStatusEl.className = 'status';
          hbStatusEl.textContent = '有未保存的修改';
        }
      };
      ['hbLang', 'hbSize', 'hbName', 'hbOwnerTitle', 'hbOwnerName',
       'hbCua', 'hbCuaMode', 'hbToolConfirm'].forEach((id) => {
        const node = document.getElementById(id);
        if (!node) return;
        node.addEventListener('input', markDirty);
        node.addEventListener('change', markDirty);
      });

      hbSaveBtn.onclick = async () => {
        const el = hbStatusEl;
        // 这两个可以留空（2026-11-22）：留空 = 不往系统提示注入称呼，跟人设提示词走
        const ownerTitle = (document.getElementById('hbOwnerTitle').value || '').trim();
        const ownerName = (document.getElementById('hbOwnerName').value || '').trim();
        try {
          await saveUi({
            language: document.getElementById('hbLang').value,
            font_size: document.getElementById('hbSize').value,
            bot_nickname: (document.getElementById('hbName').value || '').trim(),
            cua_permission: document.getElementById('hbCuaMode').value,
            tool_confirm_prompt: Boolean(
              document.getElementById('hbToolConfirm')
              && document.getElementById('hbToolConfirm').checked
            ),
          });
          // 称呼走 /api/config（settings.json），存完她会按新称呼说话
          const cresp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ owner_title: ownerTitle, owner_name: ownerName }),
          });
          const cdata = await cresp.json().catch(() => ({}));
          if (!cresp.ok || cdata.error) throw new Error(cdata.error || '称呼没保存上');
          // 名字即时生效：清空就回落到人设里的默认名
          botNameEl.textContent =
            (document.getElementById('hbName').value || '').trim() || state.botName;
          if (hbSaveBtn) hbSaveBtn.classList.remove('is-dirty');
          el.className = 'status good';
          el.textContent = '已保存';
        } catch (err) {
          el.className = 'status bad';
          el.textContent = err.message;
        }
      };
    }

    return renderHabits;
  };
})();
