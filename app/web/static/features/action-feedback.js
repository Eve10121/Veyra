// 伙伴模式的就地反馈。保留按钮本身、原始文案与焦点，连续操作只保留最后一次计时。
(() => {
  const pending = new WeakMap();
  const copies = new WeakMap();

  function clear(button) {
    copies.delete(button);
    const previous = pending.get(button);
    if (!previous) return;
    clearTimeout(previous.timer);
    if (previous.label == null) button.removeAttribute('aria-label');
    else button.setAttribute('aria-label', previous.label);
    delete button.dataset.result;
    pending.delete(button);
  }

  // 再次提交（包括验证未通过）时不要延续上一次保存的勾号。
  document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-feedback="save"]');
    if (button) clear(button);
  }, true);

  function show(button, message, ok) {
    if (!button || button.isConnected === false) return;
    clear(button);
    const label = button.getAttribute('aria-label');
    button.dataset.result = ok ? 'done' : 'failed';
    button.setAttribute('aria-label', message);
    pending.set(button, { label, timer: setTimeout(() => clear(button), 1400) });
  }

  // 手机用局域网 HTTP 连接时可能没有 Clipboard API。仅在用户点击后尝试原生复制。
  function legacyCopy(text) {
    const focus = document.activeElement;
    const area = document.createElement('textarea');
    area.readOnly = true;
    area.value = text;
    area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
    document.body.append(area);
    try {
      area.select();
      return document.execCommand('copy');
    } finally {
      area.remove();
      focus?.focus?.({ preventScroll: true });
    }
  }

  async function copy(button, text) {
    if (!button || !text) return false;
    clear(button);
    const token = {};
    copies.set(button, token);
    let ok = false;
    try {
      if (window.navigator.clipboard?.writeText) {
        await window.navigator.clipboard.writeText(text);
        ok = true;
      } else {
        ok = legacyCopy(text);
      }
    } catch (_) { /* 权限被拒绝时不显示成功勾号 */ }
    if (copies.get(button) === token) {
      copies.delete(button);
      show(button, ok ? '已复制' : '复制失败', ok);
    }
    return ok;
  }

  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.feedback = {
    copy, clear,
    saved: button => show(button, '已保存', true),
    // 保留原文引用供右键和最近一轮操作复用，不把长 Markdown 再写入 DOM。
    messageText: new WeakMap(),
  };
})();
