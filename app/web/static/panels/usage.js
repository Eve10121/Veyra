// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.usage = function (ctx) {
    const { panelEl, esc } = ctx;

    // —— 用量：每轮记账，按天汇总 ——
    function fmtTokens(value) {
      const n = Number(value || 0);
      if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
      if (n >= 1e4) return (n / 1e3).toFixed(1) + 'k';
      return String(Math.round(n));
    }

    function fmtMoney(value) {
      const n = Number(value || 0);
      if (!n) return '$0';
      if (n < 0.01) return '$' + n.toFixed(4);
      return '$' + n.toFixed(2);
    }

    // 用量面板：点「分模型」里的一行 = 只看这个模型；再点一次回到全部
    let usageData = null;
    let usageModel = '';
    let usageMetric = '';

    async function renderUsage() {
      panelEl.innerHTML = '<h2>用量</h2><p class="muted">读取中…</p>';
      const loading = panelEl.querySelector('h2');
      let data = null;
      try {
        const response = await fetch('/api/usage?days=7');
        data = await response.json();
        if (!response.ok || data.error) throw new Error(data.error || '请求失败');
      } catch (err) {
        if (panelEl.querySelector('h2') !== loading) return;
        panelEl.innerHTML = '<h2>用量</h2><p class="status bad">读取失败：' + esc(err.message || String(err)) + '</p>';
        return;
      }
      if (panelEl.querySelector('h2') !== loading) return;
      usageData = data;
      // 之前选中的模型不在了（账本清过）就自动回到全部
      if (usageModel && !(data.models || []).some((item) => item.model === usageModel)) {
        usageModel = '';
      }
      paintUsage();
    }

    function usageScope() {
      const data = usageData || {};
      const models = data.models || [];
      const selected = usageModel ? models.find((item) => item.model === usageModel) || null : null;
      const daySeries = selected ? selected.days || [] : data.days || [];
      const sum = (list) =>
        list.reduce(
          (acc, item) => ({
            cost: acc.cost + (item.cost || 0),
            prompt: acc.prompt + (item.prompt || 0),
            completion: acc.completion + (item.completion || 0),
            turns: acc.turns + (item.turns || 0),
          }),
          { cost: 0, prompt: 0, completion: 0, turns: 0 }
        );
      const todayList = daySeries.slice(-1);
      const today = todayList.length ? todayList[0] : { cost: 0, prompt: 0, completion: 0, turns: 0 };
      const week = sum(daySeries);
      const total = selected
        ? {
            cost: selected.cost || 0,
            prompt: selected.prompt || 0,
            completion: selected.completion || 0,
            turns: selected.turns || 0,
          }
        : data.total || { cost: 0, prompt: 0, completion: 0, turns: 0 };
      return { data, models, selected, daySeries, today, week, total };
    }

    function paintUsage() {
      const scope = usageScope();
      const { data, models, selected, daySeries } = scope;
      const total = scope.total;
      if (!(data.total || {}).turns) {
        panelEl.innerHTML =
          '<h2>用量</h2>' +
          '<div class="form-card"><h3>还没有记录</h3><p class="muted">开始对话后，这里会显示每天的用量和各模型的费用。</p></div>' +
          `<p class="muted">价格表：${esc(data.prices_path || '(未生成)')}</p>`;
        return;
      }
      const card = (label, item) =>
        '<div class="usage-card">' +
        `<span class="muted">${label}</span><b>${fmtMoney(item.cost)}</b>` +
        `<span class="muted">${fmtTokens((item.prompt || 0) + (item.completion || 0))} tokens` +
        (item.turns ? ` · ${item.turns} 轮` : '') +
        '</span></div>';
      const sourceLabel = { chat: '对话', memory: '摘要 · 档案' };
      const sourceCards = (data.sources || [])
        .map((item) => card(esc(sourceLabel[item.source] || item.source), item))
        .join('');
      const fields = { cost: '费用', tokens: 'Tokens', turns: '轮次' };
      const metric = usageMetric || (scope.week.cost > 0 ? 'cost' : 'tokens');
      const valueOf = item => metric === 'tokens'
        ? Number(item.prompt || 0) + Number(item.completion || 0)
        : Number(item[metric] || 0);
      const peak = Math.max(0.000001, ...daySeries.map(valueOf));
      const daily = daySeries.map(item =>
        esc(item.date) + ' · ' + fmtMoney(item.cost) + ' · ' +
        fmtTokens((item.prompt || 0) + (item.completion || 0)) + ' tokens · ' +
        Number(item.turns || 0) + ' 轮'
      );
      const points = daySeries.map((d, i) => [
        700 * (i + .5) / daySeries.length,
        114 - 104 * valueOf(d) / peak,
      ]);
      const path = points.map(([x, y]) => x.toFixed(2) + ' ' + y.toFixed(2)).join(' L');
      const chart = daySeries.length ? (
        '<section class="usage-chart" aria-label="近七天趋势">' +
          '<div class="usage-heading"><h3>近 7 天</h3><div role="group" aria-label="统计指标">' +
          Object.entries(fields).map(([key, label]) =>
            '<button type="button" data-metric="' + key + '" aria-pressed="' + (metric === key) + '">' + label + '</button>'
          ).join('') + '</div></div>' +
          '<p class="usage-scope">' + esc(usageModel || '全部模型') + '</p>' +
          '<div class="usage-plot"><svg aria-hidden="true" viewBox="0 0 700 124" preserveAspectRatio="none">' +
            '<defs><linearGradient id="usageFill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".31"/><stop offset="1" stop-color="currentColor" stop-opacity=".01"/></linearGradient></defs>' +
            '<path d="M' + path + ' V124 H' + points[0][0] + ' Z" fill="url(#usageFill)"/>' +
            '<path d="M' + path + '" stroke="currentColor" stroke-width="2.5" vector-effect="non-scaling-stroke" stroke-linejoin="round" fill="none"/></svg>' +
            daySeries.map((item, i) => '<button type="button" class="usage-point" aria-label="' + daily[i] +
              '" aria-pressed="' + (i === daySeries.length - 1) + '" style="--y:' + points[i][1] + 'px"><i></i>' +
              '<span>' + esc(item.date.slice(5).replace('-', '/')) + '</span></button>').join('') +
          '</div><output class="usage-day">' + daily[daily.length - 1] + '</output>' +
        '</section>') : '<p class="muted">最近 7 天暂无用量</p>';

      // 占比：优先按花费，价格没配就退回按 token
      const costBase = models.reduce((s, m) => s + (m.cost || 0), 0);
      const tokenBase = models.reduce((s, m) => s + (m.prompt || 0) + (m.completion || 0), 0);
      const rows = models
        .map((item) => {
          const known = (data.prices_known || {})[item.model];
          const tokens = (item.prompt || 0) + (item.completion || 0);
          const share = costBase > 0
            ? (item.cost || 0) / costBase
            : tokenBase > 0 ? tokens / tokenBase : 0;
          const pct = Math.round(share * 100);
          const on = item.model === usageModel;
          return (
            `<button type="button" class="usage-model${on ? ' on' : ''}" data-model="${esc(item.model)}"` +
            ` aria-pressed="${on}" title="${on ? '再点一次看全部' : '只看这个模型'}">` +
            `<b>${esc(item.model)}</b>` +
            `<span class="um-meta">${fmtTokens(item.prompt)} 入 / ${fmtTokens(item.completion)} 出</span>` +
            `<span class="um-cost">${known === false ? '价格未配置' : fmtMoney(item.cost)}</span>` +
            `<i class="um-share" style="width:${pct}%"></i>` +
            '</button>'
          );
        })
        .join('');

      panelEl.innerHTML =
        '<h2>用量</h2>' +
        '<div class="usage-cards">' +
        card('今天', scope.today) +
        card('近 7 天', scope.week) +
        card(selected ? '该模型累计' : '累计', total) +
        '</div>' +
        chart +
        (!selected && (data.sources || []).length > 1
          ? '<h3 style="margin:18px 0 8px;font-size:14px">按用途</h3><div class="usage-cards">' + sourceCards + '</div>'
          : '') +
        '<h3 style="margin:18px 0 8px;font-size:14px">分模型</h3>' +
        `<div class="usage-models">${rows}</div>` +
        `<p class="muted">价格表：${esc(data.prices_path || '')}` +
        (data.prices_override ? `；本机覆盖：${esc(data.prices_override)}` : '') +
        `；匹配：${data.prices_match === 'exact' ? '精确' : '前缀'}。${esc(data.note || '')}</p>`;

      panelEl.querySelectorAll('[data-metric]').forEach(btn => {
        btn.onclick = () => {
          usageMetric = btn.dataset.metric;
          paintUsage();
          panelEl.querySelector('[data-metric="' + usageMetric + '"]')?.focus({ preventScroll: true });
        };
      });
      const buttons = panelEl.querySelectorAll('.usage-point');
      buttons.forEach((btn, i) => {
        const show = () => {
          buttons.forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
          panelEl.querySelector('.usage-day').innerHTML = daily[i];
        };
        btn.onclick = btn.onfocus = btn.onmouseenter = show;
        btn.onkeydown = e => {
          if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
          e.preventDefault();
          buttons[(i + (e.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length].focus();
        };
      });

      panelEl.querySelectorAll('.usage-model').forEach((btn) => {
        btn.onclick = () => {
          const name = btn.dataset.model || '';
          usageModel = usageModel === name ? '' : name;
          paintUsage();
          Array.from(panelEl.querySelectorAll('.usage-model')).find(row => row.dataset.model === name)?.focus?.({ preventScroll: true });
        };
      });
    }

    return renderUsage;
  };
})();
