// 剧场模型 Token 精确计数器（纯 JS Byte-Level BPE，支持 OpenAI cl100k_base；PC 与 Android 离线端共用）
// - 命中 cl100k_base 对应模型（gpt-4 / gpt-4-turbo / gpt-3.5-turbo 等）时，使用真实 BPE 词表精确计数。
// - 未命中或词表尚未加载时，自动回退到可预测的字符估算器并明确标注 counting: 'estimate'。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.tokenCounter = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  // 等价于 OpenAI cl100k_base 官方 pat_str（将 (?i:...) 展开为显式大小写字符类以兼容标准 JS RegExp）
  const CL100K_PRETOKEN_RE = /'[sS]|'[tT]|'[rR][eE]|'[vV][eE]|'[mM]|'[lL][lL]|'[dD]|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+/gu;

  const MAX_CHUNK_CACHE = 8192;

  let cl100kRanks = null;
  let cl100kLoadPromise = null;
  let cl100kLoadError = null;
  const cl100kChunkCache = new Map();

  function bytesToLatin1(bytes) {
    let out = '';
    for (let i = 0; i < bytes.length; i += 1) {
      out += String.fromCharCode(bytes[i]);
    }
    return out;
  }

  function decodeBase64ToLatin1(b64) {
    if (typeof Buffer !== 'undefined' && typeof Buffer.from === 'function') {
      return Buffer.from(b64, 'base64').toString('latin1');
    }
    return atob(b64);
  }

  function encodeUtf8Bytes(text) {
    if (typeof TextEncoder !== 'undefined') {
      return new TextEncoder().encode(text);
    }
    if (typeof Buffer !== 'undefined') {
      const buf = Buffer.from(text, 'utf8');
      return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
    }
    throw new Error('当前环境不支持 UTF-8 编码');
  }

  /**
   * 解析 tiktoken cl100k_base.json 紧凑词表为 Map<latin1Bytes, rank>。
   */
  function parseTiktokenRanks(jsonObj) {
    if (!jsonObj || typeof jsonObj.bpe_ranks !== 'string') {
      throw new Error('无效的 cl100k_base 词表格式');
    }
    const ranks = new Map();
    const lines = jsonObj.bpe_ranks.split('\n');
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      const parts = line.split(' ');
      if (parts[0] !== '!' || parts.length < 3) continue;
      let rank = Number.parseInt(parts[1], 10);
      if (!Number.isFinite(rank)) continue;
      for (let i = 2; i < parts.length; i += 1) {
        const tokB64 = parts[i];
        if (!tokB64) continue;
        ranks.set(decodeBase64ToLatin1(tokB64), rank);
        rank += 1;
      }
    }
    if (ranks.size < 100000) {
      throw new Error(`cl100k_base 词表不完整（仅 ${ranks.size} 项）`);
    }
    return ranks;
  }

  /**
   * 在 Node.js 下同步尝试加载内置 vendor/cl100k_base.json。
   */
  function tryLoadNodeSync() {
    if (cl100kRanks) return cl100kRanks;
    if (typeof module === 'object' && module.exports && typeof require === 'function') {
      try {
        const data = require('./vendor/cl100k_base.json');
        cl100kRanks = parseTiktokenRanks(data);
        cl100kLoadError = null;
        return cl100kRanks;
      } catch (err) {
        cl100kLoadError = err;
        return null;
      }
    }
    return null;
  }

  /**
   * 直接注入已解析或原始词表 JSON（用于测试或自定义加载）。
   */
  function loadCl100kData(jsonObj) {
    cl100kRanks = parseTiktokenRanks(jsonObj);
    cl100kChunkCache.clear();
    cl100kLoadError = null;
    return cl100kRanks.size;
  }

  function detectDefaultVocabUrl() {
    if (typeof document !== 'undefined') {
      const scripts = document.querySelectorAll('script[src]');
      for (const s of scripts) {
        const src = String(s.getAttribute('src') || '');
        if (/token-counter\.js(\?|$)/.test(src)) {
          return src.replace(/token-counter\.js(\?.*)?$/, 'vendor/cl100k_base.json');
        }
      }
    }
    return '/static/theater/vendor/cl100k_base.json';
  }

  /**
   * 异步预加载 cl100k_base 词表（浏览器/Android 离线 WebView 共用；Node 下同步完成）。
   */
  async function preload(customUrl) {
    if (cl100kRanks) return true;
    if (tryLoadNodeSync()) return true;
    if (cl100kLoadPromise) return cl100kLoadPromise;
    if (typeof fetch !== 'function') return false;

    const url = customUrl || detectDefaultVocabUrl();
    cl100kLoadPromise = (async () => {
      try {
        const resp = await fetch(url);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        cl100kRanks = parseTiktokenRanks(data);
        cl100kChunkCache.clear();
        cl100kLoadError = null;
        return true;
      } catch (err) {
        cl100kLoadError = err;
        return false;
      } finally {
        cl100kLoadPromise = null;
      }
    })();
    return cl100kLoadPromise;
  }

  /**
   * 标准 Byte-Level BPE 合并（对单个预分词字节片段返回合并后的 token ID 数组）。
   */
  function bpeEncodeBytes(bytes, ranks) {
    if (!bytes.length) return [];
    const fullKey = bytesToLatin1(bytes);
    const direct = ranks.get(fullKey);
    if (direct !== undefined) return [direct];

    const cached = cl100kChunkCache.get(fullKey);
    if (cached) return cached;

    let parts = new Array(bytes.length);
    for (let i = 0; i < bytes.length; i += 1) {
      parts[i] = String.fromCharCode(bytes[i]);
    }

    while (parts.length > 1) {
      let minRank = Infinity;
      let minIdx = -1;
      for (let i = 0; i < parts.length - 1; i += 1) {
        const pairRank = ranks.get(parts[i] + parts[i + 1]);
        if (pairRank !== undefined && pairRank < minRank) {
          minRank = pairRank;
          minIdx = i;
        }
      }
      if (minIdx < 0) break;
      const merged = parts[minIdx] + parts[minIdx + 1];
      const next = [];
      let i = 0;
      while (i < parts.length) {
        if (i < parts.length - 1 && parts[i] === parts[minIdx] && parts[i + 1] === parts[minIdx + 1]) {
          next.push(merged);
          i += 2;
        } else {
          next.push(parts[i]);
          i += 1;
        }
      }
      parts = next;
    }

    const ids = new Array(parts.length);
    for (let i = 0; i < parts.length; i += 1) {
      const id = ranks.get(parts[i]);
      ids[i] = id !== undefined ? id : 0;
    }

    if (cl100kChunkCache.size >= MAX_CHUNK_CACHE) {
      cl100kChunkCache.clear();
    }
    cl100kChunkCache.set(fullKey, ids);
    return ids;
  }

  function encodeCl100k(text) {
    const ranks = cl100kRanks || tryLoadNodeSync();
    if (!ranks) {
      throw new Error('cl100k_base 词表尚未加载');
    }
    const str = String(text || '');
    if (!str) return [];
    const out = [];
    CL100K_PRETOKEN_RE.lastIndex = 0;
    let match;
    while ((match = CL100K_PRETOKEN_RE.exec(str)) !== null) {
      const chunk = match[0];
      if (!chunk) continue;
      const bytes = encodeUtf8Bytes(chunk);
      const ids = bpeEncodeBytes(bytes, ranks);
      for (let i = 0; i < ids.length; i += 1) out.push(ids[i]);
    }
    return out;
  }

  function countCl100kText(text) {
    return encodeCl100k(text).length;
  }

  /**
   * 字符级回退估算器（无匹配精确词表时使用）。
   */
  function estimateTextTokens(text) {
    const str = String(text || '');
    if (!str) return 0;
    const ascii = (str.match(/[\x00-\x7f]/g) || []).length;
    return Math.ceil(ascii / 3) + (str.length - ascii);
  }

  function estimateMessageTokens(message) {
    const msg = message || {};
    const text = String(msg.content || '') + (msg.name || '');
    return 4 + estimateTextTokens(text);
  }

  /**
   * 按模型名称解析应使用的计数器类型。
   * 只对真实使用 cl100k_base 词表的模型声明精确计数，其余模型诚实回退为估算。
   */
  function resolveModelTokenizer(modelName) {
    const raw = String(modelName || '').trim().toLowerCase();
    // 兼容 "openai/gpt-4-turbo" 等带 provider 前缀的写法
    const normalized = raw.includes('/') ? raw.slice(raw.lastIndexOf('/') + 1) : raw;

    const isCl100k = Boolean(
      normalized === 'cl100k_base'
      || normalized.startsWith('gpt-3.5')
      || normalized.startsWith('gpt-35')
      || (normalized.startsWith('gpt-4') && !/^gpt-4(?:o|\.1|\.5)/.test(normalized))
      || normalized.startsWith('text-embedding-ada-002')
      || normalized.startsWith('text-embedding-3')
    );

    if (isCl100k) {
      const ready = Boolean(cl100kRanks || tryLoadNodeSync());
      if (ready) {
        return {
          mode: 'exact',
          tokenizer: 'cl100k_base',
          model: raw || 'cl100k_base',
          label: '精确 (cl100k_base)',
          reason: '',
        };
      }
      return {
        mode: 'estimate',
        tokenizer: 'heuristic',
        model: raw,
        label: '估算（cl100k_base 词表加载中）',
        reason: 'cl100k_base 词表尚未加载完成，暂用字符估算',
      };
    }

    return {
      mode: 'estimate',
      tokenizer: 'heuristic',
      model: raw,
      label: '估算（无匹配计数器）',
      reason: raw ? `模型 ${raw} 未接入专用词表，使用字符估算` : '未指定模型，使用字符估算',
    };
  }

  /**
   * 为单次请求构造计数器句柄（供 prompt-pipeline.js 与测试直接调用）。
   */
  function createCounter(modelName) {
    const info = resolveModelTokenizer(modelName);
    if (info.mode === 'exact' && info.tokenizer === 'cl100k_base') {
      return {
        mode: 'exact',
        tokenizer: 'cl100k_base',
        label: info.label,
        reason: '',
        replyPrimingTokens: 3,
        countText(text) {
          return countCl100kText(text);
        },
        countMessage(message) {
          const msg = message || {};
          // OpenAI Chat Completion (gpt-4 / gpt-3.5-turbo-0613+) 标准消息开销：
          // 每条消息 3 tokens + role + content；若有 name 字段额外 +1 + name
          let total = 3;
          total += countCl100kText(msg.role || 'user');
          total += countCl100kText(msg.content || '');
          if (msg.name) {
            total += 1 + countCl100kText(msg.name);
          }
          return total;
        },
        countTools(tools) {
          if (!Array.isArray(tools) || !tools.length) return 0;
          // 工具定义序列化按 JSON 精确计入 + 基础工具块包装开销
          return 10 + countCl100kText(JSON.stringify(tools));
        },
      };
    }

    return {
      mode: 'estimate',
      tokenizer: 'heuristic',
      label: info.label,
      reason: info.reason,
      replyPrimingTokens: 0,
      countText(text) {
        return estimateTextTokens(text);
      },
      countMessage(message) {
        return estimateMessageTokens(message);
      },
      countTools(tools) {
        if (!Array.isArray(tools) || !tools.length) return 0;
        return estimateMessageTokens({ content: JSON.stringify(tools) });
      },
    };
  }

  return {
    preload,
    loadCl100kData,
    isCl100kReady: () => Boolean(cl100kRanks || tryLoadNodeSync()),
    getLastLoadError: () => cl100kLoadError,
    resolveModelTokenizer,
    encodeCl100k,
    countCl100kText,
    estimateTextTokens,
    estimateMessageTokens,
    createCounter,
  };
});
