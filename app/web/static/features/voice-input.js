// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：语音输入按钮、热键控制与状态提示
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.voiceInput = function (ctx) {
    const {
      input,
      micBtn,
      hintEl,
      hotkeyStatus,
      hotkeyStatusText,
      hotkeyCancel,
      getVoicePrefs,
      getBusy,
      getPanelEl,
      setPanel,
      send,
    } = ctx;

    let micBusy = false;
    let micSource = '';
    let micStartPromise = null;
    let micStopPromise = null;
    let micCancelRequested = false;
    let micTimer = null;

    // 按住说话手势：指针捕获后小幅滑出按钮不中断；上滑 ≥56px 取消，回落 <44px 恢复（12px 迟滞）
    const SLIDE_CANCEL_PX = 56;
    const SLIDE_RESTORE_PX = 44;
    const SHORT_PRESS_MS = 350;
    let pressHolding = false;
    let pressPointerId = null;
    let pressStartY = 0;
    let pressStartedAt = 0;
    let slideCancel = false;
    let voiceHud = null;
    let voiceHudTimer = null;
    let voiceHudStartedAt = 0;

    function vibrate(ms) {
      try {
        if (navigator && typeof navigator.vibrate === 'function') navigator.vibrate(ms);
      } catch (_) { /* 震动不可用不影响录音 */ }
    }

    function ensureVoiceHud() {
      if (voiceHud) return voiceHud;
      const hud = document.createElement('div');
      hud.id = 'voiceHud';
      hud.className = 'voice-hud';
      hud.hidden = true;
      hud.setAttribute('role', 'status');
      hud.setAttribute('aria-live', 'polite');
      hud.innerHTML =
        '<span class="voice-hud-dot" aria-hidden="true"></span>' +
        '<span class="voice-hud-time">00:00</span>' +
        '<span class="voice-hud-text">松开发送 · 上滑取消</span>';
      const host = (micBtn && micBtn.closest && micBtn.closest('.app')) || document.body;
      host.appendChild(hud);
      voiceHud = hud;
      return hud;
    }

    function paintVoiceHud() {
      if (!voiceHud) return;
      const elapsed = Math.max(0, Date.now() - voiceHudStartedAt);
      const total = Math.floor(elapsed / 1000);
      const mm = String(Math.floor(total / 60)).padStart(2, '0');
      const ss = String(total % 60).padStart(2, '0');
      const timeEl = voiceHud.querySelector('.voice-hud-time');
      if (timeEl) timeEl.textContent = `${mm}:${ss}`;
    }

    function showVoiceHud() {
      const hud = ensureVoiceHud();
      hud.hidden = false;
      hud.classList.remove('is-cancel');
      voiceHudStartedAt = Date.now();
      paintVoiceHud();
      if (voiceHudTimer) clearInterval(voiceHudTimer);
      voiceHudTimer = setInterval(paintVoiceHud, 500);
    }

    function hideVoiceHud() {
      if (voiceHudTimer) {
        clearInterval(voiceHudTimer);
        voiceHudTimer = null;
      }
      if (voiceHud) {
        voiceHud.hidden = true;
        voiceHud.classList.remove('is-cancel');
      }
    }

    function setSlideCancel(on) {
      const next = Boolean(on);
      if (slideCancel === next) return;
      slideCancel = next;
      if (voiceHud) {
        voiceHud.classList.toggle('is-cancel', slideCancel);
        const textEl = voiceHud.querySelector('.voice-hud-text');
        if (textEl) {
          textEl.textContent = slideCancel ? '松开手指，取消发送' : '松开发送 · 上滑取消';
        }
      }
      if (slideCancel) vibrate(10);
    }

    function releasePointerCapture() {
      if (!micBtn || pressPointerId === null) return;
      try {
        if (typeof micBtn.releasePointerCapture === 'function') {
          micBtn.releasePointerCapture(pressPointerId);
        }
      } catch (_) { /* 已释放 */ }
    }

    function endButtonPress() {
      pressHolding = false;
      slideCancel = false;
      releasePointerCapture();
      pressPointerId = null;
      hideVoiceHud();
    }

    function micLabel(text, disabled) {
      if (!micBtn) return;
      // 按钮里现在是 <svg> 图标：文字只写进 title / aria-label，
      // 直接 textContent 会把图标冲掉（"听着…" 那种状态改用红色+呼吸动画表达）
      const label = text && text !== '语音' ? text : '按住说话';
      micBtn.title = label;
      micBtn.setAttribute('aria-label', label);
      micBtn.disabled = !!disabled;
    }

    function flashHint(text) {
      if (!hintEl) return;
      if (!hintEl.dataset.original) hintEl.dataset.original = hintEl.innerHTML;
      hintEl.textContent = text;
      clearTimeout(micTimer);
      micTimer = setTimeout(() => {
        hintEl.innerHTML = hintEl.dataset.original;
      }, 6000);
    }

    function setHotkeyStatus(visible, text, canCancel) {
      if (!hotkeyStatus) return;
      if (hotkeyStatusText && text) hotkeyStatusText.textContent = text;
      if (hotkeyCancel) hotkeyCancel.hidden = canCancel === false;
      hotkeyStatus.hidden = !visible;
    }

    function resetMicUi(source) {
      micBusy = false;
      micSource = '';
      micStartPromise = null;
      micCancelRequested = false;
      if (micBtn) micBtn.classList.remove('recording');
      hideVoiceHud();
      micLabel('语音');
      if (source === 'hotkey') setHotkeyStatus(false);
    }

    async function startMic(event, source) {
      if (micBusy || ctx.inCall?.()) return false;
      if (!window.MineAgentVoice) {
        flashHint('语音模块没加载（先跑 tools\\asr-fetch.py 再重启）');
        return false;
      }
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      micBusy = true;
      micSource = source;
      micCancelRequested = false;
      if (micBtn) {
        micBtn.classList.add('recording');
        micLabel('听着…');
      }
      if (source === 'hotkey') {
        const releaseText = getVoicePrefs().voice_mode === 'toggle' ? '再次按热键停止' : '松开热键发送';
        setHotkeyStatus(true, `正在倾听…（${releaseText} / 点此取消）`, true);
      }
      let starting = null;
      try {
        starting = window.MineAgentVoice.start();
        micStartPromise = starting;
        await starting;
        if (micCancelRequested) await cancelMic(source);
        return !micCancelRequested;
      } catch (err) {
        if (micSource === source) resetMicUi(source);
        flashHint('麦克风打不开：' + ((err && err.message) || err));
        return false;
      } finally {
        if (starting && micStartPromise === starting) micStartPromise = null;
      }
    }

    async function micDown(event) {
      return startMic(event, 'button');
    }

    async function stopMic(source) {
      if (!micBusy || micSource !== source || micCancelRequested || micStopPromise) return;
      const stopping = (async () => {
        try {
          if (micStartPromise) {
            try { await micStartPromise; } catch (_) { return; }
          }
          if (!micBusy || micSource !== source || micCancelRequested) return;
          if (source === 'hotkey') setHotkeyStatus(true, '正在识别…', false);
          micLabel('识别中…', true);
          let modelNoted = false;
          const text = await window.MineAgentVoice.stop((progress) => {
            if (!modelNoted && progress && progress.file) {
              modelNoted = true;
              flashHint('第一次要加载本地模型，稍等十几秒…');
            }
          });
          if (text) {
            const existing = input.value.trim();
            input.value = existing ? existing + ' ' + text : text;
            input.dispatchEvent(new Event('input'));
            input.focus();
            const prefs = getVoicePrefs();
            const holdMode = prefs.voice_mode !== 'toggle';
            const autoSend = Boolean(prefs.voice_auto_send) && (source === 'hotkey' || holdMode);
            if (autoSend) {
              if (getBusy()) flashHint('她正在回复，识别文字已放入输入框');
              else await send();
            } else if (source === 'hotkey') {
              flashHint('语音已转成文字，检查后手动发送');
            }
          } else {
            flashHint('没听清，再说一次？');
          }
        } catch (err) {
          flashHint('识别失败：' + ((err && err.message) || err));
        } finally {
          if (micSource === source) resetMicUi(source);
        }
      })();
      micStopPromise = stopping;
      try { await stopping; }
      finally { if (micStopPromise === stopping) micStopPromise = null; }
    }

    async function micUp() {
      return stopMic('button');
    }

    async function cancelMic(source, quiet = false) {
      if (!micBusy || micSource !== source) return;
      micCancelRequested = true;
      if (micStopPromise) return micStopPromise;
      const cancelling = (async () => {
        try {
          if (micStartPromise) {
            try { await micStartPromise; } catch (_) { return; }
          }
          if (!micBusy || micSource !== source) return;
          if (window.MineAgentVoice.cancel) await window.MineAgentVoice.cancel();
          else await window.MineAgentVoice.stop();
          if (!quiet) flashHint('已取消本次语音');
        } catch (err) {
          flashHint('取消语音失败：' + ((err && err.message) || err));
        } finally {
          if (micSource === source) resetMicUi(source);
        }
      })();
      micStopPromise = cancelling;
      try { await cancelling; }
      finally { if (micStopPromise === cancelling) micStopPromise = null; }
    }

    function ensureChatView() {
      // 输入框、收音状态条都在「对话」页里。人在「习惯」/「开始」等页时，
      // 直接 input.focus() 作用在隐藏元素上 —— 用户只看到窗口被置前，
      // 输入框毫无反应（2026-10-27 用户报的 bug：双击 Ctrl 不跳回对话页）。
      const panelEl = getPanelEl();
      if (panelEl && panelEl.hidden === true) return;   // 已经在对话页
      setPanel('chat');                                 // 里面会顺手 input.focus()
    }

    async function handleHotkey(action) {
      if (action === 'talk_down') {
        ensureChatView();
        await startMic(null, 'hotkey');
      } else if (action === 'talk_up') {
        await stopMic('hotkey');
      } else if (action === 'type_open') {
        ensureChatView();
        input.focus();
        const end = input.value.length;
        input.setSelectionRange(end, end);
      } else if (action === 'voice_toggle') {
        // 桌宠右键「语音」：点一次开始、再点一次结束（热键的按住/松开不适合菜单）
        ensureChatView();
        if (micBusy) {
          await stopMic(micSource || 'hotkey');
        } else {
          await startMic(null, 'hotkey');
        }
      }
    }

    if (micBtn) {
      micBtn.addEventListener('pointerdown', (event = {}) => {
        if (getVoicePrefs().voice_mode !== 'toggle') {
          // 快捷入口或托盘触发的录音走 hotkey 来源：按住说话模式下轻点麦克风即可停止并识别
          if (micBusy && micSource === 'hotkey') {
            event.preventDefault();
            void stopMic('hotkey');
            return;
          }
          if (event.preventDefault) event.preventDefault();
          pressHolding = true;
          pressPointerId = event.pointerId !== undefined ? event.pointerId : null;
          pressStartY = Number.isFinite(Number(event.clientY)) ? Number(event.clientY) : 0;
          pressStartedAt = Date.now();
          slideCancel = false;
          try {
            if (typeof micBtn.setPointerCapture === 'function' && event.pointerId !== undefined) {
              micBtn.setPointerCapture(event.pointerId);
            }
          } catch (_) { /* 浏览器不支持捕获时仍靠按钮内事件 */ }
          showVoiceHud();
          vibrate(15);
          void micDown(event);
        }
      });
      micBtn.addEventListener('pointermove', (event = {}) => {
        if (getVoicePrefs().voice_mode === 'toggle' || !pressHolding) return;
        if (
          pressPointerId !== null &&
          event.pointerId !== undefined &&
          event.pointerId !== pressPointerId
        ) return;
        const dy = pressStartY - (Number.isFinite(Number(event.clientY)) ? Number(event.clientY) : pressStartY);
        if (!slideCancel && dy >= SLIDE_CANCEL_PX) setSlideCancel(true);
        else if (slideCancel && dy < SLIDE_RESTORE_PX) setSlideCancel(false);
      });
      micBtn.addEventListener('pointerup', (event = {}) => {
        if (getVoicePrefs().voice_mode === 'toggle' || !pressHolding) return;
        if (
          pressPointerId !== null &&
          event.pointerId !== undefined &&
          event.pointerId !== pressPointerId
        ) return;
        const heldMs = Date.now() - pressStartedAt;
        const cancelled = slideCancel;
        endButtonPress();
        if (cancelled) {
          void cancelMic('button');
          return;
        }
        if (heldMs < SHORT_PRESS_MS) {
          void cancelMic('button', true);
          flashHint('按住说话，时间太短啦');
          return;
        }
        void stopMic('button');
      });
      micBtn.addEventListener('pointercancel', (event = {}) => {
        if (getVoicePrefs().voice_mode === 'toggle' || !pressHolding) return;
        if (
          pressPointerId !== null &&
          event.pointerId !== undefined &&
          event.pointerId !== pressPointerId
        ) return;
        endButtonPress();
        void cancelMic('button');
      });
      // 故意不监听 pointerleave：有 setPointerCapture 后，拇指滑出小按钮不会中断录音；
      // 只有真正松手 / 上滑取消 / pointercancel 才结束。
      micBtn.addEventListener('click', (event) => {
        if (getVoicePrefs().voice_mode !== 'toggle') return;
        event.preventDefault();
        if (micBusy && (micSource === 'button' || micSource === 'hotkey')) {
          void stopMic(micSource);
        } else {
          void startMic(event, 'button');
        }
      });
      micBtn.addEventListener('contextmenu', (event) => event.preventDefault());
    }
    if (hotkeyCancel) {
      hotkeyCancel.addEventListener('click', (event) => {
        event.stopPropagation();
        void cancelMic('hotkey');
      });
    }
    if (hotkeyStatus) {
      hotkeyStatus.addEventListener('click', () => {
        if (micBusy && micSource === 'hotkey') void stopMic('hotkey');
      });
    }

    return { handleHotkey, startMic, stopMic, cancelMic, flashHint, micInUse: () => micBusy };
  };
})();
