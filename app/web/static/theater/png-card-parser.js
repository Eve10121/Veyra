// SillyTavern Character Card V1 / V2 / V3 纯前端解析器（零依赖，PC 与离线手机共用）
// 无损保留所有 Card V2 / V3 扩展字段（character_book、alternate_greetings、system_prompt 等）。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.cardParser = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const PNG_SIG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

  function isPngBytes(bytes) {
    if (!bytes || bytes.length < 8) return false;
    for (let i = 0; i < 8; i++) {
      if (bytes[i] !== PNG_SIG[i]) return false;
    }
    return true;
  }

  function decodeBase64Utf8(b64) {
    const clean = String(b64 || '').replace(/\s+/g, '').replace(/-/g, '+').replace(/_/g, '/');
    if (typeof Buffer !== 'undefined' && typeof Buffer.from === 'function') {
      return Buffer.from(clean, 'base64').toString('utf8');
    }
    const bin = atob(clean);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    return new TextDecoder('utf-8').decode(bytes);
  }

  function readAscii(bytes, start, end) {
    let out = '';
    for (let i = start; i < end; i++) {
      out += String.fromCharCode(bytes[i]);
    }
    return out;
  }

  /**
   * 从 PNG ArrayBuffer / Uint8Array 提取 tEXt / 未压缩 iTXt 中的 ccv3 或 chara JSON。
   * 优先返回 ccv3，其次 chara。
   */
  function extractPngCardJson(buffer) {
    const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    if (!isPngBytes(bytes)) {
      throw new Error('不是有效的 PNG 图片文件');
    }
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let offset = 8;
    const found = {};

    while (offset + 12 <= bytes.length) {
      const length = view.getUint32(offset, false);
      const type = readAscii(bytes, offset + 4, offset + 8);
      const dataStart = offset + 8;
      const dataEnd = dataStart + length;
      if (dataEnd + 4 > bytes.length) break;

      if (type === 'tEXt') {
        let nul = -1;
        for (let i = dataStart; i < dataEnd; i++) {
          if (bytes[i] === 0) {
            nul = i;
            break;
          }
        }
        if (nul > dataStart) {
          const keyword = readAscii(bytes, dataStart, nul).toLowerCase();
          if (keyword === 'ccv3' || keyword === 'chara') {
            found[keyword] = readAscii(bytes, nul + 1, dataEnd);
          }
        }
      } else if (type === 'iTXt') {
        let nul = -1;
        for (let i = dataStart; i < dataEnd; i++) {
          if (bytes[i] === 0) {
            nul = i;
            break;
          }
        }
        if (nul > dataStart && nul + 2 < dataEnd) {
          const keyword = readAscii(bytes, dataStart, nul).toLowerCase();
          const compressionFlag = bytes[nul + 1];
          if ((keyword === 'ccv3' || keyword === 'chara') && compressionFlag === 0) {
            // keyword \0 compFlag(1) compMethod(1) langTag \0 transKey \0 text
            let p = nul + 3;
            while (p < dataEnd && bytes[p] !== 0) p++;
            p++;
            while (p < dataEnd && bytes[p] !== 0) p++;
            p++;
            if (p <= dataEnd) {
              found[keyword] = new TextDecoder('utf-8').decode(bytes.subarray(p, dataEnd));
            }
          }
        }
      } else if (type === 'IEND') {
        break;
      }

      offset = dataEnd + 4; // skip CRC
    }

    const rawB64 = found.ccv3 || found.chara;
    if (!rawB64) {
      throw new Error('这张 PNG 图片里没有找到 SillyTavern 角色卡数据（chara / ccv3）');
    }

    let text = '';
    try {
      text = decodeBase64Utf8(rawB64);
    } catch (_) {
      throw new Error('角色卡 Base64 数据损坏，无法解码');
    }
    try {
      return JSON.parse(text);
    } catch (_) {
      throw new Error('角色卡 JSON 格式损坏，无法解析');
    }
  }

  /**
   * 将 V1 / V2 / V3 任意角色卡对象无损规范化为 Veyra 同步外层包装。
   * 关键：不丢弃 data 中任何未知字段（如 character_book、alternate_greetings、extensions 等）。
   */
  function normalizeCardObject(raw, options) {
    if (!raw || typeof raw !== 'object') {
      throw new Error('角色卡内容无效');
    }
    const opts = options || {};
    let spec = 'chara_card_v2';
    let specVersion = '2.0';
    let data = null;

    if (raw.data && typeof raw.data === 'object') {
      // V2 / V3 包装结构
      spec = raw.spec === 'chara_card_v3' ? 'chara_card_v3' : 'chara_card_v2';
      specVersion = String(raw.spec_version || (spec === 'chara_card_v3' ? '3.0' : '2.0'));
      data = Object.assign({}, raw.data);
    } else {
      // V1 扁平结构：保留所有原始键，补齐 V2 常用默认键
      data = Object.assign({}, raw);
    }

    const name = String(data.name || '').trim();
    if (!name) {
      throw new Error('角色卡缺少角色名（name）');
    }
    data.name = name;
    if (typeof data.description !== 'string') data.description = String(data.description || '');
    if (typeof data.personality !== 'string') data.personality = String(data.personality || '');
    if (typeof data.scenario !== 'string') data.scenario = String(data.scenario || '');
    if (typeof data.first_mes !== 'string') data.first_mes = String(data.first_mes || '');
    if (typeof data.mes_example !== 'string') data.mes_example = String(data.mes_example || '');
    if (!Array.isArray(data.tags)) data.tags = [];
    if (!Array.isArray(data.alternate_greetings)) data.alternate_greetings = [];
    if (typeof data.extensions !== 'object' || data.extensions === null) data.extensions = {};

    const record = {
      spec: spec,
      spec_version: specVersion,
      data: data,
      avatar_data_url: typeof opts.avatarDataUrl === 'string' ? opts.avatarDataUrl : (raw.avatar_data_url || ''),
    };
    if (opts.id) record.id = opts.id;
    return record;
  }

  function parsePngCard(buffer, options) {
    const raw = extractPngCardJson(buffer);
    return normalizeCardObject(raw, options);
  }

  function parseJsonCard(text, options) {
    let parsed = null;
    try {
      parsed = typeof text === 'string' ? JSON.parse(text) : text;
    } catch (_) {
      throw new Error('JSON 文件格式错误，无法解析角色卡');
    }
    return normalizeCardObject(parsed, options);
  }

  /**
   * 浏览器端压缩图片为 Data URL（用于角色卡头像或剧场背景，避开 COEP 跨域问题）。
   */
  function fileToResizedDataUrl(fileOrBlob, maxDim, quality) {
    const limit = maxDim || 512;
    const q = quality || 0.86;
    return new Promise((resolve, reject) => {
      if (typeof FileReader === 'undefined' || typeof Image === 'undefined') {
        resolve('');
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('读取图片失败'));
      reader.onload = () => {
        const src = String(reader.result || '');
        const img = new Image();
        img.onerror = () => resolve(src);
        img.onload = () => {
          const w = img.naturalWidth || img.width || limit;
          const h = img.naturalHeight || img.height || limit;
          const scale = Math.min(1, limit / Math.max(w, h));
          const tw = Math.max(1, Math.round(w * scale));
          const th = Math.max(1, Math.round(h * scale));
          try {
            const canvas = document.createElement('canvas');
            canvas.width = tw;
            canvas.height = th;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(img, 0, 0, tw, th);
            let out = canvas.toDataURL('image/webp', q);
            if (!out || !out.startsWith('data:image/webp')) {
              out = canvas.toDataURL('image/png');
            }
            resolve(out);
          } catch (_) {
            resolve(src);
          }
        };
        img.src = src;
      };
      reader.readAsDataURL(fileOrBlob);
    });
  }

  return {
    isPngBytes,
    extractPngCardJson,
    normalizeCardObject,
    parsePngCard,
    parseJsonCard,
    fileToResizedDataUrl,
  };
});
