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
  const SAMPLING_KEYS = [
    'temperature', 'top_p', 'top_k', 'min_p',
    'repetition_penalty', 'frequency_penalty', 'presence_penalty',
    'seed', 'max_tokens',
  ];

  function normalizeStopStrings(raw) {
    if (Array.isArray(raw)) {
      const cleaned = raw.map((s) => String(s == null ? '' : s).trim()).filter(Boolean);
      return cleaned.length ? cleaned.slice(0, 16) : null;
    }
    if (typeof raw === 'string' && raw.trim()) {
      const parts = raw.split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean);
      return parts.length ? parts.slice(0, 16) : null;
    }
    return null;
  }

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

  function injectionDepth(raw) {
    const n = typeof raw === 'string' ? numOrNull(raw.trim()) : numOrNull(raw);
    return n === null ? DEFAULT_DEPTH : Math.max(0, Math.trunc(n));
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
  function isFlatOrder(raw) {
    return Array.isArray(raw) && raw.length > 0 && raw.every((item) =>
      item && typeof item === 'object' && !Array.isArray(item)
      && item.character_id === undefined && item.order === undefined
      && (item.identifier || item.id));
  }

  /** 取某作用域的提示词顺序。options.cardId 为 Veyra 卡片 id；不传则取默认顺序。 */
  function resolvePromptOrder(preset, options) {
    const raw = Array.isArray(preset && preset.prompt_order) ? preset.prompt_order : [];
    const cardId = options && options.cardId !== undefined && options.cardId !== null
      ? String(options.cardId) : '';
    if (!raw.length) {
      const prompts = Array.isArray(preset && preset.prompts) ? preset.prompts : [];
      return prompts
        .filter((p) => p && (p.identifier || p.id))
        .map((p) => ({ identifier: String(p.identifier || p.id), enabled: p.enabled !== false }));
    }
    if (isFlatOrder(raw)) return normalizeOrderList(raw);
    if (cardId) {
      const exact = raw.find((item) => item && typeof item === 'object' && !Array.isArray(item)
        && item.character_id !== undefined && String(item.character_id) === cardId);
      if (exact) return normalizeOrderList(Array.isArray(exact.order) ? exact.order : []);
    }
    let picked = null;
    for (const item of raw) {
      if (item && typeof item === 'object' && !Array.isArray(item) && Number(item.character_id) === 100001) {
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

  /**
   * 写入指定作用域的顺序，返回新的 prompt_order 数组。
   * 默认作用域保持旧的扁平数组；存在角色专属覆盖时使用酒馆的 {character_id, order} 结构。
   */
  function setPromptOrderForScope(preset, order, options) {
    const normalized = normalizeOrderList(order);
    const cardId = options && options.cardId !== undefined && options.cardId !== null
      ? String(options.cardId) : '';
    const raw = Array.isArray(preset && preset.prompt_order) ? preset.prompt_order : [];
    const flat = raw.length === 0 || isFlatOrder(raw);
    if (!cardId) {
      // 默认作用域且没有其它角色专属项时保持旧格式。
      if (flat) return normalized;
      let found = false;
      const scoped = raw.map((item) => {
        if (!item || typeof item !== 'object' || Array.isArray(item)) return item;
        const isDefault = String(item.character_id) === '100001' || item.character_id === undefined;
        if (!found && isDefault) {
          found = true;
          return Object.assign({}, item, { character_id: 100001, order: normalized });
        }
        return item;
      });
      if (!found) scoped.unshift({ character_id: 100001, order: normalized });
      return scoped;
    }
    const scoped = flat
      ? [{ character_id: 100001, order: normalizeOrderList(raw) }]
      : raw.slice();
    const idx = scoped.findIndex((item) => item && typeof item === 'object' && !Array.isArray(item)
      && item.character_id !== undefined && String(item.character_id) === cardId);
    if (idx >= 0) {
      scoped[idx] = Object.assign({}, scoped[idx], { character_id: cardId, order: normalized });
    } else {
      scoped.push({ character_id: cardId, order: normalized });
    }
    return scoped;
  }

  /** 删除某张卡片的专属顺序（用于重置为默认）。 */
  function removePromptOrderForScope(preset, cardId) {
    const raw = Array.isArray(preset && preset.prompt_order) ? preset.prompt_order : [];
    const id = cardId === undefined || cardId === null ? '' : String(cardId);
    if (!id || isFlatOrder(raw)) return raw.slice();
    return raw.filter((item) => !(item && typeof item === 'object' && !Array.isArray(item)
      && item.character_id !== undefined && String(item.character_id) === id));
  }

  function hasPromptOrderForScope(preset, cardId) {
    const raw = Array.isArray(preset && preset.prompt_order) ? preset.prompt_order : [];
    const id = cardId === undefined || cardId === null ? '' : String(cardId);
    if (!id || isFlatOrder(raw)) return false;
    return raw.some((item) => item && typeof item === 'object' && !Array.isArray(item)
      && item.character_id !== undefined && String(item.character_id) === id);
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
    const pickRawText = (key) => (typeof source[key] === 'string' ? source[key] : '');

    return {
      id: String(raw.id || ''),
      name: String(raw.name || unwrapped.name || fallbackName || '导入预设').trim().slice(0, 120) || '导入预设',
      temperature: numOrNull(source.temperature),
      top_p: numOrNull(source.top_p),
      top_k: numOrNull(source.top_k),
      min_p: numOrNull(source.min_p),
      repetition_penalty: numOrNull(source.repetition_penalty),
      frequency_penalty: numOrNull(source.frequency_penalty),
      presence_penalty: numOrNull(source.presence_penalty),
      seed: numOrNull(source.seed),
      stop_strings: normalizeStopStrings(source.stop_strings ?? source.stop ?? source.custom_stopping_strings),
      max_tokens: numOrNull(maxTokensRaw),
      max_context: numOrNull(maxContextRaw),
      impersonation_prompt: pickRawText('impersonation_prompt'),
      assistant_impersonation: pickRawText('assistant_impersonation'),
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
      (item) => item && typeof item === 'object' && item.identifier && item.character_id === undefined
    ) && Array.isArray(raw.prompts) && ('id' in raw || 'updated_at' in raw);
    const parsed = parseSillyTavernPreset(raw, fallbackName);
    if (looksOwn) {
      const innerRaw = (raw.raw && typeof raw.raw === 'object') ? unwrapPreset(raw.raw).source : {};
      const ownText = (key) => {
        if (typeof raw[key] === 'string') return raw[key];
        return typeof innerRaw[key] === 'string' ? innerRaw[key] : '';
      };
      return {
        id: String(raw.id || ''),
        name: String(raw.name || fallbackName || '导入预设').slice(0, 120),
        temperature: numOrNull(raw.temperature),
        top_p: numOrNull(raw.top_p),
        top_k: numOrNull(raw.top_k),
        min_p: numOrNull(raw.min_p),
        repetition_penalty: numOrNull(raw.repetition_penalty),
        frequency_penalty: numOrNull(raw.frequency_penalty),
        presence_penalty: numOrNull(raw.presence_penalty),
        seed: numOrNull(raw.seed),
        stop_strings: normalizeStopStrings(raw.stop_strings ?? raw.stop ?? raw.custom_stopping_strings),
        max_tokens: numOrNull(raw.max_tokens),
        max_context: numOrNull(raw.max_context),
        impersonation_prompt: ownText('impersonation_prompt'),
        assistant_impersonation: ownText('assistant_impersonation'),
        prompts: Array.isArray(raw.prompts) ? raw.prompts : [],
        prompt_order: Array.isArray(raw.prompt_order) ? raw.prompt_order : [],
        raw: (raw.raw && typeof raw.raw === 'object') ? raw.raw : {},
      };
    }
    return parsed;
  }

  // Chat Completion 的示例使用命名 system 消息。同一说话人连续出现时只去掉首次前缀。
  function exampleBlocks(value, userName, charName) {
    const groups = [];
    for (const block of String(value || '').replace(/\r/g, '').split(/<START>/i)) {
      const text = block.trim();
      if (!text) continue;
      const turns = [];
      let speaker = null;
      let lines = [];
      function flush() {
        if (!speaker) return;
        const content = lines.join('\n').replace(speaker.prefix, '').trim();
        if (content) turns.push({ name: speaker.name, content });
        lines = [];
      }
      for (const line of text.split('\n')) {
        const next = line.startsWith(`${userName}:`) ? { prefix: `${userName}:`, name: 'example_user' }
          : line.startsWith(`${charName}:`) ? { prefix: `${charName}:`, name: 'example_assistant' } : null;
        if (next && next.name !== speaker?.name) {
          flush();
          speaker = next;
        }
        lines.push(line);
      }
      flush();
      // 兼容已有卡片与世界书中的非对话说明，不给纯文本伪造说话人。
      if (!speaker) turns.push({ content: text });
      if (turns.length) groups.push(turns);
    }
    return groups;
  }

  /**
   * 按预设的提示词顺序拼装 messages。
   * 覆盖全部标准 marker；chatHistory 处展开剧场历史，并把「世界书 atDepth + 扩展注入 + 预设深度插入」
   * 三类深度条目合并后按 depth 插进历史。
   */
  function isValidMessageName(name) {
    return typeof name === 'string' && /^[a-zA-Z0-9_]{1,64}$/.test(name);
  }

  function sanitizeMessageName(name) {
    return String(name || '').replace(/[^a-zA-Z0-9_]/g, '_').slice(0, 64);
  }

  /**
   * 酒馆 squash_system_messages 的数组版：合并相邻、无 name 的 system 消息，跳过空 system。
   * 调用方应先做预算裁剪再压合，且不要把返回对象误当成带原始标识符的 Prompt。
   */
  function squashSystemMessages(messages, preset) {
    const raw = preset && preset.raw && typeof preset.raw === 'object' ? unwrapPreset(preset.raw).source : (preset || {});
    if (raw.squash_system_messages !== true) return Array.isArray(messages) ? messages.slice() : [];
    const out = [];
    let previous = null;
    const excluded = new WeakSet();
    for (const msg of Array.isArray(messages) ? messages : []) {
      if (!msg || typeof msg !== 'object') continue;
      const type = msg.identifier || msg.__thIdentifier || msg.type || msg.preset_marker;
      const isSystem = msg.role === 'system';
      const excludedHere = ['newMainChat', 'newChat', 'groupNudge'].includes(type) || (msg.name && String(msg.name).startsWith('example_'));
      if (isSystem && !String(msg.content || '') && !msg.name) continue;
      if (isSystem && !msg.name && !excludedHere && previous && previous.role === 'system' && !previous.name && !excluded.has(previous)) {
        previous.content = `${previous.content}\n${msg.content}`;
      } else {
        const copy = { ...msg };
        out.push(copy);
        previous = copy;
        if (excludedHere) excluded.add(copy);
      }
      if (!isSystem || msg.name || excludedHere) previous = out[out.length - 1];
    }
    return out;
  }

  function buildMessagesWithPreset(options) {
    const opts = options || {};
    const preset = (opts.preset && typeof opts.preset === 'object') ? opts.preset : {};
    const card = (opts.card && typeof opts.card === 'object') ? opts.card : {};
    const cardData = (card.data && typeof card.data === 'object') ? card.data : card;
    const history = Array.isArray(opts.historyMessages) ? opts.historyMessages : [];
    const userPersona = String(opts.userPersona || '');
    const lore = (opts.lorebookResult && typeof opts.lorebookResult === 'object') ? opts.lorebookResult : null;
    const extensionPrompts = Array.isArray(opts.extensionPrompts) ? opts.extensionPrompts : [];
    const userName = String(opts.userName || opts.settings?.user_name || '你');
    const charName = String(opts.charName || cardData.name || '角色');
    const substitute = typeof opts.substituteParams === 'function' ? opts.substituteParams : (s) => String(s || '')
      .replace(/\{\{\s*user\s*\}\}/gi, () => userName).replace(/\{\{\s*char\s*\}\}/gi, () => charName)
      .replace(/\{\{\s*(personality|scenario)\s*\}\}/gi, (_, field) => cardData[field.toLowerCase()] || '');
    const rawFormat = unwrapPreset(preset.raw || preset).source;
    const format = key => String(preset[key] ?? rawFormat[key] ?? '');
    const cardField = field => cardData[field] ? substitute(format(`${field}_format`) || cardData[field]) : '';
    const worldInfo = entries => {
      const text = Array.isArray(entries) ? entries.join('\n') : '';
      const wrapper = format('wi_format');
      if (!text || !wrapper.trim()) return text;
      // 世界书正文已经由激活管线展开；只处理模板宏，避免重复执行变量宏。
      return String(substitute(wrapper)).replace(/\{0\}/g, () => text);
    };

    const prompts = Array.isArray(preset.prompts) ? preset.prompts : [];
    const promptMap = new Map();
    for (const p of prompts) {
      if (!p || typeof p !== 'object') continue;
      const identifier = String(p.identifier || p.id || '').trim();
      if (identifier) promptMap.set(identifier, p);
    }

    const settings = opts.settings || {};
    const order = resolvePromptOrder(preset, { cardId: opts.cardId || (card && card.id) || settings.cardId || '' });
    const depthGroup = [];
    const chain = [];
    let activeIdentifier = '';
    let continuedMessage = null;

    // 第一遍：先把所有深度插入（injection_position === 1）收齐，
    // 因为它们的顺序位置可能排在 chatHistory 之后，但插入动作必须在展开历史时完成。
    const resolveContent = (prompt) => {
      const own = String(prompt.content || '');
      const main = prompt.identifier === 'main';
      const post = ['jailbreak', 'post_history_instructions'].includes(prompt.identifier);
      const override = main && settings.prefer_character_prompt !== false ? cardData.system_prompt
        : post && settings.prefer_character_jailbreak !== false ? cardData.post_history_instructions : '';
      if (prompt.forbid_overrides === true || !String(override || '').trim()) return own;
      return String(override).replace(/\{\{\s*original\s*\}\}/gi, () => own);
    };
    const enabledEntries = [];
    const generationType = String(opts.generationType || 'normal').trim().toLowerCase();
    const capabilities = opts.capabilities || settings.capabilities || {};
    const sourceName = String(settings.chat_completion_source || '').toLowerCase();
    const claudePrefill = sourceName === 'claude';
    const supportsContinuePrefill = capabilities.continuePrefill ?? claudePrefill;
    const supportsAssistantPrefill = capabilities.assistantPrefill ?? claudePrefill;
    const namesBehavior = Number(settings.names_behavior ?? format('names_behavior'));
    const shouldContinue = generationType === 'continue' && history.at(-1)?.role === 'assistant';
    const continuePrefill = shouldContinue && (preset.continue_prefill ?? rawFormat.continue_prefill) === true && supportsContinuePrefill;
    const continueNudge = shouldContinue && !continuePrefill ? format('continue_nudge_prompt') : '';
    const sendIfEmpty = format('send_if_empty');
    const prefill = supportsAssistantPrefill ? format('assistant_prefill') : '';
    const nameInCompletion = namesBehavior === 1;
    const groupMode = Boolean(opts.isGroup || opts.isSendAs);
    for (const item of order) {
      const prompt = promptMap.get(item.identifier);
      if (!prompt) continue;
      const enabled = item.enabled !== undefined ? item.enabled : (prompt.enabled !== false);
      const triggers = prompt.injection_trigger;
      if (enabled === false || (Array.isArray(triggers) && triggers.length && !triggers.includes(generationType))) {
        opts.skipped?.push({ identifier: item.identifier, reason: enabled === false ? '禁用' : `不适用 ${generationType}` });
        continue;
      }
      enabledEntries.push({ item, prompt });
      if (Number(prompt.injection_position) === 1) {
        depthGroup.push({
          depth: injectionDepth(prompt.injection_depth),
          order: Number.isFinite(Number(prompt.injection_order)) ? Number(prompt.injection_order) : DEFAULT_INJECTION_ORDER,
          role: normalizeRole(prompt.role),
          content: String(substitute(resolveContent(prompt)) || ''),
        });
      }
    }

    const pinExamples = (opts.settings && opts.settings.pin_examples === true)
      || preset.pin_examples === true || rawFormat.pin_examples === true;
    if (pinExamples) {
      const chatIdx = enabledEntries.findIndex(({ item }) => item.identifier === 'chatHistory');
      const exIdx = enabledEntries.findIndex(({ item }) => item.identifier === 'dialogueExamples' || item.identifier === 'dialogExamples');
      if (chatIdx >= 0 && exIdx > chatIdx) {
        const [examples] = enabledEntries.splice(exIdx, 1);
        enabledEntries.splice(chatIdx, 0, examples);
      }
    }

    const mark = opts.markSource || (message => message);
    if (opts.diagnostics && !enabledEntries.some(({ item, prompt }) => item.identifier === 'chatHistory' && Number(prompt.injection_position) !== 1)) {
      opts.diagnostics.push('预设未启用 chatHistory，聊天历史和深度注入不会发送。');
    }
    const pushMessage = (role, content, type, group, name, identifier) => {
      const text = String(content === undefined || content === null ? '' : content);
      if (!text.trim()) return;
      const msg = { role: normalizeRole(role), content: text };
      if (name) msg.name = name;
      Object.defineProperty(msg, '__thIdentifier', { value: identifier || activeIdentifier, configurable: true });
      chain.push(type ? mark(msg, type, group) : msg);
    };
    let exampleGroup = 0;

    for (const entry of enabledEntries) {
      const item = entry.item;
      const prompt = entry.prompt;
      if (Number(prompt.injection_position) === 1) continue; // 已在深度组里

      const identifier = item.identifier;
      activeIdentifier = identifier;
      if (identifier === 'chatHistory') {
        let hist = [];
        for (const msg of history) {
          if (!msg || typeof msg !== 'object') continue;
          let role = normalizeRole(msg.role);
          // NONE 仅省略名字，仍发送历史正文。
          let content = String(msg.content === undefined || msg.content === null ? '' : msg.content);
          if (!content.trim()) continue;
          const name = String(msg.name || (role === 'user' ? userName : role === 'assistant' ? charName : ''));
          const narrator = msg.extra?.type === 'narrator' || msg.type === 'narrator';
          if (narrator) role = 'system';
          if (name && !narrator && (namesBehavior === 2 || (namesBehavior === 0 && name !== userName && (groupMode || msg.force_avatar)))) {
            content = `${name}: ${content}`;
          }
          const item = mark({ role, content }, 'history');
          if (name && nameInCompletion) item.name = isValidMessageName(name) ? name : sanitizeMessageName(name);
          hist.push(item);
        }
        if (shouldContinue && hist.at(-1)?.role === 'assistant') continuedMessage = hist.pop();
        const depthItems = [];
        for (const d of (lore && Array.isArray(lore.atDepth) ? lore.atDepth : [])) {
          depthItems.push({
            depth: Math.max(0, Math.trunc(Number(d && d.depth) || 0)),
            order: Number.isFinite(Number(d && d.order)) ? Number(d.order) : DEFAULT_INJECTION_ORDER,
            role: normalizeRole(d && d.role),
            content: String((d && d.content) || ''),
            section: 'lorebook',
          });
        }
        for (const ext of extensionPrompts) {
          if (!ext || typeof ext !== 'object') continue;
          const value = substitute(ext.value !== undefined ? ext.value : (ext.content || ''));
          if (!String(value || '').trim()) continue;
          depthItems.push({
            depth: injectionDepth(ext.depth),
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
          const injectedMsg = { role: item2.role, content: item2.content };
          if (item2.section) Object.defineProperty(injectedMsg, '__thSection', { value: item2.section, configurable: true });
          hist.splice(insertAt, 0, injectedMsg);
        }
        pushMessage('system', substitute(format('new_chat_prompt')), undefined, undefined, undefined, 'newMainChat');
        for (const m of hist) chain.push(m);
        if (continuedMessage && continueNudge) {
          const template = continueNudge.replace(/{{\s*lastChatMessage\s*}}/gi, '[[VEYRA_LAST_CHAT_MESSAGE]]');
          const nudge = substitute(template).replaceAll('[[VEYRA_LAST_CHAT_MESSAGE]]', () => String(opts.cyclePrompt || continuedMessage.content).trim());
          pushMessage('system', nudge);
        }
        if (!continuePrefill && sendIfEmpty && history.at(-1)?.role === 'assistant' && opts.canAfford?.({ role: 'user', content: sendIfEmpty }) !== false) {
          pushMessage('user', substitute(sendIfEmpty), 'optional');
        }
        if (continuedMessage) {
          if (continuePrefill && prefill.trim()) continuedMessage.content = `${substitute(prefill)}\n\n${continuedMessage.content}`;
          chain.push(continuedMessage);
        } else if (generationType !== 'quiet' && prefill.trim()) {
          pushMessage('assistant', substitute(prefill));
        }
        continue;
      }

      if (identifier === 'worldInfoBefore') {
        pushMessage('system', worldInfo(lore?.beforeChar));
      } else if (identifier === 'worldInfoAfter') {
        pushMessage('system', worldInfo(lore?.afterChar));
      } else if (identifier === 'personaDescription') {
        pushMessage('system', substitute(userPersona));
      } else if (identifier === 'charDescription') {
        pushMessage('system', substitute(cardData.description || ''));
      } else if (identifier === 'charPersonality') {
        pushMessage('system', cardField('personality'));
      } else if (identifier === 'scenario') {
        pushMessage('system', cardField('scenario'));
      } else if (identifier === 'dialogueExamples' || identifier === 'dialogExamples') {
        const examples = [...(lore?.emBefore || []), substitute(cardData.mes_example || ''), ...(lore?.emAfter || [])];
        let separator;
        for (const value of examples) {
          for (const turns of exampleBlocks(value, userName, charName)) {
            if (turns[0].name) {
              separator ??= substitute(format('new_example_chat_prompt'));
              pushMessage('system', separator, 'example', exampleGroup);
            }
            for (const turn of turns) pushMessage('system', turn.content, 'example', exampleGroup, turn.name);
            exampleGroup++;
          }
        }
      } else {
        const own = resolveContent(prompt);
        if (own.trim()) pushMessage(prompt.role, substitute(own));
      }
    }

    return { messages: chain, samplingParams: presetSampling(preset) };
  }

  function presetSampling(preset) {
    const samplingParams = {};
    for (const key of SAMPLING_KEYS) {
      const val = numOrNull(preset[key]);
      if (val !== null) samplingParams[key] = val;
    }
    const rawRoot = (preset.raw && typeof preset.raw === 'object') ? preset.raw : preset;
    if (samplingParams.max_tokens === undefined) {
      const oaiMax = numOrNull(rawRoot.openai_max_tokens);
      if (oaiMax !== null) samplingParams.max_tokens = oaiMax;
    }
    if (typeof rawRoot.reasoning_effort === 'string' && rawRoot.reasoning_effort.trim()) {
      samplingParams.reasoning_effort = rawRoot.reasoning_effort.trim();
    }
    const stops = normalizeStopStrings(
      preset.stop_strings ?? preset.stop ?? rawRoot.stop_strings ?? rawRoot.stop ?? rawRoot.custom_stopping_strings
    );
    if (stops && stops.length) {
      samplingParams.stop_strings = stops;
    }

    return samplingParams;
  }

  /** 提取预设内嵌的 SPreset 扩展配置（向下解包嵌套 raw，最多 5 层）。 */
  function extractSPreset(preset) {
    if (!preset || typeof preset !== 'object') return null;
    let cur = preset;
    for (let depth = 0; depth < 6 && cur && typeof cur === 'object'; depth += 1) {
      const sp = cur.extensions && cur.extensions.SPreset;
      if (sp && typeof sp === 'object') return sp;
      cur = (cur.raw && typeof cur.raw === 'object' && cur.raw !== cur) ? cur.raw : null;
    }
    return null;
  }

  function compileScriptFn(code) {
    const src = String(code || '').trim().replace(/;+\s*$/, '');
    if (!src) return null;
    try {
      // eslint-disable-next-line no-new-func
      const fn = new Function(`return (${src});`)();
      return typeof fn === 'function' ? fn : null;
    } catch (_) {
      return null;
    }
  }

  function buildToolBindings(sp) {
    const bindings = sp && sp.ToolBindings;
    if (!bindings || typeof bindings !== 'object') return [];
    const out = [];
    for (const key of Object.keys(bindings)) {
      const item = bindings[key];
      if (!item || typeof item !== 'object' || item.enabled !== true) continue;
      let def = null;
      if (item.form && typeof item.form === 'object' && item.form.name) {
        const props = {};
        const req = [];
        const params = Array.isArray(item.form.parameters) ? item.form.parameters : [];
        for (const p of params) {
          if (!p || !p.name) continue;
          props[p.name] = {
            type: String(p.type || 'string'),
            description: String(p.description || ''),
          };
          if (p.required) req.push(p.name);
        }
        def = {
          name: String(item.form.name),
          description: String(item.form.description || ''),
          parameters: { type: 'object', properties: props, required: req },
        };
      } else if (typeof item.code === 'string' && item.code.trim()) {
        try {
          // eslint-disable-next-line no-new-func
          def = new Function(item.code)();
        } catch (_) {
          def = null;
        }
      }
      if (def && def.name) {
        out.push({
          type: 'function',
          function: {
            name: String(def.name),
            description: String(def.description || ''),
            parameters: (def.parameters && typeof def.parameters === 'object')
              ? def.parameters
              : { type: 'object', properties: {} },
          },
        });
      }
    }
    return out;
  }

  function applyChatSquash(messages, sq, substituteParams) {
    if (!sq || sq.enabled !== true || !Array.isArray(messages) || !messages.length) return messages;
    const sub = typeof substituteParams === 'function' ? substituteParams : (s) => String(s || '');
    const condTag = sq.conditional_enabled && typeof sq.conditional_tag === 'string' ? sq.conditional_tag : '';
    if (condTag) {
      const hasTag = messages.some((m) => String((m && m.content) || '').indexOf(condTag) !== -1);
      if (!hasTag) return messages;
    }

    const userPrefix = sub(sq.user_prefix || '');
    const userSuffix = sub(sq.user_suffix || '');
    const charPrefix = sub(sq.char_prefix || '');
    const charSuffix = sub(sq.char_suffix || '');
    const sysPrefix = sub(sq.prefix_system || '');
    const sysSuffix = sub(sq.suffix_system || '');
    const sepTag = sq.enable_squashed_separator && typeof sq.squashed_separator_string === 'string'
      ? sq.squashed_separator_string
      : '';

    const parts = [];
    for (const msg of messages) {
      if (!msg || typeof msg !== 'object') continue;
      let text = String(msg.content || '');
      if (condTag) text = text.split(condTag).join('');
      if (sepTag) text = text.split(sepTag).join('');
      if (!text.trim()) continue;
      const role = normalizeRole(msg.role);
      if (role === 'user') {
        text = `${userPrefix}${text}${userSuffix}`;
      } else if (role === 'assistant') {
        text = `${charPrefix}${text}${charSuffix}`;
      } else {
        text = `${sysPrefix}${text}${sysSuffix}`;
      }
      parts.push(text);
    }

    let squashed = parts.join('\n');
    if (sq.squashed_post_script_enable && sq.squashed_post_script) {
      const postFn = compileScriptFn(sq.squashed_post_script);
      if (postFn) {
        try {
          const res = postFn(squashed);
          if (typeof res === 'string') squashed = res;
        } catch (_) { /* 容错保留原文 */ }
      }
    }

    return [{ role: normalizeRole(sq.role || 'system'), content: squashed }];
  }

  /**
   * 执行酒馆预设内嵌的 SPreset 请求管线：
   * ChatSquash 消息压合 → ToolBindings 虚拟格式化工具注入 → FinalRequestProcessing 请求改写。
   * 仅作用于角色扮演格式控制，绝不注入任何现实工具执行能力。
   */
  function applySPresetRequest(preset, request, options) {
    const req = request && typeof request === 'object' ? request : {};
    const sp = extractSPreset(preset);
    if (!sp) return req;
    const opts = options || {};
    const substitute = typeof opts.substituteParams === 'function'
      ? opts.substituteParams
      : (s) => String(s || '');

    let messages = Array.isArray(req.messages) ? req.messages.slice() : [];
    const sampling = Object.assign({}, req.sampling || {});

    if (sp.ChatSquash && sp.ChatSquash.enabled) {
      messages = applyChatSquash(messages, sp.ChatSquash, substitute);
    }

    const boundTools = buildToolBindings(sp);
    let workingReq = Object.assign({}, sampling, { messages });
    if (boundTools.length) {
      workingReq.tools = boundTools;
    }

    const frp = sp.FinalRequestProcessing;
    if (frp && frp.enabled && typeof frp.script === 'string' && frp.script.trim()) {
      const frpFn = compileScriptFn(frp.script);
      if (frpFn) {
        try {
          const next = frpFn({ request: workingReq });
          if (next && typeof next === 'object') {
            workingReq = next;
          }
        } catch (_) { /* 脚本异常时保留压合前/后请求，不阻断对话 */ }
      }
    }

    const finalMessages = Array.isArray(workingReq.messages) ? workingReq.messages : messages;
    const finalSampling = Object.assign({}, sampling);
    if (Array.isArray(workingReq.tools) && workingReq.tools.length) {
      finalSampling.tools = workingReq.tools;
    }
    if (workingReq.tool_choice !== undefined) {
      finalSampling.tool_choice = workingReq.tool_choice;
    }
    if (workingReq.reasoning_effort !== undefined) {
      finalSampling.reasoning_effort = workingReq.reasoning_effort;
    }
    return { messages: finalMessages, sampling: finalSampling };
  }

  /**
   * 为 SPreset 的 OutputPreprocessing.toolCallFormatter 创建流式工具调用组装器。
   * 将模型返回的 delta.tool_calls 实时拼接成可读剧场正文（如 <think_nya>/<game>/<options>）。
   */
  function createSPresetToolCallFormatter(preset) {
    const sp = extractSPreset(preset);
    const op = sp && sp.OutputPreprocessing;
    const tcf = op && op.toolCallFormatter;
    if (!op || !op.enabled || !tcf || !tcf.enabled || !tcf.script) return null;
    const fn = compileScriptFn(tcf.script);
    if (!fn) return null;

    const callMap = new Map();
    const toCalls = () => Array.from(callMap.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([, item]) => ({
        id: item.id,
        name: item.name,
        arguments: item.arguments,
      }));

    return {
      hasCalls: () => callMap.size > 0,
      pushDelta(deltaToolCalls) {
        if (!Array.isArray(deltaToolCalls)) return;
        for (let i = 0; i < deltaToolCalls.length; i += 1) {
          const tc = deltaToolCalls[i];
          if (!tc || typeof tc !== 'object') continue;
          const idx = Number.isFinite(Number(tc.index)) ? Number(tc.index) : i;
          let slot = callMap.get(idx);
          if (!slot) {
            slot = { id: '', name: '', arguments: '' };
            callMap.set(idx, slot);
          }
          if (typeof tc.id === 'string' && tc.id) slot.id = tc.id;
          const fnObj = tc.function && typeof tc.function === 'object' ? tc.function : tc;
          if (typeof fnObj.name === 'string' && fnObj.name) slot.name += fnObj.name;
          if (typeof fnObj.arguments === 'string' && fnObj.arguments) slot.arguments += fnObj.arguments;
        }
      },
      format(defaultText) {
        const calls = toCalls();
        try {
          const out = fn({ calls, defaultText: String(defaultText || '') });
          if (typeof out === 'string' && out.trim()) return out;
        } catch (_) { /* 兜底输出原始工具参数 */ }
        if (defaultText && String(defaultText).trim()) return String(defaultText);
        return calls.map((c) => String(c.arguments || '')).filter(Boolean).join('\n');
      },
    };
  }

  /**
   * 提取预设里内嵌的正则脚本（社区预设常把 regex_scripts 塞在 extensions 里）。
   * 依次看 raw.extensions → extensions → raw → 顶层，取第一个非空数组。
   */
  function extractPresetRegexScripts(preset) {
    if (!preset || typeof preset !== 'object') return [];
    // 兼容历史上 coercePreset 误把 raw 套娃（preset.raw.raw.extensions.regex_scripts）的旧存档：向下解包最多 5 层
    let cur = preset;
    for (let depth = 0; depth < 6 && cur && typeof cur === 'object'; depth += 1) {
      const candidates = [
        cur.extensions && cur.extensions.regex_scripts,
        cur.regex_scripts,
      ];
      for (const list of candidates) {
        if (Array.isArray(list) && list.length > 0) return list;
      }
      cur = (cur.raw && typeof cur.raw === 'object' && cur.raw !== cur) ? cur.raw : null;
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

  /**
   * 解析酒馆 settings.json（或其 power_user/world_info_settings 片段），
   * 只提取 Veyra 剧场有对应语义的设置，返回 saveConfig 可直接合并的 patch。
   */
  function parseSillyTavernSettings(raw) {
    const root = (raw && typeof raw === 'object') ? raw : {};
    const settings = (root.settings && typeof root.settings === 'object' && !root.power_user && !root.world_info_settings)
      ? root.settings : root;
    const wi = (settings.world_info_settings && typeof settings.world_info_settings === 'object')
      ? settings.world_info_settings : settings;
    const power = (settings.power_user && typeof settings.power_user === 'object') ? settings.power_user : {};
    const oai = (settings.oai_settings && typeof settings.oai_settings === 'object') ? settings.oai_settings : {};
    const patch = {};
    const bool = (key, source) => {
      if (source && Object.prototype.hasOwnProperty.call(source, key)) {
        patch[key] = Boolean(source[key]);
      }
    };
    const int = (key, source, low, high) => {
      if (!source || !Object.prototype.hasOwnProperty.call(source, key)) return;
      const n = Math.trunc(Number(source[key]));
      if (Number.isFinite(n)) patch[key] = Math.max(low, Math.min(high, n));
    };
    const hasWorld = Object.prototype.hasOwnProperty.call(wi, 'world_info_budget')
      || Object.prototype.hasOwnProperty.call(wi, 'world_info_recursive')
      || Object.prototype.hasOwnProperty.call(wi, 'world_info_min_activations')
      || Object.prototype.hasOwnProperty.call(wi, 'world_info_budget_cap');
    if (hasWorld) {
      int('world_info_budget', wi, 0, 100);
      int('world_info_budget_cap', wi, 0, 2000000);
      int('world_info_min_activations', wi, 0, 100000);
      int('world_info_min_activations_depth_max', wi, 0, 100000);
      int('world_info_max_recursion_steps', wi, 0, 10000);
      int('world_info_character_strategy', wi, 0, 2);
      bool('world_info_recursive', wi);
      bool('world_info_case_sensitive', wi);
      bool('world_info_match_whole_words', wi);
      bool('world_info_use_group_scoring', wi);
      bool('world_info_include_names', wi);
      bool('world_info_overflow_alert', wi);
      // 酒馆的 world_info_budget 始终是全局百分比；显式导入后开启 Veyra 的全局预算开关。
      patch.world_info_use_global_budget = true;
    }
    if (Object.prototype.hasOwnProperty.call(power, 'pin_examples')) {
      patch.pin_examples = Boolean(power.pin_examples);
    }
    if (Object.prototype.hasOwnProperty.call(power, 'prefer_character_prompt')) {
      patch.prefer_character_prompt = Boolean(power.prefer_character_prompt);
    }
    if (Object.prototype.hasOwnProperty.call(power, 'prefer_character_jailbreak')) {
      patch.prefer_character_jailbreak = Boolean(power.prefer_character_jailbreak);
    }
    // 酒馆默认系统提示（仅在启用且非空时映射，避免清空用户已有的 Veyra 覆盖）。
    if (power.sysprompt && power.sysprompt.enabled !== false
      && typeof power.sysprompt.content === 'string' && power.sysprompt.content.trim()) {
      patch.system_override = power.sysprompt.content.slice(0, 100000);
    }
    const applied = Object.keys(patch).length;
    return { patch, applied, recognized: hasWorld || applied > 0 || Boolean(oai) };
  }

  return {
    SAMPLING_KEYS,
    presetSampling,
    injectionDepth,
    isValidMessageName,
    sanitizeMessageName,
    squashSystemMessages,
    MARKER_LABEL_MAP,
    markerLabel,
    presetPromptTitle,
    parseSillyTavernPreset,
    coercePreset,
    resolvePromptOrder,
    setPromptOrderForScope,
    removePromptOrderForScope,
    hasPromptOrderForScope,
    parseSillyTavernSettings,
    buildMessagesWithPreset,
    extractPresetRegexScripts,
    mergeRegexScripts,
    applyImportFileName,
    extractSPreset,
    applySPresetRequest,
    createSPresetToolCallFormatter,
  };
});
