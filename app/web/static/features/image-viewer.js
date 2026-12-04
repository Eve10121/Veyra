// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：全屏看图（缩放/拖拽/关闭）
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.imageViewer = function (ctx) {
    const { log, isPicking } = ctx;
  // ── 点图片看大图（2026-11-19）────────────────────────────────────────
  // 她的截图、附件缩略图、自己发的图都能点开：全屏遮罩 + 双指/双击缩放 + 滚轮缩放 + 拖拽。
  // 纯前端，不动后端：图片本来就是 data URL，原图在手。
  const VIEWER_MAX_SCALE = 6;
  const viewerState = { scale: 1, x: 0, y: 0, pinch: null, drag: null, moved: false, lastTap: 0 };
  let viewerEl = null;
  let viewerImg = null;

  function ensureViewer() {
    if (viewerEl) return;
    viewerEl = document.createElement('div');
    viewerEl.id = 'imgViewer';
    viewerEl.className = 'img-viewer';
    viewerEl.hidden = true;
    viewerEl.innerHTML =
      '<img id="imgViewerImg" alt="" draggable="false">' +
      '<button type="button" id="imgViewerClose" aria-label="关闭">✕</button>';
    document.body.appendChild(viewerEl);
    viewerImg = viewerEl.querySelector('#imgViewerImg');
    viewerEl.querySelector('#imgViewerClose').addEventListener('click', closeViewer);
    viewerEl.addEventListener('click', (e) => {
      if (e.target === viewerEl && !viewerState.moved) closeViewer();
    });
    viewerEl.addEventListener('wheel', onViewerWheel, { passive: false });
    viewerEl.addEventListener('touchstart', onViewerTouchStart, { passive: false });
    viewerEl.addEventListener('touchmove', onViewerTouchMove, { passive: false });
    viewerEl.addEventListener('touchend', onViewerTouchEnd);
    viewerEl.addEventListener('touchcancel', onViewerTouchEnd);
    viewerEl.addEventListener('mousedown', onViewerMouseDown);
    viewerEl.addEventListener('dblclick', onViewerDblClick);
  }

  function applyViewer() {
    if (!viewerImg) return;
    viewerImg.style.transform =
      'translate(' + viewerState.x + 'px,' + viewerState.y + 'px) scale(' + viewerState.scale + ')';
  }

  function clampScale(v) {
    return Math.max(1, Math.min(VIEWER_MAX_SCALE, v));
  }

  function clampPan() {
    if (!viewerImg || viewerState.scale <= 1) {
      viewerState.x = 0;
      viewerState.y = 0;
      return;
    }
    const extraX = (viewerImg.clientWidth * (viewerState.scale - 1)) / 2;
    const extraY = (viewerImg.clientHeight * (viewerState.scale - 1)) / 2;
    viewerState.x = Math.max(-extraX, Math.min(extraX, viewerState.x));
    viewerState.y = Math.max(-extraY, Math.min(extraY, viewerState.y));
  }

  function openViewer(src) {
    if (!src) return;
    ensureViewer();
    viewerState.scale = 1;
    viewerState.x = 0;
    viewerState.y = 0;
    viewerState.moved = false;
    viewerImg.src = src;
    viewerEl.hidden = false;
    applyViewer();
    document.documentElement.classList.add('img-open');
  }

  function closeViewer() {
    if (!viewerEl || viewerEl.hidden) return;
    viewerEl.hidden = true;
    viewerImg.removeAttribute('src');
    document.documentElement.classList.remove('img-open');
    viewerState.scale = 1;
    viewerState.x = 0;
    viewerState.y = 0;
    viewerState.pinch = null;
    viewerState.drag = null;
    applyViewer();
  }

  function onViewerWheel(e) {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    viewerState.scale = clampScale(viewerState.scale * factor);
    clampPan();
    applyViewer();
  }

  function touchDist(a, b) {
    return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
  }

  function onViewerTouchStart(e) {
    viewerState.moved = false;
    if (e.touches.length === 2) {
      viewerState.pinch = { dist: touchDist(e.touches[0], e.touches[1]), scale: viewerState.scale };
      viewerState.drag = null;
      return;
    }
    if (e.touches.length !== 1) return;
    viewerState.drag = {
      x: e.touches[0].clientX,
      y: e.touches[0].clientY,
      tx: viewerState.x,
      ty: viewerState.y,
    };
    const now = Date.now();
    if (viewerState.lastTap && now - viewerState.lastTap < 320) {
      viewerState.scale = viewerState.scale > 1 ? 1 : 2.5;
      viewerState.x = 0;
      viewerState.y = 0;
      viewerState.lastTap = 0;
      viewerState.drag = null;
      applyViewer();
    } else {
      viewerState.lastTap = now;
    }
  }

  function onViewerTouchMove(e) {
    if (viewerState.pinch && e.touches.length === 2) {
      e.preventDefault();
      viewerState.moved = true;
      const dist = touchDist(e.touches[0], e.touches[1]);
      viewerState.scale = clampScale(viewerState.pinch.scale * (dist / viewerState.pinch.dist));
      clampPan();
      applyViewer();
      return;
    }
    if (!viewerState.drag || e.touches.length !== 1) return;
    const dx = e.touches[0].clientX - viewerState.drag.x;
    const dy = e.touches[0].clientY - viewerState.drag.y;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) viewerState.moved = true;
    if (viewerState.scale <= 1) {
      if (dy > 90 && Math.abs(dx) < 70) {
        closeViewer();
        return;
      }
      viewerState.x = 0;
      viewerState.y = 0;
      applyViewer();
      return;
    }
    e.preventDefault();
    viewerState.x = viewerState.drag.tx + dx;
    viewerState.y = viewerState.drag.ty + dy;
    clampPan();
    applyViewer();
  }

  function onViewerTouchEnd() {
    viewerState.pinch = null;
    viewerState.drag = null;
  }

  function onViewerMouseDown(e) {
    if (e.button !== 0 || viewerState.scale <= 1) return;
    viewerState.moved = false;
    const start = { x: e.clientX, y: e.clientY, tx: viewerState.x, ty: viewerState.y };
    const move = (ev) => {
      const dx = ev.clientX - start.x;
      const dy = ev.clientY - start.y;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) viewerState.moved = true;
      viewerState.x = start.tx + dx;
      viewerState.y = start.ty + dy;
      clampPan();
      applyViewer();
    };
    const up = () => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  }

  function onViewerDblClick() {
    viewerState.scale = viewerState.scale > 1 ? 1 : 2.5;
    viewerState.x = 0;
    viewerState.y = 0;
    applyViewer();
  }

  log.addEventListener('click', (e) => {
    if (isPicking()) return;
    const img = e.target.closest('img.shot, img.attach-thumb');
    if (!img) return;
    e.preventDefault();
    e.stopPropagation();
    openViewer(img.currentSrc || img.src);
  }, true);
    return { openViewer, closeViewer };
  };
})();
