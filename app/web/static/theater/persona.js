// 剧场多玩家马甲（User Persona）纯逻辑：归一化 + 按优先级挑选 + 宏注入值。
// PC 与手机离线端共用；不碰伙伴模式的人设。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.persona = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function normalizePersona(raw, index) {
    const item = (raw && typeof raw === 'object') ? raw : {};
    const bound = Array.isArray(item.bound_card_ids) ? item.bound_card_ids.map(String).filter(Boolean) : [];
    return {
      id: String(item.id || `persona_${index === undefined ? 0 : index}`).slice(0, 80),
      name: String(item.name || '').trim().slice(0, 60),
      description: String(item.description || '').slice(0, 4000),
      avatar: String(item.avatar || '').slice(0, 200000),
      bound_card_ids: bound.slice(0, 200),
      updated_at: Number(item.updated_at) || 0,
      deleted: item.deleted === true,
    };
  }

  /** 只保留未删除、且有名字的马甲。 */
  function listPersonas(rawList) {
    const list = Array.isArray(rawList) ? rawList : [];
    return list
      .map((item, index) => normalizePersona(item, index))
      .filter((item) => !item.deleted && item.name);
  }

  const PLACEHOLDER_RE = /^(?:待更新|未填写|未设定|未知|留空|无|暂无|tbd|n\/a|none|null|undefined)(?:[:：\s（(].*)?$/i;

  function unwrapScalarText(val) {
    let raw = val;
    if (Array.isArray(raw) && raw.length > 0 && typeof raw[0] === 'string') {
      raw = raw[0];
    }
    if (typeof raw !== 'string') return '';
    const cleaned = raw.replace(/[\r\n]+/g, ' ').trim();
    if (!cleaned) return '';
    if (cleaned.indexOf('{{') >= 0 && cleaned.indexOf('}}') >= 0) return '';
    if (PLACEHOLDER_RE.test(cleaned)) return '';
    return cleaned;
  }

  function unwrapMultilineText(val) {
    let raw = val;
    if (Array.isArray(raw) && raw.length > 0 && typeof raw[0] === 'string') {
      raw = raw[0];
    }
    if (typeof raw !== 'string') return '';
    const cleaned = raw.trim();
    if (!cleaned) return '';
    if (/^\{\{\s*(?:user|persona)\s*\}\}$/i.test(cleaned)) return '';
    if (PLACEHOLDER_RE.test(cleaned)) return '';
    return cleaned;
  }

  function getPath(obj, keys) {
    let cur = obj;
    for (let i = 0; i < keys.length; i += 1) {
      if (!cur || typeof cur !== 'object') return undefined;
      cur = cur[keys[i]];
    }
    return cur;
  }

  /**
   * 从角色卡开场设定（会话变量 chat_metadata.variables 或卡片扩展）提取角色卡自带的 user 名字与人设。
   * 未填写的维度返回空串，由调用方按规则回落到默认马甲。
   */
  function extractCardUserOverride(sessionVariables, card) {
    const vars = (sessionVariables && typeof sessionVariables === 'object') ? sessionVariables : {};
    const cardExt = (card && card.data && card.data.extensions && typeof card.data.extensions === 'object')
      ? card.data.extensions
      : {};

    const namePaths = [
      ['开局设定', '名字'],
      ['开局设定', '姓名'],
      ['开局设定', '名称'],
      ['开局设定', 'name'],
      ['user_name'],
      ['persona_name'],
      ['player_name'],
      ['protagonist_name'],
      ['主角', '姓名'],
      ['主角', '名字'],
      ['玩家', '姓名'],
      ['玩家', '名字'],
      ['user', 'name'],
      ['player', 'name'],
      ['protagonist', 'name'],
      ['persona', 'name'],
      ['stat_data', '主角', '姓名'],
      ['stat_data', '主角', '名字'],
      ['stat_data', '玩家', '姓名'],
      ['stat_data', '玩家', '名字'],
      ['stat_data', 'user', 'name'],
      ['stat_data', 'player', 'name'],
      ['stat_data', 'protagonist', 'name'],
    ];

    const descPaths = [
      ['开局设定', '人设'],
      ['开局设定', '背景'],
      ['开局设定', 'persona'],
      ['开局设定', 'description'],
      ['user_persona'],
      ['persona_description'],
      ['player_persona'],
      ['主角', '人设'],
      ['主角', '背景'],
      ['玩家', '人设'],
      ['user', 'description'],
      ['persona', 'description'],
      ['stat_data', '主角', '人设'],
      ['stat_data', '玩家', '人设'],
    ];

    let name = '';
    for (let i = 0; i < namePaths.length; i += 1) {
      const hit = unwrapScalarText(getPath(vars, namePaths[i]));
      if (hit) { name = hit.slice(0, 60); break; }
    }
    if (!name && cardExt.veyra_user_persona) {
      name = unwrapScalarText(cardExt.veyra_user_persona.name).slice(0, 60);
    }

    let description = '';
    for (let i = 0; i < descPaths.length; i += 1) {
      const hit = unwrapMultilineText(getPath(vars, descPaths[i]));
      if (hit) { description = hit.slice(0, 4000); break; }
    }
    if (!description && cardExt.veyra_user_persona) {
      description = unwrapMultilineText(cardExt.veyra_user_persona.description).slice(0, 4000);
    }

    if (!name && !description) return null;
    return { name, description };
  }

  /**
   * 选当前会话该用哪个马甲：
   * 会话显式 persona_id → 角色卡自带 user 设定（开局设定/变量）→ 绑定了当前卡的马甲 → 默认马甲 → null（回落全局昵称）。
   * 角色卡自带设定只填了名字或只填了人设时，未填项自动回落到底层马甲。
   */
  function resolveActivePersona(options) {
    const opts = options || {};
    const personas = listPersonas(opts.personas);

    const wanted = String(opts.sessionPersonaId || '').trim();
    if (wanted && personas.length) {
      const bySession = personas.find((item) => item.id === wanted);
      if (bySession) return bySession;
    }

    let basePersona = null;
    const cardId = String(opts.cardId || '').trim();
    if (cardId && personas.length) {
      basePersona = personas.find((item) => item.bound_card_ids.indexOf(cardId) >= 0) || null;
    }
    if (!basePersona && personas.length) {
      const defaultId = String(opts.defaultPersonaId || '').trim();
      if (defaultId) {
        basePersona = personas.find((item) => item.id === defaultId) || null;
      }
    }

    const sessionVars = opts.sessionVariables
      || (opts.session && opts.session.chat_metadata && opts.session.chat_metadata.variables)
      || null;
    const cardOverride = extractCardUserOverride(sessionVars, opts.card);
    if (cardOverride) {
      const fallbackName = String(opts.fallbackName || '').trim();
      return {
        id: '__card_override__',
        name: cardOverride.name || (basePersona && basePersona.name) || fallbackName || '',
        description: cardOverride.description || (basePersona && basePersona.description) || '',
        avatar: (basePersona && basePersona.avatar) || '',
        bound_card_ids: [],
        updated_at: 0,
        deleted: false,
        source: 'card',
      };
    }

    return basePersona;
  }

  /** 显示名：有马甲用马甲名，没有就沿用剧场设置里的全局昵称。 */
  function personaDisplayName(persona, fallback) {
    const name = persona && typeof persona.name === 'string' ? persona.name.trim() : '';
    if (name) return name;
    const fb = String(fallback || '').trim();
    return fb || '你';
  }

  return {
    normalizePersona,
    listPersonas,
    extractCardUserOverride,
    resolveActivePersona,
    personaDisplayName,
  };
});
