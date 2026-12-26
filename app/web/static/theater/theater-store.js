// 剧场存储与流式传输抽象层（Phase 1 默认走 PC HTTP；Phase 2 手机离线可无缝替换为 IndexedDB + NativeLlmPlugin）
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.store = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  async function requestJson(url, options) {
    const resp = await fetch(url, options || {});
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `请求失败（HTTP ${resp.status}）`);
    }
    return data;
  }

  function createHttpStorage() {
    return {
      kind: 'http',
      async listCards() {
        const res = await requestJson('/api/theater/cards');
        return Array.isArray(res.cards) ? res.cards : [];
      },
      async saveCard(card) {
        const res = await requestJson('/api/theater/cards/save', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(card),
        });
        return res.card;
      },
      async deleteCard(id) {
        await requestJson('/api/theater/cards/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id }),
        });
        return true;
      },
      async listSessions(cardId) {
        const qs = cardId ? `?card_id=${encodeURIComponent(cardId)}` : '';
        const res = await requestJson(`/api/theater/sessions${qs}`);
        return Array.isArray(res.sessions) ? res.sessions : [];
      },
      async getSession(id) {
        const res = await requestJson(`/api/theater/session?id=${encodeURIComponent(id)}`);
        return res.session;
      },
      async saveSession(session) {
        const res = await requestJson('/api/theater/sessions/save', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(session),
        });
        return res.session;
      },
      async deleteSession(id) {
        await requestJson('/api/theater/sessions/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id }),
        });
        return true;
      },
      async getConfig() {
        const res = await requestJson('/api/theater/config');
        return res.config || {};
      },
      async saveConfig(cfg) {
        const res = await requestJson('/api/theater/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(cfg),
        });
        return res.config || {};
      },

      async listModels(payload) {
        return requestJson('/api/theater/models', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload || {}),
        });
      },

      async testConnection(payload) {
        return requestJson('/api/theater/config/test', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload || {}),
        });
      },

      // ── 世界书（Lorebook / World Info）──
      async listLorebooks(opts) {
        const includeDeleted = Boolean(opts && opts.includeDeleted);
        const res = await requestJson(`/api/theater/lorebooks${includeDeleted ? '?include_deleted=1' : ''}`);
        return Array.isArray(res.lorebooks) ? res.lorebooks : [];
      },
      async saveLorebook(book) {
        const payload = (book && typeof book === 'object') ? book : {};
        const id = String(payload.id || '').trim();
        const res = await requestJson(
          id ? `/api/theater/lorebooks/${encodeURIComponent(id)}` : '/api/theater/lorebooks',
          {
            method: id ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          }
        );
        return res.lorebook;
      },
      async deleteLorebook(id) {
        await requestJson(`/api/theater/lorebooks/${encodeURIComponent(id)}`, { method: 'DELETE' });
        return true;
      },

      // ── 酒馆预设（Chat Completion Preset）──
      async listPresets() {
        const res = await requestJson('/api/theater/presets');
        return Array.isArray(res.presets) ? res.presets : [];
      },
      async savePreset(preset) {
        const payload = (preset && typeof preset === 'object') ? preset : {};
        const id = String(payload.id || '').trim();
        const res = await requestJson(
          id ? `/api/theater/presets/${encodeURIComponent(id)}` : '/api/theater/presets',
          {
            method: id ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          }
        );
        return res.preset;
      },
      async deletePreset(id) {
        await requestJson(`/api/theater/presets/${encodeURIComponent(id)}`, { method: 'DELETE' });
        return true;
      },
    };
  }

  function createHttpTransport() {
    const controllers = new Map();

    const transport = {
      kind: 'http',
      async stream({ messages, sampling, requestId, onDelta, onReasoning, onToolCalls, onDone, onError }) {
        const rid = requestId || `th_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const ctrl = new AbortController();
        controllers.set(rid, ctrl);
        let acc = '';
        let accReasoning = '';
        let finished = false;

        try {
          const resp = await fetch('/api/theater/chat/stream', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages, sampling, request_id: rid }),
            signal: ctrl.signal,
          });
          if (!resp.ok) {
            let errMsg = `请求失败（HTTP ${resp.status}）`;
            try {
              const j = await resp.json();
              if (j && j.error) errMsg = j.error;
            } catch (_) { /* 忽略 */ }
            throw new Error(errMsg);
          }

          const reader = resp.body.getReader();
          const decoder = new TextDecoder('utf-8');
          let buffer = '';

          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split('\n\n');
            buffer = parts.pop() || '';
            for (const part of parts) {
              const lines = part.split('\n');
              for (const line of lines) {
                if (!line.startsWith('data:')) continue;
                const payloadStr = line.slice(5).trim();
                if (!payloadStr) continue;
                let ev = null;
                try {
                  ev = JSON.parse(payloadStr);
                } catch (_) {
                  continue;
                }
                if (ev.type === 'delta' && typeof ev.text === 'string') {
                  acc += ev.text;
                  if (onDelta) onDelta(ev.text, acc);
                } else if (ev.type === 'reasoning' && typeof ev.text === 'string') {
                  // 思考模型（R1 / Claude / Gemini）的思考过程单独走一条，不拼进正文
                  accReasoning += ev.text;
                  if (onReasoning) onReasoning(ev.text, accReasoning);
                } else if (ev.type === 'tool_calls' && Array.isArray(ev.tool_calls)) {
                  if (onToolCalls) onToolCalls(ev.tool_calls);
                } else if (ev.type === 'done') {
                  finished = true;
                  if (typeof ev.reasoning === 'string' && ev.reasoning) accReasoning = ev.reasoning;
                  if (onDone) onDone(typeof ev.text === 'string' ? ev.text : acc, Boolean(ev.aborted), accReasoning);
                } else if (ev.type === 'error') {
                  finished = true;
                  if (onError) onError(new Error(ev.error || '生成失败'));
                }
              }
            }
          }

          if (!finished && onDone) {
            onDone(acc, false, accReasoning);
          }
        } catch (err) {
          if (err && err.name === 'AbortError') {
            if (!finished && onDone) onDone(acc, true, accReasoning);
          } else if (onError) {
            onError(err instanceof Error ? err : new Error(String(err)));
          }
        } finally {
          controllers.delete(rid);
        }
        return rid;
      },

      async complete({ messages, sampling, requestId, endpoint }) {
        if (endpoint && typeof endpoint === 'object') {
          const res = await requestJson('/api/theater/chat/complete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages, sampling, request_id: requestId || '', endpoint }),
          });
          return String((res && res.text) || '');
        }
        return new Promise((resolve, reject) => {
          let settled = false;
          let acc = '';
          const finishResolve = (val) => {
            if (settled) return;
            settled = true;
            resolve(val);
          };
          const finishReject = (err) => {
            if (settled) return;
            settled = true;
            reject(err instanceof Error ? err : new Error(String(err || '生成失败')));
          };
          Promise.resolve(transport.stream({
            messages,
            sampling,
            requestId,
            onDelta(_piece, full) {
              if (typeof full === 'string') acc = full;
            },
            onDone(fullText, aborted) {
              if (aborted) finishReject(new Error('请求已取消'));
              else finishResolve(typeof fullText === 'string' ? fullText : acc);
            },
            onError(err) {
              finishReject(err);
            },
          })).catch(finishReject);
        });
      },

      async abort(requestId) {
        const ctrl = controllers.get(requestId);
        if (ctrl) {
          ctrl.abort();
          controllers.delete(requestId);
        }
        try {
          await fetch('/api/theater/chat/abort', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ request_id: requestId }),
          });
        } catch (_) { /* 忽略网络取消误差 */ }
      },
    };
    return transport;
  }

  let activeStorage = createHttpStorage();
  let activeTransport = createHttpTransport();

  return {
    createHttpStorage,
    createHttpTransport,
    getStorage: () => activeStorage,
    setStorage: (impl) => { if (impl) activeStorage = impl; },
    getTransport: () => activeTransport,
    setTransport: (impl) => { if (impl) activeTransport = impl; },
  };
});
