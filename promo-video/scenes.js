(function (global) {
  "use strict";

  const W = 1920;
  const H = 1080;

  const DEFAULT_SCENES = [
    {
      id: "hook",
      name: "开场亮相",
      badge: "开源 · MIT · 本地运行",
      title: "跑在你电脑里的 AI 伙伴",
      subtitle: "有人格、有记忆，不只聊天，更会真正替你干活",
      duration: 7.0,
      slotKey: null,
      slotHint: "本镜头为纯动效品牌开场，自动使用 Veyra 头像与动效标签。"
    },
    {
      id: "action",
      name: "任务执行与日常",
      badge: "真·能干活",
      title: "一句话，自动跑完游戏日常",
      subtitle: "支持明日方舟 MAA 与星铁三月七小助手，执行过程实时可见",
      duration: 12.0,
      slotKey: "clip_action",
      defaultAsset: "../screenshots/chat.png",
      slotHint: "建议录屏：在对话中发出指令，展示右侧任务过程卡片跳动并回报结果（约 10–12 秒）。"
    },
    {
      id: "memory",
      name: "五层本地记忆",
      badge: "五层本地记忆架构",
      title: "越用越懂你，数据留在本地",
      subtitle: "SQLite FTS5 原文检索 + 长期档案 + 可编辑 Markdown 笔记",
      duration: 12.0,
      slotKey: "clip_memory",
      defaultAsset: null,
      slotHint: "可选录屏：打开「记忆」面板，展示常驻摘要、长期档案与 Markdown 笔记（未上传时自动显示动效演示卡）。"
    },
    {
      id: "office",
      name: "文档与 MCP 生态",
      badge: "办公与扩展生态",
      title: "写文档、控桌面、接万物",
      subtitle: "读写 Word / Excel / PDF，内置 Windows-MCP 与外部 MCP 扩展",
      duration: 11.0,
      slotKey: "clip_office",
      defaultAsset: "../screenshots/start.png",
      slotHint: "建议录屏：拖入文档生成 Word，或展示扩展页 MCP 服务与模型一键切换（约 10 秒）。"
    },
    {
      id: "multi",
      name: "多端与语音陪伴",
      badge: "多端互联 · 语音陪伴",
      title: "在桌面、在手机、在屏幕角落",
      subtitle: "桌宠小窗、本地 TTS/ASR 语音、Android APK 局域网与 Tailscale 直连",
      duration: 10.0,
      slotKey: "clip_mobile",
      defaultAsset: "../_preview/promo-mobile.png",
      slotHint: "建议录屏：手机端 APK 发消息或展示桌宠小窗互动与语音朗读（约 8–10 秒）。"
    },
    {
      id: "outro",
      name: "结尾收口",
      badge: "开源免费 · 本地优先",
      title: "把 AI 伙伴留在自己的硬盘里",
      subtitle: "Windows 一键启动 · Linux / macOS · Docker · Android APK",
      duration: 8.0,
      slotKey: null,
      slotHint: "本镜头为结尾收口卡片，展示 GitHub 地址与 B 站一键三连引导。"
    }
  ];

  function clamp01(x) {
    return x < 0 ? 0 : x > 1 ? 1 : x;
  }

  function easeOutCubic(t) {
    t = clamp01(t);
    return 1 - Math.pow(1 - t, 3);
  }

  function easeOutExpo(t) {
    t = clamp01(t);
    return t === 1 ? 1 : 1 - Math.pow(2, -10 * t);
  }

  function easeOutBack(t) {
    t = clamp01(t);
    const c1 = 1.70158;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  }

  function progress(localT, start, dur) {
    return clamp01((localT - start) / dur);
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function drawWrappedText(ctx, text, x, y, maxWidth, lineHeight, maxLines) {
    if (!text) return y;
    const chars = Array.from(text);
    const lines = [];
    let current = "";
    for (let i = 0; i < chars.length; i++) {
      const ch = chars[i];
      if (ch === "\n") {
        lines.push(current);
        current = "";
        continue;
      }
      const test = current + ch;
      if (ctx.measureText(test).width > maxWidth && current.length > 0) {
        lines.push(current);
        current = ch;
      } else {
        current = test;
      }
    }
    if (current) lines.push(current);

    const limit = maxLines ? Math.min(lines.length, maxLines) : lines.length;
    for (let i = 0; i < limit; i++) {
      ctx.fillText(lines[i], x, y + i * lineHeight);
    }
    return y + limit * lineHeight;
  }

  function drawLightBackdrop(ctx, t) {
    const grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, "#F7FAFF");
    grad.addColorStop(0.55, "#F2F6FC");
    grad.addColorStop(1, "#EBF2FA");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    const ox1 = 360 + Math.sin(t * 0.6) * 90;
    const oy1 = 220 + Math.cos(t * 0.5) * 60;
    const g1 = ctx.createRadialGradient(ox1, oy1, 20, ox1, oy1, 560);
    g1.addColorStop(0, "rgba(43, 154, 243, 0.16)");
    g1.addColorStop(1, "rgba(43, 154, 243, 0)");
    ctx.fillStyle = g1;
    ctx.fillRect(0, 0, W, H);

    const ox2 = 1560 + Math.cos(t * 0.45) * 80;
    const oy2 = 820 + Math.sin(t * 0.55) * 70;
    const g2 = ctx.createRadialGradient(ox2, oy2, 20, ox2, oy2, 620);
    g2.addColorStop(0, "rgba(124, 140, 255, 0.15)");
    g2.addColorStop(1, "rgba(124, 140, 255, 0)");
    ctx.fillStyle = g2;
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = "rgba(15, 23, 42, 0.035)";
    for (let x = 60; x < W; x += 64) {
      for (let y = 60; y < H; y += 64) {
        ctx.fillRect(x, y, 2, 2);
      }
    }
  }

  function drawDarkBackdrop(ctx, t) {
    const grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, "#070B14");
    grad.addColorStop(0.5, "#0B1120");
    grad.addColorStop(1, "#0E1629");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    const ox1 = 420 + Math.sin(t * 0.7) * 70;
    const oy1 = 300 + Math.cos(t * 0.5) * 60;
    const g1 = ctx.createRadialGradient(ox1, oy1, 20, ox1, oy1, 640);
    g1.addColorStop(0, "rgba(56, 189, 248, 0.22)");
    g1.addColorStop(1, "rgba(56, 189, 248, 0)");
    ctx.fillStyle = g1;
    ctx.fillRect(0, 0, W, H);

    const ox2 = 1500 + Math.cos(t * 0.55) * 80;
    const oy2 = 760 + Math.sin(t * 0.45) * 60;
    const g2 = ctx.createRadialGradient(ox2, oy2, 20, ox2, oy2, 620);
    g2.addColorStop(0, "rgba(129, 140, 248, 0.20)");
    g2.addColorStop(1, "rgba(129, 140, 248, 0)");
    ctx.fillStyle = g2;
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = "rgba(148, 163, 184, 0.08)";
    for (let x = 60; x < W; x += 56) {
      for (let y = 60; y < H; y += 56) {
        ctx.fillRect(x, y, 2, 2);
      }
    }
  }

  function drawPill(ctx, x, y, text, opts) {
    const dark = opts && opts.dark;
    const fontSize = (opts && opts.fontSize) || 24;
    const padX = (opts && opts.padX) || 22;
    const h = (opts && opts.height) || 48;
    ctx.save();
    ctx.font = "600 " + fontSize + 'px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    const tw = ctx.measureText(text).width;
    const w = tw + padX * 2;
    roundRectPath(ctx, x, y, w, h, h / 2);
    ctx.fillStyle = dark ? "rgba(56, 189, 248, 0.14)" : "rgba(43, 154, 243, 0.12)";
    ctx.fill();
    ctx.strokeStyle = dark ? "rgba(56, 189, 248, 0.38)" : "rgba(43, 154, 243, 0.28)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.fillStyle = dark ? "#7DD3FC" : "#1578CC";
    ctx.textBaseline = "middle";
    ctx.fillText(text, x + padX, y + h / 2 + 1);
    ctx.restore();
    return w;
  }

  function isMediaReady(media) {
    if (!media) return false;
    if (media.tagName === "VIDEO") {
      return media.readyState >= 2 && media.videoWidth > 0;
    }
    return media.complete && media.naturalWidth > 0;
  }

  function drawMediaInFrame(ctx, media, x, y, w, h, opts) {
    const r = (opts && opts.radius) || 24;
    const dark = opts && opts.dark;
    const titleBar = opts && opts.titleBar;
    const zoom = (opts && opts.zoom) || 1.0;
    const mode = (opts && opts.mode) || "cover";

    ctx.save();
    ctx.shadowColor = dark ? "rgba(0, 0, 0, 0.55)" : "rgba(15, 23, 42, 0.16)";
    ctx.shadowBlur = 48;
    ctx.shadowOffsetY = 22;
    roundRectPath(ctx, x, y, w, h, r);
    ctx.fillStyle = dark ? "#111827" : "#FFFFFF";
    ctx.fill();
    ctx.restore();

    ctx.save();
    roundRectPath(ctx, x, y, w, h, r);
    ctx.clip();

    const barH = titleBar ? 42 : 0;
    if (titleBar) {
      ctx.fillStyle = dark ? "#182132" : "#F1F5F9";
      ctx.fillRect(x, y, w, barH);
      const dots = ["#FB7185", "#FBBF24", "#34D399"];
      for (let i = 0; i < 3; i++) {
        ctx.beginPath();
        ctx.arc(x + 24 + i * 20, y + barH / 2, 6, 0, Math.PI * 2);
        ctx.fillStyle = dots[i];
        ctx.fill();
      }
      ctx.font = '600 15px "Microsoft YaHei UI", "PingFang SC", sans-serif';
      ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(titleBar, x + w / 2, y + barH / 2 + 1);
      ctx.textAlign = "left";
    }

    const innerY = y + barH;
    const innerH = h - barH;

    if (isMediaReady(media)) {
      const mw = media.videoWidth || media.naturalWidth;
      const mh = media.videoHeight || media.naturalHeight;
      const scale =
        mode === "contain"
          ? Math.min(w / mw, innerH / mh) * zoom
          : Math.max(w / mw, innerH / mh) * zoom;
      const dw = mw * scale;
      const dh = mh * scale;
      const dx = x + (w - dw) / 2;
      const dy = innerY + (innerH - dh) / 2;
      ctx.fillStyle = dark ? "#0F172A" : "#EDF2F7";
      ctx.fillRect(x, innerY, w, innerH);
      ctx.drawImage(media, dx, dy, dw, dh);
    } else {
      ctx.fillStyle = dark ? "#162033" : "#E2E8F0";
      ctx.fillRect(x, innerY, w, innerH);
      ctx.fillStyle = dark ? "#64748B" : "#475569";
      ctx.font = '600 24px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("等待加载素材…", x + w / 2, innerY + innerH / 2);
      ctx.textAlign = "left";
    }
    ctx.restore();

    ctx.save();
    roundRectPath(ctx, x, y, w, h, r);
    ctx.strokeStyle = dark ? "rgba(148, 163, 184, 0.22)" : "rgba(15, 23, 42, 0.08)";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.restore();
  }

  function drawSceneHook(ctx, scene, localT, assets) {
    drawLightBackdrop(ctx, localT);

    const pIcon = easeOutBack(progress(localT, 0.15, 0.85));
    const pBadge = easeOutCubic(progress(localT, 0.55, 0.6));
    const pTitle = easeOutExpo(progress(localT, 0.85, 0.9));
    const pSub = easeOutCubic(progress(localT, 1.35, 0.8));
    const pPills = easeOutCubic(progress(localT, 1.9, 0.8));

    const cx = W / 2;

    ctx.save();
    ctx.translate(cx, 250);
    ctx.scale(pIcon, pIcon);
    ctx.shadowColor = "rgba(43, 154, 243, 0.28)";
    ctx.shadowBlur = 42;
    ctx.shadowOffsetY = 16;
    roundRectPath(ctx, -84, -84, 168, 168, 42);
    ctx.fillStyle = "#FFFFFF";
    ctx.fill();
    ctx.restore();

    if (isMediaReady(assets.avatar)) {
      ctx.save();
      ctx.translate(cx, 250);
      ctx.scale(pIcon, pIcon);
      roundRectPath(ctx, -78, -78, 156, 156, 36);
      ctx.clip();
      ctx.drawImage(assets.avatar, -78, -78, 156, 156);
      ctx.restore();
    }

    ctx.save();
    ctx.globalAlpha = pBadge;
    ctx.font = '600 24px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    const bw = ctx.measureText(scene.badge).width + 44;
    drawPill(ctx, cx - bw / 2, 378 + (1 - pBadge) * 18, scene.badge, {
      dark: false,
      fontSize: 24,
      height: 48
    });
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = pTitle;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#0F172A";
    ctx.font = '800 94px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.title, cx, 462 + (1 - pTitle) * 44);
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = pSub;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#475569";
    ctx.font = '500 36px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, cx, 594 + (1 - pSub) * 28);
    ctx.restore();

    const tags = ["独立人格与五层记忆", "自动跑游戏日常", "读写 Word 与 MCP", "桌宠 + 手机 APK"];
    ctx.save();
    ctx.globalAlpha = pPills;
    ctx.font = '600 22px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    const widths = tags.map(function (item) {
      return ctx.measureText(item).width + 48;
    });
    const gap = 20;
    const totalW = widths.reduce(function (a, b) { return a + b; }, 0) + gap * (tags.length - 1);
    let cursorX = cx - totalW / 2;
    const baseY = 720 + (1 - pPills) * 28;
    for (let i = 0; i < tags.length; i++) {
      const floatY = Math.sin(localT * 2.2 + i * 0.9) * 5;
      roundRectPath(ctx, cursorX, baseY + floatY, widths[i], 54, 16);
      ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = "rgba(15, 23, 42, 0.08)";
      ctx.shadowBlur = 20;
      ctx.shadowOffsetY = 8;
      ctx.fill();
      ctx.shadowColor = "transparent";
      ctx.strokeStyle = "rgba(15, 23, 42, 0.08)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.fillStyle = "#1E293B";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(tags[i], cursorX + widths[i] / 2, baseY + floatY + 28);
      cursorX += widths[i] + gap;
    }
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = clamp01((localT - 2.4) / 0.8);
    ctx.textAlign = "center";
    ctx.fillStyle = "#94A3B8";
    ctx.font = '600 20px "Microsoft YaHei UI", sans-serif';
    ctx.fillText("VEYRA · DESKTOP AI COMPANION", cx, 946);
    ctx.restore();
  }

  function drawSceneAction(ctx, scene, localT, assets) {
    drawLightBackdrop(ctx, localT);

    const pHead = easeOutExpo(progress(localT, 0.1, 0.7));
    const pFrame = easeOutExpo(progress(localT, 0.35, 0.85));
    const pTrace = easeOutCubic(progress(localT, 1.0, 0.8));

    ctx.save();
    ctx.globalAlpha = pHead;
    drawPill(ctx, 110, 74 + (1 - pHead) * 16, scene.badge, { dark: false, fontSize: 22, height: 44 });
    ctx.fillStyle = "#0F172A";
    ctx.font = '800 58px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText(scene.title, 110, 134 + (1 - pHead) * 20);
    ctx.fillStyle = "#475569";
    ctx.font = '500 26px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, 110, 210 + (1 - pHead) * 20);
    ctx.restore();

    const frameX = 110;
    const frameY = 278 + (1 - pFrame) * 36;
    const frameW = 1150;
    const frameH = 696;
    const zoom = 1.0 + clamp01(localT / scene.duration) * 0.04;
    ctx.save();
    ctx.globalAlpha = pFrame;
    drawMediaInFrame(ctx, assets.slots.clip_action, frameX, frameY, frameW, frameH, {
      radius: 22,
      dark: false,
      titleBar: "Veyra · 本地对话与任务调度",
      zoom: zoom,
      mode: "cover"
    });
    ctx.restore();

    const cardX = 1300;
    const cardY = 278 + (1 - pTrace) * 36;
    const cardW = 510;
    const cardH = 696;
    ctx.save();
    ctx.globalAlpha = pTrace;
    ctx.shadowColor = "rgba(15, 23, 42, 0.12)";
    ctx.shadowBlur = 40;
    ctx.shadowOffsetY = 16;
    roundRectPath(ctx, cardX, cardY, cardW, cardH, 22);
    ctx.fillStyle = "#FFFFFF";
    ctx.fill();
    ctx.shadowColor = "transparent";
    ctx.strokeStyle = "rgba(15, 23, 42, 0.08)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.fillStyle = "#0F172A";
    ctx.font = '700 26px "Microsoft YaHei UI", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText("实时任务过程", cardX + 32, cardY + 30);

    ctx.fillStyle = "#2B9AF3";
    ctx.font = '600 18px "Microsoft YaHei UI", sans-serif';
    ctx.fillText("每一步可展开核查 · 刷新可回看", cardX + 32, cardY + 68);

    const steps = [
      { label: "理解指令与游戏锁检查", detail: "game-auto.lock 空闲", at: 1.6, dur: "0.2s" },
      { label: "调度 MAA 执行日常任务", detail: "唤醒 · 公招 · 基建 · 奖励", at: 3.1, dur: "4.1m" },
      { label: "截取结算画面并核验", detail: "退出码 0 · 任务全部完成", at: 5.0, dur: "0.4s" },
      { label: "以角色口吻汇报结果", detail: "已自动归档至对话历史", at: 6.8, dur: "0.8s" }
    ];

    for (let i = 0; i < steps.length; i++) {
      const st = steps[i];
      const sp = easeOutCubic(progress(localT, st.at, 0.55));
      const sy = cardY + 126 + i * 124;
      ctx.save();
      ctx.globalAlpha = 0.28 + sp * 0.72;
      roundRectPath(ctx, cardX + 26, sy, cardW - 52, 102, 16);
      ctx.fillStyle = sp > 0.7 ? "#F0F9FF" : "#F8FAFC";
      ctx.fill();
      ctx.strokeStyle = sp > 0.7 ? "rgba(43, 154, 243, 0.35)" : "rgba(148, 163, 184, 0.2)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(cardX + 56, sy + 51, 14, 0, Math.PI * 2);
      ctx.fillStyle = sp > 0.7 ? "#10B981" : "#CBD5E1";
      ctx.fill();
      if (sp > 0.7) {
        ctx.strokeStyle = "#FFFFFF";
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(cardX + 50, sy + 51);
        ctx.lineTo(cardX + 55, sy + 56);
        ctx.lineTo(cardX + 63, sy + 46);
        ctx.stroke();
      }

      ctx.fillStyle = "#0F172A";
      ctx.font = '700 22px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(st.label, cardX + 86, sy + 24);
      ctx.fillStyle = "#64748B";
      ctx.font = '500 18px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(st.detail, cardX + 86, sy + 58);

      ctx.fillStyle = "#0284C7";
      ctx.textAlign = "right";
      ctx.font = '600 17px ui-monospace, Consolas, monospace';
      ctx.fillText(st.dur, cardX + cardW - 44, sy + 26);
      ctx.textAlign = "left";
      ctx.restore();
    }

    ctx.restore();

    ctx.save();
    ctx.fillStyle = "#64748B";
    ctx.font = '500 17px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = "right";
    ctx.fillText("免责声明：第三方游戏自动化扩展默认关闭，不修改客户端代码，请自行评估风险后启用", W - 110, 1028);
    ctx.restore();
  }

  function drawSceneMemory(ctx, scene, localT, assets) {
    drawDarkBackdrop(ctx, localT);

    const pHead = easeOutExpo(progress(localT, 0.1, 0.7));
    ctx.save();
    ctx.globalAlpha = pHead;
    drawPill(ctx, 110, 74 + (1 - pHead) * 16, scene.badge, { dark: true, fontSize: 22, height: 44 });
    ctx.fillStyle = "#F8FAFC";
    ctx.font = '800 58px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText(scene.title, 110, 134 + (1 - pHead) * 20);
    ctx.fillStyle = "#94A3B8";
    ctx.font = '500 26px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, 110, 210 + (1 - pHead) * 20);
    ctx.restore();

    const layers = [
      { tag: "L0", title: "常驻摘要", desc: "600 字内融合重写，专名防漂移，承接当前状态", color: "#38BDF8" },
      { tag: "L1", title: "批次摘要", desc: "每归档 20 条追加一句时间线摘要，只追加不改写", color: "#60A5FA" },
      { tag: "L2", title: "归档原文检索", desc: "本地 SQLite FTS5 + BM25 增量索引，按天时间衰减", color: "#818CF8" },
      { tag: "L3", title: "长期慢变量档案", desc: "关系、偏好、约定、进行中四槽全量注入，支持钉住与撤销", color: "#A78BFA" },
      { tag: "L4", title: "Markdown 记忆笔记", desc: "存在本地硬盘，随时用编辑器直接查看与修改", color: "#34D399" }
    ];

    const startX = 110;
    const startY = 286;
    const cardW = 870;
    const cardH = 122;
    const gap = 20;

    for (let i = 0; i < layers.length; i++) {
      const layer = layers[i];
      const lp = easeOutExpo(progress(localT, 0.35 + i * 0.24, 0.65));
      const y = startY + i * (cardH + gap);
      const x = startX - (1 - lp) * 60;

      ctx.save();
      ctx.globalAlpha = lp;
      roundRectPath(ctx, x, y, cardW, cardH, 20);
      ctx.fillStyle = "rgba(19, 28, 46, 0.92)";
      ctx.fill();
      ctx.strokeStyle = "rgba(148, 163, 184, 0.18)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      roundRectPath(ctx, x + 22, y + 26, 76, 70, 16);
      ctx.fillStyle = layer.color + "22";
      ctx.fill();
      ctx.strokeStyle = layer.color + "88";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.fillStyle = layer.color;
      ctx.font = '800 26px ui-monospace, Consolas, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(layer.tag, x + 60, y + 62);
      ctx.textAlign = "left";
      ctx.textBaseline = "top";

      ctx.fillStyle = "#F8FAFC";
      ctx.font = '700 26px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(layer.title, x + 120, y + 26);

      ctx.fillStyle = "#94A3B8";
      ctx.font = '500 20px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(layer.desc, x + 120, y + 68);

      const pulseX = x + 120 + ((localT * 260 + i * 140) % (cardW - 180));
      const pg = ctx.createRadialGradient(pulseX, y + cardH - 2, 2, pulseX, y + cardH - 2, 80);
      pg.addColorStop(0, layer.color);
      pg.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = pg;
      ctx.fillRect(x + 20, y + cardH - 4, cardW - 40, 4);

      ctx.restore();
    }

    const rightX = 1030;
    const rightY = 286;
    const rightW = 780;
    const rightH = 690;
    const pRight = easeOutExpo(progress(localT, 0.9, 0.85));

    ctx.save();
    ctx.globalAlpha = pRight;
    if (assets.slots.clip_memory && isMediaReady(assets.slots.clip_memory)) {
      drawMediaInFrame(ctx, assets.slots.clip_memory, rightX, rightY + (1 - pRight) * 30, rightW, rightH, {
        radius: 22,
        dark: true,
        titleBar: "Veyra · 记忆与档案面板",
        zoom: 1.0 + clamp01(localT / scene.duration) * 0.03,
        mode: "cover"
      });
    } else {
      const cy = rightY + (1 - pRight) * 30;
      roundRectPath(ctx, rightX, cy, rightW, rightH, 24);
      ctx.fillStyle = "#111A2E";
      ctx.fill();
      ctx.strokeStyle = "rgba(56, 189, 248, 0.25)";
      ctx.lineWidth = 2;
      ctx.stroke();

      ctx.fillStyle = "#182338";
      roundRectPath(ctx, rightX, cy, rightW, 56, 24);
      ctx.fill();
      ctx.fillRect(rightX, cy + 32, rightW, 24);
      ctx.fillStyle = "#7DD3FC";
      ctx.font = '600 18px ui-monospace, Consolas, monospace';
      ctx.textBaseline = "middle";
      ctx.fillText("data/memory/notes/preferences.md", rightX + 28, cy + 29);

      const lines = [
        { c: "#38BDF8", t: "# 长期档案 · 按人格独立隔离" },
        { c: "#94A3B8", t: "" },
        { c: "#34D399", t: "## 偏好与习惯 [已钉住]" },
        { c: "#E2E8F0", t: "- 晚 10 点后提醒清理方舟理智，不打扰写代码" },
        { c: "#E2E8F0", t: "- 周报按公司 Word 模板自动排版输出" },
        { c: "#94A3B8", t: "" },
        { c: "#A78BFA", t: "## 进行中 · 自动续命 / 超期归档" },
        { c: "#E2E8F0", t: "- 准备 B 站开源宣传视频，突出本地记忆亮点" },
        { c: "#E2E8F0", t: "- 通过 Tailscale 在外用 Android APK 连回本机" },
        { c: "#94A3B8", t: "" },
        { c: "#FBBF24", t: "## 本地零依赖检索" },
        { c: "#CBD5E1", t: "SQLite FTS5 + BM25 · 零云端上传 · 随时备份" }
      ];

      ctx.textBaseline = "top";
      ctx.font = '500 22px "Microsoft YaHei UI", Consolas, monospace';
      const visibleCount = Math.min(lines.length, Math.floor(progress(localT, 1.4, 5.5) * lines.length) + 1);
      for (let i = 0; i < visibleCount; i++) {
        ctx.fillStyle = lines[i].c;
        ctx.fillText(lines[i].t, rightX + 34, cy + 90 + i * 44);
      }

      if (Math.floor(localT * 2.5) % 2 === 0) {
        ctx.fillStyle = "#38BDF8";
        ctx.fillRect(rightX + 34, cy + 90 + visibleCount * 44, 14, 26);
      }
    }
    ctx.restore();
  }

  function drawSceneOffice(ctx, scene, localT, assets) {
    drawLightBackdrop(ctx, localT);

    const pHead = easeOutExpo(progress(localT, 0.1, 0.7));
    const pCards = easeOutCubic(progress(localT, 0.5, 0.8));
    const pFrame = easeOutExpo(progress(localT, 0.45, 0.85));

    ctx.save();
    ctx.globalAlpha = pHead;
    drawPill(ctx, 110, 74 + (1 - pHead) * 16, scene.badge, { dark: false, fontSize: 22, height: 44 });
    ctx.fillStyle = "#0F172A";
    ctx.font = '800 58px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText(scene.title, 110, 134 + (1 - pHead) * 20);
    ctx.fillStyle = "#475569";
    ctx.font = '500 26px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, 110, 210 + (1 - pHead) * 20);
    ctx.restore();

    const cards = [
      {
        title: "文档读写与套模板",
        desc: "解析 Word / Excel / PDF 正文，直接生成带排版的 .docx 文件",
        tag: "DOCGEN"
      },
      {
        title: "内置 Windows-MCP",
        desc: "开箱即用，支持桌面键鼠与窗口操控，高危操作可设二次确认",
        tag: "DESKTOP"
      },
      {
        title: "外部 MCP 服务生态",
        desc: "粘贴 mcpServers JSON，直连 Obsidian、Playwright、GitHub",
        tag: "MCP"
      }
    ];

    for (let i = 0; i < cards.length; i++) {
      const cp = easeOutExpo(progress(localT, 0.5 + i * 0.35, 0.7));
      const cx = 110 - (1 - cp) * 40;
      const cy = 286 + i * 228;
      ctx.save();
      ctx.globalAlpha = cp * pCards;
      ctx.shadowColor = "rgba(15, 23, 42, 0.08)";
      ctx.shadowBlur = 32;
      ctx.shadowOffsetY = 12;
      roundRectPath(ctx, cx, cy, 620, 198, 22);
      ctx.fillStyle = "#FFFFFF";
      ctx.fill();
      ctx.shadowColor = "transparent";
      ctx.strokeStyle = "rgba(15, 23, 42, 0.07)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      drawPill(ctx, cx + 28, cy + 24, cards[i].tag, { dark: false, fontSize: 16, height: 32, padX: 14 });
      ctx.fillStyle = "#0F172A";
      ctx.font = '700 28px "Microsoft YaHei UI", sans-serif';
      ctx.textBaseline = "top";
      ctx.fillText(cards[i].title, cx + 28, cy + 72);

      ctx.fillStyle = "#475569";
      ctx.font = '500 20px "Microsoft YaHei UI", sans-serif';
      drawWrappedText(ctx, cards[i].desc, cx + 28, cy + 116, 560, 30, 2);
      ctx.restore();
    }

    ctx.save();
    ctx.globalAlpha = pFrame;
    drawMediaInFrame(ctx, assets.slots.clip_office, 770, 286 + (1 - pFrame) * 32, 1040, 684, {
      radius: 22,
      dark: false,
      titleBar: "Veyra · 多模型接入与扩展能力",
      zoom: 1.0 + clamp01(localT / scene.duration) * 0.035,
      mode: "cover"
    });
    ctx.restore();
  }

  function drawSceneMulti(ctx, scene, localT, assets) {
    drawLightBackdrop(ctx, localT);

    const pHead = easeOutExpo(progress(localT, 0.1, 0.7));
    const pPhone = easeOutExpo(progress(localT, 0.4, 0.85));
    const pRight = easeOutCubic(progress(localT, 0.8, 0.8));

    ctx.save();
    ctx.globalAlpha = pHead;
    drawPill(ctx, 110, 74 + (1 - pHead) * 16, scene.badge, { dark: false, fontSize: 22, height: 44 });
    ctx.fillStyle = "#0F172A";
    ctx.font = '800 58px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText(scene.title, 110, 134 + (1 - pHead) * 20);
    ctx.fillStyle = "#475569";
    ctx.font = '500 26px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, 110, 210 + (1 - pHead) * 20);
    ctx.restore();

    const phoneX = 180;
    const phoneY = 278 + (1 - pPhone) * 44;
    const phoneW = 420;
    const phoneH = 720;

    ctx.save();
    ctx.globalAlpha = pPhone;
    ctx.shadowColor = "rgba(15, 23, 42, 0.22)";
    ctx.shadowBlur = 50;
    ctx.shadowOffsetY = 24;
    roundRectPath(ctx, phoneX - 14, phoneY - 14, phoneW + 28, phoneH + 28, 46);
    ctx.fillStyle = "#0F172A";
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = pPhone;
    drawMediaInFrame(ctx, assets.slots.clip_mobile, phoneX, phoneY, phoneW, phoneH, {
      radius: 34,
      dark: false,
      titleBar: null,
      zoom: 1.0 + clamp01(localT / scene.duration) * 0.03,
      mode: "cover"
    });
    ctx.restore();

    const panelX = 680;
    const panelW = 1120;

    ctx.save();
    ctx.globalAlpha = pRight;

    roundRectPath(ctx, panelX, 290, panelW, 310, 26);
    ctx.fillStyle = "#FFFFFF";
    ctx.shadowColor = "rgba(15, 23, 42, 0.09)";
    ctx.shadowBlur = 36;
    ctx.shadowOffsetY = 14;
    ctx.fill();
    ctx.shadowColor = "transparent";
    ctx.strokeStyle = "rgba(15, 23, 42, 0.07)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    if (isMediaReady(assets.avatar)) {
      ctx.save();
      roundRectPath(ctx, panelX + 38, 336, 110, 110, 28);
      ctx.clip();
      ctx.drawImage(assets.avatar, panelX + 38, 336, 110, 110);
      ctx.restore();
    }

    ctx.fillStyle = "#0F172A";
    ctx.font = '700 32px "Microsoft YaHei UI", sans-serif';
    ctx.textBaseline = "top";
    ctx.fillText("本地语音交互 · TTS 与 ASR", panelX + 180, 342);
    ctx.fillStyle = "#475569";
    ctx.font = '500 22px "Microsoft YaHei UI", sans-serif';
    ctx.fillText("支持本地 GPT-SoVITS、千问云端语音与 SenseVoice 离线语音识别", panelX + 180, 392);

    const waveX = panelX + 180;
    const waveY = 486;
    for (let i = 0; i < 42; i++) {
      const amp = 14 + Math.abs(Math.sin(localT * 5.2 + i * 0.42)) * 42 * (0.5 + 0.5 * Math.sin(i * 0.18 + localT));
      roundRectPath(ctx, waveX + i * 20, waveY - amp / 2, 10, amp, 5);
      ctx.fillStyle = i % 3 === 0 ? "#2B9AF3" : "#7C8CFF";
      ctx.fill();
    }

    const devices = [
      { title: "Windows 桌面与桌宠", desc: "WebView2 原生窗口 + Live2D 桌宠小窗，常驻屏幕角落" },
      { title: "Android APK 随身带", desc: "局域网与 Tailscale 直连本机，出门也能远程调度电脑" },
      { title: "Linux / macOS / Docker", desc: "一行命令部署到 NAS 或服务器，浏览器打开即用" }
    ];

    for (let i = 0; i < devices.length; i++) {
      const dx = panelX + i * 380;
      const dy = 640;
      roundRectPath(ctx, dx, dy, 356, 330, 24);
      ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = "rgba(15, 23, 42, 0.08)";
      ctx.shadowBlur = 28;
      ctx.shadowOffsetY = 12;
      ctx.fill();
      ctx.shadowColor = "transparent";
      ctx.strokeStyle = "rgba(15, 23, 42, 0.07)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      drawPill(ctx, dx + 26, dy + 28, "0" + (i + 1), { dark: false, fontSize: 18, height: 34, padX: 14 });
      ctx.fillStyle = "#0F172A";
      ctx.font = '700 26px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(devices[i].title, dx + 26, dy + 86);
      ctx.fillStyle = "#475569";
      ctx.font = '500 20px "Microsoft YaHei UI", sans-serif';
      drawWrappedText(ctx, devices[i].desc, dx + 26, dy + 136, 304, 34, 4);
    }

    ctx.restore();
  }

  function drawSceneOutro(ctx, scene, localT, assets) {
    drawDarkBackdrop(ctx, localT);

    const pIcon = easeOutBack(progress(localT, 0.15, 0.8));
    const pTitle = easeOutExpo(progress(localT, 0.55, 0.85));
    const pSub = easeOutCubic(progress(localT, 1.0, 0.75));
    const pRepo = easeOutExpo(progress(localT, 1.45, 0.8));

    const cx = W / 2;

    if (isMediaReady(assets.avatar)) {
      ctx.save();
      ctx.translate(cx, 250);
      ctx.scale(pIcon, pIcon);
      ctx.shadowColor = "rgba(56, 189, 248, 0.4)";
      ctx.shadowBlur = 50;
      roundRectPath(ctx, -82, -82, 164, 164, 40);
      ctx.clip();
      ctx.drawImage(assets.avatar, -82, -82, 164, 164);
      ctx.restore();
    }

    ctx.save();
    ctx.globalAlpha = pTitle;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#F8FAFC";
    ctx.font = '800 78px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.title, cx, 390 + (1 - pTitle) * 36);
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = pSub;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#94A3B8";
    ctx.font = '500 32px "Microsoft YaHei UI", "PingFang SC", sans-serif';
    ctx.fillText(scene.subtitle, cx, 504 + (1 - pSub) * 24);
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = pRepo;
    const rw = 740;
    const rh = 112;
    const rx = cx - rw / 2;
    const ry = 606 + (1 - pRepo) * 30;
    roundRectPath(ctx, rx, ry, rw, rh, 24);
    ctx.fillStyle = "rgba(30, 41, 59, 0.88)";
    ctx.fill();
    ctx.strokeStyle = "rgba(56, 189, 248, 0.45)";
    ctx.lineWidth = 2;
    ctx.stroke();

    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#7DD3FC";
    ctx.font = '700 32px ui-monospace, Consolas, monospace';
    ctx.fillText("github.com/Eve10121/Veyra", cx, ry + 42);
    ctx.fillStyle = "#CBD5E1";
    ctx.font = '500 20px "Microsoft YaHei UI", sans-serif';
    ctx.fillText("MIT 开源协议 · 下载链接见简介区与置顶评论", cx, ry + 82);
    ctx.restore();

    ctx.save();
    ctx.globalAlpha = clamp01((localT - 2.1) / 0.7);
    const ctaText = "欢迎一键三连 · 给 Veyra 点亮一颗 Star";
    ctx.font = '700 26px "Microsoft YaHei UI", sans-serif';
    const cw = ctx.measureText(ctaText).width + 64;
    roundRectPath(ctx, cx - cw / 2, 780, cw, 62, 31);
    const cg = ctx.createLinearGradient(cx - cw / 2, 780, cx + cw / 2, 780);
    cg.addColorStop(0, "#2B9AF3");
    cg.addColorStop(1, "#6366F1");
    ctx.fillStyle = cg;
    ctx.fill();
    ctx.fillStyle = "#FFFFFF";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(ctaText, cx, 812);
    ctx.restore();
  }

  function drawSafeZone(ctx) {
    ctx.save();
    ctx.strokeStyle = "rgba(244, 63, 94, 0.65)";
    ctx.lineWidth = 2;
    ctx.setLineDash([12, 8]);
    ctx.strokeRect(96, 54, W - 192, H - 148);
    ctx.setLineDash([]);
    ctx.fillStyle = "rgba(244, 63, 94, 0.85)";
    ctx.font = '600 18px "Microsoft YaHei UI", sans-serif';
    ctx.fillText("B站播放器安全区参考线（导出时自动隐藏）", 112, 82);
    ctx.restore();
  }

  function renderSceneById(ctx, scene, localT, assets) {
    switch (scene.id) {
      case "hook":
        drawSceneHook(ctx, scene, localT, assets);
        break;
      case "action":
        drawSceneAction(ctx, scene, localT, assets);
        break;
      case "memory":
        drawSceneMemory(ctx, scene, localT, assets);
        break;
      case "office":
        drawSceneOffice(ctx, scene, localT, assets);
        break;
      case "multi":
        drawSceneMulti(ctx, scene, localT, assets);
        break;
      case "outro":
        drawSceneOutro(ctx, scene, localT, assets);
        break;
      default:
        drawSceneHook(ctx, scene, localT, assets);
    }
  }

  function renderFrame(ctx, scenes, globalT, assets, options) {
    let acc = 0;
    let activeIdx = scenes.length - 1;
    let localT = 0;

    for (let i = 0; i < scenes.length; i++) {
      const dur = scenes[i].duration;
      if (globalT < acc + dur || i === scenes.length - 1) {
        activeIdx = i;
        localT = Math.max(0, globalT - acc);
        break;
      }
      acc += dur;
    }

    const current = scenes[activeIdx];
    ctx.clearRect(0, 0, W, H);
    renderSceneById(ctx, current, localT, assets);

    const fadeDur = 0.35;
    if (localT < fadeDur && activeIdx > 0) {
      const alpha = 1 - easeOutCubic(localT / fadeDur);
      ctx.save();
      ctx.fillStyle = "rgba(10, 15, 28, " + (alpha * 0.72).toFixed(3) + ")";
      ctx.fillRect(0, 0, W, H);
      ctx.restore();
    }

    if (localT > current.duration - fadeDur && activeIdx < scenes.length - 1) {
      const alpha = easeOutCubic((localT - (current.duration - fadeDur)) / fadeDur);
      ctx.save();
      ctx.fillStyle = "rgba(10, 15, 28, " + (alpha * 0.72).toFixed(3) + ")";
      ctx.fillRect(0, 0, W, H);
      ctx.restore();
    }

    if (options && options.showSafeZone && !options.isExporting) {
      drawSafeZone(ctx);
    }

    return { activeIdx: activeIdx, localT: localT };
  }

  global.VeyraPromo = {
    WIDTH: W,
    HEIGHT: H,
    DEFAULT_SCENES: DEFAULT_SCENES,
    renderFrame: renderFrame
  };
})(window);
