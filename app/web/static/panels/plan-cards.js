// 聊天与任务中心共用同一张委托卡。每次确认只推进当前步骤。
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.planCards = function ({ panelEl, confirmDialog, setPanel }, request) {
    const dock = document.getElementById('planDock');
    const labels = { draft: '待确认', waiting: '等我处理', pending: '待开始', paused: '已暂停',
      completed: '已完成', cancelled: '已取消', running: '进行中', failed: '未完成',
      succeeded: '已完成', needs_review: '待核对', interrupted: '已中断', stopped: '已停止' };
    const kinds = { '': '本人参与', kb_read: '只读分析', game_queue_run: '游戏日常' };
    const frequencies = { none: '不跟进', once: '仅一次', daily: '每天' };
    const actions = { edit: '编辑计划', save: '确认委托', pause: '暂停', resume: '恢复委托', cancel: '取消委托',
      advance: '一起继续', complete: '我已完成这一步', reschedule: '调整跟进', review: '确认本步未完成', discard: '丢弃草稿',
      defer: '保存时间', silence: '停止跟进', mute_today: '今天不再提醒', snooze: '30 分钟后再提醒',
      stop: '停止本次队列', back: '返回详情', close: '收起', show: '详情' };
    const events = { create: '创建', confirm: '确认计划', edit: '修改计划', participate: '本人参与', manual: '开始执行', record_outcome: '保存结果',
      grant: '单次授权', retry: '确认重试', reschedule: '调整跟进', stop_requested: '请求停止', review_game: '核对游戏',
      followup: '跟进', skip_followup: '跳过跟进', disable: '关闭伙伴委托', restore: '从备份恢复' };
    const terminal = t => ['completed', 'cancelled'].includes(t.status);
    const current = t => t.steps.find(s => s.status !== 'succeeded');
    const clock = (at, offset) => {
      if (!at || typeof at === 'string') return at || '';
      const shift = (Number(offset.slice(1, 3)) * 60 + Number(offset.slice(4))) * (offset[0] === '-' ? -1 : 1);
      return new Date((at + shift * 60) * 1000).toISOString().slice(0, 16);
    };
    // 重绘时表单值仍然是文本。标签和属性名只由模板指定，控件值单独赋值。
    function node(tag, cls, ...children) {
      const el = document.createElement(tag);
      if (cls) el.className = cls;
      for (const child of children) {
        if (child != null && child !== false) el.append(typeof child === 'number' ? String(child) : child);
      }
      return el;
    }
    const div = (cls, ...children) => node('div', cls, ...children);
    const text = (tag, value, cls) => {
      const el = node(tag, cls);
      el.textContent = String(value ?? '');
      return el;
    };
    function button(attr, value, cls, ...content) {
      const el = node('button', cls, ...content);
      el.type = 'button';
      el.setAttribute('data-' + attr, String(value));
      return el;
    }
    const btn = (action, label, cls) => button('plan-do', action, cls, label || actions[action]);
    function input(label, key, value, type = 'text', fixed = false) {
      const el = node('input');
      el.dataset.field = key;
      el.type = type;
      el.disabled = fixed;
      el.value = value ?? '';
      return node('label', '', label, el);
    }
    function select(label, key, values, selected, fixed = false) {
      const el = node('select');
      el.dataset.field = key;
      el.disabled = fixed;
      for (const [id, name] of Object.entries(values)) {
        const option = text('option', name);
        option.setAttribute('value', id);
        option.selected = id === selected;
        el.append(option);
      }
      return node('label', '', label, el);
    }

    function form(t, choices) {
      const outline = div('plan-outline');
      const steps = t.steps.map((s, i) => {
        const fixed = s.status === 'succeeded';
        const options = choices[s.tool] || [];
        const match = options.find(o => o.target === s.target);
        const missing = s.tool && !match && !fixed;
        const name = missing ? (s.tool === 'kb_read' ? '待选资料' : '待选游戏') :
          (match?.label || s.target || '本人参与');
        outline.append(button('jump', i, missing ? 'is-missing' : '',
          text('b', (i + 1) + ' · ' + (s.title || '未命名步骤')), text('span', name)));
        const targets = Object.create(null);
        targets[''] = s.tool === 'kb_read' ? '请选择已索引文件' : '请选择游戏';
        for (const o of options) targets[o.target] = o.label;
        if (fixed && s.target) targets[s.target] = s.target;
        const line = div('plan-step',
          div('task-row', text('b', '第 ' + (i + 1) + ' 步'),
            fixed ? text('small', '已完成 · 保留原始记录') :
              t.steps.length > 1 && button('remove', i, '', '移除')),
          div('plan-fields', input('步骤名称', 'title', s.title, 'text', fixed),
            select('执行方式', 'tool', kinds, s.tool || '', fixed)),
          input('完成条件', 'criteria', s.criteria, 'text', fixed),
          s.tool ? select(s.tool === 'kb_read' ? '只读资料' : '目标游戏', 'target', targets, s.target, fixed) : null,
          missing ? text('small', '还缺第 ' + (i + 1) + ' 步的' + (s.tool === 'kb_read' ?
            '资料。请先在知识库中同步文件。' : '游戏。请先在游戏管家中添加。'), 'plan-missing') : null);
        line.dataset.step = String(i);
        return line;
      });
      return div('plan-editor', outline,
        input('委托目标', 'goal', t.goal), input('整体完成条件', 'criteria', t.criteria),
        div('plan-fields', input('事项时间', 'due_at', clock(t.due_at, t.utc_offset), 'datetime-local'),
          input('时区 · UTC 偏移', 'utc_offset', t.utc_offset),
          select('跟进频率', 'cadence', frequencies, t.cadence),
          input('下次跟进', 'follow_up_at', clock(t.follow_up_at, t.utc_offset), 'datetime-local'),
          input('停止跟进', 'reminder_until', clock(t.reminder_until, t.utc_offset), 'datetime-local')),
        text('small', '选定频率并保存后，当前伙伴会按约定时间询问进度，独立于主动问候开关。勿扰或忙碌时最多延后两小时，不跨日补发。每一步仍需单独确认。'),
        ...steps, div('task-row plan-save', button('add', '', '', '＋ 添加步骤'),
          btn('save', t.kind === 'draft' ? '确认委托' : '保存修改', 'task-primary'),
          btn(t.kind === 'draft' ? 'discard' : 'back')));
    }

    function readForm(root, t) {
      const value = (container, key) => container.querySelector(`[data-field="${key}"]`)?.value || '';
      const updated = { ...t };
      for (const k of ['goal','criteria','due_at','utc_offset','follow_up_at','cadence','reminder_until'])
        updated[k] = value(root, k);
      updated.steps = Array.from(root.querySelectorAll('[data-step]')).map((el, i) => {
        const tool = value(el, 'tool');
        return { title: value(el, 'title'), criteria: value(el, 'criteria'), tool,
          target: tool === t.steps[i].tool ? value(el, 'target') : '', status: t.steps[i].status };
      });
      return updated;
    }

    function primary(t) {
      const s = current(t);
      if (terminal(t) || !s || (t.readOnly && s.status !== 'running')) return '';
      if (s.status === 'needs_review') return s.tool === 'kb_read' ? btn('review') : '';
      if (s.status === 'running') {
        if (s.tool !== 'game_queue_run') return '';
        return t.runs[0]?.stop_requested_at ? text('small', '正在停止') : btn('stop');
      }
      if (t.status === 'paused') return btn('resume');
      return btn('advance', !s.tool ? '一起继续' : s.tool === 'kb_read' ? '确认分析' : '确认启动游戏', 'task-primary');
    }

    function followupActions(t) {
      if (terminal(t) || t.readOnly) return '';
      const now = Date.now() / 1000;
      const later = t.events[0]?.action === 'followup' && (!t.reminder_until || now + 1800 < t.reminder_until);
      const mute = t.followup_enabled && !(t.muted_until > now);
      return later || mute ? div('task-row', later && btn('snooze'), mute && btn('mute_today')) : null;
    }

    function detail(t, proposal) {
      const at = v => clock(v, t.utc_offset).replace('T', ' ');
      const s = current(t);
      const locked = ['running', 'needs_review'].includes(s?.status);
      const times = [t.due_at ? '事项 ' + at(t.due_at) : '',
        t.cadence === 'daily' ? '每天 ' + t.reminder_time : frequencies[t.cadence],
        t.follow_up_at ? '下次 ' + at(t.follow_up_at) : '', t.reminder_until ? '截止 ' + at(t.reminder_until) : ''
      ].filter(Boolean).join(' · ');
      const steps = t.steps.map(step => {
        const run = t.runs.find(r => r.step === step.position);
        const line = div('plan-step', div('task-row',
          text('b', step.position + '. ' + step.title), text('small', kinds[step.tool] + ' · ' + labels[step.status])),
          text('p', step.criteria), step.target ? text('small', step.target) : null);
        if (step.output) line.append(node('details', 'plan-result', text('summary', '查看成果'), text('pre', step.output)));
        for (const game of run?.games || []) {
          const row = text('p', game.name + ' · ' + (game.summary || labels[game.status]));
          if (game.status === 'needs_review' && !terminal(t) && !t.readOnly) {
            row.append(btn('verified', '核对已完成'), btn('missing', '核对未完成'));
          }
          line.append(row);
        }
        if (run?.error) line.append(text('p', run.error, 'plan-missing'));
        return line;
      });
      const recent = t.events.slice(0,5).map(e => text('p',
        at(e.at) + ' · ' + (events[e.action] || labels[e.action] || actions[e.action] || e.action) + ' ' + (e.reason || '')));
      const manage = terminal(t) || t.readOnly ? null : div('task-row',
        !locked && !s?.tool && t.status !== 'paused' && btn('complete'),
        !locked && btn('edit'), t.status !== 'paused' && btn('pause'),
        btn('reschedule'), btn('cancel', '', 'task-stop'));
      const timeForm = !terminal(t) && proposal?.action === 'reschedule' ?
        div('plan-editor', input('只调整下一次跟进 · UTC' + t.utc_offset, 'when',
          proposal.when || clock(t.follow_up_at, t.utc_offset), 'datetime-local'),
          div('task-row', btn('defer', '', 'task-primary'), t.follow_up_at ? btn('silence') : null, btn('back'))) : null;
      return div('plan-detail', text('p', '完成条件 · ' + (t.criteria || '')),
        text('small', 'UTC' + t.utc_offset + ' · ' + times),
        t.follow_up_at && !t.followup_enabled && !t.readOnly ? text('p', '此计划未启用跟进。请在「调整跟进」中确认时间。') : null,
        t.muted_until > Date.now() / 1000 ? text('p', '今天不再提醒，到 ' + at(t.muted_until) + ' 结束静默。') : null,
        t.followup_enabled && proposal?.action === 'silence' ? btn('silence') : null,
        followupActions(t), timeForm, ...steps, manage,
        node('details', 'plan-result', text('summary', '最近操作'), ...recent));
    }

    let dockId = '', generation = 0, editingRoot = null;
    function reset() {
      generation++;
      dockId = '';
      editingRoot = null;
      if (dock) { dock.hidden = true; dock.replaceChildren(); }
    }

    async function mount(root, task, change, proposal = null) {
      const initial = generation;
      const live = () => initial === generation && (root === dock || panelEl.contains(root));
      let t = task, choices = {}, busy = false;
      if (t.readOnly && t.kind === 'draft') {
        t = { ...t, events: [], runs: [], steps: t.steps.map((s, i) => ({ ...s, position: i + 1, status: 'draft' })) };
      }
      let editing = !t.readOnly && (t.kind === 'draft' || proposal?.action === 'edit');
      let expanded = root !== dock || editing || (proposal?.action && !['show', 'refresh'].includes(proposal.action));
      const report = message => {
        const el = root.querySelector('[data-notice]');
        if (el) el.textContent = message;
      };
      async function edit() {
        editingRoot = root;
        try {
          choices = (await request('/api/tasks/options')).options;
        } catch (err) {
          if (live()) editingRoot = null;
          throw err;
        }
        editing = expanded = true;
      }
      function paint() {
        if (!live()) return;
        const s = current(t);
        const count = t.steps.filter(item => item.status === 'succeeded').length;
        const badge = text('span', labels[t.status] + ' · ' + count + '/' + t.steps.length, 'task-state');
        badge.dataset.state = t.status;
        const heading = div('task-row', text('strong', t.goal || '新委托', 'task-title'), badge,
          root === dock && btn('dismiss', '×'));
        const content = div('plan-content', heading);
        if (editing) {
          content.append(form(t, choices));
        } else {
          content.append(div('task-row plan-next', text('span', terminal(t) ? labels[t.status] :
            '下一步 · ' + (s?.title || '核对成果')), primary(t), root === dock && btn(expanded ? 'close' : 'show')));
          if (['pause','cancel','complete','resume','mute_today','silence'].includes(proposal?.action)) {
            content.append(text('p', '请在下方确认「' + actions[proposal.action] + '」。'));
          }
          if (expanded) content.append(detail(t, proposal));
          else if (t.events[0]?.action === 'followup') {
            const followup = followupActions(t);
            if (followup) content.append(followup);
          }
        }
        const notice = div('');
        notice.dataset.notice = '';
        notice.setAttribute('role','status');
        content.append(notice);
        root.replaceChildren(content);
        for (const el of root.querySelectorAll('[data-plan-do]')) el.onclick = () => act(el.dataset.planDo);
        if (!editing) return;
        for (const el of root.querySelectorAll('[data-jump]')) el.onclick = () => {
          root.querySelector(`[data-step="${el.dataset.jump}"]`).scrollIntoView({ block: 'nearest' });
        };
        const syncOutline = () => {
          const steps = readForm(root, t).steps;
          root.querySelectorAll('[data-jump]').forEach((el, i) => {
            const step = steps[i];
            const match = (choices[step.tool] || []).find(o => o.target === step.target);
            el.querySelector('b').textContent = (i + 1) + ' · ' + (step.title || '未命名步骤');
            if (match) el.querySelector('span').textContent = match.label;
            if (step.tool && !match) el.querySelector('span').textContent = step.tool === 'kb_read' ? '待选资料' : '待选游戏';
            el.classList.toggle('is-missing', !!step.tool && !match && step.status !== 'succeeded');
            const warning = root.querySelector(`[data-step="${i}"]`).querySelector('.plan-missing');
            if (warning) warning.hidden = !!match;
          });
        };
        for (const el of root.querySelectorAll('[data-field="title"],[data-field="target"]')) el.onchange = syncOutline;
        root.querySelector('[data-add]').onclick = () => {
          t = readForm(root, t);
          t.steps.push({ title: '', criteria: '', tool: '', target: '' });
          paint();
        };
        for (const el of root.querySelectorAll('[data-remove]')) el.onclick = () => {
          t = readForm(root, t);
          t.steps.splice(Number(el.dataset.remove), 1);
          paint();
        };
        for (const el of root.querySelectorAll('[data-field="tool"]')) el.onchange = () => {
          t = readForm(root, t);
          paint();
        };
      }
      async function act(action) {
        if (busy || !live()) return;
        if (action === 'dismiss') { reset(); return; }
        if (action === 'show' || action === 'close') {
          expanded = action === 'show';
          proposal = null;
          paint();
          return;
        }
        busy = true;
        try {
          if (action === 'edit') { await edit(); paint(); return; }
          if (action === 'back') {
            editingRoot = null;
            t = task; editing = false; proposal = null; paint(); return;
          }
          if (action === 'reschedule') {
            proposal = { action }; paint(); return;
          }
          let body = { version: t.version };
          const step = current(t);
          let question = { cancel: '取消整个委托并清除后续跟进？', discard: '丢弃这份未确认的草稿？',
            mute_today: '跳过今天剩余的提醒？之后的约定不变。', snooze: '把下一次跟进改到 30 分钟后？',
            review: '确认没有取得成果？后续重试需要再次确认。', silence: '停止这项委托的跟进？未完成步骤会保留。',
            complete: '确认本人已完成「' + (step?.title || '') + '」？' }[action];
          let path = action;
          if (action === 'save') {
            const data = readForm(root, t);
            for (const field of ['goal','criteria','steps','due_at','utc_offset','follow_up_at','reminder_until','cadence'])
              body[field] = data[field];
          } else if (action === 'advance' && step.tool) {
            question = step.tool === 'kb_read' ?
              `仅本次读取「${step.target}」的索引内容，并交给当前配置的模型分析？会使用前步成果，保存分析结果和原文短引，不修改文件。` :
              `确认启动「${step.target}」的日常脚本？仅执行这一步。`;
          } else if (action === 'defer' || action === 'silence') {
            path = 'reschedule';
            body.when = action === 'silence' ? '' : root.querySelector('[data-field="when"]').value;
            if (!body.when && action === 'defer') throw new Error('请指定新的跟进时间');
          } else if (['stop','verified','missing'].includes(action)) {
            const run = t.runs[0];
            path = 'runs/' + run.id + (action === 'stop' ? '/stop' : '/review');
            if (action !== 'stop') {
              body.game_id = run.games[0].game_id;
              body.succeeded = action === 'verified';
              question = '确认该游戏' + (body.succeeded ? '已完成' : '未完成') + '？只保存核对结果。';
            }
          }
          if (question && !(await confirmDialog(question))) return;
          if (!live()) return;
          report('正在提交…');
          const response = await request(`/api/tasks/${t.id}/${path}`, body);
          if (!live()) return;
          editingRoot = null;
          if (action === 'advance' && !step.tool) {
            setPanel('chat');
            return;
          }
          await change(response.id ?? t.id);
        } catch (err) {
          report(err.message);
          root.querySelector('[data-notice]')?.scrollIntoView?.({ block: 'nearest' });
          if (err.status === 409 && live() && !editing) await change(t.id, err.message);
        } finally {
          busy = false;
        }
      }
      try {
        if (editing) await edit();
        paint();
      } catch (err) {
        if (live()) root.textContent = err.message;
      }
    }

    async function show(event = {}) {
      if (!dock || (panelEl.dataset.panel && panelEl.dataset.panel !== 'chat')) return;
      if (editingRoot === dock && (!event.action || event.action === 'refresh')) return;
      const serial = ++generation;
      try {
        let id = event.id || dockId;
        if (!id) {
          const data = await request('/api/tasks');
          if (serial !== generation) return;
          if (data.enabled === false) return reset();
          id = data.tasks.find(t => (t.kind === 'personal' || t.kind === 'draft') && !terminal(t))?.id;
        }
        if (!id || serial !== generation) return;
        const { task, enabled } = await request('/api/tasks/' + id);
        if (serial !== generation || !task.kind) return;
        if (enabled === false) return reset();
        if (event.version && event.version !== task.version) event = {};
        dockId = id;
        editingRoot = null;
        dock.hidden = false;
        await mount(dock, task, (next) => { reset(); return next ? show({ id: next }) : null; }, event);
      } catch (_) {
        if (serial === generation) reset();
      }
    }
    return { mount, show, reset, editing: () => !!editingRoot && (editingRoot === dock || panelEl.contains(editingRoot)) };
  };
})();
