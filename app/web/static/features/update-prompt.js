// 桌面端更新提醒：启动时看一次，有新版本就弹窗。
// 「立即更新并重启」复用设置页那套应用内覆盖更新（download → status → apply）。
(() => {
  const ua = navigator.userAgent || '';
  // 手机壳 / 手机浏览器不处理桌面端更新
  if (window.Capacitor || /Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return;

  const POLL_MS = 700;
  const MAX_POLLS = 520; // 约 6 分钟

  const $ = (id) => document.getElementById(id);
  let timer = null;

  async function getJson(url) {
    const resp = await fetch(url, { cache: 'no-store' });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  async function postJson(url, body) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.error) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function mb(bytes) {
    return (Number(bytes || 0) / 1048576).toFixed(1) + ' MB';
  }

  function setProgress(percent, text) {
    const fill = $('updateProgressFill');
    if (fill) fill.style.width = Math.max(0, Math.min(100, Number(percent) || 0)) + '%';
    const label = $('updateProgressText');
    if (label && text) label.textContent = text;
  }

  function fail(message) {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    const box = $('updateProgressBox');
    if (box) box.hidden = true;
    const now = $('updateNow');
    if (now) {
      now.disabled = false;
      now.textContent = '重试';
    }
    const skip = $('updateSkip');
    if (skip) skip.disabled = false;
    const error = $('updateError');
    if (error) {
      error.hidden = false;
      error.textContent = message || '更新失败，请重试';
    }
  }

  async function startUpdate() {
    const now = $('updateNow');
    const skip = $('updateSkip');
    const box = $('updateProgressBox');
    const error = $('updateError');
    if (!now || now.disabled) return;
    now.disabled = true;
    if (skip) skip.disabled = true;
    now.textContent = '正在下载…';
    if (error) error.hidden = true;
    if (box) box.hidden = false;
    setProgress(0, '正在准备下载…');

    try {
      await postJson('/api/app/update/download', {});
    } catch (err) {
      fail(err.message);
      return;
    }

    let ticks = 0;
    timer = setInterval(async () => {
      ticks += 1;
      if (ticks > MAX_POLLS) {
        fail('下载超时，请稍后再试');
        return;
      }
      let data;
      try {
        data = await getJson('/api/app/update/status');
      } catch (err) {
        return; // 重启时服务断开，属正常
      }
      // status 接口直接把 state 对象返回；兼容外面再包一层 {state: {...}} 的写法
      const status = data && data.state && typeof data.state === 'object' ? data.state : data;
      const phase = String((status && status.state) || '');
      if (phase === 'downloading') {
        const pct = Number(status.percent || 0);
        setProgress(pct, status.total > 0
          ? `正在下载 ${mb(status.downloaded)} / ${mb(status.total)} (${pct}%)`
          : `正在下载 ${mb(status.downloaded)}`);
      } else if (phase === 'ready') {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        setProgress(100, '下载完成，正在覆盖并重启…');
        try {
          await postJson('/api/app/update/apply', {});
          now.textContent = '正在重启…';
        } catch (err) {
          fail(err.message);
        }
        return;
      } else if (phase === 'failed') {
        fail(status.error || '下载失败');
      }
    }, POLL_MS);
  }

  function render(info) {
    const mask = $('updateMask');
    if (!mask) return;
    $('updateTitle').textContent = `发现新版本 v${info.latest}`;
    $('updateSub').textContent =
      `当前 v${info.current || '?'} · ${info.install_mode === 'installer' ? '安装版' : '便携版'}` +
      ' · 更新前会自动备份数据';
    $('updateNotes').textContent = String(info.notes || '更新后就能用上最新的修复和功能。').trim();
    $('updateSkip').onclick = async () => {
      try {
        await postJson('/api/ui', { update_skip_version: info.latest });
      } catch (err) {
        // 服务端没存上也不拦着这次关闭
      }
      mask.hidden = true;
    };
    $('updateNow').onclick = () => startUpdate();
    mask.hidden = false;
  }

  async function boot() {
    try {
      const [info, ui] = await Promise.all([
        getJson('/api/app/update'),
        getJson('/api/ui').catch(() => ({ values: {} })),
      ]);
      if (!info || !info.ok || !info.has_update || !info.can_apply) return;
      const skipped = String((ui && ui.values && ui.values.update_skip_version) || '');
      if (skipped && skipped === String(info.latest)) return;
      render(info);
    } catch (err) {
      // 更新检查失败不该影响启动
    }
  }

  window.__veyraUpdatePrompt = { boot, render };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => setTimeout(boot, 1200));
  } else {
    setTimeout(boot, 1200);
  }
})();
