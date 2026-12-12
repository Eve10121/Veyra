// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：头像裁剪与上传
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.avatarCrop = function (ctx) {
    const { getAvatarKey } = ctx;
  // —— 头像：选图 → 圆形预览里拖/缩放 → 导出 1024×1024 PNG → 上传 ——
  // 没用任何图片库：裁剪是这个 canvas 干的，后端只收 PNG（见 routes_chat.upload_avatar）
  async function uploadAvatar(dataUrl) {
    const payload = { data: dataUrl };
    const scopeEl = document.getElementById('hbAvatarScope');
    // 默认「当前对话」：只换这个会话的头像；选「所有对话」才动全局立绘
    if ((scopeEl ? scopeEl.value : 'session') === 'session' && getAvatarKey()) {
      payload.key = getAvatarKey();
    }
    const resp = await fetch('/api/avatar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.error) throw new Error(data.error || ('HTTP ' + resp.status));
    return data;
  }

  // 主人头像（2026-11-30）：只有一份，所有会话共用；reset 回 🐾
  async function uploadUserAvatar(dataUrl) {
    const resp = await fetch('/api/user-avatar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: dataUrl }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.error) throw new Error(data.error || ('HTTP ' + resp.status));
    return data;
  }

  function pickAvatar(onSaved, uploader) {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.onchange = () => {
      const file = input.files && input.files[0];
      if (file) openAvatarCropper(file, onSaved, uploader);
    };
    input.click();
  }

  function openAvatarCropper(file, onSaved, uploader) {
    const VIEW = 260;
    const OUT = 1024;
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => { URL.revokeObjectURL(url); build(); };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      const msg = '这张图打不开，换一张试试。';
      window.alert(window.VeyraI18n ? window.VeyraI18n.t(msg) : msg);
    };
    img.src = url;

    function build() {
      const old = document.getElementById('avatarCropper');
      if (old) old.remove();
      const mask = document.createElement('div');
      mask.id = 'avatarCropper';
      mask.style.cssText =
        'position:fixed;inset:0;background:rgba(0,0,0,.66);z-index:9999;display:flex;align-items:center;justify-content:center';
      const box = document.createElement('div');
      box.style.cssText =
        'background:#111721;color:#e8eef8;border:1px solid #1f2a3a;border-radius:14px;padding:16px 18px;' +
        'display:flex;flex-direction:column;gap:12px;box-shadow:0 18px 50px rgba(0,0,0,.55)';
      const title = document.createElement('div');
      title.textContent = '裁一下头像';
      title.style.cssText = 'font-weight:600;font-size:15px';
      const canvas = document.createElement('canvas');
      canvas.width = VIEW;
      canvas.height = VIEW;
      canvas.style.cssText =
        'width:' + VIEW + 'px;height:' + VIEW + 'px;border-radius:50%;cursor:grab;' +
        'background:#07090e;touch-action:none';
      const ctx = canvas.getContext('2d');
      const slider = document.createElement('input');
      slider.type = 'range';
      slider.min = '1';
      slider.max = '3';
      slider.step = '0.01';
      slider.value = '1';
      slider.style.width = VIEW + 'px';
      const tip = document.createElement('div');
      tip.textContent = '拖动调整位置，滑块缩放';
      tip.style.cssText = 'font-size:12px;color:#8794a8';
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;justify-content:flex-end';

      const baseScale = Math.max(VIEW / img.width, VIEW / img.height);
      let scale = baseScale;
      let ox = (VIEW - img.width * scale) / 2;
      let oy = (VIEW - img.height * scale) / 2;

      function draw() {
        ctx.clearRect(0, 0, VIEW, VIEW);
        ctx.drawImage(img, ox, oy, img.width * scale, img.height * scale);
      }
      function applyScale(next) {
        const cx = VIEW / 2;
        const cy = VIEW / 2;
        const k = next / scale;
        ox = cx + (ox - cx) * k;
        oy = cy + (oy - cy) * k;
        scale = next;
        draw();
        slider.value = String(next / baseScale);
      }
      draw();

      let dragging = false;
      let startX = 0;
      let startY = 0;
      canvas.addEventListener('pointerdown', (e) => {
        dragging = true;
        startX = e.clientX - ox;
        startY = e.clientY - oy;
        canvas.setPointerCapture(e.pointerId);
        canvas.style.cursor = 'grabbing';
      });
      canvas.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        ox = e.clientX - startX;
        oy = e.clientY - startY;
        draw();
      });
      canvas.addEventListener('pointerup', () => {
        dragging = false;
        canvas.style.cursor = 'grab';
      });
      canvas.addEventListener('wheel', (e) => {
        e.preventDefault();
        const next = Math.min(baseScale * 3, Math.max(baseScale, scale * (e.deltaY < 0 ? 1.08 : 0.92)));
        applyScale(next);
      }, { passive: false });
      slider.oninput = () => applyScale(baseScale * Number(slider.value));

      const cancel = document.createElement('button');
      cancel.textContent = '取消';
      cancel.onclick = () => mask.remove();
      const ok = document.createElement('button');
      ok.className = 'primary';
      ok.textContent = '用这张';
      ok.onclick = async () => {
        ok.disabled = true;
        ok.textContent = '保存中…';
        const out = document.createElement('canvas');
        out.width = OUT;
        out.height = OUT;
        const k = OUT / VIEW;
        out.getContext('2d').drawImage(
          img, ox * k, oy * k, img.width * scale * k, img.height * scale * k
        );
        try {
          await (uploader || uploadAvatar)(out.toDataURL('image/png'));
          mask.remove();
          if (onSaved) onSaved();
        } catch (err) {
          ok.disabled = false;
          ok.textContent = '用这张';
          tip.textContent = '没存上：' + String(err.message || err);
          tip.style.color = '#ff8a8a';
        }
      };
      row.append(cancel, ok);
      box.append(title, canvas, slider, tip, row);
      mask.append(box);
      mask.addEventListener('click', (e) => { if (e.target === mask) mask.remove(); });
      document.body.appendChild(mask);
    }
  }
    return { uploadAvatar, uploadUserAvatar, pickAvatar };
  };
})();
