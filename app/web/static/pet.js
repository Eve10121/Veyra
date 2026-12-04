// 桌宠页面：画身体、把轮廓和拖动增量交给宿主。
//
// 窗口形态（宿主侧决定）：260×460 无边框置顶窗，**用 SetWindowRgn 裁成鱼的轮廓**。
// 所以页面要做的第一件事是把立绘的 alpha 通道算成一组矩形报上去：
//     region|<视口宽>,<视口高>|<x,y,w,h>;<x,y,w,h>|... [|<气泡x,y,w,h>]
// 宿主按客户端尺寸缩放后 SetWindowRgn —— 窗口之外根本不存在，窗口之内实心可点。
// 这就是「透明」的替代方案：不靠 color key（那会让鱼看得见却点不着）。
//
// 拖动：drag|dx,dy（屏幕坐标增量，宿主挪窗口）。用 screenX/screenY 而不是
// clientX/clientY —— 窗口自己在动，client 坐标会互相抵消。
(function () {
  const fish = document.getElementById('fish');
  const bubble = document.getElementById('bubble');
  const stage = document.getElementById('stage');

  const host = window.chrome && window.chrome.webview ? window.chrome.webview : null;

  function post(message) {
    if (!host) return;
    try { host.postMessage(message); } catch (_) { /* 宿主不在就当普通浏览器 */ }
  }

  // —— 轮廓 ——
  // alpha 阈值：48/255 以下当空白。抗锯齿的半透明边缘会被排除，轮廓线更直；
  // 阈值给太低反而会把毛边算进去，抠出来一圈更碎的锯齿。
  // 网格固定 1 个**物理像素**（换算在 computeRegion 里做），再靠 mergeRuns 纵向合并。
  const ALPHA_MIN = 48;
  const STEP = 1;
  let regionBusy = false;
  let regionTimer = null;

  /**
   * 把逐行扫描出来的短块做纵向合并：相邻行里「起止列完全相同」的两块合成一条高矩形。
   * 1px 网格逐行输出会有上千个 1px 高的矩形，合并后通常只剩几十到一百多条，
   * CombineRgn 也快，边缘也更干净。
   */
  function mergeRuns(rows) {
    const merged = [];
    const open = new Map();   // "x,w" -> merged 里那条还在往下长的矩形
    for (let i = 0; i < rows.length; i += 1) {
      const y = i * STEP;
      const spans = rows[i];
      const seen = new Set();
      for (const [x, w] of spans) {
        const key = `${x},${w}`;
        seen.add(key);
        const live = open.get(key);
        if (live && live.y + live.h === y) {
          live.h += STEP;
        } else {
          const run = { x, y, w, h: STEP };
          merged.push(run);
          open.set(key, run);
        }
      }
      for (const key of Array.from(open.keys())) {
        if (!seen.has(key)) open.delete(key);   // 这一行没有它了，停止延伸
      }
    }
    return merged;
  }

  async function computeRegion() {
    const img = new Image();
    img.src = '/avatar.png';
    await img.decode();

    // 按**物理像素**算蒙版：窗口是 260×460 设备像素，而在 150% 缩放下 CSS 视口
    // 只有 ~173×307。按 CSS 像素算等于用 1.5 倍粗的格子去描边，台阶会肉眼可见。
    const dpr = window.devicePixelRatio || 1;
    const viewW = Math.max(1, window.innerWidth);
    const viewH = Math.max(1, window.innerHeight);
    const box = fish.getBoundingClientRect();

    // 复刻 background-size: contain + 底部对齐 的实际绘制矩形
    const ratio = img.naturalWidth / img.naturalHeight;
    let drawW = box.width;
    let drawH = drawW / ratio;
    if (drawH > box.height) {
      drawH = box.height;
      drawW = drawH * ratio;
    }
    const drawLeft = box.left + (box.width - drawW) / 2;
    const drawTop = box.top + (box.height - drawH);   // 底对齐

    // 全部换算到物理像素
    const cw = Math.ceil(viewW * dpr);
    const ch = Math.ceil(viewH * dpr);
    const canvas = document.createElement('canvas');
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.clearRect(0, 0, cw, ch);
    ctx.drawImage(
      img,
      drawLeft * dpr, drawTop * dpr, drawW * dpr, drawH * dpr
    );
    const data = ctx.getImageData(0, 0, cw, ch).data;

    const rows = [];
    for (let y = 0; y < ch; y += 1) {
      const spans = [];
      let start = -1;
      for (let x = 0; x <= cw; x += 1) {
        const alpha = x < cw ? data[(y * cw + x) * 4 + 3] : 0;
        if (alpha > ALPHA_MIN && start < 0) {
          start = x;
        } else if (alpha <= ALPHA_MIN && start >= 0) {
          spans.push([start, x - start]);
          start = -1;
        }
      }
      rows.push(spans);
    }

    const merged = mergeRuns(rows);
    return {
      viewW: viewW * dpr,
      viewH: viewH * dpr,
      runs: merged.map((r) => [r.x, r.y, r.w, r.h]),
    };
  }

  async function sendRegion() {
    if (regionBusy) return;
    regionBusy = true;
    try {
      const { viewW, viewH, runs } = await computeRegion();
      const body = runs.map((r) => r.join(',')).join(';');
      let message = `region|${viewW},${viewH}|${body}`;
      // 气泡露出来时要把那块也保留在窗口里，否则会被轮廓裁掉
      if (bubble && !bubble.hidden) {
        const b = bubble.getBoundingClientRect();
        if (b.width > 0 && b.height > 0) {
          message += `|${Math.round(b.left)},${Math.round(b.top)},${Math.round(b.width)},${Math.round(b.height)}`;
        }
      }
      post(message);
    } catch (_) {
      /* 算不出来就退回矩形窗口，至少还能用 */
    } finally {
      regionBusy = false;
    }
  }

  function scheduleRegion() {
    clearTimeout(regionTimer);
    regionTimer = setTimeout(sendRegion, 60);
  }

  window.addEventListener('resize', scheduleRegion);
  window.addEventListener('load', scheduleRegion);

  // —— 拖动 ——
  let dragging = false;
  let lastX = 0;
  let lastY = 0;

  function beginDrag(event) {
    if (event.button !== 0) return;
    dragging = true;
    lastX = event.screenX;
    lastY = event.screenY;
    try { stage.setPointerCapture(event.pointerId); } catch (_) { /* 老浏览器 */ }
    event.preventDefault();
  }

  function moveDrag(event) {
    if (!dragging) return;
    const dx = Math.round(event.screenX - lastX);
    const dy = Math.round(event.screenY - lastY);
    if (dx === 0 && dy === 0) return;
    lastX = event.screenX;
    lastY = event.screenY;
    post(`drag|${dx},${dy}`);
  }

  function endDrag(event) {
    if (!dragging) return;
    dragging = false;
    try { stage.releasePointerCapture(event.pointerId); } catch (_) { /* 忽略 */ }
  }

  if (stage) {
    stage.addEventListener('pointerdown', beginDrag);
    stage.addEventListener('pointermove', moveDrag);
    stage.addEventListener('pointerup', endDrag);
    stage.addEventListener('pointercancel', endDrag);
    stage.addEventListener('contextmenu', (event) => event.preventDefault());
  }

  // —— 对外的小接口（Step 2.2 气泡 / Step 3 pet_cmd 都从这进来）——
  // 注意：这里不提供「形变类」动作（缩放/位移/旋转）—— 蒙版是静态的，
  // 鱼一动就会超出蒙版被裁。要动就换图（换完重算蒙版）或让宿主挪窗口。
  window.MineAgentPet = {
    say(text, ms) {
      if (!bubble) return;
      bubble.textContent = String(text || '');
      bubble.hidden = !bubble.textContent;
      scheduleRegion();
      clearTimeout(window.__maBubbleTimer);
      if (ms) {
        window.__maBubbleTimer = setTimeout(() => { bubble.hidden = true; scheduleRegion(); }, ms);
      }
    },
    hide() {
      if (!bubble) return;
      bubble.hidden = true;
      scheduleRegion();
    },
    setFigure(url) {
      if (!fish || !url) return;
      fish.style.backgroundImage = `url('${url}')`;
      scheduleRegion();   // 换图必须重算轮廓，否则新图会被旧蒙版裁掉
    },
  };

  scheduleRegion();
})();
