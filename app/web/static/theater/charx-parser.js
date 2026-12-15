// SillyTavern CharX (.charx ZIP) 与 Card V3 资源解析器（零外部依赖，PC 与 Android 离线端共用）
// 安全边界：
// 1. 仅解析 ZIP Central Directory，限制包体积、条目数、单文件/总解压体积与压缩比（防 ZIP 炸弹）。
// 2. 拒绝路径穿越（..）、绝对路径、盘符、控制字符与包内重复路径。
// 3. 只读取 card.json 声明且路径规范化通过的包内资源，通过文件头魔数验证安全位图（PNG/JPEG/WebP/GIF）。
// 4. 绝不抓取外部 URI，绝不写入本地磁盘路径，不扩大 iframe 沙盒权限。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.charxParser = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_LIMITS = Object.freeze({
    maxZipBytes: 50 * 1024 * 1024,            // 50 MB 压缩包上限
    maxEntryCount: 200,                        // 最多 200 个包内条目
    maxSingleUncompressedBytes: 10 * 1024 * 1024, // 单文件解压上限 10 MB
    maxTotalUncompressedBytes: 32 * 1024 * 1024,  // 总解压体积上限 32 MB
    maxCompressionRatio: 100,                  // 单文件解压 > 1MB 时压缩比上限
    maxCompressionRatioFloor: 1024 * 1024,     // 压缩比检查下限 1 MB
    maxAssets: 64,                             // 单张卡最多收纳 64 个图片资源
    maxAssetBytes: 4 * 1024 * 1024,            // 单个图片资源上限 4 MB
    maxTotalAssetBytes: 24 * 1024 * 1024,      // 卡片全部资源原始字节总上限 24 MB
    maxSfxPrefixBytes: 2 * 1024 * 1024,        // 自解压前缀最大偏移 2 MB
  });

  // RisuAI 导出的 CharX 常见拼写 'embeded://' 与标准 'embedded://' / '__asset:'
  const EMBEDDED_URI_PREFIXES = ['embeded://', 'embedded://', '__asset:'];
  const SAFE_IMAGE_MIMES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif']);

  const ZIP_EOCD_SIG = 0x06054b50;
  const ZIP_CDH_SIG = 0x02014b50;
  const ZIP_LFH_SIG = 0x04034b50;

  function toUint8Array(input) {
    if (input instanceof Uint8Array) return input;
    if (input instanceof ArrayBuffer) return new Uint8Array(input);
    if (ArrayBuffer.isView(input)) return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    throw new Error('无效的二进制缓冲区');
  }

  function encodeBase64(bytes) {
    if (typeof Buffer !== 'undefined' && typeof Buffer.from === 'function') {
      return Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength).toString('base64');
    }
    let binary = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      const slice = bytes.subarray(i, Math.min(i + chunk, bytes.length));
      binary += String.fromCharCode.apply(null, slice);
    }
    return btoa(binary);
  }

  function decodeBase64ToBytes(b64) {
    const clean = String(b64 || '').replace(/\s+/g, '');
    if (typeof Buffer !== 'undefined' && typeof Buffer.from === 'function') {
      const buf = Buffer.from(clean, 'base64');
      return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
    }
    const bin = atob(clean);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
    return out;
  }

  function decodeUtf8(bytes) {
    if (typeof TextDecoder !== 'undefined') {
      return new TextDecoder('utf-8', { fatal: false }).decode(bytes);
    }
    if (typeof Buffer !== 'undefined') {
      return Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength).toString('utf8');
    }
    let out = '';
    for (let i = 0; i < bytes.length; i += 1) out += String.fromCharCode(bytes[i]);
    return out;
  }

  /**
   * 轻量同步内容指纹（FNV-1a 64位拆双32位，纯 JS 零依赖，用于重复导入检测）。
   */
  function computeFingerprint(bytesOrString) {
    let bytes;
    if (typeof bytesOrString === 'string') {
      bytes = typeof TextEncoder !== 'undefined'
        ? new TextEncoder().encode(bytesOrString)
        : new Uint8Array(Buffer.from(bytesOrString, 'utf8'));
    } else {
      bytes = toUint8Array(bytesOrString);
    }
    let h1 = 0x811c9dc5;
    let h2 = 0x01000193;
    for (let i = 0; i < bytes.length; i += 1) {
      const b = bytes[i];
      h1 ^= b;
      h1 = Math.imul(h1, 0x01000193) >>> 0;
      h2 ^= (b + (i & 0xff)) & 0xff;
      h2 = Math.imul(h2, 0x85ebca6b) >>> 0;
    }
    return `${h1.toString(16).padStart(8, '0')}${h2.toString(16).padStart(8, '0')}`;
  }

  /**
   * 通过真实文件头魔数识别安全位图格式（不信任文件扩展名，绝不接受 SVG/HTML/JS）。
   */
  function detectSafeImageMime(bytes) {
    if (!bytes || bytes.length < 12) return null;
    // PNG: 89 50 4E 47 0D 0A 1A 0A
    if (
      bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47
      && bytes[4] === 0x0d && bytes[5] === 0x0a && bytes[6] === 0x1a && bytes[7] === 0x0a
    ) {
      return 'image/png';
    }
    // JPEG: FF D8 FF
    if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
      return 'image/jpeg';
    }
    // GIF: GIF87a / GIF89a
    if (
      bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x38
      && (bytes[4] === 0x37 || bytes[4] === 0x39) && bytes[5] === 0x61
    ) {
      return 'image/gif';
    }
    // WebP: RIFF....WEBP
    if (
      bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46
      && bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50
    ) {
      return 'image/webp';
    }
    return null;
  }

  function isSafeBitmapDataUrl(value) {
    if (typeof value !== 'string') return false;
    const trimmed = value.trim();
    const match = /^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$/i.exec(trimmed);
    if (!match) return false;
    return SAFE_IMAGE_MIMES.has(match[1].toLowerCase());
  }

  /**
   * 规范化 ZIP 包内路径并严格拒绝任何路径穿越、绝对路径或非法控制字符。
   */
  function normalizeZipPath(rawPath) {
    if (typeof rawPath !== 'string') {
      throw new Error('压缩包路径无效');
    }
    if (/[\x00-\x1f\x7f]/.test(rawPath)) {
      throw new Error(`压缩包包含非法控制字符路径：${rawPath}`);
    }
    const unified = rawPath.replace(/\\/g, '/').trim();
    if (!unified) {
      throw new Error('压缩包包含空路径条目');
    }
    if (unified.startsWith('/') || /^[a-zA-Z]:/.test(unified) || unified.includes('://')) {
      throw new Error(`压缩包包含越界绝对路径：${rawPath}`);
    }
    const rawParts = unified.split('/');
    const cleaned = [];
    for (const part of rawParts) {
      if (!part || part === '.') continue;
      if (part === '..') {
        throw new Error(`压缩包包含路径穿越条目：${rawPath}`);
      }
      cleaned.push(part);
    }
    if (!cleaned.length) {
      throw new Error(`压缩包路径规范化后为空：${rawPath}`);
    }
    return cleaned.join('/');
  }

  function extractEmbeddedZipPath(rawUri) {
    if (typeof rawUri !== 'string') return null;
    const trimmed = rawUri.trim();
    if (!trimmed) return null;
    const lower = trimmed.toLowerCase();
    for (const prefix of EMBEDDED_URI_PREFIXES) {
      if (lower.startsWith(prefix)) {
        const rest = trimmed.slice(prefix.length);
        return normalizeZipPath(rest);
      }
    }
    return null;
  }

  function isExternalUri(rawUri) {
    if (typeof rawUri !== 'string') return false;
    return /^https?:\/\//i.test(rawUri.trim());
  }

  function isZipBytes(input) {
    if (!input) return false;
    const bytes = toUint8Array(input);
    if (bytes.length < 22) return false;
    // PK\x03\x04 或 PK\x05\x06（空包）或 SFX 中含 PK\x03\x04
    if (bytes[0] === 0x50 && bytes[1] === 0x4b && (bytes[2] === 0x03 || bytes[2] === 0x05)) {
      return true;
    }
    return findZipEocdOffset(bytes) >= 0;
  }

  function findZipEocdOffset(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const minOffset = Math.max(0, bytes.length - 22 - 65535);
    for (let pos = bytes.length - 22; pos >= minOffset; pos -= 1) {
      if (view.getUint32(pos, true) === ZIP_EOCD_SIG) {
        const commentLen = view.getUint16(pos + 20, true);
        if (pos + 22 + commentLen === bytes.length) {
          return pos;
        }
      }
    }
    return -1;
  }

  /**
   * 读取 ZIP Central Directory 并完成条目数、重复路径、路径穿越与 ZIP 炸弹预检。
   */
  function readZipIndex(buffer, limits) {
    const cfg = Object.assign({}, DEFAULT_LIMITS, limits || {});
    const bytes = toUint8Array(buffer);
    if (bytes.length > cfg.maxZipBytes) {
      throw new Error(`CharX 包体积超过上限（最大 ${Math.round(cfg.maxZipBytes / 1024 / 1024)} MB）`);
    }
    if (bytes.length < 22) {
      throw new Error('CharX 文件损坏或过短，不是有效的 ZIP 包');
    }
    const eocdPos = findZipEocdOffset(bytes);
    if (eocdPos < 0) {
      throw new Error('CharX 文件损坏：未找到有效的 ZIP 目录尾（EOCD）');
    }

    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const diskNo = view.getUint16(eocdPos + 4, true);
    const cdDiskNo = view.getUint16(eocdPos + 6, true);
    if (diskNo !== 0 || cdDiskNo !== 0) {
      throw new Error('不支持分卷压缩的 CharX 文件');
    }

    const entryCount = view.getUint16(eocdPos + 10, true);
    const cdSize = view.getUint32(eocdPos + 12, true);
    const cdOffsetRaw = view.getUint32(eocdPos + 16, true);
    if (entryCount === 0xffff || cdSize === 0xffffffff || cdOffsetRaw === 0xffffffff) {
      throw new Error('不支持 ZIP64 超大 CharX 包');
    }
    if (entryCount > cfg.maxEntryCount) {
      throw new Error(`CharX 包内文件数超出上限（${entryCount} > ${cfg.maxEntryCount}）`);
    }

    // 支持 SFX 前缀偏移：实际 CD 起点 = eocdPos - cdSize
    const actualCdStart = eocdPos - cdSize;
    if (actualCdStart < 0 || actualCdStart > eocdPos) {
      throw new Error('CharX 文件损坏：ZIP 目录偏移越界');
    }
    const sfxOffset = actualCdStart - cdOffsetRaw;
    if (sfxOffset < 0 || sfxOffset > cfg.maxSfxPrefixBytes) {
      throw new Error('CharX 文件损坏：ZIP 偏移量非法');
    }

    const entries = new Map();
    const seenLower = new Set();
    let declaredTotalUncompressed = 0;
    let cursor = actualCdStart;

    for (let i = 0; i < entryCount; i += 1) {
      if (cursor + 46 > eocdPos) {
        throw new Error('CharX 文件损坏：Central Directory 截断');
      }
      if (view.getUint32(cursor, true) !== ZIP_CDH_SIG) {
        throw new Error('CharX 文件损坏：Central Directory 条目标记无效');
      }
      const flags = view.getUint16(cursor + 8, true);
      const method = view.getUint16(cursor + 10, true);
      const compressedSize = view.getUint32(cursor + 20, true);
      const uncompressedSize = view.getUint32(cursor + 24, true);
      const nameLen = view.getUint16(cursor + 28, true);
      const extraLen = view.getUint16(cursor + 30, true);
      const commentLen = view.getUint16(cursor + 32, true);
      const localHeaderOffset = view.getUint32(cursor + 42, true) + sfxOffset;

      const nameStart = cursor + 46;
      const nameEnd = nameStart + nameLen;
      if (nameEnd + extraLen + commentLen > eocdPos) {
        throw new Error('CharX 文件损坏：文件名长度越界');
      }
      const rawName = decodeUtf8(bytes.subarray(nameStart, nameEnd));
      cursor = nameEnd + extraLen + commentLen;

      // 跳过纯目录占位符，但仍做越界检查
      const isDir = rawName.endsWith('/') || rawName.endsWith('\\');
      if (isDir) {
        const trimmedDir = rawName.replace(/[\\/]+$/, '');
        if (trimmedDir) normalizeZipPath(trimmedDir);
        continue;
      }

      if (flags & 0x0001) {
        throw new Error(`CharX 不支持加密压缩条目：${rawName}`);
      }
      const safePath = normalizeZipPath(rawName);
      const lowerKey = safePath.toLowerCase();
      if (seenLower.has(lowerKey)) {
        throw new Error(`CharX 包含重复路径条目，已拒绝：${safePath}`);
      }
      seenLower.add(lowerKey);

      if (uncompressedSize > cfg.maxSingleUncompressedBytes) {
        throw new Error(`CharX 单文件解压体积超限（${safePath}）`);
      }
      declaredTotalUncompressed += uncompressedSize;
      if (declaredTotalUncompressed > cfg.maxTotalUncompressedBytes) {
        throw new Error('CharX 总解压体积超过安全上限，已拒绝');
      }
      if (
        uncompressedSize > cfg.maxCompressionRatioFloor
        && compressedSize > 0
        && (uncompressedSize / compressedSize) > cfg.maxCompressionRatio
      ) {
        throw new Error(`CharX 检测到异常高压缩比条目，疑似 ZIP 炸弹：${safePath}`);
      }
      if (compressedSize === 0 && uncompressedSize > 0) {
        throw new Error(`CharX 检测到畸形压缩体积条目：${safePath}`);
      }

      entries.set(lowerKey, {
        path: safePath,
        method,
        compressedSize,
        uncompressedSize,
        localHeaderOffset,
      });
    }

    return { bytes, view, entries, limits: cfg };
  }

  /**
   * 有界原始 deflate 解压（Node 走 zlib，浏览器/WebView 走原生 DecompressionStream）。
   * 绝不信任头部的 uncompressedSize，解压中逐块累计实际字节数，超限立刻中止。
   */
  async function inflateRawBounded(compressedBytes, maxBytes) {
    if (typeof process !== 'undefined' && process.versions && process.versions.node && typeof require === 'function') {
      const zlib = require('node:zlib');
      try {
        const out = zlib.inflateRawSync(compressedBytes, { maxOutputLength: maxBytes + 1 });
        if (out.length > maxBytes) {
          throw new Error('CharX 解压实际体积超出安全上限');
        }
        return new Uint8Array(out.buffer, out.byteOffset, out.byteLength);
      } catch (err) {
        if (err && (err.code === 'ERR_BUFFER_TOO_LARGE' || /maxOutputLength|超出安全上限/.test(String(err.message)))) {
          throw new Error('CharX 解压实际体积超出安全上限');
        }
        throw new Error(`CharX 解压失败：${err && err.message ? err.message : '数据损坏'}`);
      }
    }

    if (typeof DecompressionStream === 'function') {
      const ds = new DecompressionStream('deflate-raw');
      const writer = ds.writable.getWriter();
      const writePromise = writer.write(compressedBytes).then(() => writer.close());
      const reader = ds.readable.getReader();
      const chunks = [];
      let total = 0;
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          if (value && value.byteLength) {
            total += value.byteLength;
            if (total > maxBytes) {
              try { await reader.cancel(); } catch (_) { /* ignore */ }
              throw new Error('CharX 解压实际体积超出安全上限');
            }
            chunks.push(value);
          }
        }
        await writePromise;
      } catch (err) {
        if (/超出安全上限/.test(String(err && err.message))) throw err;
        throw new Error(`CharX 解压失败：${err && err.message ? err.message : '数据损坏'}`);
      }
      const merged = new Uint8Array(total);
      let offset = 0;
      for (const c of chunks) {
        merged.set(c, offset);
        offset += c.byteLength;
      }
      return merged;
    }

    throw new Error('当前运行环境不支持 deflate-raw 解压');
  }

  async function extractZipEntry(index, entry, remainingTotalBudget) {
    const { bytes, view, limits } = index;
    const lfhPos = entry.localHeaderOffset;
    if (lfhPos < 0 || lfhPos + 30 > bytes.length) {
      throw new Error(`CharX 文件损坏：本地文件头越界（${entry.path}）`);
    }
    if (view.getUint32(lfhPos, true) !== ZIP_LFH_SIG) {
      throw new Error(`CharX 文件损坏：本地文件头签名无效（${entry.path}）`);
    }
    const nameLen = view.getUint16(lfhPos + 26, true);
    const extraLen = view.getUint16(lfhPos + 28, true);
    const dataStart = lfhPos + 30 + nameLen + extraLen;
    const dataEnd = dataStart + entry.compressedSize;
    if (dataEnd > bytes.length) {
      throw new Error(`CharX 文件损坏：条目数据截断（${entry.path}）`);
    }

    const cap = Math.min(limits.maxSingleUncompressedBytes, remainingTotalBudget);
    const rawSlice = bytes.subarray(dataStart, dataEnd);
    let out;
    if (entry.method === 0) {
      if (rawSlice.byteLength > cap) {
        throw new Error(`CharX 解压体积超出安全上限（${entry.path}）`);
      }
      out = rawSlice.slice();
    } else if (entry.method === 8) {
      out = await inflateRawBounded(rawSlice, cap);
    } else {
      throw new Error(`CharX 不支持的压缩算法（method=${entry.method}，${entry.path}）`);
    }

    if (
      out.byteLength > limits.maxCompressionRatioFloor
      && entry.compressedSize > 0
      && (out.byteLength / entry.compressedSize) > limits.maxCompressionRatio
    ) {
      throw new Error(`CharX 检测到异常高压缩比条目，疑似 ZIP 炸弹：${entry.path}`);
    }
    return out;
  }

  function sanitizeAssetName(rawName, fallback) {
    const base = String(rawName || '').trim().replace(/[^\w\u4e00-\u9fff.-]+/g, '_').replace(/^_+|_+$/g, '');
    return (base || fallback || 'asset').slice(0, 64);
  }

  function makeUniqueAssetKey(usedKeys, type, baseName) {
    const keyBase = `${type}:${baseName}`;
    if (!usedKeys.has(keyBase)) {
      usedKeys.add(keyBase);
      return { key: keyBase, name: baseName, duplicated: false };
    }
    let seq = 2;
    while (usedKeys.has(`${keyBase}_${seq}`)) seq += 1;
    const uniqueName = `${baseName}_${seq}`;
    const uniqueKey = `${type}:${uniqueName}`;
    usedKeys.add(uniqueKey);
    return { key: uniqueKey, name: uniqueName, duplicated: true };
  }

  function getCardParser() {
    if (typeof module === 'object' && module.exports) {
      return require('./png-card-parser.js');
    }
    return globalThis.VeyraTheater && globalThis.VeyraTheater.cardParser;
  }

  /**
   * 独立 V3 JSON 角色卡资源提取（不含 ZIP 容器）：
   * - 支持安全位图 data:image/(png|jpeg|webp|gif);base64,... 内联资源。
   * - 明确区分 ccdefault:、未打包的 embeded:// 缺失资源、外部 URL 与被拒绝的不安全 URI。
   */
  function extractV3CardAssets(cardRecord, options) {
    const cfg = Object.assign({}, DEFAULT_LIMITS, options || {});
    const data = (cardRecord && cardRecord.data && typeof cardRecord.data === 'object') ? cardRecord.data : {};
    const declared = Array.isArray(data.assets) ? data.assets : [];

    const report = {
      source: 'v3_json',
      declaredCount: declared.length,
      importedCount: 0,
      missing: [],
      external: [],
      rejected: [],
      duplicates: [],
      defaults: [],
    };
    const assets = [];
    const usedKeys = new Set();
    let totalAssetBytes = 0;
    let iconDataUrl = '';

    for (let i = 0; i < declared.length; i += 1) {
      const item = declared[i];
      if (!item || typeof item !== 'object') continue;
      const type = sanitizeAssetName(item.type || 'misc', 'misc').toLowerCase();
      const rawName = sanitizeAssetName(item.name || `asset_${i}`, `asset_${i}`);
      const uri = typeof item.uri === 'string' ? item.uri.trim() : '';

      if (!uri || uri === 'ccdefault:') {
        report.defaults.push({ type, name: rawName, uri: uri || 'ccdefault:' });
        continue;
      }
      if (isExternalUri(uri)) {
        report.external.push({ type, name: rawName, uri, reason: '独立 V3 卡外部图片链接不会自动抓取' });
        continue;
      }
      if (EMBEDDED_URI_PREFIXES.some((p) => uri.toLowerCase().startsWith(p))) {
        report.missing.push({ type, name: rawName, uri, reason: '独立 V3 JSON 卡不含内嵌压缩包资源' });
        continue;
      }
      if (!isSafeBitmapDataUrl(uri)) {
        report.rejected.push({ type, name: rawName, uri: uri.slice(0, 80), reason: '不支持或存在安全风险的资源 URI' });
        continue;
      }
      if (assets.length >= cfg.maxAssets) {
        report.rejected.push({ type, name: rawName, uri: 'data:...', reason: `资源数超过上限（${cfg.maxAssets}）` });
        continue;
      }

      const b64Part = uri.slice(uri.indexOf(',') + 1);
      let bytes;
      try {
        bytes = decodeBase64ToBytes(b64Part);
      } catch (_) {
        report.rejected.push({ type, name: rawName, uri: 'data:...', reason: '内联图片 Base64 数据损坏' });
        continue;
      }
      if (bytes.byteLength > cfg.maxAssetBytes || totalAssetBytes + bytes.byteLength > cfg.maxTotalAssetBytes) {
        report.rejected.push({ type, name: rawName, uri: 'data:...', reason: '内联图片体积超出安全上限' });
        continue;
      }
      const detectedMime = detectSafeImageMime(bytes);
      if (!detectedMime) {
        report.rejected.push({ type, name: rawName, uri: 'data:...', reason: '内联图片文件头不是有效的 PNG/JPEG/WebP/GIF' });
        continue;
      }

      totalAssetBytes += bytes.byteLength;
      const unique = makeUniqueAssetKey(usedKeys, type, rawName);
      if (unique.duplicated) {
        report.duplicates.push({ type, originalName: rawName, assignedName: unique.name });
      }
      const normalizedDataUrl = `data:${detectedMime};base64,${encodeBase64(bytes)}`;
      assets.push({
        key: unique.key,
        type,
        name: unique.name,
        original_name: rawName,
        mime: detectedMime,
        bytes: bytes.byteLength,
        uri: '',
        data_url: normalizedDataUrl,
      });
      if (type === 'icon' && (!iconDataUrl || rawName.toLowerCase() === 'main')) {
        iconDataUrl = normalizedDataUrl;
      }
    }

    report.importedCount = assets.length;
    const out = Object.assign({}, cardRecord);
    if (assets.length) out.card_assets = assets;
    if (iconDataUrl && !out.avatar_data_url) out.avatar_data_url = iconDataUrl;
    if (declared.length) out.asset_report = report;
    out.import_meta = Object.assign({}, out.import_meta || {}, {
      source_format: 'json',
      source_hash: computeFingerprint(JSON.stringify(data)),
    });
    return out;
  }

  /**
   * 解析 .charx ZIP 角色包，输出规范化 Veyra 角色卡记录（含头像、card_assets 与 asset_report）。
   */
  async function parseCharxCard(buffer, options) {
    const opts = options || {};
    const index = readZipIndex(buffer, opts.limits);
    const cardEntry = index.entries.get('card.json');
    if (!cardEntry) {
      throw new Error('CharX 包缺少根目录 card.json，无法导入');
    }

    let totalExtracted = 0;
    const cardBytes = await extractZipEntry(index, cardEntry, index.limits.maxTotalUncompressedBytes);
    totalExtracted += cardBytes.byteLength;

    let rawCard = null;
    try {
      rawCard = JSON.parse(decodeUtf8(cardBytes));
    } catch (_) {
      throw new Error('CharX 包内的 card.json 格式损坏，无法解析');
    }

    const cardParser = getCardParser();
    if (!cardParser || typeof cardParser.normalizeCardObject !== 'function') {
      throw new Error('缺少角色卡规范化模块（png-card-parser.js）');
    }
    const normalized = cardParser.normalizeCardObject(rawCard, { id: opts.id });
    const data = normalized.data || {};
    const declared = Array.isArray(data.assets) ? data.assets : [];

    const report = {
      source: 'charx',
      declaredCount: declared.length,
      importedCount: 0,
      missing: [],
      external: [],
      rejected: [],
      duplicates: [],
      defaults: [],
    };

    const assets = [];
    const usedKeys = new Set();
    let totalAssetBytes = 0;
    let mainIconDataUrl = '';
    let fallbackIconDataUrl = '';

    for (let i = 0; i < declared.length; i += 1) {
      const item = declared[i];
      if (!item || typeof item !== 'object') continue;
      const type = sanitizeAssetName(item.type || 'misc', 'misc').toLowerCase();
      const rawName = sanitizeAssetName(item.name || `asset_${i}`, `asset_${i}`);
      const uri = typeof item.uri === 'string' ? item.uri.trim() : '';

      if (!uri || uri === 'ccdefault:') {
        report.defaults.push({ type, name: rawName, uri: uri || 'ccdefault:' });
        continue;
      }
      if (isExternalUri(uri)) {
        report.external.push({ type, name: rawName, uri, reason: '外部图片链接不会自动抓取' });
        continue;
      }

      let imgBytes = null;
      let zipPath = '';

      if (isSafeBitmapDataUrl(uri)) {
        try {
          imgBytes = decodeBase64ToBytes(uri.slice(uri.indexOf(',') + 1));
        } catch (_) {
          report.rejected.push({ type, name: rawName, uri: 'data:...', reason: '内联图片 Base64 数据损坏' });
          continue;
        }
      } else {
        try {
          zipPath = extractEmbeddedZipPath(uri);
        } catch (pathErr) {
          report.rejected.push({ type, name: rawName, uri, reason: pathErr.message });
          continue;
        }
        if (!zipPath) {
          report.rejected.push({ type, name: rawName, uri: uri.slice(0, 80), reason: '不支持的资源 URI 协议' });
          continue;
        }
        const entry = index.entries.get(zipPath.toLowerCase());
        if (!entry) {
          report.missing.push({ type, name: rawName, uri, zipPath, reason: '压缩包中找不到该声明资源' });
          continue;
        }
        const remaining = index.limits.maxTotalUncompressedBytes - totalExtracted;
        if (remaining <= 0) {
          throw new Error('CharX 总解压体积超过安全上限，已拒绝');
        }
        imgBytes = await extractZipEntry(index, entry, remaining);
        totalExtracted += imgBytes.byteLength;
      }

      if (assets.length >= index.limits.maxAssets) {
        report.rejected.push({ type, name: rawName, uri, reason: `资源数超过上限（${index.limits.maxAssets}）` });
        continue;
      }
      if (imgBytes.byteLength > index.limits.maxAssetBytes || totalAssetBytes + imgBytes.byteLength > index.limits.maxTotalAssetBytes) {
        report.rejected.push({ type, name: rawName, uri, reason: '图片资源体积超出安全上限' });
        continue;
      }

      const detectedMime = detectSafeImageMime(imgBytes);
      if (!detectedMime) {
        report.rejected.push({ type, name: rawName, uri, reason: '文件头校验失败：仅允许 PNG/JPEG/WebP/GIF 位图' });
        continue;
      }

      totalAssetBytes += imgBytes.byteLength;
      const unique = makeUniqueAssetKey(usedKeys, type, rawName);
      if (unique.duplicated) {
        report.duplicates.push({ type, originalName: rawName, assignedName: unique.name });
      }
      const dataUrl = `data:${detectedMime};base64,${encodeBase64(imgBytes)}`;
      assets.push({
        key: unique.key,
        type,
        name: unique.name,
        original_name: rawName,
        mime: detectedMime,
        bytes: imgBytes.byteLength,
        uri: zipPath ? `embedded://${zipPath}` : '',
        zip_path: zipPath,
        data_url: dataUrl,
      });

      if (type === 'icon') {
        if (!fallbackIconDataUrl) fallbackIconDataUrl = dataUrl;
        if (rawName.toLowerCase() === 'main' && !mainIconDataUrl) mainIconDataUrl = dataUrl;
      }
    }

    report.importedCount = assets.length;
    normalized.avatar_data_url = mainIconDataUrl || fallbackIconDataUrl || normalized.avatar_data_url || '';
    normalized.card_assets = assets;
    normalized.asset_report = report;
    normalized.import_meta = {
      source_format: 'charx',
      source_hash: computeFingerprint(index.bytes),
      entry_count: index.entries.size,
    };
    return normalized;
  }

  /**
   * 从角色卡已安全导入的 card_assets 中解析本地图片引用。
   * 支持：embeded://path、embedded://path、__asset:path、type:name、name。
   * 仅返回已验证的位图 Data URL，绝不回退到文件系统路径。
   */
  function resolveCardAssetUri(card, rawUri) {
    if (!card || !Array.isArray(card.card_assets) || !card.card_assets.length) return '';
    if (typeof rawUri !== 'string') return '';
    const trimmed = rawUri.trim();
    if (!trimmed) return '';

    let strippedPath = '';
    try {
      strippedPath = extractEmbeddedZipPath(trimmed) || '';
    } catch (_) {
      return '';
    }
    const lowerRaw = trimmed.toLowerCase();
    const lowerPath = strippedPath.toLowerCase();

    for (const asset of card.card_assets) {
      if (!asset || typeof asset.data_url !== 'string' || !isSafeBitmapDataUrl(asset.data_url)) continue;
      if (lowerPath && asset.zip_path && String(asset.zip_path).toLowerCase() === lowerPath) {
        return asset.data_url;
      }
      if (asset.uri && String(asset.uri).toLowerCase() === lowerRaw) {
        return asset.data_url;
      }
      if (asset.key && String(asset.key).toLowerCase() === lowerRaw) {
        return asset.data_url;
      }
      if (asset.name && String(asset.name).toLowerCase() === lowerRaw) {
        return asset.data_url;
      }
      if (lowerPath && asset.name && String(asset.name).toLowerCase() === lowerPath) {
        return asset.data_url;
      }
    }
    return '';
  }

  /**
   * 汇总资源导入诊断信息，供 UI 友好提示。
   */
  function formatAssetReportSummary(report) {
    if (!report || typeof report !== 'object') return '';
    const parts = [];
    if (report.importedCount > 0) parts.push(`已导入 ${report.importedCount} 个本地图片资源`);
    if (Array.isArray(report.missing) && report.missing.length) parts.push(`缺失 ${report.missing.length} 个`);
    if (Array.isArray(report.external) && report.external.length) parts.push(`跳过外部链接 ${report.external.length} 个`);
    if (Array.isArray(report.rejected) && report.rejected.length) parts.push(`拒绝不安全/超限资源 ${report.rejected.length} 个`);
    if (Array.isArray(report.duplicates) && report.duplicates.length) parts.push(`重名自动编号 ${report.duplicates.length} 个`);
    return parts.join('，');
  }

  return {
    DEFAULT_LIMITS,
    isZipBytes,
    normalizeZipPath,
    detectSafeImageMime,
    isSafeBitmapDataUrl,
    computeFingerprint,
    readZipIndex,
    parseCharxCard,
    extractV3CardAssets,
    resolveCardAssetUri,
    formatAssetReportSummary,
  };
});
