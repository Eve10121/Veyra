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
  //   auto（默认）= 先试本地 SenseVoice 服务，失败退回页面里的 whisper
  //   sensevoice  = 只用本地服务，失败就报错（不偷偷换模型）
  //   local       = 只用页面里的 whisper（老路子）
  // 想切：控制台 localStorage.ma_asr_backend，或地址加 ?asr_backend=local
  const ASR_BACKEND = (function () {
    try {
      const fromUrl = new URL(window.location.href).searchParams.get('asr_backend');
      if (fromUrl) return fromUrl;
      return localStorage.getItem('ma_asr_backend') || 'auto';
    } catch (_) {
      return 'auto';
    }
  })();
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

  // 热词纠正表：[whisper 常写错的样子, 你要的样子]。
  // 想加自己的：控制台里设 localStorage.ma_asr_hotwords = '[["错词","对词"]]'
  const HOTWORDS = (function () {
    const base = [
      ['锁冥', '锁暝'], ['锁明', '锁暝'], ['锁名', '锁暝'],
      ['千笑', '千咲'],
      ['马斯特', 'master'],
      ['比例比例', '哔哩哔哩'], ['哔哩比例', '哔哩哔哩'],
      ['丹顶贺', '丹顶鹤'], ['单顶鹤', '丹顶鹤'],
      ['停湖', '亭湖'], ['庭湖', '亭湖'],
      ['牛南', '牛腩'],
    ];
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

  // 第一次要把模型从本地服务读进来（small 约 237MB），之后走浏览器缓存
  function getPipeline(onProgress) {
    if (pipelinePromise) return pipelinePromise;
    pipelinePromise = (async () => {
      const lib = await loadLib();
      return lib.pipeline('automatic-speech-recognition', MODEL, {
        quantized: true,
        progress_callback: onProgress || undefined,
      });
    })();
    pipelinePromise.catch(() => { pipelinePromise = null; }); // 失败别把 promise 钉死
    return pipelinePromise;
  }

  async function start() {
    if (session) return;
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
  async function transcribeRemote(pcm) {
    const out = new Int16Array(pcm.length);
    for (let i = 0; i < pcm.length; i += 1) {
      const v = Math.max(-1, Math.min(1, pcm[i]));
      out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    const resp = await fetch('/api/asr', {
      method: 'POST',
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
    const decoded = await decodeTo16k(await blob.arrayBuffer());
    const trimmed = trimSilence(decoded, SAMPLE_RATE);
    if (trimmed.length < SAMPLE_RATE * 0.15) return ''; // 不到 0.15 秒，认了也没意义
    const pcm = normalize(trimmed);

    // 先试 SenseVoice（本地服务）；auto 模式下失败就退回 whisper，不让语音废掉
    if (ASR_BACKEND !== 'local') {
      try {
        return fixHotwords(cleanTranscript(await transcribeRemote(pcm)));
      } catch (err) {
        if (ASR_BACKEND === 'sensevoice') throw err;
        console.warn('[asr] SenseVoice 不可用，退回本地 whisper：', err);
      }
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
    getPipeline,
  };
})();
