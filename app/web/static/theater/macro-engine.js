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
  function lookup(obj, path) {
    if (own(obj, path)) return obj[path];
    for (const part of path.split(/[./]+/).filter(Boolean)) {
      if (!own(obj, part) || typeof obj !== 'object') return undefined;
      obj = obj[part];
    }
    return obj;
  }

  // 先建立未求值的参数树。分隔符只在当前层生效，未知宏保留原始文本。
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
    function warn(message) {
      if (diagnostics.length < 100 && !diagnostics.includes(message)) diagnostics.push(message);
    }
    const local = new Map(Object.entries(vars.macroVars || {}));
    const global = new Map(Object.entries(vars.globalMacroVars || {}));
    const extensions = new Map(Object.entries(vars.extensions || {}).map(([k, fn]) => [k.toLowerCase(), fn]));
    const card = vars.cardData || {};
    const fields = new Map(Object.entries({
      char: vars.charName || card.name || '角色', user: vars.userName || '你', persona: vars.personaDescription,
      lastmessageid: vars.lastMessageId ?? 0, lastusermessage: vars.lastUserMessage,
      lastcharmessage: vars.lastCharMessage, lastmessage: vars.lastMessage, lastswipeid: vars.lastSwipeId ?? 0,
      model: vars.model, maxprompt: vars.maxPrompt, mesexamplesraw: card.mes_example, original: vars.original,
      newline: '\n', space: ' ', noop: '',
    }));
    const templates = new Map(Object.entries({ description: card.description, personality: card.personality,
      scenario: card.scenario, charprompt: card.system_prompt, charinstruction: card.post_history_instructions,
      mesexamples: card.mes_example }));
    for (const key of ['description', 'personality', 'scenario']) templates.set('char' + key, templates.get(key));
    const now = new Date(vars.now ?? Date.now());
    const pad = n => String(n).padStart(2, '0');
    fields.set('isodate', `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`);
    fields.set('isotime', `${pad(now.getHours())}:${pad(now.getMinutes())}`);
    fields.set('date', now.toLocaleDateString());
    fields.set('time', now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    fields.set('weekday', now.toLocaleDateString([], { weekday: 'long' }));
    const rng = typeof vars.random === 'function' ? vars.random : Math.random;
    const draw = size => Math.max(0, Math.min(size - 1, Math.floor(rng() * size)));
    const picks = new Map();
    function expand(input) {
      const text = String(input ?? '');
      const writes = new Map([[local, new Map()], [global, new Map()], [picks, new Map()]]);
      const read = (store, k) => writes.get(store).has(k) ? writes.get(store).get(k) : store.get(k);
      const getLocal = k => read(local, k) ?? lookup(vars.messageVariables, k);
      let calls = 0, size = 0;
      function render(nodes, depth = 0) {
        if (depth > MAX_DEPTH) throw Error('宏递归超限');
        let result = '', trim = false;
        for (const node of nodes || []) {
          if (node.name === 'trim') { result = result.trimEnd(); trim = true; continue; }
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
        const { name, args, raw } = node;
        const arg = i => render(args[i], depth + 1).trim();
        if (name === '//') return '';
        if (name === 'if') {
          let test = arg(0), negate = test.startsWith('!');
          if (negate) test = test.slice(1).trim();
          if (test.startsWith('.')) test = format(getLocal(test.slice(1)));
          else if (test.startsWith('$')) test = format(read(global, test.slice(1)));
          else if (typeof args[0]?.[0] === 'string' && args[0].length === 1 && (fields.has(test.toLowerCase()) || templates.has(test.toLowerCase()))) {
            test = format(evaluate({ name: test.toLowerCase(), args: [] }, depth + 1));
          }
          const yes = !/^(?:|0|false|no|off|null|undefined)$/i.test(test);
          return render(yes !== negate ? node.yes || args[1] : node.no || args[2], depth + 1);
        }
        if (fields.has(name)) return fields.get(name);
        if (templates.has(name)) return render(parse(String(templates.get(name) ?? '')), depth + 1);
        if (name === 'get_message_variable' || name === 'format_message_variable') {
          return format(lookup(vars.messageVariables, arg(0)), name === 'format_message_variable');
        }
        const operation = /^(set|get|add|inc|dec)(global)?var$/.exec(name);
        if (operation) {
          const key = arg(0);
          if (!key) return '';
          const store = operation[2] ? global : local;
          const prev = store === global ? read(global, key) : getLocal(key);
          if (operation[1] === 'get') return prev;
          let next;
          if (operation[1] === 'set' || operation[1] === 'add') {
            next = args.slice(1).map((_, i) => arg(i + 1)).join('::');
            if (operation[1] === 'add') next = Number.isFinite(Number(prev ?? 0)) && Number.isFinite(Number(next))
              ? Number(prev ?? 0) + Number(next) : format(prev) + next;
          } else next = (Number(prev) || 0) + (operation[1] === 'inc' ? 1 : -1);
          writes.get(store).set(key, next);
          return operation[1] === 'inc' || operation[1] === 'dec' ? next : '';
        }
        if (name === 'outlet') {
          const key = arg(0);
          const value = own(vars.outlets, key) ? vars.outlets[key] : '';
          return Array.isArray(value) ? value.join('\n') : value;
        }
        if (name === 'random' || name === 'pick') {
          if (!args.length) return '';
          const choices = args.length === 1 ? arg(0).split(',').map(s => s.trim()) : null;
          const index = (name === 'pick' ? read(picks, raw) : undefined) ?? draw((choices || args).length);
          if (name === 'pick') writes.get(picks).set(raw, index);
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
        for (const [store, entries] of writes) for (const [k, v] of entries) store.set(k, v);
        return result;
      } catch (error) {
        warn(`宏展开失败 ${String(error.message || error).slice(0, 100)}`);
        return text;
      }
    }
    return { expand, diagnostics };
  }
  return { createRuntime };
});
