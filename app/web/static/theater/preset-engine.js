// 剧场酒馆预设（SillyTavern Chat Completion Preset）纯 JS 引擎。
// 零外部依赖，PC 端与手机离线端共用；只拼装请求，不改任何全局状态。
//
// 两个入口：
//   parseSillyTavernPreset(rawJson, fallbackName)  ← 导入酒馆预设 JSON
//   buildMessagesWithPreset({...})                 ← 按预设顺序拼最终 messages
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.preset = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_DEPTH = 4;
  const DEFAULT_INJECTION_ORDER = 100;
  const SAMPLING_KEYS = ['temperature', 'top_p', 'top_k', 'frequency_penalty', 'presence_penalty', 'max_tokens'];

  // 酒馆标准 marker 的中文兜底名（自定义块的 identifier 往往是 UUID，必须靠 prompt.name 显示）
  const MARKER_LABEL_MAP = Object.freeze({
    main: '主提示词',
    nsfw: 'NSFW 提示词',
    jailbreak: '后置指令',
    post_history_instructions: '后置指令',
    worldInfoBefore: '世界书（前）',
    worldInfoAfter: '世界书（后）',
    charDescription: '角色描述',
    charPersonality: '角色性格',
    scenario: '场景设定',
    personaDescription: '玩家人设',
    dialogueExamples: '对话示例',
    chatHistory: '聊天历史',
    enhanceDefinitions: '词条增强',
    auxiliaryPrompts: '辅助提示词',
    assetsPrompt: '附件提示词',
  });

  function markerLabel(identifier) {
    return MARKER_LABEL_MAP[String(identifier || '')] || '';
  }

  /**
   * 提示词块的显示标题：`prompts[].name` → marker 中文名 → identifier。
   * 导入的酒馆预设里自定义块 identifier 是 UUID，只能靠 name 显示。
   */
  function presetPromptTitle(preset, identifier) {
    const id = String(identifier || '');
    const prompts = Array.isArray(preset && preset.prompts) ? preset.prompts : [];
    for (const prompt of prompts) {
      if (!prompt || typeof prompt !== 'object') continue;
      const pid = String(prompt.identifier || prompt.id || '');
      const name = String(prompt.name || '').trim();
      if (pid === id && name) return name;
    }
    return markerLabel(id) || id;
  }

  function numOrNull(raw) {
    if (raw === undefined || raw === null || raw === '') return null;
    const num = Number(raw);
    return Number.isFinite(num) ? num : null;
  }

  function normalizeRole(raw) {
    if (typeof raw === 'string') {
      const key = raw.trim().toLowerCase();
      if (key === 'user' || key === 'assistant' || key === 'system') return key;
    }
    const idx = Number(raw);
    if (idx === 1) return 'user';
    if (idx === 2) return 'assistant';
    return 'system';
  }

  function normalizeOrderList(raw) {
    if (!Array.isArray(raw)) return [];
    const out = [];
    for (const item of raw) {
      if (!item || typeof item !== 'object') continue;
      const identifier = String(item.identifier || item.id || '').trim();
      if (!identifier) continue;
      out.push({ identifier, enabled: item.enabled !== false });
    }
    return out;
  }

  /** 取当前预设的顺序表：优先 character_id === 100001，其次数组最后一项，最后退回 prompts 原顺序。 */
  function resolvePromptOrder(preset) {
    const raw = Array.isArray(preset && preset.prompt_order) ? preset.prompt_order : [];
    let picked = null;
    if (raw.length && raw.every((item) => item && typeof item === 'object' && !Array.isArray(item) && item.identifier)) {
      return normalizeOrderList(raw);
    }
    for (const item of raw) {
      if (item && typeof item === 'object' && Number(item.character_id) === 100001) {
        picked = item;
        break;
      }
    }
    if (!picked && raw.length) picked = raw[raw.length - 1];
    if (Array.isArray(picked)) return normalizeOrderList(picked);
    if (picked && Array.isArray(picked.order)) return normalizeOrderList(picked.order);
    const prompts = Array.isArray(preset && preset.prompts) ? preset.prompts : [];
    return prompts
      .filter((p) => p && (p.identifier || p.id))
      .map((p) => ({ identifier: String(p.identifier || p.id), enabled: p.enabled !== false }));
  }

  /** 兼容酒馆「预设大全」导出（{ presets: { name: {...} } }）。 */
  function unwrapPreset(rawJson) {
    const raw = (rawJson && typeof rawJson === 'object') ? rawJson : {};
    if (raw.presets && typeof raw.presets === 'object') {
      const keys = Object.keys(raw.presets);
      if (keys.length) {
        const inner = raw.presets[keys[0]];
        if (inner && typeof inner === 'object') {
          return { source: inner, name: String(raw.name || keys[0] || '') };
        }
      }
    }
    return { source: raw, name: String(raw.name || '') };
  }

  /** 导入酒馆 Chat Completion 预设 JSON。 */
  function parseSillyTavernPreset(rawJson, fallbackName) {
    const raw = (rawJson && typeof rawJson === 'object') ? rawJson : {};
    const unwrapped = unwrapPreset(raw);
    const source = unwrapped.source;

    const prompts = Array.isArray(source.prompts)
      ? source.prompts
        .filter((p) => p && typeof p === 'object')
        .map((p) => Object.assign({}, p, { identifier: String(p.identifier || p.id || p.name || '').trim() }))
        .filter((p) => p.identifier)
      : [];

    const orderList = resolvePromptOrder({ prompts, prompt_order: source.prompt_order });
    const maxTokensRaw = source.openai_max_tokens !== undefined ? source.openai_max_tokens : source.max_tokens;
    const maxContextRaw = source.openai_max_context !== undefined ? source.openai_max_context : source.max_context;

    return {
      id: String(raw.id || ''),
      name: String(raw.name || unwrapped.name || fallbackName || '导入预设').trim().slice(0, 120) || '导入预设',
      temperature: numOrNull(source.temperature),
      top_p: numOrNull(source.top_p),
      top_k: numOrNull(source.top_k),
      frequency_penalty: numOrNull(source.frequency_penalty),
      presence_penalty: numOrNull(source.presence_penalty),
      max_tokens: numOrNull(maxTokensRaw),
      max_context: numOrNull(maxContextRaw),
      prompts,
      prompt_order: orderList,
      raw,
    };
  }

  /**
   * 把「可能是酒馆原始预设」的导入内容整理成本项目预设结构（离线端与 PC 保持同一套）。
   */
  function coercePreset(payload, fallbackName) {
    const raw = (payload && typeof payload === 'object') ? payload : {};
    const looksOwn = Array.isArray(raw.prompt_order) && raw.prompt_order.every(
      (item) => item && typeof item === 'object' && item.identifier && Number(item.character_id) === undefined
    ) && Array.isArray(raw.prompts) && ('id' in raw || 'updated_at' in raw);
    const parsed = parseSillyTavernPreset(raw, fallbackName);
    if (looksOwn) {
      return {
        id: String(raw.id || ''),
        name: String(raw.name || fallbackName || '导入预设').slice(0, 120),
        temperature: numOrNull(raw.temperature),
        top_p: numOrNull(raw.top_p),
        top_k: numOrNull(raw.top_k),
        frequency_penalty: numOrNull(raw.frequency_penalty),
        presence_penalty: numOrNull(raw.presence_penalty),
        max_tokens: numOrNull(raw.max_tokens),
        max_context: numOrNull(raw.max_context),
        prompts: Array.isArray(raw.prompts) ? raw.prompts : [],
        prompt_order: Array.isArray(raw.prompt_order) ? raw.prompt_order : [],
        raw: (raw.raw && typeof raw.raw === 'object') ? raw.raw : {},
      };
    }
    return parsed;
  }

  /**
   * 按预设的提示词顺序拼装 messages。
   * 覆盖全部标准 marker；chatHistory 处展开剧场历史，并把「世界书 atDepth + 扩展注入 + 预设深度插入」
   * 三类深度条目合并后按 depth 插进历史。
   */
  function buildMessagesWithPreset(options) {
    const opts = options || {};
    const preset = (opts.preset && typeof opts.preset === 'object') ? opts.preset : {};
    const card = (opts.card && typeof opts.card === 'object') ? opts.card : {};
    const cardData = (card.data && typeof card.data === 'object') ? card.data : card;
    const history = Array.isArray(opts.historyMessages) ? opts.historyMessages : [];
    const userPersona = String(opts.userPersona || '');
    const lore = (opts.lorebookResult && typeof opts.lorebookResult === 'object') ? opts.lorebookResult : null;
    const extensionPrompts = Array.isArray(opts.extensionPrompts) ? opts.extensionPrompts : [];
    const substitute = typeof opts.substituteParams === 'function' ? opts.substituteParams : (s) => s;

    const prompts = Array.isArray(preset.prompts) ? preset.prompts : [];
    const promptMap = new Map();
    for (const p of prompts) {
      if (!p || typeof p !== 'object') continue;
      const identifier = String(p.identifier || p.id || '').trim();
      if (identifier) promptMap.set(identifier, p);
    }

    const order = resolvePromptOrder(preset);
    const depthGroup = [];
    const chain = [];

    // 第一遍：先把所有深度插入（injection_position === 1）收齐，
    // 因为它们的顺序位置可能排在 chatHistory 之后，但插入动作必须在展开历史时完成。
    const enabledEntries = [];
    for (const item of order) {
      const prompt = promptMap.get(item.identifier);
      if (!prompt) continue;
      const enabled = item.enabled !== undefined ? item.enabled : (prompt.enabled !== false);
      if (enabled === false) continue;
      enabledEntries.push({ item, prompt });
      if (Number(prompt.injection_position) === 1) {
        depthGroup.push({
          depth: Math.max(0, Math.trunc(Number(prompt.injection_depth) || DEFAULT_DEPTH)),
          order: Number.isFinite(Number(prompt.injection_order)) ? Number(prompt.injection_order) : DEFAULT_INJECTION_ORDER,
          role: normalizeRole(prompt.role),
          content: String(substitute(prompt.content || '') || ''),
        });
      }
    }

    const pushMessage = (role, content) => {
      const text = String(content === undefined || content === null ? '' : content);
      if (!text.trim()) return;
      chain.push({ role: normalizeRole(role), content: text });
    };

    for (const entry of enabledEntries) {
      const item = entry.item;
      const prompt = entry.prompt;
      if (Number(prompt.injection_position) === 1) continue; // 已在深度组里

      const identifier = item.identifier;
      if (identifier === 'chatHistory') {
        const hist = [];
        for (const msg of history) {
          if (!msg || typeof msg !== 'object') continue;
          const role = normalizeRole(msg.role);
          const content = String(msg.content === undefined || msg.content === null ? '' : msg.content);
          if (!content.trim()) continue;
          hist.push({ role, content });
        }
        const depthItems = [];
        for (const d of (lore && Array.isArray(lore.atDepth) ? lore.atDepth : [])) {
          depthItems.push({
            depth: Math.max(0, Math.trunc(Number(d && d.depth) || 0)),
            order: Number.isFinite(Number(d && d.order)) ? Number(d.order) : DEFAULT_INJECTION_ORDER,
            role: normalizeRole(d && d.role),
            content: String((d && d.content) || ''),
          });
        }
        for (const ext of extensionPrompts) {
          if (!ext || typeof ext !== 'object') continue;
          const value = substitute(ext.value !== undefined ? ext.value : (ext.content || ''));
          if (!String(value || '').trim()) continue;
          depthItems.push({
            depth: Math.max(0, Math.trunc(Number(ext.depth) || DEFAULT_DEPTH)),
            order: Number.isFinite(Number(ext.order)) ? Number(ext.order) : DEFAULT_INJECTION_ORDER,
            role: normalizeRole(ext.role),
            content: String(value),
          });
        }
        for (const d of depthGroup) depthItems.push(d);
        depthItems.sort((a, b) => (b.depth - a.depth) || (b.order - a.order));
        for (const item2 of depthItems) {
          if (!String(item2.content || '').trim()) continue;
          const insertAt = Math.max(0, hist.length - item2.depth);
          hist.splice(insertAt, 0, { role: item2.role, content: item2.content });
        }
        for (const m of hist) chain.push(m);
        continue;
      }

      if (identifier === 'worldInfoBefore') {
        pushMessage('system', (lore && Array.isArray(lore.beforeChar) ? lore.beforeChar.join('\n') : '') || '');
      } else if (identifier === 'worldInfoAfter') {
        pushMessage('system', (lore && Array.isArray(lore.afterChar) ? lore.afterChar.join('\n') : '') || '');
      } else if (identifier === 'personaDescription') {
        pushMessage('system', substitute(userPersona));
      } else if (identifier === 'charDescription') {
        pushMessage('system', substitute(cardData.description || ''));
      } else if (identifier === 'charPersonality') {
        pushMessage('system', substitute(cardData.personality || ''));
      } else if (identifier === 'scenario') {
        pushMessage('system', substitute(cardData.scenario || ''));
      } else if (identifier === 'dialogueExamples') {
        pushMessage('system', substitute(cardData.mes_example || ''));
      } else if (identifier === 'jailbreak' || identifier === 'post_history_instructions') {
        const own = String(prompt.content || '').trim();
        pushMessage(prompt.role || 'system', substitute(own || cardData.post_history_instructions || ''));
      } else {
        const own = String(prompt.content || '');
        if (own.trim()) pushMessage(prompt.role, substitute(own));
      }
    }

    const samplingParams = {};
    for (const key of SAMPLING_KEYS) {
      const val = numOrNull(preset[key]);
      if (val !== null) samplingParams[key] = val;
    }

    return { messages: chain, samplingParams };
  }

  /**
   * 提取预设里内嵌的正则脚本（社区预设常把 regex_scripts 塞在 extensions 里）。
   * 依次看 raw.extensions → extensions → raw → 顶层，取第一个非空数组。
   */
  function extractPresetRegexScripts(preset) {
    if (!preset || typeof preset !== 'object') return [];
    const raw = (preset.raw && typeof preset.raw === 'object') ? preset.raw : {};
    const candidates = [
      raw.extensions && raw.extensions.regex_scripts,
      preset.extensions && preset.extensions.regex_scripts,
      raw.regex_scripts,
      preset.regex_scripts,
    ];
    for (const list of candidates) {
      if (Array.isArray(list) && list.length > 0) return list;
    }
    return [];
  }

  /**
   * 三层正则合并（展示层用）：全局剧场正则 → 预设内嵌正则 → 角色卡正则。
   * 只影响渲染，绝不写回消息正文与发给模型的历史。
   */
  function mergeRegexScripts(globalList, preset, cardList) {
    const globalScripts = Array.isArray(globalList) ? globalList : [];
    const cardScripts = Array.isArray(cardList) ? cardList : [];
    return globalScripts
      .concat(extractPresetRegexScripts(preset))
      .concat(cardScripts);
  }

  /**
   * 导入预设时用文件名补 name：酒馆预设 JSON 通常没有 name 字段，
   * 不补的话一堆预设全显示成「导入预设」。
   */
  function applyImportFileName(preset, fileName) {
    const target = (preset && typeof preset === 'object') ? preset : {};
    const base = String(fileName || '')
      .replace(/\.(json|txt)$/i, '')
      .replace(/[\\/]+/g, ' ')
      .trim();
    const current = String(target.name || '').trim();
    if (!current && base) target.name = base.slice(0, 120);
    return target;
  }

  return {
    SAMPLING_KEYS,
    MARKER_LABEL_MAP,
    markerLabel,
    presetPromptTitle,
    parseSillyTavernPreset,
    coercePreset,
    resolvePromptOrder,
    buildMessagesWithPreset,
    extractPresetRegexScripts,
    mergeRegexScripts,
    applyImportFileName,
  };
});
