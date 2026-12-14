// 剧场提示词拼装纯函数（零工具、零伙伴主记忆；PC 与离线手机共用）
// 后期接入 SillyTavern Chat Completion Presets 与 Lorebook 时，只需扩展此纯函数。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.promptPipeline = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_SYSTEM_HEADER =
    '你正在进行纯粹的虚构角色扮演。请完全沉浸在角色设定与当前剧情中，' +
    '遵循角色的性格、语气和背景进行自然演绎，不要跳出角色或提及现实工具。';

  function lookupVarPath(obj, rawPath) {
    if (!obj || typeof obj !== 'object') return undefined;
    const path = String(rawPath || '').trim();
    if (!path) return obj;
    const keys = path.replace(/^\/+/, '').split(/[.\/]+/).filter(Boolean);
    let cur = obj;
    for (const k of keys) {
      if (cur === null || cur === undefined || typeof cur !== 'object' || !(k in cur)) return undefined;
      cur = cur[k];
    }
    return cur;
  }

  function formatVariableValue(val, pretty) {
    if (val === undefined || val === null) return '';
    if (typeof val === 'string') return val;
    if (typeof val === 'number' || typeof val === 'boolean') return String(val);
    try {
      return pretty ? JSON.stringify(val, null, 2) : JSON.stringify(val);
    } catch (_) {
      return String(val);
    }
  }

  function collectSessionVariables(session) {
    const merged = {};
    const chatVars = session && session.chat_metadata && typeof session.chat_metadata.variables === 'object'
      ? session.chat_metadata.variables
      : null;
    if (chatVars) Object.assign(merged, chatVars);
    const msgs = Array.isArray(session && session.messages) ? session.messages : [];
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      const m = msgs[i];
      const mv = (m && m.variables && typeof m.variables === 'object' && Object.keys(m.variables).length)
        ? m.variables
        : (m && m.extra && m.extra.variables && typeof m.extra.variables === 'object' && Object.keys(m.extra.variables).length
          ? m.extra.variables
          : null);
      if (mv) {
        Object.assign(merged, mv);
        break;
      }
    }
    return merged;
  }

  function replaceMacros(text, vars) {
    const raw = String(text || '');
    if (!raw) return '';
    const charName = String((vars && vars.charName) || '角色');
    const userName = String((vars && vars.userName) || '你');
    const personaText = String((vars && vars.personaDescription) || '');
    const msgVars = (vars && vars.messageVariables && typeof vars.messageVariables === 'object')
      ? vars.messageVariables
      : null;
    const lastId = (vars && Number.isFinite(Number(vars.lastMessageId))) ? String(Number(vars.lastMessageId)) : '0';
    const lastUserMessage = String((vars && vars.lastUserMessage) || '');
    const lastCharMessage = String((vars && vars.lastCharMessage) || '');
    const lastMessage = String((vars && vars.lastMessage) || '');
    let out = raw
      // 酒馆注释宏 {{// ...}} 直接剥离，不发给模型
      .replace(/\{\{\/\/[\s\S]*?\}\}/g, '')
      // 酒馆 {{trim}} 宏去除其周围空白与换行
      .replace(/[ \t\r\n]*\{\{\s*trim\s*\}\}[ \t\r\n]*/gi, '')
      .replace(/\{\{\s*char\s*\}\}/gi, () => charName)
      .replace(/\{\{\s*user\s*\}\}/gi, () => userName)
      .replace(/\{\{\s*persona\s*\}\}/gi, () => personaText)
      .replace(/\{\{\s*lastMessageId\s*\}\}/gi, () => lastId)
      .replace(/\{\{\s*lastUserMessage\s*\}\}/gi, () => lastUserMessage)
      .replace(/\{\{\s*lastCharMessage\s*\}\}/gi, () => lastCharMessage)
      .replace(/\{\{\s*lastMessage\s*\}\}/gi, () => lastMessage)
      .replace(/<BOT>/g, () => charName)
      .replace(/<USER>/g, () => userName);
    if (msgVars && out.indexOf('{{') !== -1) {
      out = out
        .replace(/\{\{\s*format_message_variable\s*::\s*([^}]+?)\s*\}\}/gi, (_, p) => formatVariableValue(lookupVarPath(msgVars, p), true))
        .replace(/\{\{\s*(?:get_message_variable|getvar)\s*::\s*([^}]+?)\s*\}\}/gi, (_, p) => formatVariableValue(lookupVarPath(msgVars, p), false));
    }
    return out;
  }

  /** 剥掉 assistant 正文里的 <think> 思考块（落盘保留，发给模型的不带，省 token 防污染）。 */
  function stripThinkBlocks(text) {
    return String(text || '')
      .replace(/<(think|thinking|reasoning)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '')
      .replace(/<(think|thinking|reasoning)\b[^>]*>[\s\S]*$/i, '')
      .trim();
  }

  function activeMessageContent(msg) {
    if (!msg || typeof msg !== 'object') return '';
    if (Array.isArray(msg.swipes) && msg.swipes.length > 0) {
      const idx = Math.max(0, Math.min(msg.swipes.length - 1, Number(msg.swipe_id) || 0));
      return String(msg.swipes[idx] || '');
    }
    return String(msg.content || '');
  }

  /**
   * 统一输入：(card, session, userPersona, preset, lorebooks, settings)
   * 输出：{ messages: Array<{role, content}>, sampling: { model?, temperature, top_p, max_tokens } }
   */
  function buildTheaterRequest(input) {
    const opts = input || {};
    const card = opts.card || {};
    const cardData = (card.data && typeof card.data === 'object') ? card.data : card;
    const session = opts.session || {};
    const settings = opts.settings || {};

    const charName = String(cardData.name || '角色').trim() || '角色';
    const userName = String(
      (opts.userPersona && opts.userPersona.name) || settings.user_name || '你'
    ).trim() || '你';
    const userBio = String(
      (opts.userPersona && opts.userPersona.description) || settings.user_persona || ''
    ).trim();

    const sessionMsgs = Array.isArray(session.messages) ? session.messages : [];
    let lastUserMessage = '';
    let lastCharMessage = '';
    let lastMessage = '';
    for (let i = sessionMsgs.length - 1; i >= 0; i -= 1) {
      const m = sessionMsgs[i];
      if (!m || typeof m !== 'object') continue;
      const txt = activeMessageContent(m);
      if (!txt) continue;
      if (!lastMessage) lastMessage = txt;
      if (!lastUserMessage && m.role === 'user') lastUserMessage = txt;
      if (!lastCharMessage && m.role === 'assistant') lastCharMessage = txt;
      if (lastMessage && lastUserMessage && lastCharMessage) break;
    }
    const vars = {
      charName,
      userName,
      personaDescription: userBio,
      messageVariables: collectSessionVariables(session),
      lastMessageId: Math.max(0, sessionMsgs.length - 1),
      lastUserMessage,
      lastCharMessage,
      lastMessage,
    };

    const macro = (s) => replaceMacros(s, vars).trim();

    // 发给模型前执行的 promptOnly 正则（全局 + 预设 + 角色卡）
    const scope = typeof globalThis !== 'undefined' ? globalThis : null;
    const regexApi = scope && scope.VeyraTheater && (scope.VeyraTheater.regexRenderer || scope.VeyraTheater.regex);
    const presetEngineRef = scope && scope.VeyraTheater && scope.VeyraTheater.preset;
    const promptRegexScripts = Array.isArray(opts.regexScripts)
      ? opts.regexScripts
      : (presetEngineRef && typeof presetEngineRef.mergeRegexScripts === 'function'
        ? presetEngineRef.mergeRegexScripts(
          Array.isArray(settings.regex_scripts) ? settings.regex_scripts : [],
          opts.preset,
          Array.isArray(cardData && cardData.extensions && cardData.extensions.regex_scripts)
            ? cardData.extensions.regex_scripts
            : []
        )
        : []);
    const applyPromptRegex = (text, role, depth) => {
      if (!text || !promptRegexScripts.length || !regexApi || typeof regexApi.applyPromptRegexScripts !== 'function') {
        return text;
      }
      return regexApi.applyPromptRegexScripts(text, promptRegexScripts, {
        role,
        depth,
        charName,
        userName,
      });
    };

    // ── 世界书（Lorebook / World Info）──────────────────────────────────────
    // beforeChar 拼在角色设定之前、afterChar 拼在角色设定之后；atDepth 插进历史对话。
    // 传了 lorebookResult 就直接用（上层算一次给多处用），否则用世界书引擎现算。
    const books = Array.isArray(opts.lorebooks) ? opts.lorebooks : [];
    const cardBook = cardData && cardData.character_book && typeof cardData.character_book === 'object'
      ? cardData.character_book
      : null;
    const hasCardBook = Boolean(cardBook && Array.isArray(cardBook.entries) && cardBook.entries.length);
    let lore = (opts.lorebookResult && typeof opts.lorebookResult === 'object') ? opts.lorebookResult : null;
    if (!lore && (books.length || hasCardBook)) {
      const engine = scope && scope.VeyraTheater && scope.VeyraTheater.lorebook;
      const evaluate = typeof opts.evaluateLorebooks === 'function'
        ? opts.evaluateLorebooks
        : (engine && typeof engine.evaluateLorebooks === 'function' ? engine.evaluateLorebooks : null);
      if (typeof evaluate === 'function') {
        const allBooksForMeta = hasCardBook ? books.concat([cardBook]) : books;
        const depths = allBooksForMeta.map((b) => Number(b && b.scan_depth) || 0);
        // token_budget 0 = 不限制（酒馆约定）；若世界书均未显式配置正数预算，默认不截断（0），
        // 避免把大角色卡自带世界书里的核心人设档案截断丢失。
        const budgetValues = allBooksForMeta
          .map((b) => {
            const raw = b ? b.token_budget : undefined;
            if (raw === undefined || raw === null || raw === '') return NaN;
            return Number(raw);
          })
          .filter((num) => Number.isFinite(num) && num >= 0);
        const tokenBudget = (!budgetValues.length || budgetValues.indexOf(0) >= 0)
          ? 0
          : Math.max(512, ...budgetValues);
        lore = evaluate({
          books,
          card,
          messages: sessionMsgs,
          scanDepth: Math.max(4, ...depths),
          tokenBudget,
          recursiveScanning: allBooksForMeta.some((b) => !b || b.recursive_scanning !== false),
          substituteParams: macro,
        });
      }
    }
    const loreBefore = (lore && Array.isArray(lore.beforeChar)) ? lore.beforeChar.filter(Boolean) : [];
    const loreAfter = (lore && Array.isArray(lore.afterChar)) ? lore.afterChar.filter(Boolean) : [];
    const loreAnBefore = (lore && Array.isArray(lore.anBefore)) ? lore.anBefore.filter(Boolean) : [];
    const loreAnAfter = (lore && Array.isArray(lore.anAfter)) ? lore.anAfter.filter(Boolean) : [];

    // ── 酒馆预设（Chat Completion Preset）──────────────────────────────────
    // 有选中且带提示词块的预设时，整条 messages 交给 preset-engine 拼（标准 marker + 深度插入）；
    // 没有就继续走下面的默认管线。
    const presetObj = (opts.preset && typeof opts.preset === 'object') ? opts.preset : null;
    if (presetObj && Array.isArray(presetObj.prompts) && presetObj.prompts.length) {
      const scope = typeof globalThis !== 'undefined' ? globalThis : null;
      const presetEngine = scope && scope.VeyraTheater && scope.VeyraTheater.preset;
      if (presetEngine && typeof presetEngine.buildMessagesWithPreset === 'function') {
        const historyMessages = [];
        for (let i = 0; i < sessionMsgs.length; i += 1) {
          const msg = sessionMsgs[i];
          if (!msg || typeof msg !== 'object') continue;
          const role = msg.role === 'user' || msg.role === 'assistant' ? msg.role : '';
          if (!role) continue;
          const depth = sessionMsgs.length - 1 - i;
          let content = macro(activeMessageContent(msg));
          content = applyPromptRegex(content, role, depth);
          if (role === 'assistant') content = stripThinkBlocks(content);
          content = String(content || '').trim();
          if (!content) continue;
          historyMessages.push({ role, content });
        }
        const built = presetEngine.buildMessagesWithPreset({
          preset: presetObj,
          card,
          historyMessages,
          userPersona: userBio,
          lorebookResult: lore,
          extensionPrompts: Array.isArray(opts.extensionPrompts)
            ? opts.extensionPrompts
            : (opts.extensionPrompts && typeof opts.extensionPrompts === 'object' ? Object.values(opts.extensionPrompts) : []),
          substituteParams: macro,
        });
        const sampling = Object.assign({}, built.samplingParams || {});
        if (!Number.isFinite(Number(sampling.temperature))) {
          sampling.temperature = Number.isFinite(Number(settings.temperature)) ? Number(settings.temperature) : 0.9;
        }
        if (!Number.isFinite(Number(sampling.top_p))) {
          sampling.top_p = Number.isFinite(Number(settings.top_p)) ? Number(settings.top_p) : 0.95;
        }
        if (!Number.isFinite(Number(sampling.max_tokens))) {
          sampling.max_tokens = Number.isFinite(Number(settings.max_tokens)) ? Number(settings.max_tokens) : 2048;
        }
        if (settings.model) sampling.model = String(settings.model).trim();
        const assembled = { messages: built.messages, sampling };
        if (typeof presetEngine.applySPresetRequest === 'function') {
          return presetEngine.applySPresetRequest(presetObj, assembled, {
            substituteParams: (s) => replaceMacros(s, vars),
          });
        }
        return assembled;
      }
    }

    const sysBlocks = [];
    const customSys = macro(settings.system_override || '');
    const cardSys = macro(cardData.system_prompt || '');
    if (customSys) {
      sysBlocks.push(customSys);
    } else if (cardSys) {
      sysBlocks.push(cardSys);
    } else {
      sysBlocks.push(DEFAULT_SYSTEM_HEADER);
    }
    // 作者注（an_top）紧贴系统提示之后
    for (const block of loreAnBefore) sysBlocks.push(block);
    // worldInfoBefore：角色设定之前
    for (const block of loreBefore) sysBlocks.push(block);

    const cardLines = [`[角色名] ${charName}`];
    const desc = macro(cardData.description);
    const personality = macro(cardData.personality);
    const scenario = macro(cardData.scenario);
    const example = macro(cardData.mes_example);
    if (desc) cardLines.push(`[角色设定]\n${desc}`);
    if (personality) cardLines.push(`[性格特征]\n${personality}`);
    if (scenario) cardLines.push(`[当前场景]\n${scenario}`);
    if (example) cardLines.push(`[对话示例]\n${example}`);
    sysBlocks.push(cardLines.join('\n\n'));
    // worldInfoAfter：角色设定之后
    for (const block of loreAfter) sysBlocks.push(block);
    // 作者注（an_bottom）压到角色设定块之后
    for (const block of loreAnAfter) sysBlocks.push(block);

    if (userBio) {
      sysBlocks.push(`[对话者 ${userName} 的设定]\n${macro(userBio)}`);
    } else {
      sysBlocks.push(`[对话者称呼] ${userName}`);
    }

    // 收集扩展注入槽位（来自 st-compat-shim.js 的 setExtensionPrompt）
    const extPromptsRaw = opts.extensionPrompts;
    const extPrompts = Array.isArray(extPromptsRaw)
      ? extPromptsRaw
      : (extPromptsRaw && typeof extPromptsRaw === 'object' ? Object.values(extPromptsRaw) : []);
    const beforeSys = [];
    const inSys = [];
    const inChat = [];
    for (const p of extPrompts) {
      if (!p || typeof p !== 'object') continue;
      const val = macro(p.value || '');
      if (!val) continue;
      const pos = Number(p.position);
      if (pos === 2) beforeSys.push(val);
      else if (pos === 1) {
        inChat.push({
          value: val,
          depth: Math.max(0, Number.isFinite(Number(p.depth)) ? Number(p.depth) : 4),
          role: p.role === 1 || p.role === 'user' ? 'user' : (p.role === 2 || p.role === 'assistant' ? 'assistant' : 'system'),
        });
      } else {
        inSys.push(val);
      }
    }

    const history = sessionMsgs;
    const historyMsgs = [];
    for (let i = 0; i < history.length; i += 1) {
      const msg = history[i];
      if (!msg || typeof msg !== 'object') continue;
      const role = msg.role === 'user' || msg.role === 'assistant' ? msg.role : '';
      if (!role) continue;
      const depth = history.length - 1 - i;
      let content = macro(activeMessageContent(msg));
      content = applyPromptRegex(content, role, depth);
      if (role === 'assistant') content = stripThinkBlocks(content);
      content = String(content || '').trim();
      if (!content) continue;
      historyMsgs.push({ role, content });
    }

    // worldInfoDepth / at_depth：insertIdx = max(0, 历史条数 - depth)，深的先插，保证浅的落在后面
    const atDepth = (lore && Array.isArray(lore.atDepth)) ? lore.atDepth : [];
    if (atDepth.length) {
      const items = atDepth.slice().sort((a, b) => Number(b.depth) - Number(a.depth));
      for (const item of items) {
        const content = String(item && item.content || '');
        if (!content.trim()) continue;
        const depth = Math.max(0, Math.trunc(Number(item.depth) || 0));
        const insertAt = Math.max(0, historyMsgs.length - depth);
        historyMsgs.splice(insertAt, 0, {
          role: item.role === 'user' || item.role === 'assistant' ? item.role : 'system',
          content,
        });
      }
    }

    const fullSystemParts = beforeSys.concat(sysBlocks, inSys);
    const messages = [{ role: 'system', content: fullSystemParts.join('\n\n') }];
    for (const msg of historyMsgs) messages.push(msg);

    // position === 1 (IN_CHAT)：按 depth 从历史末尾往前插入（depth=0 在最末，depth=1 在倒数第一条之前）
    if (inChat.length) {
      // 按 depth 从大到小插入，避免前面插入改变后续偏移
      inChat.sort((a, b) => b.depth - a.depth);
      for (const item of inChat) {
        const insertAt = Math.max(1, messages.length - item.depth);
        messages.splice(insertAt, 0, { role: item.role, content: item.value });
      }
    }

    // Card V2/V3 post_history_instructions 放在历史之后作为末尾系统约束
    const postHist = macro(cardData.post_history_instructions || '');
    if (postHist) {
      messages.push({ role: 'system', content: postHist });
    }

    const preset = opts.preset && typeof opts.preset === 'object' ? opts.preset : {};
    const sampling = {
      temperature: Number.isFinite(Number(preset.temperature))
        ? Number(preset.temperature)
        : (Number.isFinite(Number(settings.temperature)) ? Number(settings.temperature) : 0.9),
      top_p: Number.isFinite(Number(preset.top_p))
        ? Number(preset.top_p)
        : (Number.isFinite(Number(settings.top_p)) ? Number(settings.top_p) : 0.95),
      max_tokens: Number.isFinite(Number(preset.max_tokens))
        ? Number(preset.max_tokens)
        : (Number.isFinite(Number(settings.max_tokens)) ? Number(settings.max_tokens) : 2048),
    };
    if (settings.model) {
      sampling.model = String(settings.model).trim();
    }

    return { messages, sampling };
  }

  return {
    DEFAULT_SYSTEM_HEADER,
    replaceMacros,
    stripThinkBlocks,
    activeMessageContent,
    buildTheaterRequest,
  };
});
