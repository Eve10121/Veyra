// 有界 STscript 命令执行器（PC 与手机离线端共用，纯 JS 零依赖）。
//
// 安全边界：
// - 只执行白名单命令：/echo、/setinput、/send、/trigger、/pass、/getvar、/setvar、/addvar、
//   /incvar、/decvar、/getglobalvar、/setglobalvar、/addglobalvar、/incglobalvar、
//   /decglobalvar、/flushvar、/if、/run、/buttons、/input、/popup、/sys、/del、/len、
//   /trimtokens、/gen、/genraw、/continue、/impersonate。
// - 严格限制执行步数、嵌套深度、输入体积、单次 /send 与生成次数（MAX_GENERATIONS = 1）、
//   /del 硬上限（MAX_DEL_COUNT = 10）；未实现命令返回明确诊断，绝不静默吞掉。
// - 绝不调用 eval / new Function，也不开放主页面 DOM、文件系统或伙伴记忆权限。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) (root.VeyraTheater = root.VeyraTheater || {}).stscript = api;
})(typeof globalThis === 'undefined' ? this : globalThis, function () {
  'use strict';

  const MAX_STEPS = 64;
  const MAX_DEPTH = 8;
  const MAX_INPUT_CHARS = 32768;
  const MAX_SENDS = 1;
  const MAX_GENERATIONS = 1;
  const MAX_DEL_COUNT = 10;

  const SUPPORTED_COMMANDS = Object.freeze([
    'echo', 'setinput', 'send', 'trigger', 'pass',
    'getvar', 'setvar', 'addvar', 'incvar', 'decvar',
    'getglobalvar', 'setglobalvar', 'addglobalvar', 'incglobalvar', 'decglobalvar', 'flushvar',
    'if', 'run',
    'buttons', 'input', 'popup',
    'sys', 'del', 'len', 'trimtokens',
    'gen', 'genraw', 'continue', 'impersonate',
    'sprite', 'expression',
    'note', 'note-depth', 'depth', 'note-frequency', 'note-freq', 'freq', 'note-role',
    'bg', 'background',
  ]);

  function splitPipeline(source) {
    const text = String(source || '');
    const segments = [];
    let buf = '';
    let quote = '';
    let braceDepth = 0;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      const next = text[i + 1] || '';
      if (ch === '\\' && (next === '|' || next === '"' || next === "'" || next === '\\')) {
        buf += next;
        i += 1;
        continue;
      }
      if (!quote && ch === '{' && next === ':') {
        braceDepth += 1;
        buf += '{:';
        i += 1;
        continue;
      }
      if (!quote && braceDepth > 0 && ch === ':' && next === '}') {
        braceDepth -= 1;
        buf += ':}';
        i += 1;
        continue;
      }
      if (braceDepth === 0 && (ch === '"' || ch === "'")) {
        if (!quote) quote = ch;
        else if (quote === ch) quote = '';
        buf += ch;
        continue;
      }
      if (!quote && braceDepth === 0 && ch === '|') {
        if (buf.trim()) segments.push(buf.trim());
        buf = '';
        continue;
      }
      buf += ch;
    }
    if (buf.trim()) segments.push(buf.trim());
    return segments;
  }

  function unquote(val) {
    const s = String(val || '').trim();
    if (s.length >= 2 && ((s[0] === '"' && s[s.length - 1] === '"') || (s[0] === "'" && s[s.length - 1] === "'"))) {
      return s.slice(1, -1);
    }
    return s;
  }

  function unwrapClosure(val) {
    const s = String(val || '').trim();
    if (s.startsWith('{:') && s.endsWith(':}')) return s.slice(2, -2).trim();
    return null;
  }

  function parseSegment(rawSegment) {
    const trimmed = String(rawSegment || '').trim();
    if (!trimmed.startsWith('/')) {
      return { command: '', named: {}, positional: trimmed, closures: [], rawArgs: trimmed };
    }
    const m = trimmed.match(/^\/([a-zA-Z0-9_-]+)(?:\s+([\s\S]*))?$/);
    if (!m) {
      return { command: '', named: {}, positional: trimmed, closures: [], rawArgs: trimmed };
    }
    const command = m[1].toLowerCase();
    const rest = m[2] !== undefined ? m[2] : '';

    // 词法切分：识别 key=value（含 key="带空格" 与 key={:闭包:}）、独立 {:闭包:} 以及剩余位置文本
    const named = Object.create(null);
    const closures = [];
    const positionalParts = [];
    let i = 0;
    const len = rest.length;

    const skipSpaces = () => { while (i < len && /\s/.test(rest[i])) i += 1; };
    const readClosure = () => {
      if (rest.slice(i, i + 2) !== '{:') return null;
      let depth = 1;
      const start = i + 2;
      i += 2;
      while (i < len && depth > 0) {
        if (rest[i] === '{' && rest[i + 1] === ':') { depth += 1; i += 2; continue; }
        if (rest[i] === ':' && rest[i + 1] === '}') { depth -= 1; if (depth === 0) { const body = rest.slice(start, i); i += 2; return body.trim(); } i += 2; continue; }
        i += 1;
      }
      throw new Error('STscript 闭包 {: ... :} 未闭合');
    };
    const readQuoted = () => {
      const q = rest[i];
      i += 1;
      let out = '';
      while (i < len && rest[i] !== q) {
        if (rest[i] === '\\' && i + 1 < len) { out += rest[i + 1]; i += 2; continue; }
        out += rest[i];
        i += 1;
      }
      if (i < len && rest[i] === q) i += 1;
      return out;
    };

    // 针对 /echo /setinput /send /pass /sys /note 保留完整原始参数文本（仅识别前置具名参数后截断不破坏正文）
    const textCommands = new Set(['echo', 'setinput', 'send', 'pass', 'sys', 'note']);
    if (textCommands.has(command)) {
      return { command, named, positional: rest, closures, rawArgs: rest };
    }

    while (i < len) {
      skipSpaces();
      if (i >= len) break;
      if (rest.slice(i, i + 2) === '{:') {
        closures.push(readClosure());
        continue;
      }
      const eqMatch = rest.slice(i).match(/^([a-zA-Z_][a-zA-Z0-9_-]*)=/);
      if (eqMatch) {
        const key = eqMatch[1].toLowerCase();
        i += eqMatch[0].length;
        if (rest.slice(i, i + 2) === '{:') {
          named[key] = `{:${readClosure()}:}`;
        } else if (rest[i] === '"' || rest[i] === "'") {
          named[key] = readQuoted();
        } else {
          const start = i;
          while (i < len && !/\s/.test(rest[i])) i += 1;
          named[key] = rest.slice(start, i);
        }
        continue;
      }
      // 其余部分按位置参数收集（对 /setvar key=x 其余整段作为值）
      if (command === 'setvar' || command === 'setglobalvar' || command === 'addvar' || command === 'addglobalvar') {
        positionalParts.push(rest.slice(i).trim());
        break;
      }
      if (rest[i] === '"' || rest[i] === "'") {
        positionalParts.push(readQuoted());
      } else {
        const start = i;
        while (i < len && !/\s/.test(rest[i])) i += 1;
        positionalParts.push(rest.slice(start, i));
      }
    }

    return {
      command,
      named,
      positional: positionalParts.join(' ').trim(),
      closures,
      rawArgs: rest,
    };
  }

  function evalCondition(left, rule, right) {
    const op = String(rule || 'eq').trim().toLowerCase();
    const lStr = String(left ?? '');
    const rStr = String(right ?? '');
    const lNum = Number(lStr);
    const rNum = Number(rStr);
    const bothNum = lStr.trim() !== '' && rStr.trim() !== '' && Number.isFinite(lNum) && Number.isFinite(rNum);

    if (op === 'eq' || op === '==') return bothNum ? lNum === rNum : lStr === rStr;
    if (op === 'neq' || op === '!=') return bothNum ? lNum !== rNum : lStr !== rStr;
    if (op === 'gt' || op === '>') return bothNum ? lNum > rNum : lStr > rStr;
    if (op === 'gte' || op === '>=') return bothNum ? lNum >= rNum : lStr >= rStr;
    if (op === 'lt' || op === '<') return bothNum ? lNum < rNum : lStr < rStr;
    if (op === 'lte' || op === '<=') return bothNum ? lNum <= rNum : lStr <= rStr;
    if (op === 'in') return lStr.includes(rStr);
    if (op === 'nin') return !lStr.includes(rStr);
    if (op === 'not') return !lStr || /^(0|false|no|off|null|undefined)$/i.test(lStr.trim());
    throw new Error(`暂不支持的 /if 比较规则：${rule}`);
  }

  function formatPipeValue(val) {
    if (val === undefined || val === null) return '';
    if (typeof val === 'object') {
      try { return JSON.stringify(val); } catch (_) { return String(val); }
    }
    return String(val);
  }

  function parseLabelsList(raw) {
    const text = String(raw || '').trim();
    if (!text) return [];
    if (text.startsWith('[')) {
      try {
        const arr = JSON.parse(text);
        if (Array.isArray(arr)) return arr.map((x) => String(x == null ? '' : x).trim()).filter(Boolean).slice(0, 12);
      } catch (_) { /* 退回按逗号拆分 */ }
    }
    return text.split(/\s*[,，\n|]+\s*/).map((s) => unquote(s).trim()).filter(Boolean).slice(0, 12);
  }

  function defaultEstimateTokens(text) {
    const s = String(text || '');
    if (!s) return 0;
    const ascii = (s.match(/[\x00-\x7f]/g) || []).length;
    return Math.ceil(ascii / 3) + (s.length - ascii);
  }

  function trimTextToTokens(text, limit, direction, countFn) {
    const src = String(text || '');
    const maxTok = Math.max(0, Math.trunc(Number(limit) || 0));
    if (!src || maxTok <= 0) return '';
    const measure = typeof countFn === 'function' ? countFn : defaultEstimateTokens;
    if (measure(src) <= maxTok) return src;
    const fromStart = String(direction || 'end').toLowerCase() === 'start';
    let lo = 0;
    let hi = src.length;
    let best = '';
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const slice = fromStart ? src.slice(src.length - mid) : src.slice(0, mid);
      if (measure(slice) <= maxTok) {
        best = slice;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return best;
  }

  async function execute(source, options) {
    const opts = options && typeof options === 'object' ? options : {};
    const maxSteps = Math.max(1, Math.min(MAX_STEPS, Number(opts.maxSteps) || MAX_STEPS));
    const maxDepth = Math.max(1, Math.min(MAX_DEPTH, Number(opts.maxDepth) || MAX_DEPTH));
    const maxSends = Math.max(0, Math.min(MAX_SENDS, opts.maxSends !== undefined ? Number(opts.maxSends) : MAX_SENDS));
    const maxGenerations = Math.max(0, Math.min(MAX_GENERATIONS, opts.maxGenerations !== undefined ? Number(opts.maxGenerations) : MAX_GENERATIONS));
    const raw = String(source || '').trim();
    if (!raw) return { ok: true, pipe: '', steps: 0, sends: 0, generations: 0, unsupported: [], error: '' };
    if (raw.length > MAX_INPUT_CHARS) {
      return { ok: false, pipe: '', steps: 0, sends: 0, generations: 0, unsupported: [], error: 'STscript 命令长度超过上限' };
    }

    const state = {
      pipe: opts.initialPipe !== undefined ? String(opts.initialPipe) : '',
      steps: 0,
      sends: 0,
      generations: 0,
      unsupported: [],
    };

    const interpolate = (text) => {
      const base = String(text === undefined || text === null ? '' : text)
        .replace(/\{\{\s*pipe\s*\}\}/gi, () => state.pipe);
      return typeof opts.substituteParams === 'function' ? String(opts.substituteParams(base) ?? '') : base;
    };

    const readVar = async (key, scope) => {
      if (typeof opts.getVar === 'function') return await opts.getVar(key, scope);
      return '';
    };
    const writeVar = async (key, val, scope) => {
      if (typeof opts.setVar === 'function') await opts.setVar(key, val, scope);
    };

    async function runBlock(blockText, depth) {
      if (depth > maxDepth) {
        throw new Error(`STscript 嵌套深度超过上限（${maxDepth}）`);
      }
      const segments = splitPipeline(blockText);
      for (const seg of segments) {
        state.steps += 1;
        if (state.steps > maxSteps) {
          throw new Error(`STscript 执行步数超过上限（${maxSteps}）`);
        }
        const parsed = parseSegment(seg);
        if (!parsed.command) {
          state.pipe = interpolate(parsed.positional);
          continue;
        }
        const cmd = parsed.command;

        if (cmd === 'pass') {
          state.pipe = parsed.positional ? interpolate(parsed.positional) : state.pipe;
          continue;
        }
        if (cmd === 'echo') {
          const text = parsed.positional ? interpolate(parsed.positional).trim() : state.pipe;
          state.pipe = text;
          if (typeof opts.onEcho === 'function') await opts.onEcho(text);
          continue;
        }
        if (cmd === 'setinput') {
          const text = parsed.positional !== '' ? interpolate(parsed.positional) : state.pipe;
          state.pipe = text;
          if (typeof opts.onSetInput === 'function') await opts.onSetInput(text);
          continue;
        }
        if (cmd === 'send') {
          if (state.sends >= maxSends) {
            throw new Error(`STscript 单次调用超出 /send 上限（${maxSends}）`);
          }
          const text = parsed.positional ? interpolate(parsed.positional).trim() : state.pipe.trim();
          state.pipe = text;
          if (!text) continue;
          state.sends += 1;
          if (typeof opts.onSend === 'function') {
            const sendRes = await opts.onSend(text);
            if (sendRes && sendRes.ok === false) {
              throw new Error(sendRes.error || '/send 执行失败');
            }
          }
          continue;
        }
        if (cmd === 'trigger') {
          if (state.sends >= maxSends) {
            throw new Error(`STscript 单次调用超出 /trigger 上限（${maxSends}）`);
          }
          const target = parsed.positional ? interpolate(unquote(parsed.positional)).trim() : '';
          state.sends += 1;
          if (typeof opts.onTrigger === 'function') {
            const trigRes = await opts.onTrigger(target, parsed.named);
            if (trigRes && trigRes.ok === false) {
              throw new Error(trigRes.error || '/trigger 执行失败');
            }
          }
          continue;
        }
        if (cmd === 'getvar' || cmd === 'getglobalvar') {
          const scope = cmd === 'getglobalvar' ? 'global' : 'chat';
          const key = interpolate(unquote(parsed.named.key || parsed.positional)).trim();
          const val = key ? await readVar(key, scope) : '';
          state.pipe = formatPipeValue(val);
          continue;
        }
        if (cmd === 'setvar' || cmd === 'setglobalvar') {
          const scope = cmd === 'setglobalvar' ? 'global' : 'chat';
          let key = unquote(parsed.named.key || '');
          let valRaw = parsed.positional;
          if (!key && valRaw) {
            const firstSpace = valRaw.search(/\s/);
            if (firstSpace > 0) {
              key = valRaw.slice(0, firstSpace);
              valRaw = valRaw.slice(firstSpace).trim();
            } else {
              key = valRaw;
              valRaw = '';
            }
          }
          key = interpolate(key).trim();
          const val = valRaw !== '' ? interpolate(unquote(valRaw)) : state.pipe;
          if (key) await writeVar(key, val, scope);
          state.pipe = formatPipeValue(val);
          continue;
        }
        if (cmd === 'addvar' || cmd === 'addglobalvar') {
          const scope = cmd === 'addglobalvar' ? 'global' : 'chat';
          let key = unquote(parsed.named.key || '');
          let deltaRaw = parsed.positional;
          if (!key && deltaRaw) {
            const firstSpace = deltaRaw.search(/\s/);
            if (firstSpace > 0) {
              key = deltaRaw.slice(0, firstSpace);
              deltaRaw = deltaRaw.slice(firstSpace).trim();
            } else {
              key = deltaRaw;
              deltaRaw = '';
            }
          }
          key = interpolate(key).trim();
          const deltaStr = deltaRaw !== '' ? interpolate(unquote(deltaRaw)) : state.pipe;
          const prev = key ? await readVar(key, scope) : '';
          const prevNum = Number(prev === '' || prev === undefined || prev === null ? 0 : prev);
          const deltaNum = Number(deltaStr);
          const next = (Number.isFinite(prevNum) && deltaStr.trim() !== '' && Number.isFinite(deltaNum))
            ? prevNum + deltaNum
            : formatPipeValue(prev) + deltaStr;
          if (key) await writeVar(key, next, scope);
          state.pipe = formatPipeValue(next);
          continue;
        }
        if (cmd === 'incvar' || cmd === 'decvar' || cmd === 'incglobalvar' || cmd === 'decglobalvar') {
          const scope = cmd.includes('global') ? 'global' : 'chat';
          const step = cmd.startsWith('inc') ? 1 : -1;
          const key = interpolate(unquote(parsed.named.key || parsed.positional)).trim();
          const prev = key ? await readVar(key, scope) : 0;
          const next = (Number(prev) || 0) + step;
          if (key) await writeVar(key, next, scope);
          state.pipe = String(next);
          continue;
        }
        if (cmd === 'flushvar') {
          const scopeRaw = interpolate(unquote(parsed.named.scope || '')).trim().toLowerCase();
          const scope = scopeRaw === 'global' ? 'global' : 'chat';
          const key = interpolate(unquote(parsed.named.key || parsed.positional || '')).trim();
          if (typeof opts.flushVar === 'function') {
            await opts.flushVar(key, scope);
          } else if (key) {
            await writeVar(key, '', scope);
          }
          state.pipe = '';
          continue;
        }
        if (cmd === 'buttons') {
          const labelsRaw = parsed.named.labels !== undefined ? interpolate(parsed.named.labels) : '';
          const prompt = parsed.positional ? interpolate(unquote(parsed.positional)) : state.pipe;
          const labels = parseLabelsList(labelsRaw || (!parsed.named.labels ? prompt : ''));
          const displayPrompt = labelsRaw ? prompt : (parsed.named.title ? interpolate(parsed.named.title) : '请选择');
          if (!labels.length) {
            state.pipe = '';
            continue;
          }
          if (typeof opts.onButtons === 'function') {
            const chosen = await opts.onButtons(labels, displayPrompt);
            state.pipe = chosen == null ? '' : String(chosen);
          } else {
            state.pipe = '';
          }
          continue;
        }
        if (cmd === 'input') {
          const defaultVal = parsed.named.default !== undefined ? interpolate(parsed.named.default) : '';
          const prompt = parsed.positional ? interpolate(unquote(parsed.positional)) : (state.pipe || '请输入内容');
          if (typeof opts.onInput === 'function') {
            const entered = await opts.onInput(prompt, defaultVal);
            state.pipe = entered == null ? '' : String(entered);
          } else {
            state.pipe = '';
          }
          continue;
        }
        if (cmd === 'popup') {
          const title = parsed.named.title !== undefined ? interpolate(parsed.named.title) : '提示';
          const text = parsed.positional ? interpolate(unquote(parsed.positional)) : state.pipe;
          state.pipe = text;
          if (typeof opts.onPopup === 'function') {
            await opts.onPopup(text, title);
          }
          continue;
        }
        if (cmd === 'sys') {
          const text = parsed.positional ? interpolate(parsed.positional).trim() : state.pipe.trim();
          state.pipe = text;
          if (text && typeof opts.onSys === 'function') {
            await opts.onSys(text);
          }
          continue;
        }
        if (cmd === 'del') {
          const countRaw = parsed.positional ? interpolate(unquote(parsed.positional)).trim() : (state.pipe.trim() || '1');
          const n = Number(countRaw);
          if (!Number.isFinite(n) || Math.trunc(n) !== n || n < 1) {
            throw new Error(`/del 需要 1 到 ${MAX_DEL_COUNT} 之间的整数`);
          }
          if (n > MAX_DEL_COUNT) {
            throw new Error(`/del 单次最多删除 ${MAX_DEL_COUNT} 条消息（请求删除 ${n} 条已被拒绝）`);
          }
          if (typeof opts.onDel === 'function') {
            const deleted = await opts.onDel(n);
            state.pipe = deleted === undefined ? String(n) : String(deleted);
          } else {
            state.pipe = '0';
          }
          continue;
        }
        if (cmd === 'len') {
          const target = parsed.positional !== '' ? interpolate(parsed.positional) : state.pipe;
          state.pipe = String(String(target || '').length);
          continue;
        }
        if (cmd === 'trimtokens') {
          const limit = Number(interpolate(parsed.named.limit || '100'));
          const direction = interpolate(parsed.named.direction || 'end');
          const target = parsed.positional !== '' ? interpolate(parsed.positional) : state.pipe;
          state.pipe = trimTextToTokens(target, limit, direction, opts.countTokens);
          continue;
        }
        if (cmd === 'sprite' || cmd === 'expression') {
          const targetName = interpolate(unquote(parsed.named.name || parsed.positional || state.pipe)).trim();
          if (typeof opts.onSprite === 'function') {
            const out = await opts.onSprite(targetName, parsed.named);
            if (out !== undefined && out !== null) {
              state.pipe = formatPipeValue(out);
            } else {
              state.pipe = targetName;
            }
          } else {
            state.pipe = targetName;
          }
          continue;
        }
        if (cmd === 'note' || cmd === 'note-depth' || cmd === 'depth' || cmd === 'note-frequency' || cmd === 'note-freq' || cmd === 'freq' || cmd === 'note-role') {
          const field = cmd === 'note'
            ? 'text'
            : ((cmd === 'note-depth' || cmd === 'depth')
              ? 'depth'
              : ((cmd === 'note-role') ? 'role' : 'interval'));
          const rawArg = parsed.positional !== '' ? interpolate(parsed.positional).trim() : '';
          if (typeof opts.onNote === 'function') {
            const out = await opts.onNote(field, rawArg);
            state.pipe = formatPipeValue(out !== undefined && out !== null ? out : rawArg);
          } else {
            state.pipe = rawArg;
          }
          continue;
        }
        if (cmd === 'bg' || cmd === 'background') {
          const target = interpolate(unquote(parsed.positional || state.pipe)).trim();
          if (typeof opts.onBg === 'function') {
            const out = await opts.onBg(target);
            state.pipe = formatPipeValue(out !== undefined && out !== null ? out : target);
          } else {
            state.pipe = target;
          }
          continue;
        }
        if (cmd === 'gen' || cmd === 'genraw' || cmd === 'continue' || cmd === 'impersonate') {
          if (state.generations >= maxGenerations) {
            throw new Error(`STscript 单次调用超出生成命令上限（${maxGenerations}）`);
          }
          const busy = typeof opts.isGenerating === 'function' ? Boolean(opts.isGenerating()) : Boolean(opts.isGenerating);
          if (busy) {
            throw new Error(`当前正在生成中，已拒绝并发执行 /${cmd}`);
          }
          state.generations += 1;
          const promptText = parsed.positional ? interpolate(unquote(parsed.positional)) : state.pipe;
          if (typeof opts.onGenerate === 'function') {
            const genRes = await opts.onGenerate(cmd, promptText, parsed.named);
            if (genRes && genRes.ok === false) {
              throw new Error(genRes.error || `/${cmd} 执行失败`);
            }
            if (genRes && typeof genRes.text === 'string') {
              state.pipe = genRes.text;
            } else if (typeof genRes === 'string') {
              state.pipe = genRes;
            }
          } else {
            throw new Error(`当前环境不支持 /${cmd}`);
          }
          continue;
        }
        if (cmd === 'if') {
          const left = interpolate(parsed.named.left !== undefined ? parsed.named.left : state.pipe);
          const rule = interpolate(parsed.named.rule || 'eq');
          const right = interpolate(parsed.named.right !== undefined ? parsed.named.right : '');
          const matched = evalCondition(left, rule, right);
          const thenBody = parsed.closures[0] !== undefined
            ? parsed.closures[0]
            : (unwrapClosure(parsed.named.then) ?? '');
          const elseBody = parsed.named.else !== undefined
            ? (unwrapClosure(parsed.named.else) ?? parsed.named.else)
            : (parsed.closures[1] ?? '');
          if (matched && thenBody) {
            await runBlock(thenBody, depth + 1);
          } else if (!matched && elseBody) {
            await runBlock(elseBody, depth + 1);
          }
          continue;
        }
        if (cmd === 'run') {
          if (parsed.closures[0] !== undefined) {
            await runBlock(parsed.closures[0], depth + 1);
            continue;
          }
          const targetName = interpolate(unquote(parsed.named.name || parsed.positional)).trim();
          const closuresMap = opts.closures && typeof opts.closures === 'object' ? opts.closures : null;
          const fnOrCode = targetName && closuresMap && Object.prototype.hasOwnProperty.call(closuresMap, targetName)
            ? closuresMap[targetName]
            : null;
          if (typeof fnOrCode === 'string') {
            await runBlock(fnOrCode, depth + 1);
            continue;
          }
          if (typeof fnOrCode === 'function') {
            const out = await fnOrCode(state.pipe);
            if (out !== undefined) state.pipe = formatPipeValue(out);
            continue;
          }
          throw new Error(`找不到可执行的 /run 目标：${targetName || '未指定'}`);
        }

        state.unsupported.push(cmd);
        if (typeof opts.onUnsupported === 'function') await opts.onUnsupported(cmd, seg);
        throw new Error(`暂不支持的 STscript 命令：/${cmd}`);
      }
    }

    try {
      await runBlock(raw, 1);
      return {
        ok: true,
        pipe: state.pipe,
        steps: state.steps,
        sends: state.sends,
        generations: state.generations,
        unsupported: state.unsupported,
        error: '',
      };
    } catch (err) {
      return {
        ok: false,
        pipe: state.pipe,
        steps: state.steps,
        sends: state.sends,
        generations: state.generations,
        unsupported: state.unsupported,
        error: err && err.message ? String(err.message) : String(err),
      };
    }
  }

  return {
    MAX_STEPS,
    MAX_DEPTH,
    MAX_INPUT_CHARS,
    MAX_SENDS,
    MAX_GENERATIONS,
    MAX_DEL_COUNT,
    SUPPORTED_COMMANDS,
    splitPipeline,
    parseSegment,
    trimTextToTokens,
    execute,
  };
});
