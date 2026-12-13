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

  /**
   * 选当前会话该用哪个马甲：
   * 会话显式 persona_id → 绑定了当前卡的马甲 → 默认马甲 → null（回落全局昵称）。
   */
  function resolveActivePersona(options) {
    const opts = options || {};
    const personas = listPersonas(opts.personas);
    if (!personas.length) return null;

    const wanted = String(opts.sessionPersonaId || '').trim();
    if (wanted) {
      const bySession = personas.find((item) => item.id === wanted);
      if (bySession) return bySession;
    }

    const cardId = String(opts.cardId || '').trim();
    if (cardId) {
      const byCard = personas.find((item) => item.bound_card_ids.indexOf(cardId) >= 0);
      if (byCard) return byCard;
    }

    const defaultId = String(opts.defaultPersonaId || '').trim();
    if (defaultId) {
      const byDefault = personas.find((item) => item.id === defaultId);
      if (byDefault) return byDefault;
    }
    return null;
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
    resolveActivePersona,
    personaDisplayName,
  };
});
