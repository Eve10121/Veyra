// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：悬浮羁绊档案球与环形展开
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.bondDrawer = function (ctx) {
    const { getAvatarKey, escapeHtml, UIT, botNameEl } = ctx;
    const ball = document.getElementById('bondBall');
    const pop = document.getElementById('bondPop');
    const closeBtn = document.getElementById('bondClose');
    const body = document.getElementById('bondBody');
    const sub = document.getElementById('bondSub');
    const composer = document.querySelector('.composer');
    const stageEl = document.querySelector('.app');
    const logEl = document.getElementById('log');
    if (!ball || !pop || !closeBtn || !body) return;

    let open = false;
    let reqSeq = 0;
    // 四片花瓣的图标（2026-11-30）：只做视觉点缀，别放太多信息
    const BOND_ICONS = { 关系: '🤍', 偏好: '✨', 约定: '🤞', 进行中: '⏳' };

    // —— 环形模式（2026-11-30 改版）：点击后球居中，花瓣从左下顺时针绕球绽开；关闭时从右上逆时针收起再归位 ——
    // [列, 排]：-1 = 左/上，1 = 右/下
    const RING_SLOTS = { 关系: [-1, -1], 偏好: [1, -1], 约定: [-1, 1], 进行中: [1, 1] };
    // 顺时针绽开：约定(左下) → 关系(左上) → 偏好(右上) → 进行中(右下)
    const BLOOM_ORDER = { 约定: 0, 关系: 1, 偏好: 2, 进行中: 3 };
    // 逆时针收起：偏好(右上) → 关系(左上) → 约定(左下) → 进行中(右下)
    const FOLD_ORDER = { 偏好: 0, 关系: 1, 约定: 2, 进行中: 3 };
    let savedReturnPos = null;     // 展开前球的位置（关闭后平滑滑回）
    let isReturning = false;
    let isClosing = false;
    let ballArrived = false;
    let moveTimer = 0;
    let bloomTimer = 0;
    let closeTimer = 0;
    let activeRingCenter = null;   // 当前环形的圆心坐标
    let lastRenderSig = '';

    function reducedMotion() {
      return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    function stageRect() {
      if (stageEl) {
        const r = stageEl.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) return r;
      }
      return {
        left: 0,
        top: 0,
        right: window.innerWidth,
        bottom: window.innerHeight,
        width: window.innerWidth,
        height: window.innerHeight,
      };
    }

    function clamp(v, min, max) {
      return Math.max(min, Math.min(max, v));
    }

    function ringMetrics() {
      const sr = stageRect();
      if (window.innerWidth <= 600) {
        const ballScale = 1;
        const ballSize = ball.offsetWidth || 44;
        const gapX = 8;
        const margin = 8;
        const maxMobileW = Math.floor((sr.width - ballSize - gapX * 2 - margin * 2) / 2);
        const w = Math.max(112, Math.min(Math.round(sr.width * 0.36), maxMobileW, 180));
        const h = Math.round(clamp(w * 0.33, 42, 54));
        const gapY = Math.round(h * 0.65);
        return {
          w,
          h,
          gapX,
          gapY,
          margin,
          compact: true,
          ballSize,
          ballScale,
          font: 14,
          icon: 16,
          count: 11.5,
          padY: 10,
          padX: 12,
          radius: Math.round(clamp(h * 0.28, 14, 18)),
        };
      }
      const rawW = clamp(sr.width * 0.21, 200, 248);
      const maxFitW = Math.floor((sr.width - 110) / 2);
      const w = Math.round(Math.max(156, Math.min(rawW, maxFitW)));
      const h = Math.round(w * 0.295);
      const gapX = Math.round(clamp(w * 0.075, 15, 20));
      const gapY = Math.round(h * 0.68);
      const fontScale = clamp(w / 220, 0.92, 1.12);
      const ballScale = clamp(1.25 * fontScale, 1.15, 1.32);
      const ballSize = Math.round(44 * ballScale);
      return {
        w,
        h,
        gapX,
        gapY,
        margin: 12,
        compact: false,
        ballSize,
        ballScale,
        font: Math.round(17.5 * fontScale),
        icon: Math.round(19.5 * fontScale),
        count: Math.round(13 * fontScale),
        padY: Math.round(15 * fontScale),
        padX: Math.round(19 * fontScale),
        radius: Math.round(clamp(h * 0.28, 16, 20)),
      };
    }

    function ringOffset(m) {
      const ballW = m.ballSize || ball.offsetWidth || 44;
      return {
        dx: m.w / 2 + ballW / 2 + m.gapX,   // 花瓣中心到球心的水平距离
        dy: m.h / 2 + m.gapY / 2,           // 花瓣中心到球心的垂直距离
      };
    }

    function ringFitsAt(cx, cy, m) {
      const sr = stageRect();
      const { dx, dy } = ringOffset(m);
      return Object.values(RING_SLOTS).every(([sx, sy]) => {
        const px = cx + sx * dx;
        const py = cy + sy * dy;
        return px - m.w / 2 >= sr.left + m.margin && px + m.w / 2 <= sr.right - m.margin
          && py - (m.h / 2 + 4) >= sr.top + m.margin && py + (m.h / 2 + 4) <= sr.bottom - m.margin;
      });
    }

    function viewportRingCenter(m) {
      const sr = stageRect();
      const { dy } = ringOffset(m);
      const padY = dy + m.h / 2 + m.margin;
      const cx = Math.round(sr.left + sr.width / 2);
      let idealY;
      if (!m.compact && logEl) {
        const lr = logEl.getBoundingClientRect();
        idealY = lr.height > 120 ? Math.round(lr.top + lr.height / 2) : Math.round(sr.top + sr.height / 2);
      } else {
        idealY = Math.round(sr.top + sr.height * 0.44);
      }
      const cy = Math.max(sr.top + padY, Math.min(idealY, sr.bottom - padY));
      return { cx, cy };
    }

    function resolveRingCenter(m) {
      const r = ball.getBoundingClientRect();
      const bx = r.left + r.width / 2;
      const by = r.top + r.height / 2;
      const { cx, cy } = viewportRingCenter(m);
      if (!ringFitsAt(cx, cy, m)) return null;
      const dist = Math.hypot(cx - bx, cy - by);
      return { cx, cy, glideMs: dist > 6 ? 190 : 0 };
    }

    function clearMoveTimer() {
      if (moveTimer) {
        clearTimeout(moveTimer);
        moveTimer = 0;
      }
    }

    function clearBloomTimer() {
      if (bloomTimer) {
        clearTimeout(bloomTimer);
        bloomTimer = 0;
      }
    }

    function clearCloseTimer() {
      if (closeTimer) {
        clearTimeout(closeTimer);
        closeTimer = 0;
      }
    }

    function centerBall(cx, cy, instant) {
      clearMoveTimer();
      isReturning = false;
      const w = ball.offsetWidth || 44;
      const h = ball.offsetHeight || 44;
      const r = ball.getBoundingClientRect();
      if (!savedReturnPos) {
        savedReturnPos = { left: r.left, top: r.top, hadLeft: Boolean(ball.style.left) };
      }
      if (!ball.style.left) {
        ball.style.left = Math.round(r.left) + 'px';
        ball.style.top = Math.round(r.top) + 'px';
        ball.style.right = 'auto';
        ball.style.bottom = 'auto';
        if (!instant) void ball.offsetWidth;
      }
      ball.classList.toggle('is-moving', !instant);
      ball.style.left = Math.round(cx - w / 2) + 'px';
      ball.style.top = Math.round(cy - h / 2) + 'px';
      ball.style.right = 'auto';
      ball.style.bottom = 'auto';
      if (!instant) {
        moveTimer = setTimeout(() => {
          ball.classList.remove('is-moving');
          moveTimer = 0;
        }, 240);
      }
    }

    function restoreBall(keepPosition) {
      clearMoveTimer();
      activeRingCenter = null;
      if (!savedReturnPos) {
        isReturning = false;
        ball.classList.remove('is-moving');
        return;
      }
      if (keepPosition) {
        savedReturnPos = null;
        isReturning = false;
        ball.classList.remove('is-moving');
        return;
      }
      isReturning = true;
      const target = clampPos(savedReturnPos.left, savedReturnPos.top);
      ball.classList.add('is-moving');
      ball.style.left = Math.round(target.x) + 'px';
      ball.style.top = Math.round(target.y) + 'px';
      ball.style.right = 'auto';
      ball.style.bottom = 'auto';
      moveTimer = setTimeout(() => {
        const ret = savedReturnPos;
        savedReturnPos = null;
        isReturning = false;
        moveTimer = 0;
        ball.classList.remove('is-moving');
        if (ret && !ret.hadLeft) {
          ball.style.left = '';
          ball.style.top = '';
          ball.style.right = '';
          ball.style.bottom = '';
          placeBall();
        }
      }, 240);
    }

    function applyRing(cx, cy, m) {
      const metrics = m || ringMetrics();
      const { dx, dy } = ringOffset(metrics);
      activeRingCenter = { cx, cy };
      pop.classList.add('is-ring');
      pop.style.setProperty('--petal-w', `${metrics.w}px`);
      pop.style.setProperty('--petal-h', `${metrics.h}px`);
      pop.style.setProperty('--petal-radius', `${metrics.radius}px`);
      pop.style.setProperty('--petal-font', `${metrics.font}px`);
      pop.style.setProperty('--petal-icon', `${metrics.icon}px`);
      pop.style.setProperty('--petal-count', `${metrics.count}px`);
      pop.style.setProperty('--petal-pad-y', `${metrics.padY}px`);
      pop.style.setProperty('--petal-pad-x', `${metrics.padX}px`);
      ball.style.setProperty('--ring-ball-scale', metrics.ballScale.toFixed(3));
      body.querySelectorAll('.bond-petal').forEach((el) => {
        const name = el.querySelector('.bond-petal-name').textContent;
        const slot = RING_SLOTS[name];
        if (!slot) return;
        // 用 left/top 直接算「左上角」：不能用 transform 居中 —— 绽开动画的
        // fill-mode: both 会把 transform 定死成 translate(0,0)，-50% 会被吃掉（2026-11-30 实机）。
        // 居中用固定负 margin（写在 CSS 里）：transform 会被动画覆盖，测量高度又不稳
        el.style.left = Math.round(cx + slot[0] * dx) + 'px';
        el.style.top = Math.round(cy + slot[1] * dy) + 'px';
        el.style.setProperty('--from-x', Math.round(-slot[0] * dx) + 'px');
        el.style.setProperty('--from-y', Math.round(-slot[1] * dy) + 'px');
      });
    }

    function triggerRingBloom() {
      if (!open || !pop.classList.contains('is-ring')) return;
      if (!body.querySelector('.bond-petal')) return;
      if (pop.classList.contains('is-bloomed')) return;
      pop.classList.remove('is-staging', 'is-closing');
      void pop.offsetWidth;
      pop.classList.add('is-bloomed');
    }

    function clearRing() {
      activeRingCenter = null;
      pop.classList.remove('is-ring', 'is-staging', 'is-bloomed', 'is-closing');
      pop.style.removeProperty('--petal-w');
      pop.style.removeProperty('--petal-h');
      pop.style.removeProperty('--petal-radius');
      pop.style.removeProperty('--petal-font');
      pop.style.removeProperty('--petal-icon');
      pop.style.removeProperty('--petal-count');
      pop.style.removeProperty('--petal-pad-y');
      pop.style.removeProperty('--petal-pad-x');
      ball.classList.remove('is-ring-host');
      ball.style.removeProperty('--ring-ball-scale');
      body.querySelectorAll('.bond-petal').forEach((el) => {
        el.style.left = '';
        el.style.top = '';
        el.style.removeProperty('--from-x');
        el.style.removeProperty('--from-y');
      });
    }

    // —— 详情面板（2026-11-30）：环里点花瓣不拉宽它，另开一块显示这一类 ——
    let currentGroups = [];
    const detail = document.getElementById('bondDetail');
    const detailTitle = document.getElementById('bondDetailTitle');
    const detailBody = document.getElementById('bondDetailBody');
    const detailClose = document.getElementById('bondDetailClose');

    function cardHtml(item) {
      const badge = item.retired
        ? '<span class="bond-badge is-retired">（已过期）</span>'
        : (item.pinned ? '<span class="bond-badge is-pinned">钉住</span>' : '');
      return (
        `<div class="bond-card${item.retired ? ' is-retired' : ''}" title="${escapeHtml(item.text)}">` +
          `<span class="bond-card-text">${escapeHtml(item.text)}</span>${badge}` +
        '</div>'
      );
    }

    function placeDetail() {
      if (!detail || detail.hidden) return;
      detail.style.maxHeight = '';
      const sr = stageRect();
      const m = ringMetrics();
      const { dx, dy } = ringOffset(m);
      const r = ball.getBoundingClientRect();
      const cx = activeRingCenter ? activeRingCenter.cx : (r.left + r.width / 2);
      const cy = activeRingCenter ? activeRingCenter.cy : (r.top + r.height / 2);
      const ringLeft = cx - dx - m.w / 2;
      const ringRight = cx + dx + m.w / 2;
      const ringTop = cy - dy - m.h / 2;
      const ringBottom = cy + dy + m.h / 2;
      const margin = 12;
      const gap = 14;
      const w = detail.offsetWidth || 320;
      const h = detail.offsetHeight || 200;

      if (!m.compact && (ringLeft - gap - w >= sr.left + margin || ringRight + gap + w <= sr.right - margin)) {
        const putLeft = ringLeft - gap - w >= sr.left + margin;
        const left = putLeft ? ringLeft - gap - w : ringRight + gap;
        const top = Math.max(margin, Math.min(cy - h / 2, window.innerHeight - h - margin));
        detail.dataset.side = putLeft ? 'left' : 'right';
        detail.style.left = Math.round(left) + 'px';
        detail.style.top = Math.round(top) + 'px';
        return;
      }

      const roomBelow = window.innerHeight - ringBottom - gap - margin;
      const roomAbove = ringTop - gap - margin;
      const putBelow = roomBelow >= Math.min(h, 180) || roomBelow >= roomAbove;
      const avail = putBelow ? roomBelow : roomAbove;
      detail.style.maxHeight = Math.round(Math.max(150, Math.min(avail, 420))) + 'px';
      const h2 = detail.offsetHeight || h;
      const rawTop = putBelow ? ringBottom + gap : ringTop - gap - h2;
      const top = Math.max(margin, Math.min(rawTop, window.innerHeight - h2 - margin));
      const left = Math.max(sr.left + margin, Math.min(cx - w / 2, sr.right - w - margin));
      detail.dataset.side = putBelow ? 'bottom' : 'top';
      detail.style.left = Math.round(left) + 'px';
      detail.style.top = Math.round(top) + 'px';
    }

    let detailHideTimer = null;
    function clearDetailTimer() {
      if (detailHideTimer !== null) {
        window.clearTimeout(detailHideTimer);
        detailHideTimer = null;
      }
    }

    function hideDetail(immediate) {
      body.querySelectorAll('.bond-petal.is-active').forEach((el) => el.classList.remove('is-active'));
      if (!detail || detail.hidden) return;
      clearDetailTimer();
      if (immediate === true || reducedMotion()) {
        detail.classList.remove('is-open', 'is-closing');
        detail.hidden = true;
        delete detail.dataset.slot;
        return;
      }
      detail.classList.remove('is-open');
      detail.classList.add('is-closing');
      detailHideTimer = window.setTimeout(() => {
        detailHideTimer = null;
        detail.classList.remove('is-closing');
        detail.hidden = true;
        delete detail.dataset.slot;
      }, 190);
    }

    function showDetail(slot) {
      if (!detail) return;
      // 再点同一片 = 收起
      if (!detail.hidden && !detail.classList.contains('is-closing') && detail.dataset.slot === slot) {
        hideDetail(false);
        return;
      }
      clearDetailTimer();
      const wasHidden = detail.hidden || detail.classList.contains('is-closing');
      detail.classList.remove('is-closing');
      const group = currentGroups.find((entry) => entry.slot === slot);
      const items = group ? group.items : [];
      detail.dataset.slot = slot;
      detailTitle.textContent = `${slot} · ${items.length} 条`;
      detailBody.innerHTML = items.length
        ? items.map(cardHtml).join('')
        : '<div class="bond-slot-empty">暂无</div>';
      detail.hidden = false;
      body.querySelectorAll('.bond-petal').forEach((el) => {
        const nameEl = el.querySelector('.bond-petal-name');
        el.classList.toggle('is-active', Boolean(nameEl && nameEl.textContent === slot));
      });
      placeDetail();
      if (wasHidden) {
        if (reducedMotion()) {
          detail.classList.add('is-open');
        } else {
          detail.classList.remove('is-open');
          void detail.offsetWidth;
          detail.classList.add('is-open');
        }
      } else {
        detail.classList.add('is-open');
        detailBody.classList.remove('is-swap');
        void detailBody.offsetWidth;
        detailBody.classList.add('is-swap');
      }
    }

    if (detailClose) detailClose.addEventListener('click', () => hideDetail(false));

    function render(items) {
      const grouped = UIT.groupBondItems(items);
      currentGroups = grouped.groups || [];
      if (!grouped.total) {
        lastRenderSig = '';
        body.classList.remove('bond-petals');
        body.innerHTML = '<div class="bond-empty">还没有记住什么</div>';
        clearRing();
        restoreBall(false);
        if (open) place();
        return;
      }
      const nextSig = JSON.stringify(grouped.groups);
      if (!body.classList.contains('bond-petals') || lastRenderSig !== nextSig) {
        lastRenderSig = nextSig;
        body.classList.add('bond-petals');
        body.innerHTML = grouped.groups.map((group) => {
          const icon = BOND_ICONS[group.slot] || '•';
          const bloom = BLOOM_ORDER[group.slot] ?? 0;
          const fold = FOLD_ORDER[group.slot] ?? 0;
          const listHtml = group.items.length
            ? group.items.map(cardHtml).join('')
            : '<div class="bond-slot-empty">暂无</div>';
          return (
            '<section class="bond-petal' + (group.items.length ? '' : ' is-empty') + '" style="--bloom:' + bloom + ';--fold:' + fold + '">' +
              '<button type="button" class="bond-petal-head" aria-expanded="false">' +
                `<span class="bond-petal-icon" aria-hidden="true">${icon}</span>` +
                `<span class="bond-petal-name">${escapeHtml(group.slot)}</span>` +
                `<span class="bond-petal-count">${group.items.length}</span>` +
              '</button>' +
              `<div class="bond-petal-body"><div class="bond-petal-inner">${listHtml}</div></div>` +
            '</section>'
          );
        }).join('');
      }
      if (open) {
        const m = ringMetrics();
        if (activeRingCenter && ringFitsAt(activeRingCenter.cx, activeRingCenter.cy, m)) {
          applyRing(activeRingCenter.cx, activeRingCenter.cy, m);
          if (ballArrived) triggerRingBloom();
        } else {
          const plan = resolveRingCenter(m);
          if (plan) {
            centerBall(plan.cx, plan.cy, reducedMotion());
            applyRing(plan.cx, plan.cy, m);
            if (ballArrived) triggerRingBloom();
          } else {
            clearRing();
            restoreBall(false);
            place();
          }
        }
      } else {
        clearRing();
      }
    }

    async function loadProfile() {
      const seq = ++reqSeq;
      const key = getAvatarKey() || '';
      if (sub) {
        const who = botNameEl ? botNameEl.textContent.trim() : '';
        sub.textContent = who ? `${who} · 长期档案` : '当前人格的长期档案';
      }
      if (!body.innerHTML) {
        body.innerHTML = '<div class="bond-empty">读取中…</div>';
      }
      try {
        const url = '/api/memory/profile' + (key ? '?key=' + encodeURIComponent(key) : '');
        const resp = await fetch(url);
        if (seq !== reqSeq) return;
        if (!resp.ok) {
          body.innerHTML = '<div class="bond-empty">暂时读不到档案</div>';
          return;
        }
        const data = await resp.json();
        if (seq !== reqSeq) return;
        render(data && data.items);
      } catch (_) {
        if (seq !== reqSeq) return;
        body.innerHTML = '<div class="bond-empty">暂时读不到档案</div>';
      }
    }

    // 球贴着输入舱上沿（fixed，bottom 由 composer 的真实高度算）；拖过之后位置归用户
    function placeBall() {
      if (ball.style.left) return;
      if (!composer) return;
      const rect = composer.getBoundingClientRect();
      ball.style.bottom = Math.max(12, Math.round(window.innerHeight - rect.top + 14)) + 'px';
    }

    // 浮窗优先贴在球上方；球拖到上半屏、上方放不下时改贴球下方，四边都夹进视口
    function place() {
      if (!open) return;
      // 环形模式：整层铺满屏幕，花瓣由 applyRing() 定位，不再贴球夹
      if (pop.classList.contains('is-ring')) return;
      const margin = 12;
      const gap = 10;
      const r = ball.getBoundingClientRect();
      const width = pop.offsetWidth || 336;
      const roomAbove = r.top - gap - margin;
      const roomBelow = window.innerHeight - r.bottom - gap - margin;
      const openBelow = roomAbove < 280 && roomBelow > roomAbove;
      const room = Math.max(220, openBelow ? roomBelow : roomAbove);
      pop.style.maxHeight = Math.round(Math.min(room, window.innerHeight * 0.68, 560)) + 'px';
      const height = pop.offsetHeight || 0;
      const left = Math.max(margin, Math.min(r.right - width, window.innerWidth - width - margin));
      const rawTop = openBelow ? (r.bottom + gap) : (r.top - gap - height);
      const top = Math.max(margin, Math.min(rawTop, window.innerHeight - height - margin));
      pop.style.left = Math.round(left) + 'px';
      pop.style.top = Math.round(top) + 'px';
    }

    function finishClose(keepPosition) {
      clearCloseTimer();
      clearBloomTimer();
      isClosing = false;
      ballArrived = false;
      pop.classList.remove('open', 'is-closing', 'is-staging', 'is-bloomed');
      pop.setAttribute('aria-hidden', 'true');
      ball.classList.remove('is-open', 'is-ring-host');
      ball.style.removeProperty('--ring-ball-scale');
      ball.setAttribute('aria-expanded', 'false');
      restoreBall(Boolean(keepPosition));
    }

    function setOpen(next, opts) {
      if (!next) {
        const instant = Boolean(opts && opts.instant);
        const keepPos = Boolean(opts && opts.keepPosition);
        open = false;
        clearBloomTimer();
        hideDetail();
        if (pop.classList.contains('is-ring') && pop.classList.contains('is-bloomed') && !instant && !keepPos && !reducedMotion()) {
          clearCloseTimer();
          isClosing = true;
          pop.classList.remove('is-bloomed', 'is-staging');
          void pop.offsetWidth;
          pop.classList.add('is-closing');
          closeTimer = setTimeout(() => finishClose(false), 340);
          return;
        }
        finishClose(keepPos);
        return;
      }

      clearCloseTimer();
      clearBloomTimer();
      isClosing = false;
      open = true;
      hideDetail();
      const m = ringMetrics();
      const plan = resolveRingCenter(m);
      const reduced = reducedMotion();
      pop.classList.remove('is-closing', 'is-bloomed');
      pop.classList.add('open');
      pop.setAttribute('aria-hidden', 'false');
      ball.classList.add('is-open');
      ball.setAttribute('aria-expanded', 'true');
      if (plan) {
        ball.classList.add('is-ring-host');
        ball.style.setProperty('--ring-ball-scale', m.ballScale.toFixed(3));
        centerBall(plan.cx, plan.cy, reduced);
        pop.classList.add('is-ring', 'is-staging');
        activeRingCenter = { cx: plan.cx, cy: plan.cy };
        if (body.querySelector('.bond-petal')) applyRing(plan.cx, plan.cy, m);
        ballArrived = false;
        const delay = reduced ? 0 : plan.glideMs;
        if (delay > 0) {
          bloomTimer = setTimeout(() => {
            bloomTimer = 0;
            ballArrived = true;
            triggerRingBloom();
          }, delay);
        } else {
          ballArrived = true;
          triggerRingBloom();
        }
      } else {
        clearRing();
      }
      loadProfile();
      if (!plan) place();
      // 焦点给浮窗本身（tabindex=-1，不画焦点环）：读屏能念出这是一张档案卡，
      // 键盘用户 Tab 一下就到关闭键；鼠标用户不会看到突兀的蓝框。
      pop.focus({ preventScroll: true });
    }

    // —— 拖动 + 记住位置（2026-11-30）——
    // 位置存 localStorage；手机上拖到边缘会「缩进去」，只露一条边和一个小箭头，点一下再出来。
    const POS_KEY = 'veyra.bond.ball';
    const NARROW = () => window.innerWidth <= 600;
    const EDGE = 46;              // 离边缘多近算「贴边」
    const TUCK_RATIO = 0.62;      // 缩进去时藏掉多少（宽度 × 这个比例）
    let dragged = false;

    function readPos() {
      try {
        const raw = localStorage.getItem(POS_KEY);
        if (!raw) return null;
        const pos = JSON.parse(raw);
        return typeof pos.x === 'number' && typeof pos.y === 'number' ? pos : null;
      } catch (_) {
        return null;
      }
    }
    function writePos(pos) {
      try {
        localStorage.setItem(POS_KEY, JSON.stringify(pos));
      } catch (_) { /* 隐私模式就不记了 */ }
    }
    function clampPos(x, y) {
      const w = ball.offsetWidth || 44;
      const h = ball.offsetHeight || 44;
      const m = 8;
      return {
        x: Math.max(m, Math.min(x, window.innerWidth - w - m)),
        y: Math.max(m, Math.min(y, window.innerHeight - h - m)),
      };
    }
    function placeBallAt(pos) {
      const p = clampPos(pos.x, pos.y);
      ball.style.left = Math.round(p.x) + 'px';
      ball.style.top = Math.round(p.y) + 'px';
      ball.style.right = 'auto';
      ball.style.bottom = 'auto';
      return p;
    }
    function untuck() {
      const w = ball.offsetWidth || 44;
      const y = ball.getBoundingClientRect().top;
      const side = ball.classList.contains('tuck-left') ? 'left' : 'right';
      const x = side === 'left' ? 12 : window.innerWidth - w - 12;
      ball.classList.remove('is-tucked', 'tuck-left', 'tuck-right');
      const p = placeBallAt({ x, y });
      writePos({ x: Math.round(p.x), y: Math.round(p.y) });
    }
    function tuck(side) {
      const w = ball.offsetWidth || 44;
      const y = ball.getBoundingClientRect().top;
      const x = side === 'left' ? -w * TUCK_RATIO : window.innerWidth - w * (1 - TUCK_RATIO);
      ball.style.left = Math.round(x) + 'px';
      ball.style.top = Math.round(y) + 'px';
      ball.style.right = 'auto';
      ball.style.bottom = 'auto';
      ball.classList.add('is-tucked');
      ball.classList.toggle('tuck-left', side === 'left');
      ball.classList.toggle('tuck-right', side === 'right');
      writePos({ x: Math.round(x), y: Math.round(y), tuck: side });
      if (open) setOpen(false);
    }

    ball.addEventListener('dragstart', (event) => event.preventDefault());
    ball.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      try { ball.setPointerCapture(event.pointerId); } catch (_) { /* 老 WebView */ }
      const rect = ball.getBoundingClientRect();
      const start = { x: event.clientX, y: event.clientY, left: rect.left, top: rect.top };
      dragged = false;
      const move = (ev) => {
        const dx = ev.clientX - start.x;
        const dy = ev.clientY - start.y;
        if (!dragged && Math.hypot(dx, dy) < 5) return;
        if (!dragged && (open || isClosing)) setOpen(false, { keepPosition: true, instant: true });
        else if (!dragged && (isReturning || savedReturnPos)) restoreBall(true);
        dragged = true;
        ball.classList.add('is-dragging');
        ball.classList.remove('is-tucked', 'tuck-left', 'tuck-right');
        placeBallAt({ x: start.left + dx, y: start.top + dy });
        if (ev.cancelable) ev.preventDefault();
      };
      const finish = () => {
        ball.classList.remove('is-dragging');
        ball.removeEventListener('pointermove', move);
        ball.removeEventListener('pointerup', finish);
        ball.removeEventListener('pointercancel', finish);
        if (!dragged) return;
        const r = ball.getBoundingClientRect();
        const cx = r.left + r.width / 2;
        if (NARROW() && cx < EDGE) {
          tuck('left');
        } else if (NARROW() && cx > window.innerWidth - EDGE) {
          tuck('right');
        } else {
          const p = placeBallAt({ x: r.left, y: r.top });
          writePos({ x: Math.round(p.x), y: Math.round(p.y) });
        }
      };
      ball.addEventListener('pointermove', move);
      ball.addEventListener('pointerup', finish);
      ball.addEventListener('pointercancel', finish);
    });

    ball.addEventListener('click', () => {
      if (dragged) {
        dragged = false;
        return;
      }
      // 缩在边上时，点它是「拉出来」，不是打开面板
      if (ball.classList.contains('is-tucked')) {
        untuck();
        return;
      }
      setOpen(!open);
    });
    closeBtn.addEventListener('click', () => setOpen(false));
    // 花瓣：桌面靠 CSS :hover 展开；触屏没有 hover，点一下切换 is-open（一次只开一片）
    body.addEventListener('click', (event) => {
      const head = event.target.closest ? event.target.closest('.bond-petal-head') : null;
      if (!head) return;
      const petal = head.parentElement;
      if (!petal || petal.classList.contains('is-empty')) return;
      // 环形模式（2026-11-30 用户要求）：胶囊不拉宽，另开详情面板
      if (pop.classList.contains('is-ring')) {
        const slot = petal.querySelector('.bond-petal-name').textContent;
        showDetail(slot);
        return;
      }
      const next = !petal.classList.contains('is-open');
      body.querySelectorAll('.bond-petal.is-open').forEach((item) => {
        item.classList.remove('is-open');
        const h = item.querySelector('.bond-petal-head');
        if (h) h.setAttribute('aria-expanded', 'false');
      });
      petal.classList.toggle('is-open', next);
      head.setAttribute('aria-expanded', next ? 'true' : 'false');
      requestAnimationFrame(() => { if (open) place(); });
    });
    // 展开/收起会改变高度：收尾后重新贴着球定位，别让浮窗顶出屏幕
    body.addEventListener('transitionend', (event) => {
      const el = event.target;
      if (el && el.classList && el.classList.contains('bond-petal-body') && open) place();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && open) {
        setOpen(false);
        ball.focus({ preventScroll: true });
      }
    });
    // 点浮窗和球以外的地方就收起来（不用全屏遮罩，别挡住聊天）
    document.addEventListener('pointerdown', (event) => {
      if (!open) return;
      if (pop.contains(event.target) || ball.contains(event.target)) return;
      if (detail && !detail.hidden && detail.contains(event.target)) return;
      setOpen(false);
    });
    // 点侧栏里的面板入口 = 用户走了
    document.querySelectorAll('.rail-item[data-panel]').forEach((item) => {
      item.addEventListener('click', () => {
        if (open || isClosing) setOpen(false, { instant: true });
      });
    });
    window.addEventListener('resize', () => {
      if (open && pop.classList.contains('is-ring')) {
        const m = ringMetrics();
        const { cx, cy } = viewportRingCenter(m);
        if (ringFitsAt(cx, cy, m)) {
          centerBall(cx, cy, true);
          applyRing(cx, cy, m);
          placeDetail();
        } else {
          clearRing();
          restoreBall(false);
          place();
        }
        return;
      }
      if (!isReturning) {
        placeBall();
        if (ball.style.left) {
          // 拖过的球：窗口变小也要留在屏幕里（缩在边上就保持缩着）
          const r = ball.getBoundingClientRect();
          if (ball.classList.contains('is-tucked')) {
            const side = ball.classList.contains('tuck-left') ? 'left' : 'right';
            const w = ball.offsetWidth || 44;
            ball.style.left = Math.round(side === 'left' ? -w * TUCK_RATIO : window.innerWidth - w * (1 - TUCK_RATIO)) + 'px';
          } else {
            placeBallAt({ x: r.left, y: r.top });
          }
        }
      }
      if (open) place();
    });
    if (stageEl && typeof ResizeObserver === 'function') {
      new ResizeObserver(() => {
        if (!open || !pop.classList.contains('is-ring')) return;
        const m = ringMetrics();
        const { cx, cy } = viewportRingCenter(m);
        if (ringFitsAt(cx, cy, m)) {
          centerBall(cx, cy, true);
          applyRing(cx, cy, m);
          placeDetail();
        }
      }).observe(stageEl);
    }
    return () => {
      if (open) loadProfile();
    };
    // 上次拖到哪就还放哪（缩在边上也照原样还原）
    const savedPos = readPos();
    if (savedPos) {
      placeBallAt({ x: savedPos.x, y: savedPos.y });
      if (savedPos.tuck === 'left' || savedPos.tuck === 'right') {
        ball.classList.add('is-tucked');
        ball.classList.add(savedPos.tuck === 'left' ? 'tuck-left' : 'tuck-right');
      }
    } else {
      placeBall();
    }
  };
})();
