// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.habits = function (ctx) {
    const { panelEl, state, botNameEl, escapeHtml, i18nOptionsHtml, saveUi, pickAvatar, uploadUserAvatar, avatarUrl, userAvatarUrl, syncHeaderAvatar, refreshAvatarImages, refreshUserAvatars } = ctx;

    async function renderHabits() {
      // 分组用子标签：一屏只显示一组，不再让人从上滚到下（2026-11-22 用户要求）
      // 桌宠相关设置已移入「形象」面板
      const HB_TABS = [
        ['look', '外观与称呼'],
        ['cua', '电脑操作'],
        ['schedules', '定时任务'],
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
          '<label class="span-2">手机地址' +
            '<input id="remoteUrl" list="remoteUrlList" spellcheck="false" placeholder="开启后这里显示；探测不对就手动填" />' +
            '<datalist id="remoteUrlList"></datalist>' +
          '</label>' +
        '</div>' +
        '<div class="form-actions">' +
          '<button id="remoteSaveUrl" data-feedback="save">保存地址</button>' +
          '<button id="remoteAuto">用自动地址</button>' +
          '<button id="remoteCopy">复制地址</button>' +
          '<span class="status" id="remoteStatus"></span>' +
        '</div>' +
        '<p class="muted" id="remoteHint" style="margin-top:12px">外网建议装 Tailscale：电脑和手机登录同一账号。</p>' +
        '<div class="hb-section" style="margin-top:16px">' +
          '<details class="mm-fold" id="pushRelayFold">' +
            '<summary><span>手机离线推送转发</span><span class="mm-fold-tip">穿透安卓杀后台 / 支持 iOS Bark</span></summary>' +
            '<div class="mm-fold-body" style="margin-top:10px">' +
              '<label class="check-inline" style="margin-bottom:8px;display:flex;align-items:center;gap:8px">' +
                '<input type="checkbox" id="pushRelayOn" /> 开启外部推送转发' +
              '</label>' +
              '<div class="form-grid">' +
                '<label>推送通道<select id="pushRelayProvider">' +
                  '<option value="ntfy">ntfy（自建或公开主题）</option>' +
                  '<option value="bark">Bark（iOS 原生推送）</option>' +
                  '<option value="webhook">通用 Webhook（JSON POST）</option>' +
                '</select></label>' +
                '<label>标题前缀<input id="pushRelayPrefix" type="text" maxlength="32" value="Veyra" placeholder="Veyra" /></label>' +
                '<label class="span-2">推送地址<input id="pushRelayUrl" type="url" spellcheck="false" autocomplete="off" placeholder="https://ntfy.sh/你的私密主题名" /></label>' +
                '<label class="span-2">Bearer 令牌<input id="pushRelayToken" type="password" autocomplete="off" placeholder="不需要鉴权可留空；已保存时留空保持不变" /></label>' +
              '</div>' +
              '<div class="form-actions" style="margin-top:10px">' +
                '<button type="button" id="pushRelaySave" data-feedback="save">保存推送配置</button>' +
                '<button type="button" id="pushRelayTest">发送测试推送</button>' +
                '<span class="status" id="pushRelayStatus"></span>' +
              '</div>' +
              '<p class="mm-note">完全可选。发 SSE 的同时异步顺手推一条摘要出去，不阻塞对话。</p>' +
            '</div>' +
          '</details>' +
        '</div>' +
        '</div>' +
        pane('look') +
        '<div class="hb-section">' +
          '<h3 class="hb-section-title">显示设置</h3>' +
          '<div class="form-grid">' +
            '<label>界面语言<select id="hbLang" data-no-i18n>' + i18nOptionsHtml() + '</select></label>' +
            '<label>字号<select id="hbSize"><option value="small">小</option><option value="normal">标准</option><option value="large">大</option></select></label>' +
            '<label>字体<select id="hbFont"><option value="">系统默认</option></select></label>' +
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
        '<div class="hb-section" id="hbCtxSection" hidden>' +
          '<details class="mm-fold" id="hbCtxFold">' +
            '<summary><span>桌宠情境感知</span><span class="mm-fold-tip">仅本地识别软件类型，不截图、不上传窗口内容</span></summary>' +
            '<div class="mm-fold-body" style="margin-top:10px">' +
              '<label class="check-inline" style="margin-bottom:8px;display:flex;align-items:center;gap:8px">' +
                '<input type="checkbox" id="hbCtxOn" /> 开启桌宠情境感知' +
              '</label>' +
              '<div class="form-grid">' +
                '<label>久坐提醒阈值（分钟）<input type="number" id="hbCtxFocus" min="45" max="180" step="5" value="90" /></label>' +
                '<label>深夜关心时间<input type="text" id="hbCtxNight" value="23:30" placeholder="23:30" /></label>' +
                '<label class="span-2">兴趣应用白名单<input type="text" id="hbCtxApps" placeholder="逗号分隔进程名，如 genshinimpact,starrail，留空不启用" autocomplete="off" spellcheck="false" /></label>' +
              '</div>' +
              '<label class="check-inline" style="margin-top:8px;display:flex;align-items:center;gap:8px">' +
                '<input type="checkbox" id="hbCtxLlm" /> 使用人设润色气泡' +
              '</label>' +
              '<p class="mm-note">仅在桌宠窗口运行且非全屏、非勿扰时轻声冒泡；自动跳过密码管理器、网银与无痕窗口，全局 45 分钟冷却、每日最多 4 条。</p>' +
            '</div>' +
          '</details>' +
        '</div>' +
        '</div>' +
        pane('cua') +
        '<div class="form-grid">' +
          '<label class="check-inline">' +
            '<input type="checkbox" id="hbCua" /> 允许她操作这台电脑' +
          '</label>' +
          '<label>什么时候问我<select id="hbCuaMode">' +
            '<option value="off">关掉</option>' +
            '<option value="ask-once">看屏不问，动手先问，同一目标同类操作 30 分钟内免问</option>' +
            '<option value="ask-each-turn">每次看屏 / 动手都问</option>' +
            '<option value="never-ask">不问</option></select></label>' +
        '</div>' +
        '<label class="check-inline"><input type="checkbox" id="hbCuaImages" /> 允许桌面截图和图像观察</label>' +
        '<p class="mm-note" id="hbCuaVision"></p>' +
        '<label class="check-inline" style="display:flex;flex-direction:row;align-items:center;gap:10px;margin-top:12px">' +
          '<input type="checkbox" id="hbToolConfirm" /> ' +
          '<span>执行高危工具前先问我</span>' +
        '</label>' +
        '<p class="mm-note" style="margin-top:4px">包括关闭程序、运行游戏脚本、写文件与桌面键鼠操作。此开关独立生效，同一步只问一次。</p>' +
        '</div>' +
        pane('schedules') +
          '<div class="hb-section">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3>一键预设模板</h3><span class="mm-pill">点击填入或微调</span></div>' +
              '<div class="mm-card-actions"><button type="button" id="scRefresh">刷新</button></div>' +
            '</div>' +
            '<div class="sc-preset-grid" id="scPresets">' +
              '<button type="button" class="sc-preset-card" data-preset="morning-briefing">' +
                '<span class="sc-preset-top"><b>早安简报</b><span class="sc-preset-time">每天 08:30</span></span>' +
                '<span class="sc-preset-desc">汇总天气、未完成待办与约定</span>' +
              '</button>' +
              '<button type="button" class="sc-preset-card" data-preset="evening-review">' +
                '<span class="sc-preset-top"><b>晚间复盘</b><span class="sc-preset-time">每天 22:00</span></span>' +
                '<span class="sc-preset-desc">回顾今日进展，整理明日提醒</span>' +
              '</button>' +
              '<button type="button" class="sc-preset-card" data-preset="weekly-digest">' +
                '<span class="sc-preset-top"><b>每周信息追踪</b><span class="sc-preset-time">周一 09:00</span></span>' +
                '<span class="sc-preset-desc">按关键词梳理一周动态</span>' +
              '</button>' +
            '</div>' +
          '</div>' +
          '<div class="hb-section">' +
            '<div class="mm-card-head">' +
              '<div class="mm-card-title"><h3 id="scFormTitle">新建定时任务</h3><span class="mm-pill" id="scEditHint">默认只读安全模式</span></div>' +
            '</div>' +
            '<input type="hidden" id="scId" value="" />' +
            '<div class="form-grid">' +
              '<label>任务名称<input type="text" id="scName" placeholder="例如：每日早安简报" autocomplete="off" /></label>' +
              '<label>执行模式<select id="scType"><option value="briefing">结构化简报</option><option value="agent_prompt">自由智能体指令</option></select></label>' +
              '<label>周期<select id="scKind">' +
                '<option value="daily">每天</option>' +
                '<option value="weekdays">工作日（周一～周五）</option>' +
                '<option value="weekends">周末（周六～周日）</option>' +
                '<option value="weekly">每周指定星期</option>' +
                '<option value="interval">每隔 N 分钟</option>' +
                '<option value="once">单次定点</option>' +
              '</select></label>' +
              '<label id="scAtWrap">执行时间<input type="time" class="sc-native-input" id="scAt" value="08:30" /></label>' +
              '<div id="scDaysWrap" class="sc-days-field span-2" hidden>' +
                '<span class="sc-field-label">重复星期</span>' +
                '<div class="sc-day-pills" id="scDayPills" role="group" aria-label="选择星期">' +
                  '<button type="button" class="sc-day-pill is-on" data-day="1" aria-pressed="true">一</button>' +
                  '<button type="button" class="sc-day-pill" data-day="2" aria-pressed="false">二</button>' +
                  '<button type="button" class="sc-day-pill" data-day="3" aria-pressed="false">三</button>' +
                  '<button type="button" class="sc-day-pill" data-day="4" aria-pressed="false">四</button>' +
                  '<button type="button" class="sc-day-pill" data-day="5" aria-pressed="false">五</button>' +
                  '<button type="button" class="sc-day-pill" data-day="6" aria-pressed="false">六</button>' +
                  '<button type="button" class="sc-day-pill" data-day="7" aria-pressed="false">日</button>' +
                '</div>' +
                '<input type="hidden" id="scDays" value="1" />' +
              '</div>' +
              '<label id="scIntWrap" hidden>间隔分钟（最少 15）<input type="number" id="scInterval" min="15" max="10080" value="60" /></label>' +
              '<label id="scOnceWrap" hidden>定点时间<input type="datetime-local" class="sc-native-input" id="scRunAt" /></label>' +
              '<label>错过补跑策略<select id="scMisfire"><option value="run_once_within_2h">2 小时内补跑 1 次</option><option value="skip">关机错过直接跳过</option></select></label>' +
            '</div>' +
            '<div id="scSourcesWrap" class="sc-sources-wrap">' +
              '<div class="sc-field-label">简报素材来源<span class="sc-field-hint">单源失败自动跳过</span></div>' +
              '<div class="sc-chip-row">' +
                '<label class="sc-chip"><input type="checkbox" class="sc-src" value="weather" checked /><span>今日天气</span></label>' +
                '<label class="sc-chip"><input type="checkbox" class="sc-src" value="todo" checked /><span>未完成待办</span></label>' +
                '<label class="sc-chip" title="同一轮到期的委托跟进会合并进简报，手动试跑不会触发跟进"><input type="checkbox" class="sc-src" value="profile_promises" checked /><span>长期档案约定与到点跟进</span></label>' +
                '<label class="sc-chip"><input type="checkbox" class="sc-src" value="kb_recent" /><span>本地知识库</span></label>' +
              '</div>' +
              '<label style="display:block;margin-top:8px">附带网页搜索关键词<textarea id="scWebQ" rows="2" placeholder="可选，每行一条，最多 2 条，留空不联网搜索"></textarea></label>' +
            '</div>' +
            '<label style="display:block;margin-top:8px">整理口吻 / 执行指令<textarea id="scPrompt" rows="3" placeholder="例如：用自然简短的口吻整理成早安简报，重点提醒今天要做的事。"></textarea></label>' +
            '<div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:8px">' +
              '<label class="check-inline"><input type="checkbox" id="scQuiet" checked /> 遵守勿扰时段</label>' +
              '<label class="check-inline"><input type="checkbox" id="scWork" /> 允许调用工作工具</label>' +
            '</div>' +
            '<div class="form-actions" style="margin-top:10px">' +
              '<button type="button" class="primary" id="scSave" data-feedback="save">保存任务</button>' +
              '<button type="button" id="scReset">清空重置</button>' +
              '<span class="status" id="scStatus"></span>' +
            '</div>' +
          '</div>' +
          '<div class="hb-section">' +
            '<div class="mm-card-head"><div class="mm-card-title"><h3>已配置任务</h3><span class="mm-pill" id="scCount">读取中…</span></div></div>' +
            '<div class="mem-list" id="scList"><p class="muted">读取中…</p></div>' +
          '</div>' +
          '<div class="hb-section">' +
            '<div class="mm-card-head"><div class="mm-card-title"><h3>最近执行记录</h3><span class="mm-pill">最近 20 条</span></div></div>' +
            '<div class="mem-list" id="scRuns"><p class="muted">暂无记录</p></div>' +
          '</div>' +
        '</div>' +
        '<div class="row hb-save"' + (hbTab === 'remote' || hbTab === 'schedules' ? ' hidden' : '') + '>' +
          '<span class="status" id="hbStatus"></span>' +
          '<button class="primary" id="hbSave" data-feedback="save">保存设置</button>' +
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
          if (saveRow) saveRow.hidden = key === 'remote' || key === 'schedules';
          if (key === 'schedules') loadSchedules();
        };
      });

      // —— 定时任务面板逻辑 ——
      let scPresetsCache = [];
      const scKindEl = document.getElementById('scKind');
      const scTypeEl = document.getElementById('scType');
      const syncScFields = () => {
        const k = scKindEl ? scKindEl.value : 'daily';
        const t = scTypeEl ? scTypeEl.value : 'briefing';
        const show = (id, on) => { const el = document.getElementById(id); if (el) el.hidden = !on; };
        show('scAtWrap', k !== 'once' && k !== 'interval');
        show('scDaysWrap', k === 'weekly');
        show('scIntWrap', k === 'interval');
        show('scOnceWrap', k === 'once');
        show('scSourcesWrap', t === 'briefing');
      };
      if (scKindEl) scKindEl.onchange = syncScFields;
      if (scTypeEl) scTypeEl.onchange = syncScFields;
      syncScFields();

      const syncDayPillsFromInput = () => {
        const raw = (document.getElementById('scDays').value || '').split(',').map((s) => s.trim()).filter(Boolean);
        const active = new Set(raw);
        panelEl.querySelectorAll('#scDayPills .sc-day-pill').forEach((btn) => {
          const on = active.has(btn.getAttribute('data-day'));
          btn.classList.toggle('is-on', on);
          btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
      };
      panelEl.querySelectorAll('#scDayPills .sc-day-pill').forEach((btn) => {
        btn.onclick = () => {
          const on = !btn.classList.contains('is-on');
          btn.classList.toggle('is-on', on);
          btn.setAttribute('aria-pressed', on ? 'true' : 'false');
          const picked = Array.from(panelEl.querySelectorAll('#scDayPills .sc-day-pill.is-on'))
            .map((b) => b.getAttribute('data-day'))
            .filter(Boolean);
          document.getElementById('scDays').value = picked.join(',');
        };
      });
      syncDayPillsFromInput();

      const fillScForm = (task, isPreset) => {
        document.getElementById('scId').value = isPreset ? '' : (task.id || '');
        document.getElementById('scName').value = task.name || '';
        const sched = task.schedule || {};
        const act = task.action || {};
        document.getElementById('scKind').value = sched.kind || 'daily';
        document.getElementById('scAt').value = sched.at || '08:30';
        document.getElementById('scDays').value = (sched.days || []).join(',');
        syncDayPillsFromInput();
        document.getElementById('scInterval').value = sched.interval_minutes || 60;
        const rawRunAt = (sched.run_at || '').trim();
        document.getElementById('scRunAt').value = rawRunAt ? rawRunAt.replace(' ', 'T').slice(0, 16) : '';
        document.getElementById('scType').value = act.type || 'briefing';
        document.getElementById('scPrompt').value = act.prompt || '';
        document.getElementById('scWebQ').value = (act.web_queries || []).join('\n');
        document.getElementById('scMisfire').value = task.misfire || 'run_once_within_2h';
        document.getElementById('scQuiet').checked = task.respect_quiet !== false;
        document.getElementById('scWork').checked = !!task.allow_work_tools;
        const srcs = new Set(act.sources || []);
        panelEl.querySelectorAll('.sc-src').forEach((cb) => { cb.checked = srcs.has(cb.value); });
        document.getElementById('scFormTitle').textContent = isPreset ? '从模板新建任务' : `编辑任务：${task.name || task.id}`;
        syncScFields();
      };

      const resetScForm = () => {
        fillScForm({
          name: '',
          schedule: { kind: 'daily', at: '08:30', days: [1], interval_minutes: 60, run_at: '' },
          action: { type: 'briefing', sources: ['weather', 'todo', 'profile_promises'], web_queries: [], prompt: '' },
          misfire: 'run_once_within_2h',
          respect_quiet: true,
          allow_work_tools: false,
        }, true);
        document.getElementById('scFormTitle').textContent = '新建定时任务';
      };

      const scResetBtn = document.getElementById('scReset');
      if (scResetBtn) scResetBtn.onclick = resetScForm;
      const scRefreshBtn = document.getElementById('scRefresh');
      if (scRefreshBtn) scRefreshBtn.onclick = () => loadSchedules();

      panelEl.querySelectorAll('#scPresets button[data-preset]').forEach((btn) => {
        btn.onclick = () => {
          const pid = btn.getAttribute('data-preset');
          const found = scPresetsCache.find((p) => p.id === pid);
          if (found) fillScForm(found, true);
        };
      });

      const scSaveBtn = document.getElementById('scSave');
      if (scSaveBtn) {
        scSaveBtn.onclick = async () => {
          const st = document.getElementById('scStatus');
          const sources = Array.from(panelEl.querySelectorAll('.sc-src:checked')).map((c) => c.value);
          const payload = {
            id: (document.getElementById('scId').value || '').trim(),
            name: (document.getElementById('scName').value || '').trim(),
            enabled: true,
            schedule: {
              kind: document.getElementById('scKind').value,
              at: (document.getElementById('scAt').value || '').trim(),
              days: (document.getElementById('scDays').value || '').trim(),
              interval_minutes: Number(document.getElementById('scInterval').value || 0),
              run_at: (document.getElementById('scRunAt').value || '').trim().replace('T', ' '),
            },
            action: {
              type: document.getElementById('scType').value,
              sources,
              web_queries: (document.getElementById('scWebQ').value || '').trim(),
              prompt: (document.getElementById('scPrompt').value || '').trim(),
            },
            misfire: document.getElementById('scMisfire').value,
            respect_quiet: !!document.getElementById('scQuiet').checked,
            allow_work_tools: !!document.getElementById('scWork').checked,
          };
          st.className = 'status';
          st.textContent = '保存中…';
          try {
            const resp = await fetch('/api/schedules', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(payload),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              st.className = 'status bad';
              st.textContent = data.error || '保存失败';
              return;
            }
            st.className = 'status good';
            window.VeyraFeatures.feedback.saved(scSaveBtn);
            st.textContent = '已保存';
            resetScForm();
            renderSchedules(data);
          } catch (err) {
            st.className = 'status bad';
            st.textContent = '保存失败：' + err;
          }
        };
      }

      const fmtCountdown = (sec) => {
        if (!sec || sec <= 0) return '即将执行';
        const h = Math.floor(sec / 3600);
        const m = Math.floor((sec % 3600) / 60);
        if (h >= 24) return `${Math.floor(h / 24)} 天 ${h % 24} 小时后`;
        if (h > 0) return `${h} 小时 ${m} 分钟后`;
        return `${Math.max(1, m)} 分钟后`;
      };

      function scheduleStatus(status, result, runId) {
        if (runId) {
          const queue = { running: '队列执行中', partial: '部分完成', succeeded: '全部完成', failed: '执行失败',
            stopped: '已停止', rejected: '未启动', skipped: '无需重复', needs_review: '待核对' };
          return queue[result] || '结果未核实';
        }
        // 旧记录只有 ok，不能根据当前任务类型或回复文字补判历史结果。
        if (result === 'generated') return '简报已生成';
        if (status === 'replied' || status === 'ok') return '已回复，结果未核实';
        if (status === 'empty' || status === 'error') {
          const reason = status === 'empty' ? '未收到正文' : '调度出错';
          if (result === 'failed') return '简报生成失败 · ' + reason;
          return result === 'unverified' ? reason + '，结果未核实' : reason;
        }
        if (status === 'skipped_quiet') return '勿扰时段未执行';
        if (status === 'skipped_misfire') return '错过执行时间';
        if (status === 'busy') return '对话忙，未执行';
        return status || '';
      }

      function renderSchedules(data) {
        scPresetsCache = data.presets || scPresetsCache;
        const listEl = document.getElementById('scList');
        const runsEl = document.getElementById('scRuns');
        const countEl = document.getElementById('scCount');
        if (!listEl) return;
        const tasks = data.tasks || [];
        if (countEl) {
          const on = tasks.filter((t) => t.enabled).length;
          countEl.textContent = tasks.length ? `${on}/${tasks.length} 个已启用` : '尚未配置';
        }
        if (!tasks.length) {
          listEl.innerHTML = '<p class="muted">还没有定时任务。可以点上方「早安简报」一键模板快速创建。</p>';
        } else {
          listEl.innerHTML = '';
          tasks.forEach((t) => {
            const nxt = t.enabled && t.next_run_at
              ? `${new Date(t.next_run_at * 1000).toLocaleString('zh-CN', { hour12: false })}（${fmtCountdown(t.countdown_seconds)}）`
              : '已暂停';
            const modeTag = (t.action || {}).type === 'briefing' ? '简报' : '智能体';
            const permTag = t.allow_work_tools ? '工作模式' : '只读';
            const stTag = t.running ? '运行中…' :
              scheduleStatus(t.last_status, t.last_result_status, t.last_run_id) || (t.enabled ? '待触发' : '已暂停');
            const row = document.createElement('div');
            row.className = 'version-row';
            row.innerHTML =
              '<div class="vhead">' +
                `<b>${escapeHtml(t.name)}</b>` +
                `<span class="mem-tag">${escapeHtml(t.schedule_label || '')}</span> ` +
                `<span class="mem-tag">${escapeHtml(modeTag)} · ${escapeHtml(permTag)}</span> ` +
                `<span class="mem-tag">${escapeHtml(stTag)}</span>` +
              '</div>' +
              `<div class="vnote">下次：${escapeHtml(nxt)}` +
                (t.last_summary ? `<br>上次摘要：${escapeHtml(t.last_summary)}` : '') +
              '</div>' +
              '<div class="vactions">' +
                `<button type="button" data-sc="run"${t.running ? ' disabled' : ''}>立即试跑</button>` +
                `<button type="button" data-sc="toggle">${t.enabled ? '暂停' : '启用'}</button>` +
                '<button type="button" data-sc="edit">编辑</button>' +
                '<button type="button" class="danger" data-sc="del">删除</button>' +
              '</div>';
            row.querySelector('[data-sc="run"]').onclick = async () => {
              await fetch(`/api/schedules/${encodeURIComponent(t.id)}/run`, { method: 'POST' });
              loadSchedules();
            };
            row.querySelector('[data-sc="toggle"]').onclick = async () => {
              await fetch(`/api/schedules/${encodeURIComponent(t.id)}/toggle`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ enabled: !t.enabled }),
              });
              loadSchedules();
            };
            row.querySelector('[data-sc="edit"]').onclick = () => fillScForm(t, false);
            row.querySelector('[data-sc="del"]').onclick = async () => {
              await fetch(`/api/schedules/${encodeURIComponent(t.id)}`, { method: 'DELETE' });
              loadSchedules();
            };
            listEl.appendChild(row);
          });
        }
        if (runsEl) {
          const runs = data.runs || [];
          if (!runs.length) {
            runsEl.innerHTML = '<p class="muted">暂无执行记录</p>';
          } else {
            runsEl.innerHTML = runs.map((r) => {
              const when = r.at ? new Date(r.at * 1000).toLocaleString('zh-CN', { hour12: false }) : '';
              return (
                '<div class="version-row">' +
                  `<div class="vhead"><b>${escapeHtml(r.task_name || r.task_id)}</b>` +
                  `<span class="mem-tag">${escapeHtml(scheduleStatus(r.status, r.result_status, r.run_id))}${r.manual ? ' · 试跑' : ''} · ${r.elapsed || 0}s</span>` +
                  `<span>${escapeHtml(when)}</span></div>` +
                  `<div class="vnote">${escapeHtml(r.summary || '')}</div>` +
                '</div>'
              );
            }).join('');
          }
        }
      }

      async function loadSchedules() {
        try {
          const data = await (await fetch('/api/schedules')).json();
          if (data && data.ok) renderSchedules(data);
        } catch (err) {
          const listEl = document.getElementById('scList');
          if (listEl) listEl.innerHTML = `<p class="muted">读取定时任务失败：${escapeHtml(String(err))}</p>`;
        }
      }
      if (hbTab === 'schedules') loadSchedules();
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
      const urlButton = document.getElementById('remoteSaveUrl');
      urlButton.onclick = async () => {
        remoteStatus.textContent = '保存中…';
        try {
          await postRemote({ url: remoteUrl.value.trim() });
          window.VeyraFeatures.feedback.saved(urlButton);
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
      const remoteCopy = document.getElementById('remoteCopy');
      remoteCopy.onclick = async () => {
        if (!remoteUrl.value) return;
        const ok = await window.VeyraFeatures.feedback.copy(remoteCopy, remoteUrl.value);
        remoteStatus.textContent = ok ? '已复制' : '复制失败，请手动复制';
        if (!ok) remoteUrl.select();
      };
      refreshRemote();

      // —— 手机离线推送转发（ntfy / Bark / Webhook）——
      const pushOn = document.getElementById('pushRelayOn');
      const pushProvider = document.getElementById('pushRelayProvider');
      const pushPrefix = document.getElementById('pushRelayPrefix');
      const pushUrl = document.getElementById('pushRelayUrl');
      const pushToken = document.getElementById('pushRelayToken');
      const pushSave = document.getElementById('pushRelaySave');
      const pushTest = document.getElementById('pushRelayTest');
      const pushStatus = document.getElementById('pushRelayStatus');
      const pushPlaceholders = {
        ntfy: 'https://ntfy.sh/你的私密主题名',
        bark: 'https://api.day.app/你的设备Key',
        webhook: 'https://example.com/webhook',
      };
      const syncPushPlaceholder = () => {
        if (!pushProvider || !pushUrl) return;
        pushUrl.placeholder = pushPlaceholders[pushProvider.value] || pushPlaceholders.ntfy;
      };
      if (pushProvider) pushProvider.onchange = syncPushPlaceholder;

      async function loadPushRelay() {
        if (!pushOn) return;
        try {
          const resp = await fetch('/api/push-relay');
          if (!resp.ok) return;
          const d = await resp.json();
          pushOn.checked = Boolean(d.enabled);
          if (pushProvider && d.provider) pushProvider.value = d.provider;
          if (pushPrefix) pushPrefix.value = d.title_prefix || 'Veyra';
          if (pushUrl) pushUrl.value = d.url || '';
          if (pushToken) {
            pushToken.value = '';
            pushToken.placeholder = d.has_token
              ? '已保存令牌（留空保持不变，填新值可覆盖）'
              : '不需要鉴权可留空';
          }
          syncPushPlaceholder();
        } catch (_) { /* 读取失败不阻塞其他设置 */ }
      }
      if (pushSave) {
        pushSave.onclick = async () => {
          pushStatus.className = 'status';
          pushStatus.textContent = '保存中…';
          try {
            const resp = await fetch('/api/push-relay', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                enabled: Boolean(pushOn && pushOn.checked),
                provider: pushProvider ? pushProvider.value : 'ntfy',
                url: pushUrl ? pushUrl.value.trim() : '',
                title_prefix: pushPrefix ? pushPrefix.value.trim() : 'Veyra',
                token: pushToken ? pushToken.value.trim() : '',
              }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              pushStatus.className = 'status bad';
              pushStatus.textContent = data.error || '保存失败';
              return;
            }
            pushStatus.className = 'status good';
            window.VeyraFeatures.feedback.saved(pushSave);
            pushStatus.textContent = '已保存';
            if (pushToken) pushToken.value = '';
            loadPushRelay();
          } catch (err) {
            pushStatus.className = 'status bad';
            pushStatus.textContent = '保存失败：' + String(err.message || err);
          }
        };
      }
      if (pushTest) {
        pushTest.onclick = async () => {
          pushStatus.className = 'status';
          pushStatus.textContent = '发送测试中…';
          try {
            const resp = await fetch('/api/push-relay/test', { method: 'POST' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.ok) {
              pushStatus.className = 'status bad';
              pushStatus.textContent = data.error || '测试发送失败';
              return;
            }
            pushStatus.className = 'status good';
            pushStatus.textContent = '测试推送已发出（HTTP ' + (data.status || 200) + '）';
          } catch (err) {
            pushStatus.className = 'status bad';
            pushStatus.textContent = '测试失败：' + String(err.message || err);
          }
        };
      }
      loadPushRelay();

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
        const fontSel = document.getElementById('hbFont');
        if (fontSel) {
          const fonts = Array.isArray(d.fonts) ? d.fonts : [];
          fontSel.innerHTML = '<option value="">系统默认</option>';
          fonts.forEach((f) => {
            const opt = document.createElement('option');
            opt.value = f.file;
            opt.textContent = f.label || f.file;
            fontSel.appendChild(opt);
          });
          const curFont = d.values.font_family || '';
          if (curFont && !fonts.some((f) => f.file === curFont)) {
            const opt = document.createElement('option');
            opt.value = curFont;
            opt.textContent = curFont;
            fontSel.appendChild(opt);
          }
          fontSel.value = curFont;
        }
        const cuaNow = d.values.cua_permission || 'off';
        document.getElementById('hbCuaMode').value = cuaNow;
        document.getElementById('hbCua').checked = cuaNow !== 'off';
        document.getElementById('hbCuaImages').checked = d.values.cua_images !== false;
        const toolConfirmEl = document.getElementById('hbToolConfirm');
        if (toolConfirmEl) toolConfirmEl.checked = Boolean(d.values.tool_confirm_prompt);
        const ctxSec = document.getElementById('hbCtxSection');
        if (ctxSec) ctxSec.hidden = !d.pet_supported;
        const ctxOn = document.getElementById('hbCtxOn');
        if (ctxOn) ctxOn.checked = Boolean(d.values.context_watch_enabled);
        const ctxFocus = document.getElementById('hbCtxFocus');
        if (ctxFocus) ctxFocus.value = d.values.context_focus_minutes || 90;
        const ctxNight = document.getElementById('hbCtxNight');
        if (ctxNight) ctxNight.value = d.values.context_night_hour || '23:30';
        const ctxApps = document.getElementById('hbCtxApps');
        if (ctxApps) ctxApps.value = d.values.context_apps || '';
        const ctxLlm = document.getElementById('hbCtxLlm');
        if (ctxLlm) ctxLlm.checked = Boolean(d.values.context_use_llm);
        // 称呼那两个在 data\config（settings.json），不在 ui_prefs 里
        const cfg = await (await fetch('/api/config')).json();
        const images = document.getElementById('hbCuaImages');
        const visionHint = () => {
          const model = cfg.desktop_vision_model;
          document.getElementById('hbCuaVision').textContent = !images.checked
            ? '仅用本地读取的控件文本。文本会交给聊天模型，不截取电脑画面。'
            : (model ? `观察画面交给 ${model}，不保存到聊天。 ` : '视觉模型不可用，只能读取控件文本。') +
              '要求发给你的截图会保存到聊天，不作为观察图交给模型。';
        };
        images.onchange = visionHint;
        visionHint();
        document.getElementById('hbOwnerTitle').value = cfg.owner_title || '';
        document.getElementById('hbOwnerName').value = cfg.owner_name || '';
      } catch (_) { /* 读不到就用默认 */ }
      const cuaBox = document.getElementById('hbCua');
      const cuaMode = document.getElementById('hbCuaMode');
      cuaBox.onchange = () => {
        if (cuaBox.checked) {
          const cuaConfirmText =
            '把电脑借给她？\n\n她能做的：看你的屏幕、移动鼠标点击、打字、切换窗口。\n' +
            '检测到你接手时，本轮桌面操作会暂停。已发出的动作可能仍会完成。\n' +
            '请选好确认方式，检查要操作的窗口。关闭页面后设置仍然保留，可随时在这里关掉。';
          const ok = window.confirm(window.VeyraI18n ? window.VeyraI18n.t(cuaConfirmText) : cuaConfirmText);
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
      ['hbLang', 'hbSize', 'hbFont', 'hbName', 'hbOwnerTitle', 'hbOwnerName',
       'hbCua', 'hbCuaMode', 'hbCuaImages', 'hbToolConfirm',
       'hbCtxOn', 'hbCtxFocus', 'hbCtxNight', 'hbCtxApps', 'hbCtxLlm'].forEach((id) => {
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
            font_family: (document.getElementById('hbFont') && document.getElementById('hbFont').value) || '',
            bot_nickname: (document.getElementById('hbName').value || '').trim(),
            cua_permission: document.getElementById('hbCuaMode').value,
            cua_images: document.getElementById('hbCuaImages').checked,
            tool_confirm_prompt: Boolean(
              document.getElementById('hbToolConfirm')
              && document.getElementById('hbToolConfirm').checked
            ),
            context_watch_enabled: Boolean(
              document.getElementById('hbCtxOn')
              && document.getElementById('hbCtxOn').checked
            ),
            context_focus_minutes: Number(
              (document.getElementById('hbCtxFocus') && document.getElementById('hbCtxFocus').value) || 90
            ),
            context_night_hour: (
              (document.getElementById('hbCtxNight') && document.getElementById('hbCtxNight').value) || '23:30'
            ).trim(),
            context_apps: (
              (document.getElementById('hbCtxApps') && document.getElementById('hbCtxApps').value) || ''
            ).trim(),
            context_use_llm: Boolean(
              document.getElementById('hbCtxLlm')
              && document.getElementById('hbCtxLlm').checked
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
          window.VeyraFeatures.feedback.saved(hbSaveBtn);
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
