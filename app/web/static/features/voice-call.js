// 一次只处理一轮：倾听 → 转写 → 等待伙伴 → 朗读。通话不读写输入框和待发附件。
(() => {
  const features = window.VeyraFeatures = window.VeyraFeatures || {};
  features.voiceCall = function (ctx) {
    const el = id => document.getElementById(id);
    const dialog = el('voiceCall');
    const captions = el('callTranscript');
    const stateBtn = el('callState');
    const mic = el('callMic');
    const screen = el('callScreen');
    const popupButtons = [el('callMore'), el('callScene')];
    let session = null;
    let noticeTimer;
    const active = () => !!session;

    function notice(message) {
      const note = el('callNotice');
      note.textContent = message;
      note.hidden = false;
      clearTimeout(noticeTimer);
      noticeTimer = setTimeout(() => { note.hidden = true; }, 2800);
    }

    function showOptions(button) {
      for (const trigger of popupButtons) {
        const panel = el(trigger.getAttribute('aria-controls'));
        const open = button === trigger && panel.hidden;
        panel.hidden = !open;
        trigger.setAttribute('aria-expanded', String(open));
      }
    }
    popupButtons.forEach(button => { button.onclick = () => showOptions(button); });
    dialog.addEventListener('click', e => {
      if (!e.target.closest('.call-top')) showOptions();
    });
    function scene(value) {
      dialog.dataset.scene = value;
      dialog.querySelectorAll('[data-scene]').forEach(button => {
        button.setAttribute('aria-pressed', String(button.dataset.scene === value));
        button.onclick = () => { scene(button.dataset.scene); showOptions(); };
      });
    }
    scene('dawn');

    function toggleCaptions(on) {
      captions.hidden = !on;
      dialog.classList.toggle('has-captions', on);
      el('callCaptions').setAttribute('aria-pressed', String(on));
      el('callCaptions').setAttribute('aria-label', on ? '关闭字幕' : '显示字幕');
      if (on) captions.scrollTop = captions.scrollHeight;
    }
    el('callCaptions').onclick = () => { showOptions(); toggleCaptions(captions.hidden); };

    function caption(who, text) {
      const follow = captions.scrollHeight - captions.scrollTop - captions.clientHeight < 44;
      let line = session.partial;
      if (!line) {
        line = document.createElement('p');
        line.dataset.who = who;
        line.dataset.name = who === 'user' ? '我' : session.name;
        captions.appendChild(line);
        if (who === 'assistant') session.partial = line;
      }
      line.textContent = text;
      if (follow) captions.scrollTop = captions.scrollHeight;
    }

    function state(phase, label, action = null) {
      session.phase = phase;
      dialog.dataset.phase = phase;
      el('callStatus').textContent = label;
      captions.dataset.hint = label;
      stateBtn.disabled = !action;
      stateBtn.onclick = action;
    }

    function updateMic() {
      const muted = session.muted;
      mic.setAttribute('aria-pressed', String(muted));
      mic.title = muted ? '取消静音' : '静音';
      mic.setAttribute('aria-label', mic.title);
    }

    function listen(s) {
      if (session !== s) return;
      clearTimeout(s.timeout);
      s.audio.stopMeter();
      s.partial = null;
      state('listen', s.muted ? '麦克风已静音' : '开始说话');
      s.audio.listen(!s.muted);
    }

    function fail(s, message) {
      if (session !== s) return;
      clearTimeout(s.timeout);
      s.pending = '';
      s.abort?.abort();
      s.audio?.close();
      ctx.stopSpeaking();
      mic.disabled = true;
      state('error', message + ' · 点击重试', connect);
    }

    async function utterance(s, samples, rate) {
      if (session !== s || s.muted || s.phase !== 'talk') return;
      s.audio.listen(false);
      state('recognize', '正在识别…');
      const abort = new AbortController();
      s.abort = abort;
      s.timeout = setTimeout(() => fail(s, '语音识别超时'), 90000);
      try {
        const text = await window.MineAgentVoice.transcribe(samples, rate, null, abort.signal);
        if (session !== s || abort.signal.aborted) return;
        clearTimeout(s.timeout);
        if (!text.trim()) { listen(s); return; }
        if (ctx.getKey() !== s.key) { end(); return; }
        if (ctx.busy()) { notice('伙伴正在处理其他消息，请稍后再说'); listen(s); return; }
        s.pending = Array.from(crypto.getRandomValues(new Uint32Array(3)), n => n.toString(36)).join('');
        const id = s.pending;
        state('waiting', '正在思考…');
        caption('user', text);
        s.timeout = setTimeout(() => {
          if (session === s && s.pending === id) fail(s, '等待回复超时');
        }, 120000);
        const resp = await fetch('/api/send', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: abort.signal,
          body: JSON.stringify({ text, session_key: s.key, call_id: id }),
        });
        const data = await resp.json();
        if (session !== s || s.pending !== id) return;
        if (!resp.ok || !data.ok) fail(s, data.error || '没有发出这句话');
      } catch (err) {
        // SSE 可能比发送请求的响应先到，旧请求失败不能打断下一轮。
        if (session === s && s.abort === abort && !abort.signal.aborted &&
            (s.phase === 'recognize' || s.phase === 'waiting')) {
          fail(s, err.message || '语音识别失败');
        }
      }
    }

    function play(s, ev) {
      clearTimeout(s.timeout);
      s.pending = '';
      caption('assistant', ev.text || '');
      s.partial = null;
      const finish = error => {
        if (session !== s || s.phase !== 'play') return;
        if (error) {
          toggleCaptions(true);
          notice(error);
        }
        listen(s);
      };
      const interrupt = () => { ctx.stopSpeaking(); finish(); };
      state('play', '正在合成 · 点击跳过', interrupt);
      s.timeout = setTimeout(interrupt, 120000);
      ctx.speak(ev.text, null, ev.emotion, {
        backend: s.backend,
        onAudio: audio => { if (session === s) s.audio.watchPlayback(audio); },
        onStart: () => { if (session === s) state('play', '正在说话 · 点击打断', interrupt); },
        onEnd: finish,
      });
    }

    function handle(ev) {
      const s = session;
      if (!s) return;
      if (ev.type === 'disconnected' || ev.type === 'resync_required') {
        if (s.pending) fail(s, '连接中断，回复可在聊天记录中查看');
        return;
      }
      if (['reset', 'tool_confirm_request', 'cua_confirm'].includes(ev.type) ||
          (ev.type === 'session' && ev.key && ev.key !== s.key)) {
        end();
        return;
      }
      if (ev.type === 'stream_reset' && s.pending) {
        s.partial?.remove();
        s.partial = null;
      }
      if (!s.pending || ev.call_id !== s.pending) return;
      if (ev.type === 'delta') caption('assistant', (s.partial?.textContent || '') + ev.text);
      if (ev.type === 'reply') play(s, ev);
      if (ev.type === 'error') fail(s, ev.text || '没有收到回复');
      if (ev.type === 'cancelled') {
        s.pending = '';
        if (ev.text) caption('assistant', ev.text);
        listen(s);
      }
    }

    async function connect() {
      const s = session;
      if (!s || s.phase === 'connecting') return;
      state('connecting', '正在连接…');
      mic.disabled = true;
      s.muted = false;
      updateMic();
      s.audio = features.callAudio({
        pauseMs: () => Number(el('callPause').value),
        started() { if (session === s) state('talk', '正在听…'); },
        level(value, samples, rate) {
          if (session !== s) return;
          dialog.style.setProperty('--power', value.toFixed(3));
          if (samples) s.spectrum.push(samples, rate, value);
          else s.spectrum.reset();
        },
        utterance: (samples, rate) => utterance(s, samples, rate),
        error: message => fail(s, message),
      });
      try {
        if (!s.key || ctx.getKey() !== s.key) throw new Error('请等待伙伴连接');
        if (ctx.busy()) throw new Error('请等当前对话结束');
        const [asr, tts] = await Promise.all([
          window.MineAgentVoice.refreshConfig(),
          fetch('/api/tts/status').then(resp => resp.json()),
          s.audio.open(),
        ]);
        if (session !== s || s.phase !== 'connecting') return;
        if (!asr || asr.active === 'none') throw new Error('请从左上角打开语音设置，配置语音识别');
        s.backend = tts.backend === 'off' ? 'system' : tts.backend;
        if (tts.backend === 'off') notice('本次通话使用系统声音');
        s.muted = !!document.hidden;
        updateMic();
        mic.disabled = false;
        listen(s);
      } catch (err) {
        const message = err.name === 'NotAllowedError' ? '请允许麦克风权限' : err.message;
        fail(s, message || '无法连接麦克风');
      }
    }

    function start() {
      if (session || !ctx.canStart()) return;
      ctx.stopSpeaking();
      const s = session = { key: ctx.getKey(), name: ctx.getName() || 'Veyra', muted: false, pending: '' };
      s.spectrum = features.callSpectrum(el('callSpectrumMesh'), el('callSpectrumDots'));
      el('callName').textContent = s.name;
      const img = el('callAvatar');
      const fallback = el('callFallback');
      fallback.hidden = false;
      img.hidden = true;
      img.onload = () => { if (session === s) { img.hidden = false; fallback.hidden = true; } };
      img.onerror = () => { img.hidden = true; fallback.hidden = false; };
      const url = ctx.getAvatar();
      if (url) img.src = url;
      captions.textContent = '';
      toggleCaptions(false);
      showOptions();
      dialog.showModal();
      const startAt = Date.now();
      const tick = () => {
        const elapsed = Math.floor((Date.now() - startAt) / 1000);
        el('callDuration').textContent = [Math.floor(elapsed / 60), elapsed % 60]
          .map(n => String(n).padStart(2, '0')).join(':');
      };
      tick();
      s.timer = setInterval(tick, 1000);
      void connect();
    }

    function end() {
      const s = session;
      if (!s) return false;
      session = null;
      s.abort?.abort();
      clearInterval(s.timer);
      clearTimeout(s.timeout);
      clearTimeout(noticeTimer);
      s.audio?.close();
      s.spectrum.reset();
      ctx.stopSpeaking();
      s.lock?.release().catch(() => {});
      screen.setAttribute('aria-pressed', 'false');
      el('callNotice').hidden = true;
      dialog.style.removeProperty('--power');
      stateBtn.onclick = null;
      captions.textContent = '';
      el('callAvatar').onload = null;
      el('callAvatar').removeAttribute('src');
      dialog.close();
      return true;
    }

    el('voiceCallBtn').onclick = start;
    el('callEnd').onclick = end;
    el('callSettings').onclick = () => { end(); ctx.settings(); };
    el('callVideo').onclick = () => notice('仅限语音通话，摄像头已关闭');
    mic.onclick = () => {
      const s = session;
      if (!s || mic.disabled) return;
      s.muted = !s.muted;
      updateMic();
      if (s.phase === 'recognize') s.abort?.abort();
      if (['recognize', 'talk', 'listen'].includes(s.phase)) listen(s);
      else notice(s.muted ? '麦克风已静音' : '已取消静音');
    };
    screen.onclick = async () => {
      const s = session;
      if (s.lock) { await s.lock.release(); return; }
      try {
        const lock = await navigator.wakeLock.request('screen');
        if (session !== s) { await lock.release(); return; }
        s.lock = lock;
        screen.setAttribute('aria-pressed', 'true');
        notice('屏幕常亮已开启');
        lock.addEventListener('release', () => {
          if (session !== s || s.lock !== lock) return;
          s.lock = null;
          screen.setAttribute('aria-pressed', 'false');
        });
      } catch (_) { if (session === s) notice('当前设备不支持屏幕常亮'); }
    };
    dialog.addEventListener('cancel', e => { e.preventDefault(); end(); });
    window.addEventListener('pagehide', end);
    document.addEventListener('visibilitychange', () => {
      if (document.hidden && session && !mic.disabled && !session.muted) mic.click();
    });
    return { active, handle, end };
  };
})();
