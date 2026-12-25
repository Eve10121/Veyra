// 剧场差分立绘引擎（纯 JS 零依赖，PC 与 Android 离线端共用）
// 职责：
// 1. 从角色卡已安全导入的 card_assets 中提取差分立绘（CharX / Card V3）。
// 2. 支持中英文表情别名匹配与从回复文本中识别表情标签/情绪线索。
// 3. 持久化悬浮立绘窗与侧边立绘栏的显示偏好。
// 安全边界：仅接受已通过位图魔数验证的 data:image/(png|jpeg|webp|gif);base64 URL，绝不加载外部链接或 SVG。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.spriteEngine = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const PREFS_KEY = 'veyra_theater_sprite_prefs_v1';
  const SAFE_DATA_URL_RE = /^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i;

  const EXPLICIT_SPRITE_TYPES = new Set(['emotion', 'sprite', 'expression', 'portrait']);
  const NON_SPRITE_TYPES = new Set(['icon', 'background', 'bg', 'user_icon', 'avatar']);
  const DEFAULT_NAMES = new Set(['neutral', 'default', 'normal', 'idle', 'base', '默认', '普通', '平静', '常驻']);

  // 酒馆 GoEmotions 28 表情 + 常见视觉小说中英文别名分组
  const EMOTION_GROUPS = [
    ['neutral', 'default', 'normal', 'calm', 'idle', '默认', '普通', '平静', '面无表情'],
    ['happy', 'joy', 'smile', 'cheerful', 'glad', 'amusement', 'optimism', '开心', '高兴', '微笑', '喜悦', '愉快', '笑'],
    ['excited', 'excitement', 'thrilled', 'energetic', '兴奋', '激动', '雀跃'],
    ['shy', 'blush', 'embarrassment', 'embarrassed', 'bashful', 'flustered', '害羞', '脸红', '羞涩', '腼腆', '不好意思'],
    ['love', 'affection', 'desire', 'caring', 'admiration', 'fond', 'heart', '喜欢', '爱', '心动', '温柔', '倾慕', '深情'],
    ['angry', 'anger', 'mad', 'furious', 'rage', '生气', '愤怒', '发火', '怒'],
    ['annoyed', 'annoyance', 'irritated', 'disapproval', 'grumpy', 'pout', '烦躁', '不满', '撅嘴', '赌气', '不爽'],
    ['sad', 'sadness', 'grief', 'cry', 'crying', 'tears', 'disappointment', 'remorse', '难过', '悲伤', '伤心', '哭', '落泪', '失落', '沮丧'],
    ['surprised', 'surprise', 'shock', 'shocked', 'realization', 'amazed', '惊讶', '吃惊', '震惊', '意外'],
    ['fear', 'scared', 'afraid', 'nervous', 'nervousness', 'anxious', 'panic', '害怕', '恐惧', '紧张', '慌张', '惊慌'],
    ['confused', 'confusion', 'curiosity', 'curious', 'puzzled', 'thinking', '困惑', '疑惑', '好奇', '思考', '歪头'],
    ['smug', 'pride', 'proud', 'confident', 'teasing', 'playful', '得意', '自信', '骄傲', '坏笑', '调皮', '傲娇'],
    ['disgust', 'disgusted', 'contempt', '嫌弃', '厌恶', '恶心'],
    ['relief', 'relieved', 'grateful', 'gratitude', 'approval', '安心', '松了口气', '感激', '赞许', '放心'],
  ];

  // 构建 token -> group index 索引表
  const ALIAS_TO_GROUP = new Map();
  EMOTION_GROUPS.forEach((group, idx) => {
    group.forEach((word) => {
      ALIAS_TO_GROUP.set(word.toLowerCase(), idx);
    });
  });

  // 轻量正文情绪线索（仅在角色卡本身没有显式表情标签时作兜底）
  const TEXT_CUES = [
    { group: 'shy', re: /(脸颊泛红|脸红|双颊绯红|耳根发红|羞涩|害羞|不好意思|blush(?:es|ed|ing)?|flustered|bashful)/i },
    { group: 'angry', re: /(怒视|愤怒|生气|咬牙切齿|冷哼一声|发火|furious|glar(?:es|ed|ing)|angry|snaps?\s+angrily)/i },
    { group: 'sad', re: /(眼眶微红|落泪|眼泪|哽咽|悲伤|难过|哭泣|失落|tears?\s+well|sobb(?:s|ed|ing)|crying|heartbroken|sadly)/i },
    { group: 'surprised', re: /(瞪大双眼|瞳孔骤缩|大吃一惊|惊讶|震惊|愣住|widened?\s+(?:her|his|their)\s+eyes|gasped?|surprised|shocked)/i },
    { group: 'fear', re: /(瑟瑟发抖|害怕|惊慌|恐惧|浑身颤抖|紧张地|trembl(?:es|ed|ing)|shiver(?:s|ed|ing)|scared|terrified|panick)/i },
    { group: 'smug', re: /(得意地笑|嘴角勾起|坏笑|挑眉|骄傲地|smirk(?:s|ed|ing)?|smugly|grin(?:s|ned|ning)\s+playfully)/i },
    { group: 'love', re: /(温柔地笑|眼神柔和|满眼爱意|深情地|倾慕|affectionately|lovingly|tender\s+smile)/i },
    { group: 'excited', re: /(兴奋地|双眼放光|激动地|雀跃|eyes?\s+lit\s+up|excitedly|thrilled)/i },
    { group: 'confused', re: /(歪了歪头|疑惑|困惑|不解地|tilts?\s+(?:her|his|their)\s+head|puzzled|confused)/i },
    { group: 'annoyed', re: /(鼓起脸颊|撅起嘴|不满地|翻了个白眼|pout(?:s|ed|ing)|annoyed|rolls?\s+(?:her|his|their)\s+eyes)/i },
    { group: 'happy', re: /(笑着|微笑|露出一抹笑|眉眼弯弯|开心地|高兴地|smil(?:es|ed|ing)|laughs?|giggles?|cheerfully|happily)/i },
  ];

  function isSafeBitmapDataUrl(url) {
    return typeof url === 'string' && SAFE_DATA_URL_RE.test(url.trim());
  }

  function normalizeToken(raw) {
    return String(raw || '')
      .trim()
      .replace(/\.[a-z0-9]{2,5}$/i, '')
      .replace(/^[\s\-_]+|[\s\-_]+$/g, '')
      .toLowerCase();
  }

  function looksLikeSpritePath(zipPath) {
    if (!zipPath) return false;
    return /(?:^|\/)(?:emotions?|sprites?|expressions?|portraits?|standing|tachie)(?:\/|$)/i.test(String(zipPath));
  }

  function looksLikeEmotionName(name) {
    const norm = normalizeToken(name);
    if (!norm) return false;
    if (ALIAS_TO_GROUP.has(norm)) return true;
    // 支持带前缀/后缀的常见命名，如 char_happy、01_angry、smile_02
    const parts = norm.split(/[\s_\-./]+/).filter(Boolean);
    return parts.some((p) => ALIAS_TO_GROUP.has(p));
  }

  /**
   * 从角色卡提取可用的差分立绘列表。
   * 优先读取 card_assets 中显式声明为 emotion/sprite/expression/portrait 的资源，
   * 其次读取路径或命名符合表情规范的资源；若卡内只有非头像/非背景的图片资源，也自动纳入立绘候选。
   */
  function extractCardSprites(card) {
    if (!card || typeof card !== 'object') return [];
    const rawList = [];
    if (Array.isArray(card.card_assets)) rawList.push(...card.card_assets);
    if (Array.isArray(card.custom_sprites)) rawList.push(...card.custom_sprites);
    if (!rawList.length) return [];

    const explicit = [];
    const inferred = [];
    const fallback = [];

    for (let i = 0; i < rawList.length; i += 1) {
      const asset = rawList[i];
      if (!asset || typeof asset !== 'object') continue;
      if (!isSafeBitmapDataUrl(asset.data_url)) continue;

      const type = String(asset.type || 'misc').trim().toLowerCase();
      const rawName = String(asset.name || asset.original_name || `sprite_${i}`).trim();
      const cleanName = rawName.replace(/\.[a-z0-9]{2,5}$/i, '') || `sprite_${i}`;
      const zipPath = String(asset.zip_path || '');

      const entry = {
        key: String(asset.key || `${type}:${cleanName}`),
        name: cleanName,
        original_name: String(asset.original_name || cleanName),
        label: cleanName,
        type,
        data_url: asset.data_url,
        zip_path: zipPath,
        isDefault: false,
      };

      if (EXPLICIT_SPRITE_TYPES.has(type)) {
        explicit.push(entry);
      } else if (!NON_SPRITE_TYPES.has(type) && (looksLikeSpritePath(zipPath) || looksLikeEmotionName(cleanName))) {
        inferred.push(entry);
      } else if (!NON_SPRITE_TYPES.has(type)) {
        fallback.push(entry);
      }
    }

    const chosen = explicit.length
      ? explicit.concat(inferred)
      : (inferred.length ? inferred : fallback);

    // 按规范化名称去重，保留先出现的条目
    const seen = new Set();
    const deduped = [];
    for (const item of chosen) {
      const norm = normalizeToken(item.name) || item.key.toLowerCase();
      if (seen.has(norm)) continue;
      seen.add(norm);
      deduped.push(item);
    }

    if (!deduped.length) return [];

    let defaultIdx = deduped.findIndex((s) => DEFAULT_NAMES.has(normalizeToken(s.name)));
    if (defaultIdx < 0) defaultIdx = 0;
    deduped[defaultIdx].isDefault = true;
    return deduped;
  }

  function getDefaultSprite(sprites) {
    if (!Array.isArray(sprites) || !sprites.length) return null;
    return sprites.find((s) => s && s.isDefault) || sprites[0];
  }

  /**
   * 按名称或中英文情绪别名匹配差分立绘。
   */
  function matchSpriteByName(sprites, query) {
    if (!Array.isArray(sprites) || !sprites.length) return null;
    const raw = String(query || '').trim();
    if (!raw) return null;
    const norm = normalizeToken(raw);
    if (!norm) return null;

    // 1. 精确匹配 name / key / original_name
    for (const s of sprites) {
      if (
        normalizeToken(s.name) === norm
        || normalizeToken(s.original_name) === norm
        || String(s.key || '').toLowerCase() === raw.toLowerCase()
      ) {
        return s;
      }
    }

    // 2. 同义表情组匹配（中英文互通）
    const qGroup = ALIAS_TO_GROUP.get(norm);
    if (qGroup !== undefined) {
      for (const s of sprites) {
        const sNorm = normalizeToken(s.name);
        if (ALIAS_TO_GROUP.get(sNorm) === qGroup) return s;
        const parts = sNorm.split(/[\s_\-./]+/).filter(Boolean);
        if (parts.some((p) => ALIAS_TO_GROUP.get(p) === qGroup)) return s;
      }
    }

    // 3. 子串兜底（如 query="happy" 匹配 "char_happy_01"）
    for (const s of sprites) {
      const sNorm = normalizeToken(s.name);
      if (sNorm.includes(norm) || (norm.length >= 2 && norm.includes(sNorm))) {
        return s;
      }
    }
    return null;
  }

  /**
   * 从角色回复文本中识别应切换的差分立绘。
   * 优先级：显式标签（取最后一次出现） > 方括号直写表情名 > 末尾情绪线索兜底。
   */
  function detectExpressionFromText(text, sprites) {
    if (!text || !Array.isArray(sprites) || !sprites.length) return null;
    const src = String(text);

    // 1. 显式标签：[expression: happy] / [emotion: shy] / [sprite: angry] / [表情: 开心] / <expression>happy</expression> / {{img::happy}}
    const explicitPatterns = [
      /\[(?:expression|emotion|sprite|表情|立绘)\s*[:：=]\s*([^\[\]\r\n]{1,40})\]/gi,
      /<(?:expression|emotion|sprite)>([^<>\r\n]{1,40})<\/(?:expression|emotion|sprite)>/gi,
      /\{\{img::([^{}\r\n]{1,40})\}\}/gi,
    ];
    let lastMatch = null;
    let lastIndex = -1;
    for (const re of explicitPatterns) {
      let m;
      while ((m = re.exec(src)) !== null) {
        const candidate = matchSpriteByName(sprites, m[1]);
        if (candidate && m.index >= lastIndex) {
          lastIndex = m.index;
          lastMatch = candidate;
        }
      }
    }
    if (lastMatch) return lastMatch;

    // 2. 直接方括号/书名号标签：[happy] / 【害羞】
    const bracketRe = /(?:\[|【)([^\[\]【】\r\n]{1,24})(?:\]|】)/g;
    let bm;
    while ((bm = bracketRe.exec(src)) !== null) {
      const candidate = matchSpriteByName(sprites, bm[1]);
      if (candidate && bm.index >= lastIndex) {
        lastIndex = bm.index;
        lastMatch = candidate;
      }
    }
    if (lastMatch) return lastMatch;

    // 3. 轻量文本情绪线索（只扫描末尾 420 字，避免被前文回忆误导）
    const tail = src.slice(-420);
    for (const cue of TEXT_CUES) {
      if (cue.re.test(tail)) {
        const candidate = matchSpriteByName(sprites, cue.group);
        if (candidate) return candidate;
      }
    }
    return null;
  }

  function defaultPrefs() {
    return {
      mode: 'float',      // 'float' | 'side' | 'hidden'
      collapsed: false,   // 悬浮窗折叠为胶囊
      size: 'md',         // 'sm' | 'md' | 'lg'
      x: null,            // 0..1 相对水平位置（拖拽后记录）
      y: null,            // 0..1 相对垂直位置（拖拽后记录）
      autoDetect: true,   // 根据助手回复自动切换表情
    };
  }

  function loadSpritePrefs() {
    const base = defaultPrefs();
    try {
      if (typeof localStorage === 'undefined') return base;
      const raw = localStorage.getItem(PREFS_KEY);
      if (!raw) return base;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object') return base;
      const mode = (parsed.mode === 'side' || parsed.mode === 'hidden') ? parsed.mode : 'float';
      const size = (parsed.size === 'sm' || parsed.size === 'lg') ? parsed.size : 'md';
      return {
        mode,
        collapsed: Boolean(parsed.collapsed),
        size,
        x: typeof parsed.x === 'number' && Number.isFinite(parsed.x) ? Math.max(0, Math.min(1, parsed.x)) : null,
        y: typeof parsed.y === 'number' && Number.isFinite(parsed.y) ? Math.max(0, Math.min(1, parsed.y)) : null,
        autoDetect: parsed.autoDetect !== false,
      };
    } catch (_) {
      return base;
    }
  }

  function saveSpritePrefs(prefs) {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.setItem(PREFS_KEY, JSON.stringify(Object.assign(defaultPrefs(), prefs || {})));
    } catch (_) { /* 忽略配额错误 */ }
  }

  return {
    PREFS_KEY,
    isSafeBitmapDataUrl,
    extractCardSprites,
    getDefaultSprite,
    matchSpriteByName,
    detectExpressionFromText,
    loadSpritePrefs,
    saveSpritePrefs,
  };
});
