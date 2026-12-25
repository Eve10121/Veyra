// 轻量 SillyTavern 扩展兼容壳（仅作用于剧场模式，零外部依赖，PC 与 Node 测试共用）
// 对齐社区 Shadow DOM 插件（如柏宝书 ST-BaiBai-Book）所需的 window.SillyTavern.getContext() 契约。
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.stCompat = api;
    // 在任何已启用扩展加载前暴露 SillyTavern 全局入口（对齐 JS-Slash-Runner predefine.js：展开 getContext() 全部字段）
    const stGetContext = () => api.getContext();
    root.SillyTavern = new Proxy({ getContext: stGetContext }, {
      get(target, prop) {
        if (prop === 'getContext') return stGetContext;
        const ctx = stGetContext();
        const val = ctx[prop];
        return typeof val === 'function' ? val.bind(ctx) : val;
      },
      set(target, prop, val) {
        if (prop === 'getContext') return false;
        const ctx = stGetContext();
        ctx[prop] = val;
        return true;
      },
      has(target, prop) {
        return prop === 'getContext' || (prop in stGetContext());
      },
    });
    function createToastrShim() {
      const MAX_VISIBLE = 4;
      const emitConsole = (level, title, msg) => {
        const text = title ? `[${title}] ${msg}` : msg;
        if (level === 'error') console.error('[TheaterExt]', text);
        else if (level === 'warning') console.warn('[TheaterExt]', text);
        else console.info('[TheaterExt]', text);
      };
      const show = (level, rawMsg, rawTitle, opts) => {
        const msg = String(rawMsg == null ? '' : rawMsg).trim();
        const title = String(rawTitle == null ? '' : rawTitle).trim();
        if (!msg && !title) return null;
        emitConsole(level, title, msg);
        if (typeof document === 'undefined' || !document.body) return null;
        let stack = document.getElementById('veyra-toastr-stack');
        if (!stack) {
          stack = document.createElement('div');
          stack.id = 'veyra-toastr-stack';
          stack.className = 'veyra-toastr-stack';
          stack.setAttribute('aria-live', 'polite');
          document.body.appendChild(stack);
        }
        while (stack.children.length >= MAX_VISIBLE) {
          stack.firstElementChild.remove();
        }
        const item = document.createElement('div');
        item.className = `veyra-toastr-item is-${level}`;
        item.setAttribute('role', level === 'error' || level === 'warning' ? 'alert' : 'status');
        if (title) {
          const tEl = document.createElement('div');
          tEl.className = 'veyra-toastr-title';
          tEl.textContent = title;
          item.appendChild(tEl);
        }
        if (msg) {
          const mEl = document.createElement('div');
          mEl.className = 'veyra-toastr-msg';
          mEl.textContent = msg;
          item.appendChild(mEl);
        }
        const dismiss = () => {
          if (!item.parentNode) return;
          item.classList.remove('is-show');
          setTimeout(() => { if (item.parentNode) item.remove(); }, 220);
        };
        item.addEventListener('click', dismiss);
        stack.appendChild(item);
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(() => item.classList.add('is-show'));
        } else {
          item.classList.add('is-show');
        }
        const customMs = opts && typeof opts === 'object' ? Number(opts.timeOut) : NaN;
        const duration = Number.isFinite(customMs) && customMs >= 0
          ? customMs
          : (level === 'warning' || level === 'error' ? 6500 : 4500);
        if (duration > 0) {
          setTimeout(dismiss, duration);
        }
        return item;
      };
      return {
        info: (m, t, o) => show('info', m, t, o),
        success: (m, t, o) => show('success', m, t, o),
        warning: (m, t, o) => show('warning', m, t, o),
        error: (m, t, o) => show('error', m, t, o),
        clear: () => {
          const stack = typeof document !== 'undefined' && document.getElementById('veyra-toastr-stack');
          if (stack) stack.innerHTML = '';
        },
        remove: () => {
          const stack = typeof document !== 'undefined' && document.getElementById('veyra-toastr-stack');
          if (stack) stack.remove();
        },
      };
    }
    if (typeof root.toastr === 'undefined') {
      root.toastr = createToastrShim();
    }
    // 轻量零依赖 jQuery($) 垫片：供柏宝书等 Shadow DOM 扩展使用 $(fn) / $(sel).append/on/hide
    if (typeof root.$ === 'undefined' && typeof document !== 'undefined') {
      const wrapElements = (list) => {
        const els = Array.from(list || []).filter(Boolean);
        const obj = {
          length: els.length,
          each(fn) { els.forEach((el, i) => fn.call(el, i, el)); return obj; },
          get(i) { return i === undefined ? els.slice() : els[i]; },
          first() { return wrapElements(els.slice(0, 1)); },
          find(sel) {
            const out = [];
            els.forEach((el) => { if (el.querySelectorAll) out.push(...el.querySelectorAll(sel)); });
            return wrapElements(out);
          },
          on(events, handler) {
            String(events || '').split(/\s+/).filter(Boolean).forEach((ev) => {
              const name = ev.split('.')[0];
              els.forEach((el) => el.addEventListener && el.addEventListener(name, handler));
            });
            return obj;
          },
          off(events, handler) {
            String(events || '').split(/\s+/).filter(Boolean).forEach((ev) => {
              const name = ev.split('.')[0];
              els.forEach((el) => el.removeEventListener && el.removeEventListener(name, handler));
            });
            return obj;
          },
          trigger(evName) {
            els.forEach((el) => el.dispatchEvent && el.dispatchEvent(new Event(evName, { bubbles: true })));
            return obj;
          },
          append(child) {
            els.forEach((el) => {
              if (!el.append) return;
              if (typeof child === 'string') el.insertAdjacentHTML('beforeend', child);
              else if (child && child.length !== undefined && !child.nodeType) {
                for (let i = 0; i < child.length; i++) if (child[i]) el.append(child[i]);
              } else if (child) el.append(child);
            });
            return obj;
          },
          prepend(child) {
            els.forEach((el) => {
              if (!el.prepend) return;
              if (typeof child === 'string') el.insertAdjacentHTML('afterbegin', child);
              else if (child && child.length !== undefined && !child.nodeType) {
                for (let i = child.length - 1; i >= 0; i--) if (child[i]) el.prepend(child[i]);
              } else if (child) el.prepend(child);
            });
            return obj;
          },
          remove() { els.forEach((el) => el.remove && el.remove()); return obj; },
          empty() { els.forEach((el) => { if ('innerHTML' in el) el.innerHTML = ''; }); return obj; },
          hide() {
            els.forEach((el) => {
              // Veyra 顶栏的 #extensionsMenu 为常驻内联槽位，忽略插件用于关闭酒馆弹窗菜单的 hide() 调用
              if (el && el.id === 'extensionsMenu') return;
              if (el.style) el.style.display = 'none';
            });
            return obj;
          },
          show() { els.forEach((el) => { if (el.style) el.style.display = ''; }); return obj; },
          addClass(c) { els.forEach((el) => el.classList && String(c).split(/\s+/).filter(Boolean).forEach((k) => el.classList.add(k))); return obj; },
          removeClass(c) { els.forEach((el) => el.classList && String(c).split(/\s+/).filter(Boolean).forEach((k) => el.classList.remove(k))); return obj; },
          toggleClass(c, f) { els.forEach((el) => el.classList && el.classList.toggle(c, f)); return obj; },
          attr(k, v) {
            if (v === undefined) return els[0] && els[0].getAttribute ? els[0].getAttribute(k) : undefined;
            els.forEach((el) => el.setAttribute && el.setAttribute(k, String(v)));
            return obj;
          },
          css(k, v) {
            if (typeof k === 'object' && k) {
              els.forEach((el) => { if (el.style) Object.assign(el.style, k); });
            } else if (v !== undefined) {
              els.forEach((el) => { if (el.style) el.style[k] = v; });
            }
            return obj;
          },
          text(v) {
            if (v === undefined) return els[0] ? els[0].textContent : '';
            els.forEach((el) => { el.textContent = String(v); });
            return obj;
          },
          html(v) {
            if (v === undefined) return els[0] ? els[0].innerHTML : '';
            els.forEach((el) => { el.innerHTML = String(v); });
            return obj;
          },
          val(v) {
            if (v === undefined) return els[0] ? els[0].value : undefined;
            els.forEach((el) => { if ('value' in el) el.value = String(v); });
            return obj;
          },
        };
        els.forEach((el, i) => { obj[i] = el; });
        return obj;
      };

      const miniJq = function (sel) {
        if (typeof sel === 'function') {
          if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sel, { once: true });
          else Promise.resolve().then(sel);
          return wrapElements([document]);
        }
        if (!sel) return wrapElements([]);
        if (typeof sel === 'string') {
          const trimmed = sel.trim();
          if (trimmed.startsWith('<')) {
            const tpl = document.createElement('template');
            tpl.innerHTML = trimmed;
            return wrapElements(tpl.content.children);
          }
          try {
            return wrapElements(document.querySelectorAll(trimmed));
          } catch (_) {
            return wrapElements([]);
          }
        }
        if (sel === window || sel === document || sel.nodeType) return wrapElements([sel]);
        if (typeof sel.length === 'number') return wrapElements(sel);
        return wrapElements([]);
      };
      root.$ = miniJq;
      if (typeof root.jQuery === 'undefined') root.jQuery = miniJq;
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  const EVENT_TYPES = Object.freeze({
    APP_READY: 'app_ready',
    CHAT_CHANGED: 'chat_id_changed',
    USER_MESSAGE_RENDERED: 'user_message_rendered',
    CHARACTER_MESSAGE_RENDERED: 'character_message_rendered',
    MESSAGE_SENT: 'message_sent',
    MESSAGE_RECEIVED: 'message_received',
    GENERATION_STARTED: 'generation_started',
    GENERATION_ENDED: 'generation_ended',
    GENERATION_STOPPED: 'generation_stopped',
    MESSAGE_SWIPED: 'message_swiped',
    MESSAGE_EDITED: 'message_edited',
    MESSAGE_UPDATED: 'message_updated',
    MESSAGE_DELETED: 'message_deleted',
  });

  // ── 轻量 MVU 变量工具与 <UpdateVariable> 解析器（PC / 离线手机 / Node 共用）──
  function cloneDeep(val) {
    if (val === null || typeof val !== 'object') return val;
    if (Array.isArray(val)) return val.map(cloneDeep);
    const out = {};
    for (const k of Object.keys(val)) out[k] = cloneDeep(val[k]);
    return out;
  }

  function isPlainObject(v) {
    return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
  }

  function splitPath(path) {
    if (Array.isArray(path)) return path.map(String);
    const raw = String(path || '').trim();
    if (!raw) return [];
    const tokens = [];
    const re = /[^.[\]]+|\[(?:'([^']*)'|"([^"]*)"|([^\]]+))\]/g;
    let m;
    while ((m = re.exec(raw)) !== null) {
      tokens.push(m[1] !== undefined ? m[1] : (m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : m[0])));
    }
    return tokens;
  }

  function getPath(obj, path, defVal) {
    const keys = splitPath(path);
    let cur = obj;
    for (const k of keys) {
      if (cur === null || cur === undefined || typeof cur !== 'object' || !(k in cur)) return defVal;
      cur = cur[k];
    }
    return cur === undefined ? defVal : cur;
  }

  function setPath(obj, path, val) {
    if (!obj || typeof obj !== 'object') return obj;
    const keys = splitPath(path);
    if (!keys.length) return obj;
    let cur = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      const k = keys[i];
      const nextIsIdx = /^\d+$/.test(keys[i + 1]);
      if (cur[k] === null || typeof cur[k] !== 'object') {
        cur[k] = nextIsIdx ? [] : {};
      }
      cur = cur[k];
    }
    cur[keys[keys.length - 1]] = cloneDeep(val);
    return obj;
  }

  function unsetPath(obj, path) {
    if (!obj || typeof obj !== 'object') return false;
    const keys = splitPath(path);
    if (!keys.length) return false;
    let cur = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      if (cur === null || typeof cur !== 'object') return false;
      cur = cur[keys[i]];
    }
    const last = keys[keys.length - 1];
    if (cur && typeof cur === 'object' && last in cur) {
      if (Array.isArray(cur) && /^\d+$/.test(last)) cur.splice(Number(last), 1);
      else delete cur[last];
      return true;
    }
    return false;
  }

  function mergeDeep(target, source) {
    if (!isPlainObject(target)) target = {};
    if (!isPlainObject(source)) return target;
    for (const k of Object.keys(source)) {
      const sv = source[k];
      if (isPlainObject(sv) && isPlainObject(target[k])) {
        mergeDeep(target[k], sv);
      } else {
        target[k] = cloneDeep(sv);
      }
    }
    return target;
  }

  function parseLooseValue(raw) {
    const s = String(raw || '').trim();
    if (!s) return '';
    try { return JSON.parse(s); } catch (_) { /* 继续尝试单引号与简单字面量 */ }
    if ((s.startsWith("'") && s.endsWith("'")) || (s.startsWith('"') && s.endsWith('"'))) {
      return s.slice(1, -1).replace(/\\'/g, "'").replace(/\\"/g, '"').replace(/\\n/g, '\n');
    }
    if (s === 'true') return true;
    if (s === 'false') return false;
    if (s === 'null') return null;
    if (/^-?\d+(?:\.\d+)?$/.test(s)) return Number(s);
    // 尝试将单引号 JSON 风格对象/数组转为合法 JSON
    try {
      const normalized = s.replace(/'([^'\\]*(?:\\.[^'\\]*)*)'/g, (_, inner) => JSON.stringify(inner.replace(/\\'/g, "'")));
      return JSON.parse(normalized);
    } catch (_) {
      return s;
    }
  }

  function splitTopLevelArgs(argStr) {
    const args = [];
    let buf = '';
    let depth = 0;
    let quote = '';
    let esc = false;
    for (let i = 0; i < argStr.length; i++) {
      const ch = argStr[i];
      if (esc) { buf += ch; esc = false; continue; }
      if (quote) {
        buf += ch;
        if (ch === '\\') esc = true;
        else if (ch === quote) quote = '';
        continue;
      }
      if (ch === '"' || ch === "'" || ch === '`') { quote = ch; buf += ch; continue; }
      if (ch === '(' || ch === '[' || ch === '{') { depth++; buf += ch; continue; }
      if (ch === ')' || ch === ']' || ch === '}') { depth = Math.max(0, depth - 1); buf += ch; continue; }
      if (ch === ',' && depth === 0) { args.push(buf.trim()); buf = ''; continue; }
      buf += ch;
    }
    if (buf.trim()) args.push(buf.trim());
    return args;
  }

  function extractCallArgs(text, startIdx) {
    let depth = 1;
    let quote = '';
    let esc = false;
    let i = startIdx;
    while (i < text.length && depth > 0) {
      const ch = text[i];
      if (esc) { esc = false; i++; continue; }
      if (quote) {
        if (ch === '\\') esc = true;
        else if (ch === quote) quote = '';
        i++;
        continue;
      }
      if (ch === '"' || ch === "'" || ch === '`') { quote = ch; i++; continue; }
      if (ch === '(') depth++;
      else if (ch === ')') depth--;
      i++;
    }
    return depth === 0 ? { inner: text.slice(startIdx, i - 1), end: i } : null;
  }

  /**
   * 解析正文中的 <UpdateVariable>...</UpdateVariable> 块，基于 baseVars 克隆生成新变量快照。
   * 支持 _.set / _.assign / _.merge / _.unset / _.remove 与纯 JSON 补丁对象。
   */
  function applyUpdateVariableBlock(baseVars, rawText) {
    const next = cloneDeep(isPlainObject(baseVars) ? baseVars : {});
    const text = String(rawText || '');
    if (!text) return { changed: false, applied: false, variables: next };

    const blockRe = /<(?:UpdateVariable|update_variable)\b[^>]*>([\s\S]*?)<\/(?:UpdateVariable|update_variable)>/gi;
    let changed = false;
    let bm;
    while ((bm = blockRe.exec(text)) !== null) {
      const body = String(bm[1] || '').trim();
      if (!body) continue;

      // 1. 尝试直接解析为 JSON 补丁对象
      if (body.startsWith('{') && body.endsWith('}')) {
        try {
          const patch = JSON.parse(body);
          if (isPlainObject(patch)) {
            mergeDeep(next, patch);
            changed = true;
            continue;
          }
        } catch (_) { /* 继续按指令解析 */ }
      }

      // 1.5. 解析 MVUbeta / MagVarUpdate 的 RFC 6902 <JSONPatch>[...]</JSONPatch>
      const jpRe = /<JSONPatch\b[^>]*>([\s\S]*?)<\/JSONPatch>/gi;
      let jpm;
      while ((jpm = jpRe.exec(body)) !== null) {
        const rawArr = String(jpm[1] || '').trim();
        if (!rawArr) continue;
        try {
          const ops = JSON.parse(rawArr);
          if (!Array.isArray(ops)) continue;
          for (const item of ops) {
            if (!item || typeof item !== 'object') continue;
            const op = String(item.op || '').toLowerCase();
            const rawPath = String(item.path || '').trim();
            if (!rawPath) continue;
            const segs = rawPath.replace(/^\/+/, '').split('/').filter(Boolean)
              .map((s) => s.replace(/~1/g, '/').replace(/~0/g, '~'));
            if (!segs.length) continue;
            // MVU 的 JSONPatch 路径默认相对于 stat_data（除非显式以 stat_data 开头）
            const targetPath = segs[0] === 'stat_data' ? segs : ['stat_data'].concat(segs);
            const lastSeg = targetPath[targetPath.length - 1];
            if (op === 'add' && lastSeg === '-') {
              const parentPath = targetPath.slice(0, -1);
              let arr = getPath(next, parentPath);
              if (!Array.isArray(arr)) {
                arr = [];
                setPath(next, parentPath, arr);
              }
              arr.push(cloneDeep(item.value));
              changed = true;
            } else if (op === 'replace' || op === 'add' || op === 'insert') {
              setPath(next, targetPath, cloneDeep(item.value));
              changed = true;
            } else if (op === 'delta') {
              const cur = Number(getPath(next, targetPath, 0)) || 0;
              const diff = Number(item.value) || 0;
              setPath(next, targetPath, cur + diff);
              changed = true;
            } else if (op === 'move' && typeof item.from === 'string') {
              const fromSegs = item.from.replace(/^\/+/, '').split('/').filter(Boolean)
                .map((s) => s.replace(/~1/g, '/').replace(/~0/g, '~'));
              if (fromSegs.length) {
                const fromPath = fromSegs[0] === 'stat_data' ? fromSegs : ['stat_data'].concat(fromSegs);
                const val = getPath(next, fromPath);
                unsetPath(next, fromPath);
                setPath(next, targetPath, cloneDeep(val));
                changed = true;
              }
            } else if (op === 'remove') {
              if (unsetPath(next, targetPath)) changed = true;
            }
          }
        } catch (_) { /* 忽略单块损坏 JSONPatch */ }
      }

      // 2. 解析 _.set(...) / _.assign(...) / _.merge(...) / _.unset(...) / _.remove(...)
      const callRe = /_\.(set|assign|merge|unset|remove)\s*\(/g;
      let cm;
      while ((cm = callRe.exec(body)) !== null) {
        const op = cm[1];
        const parsed = extractCallArgs(body, callRe.lastIndex);
        if (!parsed) break;
        callRe.lastIndex = parsed.end;
        const args = splitTopLevelArgs(parsed.inner);
        if (op === 'set' && args.length >= 2) {
          const p = String(parseLooseValue(args[0]) || '').trim();
          if (p) {
            setPath(next, p, parseLooseValue(args[1]));
            changed = true;
          }
        } else if ((op === 'assign' || op === 'merge') && args.length >= 1) {
          if (args.length >= 2) {
            const p = String(parseLooseValue(args[0]) || '').trim();
            const val = parseLooseValue(args[1]);
            if (p && isPlainObject(val)) {
              const cur = getPath(next, p);
              setPath(next, p, mergeDeep(isPlainObject(cur) ? cloneDeep(cur) : {}, val));
              changed = true;
            }
          } else {
            const val = parseLooseValue(args[0]);
            if (isPlainObject(val)) {
              mergeDeep(next, val);
              changed = true;
            }
          }
        } else if ((op === 'unset' || op === 'remove') && args.length >= 1) {
          const p = String(parseLooseValue(args[0]) || '').trim();
          if (p && unsetPath(next, p)) {
            changed = true;
          }
        }
      }
    }

    return { changed, applied: changed, variables: next };
  }

  /**
   * 兼容解析角色卡 data.extensions.tavern_helper 的两种常见格式：
   * 1) 元组数组格式（新版 JS-Slash-Runner）：[["scripts", [...]], ["variables", {...}]]
   * 2) 对象格式：{ scripts: [...], variables: {...} }
   */
  function parseTavernHelperExtension(card) {
    const d = (card && card.data) || {};
    const ext = (d.extensions && typeof d.extensions === 'object') ? d.extensions : {};
    const rawTh = ext.tavern_helper || ext.TavernHelper || null;

    let rawScripts = [];
    let rawVars = null;

    if (Array.isArray(rawTh)) {
      for (const entry of rawTh) {
        if (!Array.isArray(entry) || entry.length < 2) continue;
        const key = String(entry[0] || '').trim().toLowerCase();
        if (key === 'scripts' && Array.isArray(entry[1])) rawScripts = entry[1];
        else if (key === 'variables') rawVars = entry[1];
      }
    } else if (isPlainObject(rawTh)) {
      if (Array.isArray(rawTh.scripts)) rawScripts = rawTh.scripts;
      if ('variables' in rawTh) rawVars = rawTh.variables;
    }

    const scripts = [];
    for (let i = 0; i < rawScripts.length; i++) {
      const s = rawScripts[i];
      if (!s || typeof s !== 'object') continue;
      scripts.push({
        id: String(s.id || `th_script_${i}`),
        name: String(s.name || `脚本 ${i + 1}`).trim(),
        content: typeof s.content === 'string' ? s.content : '',
        enabled: s.enabled !== false,
        info: typeof s.info === 'string' ? s.info : '',
        button: s.button || null,
      });
    }

    const variables = {};
    if (isPlainObject(rawVars)) {
      mergeDeep(variables, rawVars);
    } else if (Array.isArray(rawVars)) {
      for (const item of rawVars) {
        if (Array.isArray(item) && item.length >= 2 && typeof item[0] === 'string') {
          setPath(variables, item[0], item[1]);
        } else if (isPlainObject(item) && typeof item.name === 'string') {
          setPath(variables, item.name, item.value);
        }
      }
    }

    return { scripts, variables };
  }

  /**
   * 写回单个脚本的启用/禁用状态，保持角色卡原有的元组数组或对象格式不变。
   */
  function updateCardScriptEnabled(card, scriptId, enabled) {
    if (!card || !card.data || !card.data.extensions) return false;
    const rawTh = card.data.extensions.tavern_helper || card.data.extensions.TavernHelper;
    let list = null;
    if (Array.isArray(rawTh)) {
      const found = rawTh.find((e) => Array.isArray(e) && String(e[0] || '').toLowerCase() === 'scripts');
      if (found && Array.isArray(found[1])) list = found[1];
    } else if (isPlainObject(rawTh) && Array.isArray(rawTh.scripts)) {
      list = rawTh.scripts;
    }
    if (!list) return false;
    for (let i = 0; i < list.length; i++) {
      const item = list[i];
      if (!item || typeof item !== 'object') continue;
      const curId = String(item.id || `th_script_${i}`);
      if (curId === String(scriptId)) {
        item.enabled = Boolean(enabled);
        return true;
      }
    }
    return false;
  }

  /**
   * 轻量 YAML 解析兜底（当宿主未加载 js-yaml 时解析常见 [initvar] 嵌套映射与对象数组）。
   */
  function parseSimpleYaml(text) {
    const parseScalar = (raw) => {
      const s = String(raw || '').trim();
      if (!s) return '';
      if (s === '{}') return {};
      if (s === '[]') return [];
      if (s === 'true') return true;
      if (s === 'false') return false;
      if (s === 'null' || s === '~') return null;
      if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
        if (s.startsWith('"')) {
          try { return JSON.parse(s); } catch (_) { return s.slice(1, -1); }
        }
        return s.slice(1, -1).replace(/''/g, "'");
      }
      if (/^-?\d+(?:\.\d+)?$/.test(s)) return Number(s);
      return s;
    };
    const stripInlineComment = (line) => {
      let quote = '';
      let esc = false;
      for (let i = 0; i < line.length; i += 1) {
        const ch = line[i];
        if (esc) { esc = false; continue; }
        if (quote) {
          if (ch === '\\' && quote === '"') esc = true;
          else if (ch === quote) quote = '';
          continue;
        }
        if (ch === '"' || ch === "'") { quote = ch; continue; }
        if (ch === '#' && (i === 0 || /\s/.test(line[i - 1]))) return line.slice(0, i);
      }
      return line;
    };
    const lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    const tokens = [];
    for (const rawLine of lines) {
      const cleaned = stripInlineComment(rawLine).replace(/\s+$/, '');
      if (!cleaned.trim() || cleaned.trim() === '---' || cleaned.trim() === '...') continue;
      const indent = cleaned.match(/^ */)[0].length;
      tokens.push({ indent, text: cleaned.slice(indent) });
    }
    if (!tokens.length) return null;

    let pos = 0;
    const parseBlock = (minIndent) => {
      if (pos >= tokens.length) return {};
      const isList = tokens[pos].text.startsWith('- ') || tokens[pos].text === '-';
      if (isList) {
        const arr = [];
        const baseIndent = tokens[pos].indent;
        while (pos < tokens.length && tokens[pos].indent === baseIndent && (tokens[pos].text.startsWith('- ') || tokens[pos].text === '-')) {
          const rest = tokens[pos].text === '-' ? '' : tokens[pos].text.slice(2).trim();
          pos += 1;
          if (!rest) {
            arr.push(pos < tokens.length && tokens[pos].indent > baseIndent ? parseBlock(tokens[pos].indent) : null);
          } else {
            const kv = rest.match(/^([^:]+):(?:\s*(.*))?$/);
            if (kv) {
              const obj = {};
              const k = kv[1].trim().replace(/^["']|["']$/g, '');
              const vStr = (kv[2] || '').trim();
              if (vStr) obj[k] = parseScalar(vStr);
              else if (pos < tokens.length && tokens[pos].indent > baseIndent + 2) obj[k] = parseBlock(tokens[pos].indent);
              else obj[k] = {};
              const itemIndent = baseIndent + 2;
              while (pos < tokens.length && tokens[pos].indent >= itemIndent) {
                const sub = tokens[pos].text.match(/^([^:]+):(?:\s*(.*))?$/);
                if (!sub) break;
                const sk = sub[1].trim().replace(/^["']|["']$/g, '');
                const sv = (sub[2] || '').trim();
                const curInd = tokens[pos].indent;
                pos += 1;
                if (sv) obj[sk] = parseScalar(sv);
                else if (pos < tokens.length && tokens[pos].indent > curInd) obj[sk] = parseBlock(tokens[pos].indent);
                else obj[sk] = {};
              }
              arr.push(obj);
            } else {
              arr.push(parseScalar(rest));
            }
          }
        }
        return arr;
      }

      const obj = {};
      const baseIndent = tokens[pos].indent;
      while (pos < tokens.length && tokens[pos].indent === baseIndent) {
        if (tokens[pos].text.startsWith('- ')) break;
        const m = tokens[pos].text.match(/^([^:]+):(?:\s*(.*))?$/);
        if (!m) { pos += 1; continue; }
        const k = m[1].trim().replace(/^["']|["']$/g, '');
        const vStr = (m[2] || '').trim();
        pos += 1;
        if (vStr) {
          obj[k] = parseScalar(vStr);
        } else if (pos < tokens.length && tokens[pos].indent > baseIndent) {
          obj[k] = parseBlock(tokens[pos].indent);
        } else {
          obj[k] = {};
        }
      }
      return obj;
    };

    const res = parseBlock(tokens[0].indent);
    return isPlainObject(res) ? res : null;
  }

  function parseInitVarContent(raw) {
    const s = String(raw || '').trim();
    if (!s) return null;
    try {
      const parsed = JSON.parse(s);
      if (isPlainObject(parsed)) return parsed;
    } catch (_) { /* 继续按 YAML 解析 */ }
    try {
      const yamlLib = (root && (root.YAML || root.jsyaml)) || null;
      if (yamlLib && typeof yamlLib.load === 'function') {
        const parsed = yamlLib.load(s);
        if (isPlainObject(parsed)) return parsed;
      }
    } catch (_) { /* 退回内置轻量 YAML 解析 */ }
    try {
      const parsed = parseSimpleYaml(s);
      if (isPlainObject(parsed)) return parsed;
    } catch (_) { /* 忽略无法解析的条目 */ }
    return null;
  }

  /**
   * 扫描角色卡内嵌 character_book 中带 [initvar] 标记的条目，解析初始 stat_data。
   * 注意：MVU 规范要求 [initvar] 条目默认保持关闭（enabled: false，如「[initvar]变量初始化勿开」），
   * 以免被直接送进 AI 提示词，但变量初始化时必须读取！
   */
  function extractCharacterBookInitVars(card) {
    const out = {};
    const book = card && card.data && card.data.character_book;
    const entries = book && Array.isArray(book.entries) ? book.entries : [];
    for (const entry of entries) {
      if (!entry || typeof entry !== 'object') continue;
      const label = String(entry.comment || entry.name || '').toLowerCase();
      if (!label.includes('[initvar]')) continue;
      const parsed = parseInitVarContent(entry.content);
      if (isPlainObject(parsed)) mergeDeep(out, parsed);
    }
    return out;
  }

  /**
   * 从角色卡 data.extensions.tavern_helper.variables、character_book [initvar] 及开场白提取初始变量快照。
   */
  function extractInitialCardVariables(card) {
    const parsed = parseTavernHelperExtension(card);
    let vars = parsed.variables;
    const bookInit = extractCharacterBookInitVars(card);
    if (Object.keys(bookInit).length) {
      if (!isPlainObject(vars.stat_data)) vars.stat_data = {};
      mergeDeep(vars.stat_data, bookInit);
    }
    const d = (card && card.data) || {};
    if (typeof d.first_mes === 'string' && d.first_mes) {
      const applied = applyUpdateVariableBlock(vars, d.first_mes);
      if (applied.changed) vars = applied.variables;
    }
    return vars;
  }

  const MVU_FLOOR_VAR_KEYS = new Set([
    'stat_data',
    'display_data',
    'delta_data',
    'schema',
    'initialized_lorebooks',
  ]);

  /**
   * 将消息级变量同步到聊天级变量（chat_metadata.variables）：
   * - MVU 楼层专属键（stat_data / display_data / delta_data / schema / initialized_lorebooks）严格以本次消息快照为准；
   * - 聊天级独有的顶层键（如角色卡开局选项写入的 `玩法开关`、`开局设定` 等）完整保留，避免被楼层变量整包覆盖。
   */
  function syncMessageVarsIntoChat(existingChatVars, msgVars) {
    const base = isPlainObject(existingChatVars) ? cloneDeep(existingChatVars) : {};
    const next = isPlainObject(msgVars) ? cloneDeep(msgVars) : {};
    for (const k of Object.keys(base)) {
      if (!Object.prototype.hasOwnProperty.call(next, k) && !MVU_FLOOR_VAR_KEYS.has(k)) {
        next[k] = base[k];
      }
    }
    return next;
  }

  /**
   * 唯一的消息变量写入入口：同步维护 msg.variables、msg.extra.variables、
   * msg.extra.swipeVariables[swipe_id]，并在第 0 楼或最新楼层镜像到 session.chat_metadata.variables（同时保留聊天级独有顶层键）。
   * Mvu.replaceMvuData 与 theater-ui.js 所有消息变量写路径共用此函数，避免多套写路径字段脱节。
   */
  function writeMessageVariables(msg, vars, session, idx) {
    if (!msg || typeof msg !== 'object') return {};
    const next = isPlainObject(vars) ? cloneDeep(vars) : {};
    const sKey = String(Math.max(0, Number(msg.swipe_id) || 0));
    msg.variables = next;
    const prevExtra = (msg.extra && typeof msg.extra === 'object') ? msg.extra : {};
    const prevMap = (prevExtra.swipeVariables && typeof prevExtra.swipeVariables === 'object')
      ? prevExtra.swipeVariables
      : {};
    msg.extra = Object.assign({}, prevExtra, {
      variables: cloneDeep(next),
      swipeVariables: Object.assign({}, prevMap, { [sKey]: cloneDeep(next) }),
    });
    if (session && typeof session === 'object') {
      const msgs = Array.isArray(session.messages) ? session.messages : [];
      const floorIdx = Number.isFinite(Number(idx)) ? Math.floor(Number(idx)) : msgs.indexOf(msg);
      if (floorIdx === 0 || (msgs.length > 0 && floorIdx === msgs.length - 1)) {
        if (!session.chat_metadata || typeof session.chat_metadata !== 'object') {
          session.chat_metadata = {};
        }
        session.chat_metadata.variables = syncMessageVarsIntoChat(session.chat_metadata.variables, next);
      }
    }
    return next;
  }

  const variableUtils = {
    cloneDeep,
    isPlainObject,
    getPath,
    setPath,
    unsetPath,
    mergeDeep,
    applyUpdateVariableBlock,
    parseTavernHelperExtension,
    updateCardScriptEnabled,
    extractInitialCardVariables,
    syncMessageVarsIntoChat,
    writeMessageVariables,
  };

  function createEventBus() {
    const map = new Map();
    const bus = {
      on(event, fn) {
        if (!event || typeof fn !== 'function') return bus;
        if (!map.has(event)) map.set(event, new Set());
        map.get(event).add(fn);
        return bus;
      },
      once(event, fn) {
        if (!event || typeof fn !== 'function') return bus;
        const wrap = (...args) => {
          bus.off(event, wrap);
          fn(...args);
        };
        return bus.on(event, wrap);
      },
      off(event, fn) {
        const set = map.get(event);
        if (set) set.delete(fn);
        return bus;
      },
      removeListener(event, fn) {
        return bus.off(event, fn);
      },
      emit(event, ...args) {
        const set = map.get(event);
        if (!set) return;
        for (const fn of Array.from(set)) {
          try {
            fn(...args);
          } catch (err) {
            if (typeof console !== 'undefined' && console.warn) {
              console.warn(`[STCompat] event listener error (${event}):`, err);
            }
          }
        }
      },
      async emitAwait(event, ...args) {
        const set = map.get(event);
        if (!set) return;
        for (const fn of Array.from(set)) {
          try {
            await fn(...args);
          } catch (err) {
            if (typeof console !== 'undefined' && console.warn) {
              console.warn(`[STCompat] async listener error (${event}):`, err);
            }
          }
        }
      },
    };
    return bus;
  }

  function createCompatInstance() {
    const eventSource = createEventBus();
    const extensionPrompts = new Map();

    const host = {
      cards: [],
      activeCard: null,
      activeSession: null,
      config: {},
      lorebooks: [],
      persona: null,
      saveSessionFn: null,
      reloadChatFn: null,
      completeFn: null,
      saveSettingsFn: null,
    };

    let extensionSettings = {};
    let settingsLoaded = false;
    const chatArray = [];
    let chatMetadata = {};
    let lastSessionId = '';
    let metaTimer = null;
    let settingsTimer = null;
    const VEYRA_EXTRA_KEYS = new Set(['variables', 'swipeVariables', 'loreTimers']);
    const VEYRA_META_KEYS = new Set(['variables', 'script_variables', 'global_variables', 'loreState']);

    function mergeExtraPreserveExtension(sessionExtra, stExtra) {
      const base = (sessionExtra && typeof sessionExtra === 'object') ? Object.assign({}, sessionExtra) : {};
      if (stExtra && typeof stExtra === 'object') {
        for (const [k, v] of Object.entries(stExtra)) {
          if (!VEYRA_EXTRA_KEYS.has(k) && v !== undefined) {
            base[k] = v;
          }
        }
      }
      return base;
    }

    function mergeMetaPreserveExtension(sessionMeta, stMeta) {
      const base = (sessionMeta && typeof sessionMeta === 'object') ? sessionMeta : {};
      if (stMeta && typeof stMeta === 'object' && stMeta !== base) {
        for (const [k, v] of Object.entries(stMeta)) {
          if (!VEYRA_META_KEYS.has(k) && v !== undefined) {
            base[k] = v;
          }
        }
      }
      return base;
    }

    function getUserName() {
      const personaName = String((host.persona && host.persona.name) || '').trim();
      if (personaName) return personaName;
      return String((host.config && host.config.user_name) || '你').trim() || '你';
    }

    function getUserPersonaText() {
      const personaText = String((host.persona && host.persona.description) || '').trim();
      if (personaText) return personaText;
      return String((host.config && host.config.user_persona) || '').trim();
    }

    /** 角色卡绑定的主世界书名（source_card_id 精确匹配优先，其次 character_ids 绑定，最后引擎快照）。 */
    function primaryWorldbookNameFor(card) {
      const cardId = String((card && card.id) || '');
      if (!cardId) return '';
      const books = (host.lorebooks || []).filter((b) => b && b.deleted !== true);
      const exact = books.find((b) => String(b.source_card_id || '') === cardId);
      if (exact && exact.name) return String(exact.name);
      const bound = books.find((b) => Array.isArray(b.character_ids)
        && b.character_ids.map(String).indexOf(cardId) >= 0);
      if (bound && bound.name) return String(bound.name);
      const engine = typeof globalThis !== 'undefined' ? globalThis.VeyraTheater : null;
      const lb = engine && engine.lorebook;
      if (lb && typeof lb.buildWorldbookSnapshot === 'function') {
        try {
          const snap = lb.buildWorldbookSnapshot(books, card);
          if (snap && snap.primaryName) return String(snap.primaryName);
        } catch (_) { /* 忽略 */ }
      }
      return '';
    }

    function getCharName() {
      const card = host.activeCard;
      return String((card && card.data && card.data.name) || '角色').trim() || '角色';
    }

    function substituteParams(content) {
      const charName = getCharName();
      const userName = getUserName();
      const personaText = getUserPersonaText();
      const text = String(content || '');
      const pipeline = root && root.VeyraTheater && root.VeyraTheater.promptPipeline;
      if (pipeline && typeof pipeline.replaceMacros === 'function') {
        try {
          const card = host.activeCard;
          const cardData = (card && card.data && typeof card.data === 'object') ? card.data : {};
          const session = host.activeSession;
          const msgs = (session && Array.isArray(session.messages)) ? session.messages : [];
          const meta = (session && session.chat_metadata && typeof session.chat_metadata === 'object') ? session.chat_metadata : {};
          const lastMsg = msgs.length ? msgs[msgs.length - 1] : null;
          return pipeline.replaceMacros(text, {
            charName,
            userName,
            personaDescription: personaText,
            cardData,
            messageVariables: (meta.variables && typeof meta.variables === 'object') ? meta.variables : {},
            globalMacroVars: (meta.global_variables && typeof meta.global_variables === 'object') ? meta.global_variables : {},
            chatMessages: msgs,
            chatId: String((session && session.id) || ''),
            lastMessageId: Math.max(0, msgs.length - 1),
            lastSwipeId: lastMsg
              ? ((Array.isArray(lastMsg.swipes) && lastMsg.swipes.length) ? lastMsg.swipes.length : 1)
              : '',
            currentSwipeId: lastMsg ? (Number(lastMsg.swipe_id) || 0) + 1 : '',
            lastGenerationType: String(host.lastGenerationType || 'normal'),
          });
        } catch (_) { /* 退回基础替换 */ }
      }
      return text
        .replace(/\{\{\s*char\s*\}\}/gi, () => charName)
        .replace(/\{\{\s*user\s*\}\}/gi, () => userName)
        .replace(/\{\{\s*persona\s*\}\}/gi, () => personaText)
        .replace(/<BOT>/g, () => charName)
        .replace(/<USER>/g, () => userName);
    }

    /** 页面侧的世界书快照（与 iframe 注入的是同一份构造逻辑）。 */
    function currentWorldbooks() {
      const engine = (root && root.VeyraTheater && root.VeyraTheater.lorebook) || null;
      if (engine && typeof engine.buildWorldbookSnapshot === 'function') {
        return engine.buildWorldbookSnapshot(host.lorebooks || [], host.activeCard);
      }
      return { primaryName: null, additionalNames: [], globalNames: [], booksByName: {} };
    }

    /** 当前会话的世界书求值（供 ST 兼容层 getWorldInfoPrompt 与 UI 共用同一套引擎）。 */
    function evaluateWorldInfo() {
      const engine = (root && root.VeyraTheater && root.VeyraTheater.lorebook) || null;
      if (!engine || typeof engine.evaluateLorebooks !== 'function') return null;
      const books = Array.isArray(host.lorebooks) ? host.lorebooks : [];
      const card = host.activeCard;
      const embedded = card && card.data && card.data.character_book;
      if (!books.length && !embedded) return null;
      const messages = chatArray.length
        ? chatArray
        : ((host.activeSession && Array.isArray(host.activeSession.messages)) ? host.activeSession.messages : []);
      const depths = books.map((b) => Number(b && b.scan_depth) || 0);
      const cfg = (host.config && typeof host.config === 'object') ? host.config : {};
      const cardData = (card && card.data && typeof card.data === 'object') ? card.data : {};
      const allBooks = embedded ? books.concat([embedded]) : books;
      const maxContext = Number(cfg.max_context) || 32768;
      const budgetInfo = typeof engine.resolveWorldInfoBudget === 'function'
        ? engine.resolveWorldInfoBudget(allBooks, { settings: cfg, maxContext })
        : { tokenBudget: 0, source: 'book' };
      const tokenBudget = budgetInfo.tokenBudget;
      const scanData = {
        userName: getUserName(),
        characterName: getCharName(),
        personaDescription: getUserPersonaText(),
        characterDescription: String(cardData.description || ''),
        characterPersonality: String(cardData.personality || ''),
        characterDepthPrompt: String(
          (cardData.extensions && cardData.extensions.depth_prompt && cardData.extensions.depth_prompt.prompt) || '',
        ),
        scenario: String(cardData.scenario || ''),
        creatorNotes: String(cardData.creator_notes ?? cardData.creatorcomment ?? ''),
        cardId: String((card && card.id) || ''),
        cardName: getCharName(),
        cardTags: Array.isArray(cardData.tags) ? cardData.tags : [],
      };
      return engine.evaluateLorebooks({
        books,
        card,
        messages,
        scanDepth: Math.max(4, ...(embedded ? allBooks : books).map((b) => Number(b && b.scan_depth) || 0)),
        tokenBudget,
        recursiveScanning: cfg.world_info_recursive !== false
          && allBooks.some((b) => !b || b.recursive_scanning !== false),
        maxRecursionSteps: Math.max(0, Math.trunc(Number(cfg.world_info_max_recursion_steps) || 0)),
        minActivations: Math.max(0, Math.trunc(Number(cfg.world_info_min_activations) || 0)),
        minActivationsDepthMax: Math.max(0, Math.trunc(Number(cfg.world_info_min_activations_depth_max) || 0)),
        caseSensitive: Boolean(cfg.world_info_case_sensitive),
        matchWholeWords: Boolean(cfg.world_info_match_whole_words),
        useGroupScoring: Boolean(cfg.world_info_use_group_scoring),
        includeNames: cfg.world_info_include_names !== false,
        characterStrategy: Number.isFinite(Number(cfg.world_info_character_strategy))
          ? Number(cfg.world_info_character_strategy)
          : 1,
        scanData,
        substituteParams,
      });
    }

    function toStMessage(msg) {
      const isUser = msg.role === 'user';
      const isSystem = msg.role === 'system';
      const swipes = Array.isArray(msg.swipes) && msg.swipes.length ? msg.swipes.slice() : [String(msg.content || '')];
      const swipeId = Math.max(0, Math.min(swipes.length - 1, Number(msg.swipe_id) || 0));
      return {
        id: msg.id,
        name: msg.name || (isUser ? getUserName() : getCharName()),
        is_user: isUser,
        is_system: isSystem,
        mes: swipes[swipeId],
        swipes,
        swipe_id: swipeId,
        send_date: msg.send_date || new Date(msg.created_at || Date.now()).toISOString(),
        extra: (msg.extra && typeof msg.extra === 'object') ? msg.extra : {},
      };
    }

    function syncFromSession(session, card, cards, config) {
      if (Array.isArray(cards)) host.cards = cards;
      if (card !== undefined) host.activeCard = card;
      if (config !== undefined) host.config = config || {};
      host.activeSession = session || null;

      const rawMsgs = (session && Array.isArray(session.messages)) ? session.messages : [];
      const nextSessionId = (session && session.id) ? String(session.id) : '';
      const sameSession = Boolean(nextSessionId && nextSessionId === lastSessionId);

      if (sameSession) {
        // 同一会话内原地更新 chatArray 与已有消息对象引用，避免正在异步执行的扩展（如柏宝书首轮摘要）
        // 持有的 ctx.chat / chat[i] 引用被换掉导致 extra.bbs_leaf 丢失。
        const prevById = new Map();
        for (const item of chatArray) {
          if (item && item.id) prevById.set(item.id, item);
        }
        const nextItems = rawMsgs.map((m, idx) => {
          const fresh = toStMessage(m);
          const prev = (m && m.id && prevById.get(m.id))
            || (!m.id && chatArray[idx] && !chatArray[idx].id ? chatArray[idx] : null);
          if (!prev) {
            m.extra = fresh.extra;
            return fresh;
          }
          const mergedExtra = mergeExtraPreserveExtension(m.extra, prev.extra);
          m.extra = mergedExtra;
          prev.id = fresh.id;
          prev.name = fresh.name;
          prev.is_user = fresh.is_user;
          prev.is_system = fresh.is_system || Boolean(mergedExtra && mergedExtra.bbs_hidden);
          prev.mes = fresh.mes;
          prev.swipes = fresh.swipes;
          prev.swipe_id = fresh.swipe_id;
          prev.send_date = fresh.send_date;
          prev.extra = mergedExtra;
          return prev;
        });
        chatArray.length = 0;
        for (const item of nextItems) chatArray.push(item);
        if (session) {
          if (!session.chat_metadata || typeof session.chat_metadata !== 'object') {
            session.chat_metadata = {};
          }
          mergeMetaPreserveExtension(session.chat_metadata, chatMetadata);
          chatMetadata = session.chat_metadata;
        }
      } else {
        chatArray.length = 0;
        for (const m of rawMsgs) {
          const fresh = toStMessage(m);
          if (m && typeof m === 'object' && (!m.extra || typeof m.extra !== 'object')) {
            m.extra = fresh.extra;
          }
          chatArray.push(fresh);
        }
        if (session) {
          if (!session.chat_metadata || typeof session.chat_metadata !== 'object') {
            session.chat_metadata = {};
          }
          chatMetadata = session.chat_metadata;
        } else {
          chatMetadata = {};
        }
      }
      lastSessionId = nextSessionId;
    }

    function mergeIntoSession(targetSession) {
      if (!targetSession || !lastSessionId || String(targetSession.id || '') !== lastSessionId) return;
      const byId = new Map();
      for (const stMsg of chatArray) {
        if (stMsg && stMsg.id) byId.set(stMsg.id, stMsg);
      }
      if (Array.isArray(targetSession.messages)) {
        targetSession.messages.forEach((m, idx) => {
          if (!m || typeof m !== 'object') return;
          const stMsg = (m.id && byId.get(m.id)) || chatArray[idx];
          if (stMsg && stMsg.extra && typeof stMsg.extra === 'object') {
            m.extra = mergeExtraPreserveExtension(m.extra, stMsg.extra);
          }
        });
      }
      if (!targetSession.chat_metadata || typeof targetSession.chat_metadata !== 'object') {
        targetSession.chat_metadata = {};
      }
      mergeMetaPreserveExtension(targetSession.chat_metadata, chatMetadata);
    }

    function applyChatArrayBackToSession() {
      const sess = host.activeSession;
      if (!sess) return null;
      const curMsgs = Array.isArray(sess.messages) ? sess.messages : [];
      const streamingTail = curMsgs.filter((m) => m && m._streaming);
      const prevById = new Map(curMsgs.filter((m) => m && m.id).map((m) => [m.id, m]));
      const synced = chatArray.map((stMsg, idx) => {
        const orig = (stMsg.id && prevById.get(stMsg.id)) || curMsgs[idx] || null;
        const origRole = orig && orig.role;
        const role = stMsg.is_user
          ? 'user'
          : (stMsg.is_system ? (origRole === 'user' || origRole === 'assistant' ? origRole : 'system') : 'assistant');
        const mesText = String(stMsg.mes || '');
        const swipes = Array.isArray(stMsg.swipes) && stMsg.swipes.length ? stMsg.swipes.map((s) => String(s || '')) : null;
        const swipeId = swipes ? Math.max(0, Math.min(swipes.length - 1, Number(stMsg.swipe_id) || 0)) : 0;
        if (swipes) {
          swipes[swipeId] = mesText;
        }
        const mergedExtra = mergeExtraPreserveExtension(orig && orig.extra, stMsg.extra);
        if (orig && typeof orig === 'object' && !orig._streaming) {
          orig.id = orig.id || stMsg.id || `m_${Date.now()}_${idx}`;
          orig.role = role;
          orig.content = mesText;
          orig.name = stMsg.name || orig.name;
          orig.send_date = stMsg.send_date || orig.send_date;
          orig.extra = mergedExtra;
          if (swipes) {
            orig.swipes = swipes;
            orig.swipe_id = swipeId;
          }
          return orig;
        }
        const merged = {
          id: stMsg.id || `m_${Date.now()}_${idx}`,
          role,
          content: mesText,
          name: stMsg.name,
          send_date: stMsg.send_date,
          extra: mergedExtra,
        };
        if (swipes) {
          merged.swipes = swipes;
          merged.swipe_id = swipeId;
        }
        return merged;
      });
      const syncedIds = new Set(synced.map((m) => m && m.id).filter(Boolean));
      const keptStreaming = streamingTail.filter((m) => !m.id || !syncedIds.has(m.id));
      sess.messages = synced.concat(keptStreaming);
      sess.chat_metadata = chatMetadata;
      return Object.assign({}, sess, {
        messages: synced,
      });
    }

    async function saveChat() {
      if (!host.activeSession) return;
      const snapshot = applyChatArrayBackToSession();
      const hasStreaming = Array.isArray(host.activeSession.messages)
        && host.activeSession.messages.some((m) => m && m._streaming);
      if (snapshot && typeof host.saveSessionFn === 'function') {
        const saved = await host.saveSessionFn(snapshot);
        if (saved && !hasStreaming) host.activeSession = saved;
      }
    }

    async function saveMetadata() {
      if (!host.activeSession) return;
      host.activeSession.chat_metadata = chatMetadata;
      const curMsgs = Array.isArray(host.activeSession.messages) ? host.activeSession.messages : [];
      const hasStreaming = curMsgs.some((m) => m && m._streaming);
      const snapshot = hasStreaming
        ? Object.assign({}, host.activeSession, { messages: curMsgs.filter((m) => !(m && m._streaming)) })
        : host.activeSession;
      if (typeof host.saveSessionFn === 'function') {
        const saved = await host.saveSessionFn(snapshot);
        if (saved && !hasStreaming) host.activeSession = saved;
      }
    }

    function saveMetadataDebounced() {
      if (metaTimer) clearTimeout(metaTimer);
      metaTimer = setTimeout(() => {
        metaTimer = null;
        saveMetadata().catch(() => {});
      }, 250);
    }

    async function saveSettingsNow() {
      if (!settingsLoaded) return;
      if (typeof host.saveSettingsFn === 'function') {
        await host.saveSettingsFn(extensionSettings);
        return;
      }
      if (typeof fetch === 'function') {
        await fetch('/api/theater/extension-settings', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ settings: extensionSettings }),
        });
      }
    }

    function saveSettingsDebounced() {
      if (!settingsLoaded) return;
      if (settingsTimer) clearTimeout(settingsTimer);
      settingsTimer = setTimeout(() => {
        settingsTimer = null;
        saveSettingsNow().catch(() => {});
      }, 250);
    }

    function setExtensionPrompt(key, value, position, depth, scan, role, filter) {
      const k = String(key || '').trim();
      if (!k) return;
      const val = String(value || '');
      if (!val) {
        extensionPrompts.delete(k);
        return;
      }
      extensionPrompts.set(k, {
        key: k,
        value: val,
        position: Number.isFinite(Number(position)) ? Number(position) : 1,
        depth: Number.isFinite(Number(depth)) ? Number(depth) : 4,
        scan: Boolean(scan),
        role: role === undefined ? 0 : role,
        filter: typeof filter === 'function' ? filter : null,
      });
    }

    function getExtensionPrompts() {
      return Array.from(extensionPrompts.values());
    }

    const DEFAULT_QUIET_TIMEOUT_MS = 60000;

    async function generateRaw(opts) {
      const options = opts || {};
      const msgs = [];
      if (options.systemPrompt) {
        msgs.push({ role: 'system', content: substituteParams(options.systemPrompt) });
      }
      if (Array.isArray(options.prompt)) {
        for (const item of options.prompt) {
          if (item && typeof item === 'object' && item.content) {
            msgs.push({ role: item.role || 'user', content: substituteParams(item.content) });
          }
        }
      } else {
        msgs.push({ role: 'user', content: substituteParams(options.prompt || '') });
      }
      if (options.prefill) {
        msgs.push({ role: 'assistant', content: String(options.prefill) });
      }
      const sampling = {};
      if (Number.isFinite(Number(options.responseLength)) && Number(options.responseLength) > 0) {
        sampling.max_tokens = Number(options.responseLength);
      }

      const timeoutMs = Math.max(1000, Math.min(180000, Number(options.timeoutMs) || DEFAULT_QUIET_TIMEOUT_MS));
      const ctrl = new AbortController();
      const extSignal = options.signal;
      let onExtAbort = null;
      if (extSignal) {
        if (extSignal.aborted) {
          const err = new Error('静默生成已取消');
          err.name = 'AbortError';
          throw err;
        }
        onExtAbort = () => ctrl.abort();
        extSignal.addEventListener('abort', onExtAbort, { once: true });
      }
      let timer = null;
      const timeoutPromise = new Promise((_, reject) => {
        timer = setTimeout(() => {
          const err = new Error(`静默生成超时（${Math.round(timeoutMs / 1000)}s）`);
          err.name = 'TimeoutError';
          reject(err);
          ctrl.abort();
        }, timeoutMs);
      });

      const cleanup = () => {
        if (timer) { clearTimeout(timer); timer = null; }
        if (extSignal && onExtAbort) extSignal.removeEventListener('abort', onExtAbort);
      };

      try {
        if (typeof host.completeFn === 'function') {
          const text = await Promise.race([
            Promise.resolve(host.completeFn(msgs, sampling, { signal: ctrl.signal, timeoutMs })),
            timeoutPromise,
          ]);
          return String(text || '');
        }
        if (typeof fetch === 'function') {
          const runFetch = async () => {
            const resp = await fetch('/api/theater/chat/complete', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ messages: msgs, sampling }),
              signal: ctrl.signal,
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || data.ok === false) {
              throw new Error(data.error || `生成失败（HTTP ${resp.status}）`);
            }
            return String(data.text || '');
          };
          return await Promise.race([runFetch(), timeoutPromise]);
        }
        throw new Error('当前环境不支持 generateRaw');
      } finally {
        cleanup();
      }
    }

    async function generateQuietPrompt(promptOrOpts, systemPrompt, skipWIAN, responseLength) {
      if (promptOrOpts && typeof promptOrOpts === 'object') {
        return generateRaw({
          prompt: promptOrOpts.quietPrompt || promptOrOpts.prompt || '',
          systemPrompt: promptOrOpts.systemPrompt || '',
          responseLength: promptOrOpts.responseLength,
          prefill: promptOrOpts.prefill,
          timeoutMs: promptOrOpts.timeoutMs,
          signal: promptOrOpts.signal,
        });
      }
      return generateRaw({
        prompt: String(promptOrOpts || ''),
        systemPrompt: typeof systemPrompt === 'string' ? systemPrompt : '',
        responseLength: Number.isFinite(Number(responseLength)) ? Number(responseLength) : undefined,
      });
    }

    async function runGenerateInterceptors(interceptorNames, type) {
      let aborted = false;
      const abortFn = (flag) => {
        if (flag !== false) aborted = true;
      };
      const names = Array.isArray(interceptorNames) ? interceptorNames : [];
      for (const fnName of names) {
        const name = String(fnName || '').trim();
        if (!name) continue;
        const fn = root && typeof root[name] === 'function' ? root[name] : null;
        if (!fn) continue;
        try {
          await fn(chatArray, ctx.maxContext, abortFn, type || 'normal');
        } catch (err) {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn(`[STCompat] generate_interceptor (${name}) 异常:`, err);
          }
        }
        if (aborted) return { aborted: true };
      }
      return { aborted: false };
    }

    const ctx = {
      get chat() { return chatArray; },
      set chat(v) {
        if (Array.isArray(v)) {
          chatArray.length = 0;
          for (const item of v) chatArray.push(item);
        }
      },
      get chatMetadata() { return chatMetadata; },
      set chatMetadata(v) { if (v && typeof v === 'object') chatMetadata = v; },
      get extensionSettings() { return extensionSettings; },
      set extensionSettings(v) { if (v && typeof v === 'object') extensionSettings = v; },
      get name1() { return getUserName(); },
      get name2() { return getCharName(); },
      get characters() {
        return (host.cards || []).map((c) => {
          const data = c.data || {};
          const extensions = (data.extensions && typeof data.extensions === 'object')
            ? Object.assign({}, data.extensions)
            : {};
          // MVU 读 card.data.extensions.world 找主世界书，这里按卡的绑定关系补上
          if (!extensions.world) {
            const world = primaryWorldbookNameFor(c);
            if (world) extensions.world = world;
          }
          return {
            name: data.name || '角色',
            avatar: `${c.id}.png`,
            data: Object.assign({}, data, { extensions }),
          };
        });
      },
      get characterId() {
        if (!host.activeCard || !Array.isArray(host.cards)) return undefined;
        const idx = host.cards.findIndex((c) => c.id === host.activeCard.id);
        return idx >= 0 ? idx : undefined;
      },
      groupId: undefined,
      maxContext: 32768,
      eventSource,
      eventTypes: EVENT_TYPES,
      event_types: EVENT_TYPES,
      getCurrentChatId: () => (host.activeSession && host.activeSession.id) || undefined,
      getRequestHeaders: () => ({ 'Content-Type': 'application/json' }),
      reloadCurrentChat: async () => {
        if (typeof host.reloadChatFn === 'function') await host.reloadChatFn();
      },
      saveChat,
      saveMetadata,
      saveMetadataDebounced,
      saveSettingsDebounced,
      setExtensionPrompt,
      generateRaw,
      generateQuietPrompt,
      substituteParams,
      executeSlashCommandsWithOptions: async (command, options) => {
        const rawCmd = String(command == null ? '' : command).trim();
        // 优先处理扩展常用宿主命令：/sendas（柏宝书拦截提示楼）与 /hide /unhide（窗口隐藏楼层）
        const sendAsMatch = rawCmd.match(/^\/sendas(?:\s+([\s\S]*))?$/i);
        if (sendAsMatch) {
          let rest = String(sendAsMatch[1] || '').trim();
          let speaker = getCharName();
          // 解析前导命名参数（name="..." / name=... / avatar="..."）
          let parsing = true;
          while (parsing && rest) {
            const quoted = rest.match(/^(name|avatar|compact|at)=("([^"\\]*(?:\\.[^"\\]*)*)"|'([^'\\]*(?:\\.[^'\\]*)*)')(?:\s+|$)/i);
            if (quoted) {
              const key = quoted[1].toLowerCase();
              const val = (quoted[3] !== undefined ? quoted[3] : quoted[4]).replace(/\\(["'\\])/g, '$1');
              if (key === 'name' && val.trim()) speaker = val.trim();
              rest = rest.slice(quoted[0].length);
              continue;
            }
            const bare = rest.match(/^(name|avatar|compact|at)=([^\s]+)(?:\s+|$)/i);
            if (bare) {
              if (bare[1].toLowerCase() === 'name' && bare[2].trim()) speaker = bare[2].trim();
              rest = rest.slice(bare[0].length);
              continue;
            }
            parsing = false;
          }
          const expanded = substituteParams(rest.replace(/\{\{\s*newline\s*\}\}/gi, '\n')).trim();
          if (!expanded) return { pipe: '', value: '', ok: true };
          const sess = host.activeSession;
          const now = Date.now();
          const newMsg = {
            id: `m_sendas_${now}_${Math.random().toString(36).slice(2, 6)}`,
            role: 'assistant',
            name: speaker,
            content: expanded,
            swipes: [expanded],
            swipe_id: 0,
            created_at: now,
            extra: {},
          };
          if (sess && Array.isArray(sess.messages)) {
            sess.messages.push(newMsg);
          }
          const stMsg = toStMessage(newMsg);
          chatArray.push(stMsg);
          if (typeof host.onSendAsMessage === 'function') {
            try {
              await host.onSendAsMessage(newMsg, chatArray.length - 1);
            } catch (_) { /* 渲染回调异常不影响返回 */ }
          }
          return { pipe: expanded, value: expanded, ok: true };
        }
        const hideMatch = rawCmd.match(/^\/(hide|unhide)\s+([0-9]+(?:\s*-\s*[0-9]+)?)$/i);
        if (hideMatch) {
          const isHide = hideMatch[1].toLowerCase() === 'hide';
          const parts = hideMatch[2].split('-').map((n) => parseInt(n.trim(), 10));
          const start = Math.max(0, parts[0]);
          const end = Math.min(chatArray.length - 1, parts.length > 1 ? parts[1] : start);
          for (let i = start; i <= end; i += 1) {
            if (chatArray[i]) {
              chatArray[i].is_system = isHide;
              chatArray[i].extra = Object.assign({}, chatArray[i].extra || {}, { bbs_hidden: isHide });
            }
            if (host.activeSession && Array.isArray(host.activeSession.messages) && host.activeSession.messages[i]) {
              const target = host.activeSession.messages[i];
              target.extra = Object.assign({}, target.extra || {}, { bbs_hidden: isHide });
            }
          }
          return { pipe: '', value: '', ok: true };
        }

        const engine = (root && root.VeyraTheater && root.VeyraTheater.stscript)
          || (typeof require === 'function' ? (() => { try { return require('./stscript-engine.js'); } catch (_) { return null; } })() : null);
        if (!engine || typeof engine.execute !== 'function') return { pipe: '', ok: false, error: '未加载 STscript 引擎' };
        const opt = options && typeof options === 'object' ? options : {};
        const getStore = (scope) => {
          const sess = host.activeSession;
          if (!sess || typeof sess !== 'object') return {};
          if (!sess.chat_metadata || typeof sess.chat_metadata !== 'object') sess.chat_metadata = {};
          const key = scope === 'global' ? 'global_variables' : 'variables';
          if (!sess.chat_metadata[key] || typeof sess.chat_metadata[key] !== 'object') sess.chat_metadata[key] = {};
          return sess.chat_metadata[key];
        };
        let mutated = false;
        const res = await engine.execute(command, {
          initialPipe: opt.pipe,
          maxSteps: opt.maxSteps,
          maxDepth: opt.maxDepth,
          maxSends: opt.maxSends,
          closures: opt.closures || host.slashClosures || null,
          substituteParams,
          getVar: (key, scope) => {
            const store = getStore(scope);
            return Object.prototype.hasOwnProperty.call(store, key) ? store[key] : '';
          },
          setVar: (key, val, scope) => {
            const store = getStore(scope);
            store[key] = val;
            mutated = true;
          },
          flushVar: (key, scope) => {
            const sess = host.activeSession;
            if (!sess || typeof sess !== 'object') return;
            if (!sess.chat_metadata || typeof sess.chat_metadata !== 'object') return;
            const field = scope === 'global' ? 'global_variables' : 'variables';
            if (key) {
              if (sess.chat_metadata[field] && typeof sess.chat_metadata[field] === 'object') {
                delete sess.chat_metadata[field][key];
                mutated = true;
              }
            } else {
              sess.chat_metadata[field] = {};
              mutated = true;
            }
          },
          onEcho: opt.onEcho || host.onEcho,
          onSetInput: opt.onSetInput || host.onSetInput,
          onSend: opt.onSend || host.onSend,
          onTrigger: opt.onTrigger || host.onTrigger,
          onButtons: opt.onButtons || host.onButtons,
          onInput: opt.onInput || host.onInput,
          onPopup: opt.onPopup || host.onPopup,
          onSys: opt.onSys || host.onSys,
          onDel: opt.onDel || host.onDel,
          countTokens: opt.countTokens || host.countTokens,
          isGenerating: opt.isGenerating || host.isGenerating,
          onGenerate: opt.onGenerate || host.onGenerate,
          onSprite: opt.onSprite || host.onSprite,
          onNote: opt.onNote || host.onNote,
          onBg: opt.onBg || host.onBg,
          onUnsupported: opt.onUnsupported || host.onUnsupportedSlash,
        });
        if (mutated) saveMetadataDebounced();
        return res;
      },
      getWorldInfoPrompt: async () => {
        const res = evaluateWorldInfo();
        if (!res) {
          return { worldInfoString: '', worldInfoBefore: '', worldInfoAfter: '', worldInfoDepth: [] };
        }
        return {
          worldInfoString: res.beforeChar.concat(res.afterChar).join('\n'),
          worldInfoBefore: res.beforeChar.join('\n'),
          worldInfoAfter: res.afterChar.join('\n'),
          worldInfoDepth: res.atDepth.map((d) => ({
            depth: d.depth,
            role: d.role === 'user' ? 1 : (d.role === 'assistant' ? 2 : 0),
            entries: [d.content],
          })),
        };
      },
      getWorldInfoNames: () => (Array.isArray(host.lorebooks) ? host.lorebooks : [])
        .filter((b) => b && b.enabled !== false && b.deleted !== true)
        .map((b) => String(b.name || ''))
        .filter(Boolean),
      // 世界书读取（MVU / 酒馆助手在页面侧也会用到同名接口）
      getCharWorldbookNames: () => {
        const snap = currentWorldbooks();
        return { primary: snap.primaryName, additional: snap.additionalNames.slice() };
      },
      getCurrentCharPrimaryLorebook: () => currentWorldbooks().primaryName,
      getGlobalWorldbookNames: () => currentWorldbooks().globalNames.slice(),
      getWorldbookNames: () => Object.keys(currentWorldbooks().booksByName),
      getLorebooks: () => Object.keys(currentWorldbooks().booksByName),
      getWorldbook: async (name) => {
        const snap = currentWorldbooks();
        const key = String(name === undefined || name === null ? '' : name).trim();
        const list = key ? snap.booksByName[key] : null;
        return Array.isArray(list) ? cloneDeep(list) : [];
      },
      getLorebookEntries: async (name) => {
        const snap = currentWorldbooks();
        const key = String(name === undefined || name === null ? '' : name).trim();
        const list = key ? snap.booksByName[key] : null;
        return Array.isArray(list) ? cloneDeep(list) : [];
      },
      getChatWorldbookName: async () => currentWorldbooks().primaryName || '',
    };

    const Mvu = {
      events: {
        COMMAND_PARSED: 'mag_command_parsed',
        VARIABLE_INITIALIZED: 'mag_variable_initialized',
        VARIABLE_UPDATE_STARTED: 'mag_variable_update_started',
        VARIABLE_UPDATE_ENDED: 'mag_variable_update_ended',
        SINGLE_VARIABLE_UPDATED: 'mag_single_variable_updated',
      },
      async getMvuData(option) {
        const opt = (option && typeof option === 'object') ? option : { type: 'chat' };
        const sess = host.activeSession;
        if (!sess) return {};
        if (opt.type === 'message') {
          const msgs = Array.isArray(sess.messages) ? sess.messages : [];
          if (!msgs.length) return {};
          const rawId = opt.message_id;
          const n = Number(rawId);
          const idx = Number.isFinite(n)
            ? (n < 0 ? Math.max(0, msgs.length + n) : Math.max(0, Math.min(msgs.length - 1, Math.floor(n))))
            : msgs.length - 1;
          const m = msgs[idx];
          const v = (m && m.variables && typeof m.variables === 'object' && Object.keys(m.variables).length)
            ? m.variables
            : ((sess.chat_metadata && sess.chat_metadata.variables) || {});
          return cloneDeep(v);
        }
        return cloneDeep((sess.chat_metadata && sess.chat_metadata.variables) || {});
      },
      async replaceMvuData(data, option) {
        const opt = (option && typeof option === 'object') ? option : { type: 'chat' };
        const sess = host.activeSession;
        if (!sess) return false;
        const next = isPlainObject(data) ? cloneDeep(data) : {};
        if (!sess.chat_metadata || typeof sess.chat_metadata !== 'object') sess.chat_metadata = {};
        if (opt.type === 'message') {
          const msgs = Array.isArray(sess.messages) ? sess.messages : [];
          const n = Number(opt.message_id);
          const idx = Number.isFinite(n)
            ? (n < 0 ? Math.max(0, msgs.length + n) : Math.max(0, Math.min(msgs.length - 1, Math.floor(n))))
            : Math.max(0, msgs.length - 1);
          if (msgs[idx]) {
            writeMessageVariables(msgs[idx], next, sess, idx);
          }
        } else {
          sess.chat_metadata.variables = next;
        }
        if (typeof host.saveSessionFn === 'function') {
          const saved = await host.saveSessionFn(sess);
          if (saved) host.activeSession = saved;
        }
        if (typeof host.onMvuReplaced === 'function') {
          try { host.onMvuReplaced(host.activeSession || sess, opt); } catch (_) { /* 忽略同步异常 */ }
        }
        return true;
      },
      async parseMessage(text, prevData) {
        return applyUpdateVariableBlock(prevData || {}, text).variables;
      },
      async reloadInitVar(draft) {
        const target = isPlainObject(draft) ? draft : { stat_data: {} };
        if (!isPlainObject(target.stat_data)) target.stat_data = {};
        const bookInit = extractCharacterBookInitVars(host.activeCard);
        if (Object.keys(bookInit).length) {
          mergeDeep(target.stat_data, bookInit);
        }
        return target;
      },
    };

    return {
      EVENT_TYPES,
      Mvu,
      getContext: () => ctx,
      configureHost(partial) {
        Object.assign(host, partial || {});
      },
      setLoadedExtensionSettings(obj) {
        extensionSettings = (obj && typeof obj === 'object') ? obj : {};
        settingsLoaded = true;
      },
      syncFromSession,
      mergeIntoSession,
      getExtensionPrompts,
      runGenerateInterceptors,
      saveSettingsNow,
      emit: (ev, ...args) => eventSource.emit(ev, ...args),
    };
  }

  const defaultInstance = createCompatInstance();
  defaultInstance.createCompatInstance = createCompatInstance;
  defaultInstance.variables = variableUtils;
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.variables = variableUtils;
    if (typeof root.Mvu === 'undefined') {
      root.Mvu = defaultInstance.Mvu;
    }
  }
  return defaultInstance;
});
