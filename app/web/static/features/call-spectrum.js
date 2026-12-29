// 通话头像的环形频谱。浏览器、安卓录音桥和朗读共用同一段 PCM 分析，不另开音频源。
(() => {
  const features = window.VeyraFeatures = window.VeyraFeatures || {};
  const bands = 52;
  const tau = 2 * Math.PI;
  const directions = Array.from({ length: 2 * bands }, (_, i) => {
    const angle = tau * ((i - 12) / (2 * bands) - .25);
    return [Math.cos(angle), Math.sin(angle)];
  });

  // 低频排得更密，覆盖约 100 Hz 到 6.5 kHz。每个频点用 Goertzel 算法
  // 计算幅度，按频点间隔选取 Hann 窗宽，避免尖峰落在两个频点之间时消失。
  function filters(rate) {
    return Array.from({ length: bands }, (_, i) => {
      const frequency = 100 + 1050 * Math.expm1(2 * i / bands);
      const spacing = 2 * (frequency + 950) / bands;
      const length = Math.round(1.65 * rate / spacing);
      const weights = Float32Array.from({ length }, (_, j) => .5 - .5 * Math.cos(tau * j / length));
      const coeff = 2 * Math.cos(tau * frequency / rate);
      return samples => {
        let a = 0, b = 0;
        const offset = samples.length - length;
        for (let j = 0; j < length; j++) {
          const next = samples[offset + j] * weights[j] + coeff * a - b;
          b = a;
          a = next;
        }
        return 4 * Math.sqrt(Math.max(0, a * a + b * b - coeff * a * b)) / length;
      };
    });
  }

  function point(index, radius) {
    const [x, y] = directions[index];
    return (x * radius).toFixed(2) + ' ' + (y * radius).toFixed(2);
  }

  features.callSpectrum = function (mesh, dots) {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    const levels = new Float32Array(bands);
    const values = new Float32Array(bands);
    let rate, bank, samples, frame, power, lastDraw = 0;

    function draw() {
      // SVG 以头像半径为 100。内外环错开半格，交替连接形成连续三角网。
      const outer = [], inner = [], zigzag = [], lights = [];
      for (let i = 0; i < bands; i++) {
        const height = levels[i];
        const next = levels[(i + 1) % bands];
        const peak = point(2 * i, 110 + height * 27);
        const base = point(2 * i + 1, 110 + height * 2 - next * 5);
        outer.push(peak);
        inner.push(base);
        zigzag.push(peak, base);
        lights.push(
          'M' + point(2 * i, 104 - height * 2) + 'h.01',
          'M' + point(2 * i + 1, 104 + height * 2 - next * 2) + 'h.01'
        );
      }
      mesh.setAttribute('d', [outer, inner, zigzag].map(p => 'M' + p.join(' ') + 'Z').join(''));
      dots.setAttribute('d', lights.join(''));
    }

    function reset() {
      if (frame != null) cancelAnimationFrame(frame);
      frame = null;
      lastDraw = 0;
      samples?.fill(0);
      levels.fill(0);
      draw();
    }

    function render(now) {
      frame = null;
      if (now - lastDraw < 28) return;
      lastDraw = now;
      let peak = .015;
      for (let i = 0; i < bands; i++) {
        values[i] = power ? bank[i](samples) : 0;
        peak = Math.max(peak, values[i]);
      }
      // 相对频幅决定形状，整体音量限制高度。起音快、回落慢。
      for (let i = 0; i < bands; i++) {
        const target = Math.min(1, power * (.08 + 1.22 * Math.pow(values[i] / peak, 1.15)));
        levels[i] += (target - levels[i]) * (target > levels[i] ? .8 : .32);
        if (levels[i] < .004) levels[i] = 0;
      }
      draw();
    }

    function push(block, sampleRate, volume) {
      if (reduced.matches) return;
      if (!volume && !levels.some(v => v > 0)) return;
      if (rate !== sampleRate) {
        rate = sampleRate;
        bank = filters(rate);
        samples = new Float32Array(Math.ceil(.042 * rate));
      }
      // 麦克风是连续小块，朗读分析器提供完整的最近一帧。只保留末尾 42 ms。
      const n = Math.min(samples.length, block.length);
      samples.copyWithin(0, n);
      samples.set(block.subarray(block.length - n), samples.length - n);
      power = volume;
      if (frame == null) frame = requestAnimationFrame(render);
    }

    reset();
    return { push, reset };
  };
})();
