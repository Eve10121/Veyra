// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：消息朗读（本地/云端音频播放与系统语音回退）
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.ttsPlayer = function (ctx) {
    const { state } = ctx;

    // 朗读后端由 /api/tts/status 决定；
    // 两种触发方式（click / auto）由同一份配置决定。
    // 失败一律静默：不能因为语音把聊天搞坏。
    let speakingAudio = null;
    let playingBubble = null;
    let playback = null;

    async function loadTtsState() {
      try {
        const d = await (await fetch('/api/tts/status')).json();
        state.ttsBackend = d.backend || 'off';
        state.ttsMode = d.mode || 'click';
        state.ttsClickScope = d.click_scope === 'reply' ? 'reply' : 'line';
      } catch (_) {
        state.ttsBackend = 'off';
      }
      if (state.ttsBackend === 'system' && window.speechSynthesis) {
        // Chromium 的声音列表是异步填的，先踢一脚
        window.speechSynthesis.getVoices();
      }
    }

    function speakable(text) {
      // 与后端 speakable() 同样的取舍：去表情、去符号；
      // 句数上限 2026-12-01 从 2 句放开到 6 句（整段朗读常被前两句截断），
      // 字数上限交给服务端 max_chars 管，这里只留一个防呆上限。
      const clean = String(text || '')
        .replace(/```[\s\S]*?```/g, '')
        .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
        .replace(/[*_`#>]/g, '')
        .replace(/（[^）]{0,20}）|\([^)]{0,20}\)/g, '')
        .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, '')
        .replace(/\s+/g, ' ')
        .trim();
      if (!clean) return '';
      const parts = clean.match(/[^。！？!?…\n]+[。！？!?…]*/g) || [];
      return parts.slice(0, 6).join('').trim().slice(0, 400);
    }

    function finishPlaying() {
      playback = null;
      speakingAudio = null;
      if (playingBubble) playingBubble.classList.remove('speaking');
      playingBubble = null;
    }

    function stopSpeaking() {
      playback?.abort();
      playback = null;
      if (speakingAudio) {
        try { speakingAudio.pause(); } catch (_) { /* 已经结束 */ }
        speakingAudio = null;
      }
      if (window.speechSynthesis) {
        try { window.speechSynthesis.cancel(); } catch (_) { /* 忽略 */ }
      }
      finishPlaying();
    }

    async function speak(text, bubble, emotion, options = {}) {
      const backend = options.backend || state.ttsBackend;
      if (backend === 'off') return;
      const clean = speakable(text);
      if (!clean) { options.onEnd?.(); return; }
      stopSpeaking();  // 新的一句来了，先把上一句掐掉
      const current = new AbortController();
      playback = current;
      const done = (error) => {
        if (current !== playback || current.signal.aborted) return;
        finishPlaying();
        options.onEnd?.(error);
      };
      playingBubble = bubble || null;
      if (playingBubble) playingBubble.classList.add('speaking');

      if (backend === 'system') {
        try {
          const u = new SpeechSynthesisUtterance(clean);
          u.lang = 'zh-CN';
          u.rate = 1.0;
          u.onstart = () => { if (current === playback) options.onStart?.(); };
          u.onend = () => done();
          u.onerror = () => done('系统朗读不可用');
          window.speechSynthesis.speak(u);
        } catch (_) { done('系统朗读不可用'); }
        return;
      }
      try {
        const resp = await fetch('/api/tts', {
          method: 'POST',
          signal: current.signal,
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, emotion: emotion || '' }),
        });
        const data = await resp.json().catch(() => ({}));
        if (current !== playback) return;
        if (!resp.ok || data.error || !data.url) {
          console.warn('语音合成失败：', data.error || resp.status);
          done(data.error || '语音合成失败');
          return;
        }
        speakingAudio = new Audio(data.url);
        options.onAudio?.(speakingAudio);
        speakingAudio.onplaying = () => { if (current === playback) options.onStart?.(); };
        speakingAudio.onended = () => done();
        speakingAudio.onerror = () => done('语音播放失败');
        await speakingAudio.play().catch((err) => {
          console.warn('播放被拦：', err);
          done('语音播放被拦截');
        });
      } catch (err) {
        if (current.signal.aborted) return;
        console.warn('语音请求失败：', err);
        done('语音请求失败');
      }
    }

    loadTtsState();

    return {
      loadTtsState,
      speakable,
      stopSpeaking,
      speak,
      getPlayingBubble: () => playingBubble,
    };
  };
})();
