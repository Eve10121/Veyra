// 剧场世界书（Lorebook / World Info）纯 JS 引擎。
// 零外部依赖，PC 端与手机离线端共用同一份判定逻辑；只读不写，不碰伙伴模式任何状态。
//
// 覆盖酒馆（SillyTavern）世界书的三种来源：
//   1. 外部导入的 ST World Info JSON（entries 可能是 {"0": {...}} 字典）
//   2. 角色卡内嵌的 Card V2/V3 character_book（entries 数组）
//   3. 本项目自己存的世界书（结构见 services/theater_lorebooks.py）
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.lorebook = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const POSITION_MAP = {
    before_char: 'before_char',
    after_char: 'after_char',
    an_top: 'an_top',
    an_bottom: 'an_bottom',
    at_depth: 'at_depth',
    em_top: 'em_top', emtop: 'em_top',
    em_bottom: 'em_bottom', embottom: 'em_bottom',
    outlet: 'outlet',
  };
  const POSITION_BY_NUM = ['before_char', 'after_char', 'an_top', 'an_bottom', 'at_depth', 'em_top', 'em_bottom', 'outlet'];
  const ROLE_BY_NUM = ['system', 'user', 'assistant'];
  const TOKEN_CHARS = 2.5; // 粗糙但稳定的 token 估算：中文 ≈ 0.4 token/字
  const DEFAULT_ORDER = 100;

  function toStrArray(raw) {
    if (raw === undefined || raw === null) return [];
    const list = Array.isArray(raw) ? raw : [raw];
    const out = [];
    for (const item of list) {
      if (item === undefined || item === null) continue;
      const text = String(item).trim();
      if (text) out.push(text);
    }
    return out;
  }

  function toBool(raw, fallback) {
    if (typeof raw === 'boolean') return raw;
    if (raw === 1 || raw === 0) return Boolean(raw);
    if (typeof raw === 'string') {
      const lower = raw.trim().toLowerCase();
      if (lower === 'true') return true;
      if (lower === 'false') return false;
    }
    return fallback;
  }

  function toNumber(raw, fallback) {
    const num = Number(raw);
    return Number.isFinite(num) ? num : fallback;
  }

  function normalizePosition(raw) {
    if (typeof raw === 'string') {
      const key = raw.trim().toLowerCase();
      if (Object.prototype.hasOwnProperty.call(POSITION_MAP, key)) return POSITION_MAP[key];
      const idx = Number(key);
      if (Number.isInteger(idx) && POSITION_BY_NUM[idx]) return POSITION_BY_NUM[idx];
      return 'before_char';
    }
    const idx = Number(raw);
    if (Number.isInteger(idx) && POSITION_BY_NUM[idx]) return POSITION_BY_NUM[idx];
    return 'before_char';
  }

  function normalizeRole(raw) {
    if (typeof raw === 'string') {
      const key = raw.trim().toLowerCase();
      if (ROLE_BY_NUM.indexOf(key) >= 0) return key;
      const idx = Number(key);
      if (Number.isInteger(idx) && ROLE_BY_NUM[idx]) return ROLE_BY_NUM[idx];
      return 'system';
    }
    const idx = Number(raw);
    if (Number.isInteger(idx) && ROLE_BY_NUM[idx]) return ROLE_BY_NUM[idx];
    return 'system';
  }

  /** 单条词条归一化：同时吃酒馆原始字段与 Card V2 character_book 字段。 */
  function normalizeEntry(rawEntry, index) {
    const e = (rawEntry && typeof rawEntry === 'object') ? rawEntry : {};
    const ext = (e.extensions && typeof e.extensions === 'object') ? e.extensions : {};

    const enabled = (typeof e.disable === 'boolean') ? !e.disable : (e.enabled !== false);
    const keys = toStrArray(e.keys !== undefined ? e.keys : e.key);
    const secondaryKeys = toStrArray(e.secondary_keys !== undefined ? e.secondary_keys : e.keysecondary);
    const constant = Boolean(e.constant);
    const selective = e.selective !== false && secondaryKeys.length > 0;
    const selectiveLogic = toNumber(ext.selectiveLogic ?? ext.selective_logic ?? e.selectiveLogic ?? e.selective_logic, 0);
    const order = toNumber(
      e.insertion_order !== undefined ? e.insertion_order : (e.order !== undefined ? e.order : DEFAULT_ORDER),
      DEFAULT_ORDER
    );
    // Card V2/V3 外层位置仅区分角色前后；扩展字段保留酒馆的完整注入位置。
    const position = normalizePosition(ext.position ?? e.position);
    const depth = toNumber(ext.depth ?? e.depth ?? 4, 4);
    const role = normalizeRole(ext.role ?? e.role);

    const field = (key, alias = key) => ext[key] ?? ext[alias] ?? e[key] ?? e[alias];
    const integer = value => Math.max(0, Math.trunc(toNumber(value, 0)));
    const scan = field('scanDepth', 'scan_depth');
    const delayLevel = field('delayUntilRecursion', 'delay_until_recursion');
    const cfRaw = e.characterFilter ?? ext.character_filter ?? ext.characterFilter ?? e.character_filter ?? null;
    const characterFilter = (cfRaw && typeof cfRaw === 'object' && !Array.isArray(cfRaw))
      ? {
        names: toStrArray(cfRaw.names),
        tags: toStrArray(cfRaw.tags),
        isExclude: toBool(cfRaw.isExclude ?? cfRaw.is_exclude, false),
      }
      : null;
    return {
      uid: e.uid ?? e.id ?? index,
      scanDepth: scan == null || scan === '' ? null : integer(scan),
      matchWholeWords: toBool(field('matchWholeWords', 'match_whole_words'), null),
      probability: Math.max(0, Math.min(100, toNumber(field('probability') ?? 100, 100))),
      useProbability: toBool(field('useProbability', 'use_probability'), true),
      excludeRecursion: toBool(field('excludeRecursion', 'exclude_recursion'), false),
      preventRecursion: toBool(field('preventRecursion', 'prevent_recursion'), false),
      delayUntilRecursion: toBool(delayLevel, false) ? 1 : integer(delayLevel),
      outletName: String(field('outletName', 'outlet_name') ?? '').trim(),
      group: String(field('group') ?? '').trim(),
      groupWeight: Math.max(0, toNumber(field('groupWeight', 'group_weight') ?? 100, 100)),
      groupOverride: toBool(field('groupOverride', 'group_override'), false),
      useGroupScoring: toBool(field('useGroupScoring', 'use_group_scoring'), null),
      matchPersonaDescription: toBool(field('matchPersonaDescription', 'match_persona_description'), false),
      matchCharacterDescription: toBool(field('matchCharacterDescription', 'match_character_description'), false),
      matchCharacterPersonality: toBool(field('matchCharacterPersonality', 'match_character_personality'), false),
      matchCharacterDepthPrompt: toBool(field('matchCharacterDepthPrompt', 'match_character_depth_prompt'), false),
      matchScenario: toBool(field('matchScenario', 'match_scenario'), false),
      matchCreatorNotes: toBool(field('matchCreatorNotes', 'match_creator_notes'), false),
      characterFilter,
      ignoreBudget: toBool(field('ignoreBudget', 'ignore_budget'), false),
      vectorized: toBool(field('vectorized'), false),
      sticky: integer(field('sticky')),
      cooldown: integer(field('cooldown')),
      delay: integer(field('delay')),
      enabled,
      keys,
      secondaryKeys,
      constant,
      selective,
      selectiveLogic: Math.max(0, Math.min(3, Math.trunc(selectiveLogic))),
      order,
      position,
      depth: Math.max(0, Math.trunc(depth)),
      role,
      caseSensitive: toBool(field('caseSensitive', 'case_sensitive'), null),
      content: String(e.content !== undefined && e.content !== null ? e.content : ''),
      name: String(e.comment || e.name || ''),
    };
  }

  /** 兼容 entries 数组（V2 character_book）与对象字典（ST 世界书 JSON）。 */
  function normalizeLorebookEntries(rawBook) {
    const book = (rawBook && typeof rawBook === 'object') ? rawBook : {};
    const raw = book.entries;
    let list = [];
    if (Array.isArray(raw)) {
      list = raw;
    } else if (raw && typeof raw === 'object') {
      list = Object.keys(raw)
        .sort((a, b) => {
          const na = Number(a);
          const nb = Number(b);
          if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
          return String(a).localeCompare(String(b));
        })
        .map((key) => raw[key]);
    }
    return list
      .filter((item) => item && typeof item === 'object')
      .map((item, index) => normalizeEntry(item, index));
  }

  /** `/pattern/flags` 正则关键词，或普通子串匹配。 */
  function matchKeyword(text, keyword, caseSensitive, whole = false) {
    const haystackRaw = String(text === undefined || text === null ? '' : text);
    const needle = String(keyword === undefined || keyword === null ? '' : keyword);
    if (!needle) return false;
    const m = /^\/(.+)\/([gimsuy]*)$/.exec(needle);
    if (m) {
      try {
        return new RegExp(m[1], m[2]).test(haystackRaw);
      } catch (_) {
        return false;
      }
    }
    const textToMatch = caseSensitive ? haystackRaw : haystackRaw.toLowerCase();
    const word = caseSensitive ? needle : needle.toLowerCase();
    if (!whole || /\s/.test(word)) return textToMatch.includes(word);
    // 与酒馆相同，单词按 JS 的 \W 分界，多词短语仍做子串匹配。
    const escaped = word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp(`(?:^|\\W)${escaped}(?:$|\\W)`).test(textToMatch);
  }

  function secondaryOk(entry, hits) {
    if (!entry.selective || !entry.secondaryKeys.length) return true;
    const total = entry.secondaryKeys.length;
    switch (entry.selectiveLogic) {
      case 1: return hits < total; // NOT_ALL
      case 2: return hits === 0;   // NOT_ANY
      case 3: return hits === total; // AND_ALL
      case 0:
      default: return hits > 0;    // AND_ANY
    }
  }

  function messageContent(msg) {
    if (!msg || typeof msg !== 'object') return '';
    if (Array.isArray(msg.swipes) && msg.swipes.length) {
      const idx = Math.max(0, Math.min(msg.swipes.length - 1, Number(msg.swipe_id) || 0));
      return String(msg.swipes[idx] || '');
    }
    if (msg.content !== undefined && msg.content !== null) return String(msg.content);
    // SillyTavern 兼容层的消息形状：正文在 mes 字段
    if (msg.mes !== undefined && msg.mes !== null) return String(msg.mes);
    return '';
  }

  /**
   * 判断某张角色卡的内嵌世界书是否已经被提取进世界书库。
   * 传入的 books 应包含已软删除的记录：用户删掉提取结果后，也不该再从卡里偷偷读回来。
   */
  function hasLorebookForCard(books, cardId) {
    const id = String(cardId || '');
    if (!id) return false;
    const list = Array.isArray(books) ? books : [];
    return list.some((book) => book && String(book.source_card_id || '') === id);
  }

  /** 找出「内嵌有非空 character_book、但世界里还没有提取记录」的角色卡（导入后补提取用）。 */
  function findCardsNeedingExtraction(cards, books) {
    const list = Array.isArray(cards) ? cards : [];
    return list.filter((card) => {
      if (!card || !card.id) return false;
      const embedded = card.data && card.data.character_book;
      if (!embedded || typeof embedded !== 'object') return false;
      const entries = extractedEntries(embedded);
      if (!entries.length) return false;
      return !hasLorebookForCard(books, card.id);
    });
  }

  function extractedEntries(book) {
    const raw = book && typeof book === 'object' ? book.entries : null;
    if (Array.isArray(raw)) return raw.filter((e) => e && typeof e === 'object');
    if (raw && typeof raw === 'object') return Object.values(raw).filter((e) => e && typeof e === 'object');
    return [];
  }

  // Scope before resolving names. An unrelated card may have a book with the same name.
  function buildTemplateWorldbooks(books, card, messages = []) {
    if (!messages.some(m => typeof m?.content === 'string' && m.content.includes('<%')
      && /\b(?:getwi|getWorldInfo)\b/.test(m.content))) return [];
    const list = Array.isArray(books) ? books : [];
    const id = String(card?.id || '');
    const data = card?.data || card;
    const primary = [], additional = [], shared = [];
    if (!hasLorebookForCard(list, id) && data?.character_book) primary.push(data.character_book);
    for (const book of list) {
      if (!book) continue;
      const source = String(book.source_card_id || '');
      const bound = Array.isArray(book.character_ids) ? book.character_ids.map(String) : [];
      if (id && source === id) primary.push(book);
      else if (id && bound.includes(id)) additional.push(book);
      else if (!source && !bound.length && (!book.scope || book.scope === 'global')) shared.push(book);
    }
    const result = [];
    const seen = new Set();
    for (const book of [...primary, ...additional, ...shared]) {
      if (book.deleted || book.enabled === false) continue;
      const name = String(book.name || (book === data?.character_book && data.extensions?.world) || '').trim();
      if (seen.has(name)) continue;
      seen.add(name);
      // Explicit lookups also access data entries with automatic activation turned off.
      const entries = [];
      extractedEntries(book).forEach((entry, index) => {
        if (entry.deleted) return;
        entries.push({
          uid: entry.uid ?? entry.id ?? index,
          title: String(entry.comment || entry.name || '').trim(),
          content: String(entry.content ?? ''),
        });
      });
      result.push({ name, entries });
    }
    return result;
  }

  /**
   * 角色卡内嵌 character_book → 本项目世界书（词条原样保留：comment/keys/secondaryKeys/
   * constant/enabled/position/depth/order/content 及未知字段都不裁剪）。
   */
  function extractCardLorebook(card) {
    const embedded = card && card.data && card.data.character_book;
    if (!embedded || typeof embedded !== 'object') return null;
    const entries = extractedEntries(embedded).map((e) => Object.assign({}, e));
    if (!entries.length) return null;
    const cardId = String((card && card.id) || '');
    const cardName = String((card && card.data && card.data.name) || '角色').trim() || '角色';
    const bookName = String(embedded.name || `${cardName} · 角色世界书`).trim() || `${cardName} · 角色世界书`;
    return {
      name: bookName.slice(0, 120),
      scope: 'character',
      character_ids: cardId ? [cardId] : [],
      source_card_id: cardId,
      enabled: true,
      scan_depth: toNumber(embedded.scan_depth, 4),
      token_budget: toNumber(embedded.token_budget, 2048),
      recursive_scanning: embedded.recursive_scanning !== false,
      entries,
      raw: Object.assign({}, embedded),
    };
  }

  // 位置标签（UI 展示用，和 ST 的叫法对齐）
  const POSITION_LABELS = Object.freeze({
    before_char: '角色定义前',
    after_char: '角色定义后',
    an_top: '作者注（上）',
    an_bottom: '作者注（下）',
    at_depth: '深度',
    em_top: '示例对话前',
    em_bottom: '示例对话后',
    outlet: '命名出口',
  });

  /** 词条标题：comment/name → 关键词 → 未命名。 */
  function entryTitle(rawEntry, index) {
    const entry = normalizeEntry(rawEntry, index === undefined ? 0 : index);
    const named = String(entry.name || '').trim();
    if (named) return named;
    const keys = entry.keys.slice(0, 4).join(', ');
    return keys || '未命名词条';
  }

  /** 词条位置标签：`角色定义后 · 顺序 900` / `深度 @4`。 */
  function entryPositionLabel(rawEntry) {
    const entry = normalizeEntry(rawEntry, 0);
    if (entry.position === 'at_depth') return `深度 @${entry.depth}`;
    const label = POSITION_LABELS[entry.position] || entry.position;
    return `${label} · 顺序 ${Math.trunc(entry.order)}`;
  }

  /** 收集候选词条：启用的外部世界书 + 当前角色卡内嵌 character_book。 */
  function collectEntries(books, card, options) {
    const skipEmbedded = Boolean(options && options.skipEmbedded);
    const strategyRaw = options && options.characterStrategy;
    const strategy = strategyRaw === undefined || strategyRaw === null || strategyRaw === ''
      ? null : Math.trunc(toNumber(strategyRaw, 1));
    const characterEntries = [];
    const globalEntries = [];
    const list = Array.isArray(books) ? books : [];
    const cardId = String((card && card.id) || '');
    const append = (book, source, forceCharacter = false) => {
      const target = forceCharacter ? characterEntries : globalEntries;
      for (const entry of normalizeLorebookEntries(book)) {
        entry.source = source;
        entry.groups = [...new Set(entry.group.split(',').map(s => s.trim()).filter(Boolean))];
        entry.recursive = book.recursive_scanning !== false;
        target.push(entry);
      }
    };
    for (const [index, book] of list.entries()) {
      if (!book || typeof book !== 'object') continue;
      if (book.enabled === false || book.deleted === true) continue;
      const scope = String(book.scope || 'global');
      const bound = Array.isArray(book.character_ids) ? book.character_ids.map(String) : [];
      if (scope !== 'global' && !(cardId && bound.indexOf(cardId) >= 0)) continue;
      const fallback = book.id || `${book.name || 'anonymous'}#${index}`;
      const isCharacterBook = scope !== 'global' || Boolean(book.source_card_id) || bound.length > 0;
      append(book, book.source_card_id ? `card:${book.source_card_id}` : `book:${fallback}`, isCharacterBook);
    }
    const embedded = skipEmbedded ? null : (card && card.data && card.data.character_book);
    if (embedded && typeof embedded === 'object') append(embedded, `card:${cardId}`, true);
    if (strategy === null) return [...globalEntries, ...characterEntries];
    const byOrderDesc = (a, b) => b.order - a.order;
    if (strategy === 1) return [...characterEntries.sort(byOrderDesc), ...globalEntries.sort(byOrderDesc)];
    if (strategy === 2) return [...globalEntries.sort(byOrderDesc), ...characterEntries.sort(byOrderDesc)];
    return [...globalEntries, ...characterEntries].sort(byOrderDesc);
  }

  function estimateTokens(text) {
    return Math.ceil(String(text || '').length / TOKEN_CHARS);
  }

  // 仅记录触发点和分支指纹，供同一会话后续请求恢复计时，避免保存聊天正文。
  function fingerprint(text, hash = 2166136261) {
    for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619);
    return hash >>> 0;
  }

  function timedState(messages, candidates, previous) {
    const length = messages.length;
    const events = [];
    const active = new Map();
    const timed = candidates.filter(e => e.sticky || e.cooldown);
    if (!timed.length) return { events, active };
    const signatures = [fingerprint('')];
    for (const m of messages) {
      const token = JSON.stringify([m && m.role, m && m.swipe_id, messageContent(m)]);
      signatures.push(fingerprint(token, signatures[signatures.length - 1]));
    }
    const index = new Map();
    for (const entry of timed) {
      entry.timerKey = fingerprint(JSON.stringify(entry));
      index.set(entry.timerKey, entry);
    }
    // 同长度重生成会重新求值，回溯时只重放当前前缀内的旧事件。输入 state 始终只读。
    for (const event of previous && Array.isArray(previous.events) ? previous.events : []) {
      if (!event || !Number.isInteger(event.start) || event.start < 0 || event.start >= length) continue;
      const entry = index.get(event.key);
      if (!entry || event.prefix !== signatures[event.start]) continue;
      events.push({ key: event.key, start: event.start, prefix: event.prefix });
      const elapsed = length - event.start;
      if (elapsed < entry.sticky) active.set(entry, 'sticky');
      else if (elapsed < entry.sticky + entry.cooldown) active.set(entry, 'cooldown');
    }
    return { events, active, prefix: signatures[length] };
  }

  function groupWinner(members, random, scoreGroups) {
    const sticky = members.find(e => e.isSticky);
    if (sticky) return sticky;
    let best = 0;
    for (const e of members) best = Math.max(best, e.score);
    const eligible = members.filter(e => !(e.useGroupScoring ?? scoreGroups) || e.score === best);
    const override = eligible.filter(e => e.groupOverride).sort((a, b) => b.order - a.order);
    if (override.length) return override[0];
    if (eligible.length === 1) return eligible[0];
    const total = eligible.reduce((sum, e) => sum + e.groupWeight, 0);
    if (!total) return eligible[0];
    let roll = random() * total;
    for (const e of eligible) {
      roll -= e.groupWeight;
      if (roll < 0) return e;
    }
    return eligible[eligible.length - 1];
  }

  function routeEntries(kept) {
    const output = { beforeChar: [], afterChar: [], anBefore: [], anAfter: [], atDepth: [],
      emBefore: [], emAfter: [], outlets: {}, activatedCount: kept.length };
    const destinations = { before_char: 'beforeChar', after_char: 'afterChar', an_top: 'anBefore',
      an_bottom: 'anAfter', em_top: 'emBefore', em_bottom: 'emAfter' };
    const outlets = new Map();
    for (const e of kept.slice().sort((a, b) => a.order - b.order)) {
      if (!e.rendered.trim()) continue;
      if (e.position === 'at_depth') {
        output.atDepth.push({ depth: e.depth, role: e.role, content: e.rendered, order: e.order });
      } else if (e.position === 'outlet') {
        if (!outlets.has(e.outletName)) outlets.set(e.outletName, []);
        outlets.get(e.outletName).push(e);
      } else output[destinations[e.position]].push(e.rendered);
    }
    output.outlets = Object.fromEntries(Array.from(outlets, ([name, entries]) =>
      [name, entries.sort((a, b) => b.order - a.order).map(e => e.rendered)]));
    return output;
  }

  /** 传入上一轮成功生成的 state，预览和失败请求只需丢弃新 state。random 可注入 [0,1) 的随机源。 */
  function evaluateLorebooks(options) {
    const opts = options || {};
    const scanDepth = Math.max(0, Math.trunc(toNumber(opts.scanDepth, 4)));
    const tokenBudget = Math.max(0, Math.trunc(toNumber(opts.tokenBudget, 2048)));
    const recursiveScanning = opts.recursiveScanning !== false;
    const maxRecursionSteps = Math.max(0, Math.trunc(toNumber(opts.maxRecursionSteps, 0)));
    const baseMaxRecursion = Math.max(0, Math.trunc(toNumber(opts.maxRecursionDepth, 3)));
    const maxRecursionDepth = maxRecursionSteps > 0
      ? Math.max(0, Math.min(baseMaxRecursion, maxRecursionSteps - 1))
      : baseMaxRecursion;
    const minActivations = Math.max(0, Math.trunc(toNumber(opts.minActivations, 0)));
    const minActivationsDepthMax = Math.max(0, Math.trunc(toNumber(opts.minActivationsDepthMax, 0)));
    const defaultCaseSensitive = toBool(opts.caseSensitive, false);
    const defaultWholeWords = toBool(opts.matchWholeWords, false);
    const defaultGroupScoring = toBool(opts.useGroupScoring, false);
    const includeNames = opts.includeNames !== false;
    const scanData = (opts.scanData && typeof opts.scanData === 'object') ? opts.scanData : {};
    const substitute = typeof opts.substituteParams === 'function' ? opts.substituteParams : (s) => s;

    const messages = Array.isArray(opts.messages) ? opts.messages : [];
    const random = typeof opts.random === 'function' ? opts.random : Math.random;
    // 已提取的书以库内记录为准，包括停用及软删除状态。
    const skipEmbedded = hasLorebookForCard(opts.books, opts.card && opts.card.id);
    const candidates = collectEntries(opts.books, opts.card, {
      skipEmbedded,
      characterStrategy: opts.characterStrategy,
    }).filter(e => !/\[mvu_consistency\]/i.test(e.name || '') &&
      !(opts.skipMvuUpdate === true && /\[mvu_update\]/i.test(e.name || '')));
    const { events, active, prefix } = timedState(messages, candidates, opts.state);
    const diagnostics = [];
    const pending = new Set(candidates);
    const finish = (e, reason) => {
      pending.delete(e);
      diagnostics.push(`${e.source} #${e.uid} ${e.name} · ${reason}`);
    };
    const cardNames = [];
    const cardTags = [];
    const cardId = String((opts.card && opts.card.id) || scanData.cardId || '');
    const cardName = String(scanData.cardName || (opts.card && opts.card.data && opts.card.data.name) || '');
    if (cardName) cardNames.push(cardName);
    if (cardId) {
      cardNames.push(cardId);
      cardNames.push(`${cardId}.png`);
    }
    const rawTags = scanData.cardTags || (opts.card && opts.card.data && opts.card.data.tags) || [];
    if (Array.isArray(rawTags)) for (const tag of rawTags) cardTags.push(String(tag));
    const charScopedNames = [scanData.cardFileName, scanData.cardAvatar, ...cardNames].filter(Boolean).map(String);
    function filteredByCharacter(e) {
      const cf = e.characterFilter;
      if (!cf) return false;
      if (cf.names.length) {
        const hit = cf.names.some((name) => charScopedNames.includes(String(name)));
        if (cf.isExclude ? hit : !hit) return true;
      }
      if (cf.tags.length) {
        const hit = cf.tags.some((tag) => cardTags.includes(String(tag)));
        if (cf.isExclude ? hit : !hit) return true;
      }
      return false;
    }
    function scanExtra(e) {
      const parts = [];
      if (e.matchPersonaDescription && scanData.personaDescription) parts.push(String(scanData.personaDescription));
      if (e.matchCharacterDescription && scanData.characterDescription) parts.push(String(scanData.characterDescription));
      if (e.matchCharacterPersonality && scanData.characterPersonality) parts.push(String(scanData.characterPersonality));
      if (e.matchCharacterDepthPrompt && scanData.characterDepthPrompt) parts.push(String(scanData.characterDepthPrompt));
      if (e.matchScenario && scanData.scenario) parts.push(String(scanData.scenario));
      if (e.matchCreatorNotes && scanData.creatorNotes) parts.push(String(scanData.creatorNotes));
      return parts.join('\n');
    }
    function scanMessageText(msg) {
      const content = messageContent(msg);
      if (!includeNames) return content;
      let name = msg && msg.name ? String(msg.name) : '';
      if (!name && msg) {
        const isUser = msg.is_user !== undefined ? Boolean(msg.is_user) : msg.role === 'user';
        const isSystem = msg.is_system !== undefined ? Boolean(msg.is_system) : msg.role === 'system';
        if (!isSystem) name = isUser ? String(scanData.userName || '') : String(scanData.characterName || '');
      }
      return name ? `${name}: ${content}` : content;
    }
    for (const e of candidates) {
      e.isSticky = active.get(e) === 'sticky';
      if (!e.enabled) finish(e, '已停用');
      else if (e.vectorized) finish(e, '向量词条（未启用向量记忆）');
      else if (filteredByCharacter(e)) finish(e, '被角色/标签过滤');
      else if (!e.content.trim()) finish(e, '正文为空');
      else if (e.position === 'outlet' && !e.outletName) finish(e, '缺少出口名称');
      else if (messages.length < e.delay) finish(e, '延迟启动');
      else if (active.get(e) === 'cooldown') finish(e, '冷却中');
    }

    const kept = [];
    const occupied = new Set();
    const recent = new Map();
    const delayLevels = [...new Set(Array.from(pending, e => e.delayUntilRecursion).filter(Boolean))].sort((a, b) => a - b);
    // 酒馆将数字视作延迟组的优先序。先耗尽当前组的可达词条，再开放下一组。
    let delayIndex = 0;
    let recursionText = '';
    let used = 0;
    let budgetOverflowed = false;

    function scanText(e, fallbackDepth) {
      const depth = e.scanDepth ?? fallbackDepth;
      const key = `${depth}`;
      if (!recent.has(key)) {
        const chunk = depth > 0 ? messages.slice(-depth).map(scanMessageText).join('\n') : '';
        recent.set(key, chunk);
      }
      const extra = scanExtra(e);
      return (recent.get(key) || '') + (extra ? '\n' + extra : '') + recursionText;
    }
    function matchesEntry(e, fallbackDepth) {
      const text = scanText(e, fallbackDepth);
      const caseSensitive = e.caseSensitive ?? defaultCaseSensitive;
      const whole = e.matchWholeWords ?? defaultWholeWords;
      const count = keys => keys.filter(k => matchKeyword(text, k, caseSensitive, whole)).length;
      const primary = count(e.keys);
      const secondary = count(e.secondaryKeys);
      if (!e.isSticky && !e.constant && (!primary || !secondaryOk(e, secondary))) return false;
      const positive = e.selectiveLogic === 0 || (e.selectiveLogic === 3 && secondary === e.secondaryKeys.length);
      e.score = e.keys.length ? primary + (positive ? secondary : 0) : 0;
      return true;
    }
    function resolveGroups(groups) {
      for (const [name, members] of groups) {
        const remaining = members.filter(e => pending.has(e));
        if (remaining.length < 2) continue;
        const winner = groupWinner(remaining, random, defaultGroupScoring);
        for (const e of remaining) if (e !== winner) finish(e, `分组 ${name} 未选中`);
      }
    }
    function activateMatches(matches, cause) {
      const next = [];
      matches.sort((a, b) => b.isSticky - a.isSticky || b.constant - a.constant || b.order - a.order);
      for (const e of matches) {
        if (!pending.has(e)) continue;
        if (!e.isSticky && e.useProbability && e.probability < 100 && (!e.probability || random() * 100 >= e.probability)) {
          finish(e, '概率未通过');
          continue;
        }
        const cost = estimateTokens(e.content);
        if (tokenBudget > 0 && !e.ignoreBudget) {
          if (budgetOverflowed) {
            finish(e, '超出预算');
            continue;
          }
          if (used + cost > tokenBudget) {
            budgetOverflowed = true;
            finish(e, '超出预算');
            continue;
          }
        }
        used += cost;
        // 仅入选后展开一次，递归、路由复用同一正文，防止变量宏或随机宏二次执行。
        e.rendered = String(substitute(e.content) ?? '');
        kept.push(e);
        e.groups.forEach(name => occupied.add(name));
        if (!e.isSticky && e.timerKey !== undefined) events.push({ key: e.timerKey, start: messages.length, prefix });
        if (e.recursive && !e.preventRecursion && e.rendered.trim()) next.push(e.rendered);
        finish(e, `激活（${cause || (e.isSticky ? '持续' : e.constant ? '常驻' : '关键词')}${e.ignoreBudget ? '，忽略预算' : ''}）`);
      }
      return next;
    }
    function findMatches(fallbackDepth) {
      const matches = [];
      const groups = new Map();
      for (const e of Array.from(pending)) {
        if (e.groups.some(name => occupied.has(name))) {
          finish(e, '分组已占用');
          continue;
        }
        if (!matchesEntry(e, fallbackDepth)) continue;
        matches.push(e);
        for (const name of e.groups) {
          if (!groups.has(name)) groups.set(name, []);
          groups.get(name).push(e);
        }
      }
      resolveGroups(groups);
      return matches;
    }

    for (let round = 0; round <= maxRecursionDepth && pending.size; round++) {
      const matches = [];
      const groups = new Map();
      for (const e of Array.from(pending)) {
        if (!e.isSticky && e.delayUntilRecursion && (!round || e.delayUntilRecursion > delayLevels[delayIndex])) continue;
        if (round && (!e.recursive || e.excludeRecursion)) continue;
        if (e.groups.some(name => occupied.has(name))) {
          finish(e, '分组已占用');
          continue;
        }
        if (!matchesEntry(e, scanDepth)) continue;
        matches.push(e);
        for (const name of e.groups) {
          if (!groups.has(name)) groups.set(name, []);
          groups.get(name).push(e);
        }
      }
      resolveGroups(groups);
      const next = activateMatches(matches, round ? `递归 ${round}` : '');
      if (!recursiveScanning) break;
      if (next.length) recursionText += '\n' + next.join('\n');
      else if (round && delayIndex + 1 < delayLevels.length) delayIndex++;
      else break;
    }

    // 酒馆的 min_activations：激活数量不足时向更早历史增加扫描深度继续找。
    if (minActivations > 0 && pending.size && kept.length < minActivations) {
      let depth = scanDepth;
      const hardLimit = minActivationsDepthMax > 0
        ? minActivationsDepthMax
        : Math.max(scanDepth, messages.length, 1);
      const limit = Math.min(hardLimit, 1000);
      while (kept.length < minActivations && pending.size && depth < limit) {
        depth += 1;
        const matches = [];
        const groups = new Map();
        for (const e of Array.from(pending)) {
          if (e.delayUntilRecursion) continue;
          if (e.groups.some(name => occupied.has(name))) {
            finish(e, '分组已占用');
            continue;
          }
          if (!matchesEntry(e, depth)) continue;
          matches.push(e);
          for (const name of e.groups) {
            if (!groups.has(name)) groups.set(name, []);
            groups.get(name).push(e);
          }
        }
        resolveGroups(groups);
        const next = activateMatches(matches, `最小激活 深度 ${depth}`);
        if (next.length) recursionText += '\n' + next.join('\n');
      }
    }

    for (const e of pending) finish(e, e.delayUntilRecursion ? '递归条件未满足' : '关键词未匹配');
    return {
      ...routeEntries(kept),
      diagnostics,
      state: { events },
      budget: { tokenBudget, used, overflowed: budgetOverflowed },
    };
  }

  /**
   * 把「可能是酒馆原始 JSON」的导入内容整理成本项目世界书结构。
   * PC 端由 Python 服务做同样的事；离线端用这个函数保持一致。
   */
  function coerceImportedBook(payload, fallbackName) {
    const raw = (payload && typeof payload === 'object') ? payload : {};
    const isDict = raw.entries && typeof raw.entries === 'object' && !Array.isArray(raw.entries);
    const looksSt = isDict
      || (Array.isArray(raw.entries)
        && !('scope' in raw) && !('token_budget' in raw) && !('scan_depth' in raw));
    const book = {
      id: raw.id ? String(raw.id) : '',
      name: String(raw.name || raw.bookName || fallbackName || '导入的世界书').trim().slice(0, 120),
      scope: raw.scope === 'character' ? 'character' : 'global',
      character_ids: Array.isArray(raw.character_ids) ? raw.character_ids.map(String) : [],
      source_card_id: String(raw.source_card_id || '').trim(),
      enabled: raw.enabled !== false,
      scan_depth: toNumber(raw.scan_depth, 4),
      token_budget: toNumber(raw.token_budget, 2048),
      recursive_scanning: raw.recursive_scanning !== false,
      entries: Array.isArray(raw.entries)
        ? raw.entries.filter((e) => e && typeof e === 'object')
        : (isDict ? Object.values(raw.entries).filter((e) => e && typeof e === 'object') : []),
      raw: looksSt ? raw : (raw.raw && typeof raw.raw === 'object' ? raw.raw : {}),
    };
    if (!book.entries.length && Array.isArray(raw.entries)) book.entries = [];
    return book;
  }

  // ── 给沙盒 iframe 的世界书快照（MVU / 酒馆助手读取用）──────────────────────
  // 词条字段同时给新旧两套名字（keys/key、secondary_keys/keysecondary、enabled/disable），
  // 并且**包含停用词条**：MVU 的 [InitVar] 初始变量词条本身就是停用状态。
  function worldbookEntryForSnapshot(raw, idx) {
    const e = normalizeEntry(raw, idx);
    const keys = e.keys.slice();
    const secondary = e.secondaryKeys.slice();
    const name = String(e.name || '');
    return {
      uid: e.uid,
      name,
      comment: name,
      content: e.content,
      enabled: e.enabled,
      disable: !e.enabled,
      keys,
      key: keys,
      secondary_keys: secondary,
      keysecondary: secondary,
      constant: e.constant,
      selective: e.selective,
      selectiveLogic: e.selectiveLogic,
      order: e.order,
      depth: e.depth,
      position: e.position,
      role: e.role,
      strategy: {
        type: e.constant ? 'constant' : 'selective',
        keys,
        keys_secondary: { logic: 'and_any', keys: secondary },
        scan_depth: 'same_as_global',
      },
    };
  }

  /**
   * 汇总当前角色卡可见的世界书给 iframe：
   * { primaryName, additionalNames, globalNames, booksByName }
   * booksByName 含每本世界书的全部词条（含停用词条）。
   */
  function buildWorldbookSnapshot(books, card) {
    const list = Array.isArray(books) ? books.filter((b) => b && b.deleted !== true) : [];
    const cardId = String((card && card.id) || '');
    const booksByName = {};
    const globalNames = [];
    const charBooks = [];

    for (const book of list) {
      const name = String(book.name || '').trim();
      if (!name || booksByName[name]) continue;
      const rawEntries = Array.isArray(book.entries)
        ? book.entries
        : (book.entries && typeof book.entries === 'object' ? Object.values(book.entries) : []);
      booksByName[name] = rawEntries
        .filter((entry) => entry && typeof entry === 'object')
        .map((entry, idx) => worldbookEntryForSnapshot(entry, idx));
      if (book.scope === 'global' && book.enabled !== false) globalNames.push(name);
      const bound = Array.isArray(book.character_ids) ? book.character_ids.map(String) : [];
      if (cardId && (String(book.source_card_id || '') === cardId || bound.indexOf(cardId) >= 0)) {
        charBooks.push({ name, book });
      }
    }

    const exact = charBooks.find((item) => cardId && String(item.book.source_card_id || '') === cardId);
    const primary = exact || charBooks[0] || null;
    const additionalNames = [];
    if (primary) {
      for (const item of charBooks) {
        if (item.name !== primary.name && additionalNames.indexOf(item.name) < 0) additionalNames.push(item.name);
      }
    }

    return {
      primaryName: primary ? primary.name : null,
      additionalNames,
      globalNames,
      booksByName,
    };
  }

  /**
   * 汇总多本世界书的 token 预算：0 表示「不限制」（酒馆约定），优先于其它值。
   * 注意不能用 `budget || 2048`：那会把 0 吞成 2048。
   */
  function resolveTokenBudget(books, fallback, minimum) {
    const list = Array.isArray(books) ? books : [];
    const floor = Number.isFinite(Number(minimum)) ? Number(minimum) : 512;
    const values = list
      .map((book) => {
        const raw = book ? book.token_budget : undefined;
        // null / undefined / 空串表示「没配」，按缺省处理；只有数字 0 才是「不限制」
        if (raw === undefined || raw === null || raw === '') return NaN;
        return Number(raw);
      })
      .filter((num) => Number.isFinite(num) && num >= 0);
    if (!values.length) {
      const fb = Number(fallback);
      return Number.isFinite(fb) && fb >= 0 ? fb : 2048;
    }
    if (values.indexOf(0) >= 0) return 0;
    return Math.max(floor, ...values);
  }

  /**
   * 统一世界书预算解析：
   * - 默认保持 Veyra 旧行为：按单本 token_budget（0/缺省=不限制）。
   * - 只有显式开启 world_info_use_global_budget 时才按酒馆的上下文百分比/上限计算。
   */
  function resolveWorldInfoBudget(books, options) {
    const opts = options || {};
    const settings = (opts.settings && typeof opts.settings === 'object') ? opts.settings : {};
    const maxContext = Number(opts.maxContext);
    if (settings.world_info_use_global_budget === true && Number.isFinite(maxContext) && maxContext > 0) {
      const pct = toNumber(settings.world_info_budget, 25);
      let budget = Math.round(pct * maxContext / 100) || 1;
      const cap = Math.max(0, toNumber(settings.world_info_budget_cap, 0));
      if (cap > 0 && budget > cap) budget = cap;
      return { tokenBudget: Math.max(1, Math.trunc(budget)), source: 'global' };
    }
    const list = Array.isArray(books) ? books : [];
    const values = list
      .map((book) => {
        const raw = book ? book.token_budget : undefined;
        if (raw === undefined || raw === null || raw === '') return NaN;
        return Number(raw);
      })
      .filter((num) => Number.isFinite(num) && num >= 0);
    if (!values.length || values.indexOf(0) >= 0) return { tokenBudget: 0, source: 'book' };
    return { tokenBudget: Math.max(512, ...values), source: 'book' };
  }

  // ── MVU 的 [InitVar] 初始变量词条 ────────────────────────────────────────
  const INIT_VAR_MARK = /\[\s*init\s*var\s*\]/i;

  /** 解析 [InitVar] 正文：支持裸 JSON 与 ```json 代码块围栏。 */
  function parseInitVarJson(raw) {
    let text = String(raw || '').trim();
    if (!text) return null;
    const fenced = /^```[^\n]*\n([\s\S]*?)\n?```$/.exec(text);
    if (fenced) text = fenced[1].trim();
    try {
      const parsed = JSON.parse(text);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed;
    } catch (_) {
      // 不是合法 JSON 就当没有初始变量
    }
    return null;
  }

  /**
   * 从角色卡绑定的世界书里找 comment/name 含 [InitVar] 的词条（含停用词条），
   * 与内嵌世界书共用 JSON/YAML 解析。单独加载旧版引擎时保留 JSON 兜底。
   */
  function extractInitVarFromWorldbooks(books, card) {
    const list = Array.isArray(books) ? books : [];
    let snapshot = null;
    try {
      snapshot = buildWorldbookSnapshot(list, card);
    } catch (_) {
      snapshot = null;
    }

    const seen = new Set();
    const ordered = [];
    const push = (book) => {
      if (!book || !book.name || seen.has(book.name)) return;
      seen.add(book.name);
      ordered.push(book);
    };

    // 只扫描当前卡绑定的书（主书 + 附加书）与全局启用世界书，严禁串卡读取其他角色卡专属世界书的 [InitVar]
    const boundNames = [];
    if (snapshot) {
      if (snapshot.primaryName) boundNames.push(snapshot.primaryName);
      (snapshot.additionalNames || []).forEach((name) => boundNames.push(name));
    }
    boundNames.forEach((name) => push({ name, entries: (snapshot && snapshot.booksByName[name]) || [] }));
    const cardId = card && card.id ? String(card.id) : '';
    list.filter((b) => {
      if (!b || b.deleted === true || b.enabled === false) return false;
      const scope = String(b.scope || '').toLowerCase();
      const ids = Array.isArray(b.character_ids) ? b.character_ids.map(String) : [];
      const srcId = b.source_card_id ? String(b.source_card_id) : '';
      const isCharScoped = scope === 'character' || Boolean(srcId) || ids.length > 0;
      if (isCharScoped) {
        return Boolean(cardId && (ids.includes(cardId) || (srcId && srcId === cardId)));
      }
      return true;
    }).forEach((book) => {
      const entries = Array.isArray(book.entries)
        ? book.entries
        : (book.entries && typeof book.entries === 'object' ? Object.values(book.entries) : []);
      push({ name: String(book.name || '').trim(), entries });
    });

    for (const book of ordered) {
      for (const entry of book.entries) {
        if (!entry || typeof entry !== 'object') continue;
        const label = `${entry.comment || ''} ${entry.name || ''}`;
        if (!INIT_VAR_MARK.test(label)) continue;
        const parse = globalThis.VeyraTheater?.stCompat?.variables?.parseInitVarContent || parseInitVarJson;
        const parsed = parse(entry.content);
        if (parsed) return parsed;
      }
    }
    return null;
  }

  // 每个候选只保存本次生成新产生的计时事件，不将整段聊天或整个事件表重复存到每层。
  function recordSwipeTimers(message, state, index) {
    const delta = (state?.events || []).filter(event => event.start === index);
    const key = Number(message.swipe_id) || 0;
    message.extra = { ...message.extra, loreTimers: { ...message.extra?.loreTimers, [key]: delta } };
  }

  function restoreSwipeTimers(messages, legacy) {
    const events = [];
    const stored = new Set();
    messages.forEach((message, index) => {
      const timers = message?.extra?.loreTimers;
      if (!timers) return;
      stored.add(index);
      const delta = timers[Number(message.swipe_id) || 0];
      if (Array.isArray(delta)) for (const event of delta) {
        if (event?.start === index) events.push(event);
      }
    });
    // 未记录快照的旧会话仍可读取元数据；timedState 会二次校验历史指纹。
    if (Array.isArray(legacy?.events)) for (const event of legacy.events) {
      if (event && event.start < messages.length && !stored.has(event.start)) events.push(event);
    }
    return { events };
  }

  return {
    recordSwipeTimers,
    restoreSwipeTimers,
    TOKEN_CHARS,
    POSITION_LABELS,
    normalizeEntry,
    normalizeLorebookEntries,
    matchKeyword,
    entryTitle,
    entryPositionLabel,
    extractCardLorebook,
    hasLorebookForCard,
    findCardsNeedingExtraction,
    buildTemplateWorldbooks,
    buildWorldbookSnapshot,
    worldbookEntryForSnapshot,
    resolveWorldInfoBudget,
    resolveTokenBudget,
    parseInitVarJson,
    extractInitVarFromWorldbooks,
    evaluateLorebooks,
    coerceImportedBook,
  };
});
