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

    async function renderUsage() {
      panelEl.innerHTML = '<h2>用量</h2><p class="muted">读取中…</p>';
      let data = null;
      try {
        data = await (await fetch('/api/usage?days=7')).json();
      } catch (err) {
        panelEl.innerHTML = '<h2>用量</h2><p class="status bad">读不出来：' + (err.message || err) + '</p>';
        return;
      }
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
          '<p class="muted">还没有记录</p>' +
          `<p class="muted">价格表：${data.prices_path || '(未生成)'}（内置，随仓库更新）</p>`;
        return;
      }
      const card = (label, item) =>
        '<div class="usage-card">' +
        `<span class="muted">${label}</span><b>${fmtMoney(item.cost)}</b>` +
        `<span class="muted">${fmtTokens((item.prompt || 0) + (item.completion || 0))} tokens` +
        (item.turns ? ` · ${item.turns} 轮` : '') +
        '</span></div>';
      const peak = Math.max(0.000001, ...daySeries.map((d) => d.cost || 0));
      // 按用途分开：chat = 聊天；memory = 摘要 / 事实抽取 / 档案整理（走副 API）
      const sourceLabel = { chat: '对话', memory: '摘要 · 档案' };
      const sourceCards = (data.sources || [])
        .map((item) => card(sourceLabel[item.source] || item.source, item))
        .join('');
      const bars = daySeries
        .map((item) => {
          // 用 px 而不是百分比：父级高度是 auto 的时候，百分比高度会被算成 0
          const height = Math.max(3, Math.round(((item.cost || 0) / peak) * 86));
          const tokens = fmtTokens((item.prompt || 0) + (item.completion || 0));
          const tip = `${item.date}：${tokens} tokens，${fmtMoney(item.cost)}`;
          return `<div class="usage-bar" title="${tip}"><i style="height:${height}px"></i><span>${item.date.slice(5)}</span></div>`;
        })
        .join('');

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
          const pct = Math.max(2, Math.round(share * 100));
          const on = item.model === usageModel;
          return (
            `<button type="button" class="usage-model${on ? ' on' : ''}" data-model="${esc(item.model)}"` +
            ` title="${on ? '再点一次看全部' : '只看这个模型'}">` +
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
        ((data.sources || []).length > 1
          ? '<h3 style="margin:18px 0 8px;font-size:14px">按用途</h3><div class="usage-cards">' + sourceCards + '</div>'
          : '') +
        `<div class="usage-bars">${bars}</div>` +
        '<h3 style="margin:18px 0 8px;font-size:14px">分模型</h3>' +
        `<div class="usage-models">${rows}</div>` +
        `<p class="muted">价格表：${data.prices_path}（内置，随仓库更新）` +
        (data.prices_override ? `；本机覆盖：${data.prices_override}` : '') +
        `；匹配：${data.prices_match === 'exact' ? '精确' : '前缀'}。${data.note || ''}</p>`;

      panelEl.querySelectorAll('.usage-model').forEach((btn) => {
        btn.onclick = () => {
          const name = btn.dataset.model || '';
          usageModel = usageModel === name ? '' : name;
          paintUsage();
        };
      });
    }

    return renderUsage;
  };
})();
