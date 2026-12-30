// 特性模块（由 app.js 经 window.VeyraFeatures 装配）：输入框自适应高度、图片/文档附件与发送/停止锁
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.composer = function (ctx) {
    const {
      input,
      sendBtn,
      attachBtn,
      fileInput,
      docInput,
      attachSheet,
      footer,
      getBusy,
      setBusyState,
      addRow,
      clearStreamRow,
      showTyping,
      refreshTurnActions,
      touchLike,
      setActiveTurnLog,
      getPanelEl,
      setPanel,
      toBottom,
    } = ctx;

    const MAX_ATTACH = 4;
    const DOC_SUFFIXES = [
      '.doc', '.docx', '.docm', '.xlsx', '.xlsm', '.pdf',
      '.txt', '.md', '.markdown', '.csv', '.log', '.json', '.yaml', '.yml',
    ];
    let pendingImages = [];
    let pendingDocs = [];   // [{name, data(dataURL)}]
    // 本页刚发出去的那句话：服务端会把同一条以 `user` 事件推回来（给别的窗口看），
    // 本页已经画过了，靠它认出来别画第二遍。
    let pendingLocalUser = '';

    function setBusy(on) {
      const next = Boolean(on);
      setBusyState(next);
      sendBtn.disabled = false;
      sendBtn.classList.toggle('is-stop', next);
      const label = next ? '停止' : '发送';
      const title = next ? '停止生成' : '发送';
      sendBtn.textContent = label;
      sendBtn.title = title;
      sendBtn.setAttribute('aria-label', title);
    }

    async function cancelTurn() {
      if (!getBusy()) return;
      sendBtn.disabled = true;
      try {
        await fetch('/api/cancel', { method: 'POST' });
      } catch (_) {
        setBusy(false);
        clearStreamRow();
        showTyping(false);
      }
    }

    function renderAttachments() {
      const box = document.getElementById('attachPreview');
      if (!box) return;
      box.innerHTML = '';
      box.hidden = pendingImages.length === 0 && pendingDocs.length === 0;
      pendingImages.forEach((src, index) => {
        const item = document.createElement('div');
        item.className = 'attach-item';
        const img = document.createElement('img');
        img.src = src;
        img.alt = '';
        const del = document.createElement('button');
        del.type = 'button';
        del.textContent = '×';
        del.title = '去掉这张';
        del.setAttribute('aria-label', '移除图片 ' + (index + 1));
        del.onclick = () => {
          pendingImages.splice(index, 1);
          showStatus();
          renderAttachments();
        };
        item.append(img, del);
        box.appendChild(item);
      });
      pendingDocs.forEach((doc, index) => {
        const item = document.createElement('div');
        item.className = 'attach-doc';
        const name = document.createElement('span');
        name.className = 'attach-doc-name';
        name.textContent = doc.name;
        name.title = doc.name;
        const del = document.createElement('button');
        del.type = 'button';
        del.textContent = '×';
        del.title = '去掉这个文件';
        del.setAttribute('aria-label', '移除 ' + doc.name);
        del.onclick = () => {
          pendingDocs.splice(index, 1);
          showStatus();
          renderAttachments();
        };
        item.append(name, del);
        box.appendChild(item);
      });
    }

    // 同步预留名额，避免连续两次拖入或粘贴时绕过总数限制。
    let reading = 0;
    const status = document.getElementById('attachStatus');
    function showStatus(error = '') {
      if (!status) return;
      status.textContent = error || (reading ? '正在读取 ' + reading + ' 个附件…' : '');
      status.classList.toggle('is-error', Boolean(error));
      status.hidden = !status.textContent;
    }
    function roomLeft() {
      return MAX_ATTACH - pendingImages.length - pendingDocs.length - reading;
    }
    const issues = new Set();
    function addFiles(files, kind = 'mixed') {
      if (!reading) issues.clear();
      for (const file of Array.from(files || [])) {
        const name = String(file.name || '附件');
        const image = file.type.startsWith('image/') && kind !== 'doc';
        if (!image && (kind === 'image' || !DOC_SUFFIXES.some(s => name.toLowerCase().endsWith(s)))) {
          issues.add(name.toLowerCase().endsWith('.xls') ? '请把 .xls 另存为 .xlsx' : '已跳过不支持的格式');
          continue;
        }
        const limit = image ? 5 : 20;
        if (!file.size || file.size > limit * 1024 * 1024) {
          issues.add(!file.size ? '已跳过空文件' : (image ? '单张图片' : '单个文档') + '不能超过 ' + limit + ' MB');
          continue;
        }
        if (roomLeft() <= 0) {
          issues.add('最多添加 4 个附件');
          break;
        }
        const reader = new FileReader();
        ++reading;
        const finish = () => {
          --reading;
          if (typeof reader.result !== 'string') issues.add('部分附件读取失败，请重试');
          else if (image) pendingImages.push(reader.result);
          else pendingDocs.push({ name, data: reader.result });
          renderAttachments();
          showStatus([...issues].join(' · '));
        };
        reader.onloadend = finish;
        try { reader.readAsDataURL(file); }
        catch (_) { finish(); }
      }
      showStatus([...issues].join(' · '));
    }
    const addImageFiles = files => addFiles(files, 'image');
    const addDocFiles = files => addFiles(files, 'doc');

    function autosize() {
      input.style.height = 'auto';
      input.style.height = Math.min(160, input.scrollHeight) + 'px';
    }

    async function send() {
      if (reading) {
        showStatus('附件还在读取，请稍后发送');
        return;
      }
      const text = input.value.trim();
      const shots = pendingImages.slice();
      const docs = pendingDocs.slice();
      if ((!text && !shots.length && !docs.length) || getBusy()) return;
      showStatus();
      input.value = '';
      autosize();
      // 手机端：发完就收软键盘，否则她的回复一到就被键盘挡住（2026-11-21 用户反馈）
      if (touchLike()) input.blur();
      if (docs.length) {
        // 带文档时不在本地画气泡：服务端会把「原话 + 📄 文件名（N 字）」推回来，
        // 那边才知道抽出来多少字，本地猜不准就得画两遍。
        pendingLocalUser = '';
      } else {
        addRow('user', text, { images: shots });
        pendingLocalUser = text;
      }
      pendingImages = [];
      pendingDocs = [];
      setActiveTurnLog([]);
      renderAttachments();
      setBusy(true);
      refreshTurnActions();
      showTyping(true, '');
      // 用户主动发送新消息：恢复贴底跟随，立刻滚到底部。
      if (typeof toBottom === 'function') toBottom(true);
      try {
        const resp = await fetch('/api/send', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, images: shots, docs: docs.map((doc) => ({ name: doc.name, data: doc.data })) }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.error) {
          pendingLocalUser = '';
          setBusy(false);
          showTyping(false);
          addRow('bot', data.error || `请求失败（${resp.status}）`, { error: true });
        }
      } catch (err) {
        pendingLocalUser = '';
        setBusy(false);
        showTyping(false);
        addRow('bot', '连不上本地服务：' + err, { error: true });
      }
    }

    // 附件面板（2026-11-28）：点回形针弹一层「照片 / 文档 / 取消」
    let attachmentOrigin;
    function closeSheet() {
      if (window.VeyraControls?.closeAttachments()) return true;
      if (!attachSheet || attachSheet.hidden) return false;
      attachSheet.classList.remove('open');
      attachSheet.hidden = true;
      (attachmentOrigin?.isConnected ? attachmentOrigin : attachBtn)?.focus();
      return true;
    }
    if (attachBtn && attachSheet) {
      const chooseFile = kind => {
        if (kind === 'image') fileInput?.click();
        if (kind === 'doc') docInput?.click();
      };
      attachBtn.addEventListener('click', () => {
        attachmentOrigin = document.activeElement?.closest('[data-welcome="attach"]') || attachBtn;
        if (window.VeyraControls) {
          window.VeyraControls.openAttachments(attachmentOrigin, chooseFile);
          return;
        }
        attachSheet.hidden = false;
        attachSheet.classList.add('open');
        attachSheet.querySelector('.sheet-item')?.focus();
      });
      attachSheet.addEventListener('click', (event) => {
        if (event.target === attachSheet) closeSheet();
      });
      const cancel = document.getElementById('attachCancel');
      if (cancel) cancel.addEventListener('click', closeSheet);
      document.addEventListener('keydown', (event) => {
        if (attachSheet.hidden) return;
        if (event.key === 'Escape') closeSheet();
        if (event.key !== 'Tab') return;
        const first = attachSheet.querySelector('.sheet-item');
        if (event.shiftKey ? document.activeElement === first : document.activeElement === cancel) {
          event.preventDefault();
          (event.shiftKey ? cancel : first)?.focus();
        }
      });
      attachSheet.querySelectorAll('.sheet-item').forEach((item) => {
        item.addEventListener('click', () => {
          const kind = item.dataset.pick;
          closeSheet();
          chooseFile(kind);
        });
      });
      if (fileInput) {
        fileInput.addEventListener('change', () => {
          addImageFiles(fileInput.files);
          fileInput.value = '';
        });
      }
      if (docInput) {
        docInput.addEventListener('change', () => {
          addDocFiles(docInput.files);
          docInput.value = '';
        });
      }
    }

    input.addEventListener('paste', (event) => {
      const files = Array.from((event.clipboardData && event.clipboardData.files) || []);
      if (files.length) {
        event.preventDefault();
        addFiles(files);
      }
    });
    if (footer) {
      const area = footer.closest('.app') || footer;
      const resetDrop = () => footer.classList.remove('drop-target');
      const accepts = event => !footer.hidden &&
        Array.from(event.dataTransfer?.types || []).includes('Files');
      ['dragenter', 'dragover'].forEach(name => area.addEventListener(name, event => {
        if (!accepts(event)) return;
        event.preventDefault();
        footer.classList.add('drop-target');
      }));
      area.addEventListener('dragleave', event => {
        if (!area.contains(event.relatedTarget)) resetDrop();
      });
      area.addEventListener('drop', event => {
        resetDrop();
        if (!accepts(event)) return;
        event.preventDefault();
        addFiles(event.dataTransfer.files);
      });
      window.addEventListener('blur', resetDrop);
      window.addEventListener('dragend', resetDrop);
    }

    input.addEventListener('input', autosize);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        send();
      }
    });
    sendBtn.addEventListener('click', () => {
      if (getBusy()) cancelTurn();
      else send();
    });

    function receiveShare(payload) {
      if (!payload || typeof payload !== 'object') return false;
      const text = typeof payload.text === 'string' ? payload.text.trim() : '';
      const rawImages = [];
      if (typeof payload.imageDataUrl === 'string' && payload.imageDataUrl.startsWith('data:image/')) {
        rawImages.push(payload.imageDataUrl);
      }
      if (Array.isArray(payload.images)) {
        payload.images.forEach((item) => {
          const url = typeof item === 'string' ? item : (item && (item.dataUrl || item.imageDataUrl));
          if (typeof url === 'string' && url.startsWith('data:image/')) {
            rawImages.push(url);
          }
        });
      }
      if (!text && !rawImages.length) return false;

      // 若当前在设置/游戏等其他面板，先切回对话页让输入框与附件预览可见
      const panelEl = typeof getPanelEl === 'function' ? getPanelEl() : null;
      if (panelEl && panelEl.hidden === false && typeof setPanel === 'function') {
        setPanel('chat');
      }

      if (rawImages.length) {
        const room = roomLeft();
        if (room > 0) {
          rawImages.slice(0, room).forEach((src) => pendingImages.push(src));
          renderAttachments();
        }
      }

      if (text) {
        const existing = input.value.trim();
        input.value = existing ? `${existing}\n${text}` : text;
        autosize();
      }

      try {
        input.focus();
        const end = input.value.length;
        input.setSelectionRange(end, end);
      } catch (_) { /* 某些 WebView 聚焦前尚未就绪，忽略 */ }
      return true;
    }

    function checkPendingShare() {
      const bridge = window.VeyraAndroidShare;
      if (!bridge || typeof bridge.consumePending !== 'function') return false;
      let raw = '';
      try {
        raw = bridge.consumePending() || '';
      } catch (_) {
        return false;
      }
      if (!raw) return false;
      try {
        return receiveShare(JSON.parse(raw));
      } catch (_) {
        return false;
      }
    }

    window.veyraReceiveShare = receiveShare;
    window.veyraCheckPendingShare = checkPendingShare;
    setTimeout(checkPendingShare, 150);

    return {
      setBusy,
      cancelTurn,
      closeSheet,
      renderAttachments,
      addImageFiles,
      addDocFiles,
      autosize,
      send,
      receiveShare,
      checkPendingShare,
      getPendingLocalUser: () => pendingLocalUser,
      setPendingLocalUser: (v) => { pendingLocalUser = v; },
    };
  };
})();
