// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：消息朗读（本地/云端音频播放与系统语音回退）
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.ttsPlayer = function (ctx) {
    const { state } = ctx;

    // 两种后端（gpt_sovits / system）由 /api/tts/status 决定；
    // 两种触发方式（click / auto）由同一份配置决定。
    // 失败一律静默：不能因为语音把聊天搞坏。
    let speakingAudio = null;
    let playingBubble = null;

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
      if (playingBubble) playingBubble.classList.remove('speaking');
      playingBubble = null;
    }

    function stopSpeaking() {
      if (speakingAudio) {
        try { speakingAudio.pause(); } catch (_) { /* 已经结束 */ }
        speakingAudio = null;
      }
      if (window.speechSynthesis) {
        try { window.speechSynthesis.cancel(); } catch (_) { /* 忽略 */ }
      }
      finishPlaying();
    }

    async function speak(text, bubble, emotion) {
      if (state.ttsBackend === 'off') return;
      const clean = speakable(text);
      if (!clean) return;
      stopSpeaking();  // 新的一句来了，先把上一句掐掉
      playingBubble = bubble || null;
      if (playingBubble) playingBubble.classList.add('speaking');

      if (state.ttsBackend === 'system') {
        try {
          const u = new SpeechSynthesisUtterance(clean);
          u.lang = 'zh-CN';
          u.rate = 1.0;
          u.onend = finishPlaying;
          u.onerror = finishPlaying;
          window.speechSynthesis.speak(u);
        } catch (_) { finishPlaying(); }
        return;
      }
      try {
        const resp = await fetch('/api/tts', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, emotion: emotion || '' }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error || !data.url) {
          console.warn('语音合成失败：', data.error || resp.status);
          finishPlaying();
          return;
        }
        speakingAudio = new Audio(data.url);
        speakingAudio.onended = finishPlaying;
        speakingAudio.onerror = finishPlaying;
        await speakingAudio.play().catch((err) => {
          console.warn('播放被拦：', err);
          finishPlaying();
        });
      } catch (err) {
        console.warn('语音请求失败：', err);
        finishPlaying();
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
