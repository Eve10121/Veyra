// 面板模块（由 app.js 经 window.VeyraPanels 装配）
(() => {
  window.VeyraPanels = window.VeyraPanels || {};
  window.VeyraPanels.voice = function (ctx) {
    const { panelEl, state, applyUi, saveUi, escapeHtml } = ctx;

    // —— 语音输入：按住说话，本地 whisper 识别 ——
    async function renderVoice() {
      try {
        const ui = await (await fetch('/api/ui')).json();
        // 2026-11-28：面板打开时重新拉一次偏好，并且真正应用（原来只更新了 voicePrefs 变量，
        // 麦克风按钮还是旧状态 —— 面板显示"已启用"，输入框却没有麦克风）。
        applyUi(ui);
        state.voicePrefs = Object.assign({}, state.voicePrefs, ui.values || {});
      } catch (_) { /* 偏好读不到就用默认 */ }
      const on = !!state.voicePrefs.voice_enabled;
      const ready = !!window.MineAgentVoice;
      const VC_TABS = [
        ['input', '语音输入'],
        ['tts', '语音朗读'],
      ];
      let vcTab = 'input';
      try { vcTab = localStorage.getItem('veyra.voice.tab') || 'input'; } catch (_) { vcTab = 'input'; }
      if (!VC_TABS.some(([key]) => key === vcTab)) vcTab = 'input';
      const vcGroup = (key) => '<div class="hb-pane" data-vcgroup="' + key + '"' +
        (key === vcTab ? '' : ' hidden') + '>';

      panelEl.innerHTML =
        '<h2>语音与朗读</h2>' +
        '<div class="hb-tabs" role="tablist">' +
          VC_TABS.map(([key, label]) =>
            '<button type="button" class="hb-tab' + (key === vcTab ? ' active' : '') +
            '" data-vctab="' + key + '" role="tab">' + label + '</button>').join('') +
        '</div>' +
        vcGroup('input') +
          '<div class="form-card">' +
            '<div class="hb-section">' +
              '<h3 class="hb-section-title">识别引擎与状态</h3>' +
              '<div class="vc-status-row" id="asrStateRow" style="margin-bottom:12px">' +
                '<span class="vc-pill">检测识别引擎…</span>' +
              '</div>' +
              '<div class="form-grid">' +
                '<label class="span-2">识别后端<select id="asrBackend">' +
                  '<option value="auto">自动</option>' +
                  '<option value="cloud">云端转写</option>' +
                  '<option value="sensevoice">本地 SenseVoice 服务</option>' +
                  '<option value="local">浏览器离线 Whisper</option>' +
                '</select></label>' +
              '</div>' +
              '<div id="asrCloudBox" style="margin-top:12px">' +
                '<div class="form-grid">' +
                  '<label class="span-2">云端服务预设<select id="asrCloudPreset">' +
                    '<option value="">自定义</option>' +
                    '<option value="siliconflow">硅基流动 SiliconFlow（FunAudioLLM/SenseVoiceSmall）</option>' +
                    '<option value="groq">Groq（whisper-large-v3-turbo）</option>' +
                    '<option value="openai">OpenAI（whisper-1）</option>' +
                  '</select></label>' +
                  '<label class="span-2">云端 API 地址<input id="asrCloudBase" type="text" placeholder="https://api.siliconflow.cn/v1" /></label>' +
                  '<label>转写模型<input id="asrCloudModel" type="text" placeholder="FunAudioLLM/SenseVoiceSmall" /></label>' +
                  '<label>识别语言<select id="asrCloudLang">' +
                    '<option value="">自动检测</option>' +
                    '<option value="zh">中文</option>' +
                    '<option value="en">英语</option>' +
                    '<option value="ja">日语</option>' +
                    '<option value="ko">韩语</option>' +
                    '<option value="yue">粤语</option>' +
                  '</select></label>' +
                  '<label class="span-2">API Key<input id="asrCloudKey" type="password" autocomplete="off" placeholder="sk-…" /></label>' +
                '</div>' +
              '</div>' +
              '<div id="asrWhisperBox" style="margin-top:12px">' +
                '<div class="form-grid">' +
                  '<label>离线模型规格<select id="asrWhisperModel">' +
                    '<option value="tiny">whisper-tiny（约 40MB，最快）</option>' +
                    '<option value="base">whisper-base（约 75MB，均衡）</option>' +
                    '<option value="small">whisper-small（约 240MB，中文更准）</option>' +
                  '</select></label>' +
                  '<div style="display:flex;align-items:flex-end;align-self:end;gap:8px">' +
                    '<button type="button" id="asrDownloadBtn" style="min-height:40px">一键下载离线模型</button>' +
                  '</div>' +
                '</div>' +
                '<p class="muted" id="asrDownloadStatus" style="margin:6px 0 0"></p>' +
              '</div>' +
            '</div>' +
            '<div class="hb-section">' +
              '<h3 class="hb-section-title">基础开关</h3>' +
              '<div class="vc-switch-grid">' +
                '<label class="vc-switch-row">' +
                  '<span class="vc-switch-meta">' +
                    '<span class="vc-switch-title">启用麦克风按钮</span>' +
                    '<span class="vc-switch-desc">在输入框旁显示语音按钮</span>' +
                  '</span>' +
                  `<input type="checkbox" id="vcOn" ${on ? 'checked' : ''} />` +
                '</label>' +
                '<label class="vc-switch-row">' +
                  '<span class="vc-switch-meta">' +
                    '<span class="vc-switch-title">热键识别后直接发送</span>' +
                    '<span class="vc-switch-desc">松开热键识别完自动发出</span>' +
                  '</span>' +
                  `<input type="checkbox" id="vcAutoSend" ${state.voicePrefs.voice_auto_send !== false ? 'checked' : ''} />` +
                '</label>' +
              '</div>' +
            '</div>' +
            '<div class="hb-section">' +
              '<h3 class="hb-section-title">收音与热键</h3>' +
              '<div class="form-grid">' +
                '<label class="span-2">收音方式<select id="vcMode"><option value="hold">按住说话（松开识别）</option><option value="toggle">按一下开关</option></select></label>' +
                '<label>全局打字热键<select id="vcTypeHotkey">' +
                  '<option value="LeftCtrl*2">LeftCtrl*2（双击打开打字）</option>' +
                  '<option value="Alt+Space">Alt+Space</option>' +
                  '<option value="off">关闭</option>' +
                '</select><span class="vc-field-hint">任意窗口快速呼出打字框</span></label>' +
                '<label>全局说话热键<select id="vcTalkHotkey">' +
                  '<option value="LeftAlt*2">LeftAlt*2（双击后按住）</option>' +
                  '<option value="F8">F8（按住说）</option>' +
                  '<option value="Ctrl+Space">Ctrl+Space（按住说）</option>' +
                  '<option value="off">关闭</option>' +
                '</select><span class="vc-field-hint">任意窗口按住语音对话</span></label>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<div class="row hb-save">' +
            '<span class="status" id="vcStatus"></span>' +
            '<button type="button" class="primary" id="vcSave" data-feedback="save">保存语音设置</button>' +
          '</div>' +
        '</div>' +
        vcGroup('tts') +
          '<div class="form-card">' +
            '<div class="hb-section">' +
              '<h3 class="hb-section-title">基础朗读</h3>' +
              '<div class="vc-grid-3">' +
                '<label>后端<select id="ttsBackend">' +
                  '<option value="off">关闭</option>' +
                  '<option value="system">系统声音（离线）</option>' +
                  '<option value="gpt_sovits">GPT-SoVITS</option>' +
                  '<option value="cloud">云端 TTS</option>' +
                '</select></label>' +
                '<label>什么时候念<select id="ttsMode">' +
                  '<option value="click">点她的消息才念</option>' +
                  '<option value="auto">回复到了自动念</option>' +
                '</select></label>' +
                '<label>点消息时<select id="ttsClickScope">' +
                  '<option value="line">只念这一条</option>' +
                  '<option value="reply">念整段回复</option>' +
                '</select></label>' +
                '<label>最多念多少字<input type="number" id="ttsChars" min="20" max="400" step="10" /></label>' +
              '</div>' +
            '</div>' +
            '<div id="ttsLocalBox" class="hb-section">' +
              '<h3 class="hb-section-title">本地服务配置</h3>' +
              '<div class="form-grid">' +
                '<label class="span-2">合成服务<input id="ttsEndpoint" placeholder="http://127.0.0.1:9880" /></label>' +
                '<label class="span-2">参考音频<input id="ttsRef" placeholder="D:\\参考音频\\试听\\0_参考音频.wav" /></label>' +
                '<details class="span-2"><summary class="muted">本地服务</summary>' +
                  '<div class="form-grid">' +
                    '<label class="check-inline span-2">' +
                      '<input type="checkbox" id="ttsAuto" /> 打开应用时自动拉起' +
                    '</label>' +
                    '<label class="span-2">GPT-SoVITS 目录<input id="ttsHome" placeholder="D:\\gpt-sovits\\GPT-SoVITS-main" /></label>' +
                    '<label class="span-2">它的 python.exe<input id="ttsPython" placeholder="D:\\gpt-sovits\\venv\\Scripts\\python.exe" /></label>' +
                    '<label class="span-2">推理配置<input id="ttsYaml" list="ttsVariants" placeholder="tts_infer_v4.yaml" /></label>' +
                  '</div>' +
                  '<datalist id="ttsVariants"></datalist>' +
                  '<p class="muted" id="ttsYamlInfo"></p>' +
                  '<div class="form-actions">' +
                    '<button type="button" id="ttsStart">启动服务</button>' +
                    '<button type="button" id="ttsStop">关闭服务</button>' +
                    '<span class="status" id="ttsSrvStatus"></span>' +
                  '</div>' +
                '</details>' +
                '<div id="ttsRefTextBox" class="span-2">' +
                  '<label>参考音频里说的是<textarea id="ttsRefText" rows="2" placeholder="这段音频逐字对应的原文，日语/中文都行"></textarea></label>' +
                '</div>' +
              '</div>' +
            '</div>' +
            '<div id="ttsCloudBox" class="hb-section" hidden>' +
              '<h3 class="hb-section-title">云端接口配置</h3>' +
              '<div class="form-grid">' +
                '<label class="span-2">接口风格<select id="ttsCloudStyle">' +
                  '<option value="openai">OpenAI 兼容</option>' +
                  '<option value="qwen">千问AI平台（DashScope）</option>' +
                  '<option value="breezeblue">BreezeBlue</option>' +
                '</select></label>' +
                '<div id="ttsBreezeFields" class="form-grid span-2" hidden>' +
                  '<label>API Key<input type="password" id="ttsBreezeKey" placeholder="brz_…" autocomplete="off" /></label>' +
                  '<label>模型（可选）<input id="ttsBreezeModel" list="ttsBreezeModels" placeholder="留空由 BreezeBlue 选择" /></label>' +
                  '<datalist id="ttsBreezeModels">' +
                    '<option value="breeze-tts-2.6"></option>' +
                    '<option value="breeze-tts-2.6-master"></option>' +
                    '<option value="breeze-tts-2-multilingual"></option>' +
                  '</datalist>' +
                  '<label>音色库<select id="ttsBreezeSource">' +
                    '<option value="personal">我的音色</option>' +
                    '<option value="default">公共音色</option>' +
                  '</select></label>' +
                  '<div>' +
                    '<label for="ttsBreezeSearch">搜索音色（可选）</label>' +
                    '<div class="vc-inline-field">' +
                      '<input id="ttsBreezeSearch" type="text" placeholder="名称或描述" />' +
                      '<button type="button" id="ttsBreezeFetch">获取音色</button>' +
                    '</div>' +
                  '</div>' +
                  '<label class="span-2" id="ttsBreezePicker" hidden>选择音色<select id="ttsBreezeOptions"></select></label>' +
                  '<label class="span-2">音色 ID<input id="ttsBreezeVoice" placeholder="从音色库选择，或粘贴 voice_id" /></label>' +
                  '<label class="span-2">朗读指令（可选）<input id="ttsBreezeInstructions" placeholder="例如，语气温柔，语速稍慢" /></label>' +
                  '<div class="span-2 muted">在 <a href="https://breezeblue.ai/zh/app/developer" target="_blank" rel="noopener noreferrer">BreezeBlue 开发者控制台</a> 获取密钥。试听和朗读会将文本发送至 BreezeBlue，可能消耗积分。</div>' +
                '</div>' +
                '<div class="form-grid span-2" id="ttsOtherCloudFields">' +
                  '<label>接口地址<input id="ttsCloudBase" placeholder="https://anyaigc.ai/v1" /></label>' +
                  '<label>模型<input id="ttsCloudModel" placeholder="gpt-4o-mini-tts" /></label>' +
                  '<label>API Key<input type="password" id="ttsCloudKey" placeholder="sk-…" autocomplete="off" /></label>' +
                  '<label class="span-2">音色<input id="ttsCloudVoice" list="ttsVoiceOptions" placeholder="alloy 或复刻后的音色 ID" /></label>' +
                  '<datalist id="ttsVoiceOptions"></datalist>' +
                  '<label class="span-2">复刻用的参考音频' +
                    '<div class="vc-inline-field">' +
                      '<input id="ttsCloudRef" placeholder="本地音频路径，例如 D:\\参考音频\\样例.wav" />' +
                      '<button type="button" id="ttsClone">用参考音频复刻</button>' +
                    '</div>' +
                  '</label>' +
                '</div>' +
              '</div>' +
            '</div>' +
            '<div class="vc-health-bar" id="ttsHealth"><span class="vc-pill">读取中…</span></div>' +
          '</div>' +
          '<div class="row hb-save">' +
            '<span class="status" id="ttsStatus"></span>' +
            '<div class="vc-save-actions">' +
              '<button type="button" id="ttsTest">试听一句</button>' +
              '<button type="button" class="primary" id="ttsSave" data-feedback="save">保存朗读设置</button>' +
            '</div>' +
          '</div>' +
        '</div>';

      panelEl.querySelectorAll('.hb-tab[data-vctab]').forEach((btn) => {
        btn.onclick = () => {
          const key = btn.getAttribute('data-vctab') || 'input';
          try { localStorage.setItem('veyra.voice.tab', key); } catch (_) { /* 隐私模式算了 */ }
          panelEl.querySelectorAll('.hb-tab[data-vctab]').forEach((other) => {
            other.classList.toggle('active', other === btn);
          });
          panelEl.querySelectorAll('.hb-pane[data-vcgroup]').forEach((node) => {
            node.hidden = node.getAttribute('data-vcgroup') !== key;
          });
        };
      });

      document.getElementById('vcMode').value = state.voicePrefs.voice_mode || 'hold';
      document.getElementById('vcTalkHotkey').value = state.voicePrefs.talk_hotkey || 'LeftAlt*2';
      document.getElementById('vcTypeHotkey').value = state.voicePrefs.type_hotkey || 'LeftCtrl*2';

      const vcSaveBtn = document.getElementById('vcSave');
      const vcStatusEl = document.getElementById('vcStatus');
      const markVcDirty = () => {
        if (vcSaveBtn) vcSaveBtn.classList.add('is-dirty');
        if (vcStatusEl) {
          vcStatusEl.className = 'status';
          vcStatusEl.textContent = '有未保存的修改';
        }
      };
      ['vcOn', 'vcAutoSend', 'vcMode', 'vcTypeHotkey', 'vcTalkHotkey',
        'asrBackend', 'asrCloudBase', 'asrCloudModel', 'asrCloudLang', 'asrCloudKey', 'asrWhisperModel'].forEach((id) => {
        const node = document.getElementById(id);
        if (node) node.addEventListener('change', markVcDirty);
        if (node && node.tagName === 'INPUT') node.addEventListener('input', markVcDirty);
      });

      const asrEl = (id) => document.getElementById(id);
      const pillHtml = (text, tone) =>
        `<span class="vc-pill${tone ? ' ' + tone : ''}">${escapeHtml(text)}</span>`;
      const ASR_PRESETS = {
        siliconflow: { base: 'https://api.siliconflow.cn/v1', model: 'FunAudioLLM/SenseVoiceSmall' },
        groq: { base: 'https://api.groq.com/openai/v1', model: 'whisper-large-v3-turbo' },
        openai: { base: 'https://api.openai.com/v1', model: 'whisper-1' },
      };
      const syncAsrBoxes = () => {
        const backend = asrEl('asrBackend') ? asrEl('asrBackend').value : 'auto';
        if (asrEl('asrCloudBox')) asrEl('asrCloudBox').hidden = !(backend === 'auto' || backend === 'cloud');
        if (asrEl('asrWhisperBox')) asrEl('asrWhisperBox').hidden = !(backend === 'auto' || backend === 'local');
      };
      if (asrEl('asrBackend')) asrEl('asrBackend').addEventListener('change', syncAsrBoxes);
      if (asrEl('asrCloudPreset')) {
        asrEl('asrCloudPreset').addEventListener('change', () => {
          const p = ASR_PRESETS[asrEl('asrCloudPreset').value];
          if (!p) return;
          asrEl('asrCloudBase').value = p.base;
          asrEl('asrCloudModel').value = p.model;
          markVcDirty();
        });
      }

      let asrPollTimer = null;
      const renderAsrStatus = (st) => {
        const row = asrEl('asrStateRow');
        if (!row || !st) return;
        const pills = [];
        const active = st.active || 'none';
        if (active === 'sensevoice') pills.push(pillHtml('当前生效：本地 SenseVoice', 'good'));
        else if (active === 'cloud') pills.push(pillHtml('当前生效：云端转写', 'good'));
        else if (active === 'whisper') pills.push(pillHtml(`当前生效：离线 ${st.whisper && st.whisper.model ? st.whisper.model : 'Whisper'}`, 'good'));
        else pills.push(pillHtml('未就绪：请配置云端转写或下载离线模型', 'bad'));
        if (st.sensevoice && st.sensevoice.available) pills.push(pillHtml('SenseVoice 已装', 'good'));
        if (st.cloud && st.cloud.configured) pills.push(pillHtml('云端 Key 已配', 'good'));
        if (st.whisper && st.whisper.ready) pills.push(pillHtml(`离线 ${st.whisper.model} 就绪`, 'good'));
        row.innerHTML = pills.join('');

        const dl = st.download || {};
        const dlBtn = asrEl('asrDownloadBtn');
        const dlStatus = asrEl('asrDownloadStatus');
        if (dl.state === 'downloading') {
          if (dlBtn) dlBtn.disabled = true;
          if (dlStatus) dlStatus.textContent = `${dl.step || '下载中…'}（${dl.done_files || 0}/${dl.total_files || 0}）`;
        } else {
          if (dlBtn) dlBtn.disabled = false;
          if (dlStatus) {
            if (dl.state === 'done') dlStatus.textContent = dl.step || '离线模型已就绪';
            else if (dl.state === 'failed') dlStatus.textContent = '下载失败：' + (dl.error || '请检查网络后重试');
            else if (st.whisper && st.whisper.ready) dlStatus.textContent = `本地离线模型 ${st.whisper.model} 已就绪，无需重复下载。`;
            else dlStatus.textContent = '未检测到本地离线模型。点右侧按钮可从国内镜像一键拉取，下载后离线可用。';
          }
        }
      };

      async function loadAsrPanel() {
        try {
          const [cfg, st] = await Promise.all([
            (await fetch('/api/asr/config')).json(),
            (await fetch('/api/asr/status')).json(),
          ]);
          if (asrEl('asrBackend')) asrEl('asrBackend').value = cfg.backend || 'auto';
          if (asrEl('asrCloudBase')) asrEl('asrCloudBase').value = cfg.cloud_base_url || '';
          if (asrEl('asrCloudModel')) asrEl('asrCloudModel').value = cfg.cloud_model || '';
          if (asrEl('asrCloudLang')) {
            const langSel = asrEl('asrCloudLang');
            const langVal = cfg.cloud_language || '';
            if (langVal && !Array.from(langSel.options).some((o) => o.value === langVal)) {
              const opt = document.createElement('option');
              opt.value = langVal;
              opt.textContent = langVal;
              langSel.appendChild(opt);
            }
            langSel.value = langVal;
          }
          if (asrEl('asrCloudKey')) {
            asrEl('asrCloudKey').value = '';
            asrEl('asrCloudKey').placeholder = cfg.cloud_api_key_set ? cfg.cloud_api_key : 'sk-…';
          }
          if (asrEl('asrWhisperModel')) asrEl('asrWhisperModel').value = cfg.whisper_model || 'small';
          syncAsrBoxes();
          renderAsrStatus(st);
          if (st.download && st.download.state === 'downloading' && !asrPollTimer) {
            asrPollTimer = setInterval(pollAsrDownload, 1000);
          }
        } catch (_) { /* 面板状态拉不到不阻塞其它设置 */ }
      }

      async function pollAsrDownload() {
        try {
          const st = await (await fetch('/api/asr/status')).json();
          renderAsrStatus(st);
          if (!st.download || st.download.state !== 'downloading') {
            clearInterval(asrPollTimer);
            asrPollTimer = null;
            if (window.MineAgentVoice && window.MineAgentVoice.refreshConfig) {
              window.MineAgentVoice.refreshConfig();
            }
          }
        } catch (_) {
          clearInterval(asrPollTimer);
          asrPollTimer = null;
        }
      }

      if (asrEl('asrDownloadBtn')) {
        asrEl('asrDownloadBtn').onclick = async () => {
          const model = asrEl('asrWhisperModel') ? asrEl('asrWhisperModel').value : 'small';
          const dlStatus = asrEl('asrDownloadStatus');
          asrEl('asrDownloadBtn').disabled = true;
          if (dlStatus) dlStatus.textContent = `正在启动 whisper-${model} 下载…`;
          try {
            const resp = await fetch('/api/asr/download', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ model }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || data.error) {
              if (dlStatus) dlStatus.textContent = data.error || `启动失败（${resp.status}）`;
              asrEl('asrDownloadBtn').disabled = false;
              return;
            }
            if (!asrPollTimer) asrPollTimer = setInterval(pollAsrDownload, 1000);
            pollAsrDownload();
          } catch (err) {
            if (dlStatus) dlStatus.textContent = '下载启动失败：' + err;
            asrEl('asrDownloadBtn').disabled = false;
          }
        };
      }
      loadAsrPanel();

      vcSaveBtn.onclick = async () => {
        const el = vcStatusEl;
        const enabled = document.getElementById('vcOn').checked;
        try {
          await saveUi({
            voice_enabled: enabled,
            voice_mode: document.getElementById('vcMode').value,
            voice_auto_send: document.getElementById('vcAutoSend').checked,
            talk_hotkey: document.getElementById('vcTalkHotkey').value,
            type_hotkey: document.getElementById('vcTypeHotkey').value,
          });
          const asrResp = await fetch('/api/asr/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              backend: asrEl('asrBackend').value,
              cloud_base_url: asrEl('asrCloudBase').value,
              cloud_model: asrEl('asrCloudModel').value,
              cloud_language: asrEl('asrCloudLang').value,
              cloud_api_key: asrEl('asrCloudKey').value,
              whisper_model: asrEl('asrWhisperModel').value,
            }),
          });
          const asrData = await asrResp.json().catch(() => ({}));
          if (!asrResp.ok || asrData.error) {
            throw new Error(asrData.error || `保存识别设置失败（${asrResp.status}）`);
          }
          const mic = document.getElementById('micBtn');
          if (mic) mic.hidden = !enabled;
          if (vcSaveBtn) vcSaveBtn.classList.remove('is-dirty');
          el.className = 'status good';
          window.VeyraFeatures.feedback.saved(vcSaveBtn);
          el.textContent = '语音设置已保存并立即生效';
          loadAsrPanel();
          if (window.MineAgentVoice && window.MineAgentVoice.refreshConfig) {
            window.MineAgentVoice.refreshConfig();
          }
        } catch (err) {
          el.className = 'status bad';
          el.textContent = err.message;
        }
      };

      // —— 语音朗读的设置 ——
      const ttsEl = (id) => document.getElementById(id);
      let ttsReady = false;
      let breezeRequest = 0;
      const isBreeze = () => ttsEl('ttsCloudStyle').value === 'breezeblue';
      function resetBreezePicker() {
        breezeRequest++;
        if (ttsEl('ttsBreezeFetch').disabled) ttsEl('ttsStatus').textContent = '';
        ttsEl('ttsBreezeFetch').disabled = false;
        ttsEl('ttsBreezePicker').hidden = true;
        ttsEl('ttsBreezeOptions').innerHTML = '';
      }
      ttsEl('ttsBreezeKey').addEventListener('input', resetBreezePicker);
      ttsEl('ttsBreezeSearch').oninput = resetBreezePicker;
      ttsEl('ttsBreezeSource').onchange = resetBreezePicker;
      ttsEl('ttsBreezeFetch').onclick = async () => {
        resetBreezePicker();
        const request = breezeRequest;
        const status = ttsEl('ttsStatus');
        const button = ttsEl('ttsBreezeFetch');
        const options = ttsEl('ttsBreezeOptions');
        button.disabled = true;
        status.className = 'status';
        status.textContent = '正在获取音色…';
        try {
          const resp = await fetch('/api/tts/voices', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              cloud_style: 'breezeblue',
              breezeblue_api_key: ttsEl('ttsBreezeKey').value,
              voice_type: ttsEl('ttsBreezeSource').value,
              search: ttsEl('ttsBreezeSearch').value.trim(),
            }),
          });
          const data = await resp.json();
          if (request !== breezeRequest || ttsEl('ttsBreezeFetch') !== button) return;
          if (!resp.ok || data.error) throw new Error(data.error || '获取音色失败');
          if (!data.voices?.length) {
            status.textContent = '未找到音色，可切换音色库或直接填写音色 ID';
            return;
          }
          const addOption = (value, label) => {
            const option = document.createElement('option');
            option.setAttribute('value', value);
            option.textContent = label;
            options.appendChild(option);
          };
          addOption('', '请选择音色');
          data.voices.forEach(v => addOption(v.id, v.name === v.id ? v.id : v.name + ' · ' + v.id));
          ttsEl('ttsBreezePicker').hidden = false;
          status.textContent = data.voices.length === 100
            ? '仅显示前 100 个音色，可输入关键词缩小范围'
            : '已获取 ' + data.voices.length + ' 个音色，选择后保存即可试听';
        } catch (err) {
          if (request !== breezeRequest) return;
          status.className = 'status bad';
          status.textContent = err.message;
        } finally {
          if (request === breezeRequest) button.disabled = false;
        }
      };
      ttsEl('ttsBreezeOptions').onchange = () => {
        const id = ttsEl('ttsBreezeOptions').value;
        if (!id) return;
        ttsEl('ttsBreezeVoice').value = id;
        markTtsDirty();
      };
      ttsEl('ttsBreezeVoice').oninput = () => { ttsEl('ttsBreezeOptions').value = ''; };
      async function loadTtsPanel() {
        try {
          const [cfg, st] = await Promise.all([
            (await fetch('/api/tts/config')).json(),
            (await fetch('/api/tts/status')).json(),
          ]);
          ttsEl('ttsBackend').value = cfg.backend || 'off';
          ttsEl('ttsMode').value = cfg.mode || 'click';
          ttsEl('ttsClickScope').value = cfg.click_scope || 'line';
          ttsEl('ttsEndpoint').value = cfg.endpoint || '';
          ttsEl('ttsRef').value = cfg.ref_audio || '';
          ttsEl('ttsCloudRef').value = cfg.ref_audio || '';
          ttsEl('ttsRefText').value = cfg.ref_text || '';
          ttsEl('ttsChars').value = cfg.max_chars || 120;
          ttsEl('ttsAuto').checked = !!cfg.autostart;
          ttsEl('ttsHome').value = cfg.home || '';
          ttsEl('ttsPython').value = cfg.python || '';
          ttsEl('ttsYaml').value = cfg.server_config || '';
          ttsEl('ttsCloudBase').value = cfg.cloud_base_url || '';
          ttsEl('ttsCloudStyle').value = cfg.cloud_style || 'openai';
          ttsEl('ttsCloudModel').value = cfg.cloud_model || '';
          ttsEl('ttsCloudVoice').value = cfg.cloud_voice || '';
          ttsEl('ttsCloudKey').value = '';
          ttsEl('ttsCloudKey').placeholder = cfg.cloud_api_key_set ? cfg.cloud_api_key : 'sk-…';
          ttsEl('ttsBreezeKey').value = '';
          ttsEl('ttsBreezeKey').placeholder = cfg.breezeblue_api_key_set ? cfg.breezeblue_api_key : 'brz_…';
          ttsEl('ttsBreezeVoice').value = cfg.breezeblue_voice || '';
          ttsEl('ttsBreezeModel').value = cfg.breezeblue_model || '';
          ttsEl('ttsBreezeInstructions').value = cfg.breezeblue_instructions || '';
          const syncCloud = () => {
            const backend = ttsEl('ttsBackend').value;
            // 合成服务 / 参考音频 / 本地服务 这一整块只有 GPT-SoVITS 用得上
            ttsEl('ttsLocalBox').hidden = backend !== 'gpt_sovits';
            ttsEl('ttsCloudBox').hidden = backend !== 'cloud';
            ttsEl('ttsBreezeFields').hidden = !isBreeze();
            ttsEl('ttsOtherCloudFields').hidden = isBreeze();
            resetBreezePicker();
          };
          ttsEl('ttsBackend').onchange = syncCloud;
          ttsEl('ttsCloudStyle').onchange = syncCloud;
          syncCloud();
          // 音色框挂上账号里的复刻音色（控制台建的也在里面），点一下就能选
          if (cfg.cloud_api_key_set && cfg.cloud_style === 'qwen') {
            fetch('/api/tts/voices')
              .then((r) => r.json())
              .then((d) => {
                if (!d.voices || !d.voices.length) return;
                ttsEl('ttsVoiceOptions').innerHTML = d.voices
                  .map((v) => {
                    const short = String(v.id).replace(/^qwen-audio-[\d.]+-tts-[a-z]+-/, '');
                    const when = String(v.created || '').slice(5, 16);
                    return `<option value="${v.id}" label="${short}${when ? ' · ' + when : ''}"></option>`;
                  })
                  .join('');
              })
              .catch(() => { /* 拿不到就手填 id */ });
          }
          // 参考音频的文件名通常就是那句话（【默认】xxx.wav），空着就自动带出来
          ttsEl('ttsRef').onchange = () => {
            const box = ttsEl('ttsRefText');
            if (box.value.trim()) return;
            const path = ttsEl('ttsRef').value.trim();
            const name = path.split(/[\\/]/).pop() || '';
            const guess = name.replace(/\.(wav|mp3|m4a)$/i, '').replace(/^【[^】]*】/, '');
            if (guess) box.value = guess;
          };
          // 用「参考音频」那个 wav 在云端复刻一个音色（千问：免费，绑定模型）
          ttsEl('ttsClone').onclick = async () => {
            const el = ttsEl('ttsStatus');
            el.className = 'status';
            el.textContent = '正在复刻音色…（要十几秒，别关窗口）';
            ttsEl('ttsClone').disabled = true;
            try {
              const resp = await fetch('/api/tts/clone', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ref_audio: ttsEl('ttsCloudRef').value }),
              });
              const data = await resp.json().catch(() => ({}));
              if (!resp.ok || data.error) {
                el.className = 'status bad';
                el.textContent = data.error || `复刻失败（${resp.status}）`;
                return;
              }
              ttsEl('ttsCloudVoice').value = data.voice_id;
              el.className = 'status good';
              el.textContent = `复刻完成，音色已填好：${data.voice_id}`;
              loadTtsPanel();
            } catch (err) {
              el.className = 'status bad';
              el.textContent = '复刻失败：' + err;
            } finally {
              ttsEl('ttsClone').disabled = false;
            }
          };
          const variants = st.variants || [];
          ttsEl('ttsVariants').innerHTML = variants
            .map((v) => `<option value="${v.name}">${v.version || ''} ${v.weights || ''}</option>`)
            .join('');
          const showVariant = () => {
            const cur = ttsEl('ttsYaml').value.trim();
            const hit = variants.find((v) => v.name === cur);
            ttsEl('ttsYamlInfo').textContent = hit
              ? `会用：${hit.version || '版本未知'}｜${hit.weights || '权重未知'}。改了要重启服务才生效（保存时会自动重启）。`
              : (variants.length
                  ? `目录里有 ${variants.length} 个配置可选：${variants.map((v) => v.name).join('、')}`
                  : '目录里没找到 tts_infer*.yaml');
          };
          ttsEl('ttsYaml').oninput = showVariant;
          showVariant();
          const sv = st.server || {};
          ttsEl('ttsSrvStatus').textContent = ({
            starting: '正在启动…（约 40~60 秒）',
            ready: '服务就绪' + (sv.pid ? `（pid ${sv.pid}）` : ''),
            failed: '启动失败：' + (sv.error || '见日志'),
            stopped: '已关闭',
            idle: '没起过',
          })[sv.state] || '';
          ttsEl('ttsHealth').innerHTML = cfg.backend === 'gpt_sovits'
            ? (st.reachable
                ? pillHtml('合成服务在线', 'is-good') +
                  pillHtml(cfg.endpoint || 'http://127.0.0.1:9880') +
                  pillHtml(`已缓存 ${st.cached} 句`)
                : pillHtml('服务未连接', 'is-bad') +
                  pillHtml(cfg.endpoint || 'http://127.0.0.1:9880') +
                  pillHtml('需先启动 GPT-SoVITS 的 api_v2.py'))
            : (cfg.backend === 'cloud'
                ? (cfg.cloud_style === 'breezeblue'
                    ? pillHtml('BreezeBlue · ' + (cfg.breezeblue_model || '自动选择模型'), 'is-good')
                    : pillHtml(`云端 TTS · ${cfg.cloud_model || '未填模型'}`, 'is-good')) +
                  pillHtml(`已缓存 ${st.cached} 句`) +
                  (cfg.cloud_style === 'qwen' ? pillHtml('支持参考音频复刻') : '')
                : (cfg.backend === 'system'
                    ? pillHtml('系统声音 · 离线可用')
                    : pillHtml('朗读已关闭')));
        } catch (err) {
          ttsEl('ttsHealth').innerHTML = pillHtml('读不到语音配置：' + err, 'is-bad');
        } finally {
          ttsReady = true;
        }
      }
      loadTtsPanel();

      const ttsSaveBtn = ttsEl('ttsSave');
      const markTtsDirty = () => {
        if (!ttsReady) return;
        if (ttsSaveBtn) ttsSaveBtn.classList.add('is-dirty');
        const el = ttsEl('ttsStatus');
        if (el) {
          el.className = 'status';
          el.textContent = '有未保存的修改';
        }
      };
      ['ttsBackend', 'ttsChars', 'ttsEndpoint', 'ttsRef', 'ttsRefText',
       'ttsAuto', 'ttsHome', 'ttsPython', 'ttsYaml', 'ttsCloudStyle',
       'ttsCloudBase', 'ttsCloudModel', 'ttsCloudVoice', 'ttsCloudRef', 'ttsCloudKey',
       'ttsBreezeKey', 'ttsBreezeVoice', 'ttsBreezeModel', 'ttsBreezeInstructions'].forEach((id) => {
        const node = ttsEl(id);
        if (!node) return;
        node.addEventListener('input', markTtsDirty);
        node.addEventListener('change', markTtsDirty);
      });

      // 「什么时候念」是两选一的开关，**选中即保存**。
      // 原来只能靠下面那个「保存」按钮，而这一页有两个保存按钮（上面是语音输入的），
      // 点错就只在内存里改了、打开面板又变回存储值 —— 2026-10-27 用户报的"老是跳回 auto"就是这个。
      ttsEl('ttsMode').onchange = async () => {
        const el = ttsEl('ttsStatus');
        const want = ttsEl('ttsMode').value;
        el.className = 'status';
        el.textContent = '保存中…';
        try {
          const resp = await fetch('/api/tts/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode: want }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `保存失败（${resp.status}）`;
            return;
          }
          state.ttsMode = (data.config && data.config.mode) || want;
          el.className = 'status good';
          el.textContent = want === 'click' ? '已保存：点她的消息才念' : '已保存：回复到了自动念';
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '保存失败：' + err;
        }
      };

      // 点消息时念这条还是念整段（2026-12-01）：和「什么时候念」一样，选中即保存
      ttsEl('ttsClickScope').onchange = async () => {
        const el = ttsEl('ttsStatus');
        const want = ttsEl('ttsClickScope').value;
        el.className = 'status';
        el.textContent = '保存中…';
        try {
          const resp = await fetch('/api/tts/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ click_scope: want }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `保存失败（${resp.status}）`;
            return;
          }
          state.ttsClickScope = (data.config && data.config.click_scope) || want;
          el.className = 'status good';
          el.textContent = want === 'reply' ? '已保存：点一条念整段回复' : '已保存：点哪条念哪条';
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '保存失败：' + err;
        }
      };

      ttsEl('ttsSave').onclick = async () => {
        const el = ttsEl('ttsStatus');
        el.className = 'status';
        el.textContent = '保存中…';
        try {
          const resp = await fetch('/api/tts/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              backend: ttsEl('ttsBackend').value,
              mode: ttsEl('ttsMode').value,
              endpoint: ttsEl('ttsEndpoint').value,
              ref_audio: ttsEl('ttsBackend').value === 'cloud' && !isBreeze()
                ? ttsEl('ttsCloudRef').value
                : ttsEl('ttsRef').value,
              ref_text: ttsEl('ttsRefText').value,
              max_chars: ttsEl('ttsChars').value,
              autostart: ttsEl('ttsAuto').checked,
              home: ttsEl('ttsHome').value,
              python: ttsEl('ttsPython').value,
              server_config: ttsEl('ttsYaml').value,
              cloud_style: ttsEl('ttsCloudStyle').value,
              ...(isBreeze() ? {
                breezeblue_api_key: ttsEl('ttsBreezeKey').value,
                breezeblue_voice: ttsEl('ttsBreezeVoice').value,
                breezeblue_model: ttsEl('ttsBreezeModel').value,
                breezeblue_instructions: ttsEl('ttsBreezeInstructions').value,
              } : {
                cloud_base_url: ttsEl('ttsCloudBase').value,
                cloud_model: ttsEl('ttsCloudModel').value,
                cloud_voice: ttsEl('ttsCloudVoice').value,
                cloud_api_key: ttsEl('ttsCloudKey').value,
              }),
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `保存失败（${resp.status}）`;
            return;
          }
          state.ttsBackend = data.config.backend;
          state.ttsMode = data.config.mode || 'click';
          if (ttsSaveBtn) ttsSaveBtn.classList.remove('is-dirty');
          el.className = 'status good';
          window.VeyraFeatures.feedback.saved(ttsSaveBtn);
          el.textContent = '已保存';
          loadTtsPanel();
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '保存失败：' + err;
        }
      };

      async function ttsServerAction(action) {
        const el = ttsEl('ttsSrvStatus');
        el.className = 'status';
        el.textContent = action === 'start' ? '正在启动…（约 40~60 秒）' : '正在关闭…';
        try {
          const resp = await fetch('/api/tts/server', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || data.error) {
            el.className = 'status bad';
            el.textContent = data.error || `失败（${resp.status}）`;
            return;
          }
          if (action === 'stop') {
            el.className = 'status';
            el.textContent = '已关闭';
            return;
          }
          // 启动是异步的，轮询到就绪为止
          for (let i = 0; i < 180; i += 1) {
            await new Promise((r) => setTimeout(r, 1000));
            const st = await (await fetch('/api/tts/status')).json();
            const sv = st.server || {};
            if (sv.state === 'ready') {
              el.className = 'status good';
              el.textContent = '服务就绪' + (sv.pid ? `（pid ${sv.pid}）` : '');
              loadTtsPanel();
              return;
            }
            if (sv.state === 'failed') {
              el.className = 'status bad';
              el.textContent = '启动失败：' + (sv.error || '见日志');
              return;
            }
          }
          el.className = 'status bad';
          el.textContent = '等了 3 分钟还没就绪，看看安装目录的日志';
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '请求失败：' + err;
        }
      }
      ttsEl('ttsStart').onclick = () => ttsServerAction('start');
      ttsEl('ttsStop').onclick = () => ttsServerAction('stop');
      ttsEl('ttsTest').onclick = async () => {
        const el = ttsEl('ttsStatus');
        el.className = 'status';
        if (ttsSaveBtn.classList.contains('is-dirty')) {
          el.textContent = '请先保存朗读设置，再试听';
          return;
        }
        el.textContent = '合成中…';
        const started = Date.now();
        try {
          const resp = await fetch('/api/tts', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: '你好呀 master。' }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok || !data.url) {
            el.className = 'status bad';
            el.textContent = data.error || `合成失败（${resp.status}）`;
            return;
          }
          const audio = new Audio(data.url);
          await audio.play();
          el.className = 'status good';
          el.textContent = `试听中（合成 ${((Date.now() - started) / 1000).toFixed(1)} 秒）`;
        } catch (err) {
          el.className = 'status bad';
          el.textContent = '合成失败：' + err;
        }
      };
    }

    return renderVoice;
  };
})();
