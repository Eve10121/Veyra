// SillyTavern `.jsonl` 聊天记录导入 / 导出（纯前端，PC 与离线手机共用）。
//
// 规范：
//   第 1 行元数据 {"user_name","character_name","create_date","chat_metadata"}
//   第 2 行起每行一条 {"name","is_user","is_system","send_date","mes","swipes","swipe_id","extra"}
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.stJsonl = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function safeJson(value) {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch (_) {
      return {};
    }
  }

  function looksLikeMessage(obj) {
    return Boolean(obj) && typeof obj === 'object' && typeof obj.mes === 'string';
  }

  function toMessage(raw, index) {
    const item = (raw && typeof raw === 'object') ? raw : {};
    const extra = (item.extra && typeof item.extra === 'object') ? safeJson(item.extra) : {};
    const swipes = Array.isArray(item.swipes) && item.swipes.length
      ? item.swipes.map((s) => String(s === undefined || s === null ? '' : s))
      : null;
    const swipeIdx = swipes ? Math.max(0, Math.min(swipes.length - 1, Number(item.swipe_id) || 0)) : 0;
    const content = swipes ? swipes[swipeIdx] : String(item.mes || '');
    const role = item.is_user ? 'user' : (item.is_system ? 'system' : 'assistant');
    const message = {
      id: `m_${Date.now().toString(36)}_${index}_${Math.random().toString(36).slice(2, 6)}`,
      role,
      content,
      created_at: Date.now(),
      send_date: String(item.send_date || ''),
      name: String(item.name || '').slice(0, 120),
      extra,
    };
    if (swipes) {
      message.swipes = swipes;
      message.swipe_id = swipeIdx;
    }
    if (extra.variables && typeof extra.variables === 'object') {
      message.variables = safeJson(extra.variables);
    }
    return message;
  }

  /**
   * 解析酒馆 .jsonl。返回 { meta, messages, chatMeta }；
   * 首行不是元数据（直接就是消息）也能吃。
   */
  function parseSillyTavernJsonl(text) {
    const lines = String(text || '').split(/\r?\n/);
    const parsed = [];
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const obj = JSON.parse(trimmed);
        if (obj && typeof obj === 'object') parsed.push(obj);
      } catch (_) {
        // 单行损坏不影响其它行
      }
    }

    let meta = {};
    let start = 0;
    if (parsed.length && !looksLikeMessage(parsed[0])) {
      meta = parsed[0];
      start = 1;
    }

    const messages = parsed
      .slice(start)
      .filter(looksLikeMessage)
      .map((item, index) => toMessage(item, index));

    return {
      meta,
      messages,
      chatMeta: (meta.chat_metadata && typeof meta.chat_metadata === 'object')
        ? safeJson(meta.chat_metadata)
        : {},
    };
  }

  /** 把剧场会话序列化成标准 .jsonl 文本（末尾带换行）。 */
  function buildSillyTavernJsonl(options) {
    const opts = options || {};
    const card = opts.card || {};
    const cardData = (card.data && typeof card.data === 'object') ? card.data : card;
    const session = opts.session || {};
    const config = opts.config || {};
    const userName = String(opts.userName || config.user_name || '你');
    const charName = String(cardData.name || '角色');

    const chatMetadata = (session.chat_metadata && typeof session.chat_metadata === 'object')
      ? safeJson(session.chat_metadata)
      : {};
    const header = {
      user_name: userName,
      character_name: charName,
      create_date: new Date(Number(session.created_at) || Date.now()).toISOString(),
      chat_metadata: chatMetadata,
    };

    const lines = [JSON.stringify(header)];
    const messages = Array.isArray(session.messages) ? session.messages : [];
    for (const msg of messages) {
      if (!msg || typeof msg !== 'object') continue;
      const isUser = msg.role === 'user';
      const isSystem = msg.role === 'system';
      const swipes = Array.isArray(msg.swipes) && msg.swipes.length
        ? msg.swipes.map((s) => String(s === undefined || s === null ? '' : s))
        : [String(msg.content || '')];
      const swipeIdx = Math.max(0, Math.min(swipes.length - 1, Number(msg.swipe_id) || 0));
      const extra = (msg.extra && typeof msg.extra === 'object') ? safeJson(msg.extra) : {};
      if (msg.variables && typeof msg.variables === 'object') {
        extra.variables = safeJson(msg.variables);
      }
      if (msg.reasoning) extra.reasoning = String(msg.reasoning);
      lines.push(JSON.stringify({
        name: msg.name || (isUser ? userName : charName),
        is_user: isUser,
        is_system: isSystem,
        send_date: msg.send_date || new Date(Number(msg.created_at) || Date.now()).toISOString(),
        // mes 用当前选中的那一版（酒馆语义：mes 与 swipes[swipe_id] 一致）
        mes: swipes[swipeIdx],
        swipes,
        swipe_id: swipeIdx,
        extra,
      }));
    }
    return `${lines.join('\n')}\n`;
  }

  return {
    parseSillyTavernJsonl,
    buildSillyTavernJsonl,
  };
});
