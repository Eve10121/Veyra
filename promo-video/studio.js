(function () {
  "use strict";

  const { DEFAULT_SCENES, renderFrame } = window.VeyraPromo;

  const canvas = document.getElementById("promoCanvas");
  const ctx = canvas.getContext("2d");

  const sceneListEl = document.getElementById("sceneList");
  const totalDurationBadge = document.getElementById("totalDurationBadge");
  const inputTotalDuration = document.getElementById("inputTotalDuration");
  const btnApplyTotalDuration = document.getElementById("btnApplyTotalDuration");
  const durationPresets = document.querySelectorAll(".duration-preset");
  const btnPlayPause = document.getElementById("btnPlayPause");
  const btnRestart = document.getElementById("btnRestart");
  const timeReadout = document.getElementById("timeReadout");
  const scrubber = document.getElementById("timelineScrubber");
  const timelineTicks = document.getElementById("timelineTicks");

  const activeSceneTag = document.getElementById("activeSceneTag");
  const inputBadge = document.getElementById("inputBadge");
  const inputTitle = document.getElementById("inputTitle");
  const inputSubtitle = document.getElementById("inputSubtitle");
  const inputDuration = document.getElementById("inputDuration");

  const mediaSlotPanel = document.getElementById("mediaSlotPanel");
  const slotNameBadge = document.getElementById("slotNameBadge");
  const slotHint = document.getElementById("slotHint");
  const mediaDropZone = document.getElementById("mediaDropZone");
  const mediaFileInput = document.getElementById("mediaFileInput");
  const btnMatchVideoDur = document.getElementById("btnMatchVideoDur");
  const btnResetSlot = document.getElementById("btnResetSlot");
  const slotStatus = document.getElementById("slotStatus");

  const audioFileInput = document.getElementById("audioFileInput");
  const audioFileLabel = document.getElementById("audioFileLabel");
  const audioStatus = document.getElementById("audioStatus");
  const audioVolume = document.getElementById("audioVolume");
  const btnClearAudio = document.getElementById("btnClearAudio");

  const toggleSafeZone = document.getElementById("toggleSafeZone");
  const btnSnapshot = document.getElementById("btnSnapshot");
  const btnExport = document.getElementById("btnExport");
  const exportOverlay = document.getElementById("exportOverlay");
  const exportTitle = document.getElementById("exportTitle");
  const exportDetail = document.getElementById("exportDetail");
  const exportProgressBar = document.getElementById("exportProgressBar");
  const btnCancelExport = document.getElementById("btnCancelExport");

  const btnExportConfig = document.getElementById("btnExportConfig");
  const configImportInput = document.getElementById("configImportInput");
  const btnResetAll = document.getElementById("btnResetAll");

  let scenes = cloneDefaultScenes();
  let selectedIdx = 0;
  let currentTime = 0;
  let isPlaying = false;
  let isExporting = false;
  let cancelExportFlag = false;
  let lastRafTs = 0;
  let lastActiveSceneId = null;

  const assets = {
    avatar: loadImage("../assets/icon-source.png"),
    slots: {}
  };

  const slotMeta = {};

  let audioEl = null;
  let audioObjectUrl = null;
  let audioCtx = null;
  let audioSourceNode = null;
  let audioGainNode = null;
  let audioDestNode = null;

  function cloneDefaultScenes() {
    return DEFAULT_SCENES.map(function (s) {
      return Object.assign({}, s);
    });
  }

  function loadImage(src) {
    const img = new Image();
    img.src = src;
    return img;
  }

  function initDefaultSlots() {
    DEFAULT_SCENES.forEach(function (scene) {
      if (!scene.slotKey) return;
      if (scene.defaultAsset) {
        assets.slots[scene.slotKey] = loadImage(scene.defaultAsset);
        slotMeta[scene.slotKey] = { type: "default", label: "内置演示图" };
      } else {
        assets.slots[scene.slotKey] = null;
        slotMeta[scene.slotKey] = { type: "default", label: "内置动效卡" };
      }
    });
  }

  function getTotalDuration() {
    return scenes.reduce(function (acc, s) {
      return acc + Number(s.duration || 5);
    }, 0);
  }

  function getSceneStart(idx) {
    let acc = 0;
    for (let i = 0; i < idx; i++) {
      acc += Number(scenes[i].duration || 5);
    }
    return acc;
  }

  function formatTime(sec) {
    const s = Math.max(0, sec);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return String(m).padStart(2, "0") + ":" + rem.toFixed(1).padStart(4, "0");
  }

  function rebuildSceneList() {
    sceneListEl.innerHTML = "";
    timelineTicks.innerHTML = "";
    const total = getTotalDuration();
    totalDurationBadge.textContent = total.toFixed(1) + "s";
    inputTotalDuration.value = String(Math.round(total));
    scrubber.max = String(total);

    scenes.forEach(function (scene, idx) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "scene-item" + (idx === selectedIdx ? " active" : "");
      btn.innerHTML =
        '<div class="scene-item-top"><span>' +
        (idx + 1) +
        ". " +
        escapeHtml(scene.name) +
        "</span><span>" +
        Number(scene.duration).toFixed(1) +
        "s</span></div>" +
        '<div class="scene-item-sub">' +
        escapeHtml(scene.title) +
        "</div>";
      btn.addEventListener("click", function () {
        selectScene(idx, true);
      });
      sceneListEl.appendChild(btn);

      const tick = document.createElement("div");
      tick.className = "timeline-tick" + (idx === selectedIdx ? " active" : "");
      tick.style.flex = String(scene.duration);
      tick.title = scene.name;
      tick.addEventListener("click", function () {
        selectScene(idx, true);
      });
      timelineTicks.appendChild(tick);
    });
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function syncEditorFields() {
    const scene = scenes[selectedIdx];
    activeSceneTag.textContent = "镜头 " + (selectedIdx + 1);
    inputBadge.value = scene.badge || "";
    inputTitle.value = scene.title || "";
    inputSubtitle.value = scene.subtitle || "";
    inputDuration.value = String(scene.duration);

    if (scene.slotKey) {
      mediaSlotPanel.style.opacity = "1";
      mediaDropZone.style.pointerEvents = "auto";
      btnResetSlot.disabled = false;
      const meta = slotMeta[scene.slotKey] || { label: "默认素材" };
      const media = assets.slots[scene.slotKey];
      const hasVideoDur = media && media.tagName === "VIDEO" && media.duration && isFinite(media.duration);
      btnMatchVideoDur.disabled = !hasVideoDur;
      btnMatchVideoDur.textContent = hasVideoDur
        ? "按视频时长对齐（" + media.duration.toFixed(1) + "s）"
        : "按视频时长对齐";
      slotNameBadge.textContent = scene.slotKey;
      slotHint.textContent = scene.slotHint || "";
      slotStatus.textContent = meta.label;
    } else {
      mediaSlotPanel.style.opacity = "0.55";
      mediaDropZone.style.pointerEvents = "none";
      btnMatchVideoDur.disabled = true;
      btnMatchVideoDur.textContent = "按视频时长对齐";
      btnResetSlot.disabled = true;
      slotNameBadge.textContent = "纯动效镜头";
      slotHint.textContent = scene.slotHint || "";
      slotStatus.textContent = "无需上传录屏";
    }
  }

  function selectScene(idx, jumpTimeline) {
    selectedIdx = idx;
    if (jumpTimeline) {
      currentTime = getSceneStart(idx) + 0.01;
      syncMediaToTime(currentTime, isPlaying);
    }
    rebuildSceneList();
    syncEditorFields();
    drawNow();
  }

  function pauseAllSlotVideos() {
    Object.keys(assets.slots).forEach(function (key) {
      const m = assets.slots[key];
      if (m && m.tagName === "VIDEO") {
        try {
          m.pause();
        } catch (_) {}
      }
    });
  }

  function syncMediaToTime(globalT, shouldPlay) {
    let acc = 0;
    let activeScene = scenes[scenes.length - 1];
    let localT = 0;
    for (let i = 0; i < scenes.length; i++) {
      const dur = Number(scenes[i].duration);
      if (globalT < acc + dur || i === scenes.length - 1) {
        activeScene = scenes[i];
        localT = Math.max(0, globalT - acc);
        break;
      }
      acc += dur;
    }

    Object.keys(assets.slots).forEach(function (key) {
      const m = assets.slots[key];
      if (!m || m.tagName !== "VIDEO") return;
      if (activeScene.slotKey === key) {
        const vidDur = m.duration && isFinite(m.duration) ? m.duration : 0;
        const target = vidDur > 0 ? localT % vidDur : localT;
        if (Math.abs((m.currentTime || 0) - target) > 0.25) {
          try {
            m.currentTime = target;
          } catch (_) {}
        }
        if (shouldPlay && m.paused) {
          m.play().catch(function () {});
        } else if (!shouldPlay && !m.paused) {
          m.pause();
        }
      } else if (!m.paused) {
        m.pause();
      }
    });

    if (audioEl) {
      if (Math.abs((audioEl.currentTime || 0) - globalT) > 0.25) {
        try {
          audioEl.currentTime = Math.min(globalT, audioEl.duration || globalT);
        } catch (_) {}
      }
      if (shouldPlay && audioEl.paused) {
        ensureAudioGraph();
        if (audioCtx && audioCtx.state === "suspended") {
          audioCtx.resume().catch(function () {});
        }
        audioEl.play().catch(function () {});
      } else if (!shouldPlay && !audioEl.paused) {
        audioEl.pause();
      }
    }
  }

  function drawNow() {
    const total = getTotalDuration();
    const res = renderFrame(ctx, scenes, currentTime, assets, {
      showSafeZone: toggleSafeZone.checked,
      isExporting: isExporting
    });
    timeReadout.textContent = formatTime(currentTime) + " / " + formatTime(total);
    scrubber.value = String(Math.min(currentTime, total));

    if (!isExporting && res.activeIdx !== selectedIdx) {
      selectedIdx = res.activeIdx;
      rebuildSceneList();
      syncEditorFields();
    }

    const activeScene = scenes[res.activeIdx];
    if (activeScene && activeScene.id !== lastActiveSceneId) {
      lastActiveSceneId = activeScene.id;
      syncMediaToTime(currentTime, isPlaying || isExporting);
    }
  }

  function tick(ts) {
    if (!lastRafTs) lastRafTs = ts;
    const dt = Math.min(0.1, (ts - lastRafTs) / 1000);
    lastRafTs = ts;

    if (isPlaying && !isExporting) {
      const total = getTotalDuration();
      currentTime += dt;
      if (currentTime >= total) {
        currentTime = 0;
        syncMediaToTime(0, true);
      }
      drawNow();
    } else if (!isExporting) {
      drawNow();
    }

    requestAnimationFrame(tick);
  }

  function togglePlay() {
    isPlaying = !isPlaying;
    btnPlayPause.textContent = isPlaying ? "暂停" : "播放";
    lastRafTs = 0;
    syncMediaToTime(currentTime, isPlaying);
  }

  function handleSlotFile(file) {
    const scene = scenes[selectedIdx];
    if (!scene || !scene.slotKey || !file) return;
    const key = scene.slotKey;

    const old = assets.slots[key];
    if (old && old.dataset && old.dataset.blobUrl) {
      URL.revokeObjectURL(old.dataset.blobUrl);
    }

    const url = URL.createObjectURL(file);
    if (file.type.startsWith("video/")) {
      const video = document.createElement("video");
      video.src = url;
      video.muted = true;
      video.loop = true;
      video.playsInline = true;
      video.preload = "auto";
      video.dataset.blobUrl = url;
      video.addEventListener("loadeddata", function () {
        syncMediaToTime(currentTime, isPlaying);
        syncEditorFields();
        drawNow();
      });
      assets.slots[key] = video;
      slotMeta[key] = { type: "video", label: "视频：" + file.name };
    } else {
      const img = new Image();
      img.src = url;
      img.dataset.blobUrl = url;
      img.onload = function () {
        drawNow();
      };
      assets.slots[key] = img;
      slotMeta[key] = { type: "image", label: "图片：" + file.name };
    }
    syncEditorFields();
  }

  function ensureAudioGraph() {
    if (!audioEl || audioSourceNode) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    audioCtx = new AudioCtx();
    audioSourceNode = audioCtx.createMediaElementSource(audioEl);
    audioGainNode = audioCtx.createGain();
    audioGainNode.gain.value = Number(audioVolume.value);
    audioDestNode = audioCtx.createMediaStreamDestination();
    audioSourceNode.connect(audioGainNode);
    audioGainNode.connect(audioCtx.destination);
    audioGainNode.connect(audioDestNode);
  }

  function loadAudioFile(file) {
    if (!file) return;
    clearAudio();
    audioObjectUrl = URL.createObjectURL(file);
    audioEl = new Audio(audioObjectUrl);
    audioEl.preload = "auto";
    audioEl.crossOrigin = "anonymous";
    audioFileLabel.textContent = file.name;
    audioStatus.textContent = "已加载";
    if (isPlaying) {
      syncMediaToTime(currentTime, true);
    }
  }

  function clearAudio() {
    if (audioEl) {
      audioEl.pause();
      audioEl = null;
    }
    if (audioObjectUrl) {
      URL.revokeObjectURL(audioObjectUrl);
      audioObjectUrl = null;
    }
    if (audioSourceNode) {
      try {
        audioSourceNode.disconnect();
      } catch (_) {}
      audioSourceNode = null;
    }
    audioFileLabel.textContent = "点击或拖入 BGM / 旁白音频（MP3 / WAV）";
    audioStatus.textContent = "未加载";
  }

  function pickRecorderMime() {
    const candidates = [
      { mime: "video/mp4;codecs=avc1.42E01E,mp4a.40.2", ext: "mp4" },
      { mime: "video/mp4", ext: "mp4" },
      { mime: "video/webm;codecs=vp9,opus", ext: "webm" },
      { mime: "video/webm;codecs=vp8,opus", ext: "webm" },
      { mime: "video/webm", ext: "webm" }
    ];
    for (let i = 0; i < candidates.length; i++) {
      if (window.MediaRecorder && MediaRecorder.isTypeSupported(candidates[i].mime)) {
        return candidates[i];
      }
    }
    return { mime: "", ext: "webm" };
  }

  async function startExport() {
    if (isExporting) return;
    if (!window.MediaRecorder || !canvas.captureStream) {
      alert("当前浏览器不支持画布视频导出，请使用最新版 Edge 或 Chrome。");
      return;
    }

    isPlaying = false;
    btnPlayPause.textContent = "播放";
    pauseAllSlotVideos();
    isExporting = true;
    cancelExportFlag = false;

    const total = getTotalDuration();
    const chosen = pickRecorderMime();
    const canvasStream = canvas.captureStream(60);
    const tracks = canvasStream.getVideoTracks().slice();

    if (audioEl) {
      ensureAudioGraph();
      if (audioCtx && audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      if (audioDestNode) {
        audioDestNode.stream.getAudioTracks().forEach(function (t) {
          tracks.push(t);
        });
      }
    }

    const combinedStream = new MediaStream(tracks);
    const recorderOpts = { videoBitsPerSecond: 12000000 };
    if (chosen.mime) recorderOpts.mimeType = chosen.mime;

    let recorder;
    try {
      recorder = new MediaRecorder(combinedStream, recorderOpts);
    } catch (err) {
      isExporting = false;
      alert("初始化编码器失败：" + err.message);
      return;
    }

    const chunks = [];
    recorder.ondataavailable = function (e) {
      if (e.data && e.data.size > 0) chunks.push(e.data);
    };

    const donePromise = new Promise(function (resolve) {
      recorder.onstop = resolve;
    });

    exportOverlay.classList.remove("hidden");
    exportTitle.textContent = "正在渲染 1920×1080 宣传片…";
    exportDetail.textContent = "格式：" + chosen.ext.toUpperCase() + " · 码率 12 Mbps · 请勿切换标签页";
    exportProgressBar.style.width = "0%";

    currentTime = 0;
    lastActiveSceneId = null;
    syncMediaToTime(0, true);
    drawNow();

    recorder.start(250);
    const startPerf = performance.now();

    function exportStep(now) {
      if (cancelExportFlag) {
        recorder.stop();
        return;
      }
      const elapsed = (now - startPerf) / 1000;
      currentTime = Math.min(elapsed, total);
      drawNow();
      const pct = Math.min(100, (currentTime / total) * 100);
      exportProgressBar.style.width = pct.toFixed(1) + "%";
      exportDetail.textContent =
        "进度 " + formatTime(currentTime) + " / " + formatTime(total) + "（" + pct.toFixed(0) + "%）";

      if (elapsed < total) {
        requestAnimationFrame(exportStep);
      } else {
        recorder.stop();
      }
    }

    requestAnimationFrame(exportStep);
    await donePromise;

    pauseAllSlotVideos();
    if (audioEl) audioEl.pause();
    isExporting = false;
    exportOverlay.classList.add("hidden");

    if (!cancelExportFlag && chunks.length > 0) {
      const blob = new Blob(chunks, { type: chosen.mime || "video/webm" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "Veyra-promo-1080p." + chosen.ext;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () {
        URL.revokeObjectURL(url);
      }, 3000);
    }
  }

  btnPlayPause.addEventListener("click", togglePlay);
  btnRestart.addEventListener("click", function () {
    currentTime = 0;
    lastActiveSceneId = null;
    syncMediaToTime(0, isPlaying);
    drawNow();
  });

  scrubber.addEventListener("input", function () {
    currentTime = Number(scrubber.value);
    syncMediaToTime(currentTime, isPlaying);
    drawNow();
  });

  inputBadge.addEventListener("input", function () {
    scenes[selectedIdx].badge = inputBadge.value;
    drawNow();
  });
  inputTitle.addEventListener("input", function () {
    scenes[selectedIdx].title = inputTitle.value;
    rebuildSceneList();
    drawNow();
  });
  inputSubtitle.addEventListener("input", function () {
    scenes[selectedIdx].subtitle = inputSubtitle.value;
    drawNow();
  });
  inputDuration.addEventListener("change", function () {
    const val = Math.max(3, Math.min(180, Number(inputDuration.value) || 6));
    scenes[selectedIdx].duration = val;
    inputDuration.value = String(val);
    rebuildSceneList();
    drawNow();
  });

  function scaleTotalDuration(targetTotal) {
    const clamped = Math.max(20, Math.min(600, Number(targetTotal) || 60));
    const currentTotal = getTotalDuration();
    if (currentTotal <= 0) return;
    const ratio = clamped / currentTotal;
    let sum = 0;
    for (let i = 0; i < scenes.length; i++) {
      if (i === scenes.length - 1) {
        scenes[i].duration = Math.max(3, Number((clamped - sum).toFixed(1)));
      } else {
        const nextDur = Math.max(3, Math.round(scenes[i].duration * ratio * 2) / 2);
        scenes[i].duration = nextDur;
        sum += nextDur;
      }
    }
    currentTime = Math.min(currentTime, getTotalDuration());
    rebuildSceneList();
    syncEditorFields();
    drawNow();
  }

  btnApplyTotalDuration.addEventListener("click", function () {
    scaleTotalDuration(inputTotalDuration.value);
  });

  durationPresets.forEach(function (btn) {
    btn.addEventListener("click", function () {
      scaleTotalDuration(Number(btn.dataset.total));
    });
  });

  btnMatchVideoDur.addEventListener("click", function () {
    const scene = scenes[selectedIdx];
    if (!scene || !scene.slotKey) return;
    const media = assets.slots[scene.slotKey];
    if (!media || media.tagName !== "VIDEO" || !isFinite(media.duration)) return;
    const val = Math.max(3, Math.min(180, Math.round(media.duration * 2) / 2));
    scene.duration = val;
    rebuildSceneList();
    syncEditorFields();
    drawNow();
  });

  mediaFileInput.addEventListener("change", function () {
    if (mediaFileInput.files && mediaFileInput.files[0]) {
      handleSlotFile(mediaFileInput.files[0]);
      mediaFileInput.value = "";
    }
  });

  mediaDropZone.addEventListener("dragover", function (e) {
    e.preventDefault();
    mediaDropZone.classList.add("dragover");
  });
  mediaDropZone.addEventListener("dragleave", function () {
    mediaDropZone.classList.remove("dragover");
  });
  mediaDropZone.addEventListener("drop", function (e) {
    e.preventDefault();
    mediaDropZone.classList.remove("dragover");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleSlotFile(e.dataTransfer.files[0]);
    }
  });

  btnResetSlot.addEventListener("click", function () {
    const scene = scenes[selectedIdx];
    const def = DEFAULT_SCENES[selectedIdx];
    if (!scene || !scene.slotKey) return;
    if (def && def.defaultAsset) {
      assets.slots[scene.slotKey] = loadImage(def.defaultAsset);
      slotMeta[scene.slotKey] = { type: "default", label: "内置演示图" };
    } else {
      assets.slots[scene.slotKey] = null;
      slotMeta[scene.slotKey] = { type: "default", label: "内置动效卡" };
    }
    syncEditorFields();
    drawNow();
  });

  audioFileInput.addEventListener("change", function () {
    if (audioFileInput.files && audioFileInput.files[0]) {
      loadAudioFile(audioFileInput.files[0]);
      audioFileInput.value = "";
    }
  });
  audioVolume.addEventListener("input", function () {
    if (audioGainNode) {
      audioGainNode.gain.value = Number(audioVolume.value);
    } else if (audioEl) {
      audioEl.volume = Number(audioVolume.value);
    }
  });
  btnClearAudio.addEventListener("click", clearAudio);

  btnSnapshot.addEventListener("click", function () {
    const prevSafe = toggleSafeZone.checked;
    toggleSafeZone.checked = false;
    drawNow();
    const url = canvas.toDataURL("image/png");
    toggleSafeZone.checked = prevSafe;
    drawNow();
    const a = document.createElement("a");
    a.href = url;
    a.download = "Veyra-bilibili-cover.png";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });

  btnExport.addEventListener("click", startExport);
  btnCancelExport.addEventListener("click", function () {
    cancelExportFlag = true;
  });

  btnExportConfig.addEventListener("click", function () {
    const blob = new Blob([JSON.stringify(scenes, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "veyra-promo-script.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 2000);
  });

  configImportInput.addEventListener("change", function () {
    const file = configImportInput.files && configImportInput.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = function () {
      try {
        const parsed = JSON.parse(String(reader.result));
        if (Array.isArray(parsed) && parsed.length > 0) {
          scenes = parsed;
          selectedIdx = 0;
          currentTime = 0;
          rebuildSceneList();
          syncEditorFields();
          drawNow();
        }
      } catch (err) {
        alert("JSON 格式无效：" + err.message);
      }
    };
    reader.readAsText(file, "utf-8");
    configImportInput.value = "";
  });

  btnResetAll.addEventListener("click", function () {
    scenes = cloneDefaultScenes();
    selectedIdx = 0;
    currentTime = 0;
    rebuildSceneList();
    syncEditorFields();
    drawNow();
  });

  window.addEventListener("keydown", function (e) {
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")) return;
    if (e.code === "Space") {
      e.preventDefault();
      togglePlay();
    }
  });

  initDefaultSlots();
  rebuildSceneList();
  syncEditorFields();
  drawNow();
  requestAnimationFrame(tick);
})();
