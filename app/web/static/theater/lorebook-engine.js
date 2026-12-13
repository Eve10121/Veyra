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
  };
  const POSITION_BY_NUM = ['before_char', 'after_char', 'an_top', 'an_bottom', 'at_depth'];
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
      if (POSITION_MAP[key]) return POSITION_MAP[key];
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
    const selectiveLogic = toNumber(
      e.selectiveLogic !== undefined ? e.selectiveLogic
        : (e.selective_logic !== undefined ? e.selective_logic : 0),
      0
    );
    const order = toNumber(
      e.insertion_order !== undefined ? e.insertion_order : (e.order !== undefined ? e.order : DEFAULT_ORDER),
      DEFAULT_ORDER
    );
    const position = normalizePosition(e.position);
    const depth = toNumber(e.depth !== undefined ? e.depth : ext.depth, 4);
    const role = normalizeRole(e.role !== undefined ? e.role : ext.role);

    return {
      uid: e.uid !== undefined ? e.uid : index,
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
      caseSensitive: Boolean(e.case_sensitive !== undefined ? e.case_sensitive : e.caseSensitive),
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
  function matchKeyword(text, keyword, caseSensitive) {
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
    if (caseSensitive) return haystackRaw.indexOf(needle) >= 0;
    return haystackRaw.toLowerCase().indexOf(needle.toLowerCase()) >= 0;
  }

  function hitsAny(text, keywords, caseSensitive) {
    for (const kw of keywords) {
      if (matchKeyword(text, kw, caseSensitive)) return true;
    }
    return false;
  }

  function countHits(text, keywords, caseSensitive) {
    let hits = 0;
    for (const kw of keywords) {
      if (matchKeyword(text, kw, caseSensitive)) hits += 1;
    }
    return hits;
  }

  function secondaryOk(entry, text) {
    if (!entry.selective || !entry.secondaryKeys.length) return true;
    const hits = countHits(text, entry.secondaryKeys, entry.caseSensitive);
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
    const out = [];
    const list = Array.isArray(books) ? books : [];
    const cardId = String((card && card.id) || '');
    for (const book of list) {
      if (!book || typeof book !== 'object') continue;
      if (book.enabled === false || book.deleted === true) continue;
      const scope = String(book.scope || 'global');
      const bound = Array.isArray(book.character_ids) ? book.character_ids.map(String) : [];
      if (scope !== 'global' && !(cardId && bound.indexOf(cardId) >= 0)) continue;
      for (const entry of normalizeLorebookEntries(book)) {
        if (!entry.enabled) continue;
        if (!entry.content.trim()) continue;
        out.push(entry);
      }
    }

    const embedded = skipEmbedded ? null : (card && card.data && card.data.character_book);
    if (embedded && typeof embedded === 'object') {
      for (const entry of normalizeLorebookEntries(embedded)) {
        if (!entry.enabled) continue;
        if (!entry.content.trim()) continue;
        out.push(entry);
      }
    }
    return out;
  }

  function estimateTokens(text) {
    return Math.ceil(String(text || '').length / TOKEN_CHARS);
  }

  /**
   * 世界书求值：关键词触发 → 递归扫描 → token 预算截断 → 按插入位置分组。
   * 返回 { beforeChar, afterChar, anBefore, anAfter, atDepth, activatedCount }。
   */
  function evaluateLorebooks(options) {
    const opts = options || {};
    const scanDepth = Math.max(0, Math.trunc(toNumber(opts.scanDepth, 4)));
    const tokenBudget = Math.max(0, Math.trunc(toNumber(opts.tokenBudget, 2048)));
    const recursiveScanning = opts.recursiveScanning !== false;
    const maxRecursionDepth = Math.max(0, Math.trunc(toNumber(opts.maxRecursionDepth, 3)));
    const substitute = typeof opts.substituteParams === 'function' ? opts.substituteParams : (s) => s;

    const messages = Array.isArray(opts.messages) ? opts.messages : [];
    const recent = scanDepth > 0 ? messages.slice(-scanDepth) : [];
    let scanText = recent.map(messageContent).filter(Boolean).join('\n');

    // 关键：内嵌世界书一旦被提取进世界书库（哪怕用户停用或软删除），就完全以库里那条为准，
    // 不再读 card.data.character_book —— 否则同一批词条会被注入两遍，而且关不掉。
    const cardId = String((opts.card && opts.card.id) || '');
    const embeddedCovered = cardId ? hasLorebookForCard(opts.books, cardId) : false;
    const candidates = collectEntries(opts.books, opts.card, { skipEmbedded: embeddedCovered })
      .map((entry, index) => Object.assign(entry, { __key: index }));
    const activated = [];
    const activatedKeys = new Set();

    const matches = (entry, text) => {
      if (entry.constant) return true;
      if (!entry.keys.length) return false;
      if (!hitsAny(text, entry.keys, entry.caseSensitive)) return false;
      return secondaryOk(entry, text);
    };

    for (const entry of candidates) {
      if (activatedKeys.has(entry.__key)) continue;
      if (matches(entry, scanText)) {
        activatedKeys.add(entry.__key);
        activated.push(entry);
      }
    }

    // 递归扫描：用刚激活的词条正文继续找下一批（activatedKeys 防重复与死循环）
    if (recursiveScanning) {
      let frontier = activated.filter((e) => e.constant !== true);
      let round = 0;
      while (frontier.length && round < maxRecursionDepth) {
        round += 1;
        const freshText = frontier.map((e) => e.content).filter(Boolean).join('\n');
        if (!freshText) break;
        const next = [];
        for (const entry of candidates) {
          if (activatedKeys.has(entry.__key)) continue;
          if (!matches(entry, freshText)) continue;
          activatedKeys.add(entry.__key);
          activated.push(entry);
          if (entry.constant !== true) next.push(entry);
        }
        if (!next.length) break;
        frontier = next;
      }
    }

    // 预算截断：constant 优先，其次 order 从大到小
    const ranked = activated.slice().sort((a, b) => {
      if (a.constant !== b.constant) return a.constant ? -1 : 1;
      return b.order - a.order;
    });
    const kept = [];
    let used = 0;
    for (const entry of ranked) {
      const cost = estimateTokens(entry.content);
      if (tokenBudget > 0 && used + cost > tokenBudget) continue;
      used += cost;
      kept.push(entry);
    }

    const beforeChar = [];
    const afterChar = [];
    const anBefore = [];
    const anAfter = [];
    const atDepth = [];
    for (const entry of kept) {
      const content = String(substitute(entry.content) || '');
      if (!content.trim()) continue;
      if (entry.position === 'after_char') afterChar.push(entry);
      else if (entry.position === 'an_top') anBefore.push(entry);
      else if (entry.position === 'an_bottom') anAfter.push(entry);
      else if (entry.position === 'at_depth') {
        atDepth.push({
          depth: entry.depth,
          role: entry.role,
          content,
          order: entry.order,
        });
      } else beforeChar.push(entry);
    }

    const ordered = (list) => list
      .sort((a, b) => a.order - b.order)
      .map((e) => String(substitute(e.content) || ''))
      .filter((text) => text.trim());

    atDepth.sort((a, b) => a.order - b.order);

    return {
      beforeChar: ordered(beforeChar),
      afterChar: ordered(afterChar),
      anBefore: ordered(anBefore),
      anAfter: ordered(anAfter),
      atDepth,
      activatedCount: kept.length,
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
   * 解析成初始变量对象；找不到或正文不是 JSON 对象时返回 null。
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

    // 先卡绑定的书（主书 + 附加书），再兜底全库：MVU 的 [InitVar] 词条辨识度足够高
    const boundNames = [];
    if (snapshot) {
      if (snapshot.primaryName) boundNames.push(snapshot.primaryName);
      (snapshot.additionalNames || []).forEach((name) => boundNames.push(name));
    }
    boundNames.forEach((name) => push({ name, entries: (snapshot && snapshot.booksByName[name]) || [] }));
    list.filter((b) => b && b.deleted !== true).forEach((book) => {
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
        const parsed = parseInitVarJson(entry.content);
        if (parsed) return parsed;
      }
    }
    return null;
  }

  return {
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
    buildWorldbookSnapshot,
    worldbookEntryForSnapshot,
    resolveTokenBudget,
    parseInitVarJson,
    extractInitVarFromWorldbooks,
    evaluateLorebooks,
    coerceImportedBook,
  };
});
