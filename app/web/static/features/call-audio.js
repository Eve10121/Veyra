// 伙伴通话。只在倾听时收音，每段开头预留约 240 ms，防止吃掉第一个字。
(() => {
  const features = window.VeyraFeatures = window.VeyraFeatures || {};

  function rms(samples) {
    let sum = 0;
    for (const x of samples) sum += x * x;
    return Math.sqrt(sum / samples.length);
  }

  function level(energy) {
    return Math.min(1, Math.sqrt(Math.max(0, energy - 0.002) * 5));
  }

  function detector(handlers) {
    let blocks = [], duration = 0, voiced = 0, quiet = 0, talking = false;
    let floor = 0.003;
    function reset() {
      blocks = [];
      duration = voiced = quiet = 0;
      talking = false;
    }
    function push(samples, rate) {
      if (!samples.length) return;
      const energy = rms(samples);
      const ms = 1000 * samples.length / rate;
      const loud = energy > Math.max(talking ? 0.006 : 0.011, floor * (talking ? 1.8 : 3));
      if (!talking && !loud) floor += (energy - floor) * 0.06;
      handlers.level(level(energy), samples, rate);
      duration += ms;
      blocks.push(samples);
      if (loud) {
        quiet = 0;
        voiced += ms;
      } else {
        quiet += ms;
        if (!talking && quiet > 90) voiced = 0;
      }
      if (!talking && voiced >= 105) {
        talking = true;
        handlers.started();
      }
      if (!talking) {
        while (blocks.length > 1 && duration > 260) {
          duration -= blocks.shift().length * 1000 / rate;
        }
      } else if (quiet >= handlers.pauseMs() || duration >= 28000) {
        const pcm = new Float32Array(blocks.reduce((n, b) => n + b.length, 0));
        let offset = 0;
        for (const b of blocks) { pcm.set(b, offset); offset += b.length; }
        reset();
        handlers.utterance(pcm, rate);
      }
    }
    return { push, reset };
  }

  features.callAudio = function (handlers) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const input = detector(handlers);
    const bridge = window.VeyraAndroidMic;
    const native = typeof bridge?.takeSamples === 'function' ? bridge : null;
    let context, stream, node, source, meter, interval, frame;
    let listening = false, closed = false, nativeRunning = false;

    function receive(block, rate) {
      if (listening && !closed) input.push(block, rate);
    }

    function stopMeter() {
      cancelAnimationFrame(frame);
      meter?.disconnect();
      meter = null;
      handlers.level(0);
    }

    function watchPlayback(audio) {
      if (closed || context.state !== 'running' || !context.createMediaElementSource) return;
      stopMeter();
      const analyser = context.createAnalyser();
      analyser.fftSize = 2048;
      const data = new Float32Array(analyser.fftSize);
      // 部分 WebView 不允许将播放器接入音频图，仍可直接播放原始音频。
      try { meter = context.createMediaElementSource(audio); } catch (_) { return; }
      meter.connect(analyser);
      analyser.connect(context.destination);
      function sample() {
        analyser.getFloatTimeDomainData(data);
        handlers.level(level(rms(data)), data, context.sampleRate);
        frame = requestAnimationFrame(sample);
      }
      sample();
    }

    async function open() {
      if (!AudioCtx) throw new Error('当前设备不支持音频处理');
      context = new AudioCtx();
      await context.resume();
      if (closed || native) return;
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error(bridge ? '请更新手机端以使用连续通话' : '请用本机地址或 HTTPS 连接麦克风');
      }
      if (!context.audioWorklet) throw new Error('请更新浏览器以使用连续通话');
      await context.audioWorklet.addModule('/static/features/call-processor.js');
      if (closed) return;
      const acquired = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (closed) { acquired.getTracks().forEach(t => t.stop()); return; }
      stream = acquired;
      for (const track of stream.getAudioTracks()) {
        track.enabled = false;
        track.onended = () => { if (!closed) handlers.error('麦克风已断开'); };
      }
      source = context.createMediaStreamSource(stream);
      node = new AudioWorkletNode(context, 'veyra-call-mic');
      node.port.onmessage = e => receive(e.data, context.sampleRate);
      source.connect(node);
      node.connect(context.destination);
    }

    function listen(on) {
      if (closed || on === listening) return;
      listening = on;
      input.reset();
      handlers.level(0);
      if (stream) stream.getAudioTracks().forEach(t => { t.enabled = on; });
      if (!native) return;
      if (!on) {
        clearInterval(interval);
        if (nativeRunning) {
          try { native.cancel(); } catch (_) { /* 原生窗口已退出 */ }
        }
        nativeRunning = false;
        return;
      }
      let status;
      try { status = native.start(); } catch (_) { status = 'ERR'; }
      if (status !== 'OK') {
        handlers.error(status === 'NEED_PERMISSION' ? '允许麦克风权限后，请重试' : '手机麦克风无法启动');
        return;
      }
      nativeRunning = true;
      interval = setInterval(() => {
        try {
          const chunk = native.takeSamples();
          if (chunk == null) { handlers.error('手机麦克风已断开'); return; }
          if (chunk) receive(window.MineAgentVoice.decodeBase64Pcm16(chunk), 16000);
        } catch (_) { handlers.error('手机录音中断'); }
      }, 60);
    }

    function close() {
      if (closed) return;
      listen(false);
      closed = true;
      stopMeter();
      if (node) { node.port.close(); node.disconnect(); }
      source?.disconnect();
      stream?.getTracks().forEach(t => t.stop());
      context?.close().catch(() => {});
    }
    return { open, listen, watchPlayback, stopMeter, close };
  };
})();
