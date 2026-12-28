// 伙伴任务中心。只在展开时加载逐款战报，切换面板或人格时丢弃旧响应。
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.tasks = function (ctx) {
    const { panelEl, escapeHtml, confirmDialog } = ctx;
    const plans = window.VeyraPanels.planCards(ctx, request);
    const labels = {
      running: '进行中', pending: '待执行', succeeded: '全部完成', partial: '部分完成',
      failed: '执行失败', stopped: '已停止', needs_review: '待核对', skipped: '无需重复',
      rejected: '未启动', not_started: '未启动',
      draft: '待确认', waiting: '等我处理', paused: '已暂停', completed: '已完成', cancelled: '已取消',
    };
    const origins = { schedule: '定时任务', trial: '定时试跑', manager: '游戏管家', chat: '聊天', retry: '失败重试' };
    const filters = { all: '全部', waiting: '等我处理', running: '进行中', ended: '已结束' };
    const esc = (v) => escapeHtml(String(v ?? ''));
    const when = (at) => new Date(at * 1000).toLocaleString('zh-CN', { hour12: false });
    let generation = 0, revision = 0, selected = '', filter = 'all', busy = false;
    let tasks = [], detail = null, message = '';
    let enabled = false, settingRevision = null;

    async function request(url, body) {
      const resp = await fetch(url, body ? {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      } : {});
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        const err = new Error(data.error || '暂时无法读取任务，请刷新重试');
        err.status = resp.status;
        throw err;
      }
      return data;
    }

    function group(t) {
      if (t.status === 'running') return 'running';
      if (t.kind) return ['completed', 'cancelled'].includes(t.status) ? 'ended' : 'waiting';
      return ['needs_review', 'failed', 'partial', 'rejected'].includes(t.status) ? 'waiting' : 'ended';
    }

    function badge(item) {
      const stopping = item.status === 'running' && item.stop_requested_at;
      const title = stopping ? '正在停止' : labels[item.status] || '结果未核实';
      return `<span class="task-state" data-state="${esc(item.status)}">${esc(title)}</span>`;
    }

    function gameHtml(game, index) {
      const report = game.report;
      const logs = report && Array.isArray(report.tail_logs) ? report.tail_logs.join('\n') : '';
      const reason = game.error && game.error !== game.summary ? `<p>${esc(game.error)}</p>` : '';
      const evidence = report ? `<details class="task-report"><summary>查看战报 · ${esc(report.duration_s)} 秒</summary>
          <small>${esc(report.started_at)} 至 ${esc(report.finished_at)} · 退出码 ${esc(report.exit_code ?? '未知')}</small>
          ${report.summary && report.summary !== game.summary ? `<p>${esc(report.summary)}</p>` : ''}
          ${logs ? `<pre>${esc(logs)}</pre>` : ''}</details>` :
        (game.report_ref ? '<small>原战报已过期或不可用，已保留摘要</small>' : '');
      const review = enabled && game.status === 'needs_review' ?
        `<div class="task-row"><button data-action="done" data-game="${index}">已核对完成</button>
        <button data-action="missing" data-game="${index}">确认未完成</button></div>` : '';
      return `<div class="task-game"><div class="task-row"><strong>${esc(game.name)}</strong>
        ${game.status === 'succeeded' ? '<span class="task-state" data-state="succeeded">成功</span>' : badge(game)}</div>
        ${game.summary ? `<p>${esc(game.summary)}</p>` : ''}${reason}${evidence}${review}</div>`;
    }

    function historyHtml(run, index) {
      const failed = run.games.filter(g => g.status === 'failed');
      const retry = enabled && !index && ['failed', 'partial'].includes(run.status) && failed.length ?
        `<button class="task-primary" data-action="retry">仅重试${esc(failed.map(g => g.name).join('、'))}</button>` : '';
      const previous = index ? `<small>${esc(origins[run.origin])} · ${esc(when(run.started_at))}</small>${badge(run)}` : '';
      return `<section class="task-run"><div class="task-row"><b>第 ${esc(run.attempt)} 次执行</b>${previous}</div>
        <small class="task-reference">执行编号 <code>${esc(run.id)}</code></small>
        ${index ? `<p>${esc(run.summary)}</p>` : ''}${run.games.map(gameHtml).join('')}${retry}</section>`;
    }

    function card(t) {
      const open = t.id === selected;
      if (t.kind) {
        const line = t.kind === 'draft' ? '检查资料与步骤，确认后建单' :
          [`已完成 ${t.done}/${t.total} 步`, t.next_title].filter(Boolean).join(' · ');
        return `<article class="task-card">
          ${open && detail ? '<div data-plan-card></div>' : `<div class="task-row">
            <strong class="task-title">${esc(t.goal || '新委托')}</strong>${badge(t)}</div><p>${esc(line)}</p>`}
          <div class="task-row"><small>伙伴委托 · ${esc(when(t.updated_at))}</small>
          <button data-expand="${esc(t.id)}" aria-expanded="${open}">${open ? '收起详情' : t.kind === 'draft' ? '检查草稿' : '查看详情'}</button>
          </div></article>`;
      }
      const content = open && detail ? detail.runs.map(historyHtml).join('') : '';
      const summary = t.status !== 'running' ? t.summary : t.stop_requested_at ?
        '已请求停止，正在等待脚本退出和队列收尾' : (t.current_game ? '正在执行 ' + t.current_game : '队列已启动');
      return `<article class="task-card"><div class="task-row">
        <strong class="task-title">${esc(t.goal)}</strong>${badge(t)}</div>
        <p>${esc(summary)}</p><div class="task-row">
        <small>${esc(origins[t.origin] || '日常队列')} · ${esc(when(t.started_at))}</small>
        <button data-expand="${esc(t.id)}" aria-expanded="${open}">${open ? '收起详情' : '查看详情'}</button>
        ${t.status === 'running' && !t.stop_requested_at ?
          `<button class="task-stop" data-stop="${esc(t.id)}">停止队列</button>` : ''}
        </div>${content}</article>`;
    }

    function paint() {
      const visible = tasks.filter(t => filter === 'all' || group(t) === filter);
      const tabs = Object.entries(filters).map(([key, name]) =>
        `<button data-filter="${key}" aria-pressed="${key === filter}">${name} ${key === 'all' ?
          tasks.length : tasks.filter(t => group(t) === key).length}</button>`).join('');
      const empty = tasks.length || !enabled ? '这里暂时没有任务' : '还没有委托。可以在聊天里交代一件事，或在这里新建步骤。';
      panelEl.innerHTML = `<div class="task-center"><div class="task-row"><h2>任务中心</h2>
        ${enabled ? '<button class="task-primary" data-new-plan>＋ 新建委托</button>' : ''}
        <button data-refresh>刷新</button></div>
        ${settingRevision !== null ? `<div class="task-row task-setting">
          <div><strong>伙伴委托</strong><small>${enabled ? '所有伙伴共用 · 跟进按各自的约定发送' :
            '仅查看历史 · 仍可聊天和手动跑日常，重新开启后需另行确认跟进'}</small></div>
          <button type="button" role="switch" aria-label="伙伴委托" aria-checked="${enabled}" data-toggle-plans>
            ${enabled ? '已开启' : '已关闭'}</button></div>` : ''}
        <div class="task-row task-tabs">${tabs}</div>
        <div role="status">${esc(message)}</div>
        ${visible.map(card).join('') || `<p class="task-empty">${empty}</p>`}</div>`;
      panelEl.querySelector('[data-refresh]').onclick = () => refresh();
      const toggle = panelEl.querySelector('[data-toggle-plans]');
      if (toggle) toggle.onclick = togglePlans;
      const create = panelEl.querySelector('[data-new-plan]');
      if (create) create.onclick = async () => {
        const view = generation;
        try {
          const data = await request('/api/tasks/drafts', {});
          if (view !== generation) return;
          filter = 'all';
          selected = data.id;
          return refresh();
        } catch (err) {
          if (view === generation) { message = err.message; paint(); }
        }
      };
      const root = panelEl.querySelector('[data-plan-card]');
      if (root) void plans.mount(root, { ...detail, readOnly: !enabled }, (id, note) => {
        selected = id;
        filter = 'all';
        return refresh(note);
      });
      for (const el of panelEl.querySelectorAll('[data-filter]')) el.onclick = () => {
        filter = el.dataset.filter;
        paint();
      };
      for (const el of panelEl.querySelectorAll('[data-expand]')) el.onclick = () => {
        selected = selected === el.dataset.expand ? '' : el.dataset.expand;
        detail = null;
        return refresh();
      };
      for (const el of panelEl.querySelectorAll('[data-stop]')) el.onclick = () =>
        act('stop', tasks.find(t => t.id === el.dataset.stop));
      for (const el of panelEl.querySelectorAll('[data-action]')) el.onclick = () =>
        act(el.dataset.action, tasks.find(t => t.id === selected), el.dataset.game);
      if (busy) for (const el of panelEl.querySelectorAll('button')) el.disabled = true;
    }

    async function togglePlans() {
      if (busy) return;
      const view = generation;
      const body = { enabled: !enabled, revision: settingRevision };
      const question = enabled ?
        '关闭所有伙伴的委托？将停用跟进、定时日常和失败重试，撤销未使用的授权。历史会保留，正在运行的游戏可以手动停止。' :
        '为所有伙伴开启委托？原跟进时间仍需重新确认，已有的定时日常规则按各自设置生效。';
      let submitted = false;
      busy = true;
      try {
        if (!(await confirmDialog(question)) || view !== generation) return;
        submitted = true;
        await request('/api/tasks/settings', body);
        if (view !== generation) return;
        plans.reset();
        message = body.enabled ? '已开启伙伴委托。请逐项核对跟进时间。' : '已关闭伙伴委托。';
      } catch (err) {
        if (view === generation) message = err.message;
      } finally {
        if (view === generation) {
          busy = false;
          if (submitted) await refresh(message);
        }
      }
    }

    async function act(action, task, index) {
      if (busy || !task) return;
      const view = generation;
      const body = { version: task.version };
      let question = '';
      if (action === 'retry') {
        const names = detail.runs[0].games.filter(g => g.status === 'failed').map(g => g.name);
        question = '仅重试' + names.join('、') + '？今日已完成的游戏会自动跳过。';
      } else if (action !== 'stop') {
        const game = detail.runs[0].games[index];
        body.game_id = game.game_id;
        body.succeeded = action === 'done';
        question = `确认${game.name}${body.succeeded ? '已完成' : '未完成'}？只保存核对结果，不会启动游戏。`;
        action = 'review';
      }
      busy = true;
      try {
        if (question && !(await confirmDialog(question))) return;
        if (view !== generation) return;
        message = action === 'stop' ? '正在请求停止…' : '正在提交…';
        paint();
        const data = await request(`/api/tasks/${task.id}/runs/${task.run_id}/${action}`, body);
        if (view !== generation) return;
        message = data.message;
        if (action !== 'stop') filter = 'all';
      } catch (err) {
        if (view === generation) message = err.message;
      } finally {
        if (view === generation) {
          busy = false;
          await refresh(message);
        }
      }
    }

    async function refresh(note = '') {
      if (busy) return;
      const version = ++revision;
      try {
        const data = await request('/api/tasks');
        if (version !== revision) return;
        const active = data.tasks.find(t => t.id === selected);
        const result = active ? await request('/api/tasks/' + selected) : null;
        if (version !== revision) return;
        tasks = data.tasks;
        enabled = data.enabled === true;
        settingRevision = data.revision ?? null;
        detail = result && result.task;
        if (!active) selected = '';
        else if (active.version !== detail.version) return refresh(note);
        message = note;
      } catch (err) {
        if (version !== revision) return;
        tasks = [];
        enabled = false;
        settingRevision = null;
        detail = null;
        message = err.message;
      }
      paint();
    }

    function close() {
      plans.reset();
      if (panelEl.dataset.panel === 'tasks') panelEl.innerHTML = '';
      generation++;
      revision++;
      busy = false;
      tasks = [];
      selected = '';
      detail = null;
      filter = 'all';
      message = '';
    }

    function render() {
      close();
      panelEl.innerHTML = '<p role="status">正在读取任务…</p>';
      return refresh();
    }

    function onTask(ev) {
      if (ev?.action === 'settings') {
        plans.reset();
        if (panelEl.dataset.panel === 'tasks') return refresh();
        return;
      }
      if (panelEl.dataset.panel === 'tasks') {
        if (!plans.editing()) return refresh();
      } else return plans.show(ev);
    }
    return { render, refresh, close, onTask, restore: plans.show };
  };
})();
