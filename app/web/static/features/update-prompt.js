// 桌面端更新提醒：启动时看一次，有新版本就弹窗。
// 「立即更新并重启」复用设置页那套应用内覆盖更新（download → status → apply），
// 下载中可以暂停/继续/取消；代理沿用设置页的「网络代理」。
(() => {
  const ua = navigator.userAgent || '';
  // 手机壳 / 手机浏览器不处理桌面端更新
  if (window.Capacitor || /Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return;

  const POLL_MS = 700;
  const MAX_POLLS = 1800; // 约 21 分钟

  const $ = (id) => document.getElementById(id);
  let timer = null;
  let phaseNow = 'idle';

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

  function controls(phase) {
    phaseNow = phase || 'idle';
    const pause = $('updatePause');
    const cancel = $('updateCancel');
    const now = $('updateNow');
    const skip = $('updateSkip');
    const downloading = phaseNow === 'downloading' || phaseNow === 'paused';
    if (pause) {
      pause.hidden = !downloading;
      pause.textContent = phaseNow === 'paused' ? '继续下载' : '暂停下载';
      pause.disabled = false;
    }
    if (cancel) cancel.hidden = !downloading;
    if (now) {
      now.hidden = downloading || phaseNow === 'ready';
      now.disabled = downloading || phaseNow === 'ready';
    }
    if (skip) skip.hidden = downloading || phaseNow === 'ready';
  }

  function stopPolling() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  function fail(message) {
    stopPolling();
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
    controls('failed');
  }

  function cancelled(message) {
    stopPolling();
    const box = $('updateProgressBox');
    if (box) box.hidden = true;
    setProgress(0, '');
    const now = $('updateNow');
    if (now) {
      now.disabled = false;
      now.textContent = '立即更新并重启';
    }
    const skip = $('updateSkip');
    if (skip) skip.disabled = false;
    const error = $('updateError');
    if (error) {
      error.hidden = false;
      error.textContent = message || '已取消下载';
    }
    controls('idle');
  }

  function renderStatus(status) {
    const phase = String((status && status.state) || '');
    if (phase === 'downloading' || phase === 'paused') {
      const pct = Number(status.percent || 0);
      const size = status.total > 0
        ? `${mb(status.downloaded)} / ${mb(status.total)} (${pct}%)`
        : mb(status.downloaded);
      setProgress(pct, phase === 'paused' ? `已暂停 · ${size}` : `正在下载 ${size}`);
      controls(phase);
      return true;
    }
    return false;
  }

  async function startUpdate() {
    const now = $('updateNow');
    const box = $('updateProgressBox');
    const error = $('updateError');
    if (!now || now.disabled) return;
    if (error) error.hidden = true;
    if (box) box.hidden = false;
    setProgress(0, '正在准备下载…');
    controls('downloading');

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
      if (phase === 'downloading' || phase === 'paused') {
        if (phase === 'paused') ticks = 0; // 暂停不计算超时
        renderStatus(status);
        return;
      }
      if (phase === 'ready') {
        stopPolling();
        setProgress(100, '下载完成，正在覆盖并重启…');
        controls('ready');
        try {
          await postJson('/api/app/update/apply', {});
          if (now) now.textContent = '正在重启…';
        } catch (err) {
          fail(err.message);
        }
        return;
      }
      if (phase === 'cancelled') {
        cancelled('已取消下载');
        return;
      }
      if (phase === 'failed') {
        fail(status.error || '下载失败');
      }
    }, POLL_MS);
  }

  async function togglePause() {
    const pause = $('updatePause');
    if (!pause || pause.disabled) return;
    const target = phaseNow === 'paused'
      ? '/api/app/update/resume'
      : '/api/app/update/pause';
    try {
      const data = await postJson(target, {});
      const status = data && data.state && typeof data.state === 'object' ? data.state : data;
      renderStatus(status);
    } catch (err) {
      fail(err.message);
    }
  }

  async function cancelDownload() {
    try {
      await postJson('/api/app/update/cancel', {});
    } catch (err) {
      fail(err.message);
      return;
    }
    cancelled('已取消下载');
  }

  function render(info) {
    const mask = $('updateMask');
    if (!mask) return;
    $('updateTitle').textContent = `发现新版本 v${info.latest}`;
    $('updateSub').textContent =
      `当前 v${info.current || '?'} · ${info.install_mode === 'installer' ? '安装版' : '便携版'}` +
      ' · 更新前会自动备份数据';
    $('updateNotes').textContent = String(info.notes || '更新后就能用上最新的修复和功能。').trim();
    const error = $('updateError');
    if (error) error.hidden = true;
    const box = $('updateProgressBox');
    if (box) box.hidden = true;
    controls('idle');
    $('updateSkip').onclick = async () => {
      try {
        await postJson('/api/ui', { update_skip_version: info.latest });
      } catch (err) {
        // 服务端没存上也不拦着这次关闭
      }
      mask.hidden = true;
    };
    $('updateNow').onclick = () => startUpdate();
    $('updatePause').onclick = () => togglePause();
    $('updateCancel').onclick = () => cancelDownload();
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
