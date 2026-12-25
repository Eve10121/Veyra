// 每次构造模型请求创建一个运行时。仅在同一运行时的 expand 调用之间共享写入。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) (root.VeyraTheater = root.VeyraTheater || {}).macros = api;
})(typeof globalThis === 'undefined' ? this : globalThis, function () {
  'use strict';
  const MAX_DEPTH = 32, MAX_CHARS = 1048576, MAX_CALLS = 8192;
  const own = (obj, key) => obj != null && Object.prototype.hasOwnProperty.call(obj, key);
  const format = (v, pretty = false) => v == null ? '' : typeof v === 'object'
    ? JSON.stringify(v, null, pretty ? 2 : 0) : String(v);
  function cloneValue(value) {
    if (value == null || typeof value !== 'object') return value;
    try { return JSON.parse(JSON.stringify(value)); } catch (_) { return value; }
  }
  function lookup(obj, path) {
    if (own(obj, path)) return obj[path];
    for (const part of String(path || '').split(/[./]+/).filter(Boolean)) {
      if (!own(obj, part) || typeof obj !== 'object') return undefined;
      obj = obj[part];
    }
    return obj;
  }

  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const pad = (n, width = 2) => String(n).padStart(width, '0');
  function formatMoment(date, pattern) {
    const d = date instanceof Date && !Number.isNaN(date.getTime()) ? date : new Date();
    let fmt = String(pattern || '');
    // Moment 常用本地化简写：按英文默认 locale 与酒馆默认行为对齐
    const localized = {
      LTS: 'h:mm:ss A', LT: 'h:mm A',
      LLLL: 'dddd, MMMM D, YYYY h:mm A', LLL: 'MMMM D, YYYY h:mm A',
      LL: 'MMMM D, YYYY', L: 'MM/DD/YYYY',
    };
    fmt = fmt.replace(/\[([^\]]*)\]|(LTS|LT|LLLL|LLL|LL)/g, (m, literal, token) => literal !== undefined ? literal : localized[token]);
    return fmt.replace(/\[([^\]]*)\]|(YYYY|YY|MMMM|MMM|MM|M|DD|D|dddd|ddd|dd|d|HH|H|hh|h|mm|m|ss|s|SSS|A|a|ZZ|Z|X|x)/g, (m, literal, token) => {
      if (literal !== undefined) return literal;
      const hour24 = d.getHours();
      const hour12 = hour24 % 12 || 12;
      const month = d.getMonth();
      const day = d.getDate();
      const wd = d.getDay();
      switch (token) {
        case 'YYYY': return String(d.getFullYear());
        case 'YY': return pad(d.getFullYear() % 100);
        case 'MMMM': return MONTHS[month];
        case 'MMM': return MONTHS[month].slice(0, 3);
        case 'MM': return pad(month + 1);
        case 'M': return String(month + 1);
        case 'DD': return pad(day);
        case 'D': return String(day);
        case 'dddd': return WEEKDAYS[wd];
        case 'ddd': return WEEKDAYS[wd].slice(0, 3);
        case 'dd': return WEEKDAYS[wd].slice(0, 2);
        case 'd': return String(wd);
        case 'HH': return pad(hour24);
        case 'H': return String(hour24);
        case 'hh': return pad(hour12);
        case 'h': return String(hour12);
        case 'mm': return pad(d.getMinutes());
        case 'm': return String(d.getMinutes());
        case 'ss': return pad(d.getSeconds());
        case 's': return String(d.getSeconds());
        case 'SSS': return pad(d.getMilliseconds(), 3);
        case 'A': return hour24 < 12 ? 'AM' : 'PM';
        case 'a': return hour24 < 12 ? 'am' : 'pm';
        case 'ZZ': return (d.getTimezoneOffset() <= 0 ? '+' : '-') + pad(Math.floor(Math.abs(d.getTimezoneOffset()) / 60)) + pad(Math.abs(d.getTimezoneOffset()) % 60);
        case 'Z': return (d.getTimezoneOffset() <= 0 ? '+' : '-') + pad(Math.floor(Math.abs(d.getTimezoneOffset()) / 60)) + ':' + pad(Math.abs(d.getTimezoneOffset()) % 60);
        case 'X': return String(Math.floor(d.getTime() / 1000));
        case 'x': return String(d.getTime());
        default: return m;
      }
    });
  }
  function parseTime(value) {
    if (value instanceof Date) return value;
    const text = String(value || '').trim();
    if (!text) return null;
    const num = Number(text);
    if (Number.isFinite(num) && /^\d+$/.test(text)) return new Date(num < 1e12 ? num * 1000 : num);
    const t = Date.parse(text);
    return Number.isFinite(t) ? new Date(t) : null;
  }
  function humanizeDuration(ms, withSuffix = false, referenceNow = Date.now()) {
    const abs = Math.abs(Number(ms) || 0);
    const sec = abs / 1000;
    let unit = 'a few seconds', value = 0;
    if (sec < 45) { unit = 'a few seconds'; value = 0; }
    else if (sec < 90) { unit = 'a minute'; value = 1; }
    else if (sec < 45 * 60) { unit = 'minutes'; value = Math.round(sec / 60); }
    else if (sec < 90 * 60) { unit = 'an hour'; value = 1; }
    else if (sec < 22 * 3600) { unit = 'hours'; value = Math.round(sec / 3600); }
    else if (sec < 36 * 3600) { unit = 'a day'; value = 1; }
    else if (sec < 26 * 86400) { unit = 'days'; value = Math.round(sec / 86400); }
    else if (sec < 45 * 86400) { unit = 'a month'; value = 1; }
    else if (sec < 320 * 86400) { unit = 'months'; value = Math.round(sec / (30 * 86400)); }
    else if (sec < 548 * 86400) { unit = 'a year'; value = 1; }
    else { unit = 'years'; value = Math.round(sec / (365 * 86400)); }
    const core = value <= 1 && /^(a |an )/.test(unit) ? unit : `${value} ${unit}`;
    if (!withSuffix) return core;
    return ms < 0 ? `${core} ago` : `in ${core}`;
  }
  function parse(text) {
    let pos = 0, count = 0;
    if (text.length > MAX_CHARS) throw Error('宏输入过长');
    function sequence(depth, argument) {
      if (depth > MAX_DEPTH) throw Error('宏嵌套过深');
      const nodes = [];
      let start = pos;
      while (pos < text.length) {
        const pair = text.slice(pos, pos + 2);
        if (argument && (pair === '}}' || pair === '::')) break;
        if (pair === '{{' && text.startsWith('{{//}}', pos)) {
          const close = text.indexOf('{{///}}', pos + 6);
          if (close !== -1) {
            nodes.push(text.slice(start, pos));
            pos = close + 7;
            start = pos;
            continue;
          }
        }
        if (text[pos] === '\\' && ['{{', '}}', '::'].includes(text.slice(pos + 1, pos + 3))) {
          nodes.push(text.slice(start, pos), text.slice(pos + 1, pos + 3));
          pos += 3;
          start = pos;
          continue;
        }
        if (pair !== '{{') { pos++; continue; }
        if (++count > MAX_CALLS) throw Error('宏数量超限');
        nodes.push(text.slice(start, pos));
        const begin = pos;
        pos += 2;
        const args = [sequence(depth + 1, true)];
        while (text.startsWith('::', pos)) {
          pos += 2;
          args.push(sequence(depth + 1, true));
        }
        if (!text.startsWith('}}', pos)) throw Error('宏未闭合');
        pos += 2;
        const head = args.shift();
        const first = String(head[0] || '').trimStart();
        const name = first.startsWith('//') ? '//' : first.split(/\s/, 1)[0].toLowerCase();
        if (name !== '//' && (head.length > 1 || first.trimEnd().length > name.length)) {
          args.unshift([first.slice(name.length).trimStart(), ...head.slice(1)]);
        }
        const node = { name, args, raw: text.slice(begin, pos) };
        if (name === 'if' && args.length === 1) {
          node.yes = sequence(depth + 1, false);
          if (node.yes.stop === 'else') node.no = sequence(depth + 1, false);
          if ((node.no || node.yes).stop !== '/if') throw Error('条件宏未闭合');
        } else if (!argument && (name === 'else' || name === '/if')) {
          if (!depth) throw Error('多余的条件结束标记');
          nodes.stop = name;
          return nodes;
        }
        nodes.push(node);
        start = pos;
      }
      nodes.push(text.slice(start, pos));
      return nodes;
    }
    return sequence(0, false);
  }

  function createRuntime(vars = {}) {
    const diagnostics = [];
    const bannedWords = Array.isArray(vars.bannedWords) ? vars.bannedWords : [];
    function warn(message) {
      if (diagnostics.length < 100 && !diagnostics.includes(message)) diagnostics.push(message);
    }
    const local = new Map(Object.entries(vars.macroVars || {}));
    const global = new Map(Object.entries(vars.globalMacroVars || {}));
    const extensions = new Map(Object.entries(vars.extensions || {}).map(([k, fn]) => [k.toLowerCase(), fn]));
    const card = vars.cardData || {};
    const chatMessages = Array.isArray(vars.chatMessages) ? vars.chatMessages : [];
    const lastChatMsg = chatMessages.length ? chatMessages[chatMessages.length - 1] : null;
    const lastSwipeId = vars.lastSwipeId !== undefined
      ? vars.lastSwipeId
      : (lastChatMsg ? ((Array.isArray(lastChatMsg.swipes) && lastChatMsg.swipes.length) ? lastChatMsg.swipes.length : 1) : '');
    const currentSwipeId = vars.currentSwipeId !== undefined
      ? vars.currentSwipeId
      : (lastChatMsg ? (Number(lastChatMsg.swipe_id) || 0) + 1 : '');
    const isMobile = vars.isMobile !== undefined
      ? Boolean(vars.isMobile)
      : (typeof navigator !== 'undefined' && /Android|iPhone|iPad|iPod|Mobile/i.test(String(navigator.userAgent || '')));
    const lastGenerationType = String(vars.lastGenerationType ?? '');
    const charDepthPrompt = String(
      (card.extensions && card.extensions.depth_prompt && card.extensions.depth_prompt.prompt)
      || (card.depth_prompt && typeof card.depth_prompt === 'object' ? card.depth_prompt.prompt : card.depth_prompt)
      || ''
    );
    const fields = new Map(Object.entries({
      char: vars.charName || card.name || '角色',
      user: vars.userName || '你',
      persona: vars.personaDescription,
      lastmessageid: vars.lastMessageId ?? 0,
      lastusermessage: vars.lastUserMessage,
      lastcharmessage: vars.lastCharMessage,
      lastmessage: vars.lastMessage,
      lastswipeid: lastSwipeId,
      currentswipeid: currentSwipeId,
      firstincludedmessageid: vars.firstIncludedMessageId !== undefined ? vars.firstIncludedMessageId : '',
      firstdisplayedmessageid: vars.firstDisplayedMessageId !== undefined ? vars.firstDisplayedMessageId : '',
      allchatrange: vars.allChatRange !== undefined ? vars.allChatRange : (chatMessages.length ? `0-${chatMessages.length - 1}` : ''),
      model: vars.model,
      maxprompt: vars.maxPrompt,
      maxcontext: vars.maxContext,
      maxresponse: vars.maxResponse,
      mesexamplesraw: card.mes_example,
      original: vars.original,
      chardepthprompt: charDepthPrompt,
      charcreatornotes: card.creator_notes ?? card.creatorcomment ?? '',
      charversion: card.character_version ?? card.char_version ?? '',
      group: vars.groupNames ?? vars.charName ?? card.name ?? '角色',
      charifnotgroup: vars.groupNames ?? vars.charName ?? card.name ?? '角色',
      groupnotmuted: vars.groupNotMuted ?? vars.charName ?? card.name ?? '角色',
      notchar: vars.notChar ?? vars.userName ?? '你',
      lastgenerationtype: lastGenerationType,
      ismobile: isMobile ? 'true' : 'false',
      input: vars.inputText,
      newline: '\n', space: ' ', noop: '',
    }));
    const templates = new Map(Object.entries({
      description: card.description,
      personality: card.personality,
      scenario: card.scenario,
      charprompt: card.system_prompt,
      charinstruction: card.post_history_instructions,
      mesexamples: card.mes_example,
    }));
    for (const key of ['description', 'personality', 'scenario']) templates.set('char' + key, templates.get(key));
    const now = vars.now instanceof Date ? vars.now : new Date(vars.now ?? Date.now());
    fields.set('isodate', formatMoment(now, 'YYYY-MM-DD'));
    fields.set('isotime', formatMoment(now, 'HH:mm'));
    fields.set('date', formatMoment(now, 'LL'));
    fields.set('time', formatMoment(now, 'LT'));
    fields.set('weekday', formatMoment(now, 'dddd'));
    const rng = typeof vars.random === 'function' ? vars.random : Math.random;
    const draw = size => Math.max(0, Math.min(size - 1, Math.floor(rng() * size)));
    const picks = new Map();
    const aliases = {
      varexists: 'hasvar', flushvar: 'deletevar', setvarindex: 'setvarkey',
      getvarindex: 'getvarkey', greeting: 'charfirstmessage', creatornotes: 'charcreatornotes',
      version: 'charversion', char_version: 'charversion', idleduration: 'idleduration',
      idle_duration: 'idleduration', timediff: 'timediff', charifnotgroup: 'charifnotgroup',
      instructinput: 'instructuserprefix', instructoutput: 'instructassistantprefix',
      instructseparator: 'instructassistantsuffix', instructfirstoutputprefix: 'instructfirstassistantprefix',
      instructlastoutputprefix: 'instructlastassistantprefix', instructfirstinput: 'instructfirstuserprefix',
      instructlastinput: 'instructlastuserprefix', instructsystem: 'instructsystemprompt',
    };
    const extensionUser = vars.instructConfig && typeof vars.instructConfig === 'object' ? vars.instructConfig : {};
    const simpleInstruct = {
      instructstorystringprefix: 'story_string_prefix', instructstorystringsuffix: 'story_string_suffix',
      instructuserprefix: 'input_sequence', instructusersuffix: 'input_suffix',
      instructassistantprefix: 'output_sequence', instructassistantsuffix: 'output_suffix',
      instructsystemprefix: 'system_sequence', instructsystemsuffix: 'system_suffix',
      instructfirstassistantprefix: 'first_output_sequence', instructlastassistantprefix: 'last_output_sequence',
      instructstop: 'stop_sequence', instructuserfiller: 'user_alignment_message',
      instructsysteminstructionprefix: 'last_system_sequence',
      instructfirstuserprefix: 'first_input_sequence', instructlastuserprefix: 'last_input_sequence',
      instructsystemprompt: 'system_prompt', defaultsystemprompt: 'system_prompt',
    };
    function extensionEnabled(name) {
      if (typeof vars.extensionEnabled === 'function') {
        try { return Boolean(vars.extensionEnabled(name)); } catch (_) { return false; }
      }
      if (vars.extensionStates && typeof vars.extensionStates === 'object') return Boolean(vars.extensionStates[name]);
      if (Array.isArray(vars.loadedExtensionNames)) return vars.loadedExtensionNames.includes(name);
      return false;
    }
    function readStore(store, key) {
      const writes = currentWrites ? currentWrites.get(store) : null;
      if (writes && writes.has(key)) return writes.get(key);
      return store.has(key) ? store.get(key) : undefined;
    }
    function hasLocal(key) {
      const writes = currentWrites ? currentWrites.get(local) : null;
      if (writes && writes.has(key)) return writes.get(key) !== undefined;
      if (local.has(key)) return local.get(key) !== undefined;
      return lookup(vars.messageVariables, key) !== undefined;
    }
    function getLocal(key) {
      const writes = currentWrites ? currentWrites.get(local) : null;
      if (writes && writes.has(key)) return writes.get(key);
      if (local.has(key)) return local.get(key);
      return lookup(vars.messageVariables, key);
    }
    let currentWrites = null;
    function expand(input) {
      const text = String(input ?? '');
      const writes = new Map([[local, new Map()], [global, new Map()], [picks, new Map()]]);
      currentWrites = writes;
      let calls = 0, size = 0;
      function render(nodes, depth = 0) {
        if (depth > MAX_DEPTH) throw Error('宏递归超限');
        let result = '', trim = false;
        for (const node of nodes || []) {
          if (node && node.name === 'trim' && (!node.args || !node.args.length)) {
            result = result.trimEnd(); trim = true; continue;
          }
          let value = typeof node === 'string' ? node : format(evaluate(node, depth));
          if (trim) value = value.trimStart();
          if (value) trim = false;
          size += value.length;
          if (size > MAX_CHARS) throw Error('宏展开过长');
          result += value;
        }
        return result;
      }
      function evaluate(node, depth) {
        if (++calls > MAX_CALLS) throw Error('宏调用次数超限');
        const { args, raw } = node;
        const rawName = node.name;
        const name = aliases[rawName] || rawName;
        const arg = i => args[i] !== undefined ? render(args[i], depth + 1).trim() : '';
        if (name === '//') return '';
        if (rawName === 'else' || rawName === '/if') return '';
        if (name === 'if') {
          let test = arg(0), negate = test.startsWith('!');
          if (negate) test = test.slice(1).trim();
          if (test.startsWith('.')) test = format(getLocal(test.slice(1)));
          else if (test.startsWith('$')) test = format(readStore(global, test.slice(1)));
          else if (typeof args[0]?.[0] === 'string' && args[0].length === 1 && (fields.has(test.toLowerCase()) || templates.has(test.toLowerCase()))) {
            test = format(evaluate({ name: test.toLowerCase(), args: [] }, depth + 1));
          }
          const yes = !/^(?:|0|false|off)$/i.test(test);
          return render(yes !== negate ? node.yes || args[1] : node.no || args[2], depth + 1);
        }
        if (name === 'space' || name === 'newline') {
          const count = Math.max(0, Math.min(10000, Math.trunc(Number(args.length ? arg(0) : 1)) || 0));
          return (name === 'space' ? ' ' : '\n').repeat(count);
        }
        if (name === 'trim') return args.length ? arg(0).trim() : '';
        if (name === 'reverse') return Array.from(arg(0)).reverse().join('');
        if (name === 'input') {
          if (vars.inputText !== undefined) return String(vars.inputText ?? '');
          if (typeof document !== 'undefined') {
            const el = document.querySelector && document.querySelector('#send_textarea');
            return el && typeof el.value === 'string' ? el.value : '';
          }
          return '';
        }
        if (name === 'banned') {
          const word = arg(0).replace(/^"|"$/g, '');
          if (word) bannedWords.push(word);
          return '';
        }
        if (name === 'charfirstmessage') {
          const i = args.length ? Math.max(0, Math.trunc(Number(arg(0))) || 0) : 0;
          if (i === 0) return card.first_mes ?? card.first_message ?? '';
          const alts = Array.isArray(card.alternate_greetings) ? card.alternate_greetings : [];
          return alts[i - 1] ?? '';
        }
        if (name === 'hasextension') return String(extensionEnabled(arg(0)));
        if (name === 'time') {
          if (!args.length) return formatMoment(now, 'LT');
          const match = /^UTC([+-]\d+)$/.exec(arg(0));
          if (!match) return formatMoment(now, 'LT');
          const offset = Number(match[1]);
          const shifted = new Date(now.getTime() + (offset * 60 + now.getTimezoneOffset()) * 60000);
          return formatMoment(shifted, 'LT');
        }
        if (name === 'datetimeformat') return formatMoment(now, arg(0));
        if (name === 'idleduration') {
          if (chatMessages.length) {
            let lastMsg = null, takeNext = false;
            for (let i = chatMessages.length - 1; i >= 0; i -= 1) {
              const m = chatMessages[i];
              if (!m || m.is_system || m.role === 'system') continue;
              const isUser = m.is_user !== undefined ? Boolean(m.is_user) : m.role === 'user';
              if (isUser && takeNext) { lastMsg = m; break; }
              takeNext = true;
            }
            if (lastMsg && (lastMsg.send_date || lastMsg.created_at)) {
              const date = parseTime(lastMsg.send_date || lastMsg.created_at);
              if (date) return humanizeDuration(now.getTime() - date.getTime(), false);
            }
          }
          return 'just now';
        }
        if (name === 'timediff') {
          const left = parseTime(arg(0)), right = parseTime(arg(1));
          if (!left || !right) return '';
          return humanizeDuration(left.getTime() - right.getTime(), true);
        }
        if (Object.prototype.hasOwnProperty.call(simpleInstruct, name) || name === 'systemprompt') {
          const enabled = vars.instructEnabled !== false;
          if (!enabled) return '';
          if (name === 'systemprompt') {
            if (vars.preferCharacterPrompt !== false && card.system_prompt) return card.system_prompt;
            return extensionUser.sysprompt && extensionUser.sysprompt.content
              ? extensionUser.sysprompt.content : (vars.systemPrompt || '');
          }
          const key = simpleInstruct[name];
          const value = name === 'instructsystemprompt' || name === 'defaultsystemprompt'
            ? (extensionUser.sysprompt && extensionUser.sysprompt.content) || extensionUser[key] || ''
            : extensionUser[key];
          return value == null ? '' : String(value);
        }
        if (fields.has(name)) return fields.get(name);
        if (templates.has(name)) return render(parse(String(templates.get(name) ?? '')), depth + 1);
        if (name === 'get_message_variable' || name === 'format_message_variable') {
          return format(lookup(vars.messageVariables, arg(0)), name === 'format_message_variable');
        }
        const simpleVar = /^(set|get|add|inc|dec|has|delete)(global)?var$/.exec(name);
        if (simpleVar) {
          const key = arg(0);
          if (!key) return '';
          const store = simpleVar[2] ? global : local;
          const readVal = () => store === global ? readStore(global, key) : getLocal(key);
          const prev = readVal();
          if (simpleVar[1] === 'get') return prev;
          if (simpleVar[1] === 'has') return simpleVar[2] ? (readStore(global, key) !== undefined) : hasLocal(key) ? 'true' : 'false';
          if (simpleVar[1] === 'delete') { writes.get(store).set(key, undefined); return ''; }
          let next;
          if (simpleVar[1] === 'set' || simpleVar[1] === 'add') {
            next = args.slice(1).map((_, i) => arg(i + 1)).join('::');
            if (simpleVar[1] === 'add') next = Number.isFinite(Number(prev ?? 0)) && Number.isFinite(Number(next))
              ? Number(prev ?? 0) + Number(next) : format(prev) + next;
          } else next = (Number(prev) || 0) + (simpleVar[1] === 'inc' ? 1 : -1);
          writes.get(store).set(key, next);
          return simpleVar[1] === 'inc' || simpleVar[1] === 'dec' ? next : '';
        }
        const keyVar = /^(set|get)(global)?(?:varkey|varindex)$/.exec(name);
        if (keyVar) {
          const keyName = arg(0), itemKey = arg(1);
          if (!keyName || !itemKey) return '';
          const store = keyVar[2] ? global : local;
          const prev = store === global ? readStore(global, keyName) : getLocal(keyName);
          if (keyVar[1] === 'get') {
            if (!prev || typeof prev !== 'object' || !own(prev, itemKey)) return '';
            return prev[itemKey];
          }
          if (itemKey === '__proto__' || itemKey === 'prototype' || itemKey === 'constructor') return '';
          let base = cloneValue(prev);
          if (!base || typeof base !== 'object') base = /^\d+$/.test(itemKey) ? [] : {};
          const val = args[2] !== undefined ? arg(2) : '';
          if (Array.isArray(base)) base[Math.max(0, Math.trunc(Number(itemKey)) || 0)] = val;
          else base[itemKey] = val;
          writes.get(store).set(keyName, base);
          return '';
        }
        if (name === 'outlet') {
          const key = arg(0);
          const value = own(vars.outlets, key) ? vars.outlets[key] : '';
          return Array.isArray(value) ? value.join('\n') : value;
        }
        if (name === 'random' || name === 'pick') {
          if (!args.length) return '';
          const choices = args.length === 1 ? arg(0).split(',').map(s => s.trim()) : null;
          const count = (choices || args).length;
          let index = name === 'pick' ? readStore(picks, raw) : undefined;
          if (index === undefined) {
            if (name === 'pick' && vars.chatId) {
              const seed = `${vars.chatId}|${raw}`;
              let h = 2166136261;
              for (let i = 0; i < seed.length; i += 1) h = Math.imul(h ^ seed.charCodeAt(i), 16777619);
              index = (h >>> 0) % count;
            } else index = draw(count);
            if (name === 'pick') writes.get(picks).set(raw, index);
          }
          return choices ? choices[index] : arg(index);
        }
        if (name === 'roll') {
          const dice = /^(?:(\d*)d)?(\d+)([+-]\d+)?$/i.exec(arg(0).replace(/\s/g, ''));
          if (!dice || !(+dice[2]) || +dice[2] > 1000000 || +dice[1] > 100 || dice[1] === '0') {
            warn('骰子参数无效'); return raw;
          }
          let total = Number(dice[3] || 0);
          for (let i = 0; i < Number(dice[1] || 1); i++) total += 1 + draw(Number(dice[2]));
          return total;
        }
        const fn = extensions.get(name);
        if (typeof fn === 'function') return fn(...args.map((_, i) => arg(i)));
        warn(`未知宏 ${name.slice(0, 80)}`);
        return raw;
      }
      try {
        if (!vars.suppressEjsWarning && /<%[\s\S]*?%>/.test(text)) warn('检测到未支持的 EJS 模板语法（<% ... %>），已按原文保留，不会在主页面执行');
        if (/\{\{#(?:each|with|unless)\b/i.test(text)) warn('检测到未支持的 Handlebars 块模板，已按原文保留，不会在主页面执行');
        const result = render(parse(text.replace(/<BOT>/gi, '{{char}}').replace(/<CHAR>/gi, '{{char}}').replace(/<USER>/gi, '{{user}}')));
        for (const [store, entries] of writes) for (const [k, v] of entries) {
          if (v === undefined) store.delete(k); else store.set(k, v);
        }
        return result;
      } catch (error) {
        warn(`宏展开失败 ${String(error.message || error).slice(0, 100)}`);
        return text;
      } finally {
        currentWrites = null;
      }
    }
    return { expand, diagnostics, bannedWords };
  }
  return { createRuntime };
});
