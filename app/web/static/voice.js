// 语音输入：录音 -> 本地 whisper（ONNX / WASM）-> 文字。
//
// 为什么放在页面里跑：这台机器上没有可用的离线识别引擎（SAPI 引擎实例化失败、
// WinRT 没装语言包），而 GitHub 拿不到 whisper.cpp 的 exe。能走通的是
// transformers.js + ONNX 模型，资源由 tools\asr-fetch.py 一次拉到 runtime\asr\，
// 之后完全离线：音频不出这台机器。
//
// 准确率靠四件事，别随手改回去：
//   1. 模型用 small（base 中文明显不够）
//   2. 直接按 16kHz 解码，别从 48k 线性抽（会混叠，直接吃字）
//   3. 掐掉首尾静音、峰值归一化（whisper 对静音会瞎猜词）
//   4. 热词纠正（HOTWORDS）：人名/专名 whisper 常写成同音字
//
// 2026-11-14：num_beams 从 5 改成 1（贪心）。beam=5 是解码阶段最贵的一项，
// 短句实测慢 2~3 倍；这个版本的 transformers.js bundle 里**没有 initial_prompt**
// （grep 过，只有 tokenizer 的 get_decoder_prompt_ids），没法把热词喂给模型，
// 所以在文本层做纠正。想恢复 beam search：?beams=5 或 localStorage.ma_asr_beams=5。
//
// 页面只用 window.MineAgentVoice：available / start / stop / cancel。
(function () {
  // 想 A/B 模型时：页面地址加 ?asr=whisper-base，或在控制台设 localStorage.ma_asr_model
  const MODEL = (function () {
    try {
      const fromUrl = new URL(window.location.href).searchParams.get('asr');
      if (fromUrl) return fromUrl;
      return localStorage.getItem('ma_asr_model') || 'whisper-small';
    } catch (_) {
      return 'whisper-small';
    }
  })();
  const LIB_URL = '/asr/lib/transformers.min.js';
  const WASM_PATH = '/asr/lib/';

  // 识别后端：
  //   URL ?asr_backend= 或 localStorage.ma_asr_backend 可覆盖服务端配置；
  //   未覆写时以服务端 /api/asr/status 返回的配置为准（默认 auto）。
  const OVERRIDE_BACKEND = (function () {
    try {
      const fromUrl = new URL(window.location.href).searchParams.get('asr_backend');
      if (fromUrl) return fromUrl;
      return localStorage.getItem('ma_asr_backend') || '';
    } catch (_) {
      return '';
    }
  })();
  const OVERRIDE_MODEL = (function () {
    try {
      const fromUrl = new URL(window.location.href).searchParams.get('asr');
      if (fromUrl) return fromUrl;
      return localStorage.getItem('ma_asr_model') || '';
    } catch (_) {
      return '';
    }
  })();
  let serverStatus = null;
  async function fetchServerStatus(force) {
    if (serverStatus && !force) return serverStatus;
    try {
      const resp = await fetch('/api/asr/status');
      if (resp.ok) serverStatus = await resp.json();
    } catch (_) { /* 读不到就按默认兜底 */ }
    return serverStatus;
  }
  function activeModelName() {
    if (OVERRIDE_MODEL) return OVERRIDE_MODEL;
    const fromServer = serverStatus && serverStatus.whisper && serverStatus.whisper.model;
    return fromServer || MODEL;
  }
  const MODELS_ROOT = '/asr/models';
  const SAMPLE_RATE = 16000;
  // beam 越大越准也越慢；whisper 的编码器固定吃 30 秒窗口，本来就有个地板价。
  // 默认 1（贪心）：短句快 2~3 倍。想更准：加 ?beams=5 或 localStorage.ma_asr_beams
  const BEAMS = (function () {
    try {
      const raw = new URL(window.location.href).searchParams.get('beams')
        || localStorage.getItem('ma_asr_beams');
      const n = parseInt(raw || '1', 10);
      return Number.isFinite(n) && n >= 1 ? n : 1;
    } catch (_) {
      return 1;
    }
  })();

  // 热词纠正表：[错词, 对词]。默认留空，可通过控制台 localStorage.ma_asr_hotwords 自定义。
  const HOTWORDS = (function () {
    const base = [];
    try {
      const extra = JSON.parse(localStorage.getItem('ma_asr_hotwords') || '[]');
      if (Array.isArray(extra)) {
        extra.forEach((pair) => {
          if (Array.isArray(pair) && pair.length === 2 && pair[0] && pair[1]) {
            base.push([String(pair[0]), String(pair[1])]);
          }
        });
      }
    } catch (_) { /* 用户配错了就只用默认表 */ }
    return base;
  })();

  function fixHotwords(text) {
    let out = String(text || '');
    if (!out) return out;
    for (const [wrong, right] of HOTWORDS) {
      if (out.includes(wrong)) out = out.split(wrong).join(right);
    }
    return out;
  }

  let libPromise = null;
  let pipelinePromise = null;
  let session = null; // { stream, recorder, chunks }
  let audioCtx = null;

  function loadLib() {
    if (libPromise) return libPromise;
    // transformers.js 的 dist 是 ESM（不是 UMD），只能 import，不能塞 <script> 等全局
    libPromise = (async () => {
      const lib = await import(LIB_URL);
      // 全部指向本地：不联网，也不去 CDN
      lib.env.allowRemoteModels = true;
      lib.env.allowLocalModels = false;
      lib.env.remoteHost = MODELS_ROOT;
      lib.env.remotePathTemplate = '{model}/';
      if (lib.env.backends && lib.env.backends.onnx && lib.env.backends.onnx.wasm) {
        lib.env.backends.onnx.wasm.wasmPaths = WASM_PATH;
        // 页面是跨源隔离的（COOP/COEP），SAB 可用就开多线程；核心数别贪多，
        // 这台机器还要留给聊天本身
        if (self.crossOriginIsolated && typeof SharedArrayBuffer !== 'undefined') {
          lib.env.backends.onnx.wasm.numThreads = Math.max(
            1,
            Math.min(4, (navigator.hardwareConcurrency || 4) - 1)
          );
        } else {
          lib.env.backends.onnx.wasm.numThreads = 1;
        }
      }
      return lib;
    })();
    libPromise.catch(() => { libPromise = null; });
    return libPromise;
  }

  let pipelineModel = '';
  // 第一次要把模型从本地服务读进来（small 约 237MB），之后走浏览器缓存
  function getPipeline(onProgress) {
    const wantModel = activeModelName();
    if (pipelinePromise && pipelineModel === wantModel) return pipelinePromise;
    pipelineModel = wantModel;
    pipelinePromise = (async () => {
      const lib = await loadLib();
      return lib.pipeline('automatic-speech-recognition', wantModel, {
        quantized: true,
        progress_callback: onProgress || undefined,
      });
    })();
    pipelinePromise.catch(() => { pipelinePromise = null; }); // 失败别把 promise 钉死
    return pipelinePromise;
  }

  function getAndroidMic() {
    if (window.VeyraAndroidMic && typeof window.VeyraAndroidMic.start === 'function') {
      return window.VeyraAndroidMic;
    }
    return null;
  }

  function decodeBase64Pcm16(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    const count = Math.floor(bytes.byteLength / 2);
    const view = new DataView(bytes.buffer, bytes.byteOffset, count * 2);
    const out = new Float32Array(count);
    for (let i = 0; i < count; i += 1) {
      out[i] = view.getInt16(i * 2, true) / 0x8000;
    }
    return out;
  }

  async function start() {
    if (session) return;
    const androidMic = getAndroidMic();
    if (androidMic) {
      const res = String(androidMic.start() || '');
      if (res === 'NEED_PERMISSION') {
        throw new Error('请在弹窗中允许麦克风权限，然后再次按住说话');
      }
      if (res !== 'OK') {
        throw new Error(res.replace(/^ERR:/, '') || '手机原生录音启动失败');
      }
      session = { nativeAndroid: true, androidMic };
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('当前页面不是 HTTPS 或本机地址，浏览器禁止访问麦克风');
    }
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus'
      : 'audio/webm';
    const recorder = new MediaRecorder(stream, { mimeType: mime });
    const chunks = [];
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size) chunks.push(event.data);
    };
    recorder.start();
    session = { stream, recorder, chunks };
  }

  // 把 webm 解成 16kHz 单声道 Float32（whisper 只吃这个）
  async function decodeTo16k(arrayBuffer) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    // 直接按 16k 建上下文：Chromium 的 decodeAudioData 会替我们重采样（带低通），
    // 比手写线性插值干净得多
    if (!audioCtx) {
      try {
        audioCtx = new Ctx({ sampleRate: SAMPLE_RATE });
      } catch (_) {
        audioCtx = new Ctx();
      }
    }
    const audio = await audioCtx.decodeAudioData(arrayBuffer.slice(0));
    const channels = audio.numberOfChannels;
    const mono = new Float32Array(audio.length);
    for (let c = 0; c < channels; c += 1) {
      const data = audio.getChannelData(c);
      for (let i = 0; i < data.length; i += 1) mono[i] += data[i] / channels;
    }
    if (audio.sampleRate === SAMPLE_RATE) return mono;
    return resample(mono, audio.sampleRate, SAMPLE_RATE);
  }

  // 兜底重采样：先做滑动平均当低通，再线性取样，避免高频折返成噪声
  function resample(input, from, to) {
    if (from === to) return input;
    const ratio = from / to;
    const window = Math.max(1, Math.round(ratio));
    const filtered = new Float32Array(input.length);
    let acc = 0;
    for (let i = 0; i < input.length; i += 1) {
      acc += input[i];
      if (i >= window) acc -= input[i - window];
      filtered[i] = acc / Math.min(i + 1, window);
    }
    const outLength = Math.max(1, Math.floor(input.length / ratio));
    const out = new Float32Array(outLength);
    for (let i = 0; i < outLength; i += 1) {
      out[i] = filtered[Math.min(filtered.length - 1, Math.round(i * ratio))];
    }
    return out;
  }

  // 掐掉首尾静音：whisper 遇到大段空白会「编」出词来
  function trimSilence(pcm, sampleRate) {
    const frame = Math.max(1, Math.round(sampleRate * 0.02)); // 20ms
    const frames = Math.floor(pcm.length / frame);
    if (!frames) return pcm;
    const energy = new Float32Array(frames);
    let peak = 0;
    for (let f = 0; f < frames; f += 1) {
      let sum = 0;
      for (let i = 0; i < frame; i += 1) {
        const v = pcm[f * frame + i];
        sum += v * v;
      }
      const rms = Math.sqrt(sum / frame);
      energy[f] = rms;
      if (rms > peak) peak = rms;
    }
    if (peak <= 1e-5) return new Float32Array(0); // 整段几乎是静音，别硬认
    const threshold = Math.max(peak * 0.06, 0.004);
    let start = 0;
    while (start < frames && energy[start] < threshold) start += 1;
    let end = frames - 1;
    while (end > start && energy[end] < threshold) end -= 1;
    const pad = Math.round(0.2 * sampleRate);
    const from = Math.max(0, start * frame - pad);
    const to = Math.min(pcm.length, (end + 1) * frame + pad);
    return pcm.subarray(from, to);
  }

  // 峰值归一化：小声说话也能到 whisper 舒服的电平
  function normalize(pcm) {
    let peak = 0;
    for (let i = 0; i < pcm.length; i += 1) {
      const v = Math.abs(pcm[i]);
      if (v > peak) peak = v;
    }
    if (peak < 1e-4 || peak >= 0.95) return pcm;
    const gain = 0.95 / peak;
    const out = new Float32Array(pcm.length);
    for (let i = 0; i < pcm.length; i += 1) out[i] = pcm[i] * gain;
    return out;
  }

  // whisper 认真听不到人声时会「编」出字幕组署名一类的东西。
  // 2026-10-25 实测：麦克风收到背景视频声音，转写出 "(字幕:J Chong)" 并被自动发送；
  // 这类串永远不会是用户本人说的话，直接丢掉。
  const HALLUCINATIONS = [
    /^[\(（\[【]\s*字幕[^\)）\]】]{0,40}[\)）\]】]$/u,
    /字幕\s*(by|制作|提供|组)/iu,
    /amara\.org/iu,
    /^[\(（\[【]\s*(silence|blank_?audio|music|no ?speech)[^\)）\]】]*[\)）\]】]$/iu,
    /请不吝点赞|订阅|转发|打赏|明镜与点点/u,
    /^谢谢(观看|收看)$/u,
    /^[，。、\s]*$/u,
  ];

  function cleanTranscript(text) {
    let value = String(text || '').trim();
    if (!value) return '';
    // 整句就是署名/空白标记 → 丢掉
    if (HALLUCINATIONS.some((re) => re.test(value))) return '';
    // 句子中间夹着的署名，剥掉后再看还剩什么
    value = value
      .replace(/[\(（\[【]\s*字幕[^\)）\]】]{0,40}[\)）\]】]/gu, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (HALLUCINATIONS.some((re) => re.test(value))) return '';
    return value;
  }

  // 走本地 SenseVoice 服务（tools\asr-service.py，9881，由主进程按需拉起）。
  // 传的是 16k 单声道 16bit PCM 裸字节，服务端不用再解码 webm。
  async function transcribeRemote(pcm, signal) {
    const out = new Int16Array(pcm.length);
    for (let i = 0; i < pcm.length; i += 1) {
      const v = Math.max(-1, Math.min(1, pcm[i]));
      out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    const resp = await fetch('/api/asr', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/octet-stream' },
      body: out.buffer,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.error) {
      throw new Error(data.error || `识别服务返回 ${resp.status}`);
    }
    return String(data.text || '');
  }

  async function stop(onProgress) {
    if (!session) return '';
    let decoded;
    if (session.nativeAndroid) {
      const { androidMic } = session;
      session = null;
      const b64 = String(androidMic.stop() || '');
      if (!b64) return '';
      decoded = decodeBase64Pcm16(b64);
    } else {
      const { stream, recorder, chunks } = session;
      const stopped = new Promise((resolve) => {
        recorder.onstop = resolve;
      });
      recorder.stop();
      await stopped;
      stream.getTracks().forEach((track) => track.stop());
      session = null;

      if (!chunks.length) return '';
      const blob = new Blob(chunks, { type: 'audio/webm' });
      decoded = await decodeTo16k(await blob.arrayBuffer());
    }
    return transcribe(decoded, SAMPLE_RATE, onProgress);
  }

  // 连续通话按说话停顿切出 PCM，和按住说话共用降噪、热词和识别后端。
  async function transcribe(samples, rate, onProgress, signal) {
    if (signal?.aborted) return '';
    const decoded = rate === SAMPLE_RATE ? samples : resample(samples, rate, SAMPLE_RATE);
    const trimmed = trimSilence(decoded, SAMPLE_RATE);
    if (trimmed.length < SAMPLE_RATE * 0.15) return ''; // 不到 0.15 秒，认了也没意义
    const pcm = normalize(trimmed);

    const st = await fetchServerStatus(true);
    if (signal?.aborted) return '';
    const backend = OVERRIDE_BACKEND || (st && st.backend) || 'auto';
    const whisperReady = !!(st && st.whisper && st.whisper.ready);

    // cloud / sensevoice / auto 先走服务端 /api/asr（服务端按配置路由 SenseVoice 或云端 API）
    if (backend !== 'local') {
      try {
        return fixHotwords(cleanTranscript(await transcribeRemote(pcm, signal)));
      } catch (err) {
        if (signal?.aborted) return '';
        if (backend === 'sensevoice' || backend === 'cloud') throw err;
        if (!whisperReady) throw err;
        console.warn('[asr] 服务端识别不可用，退回浏览器离线 whisper：', err);
      }
    } else if (st && !whisperReady) {
      throw new Error('浏览器离线模型尚未下载，请到「语音与朗读」一键下载或改用云端转写');
    }

    const transcriber = await getPipeline(onProgress);
    const result = await transcriber(pcm, {
      language: 'chinese',
      task: 'transcribe',
      num_beams: BEAMS,
      temperature: 0,
      chunk_length_s: 30,
    });
    const text = (result && result.text) || '';
    return fixHotwords(cleanTranscript(text));
  }

  async function cancel() {
    if (!session) return;
    if (session.nativeAndroid) {
      const { androidMic } = session;
      session = null;
      try { androidMic.cancel(); } catch (_) {}
      return;
    }
    const { stream, recorder } = session;
    session = null;
    try {
      if (recorder.state !== 'inactive') {
        const stopped = new Promise((resolve) => { recorder.onstop = resolve; });
        recorder.stop();
        await stopped;
      }
    } finally {
      stream.getTracks().forEach((track) => track.stop());
    }
  }

  window.MineAgentVoice = {
    available: true,
    model: MODEL,
    start,
    stop,
    cancel,
    transcribe,
    decodeBase64Pcm16,
    getPipeline,
    refreshConfig: () => fetchServerStatus(true),
  };
})();
