'use strict';

// Frontend 12-panel DOM interaction regression harness (zero npm dependencies).
// Runs in Node vm with a lightweight MiniDOM + mock fetch covering:
// start, models, habits, appearance, voice, usage, games, tasks, extensions,
// settings, persona, memory, sessions.

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const STATIC_DIR = path.join(__dirname, '..', 'web', 'static');
const PANELS_DIR = path.join(STATIC_DIR, 'panels');

const VOID_TAGS = new Set([
  'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
  'link', 'meta', 'param', 'source', 'track', 'wbr',
]);

function decodeEntities(str) {
  return String(str)
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

function toCamel(kebab) {
  return kebab.replace(/-([a-z0-9])/g, (_, ch) => ch.toUpperCase());
}

function toKebab(camel) {
  return camel.replace(/[A-Z]/g, (ch) => '-' + ch.toLowerCase());
}

class MiniEvent {
  constructor(type, init = {}) {
    this.type = String(type);
    this.bubbles = init.bubbles !== false;
    this.cancelable = Boolean(init.cancelable);
    this.defaultPrevented = false;
    this.stopPropagationFlag = false;
    this.target = init.target || null;
    this.currentTarget = null;
    this.key = init.key || '';
    this.ctrlKey = Boolean(init.ctrlKey);
    this.metaKey = Boolean(init.metaKey);
    this.shiftKey = Boolean(init.shiftKey);
    this.altKey = Boolean(init.altKey);
    this.clientX = init.clientX || 0;
    this.clientY = init.clientY || 0;
    this.button = init.button || 0;
  }
  preventDefault() {
    this.defaultPrevented = true;
  }
  stopPropagation() {
    this.stopPropagationFlag = true;
  }
}

class MiniTextNode {
  constructor(text) {
    this.nodeType = 3;
    this.textContent = String(text);
    this.parentElement = null;
    this.parentNode = null;
  }
  remove() {
    if (this.parentElement) this.parentElement.removeChild(this);
  }
}

function parseSimpleSelector(part) {
  const res = { tag: null, id: null, classes: [], attrs: [] };
  let rest = part.trim();
  if (!rest) return res;
  const tagMatch = rest.match(/^[a-zA-Z*][a-zA-Z0-9_-]*/);
  if (tagMatch) {
    if (tagMatch[0] !== '*') res.tag = tagMatch[0].toLowerCase();
    rest = rest.slice(tagMatch[0].length);
  }
  while (rest.length > 0) {
    if (rest[0] === '#') {
      const m = rest.match(/^#([a-zA-Z0-9_-]+)/);
      if (!m) break;
      res.id = m[1];
      rest = rest.slice(m[0].length);
    } else if (rest[0] === '.') {
      const m = rest.match(/^\.([a-zA-Z0-9_-]+)/);
      if (!m) break;
      res.classes.push(m[1]);
      rest = rest.slice(m[0].length);
    } else if (rest[0] === '[') {
      const m = rest.match(/^\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/);
      if (!m) break;
      const val = m[2] !== undefined ? m[2] : m[3] !== undefined ? m[3] : m[4];
      res.attrs.push({ name: m[1].toLowerCase(), value: val });
      rest = rest.slice(m[0].length);
    } else {
      break;
    }
  }
  return res;
}

function matchSimple(el, spec) {
  if (!el || el.nodeType !== 1) return false;
  if (spec.tag && el.tagName.toLowerCase() !== spec.tag) return false;
  if (spec.id && el.id !== spec.id) return false;
  if (spec.classes.length) {
    const cls = el._classSet();
    for (const c of spec.classes) {
      if (!cls.has(c)) return false;
    }
  }
  for (const attr of spec.attrs) {
    if (!el.hasAttribute(attr.name)) return false;
    if (attr.value !== undefined && String(el.getAttribute(attr.name)) !== String(attr.value)) {
      return false;
    }
  }
  return true;
}

function tokenizeComplex(sel) {
  // Split into chain of { combinator, spec } from left to right.
  const tokens = [];
  let i = 0;
  let pendingComb = ' ';
  const s = sel.trim();
  while (i < s.length) {
    if (s[i] === ' ' || s[i] === '\t' || s[i] === '\n') {
      i += 1;
      continue;
    }
    if (s[i] === '>') {
      pendingComb = '>';
      i += 1;
      continue;
    }
    let chunk = '';
    let quote = null;
    while (i < s.length) {
      const ch = s[i];
      if (quote) {
        chunk += ch;
        if (ch === quote) quote = null;
        i += 1;
      } else if (ch === '"' || ch === "'") {
        quote = ch;
        chunk += ch;
        i += 1;
      } else if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '>') {
        break;
      } else {
        chunk += ch;
        i += 1;
      }
    }
    if (chunk) {
      tokens.push({ combinator: tokens.length === 0 ? null : pendingComb, spec: parseSimpleSelector(chunk) });
      pendingComb = ' ';
    }
  }
  return tokens;
}

function matchesSingleSelector(el, chain) {
  if (!chain.length) return false;
  let idx = chain.length - 1;
  if (!matchSimple(el, chain[idx].spec)) return false;
  let cur = el;
  while (idx > 0) {
    const comb = chain[idx].combinator;
    const prevSpec = chain[idx - 1].spec;
    if (comb === '>') {
      cur = cur.parentElement;
      if (!cur || !matchSimple(cur, prevSpec)) return false;
      idx -= 1;
    } else {
      let anc = cur.parentElement;
      let found = null;
      while (anc) {
        if (matchSimple(anc, prevSpec)) {
          found = anc;
          break;
        }
        anc = anc.parentElement;
      }
      if (!found) return false;
      cur = found;
      idx -= 1;
    }
  }
  return true;
}

function splitSelectorList(selector) {
  const parts = [];
  let cur = '';
  let quote = null;
  for (let i = 0; i < selector.length; i += 1) {
    const ch = selector[i];
    if (quote) {
      cur += ch;
      if (ch === quote) quote = null;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
      cur += ch;
    } else if (ch === ',') {
      if (cur.trim()) parts.push(tokenizeComplex(cur));
      cur = '';
    } else {
      cur += ch;
    }
  }
  if (cur.trim()) parts.push(tokenizeComplex(cur));
  return parts;
}

function parseAttributes(raw) {
  const attrs = Object.create(null);
  const re = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m;
  while ((m = re.exec(raw)) !== null) {
    const key = m[1].toLowerCase();
    const val = m[2] !== undefined ? m[2] : m[3] !== undefined ? m[3] : m[4] !== undefined ? m[4] : '';
    attrs[key] = decodeEntities(val);
  }
  return attrs;
}

function parseHtmlFragment(html, ownerDoc) {
  const root = [];
  const stack = [{ children: root }];
  const s = String(html || '');
  let pos = 0;
  while (pos < s.length) {
    const lt = s.indexOf('<', pos);
    if (lt === -1) {
      const tail = decodeEntities(s.slice(pos));
      if (tail) stack[stack.length - 1].children.push(new MiniTextNode(tail));
      break;
    }
    if (lt > pos) {
      const txt = decodeEntities(s.slice(pos, lt));
      if (txt) stack[stack.length - 1].children.push(new MiniTextNode(txt));
    }
    if (s.startsWith('<!--', lt)) {
      const endComment = s.indexOf('-->', lt + 4);
      pos = endComment === -1 ? s.length : endComment + 3;
      continue;
    }
    const gt = s.indexOf('>', lt + 1);
    if (gt === -1) break;
    const rawTag = s.slice(lt + 1, gt).trim();
    pos = gt + 1;
    if (!rawTag) continue;
    if (rawTag[0] === '/') {
      const closeName = rawTag.slice(1).trim().toLowerCase();
      for (let k = stack.length - 1; k >= 1; k -= 1) {
        if (stack[k].tag === closeName) {
          stack.length = k;
          break;
        }
      }
      continue;
    }
    const selfClosing = rawTag.endsWith('/');
    const cleanTag = selfClosing ? rawTag.slice(0, -1).trim() : rawTag;
    const spaceIdx = cleanTag.search(/\s/);
    const tagName = (spaceIdx === -1 ? cleanTag : cleanTag.slice(0, spaceIdx)).toLowerCase();
    const attrStr = spaceIdx === -1 ? '' : cleanTag.slice(spaceIdx + 1);
    const el = ownerDoc.createElement(tagName);
    const attrs = parseAttributes(attrStr);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, v);
    }
    const top = stack[stack.length - 1];
    top.children.push(el);
    if (top.el) el.parentElement = el.parentNode = top.el;
    if (!selfClosing && !VOID_TAGS.has(tagName)) {
      stack.push({ tag: tagName, el, children: el._children });
    }
  }
  for (const node of root) {
    syncInitialElementValues(node);
  }
  return root;
}

function syncInitialElementValues(node) {
  if (!node || node.nodeType !== 1) return;
  if (node.tagName === 'TEXTAREA' && node._value === undefined) {
    node._value = node.textContent;
  }
  if (node.tagName === 'SELECT') {
    const opts = node.options;
    const chosen = opts.find((o) => o.hasAttribute('selected'));
    if (chosen) node._value = chosen.value;
    else if (opts.length) node._value = opts[0].value;
  }
  for (const child of node._children) {
    syncInitialElementValues(child);
  }
}

class MiniStyle {
  constructor() {
    this._props = Object.create(null);
  }
  setProperty(name, val) {
    this._props[String(name)] = String(val);
  }
  getPropertyValue(name) {
    return this._props[String(name)] || '';
  }
  removeProperty(name) {
    delete this._props[String(name)];
  }
}

class MiniElement {
  constructor(tagName, ownerDocument) {
    this.nodeType = 1;
    this.tagName = String(tagName || 'div').toUpperCase();
    this.ownerDocument = ownerDocument;
    this._attrs = Object.create(null);
    this._children = [];
    this._listeners = Object.create(null);
    this.parentElement = null;
    this.parentNode = null;
    this.style = new Proxy(new MiniStyle(), {
      get(target, prop) {
        if (prop in target) {
          const v = target[prop];
          return typeof v === 'function' ? v.bind(target) : v;
        }
        return target._props[String(prop)] || '';
      },
      set(target, prop, val) {
        target._props[String(prop)] = String(val ?? '');
        return true;
      },
    });
    this.dataset = new Proxy(
      {},
      {
        get: (_, prop) => this._attrs['data-' + toKebab(String(prop))],
        set: (_, prop, val) => {
          if (val === undefined) delete this._attrs['data-' + toKebab(String(prop))];
          else this._attrs['data-' + toKebab(String(prop))] = String(val);
          return true;
        },
        deleteProperty: (_, prop) => {
          delete this._attrs['data-' + toKebab(String(prop))];
          return true;
        },
      }
    );
    const self = this;
    this.classList = {
      add(...cls) {
        const set = self._classSet();
        cls.filter(Boolean).forEach((c) => set.add(c));
        self._setClassSet(set);
      },
      remove(...cls) {
        const set = self._classSet();
        cls.forEach((c) => set.delete(c));
        self._setClassSet(set);
      },
      toggle(c, force) {
        const set = self._classSet();
        if (force === true) set.add(c);
        else if (force === false) set.delete(c);
        else if (set.has(c)) set.delete(c);
        else set.add(c);
        self._setClassSet(set);
        return set.has(c);
      },
      contains(c) {
        return self._classSet().has(c);
      },
    };
    this._checked = false;
    this._disabled = false;
    this._selected = false;
    this._value = undefined;
    this.files = [];
    this.scrollTop = 0;
    this.scrollHeight = 100;
    this.clientWidth = 320;
    this.clientHeight = 200;
    this.offsetWidth = 320;
  }

  _classSet() {
    const raw = this._attrs.class || '';
    return new Set(raw.split(/\s+/).filter(Boolean));
  }
  _setClassSet(set) {
    const joined = Array.from(set).join(' ');
    if (joined) this._attrs.class = joined;
    else delete this._attrs.class;
  }

  get id() { return this._attrs.id || ''; }
  set id(v) { this.setAttribute('id', v); }

  get className() { return this._attrs.class || ''; }
  set className(v) { this.setAttribute('class', v); }

  get hidden() { return 'hidden' in this._attrs; }
  set hidden(v) {
    if (v) this._attrs.hidden = '';
    else delete this._attrs.hidden;
  }

  get disabled() { return this._disabled || 'disabled' in this._attrs; }
  set disabled(v) {
    this._disabled = Boolean(v);
    if (this._disabled) this._attrs.disabled = '';
    else delete this._attrs.disabled;
  }

  get checked() { return this._checked; }
  set checked(v) {
    this._checked = Boolean(v);
    if (this._checked) this._attrs.checked = '';
    else delete this._attrs.checked;
  }

  get open() { return 'open' in this._attrs; }
  set open(v) {
    if (v) this._attrs.open = '';
    else delete this._attrs.open;
  }

  get selected() { return this._selected || 'selected' in this._attrs; }
  set selected(v) {
    this._selected = Boolean(v);
    if (this._selected) this._attrs.selected = '';
    else delete this._attrs.selected;
  }

  get options() {
    return this.querySelectorAll('option');
  }

  get selectedIndex() {
    const opts = this.options;
    const idx = opts.findIndex((o) => o.selected || o.value === this.value);
    return idx >= 0 ? idx : opts.length ? 0 : -1;
  }

  get value() {
    if (this.tagName === 'SELECT') {
      if (this._value !== undefined) return String(this._value);
      const opts = this.options;
      const sel = opts.find((o) => o.selected);
      if (sel) return sel.value;
      return opts.length ? opts[0].value : '';
    }
    if (this.tagName === 'OPTION') {
      if ('value' in this._attrs) return String(this._attrs.value);
      return this.textContent;
    }
    if (this._value !== undefined) return String(this._value);
    return this._attrs.value !== undefined ? String(this._attrs.value) : '';
  }
  set value(v) {
    const str = v === undefined || v === null ? '' : String(v);
    this._value = str;
    if (this.tagName === 'SELECT') {
      for (const opt of this.options) {
        opt.selected = opt.value === str;
      }
    }
  }

  get href() { return this._attrs.href || ''; }
  set href(v) { this.setAttribute('href', v); }
  get src() { return this._attrs.src || ''; }
  set src(v) { this.setAttribute('src', v); }
  get type() { return this._attrs.type || ''; }
  set type(v) { this.setAttribute('type', v); }
  get name() { return this._attrs.name || ''; }
  set name(v) { this.setAttribute('name', v); }
  get placeholder() { return this._attrs.placeholder || ''; }
  set placeholder(v) { this.setAttribute('placeholder', v); }
  get title() { return this._attrs.title || ''; }
  set title(v) { this.setAttribute('title', v); }

  get children() {
    return this._children.filter((c) => c.nodeType === 1);
  }
  get childElementCount() {
    return this.children.length;
  }
  get childNodes() {
    return this._children.slice();
  }
  get firstElementChild() {
    return this.children[0] || null;
  }
  get lastElementChild() {
    const ch = this.children;
    return ch[ch.length - 1] || null;
  }
  get nextElementSibling() {
    if (!this.parentElement) return null;
    const ch = this.parentElement.children;
    const idx = ch.indexOf(this);
    return idx >= 0 && idx + 1 < ch.length ? ch[idx + 1] : null;
  }
  get previousElementSibling() {
    if (!this.parentElement) return null;
    const ch = this.parentElement.children;
    const idx = ch.indexOf(this);
    return idx > 0 ? ch[idx - 1] : null;
  }

  getAttribute(name) {
    const key = String(name).toLowerCase();
    return Object.prototype.hasOwnProperty.call(this._attrs, key) ? this._attrs[key] : null;
  }
  hasAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this._attrs, String(name).toLowerCase());
  }
  setAttribute(name, value) {
    const key = String(name).toLowerCase();
    const val = value === undefined ? '' : String(value);
    this._attrs[key] = val;
    if (key === 'checked') this._checked = true;
    if (key === 'disabled') this._disabled = true;
    if (key === 'selected') this._selected = true;
    if (key === 'value' && this._value === undefined) this._value = val;
  }
  removeAttribute(name) {
    const key = String(name).toLowerCase();
    delete this._attrs[key];
    if (key === 'checked') this._checked = false;
    if (key === 'disabled') this._disabled = false;
    if (key === 'selected') this._selected = false;
  }

  appendChild(node) {
    if (!node) return node;
    if (node.parentElement) node.parentElement.removeChild(node);
    node.parentElement = this;
    node.parentNode = this;
    this._children.push(node);
    return node;
  }
  insertBefore(node, ref) {
    if (!ref) return this.appendChild(node);
    if (node.parentElement) node.parentElement.removeChild(node);
    const index = this._children.indexOf(ref);
    if (index < 0) throw new Error('Not a child');
    node.parentNode = node.parentElement = this;
    this._children.splice(index, 0, node);
    return node;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'string') this.appendChild(new MiniTextNode(n));
      else if (n) this.appendChild(n);
    }
  }
  removeChild(node) {
    const idx = this._children.indexOf(node);
    if (idx >= 0) {
      this._children.splice(idx, 1);
      node.parentElement = null;
      node.parentNode = null;
    }
    return node;
  }
  replaceChildren(...nodes) {
    for (const old of this._children.slice()) {
      old.parentElement = null;
      old.parentNode = null;
    }
    this._children = [];
    this.append(...nodes);
  }
  remove() {
    if (this.parentElement) this.parentElement.removeChild(this);
  }

  get textContent() {
    return this._children.map((c) => c.textContent).join('');
  }
  set textContent(v) {
    this._children = [];
    if (v !== null && v !== undefined && String(v) !== '') {
      this.appendChild(new MiniTextNode(String(v)));
    }
    if (this.tagName === 'TEXTAREA') {
      this._value = v === null || v === undefined ? '' : String(v);
    }
  }

  get innerHTML() {
    return this._children
      .map((c) => {
        if (c.nodeType === 3) return c.textContent;
        const attrs = Object.entries(c._attrs)
          .map(([k, val]) => (val === '' ? k : `${k}="${val}"`))
          .join(' ');
        const openTag = `<${c.tagName.toLowerCase()}${attrs ? ' ' + attrs : ''}>`;
        if (VOID_TAGS.has(c.tagName.toLowerCase())) return openTag;
        return `${openTag}${c.innerHTML}</${c.tagName.toLowerCase()}>`;
      })
      .join('');
  }
  set innerHTML(html) {
    for (const old of this._children.slice()) {
      old.parentElement = null;
      old.parentNode = null;
    }
    this._children = [];
    const parsed = parseHtmlFragment(html, this.ownerDocument);
    for (const node of parsed) {
      this.appendChild(node);
    }
  }

  querySelectorAll(selector) {
    const chains = splitSelectorList(selector);
    const out = [];
    const visit = (el) => {
      for (const ch of el.children) {
        for (const chain of chains) {
          if (matchesSingleSelector(ch, chain)) {
            out.push(ch);
            break;
          }
        }
        visit(ch);
      }
    };
    visit(this);
    return out;
  }

  querySelector(selector) {
    const all = this.querySelectorAll(selector);
    return all[0] || null;
  }

  matches(selector) {
    const chains = splitSelectorList(selector);
    return chains.some((chain) => matchesSingleSelector(this, chain));
  }

  closest(selector) {
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (cur.matches(selector)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }

  contains(other) {
    let cur = other;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  addEventListener(type, fn) {
    if (typeof fn !== 'function') return;
    const key = String(type);
    if (!this._listeners[key]) this._listeners[key] = [];
    if (!this._listeners[key].includes(fn)) this._listeners[key].push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this._listeners[String(type)];
    if (!arr) return;
    const idx = arr.indexOf(fn);
    if (idx >= 0) arr.splice(idx, 1);
  }
  dispatchEvent(event) {
    const ev = event instanceof MiniEvent ? event : new MiniEvent(String(event || 'click'));
    ev.target = this;
    let cur = this;
    while (cur) {
      ev.currentTarget = cur;
      const list = cur._listeners && cur._listeners[ev.type] ? cur._listeners[ev.type].slice() : [];
      for (const fn of list) {
        fn.call(cur, ev);
        if (ev.stopPropagationFlag) return !ev.defaultPrevented;
      }
      const propHandler = cur['on' + ev.type];
      if (typeof propHandler === 'function') {
        propHandler.call(cur, ev);
        if (ev.stopPropagationFlag) return !ev.defaultPrevented;
      }
      if (!ev.bubbles) break;
      if (cur === this.ownerDocument.defaultView) {
        break;
      } else if (cur === this.ownerDocument) {
        cur = this.ownerDocument.defaultView || null;
      } else {
        cur = cur.parentElement || this.ownerDocument;
      }
    }
    return !ev.defaultPrevented;
  }

  click() {
    this.dispatchEvent(new MiniEvent('click', { bubbles: true, cancelable: true }));
  }
  focus() {
    this.ownerDocument.activeElement = this;
    this.dispatchEvent(new MiniEvent('focus', { bubbles: false }));
  }
  blur() {
    if (this.ownerDocument.activeElement === this) this.ownerDocument.activeElement = null;
    this.dispatchEvent(new MiniEvent('blur', { bubbles: false }));
  }
  select() {}
  setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  }
  scrollIntoView() {}
  setPointerCapture() {}
  getBoundingClientRect() {
    return { left: 0, top: 0, width: 200, height: 120, right: 200, bottom: 120 };
  }
}

function createMiniEnv(fetchHandler) {
  const docListeners = Object.create(null);
  const winListeners = Object.create(null);
  const storage = Object.create(null);
  const timers = new Set();

  const doc = {
    documentElement: null,
    body: null,
    activeElement: null,
    createElement(tag) {
      return new MiniElement(tag, doc);
    },
    createTextNode(text) {
      return new MiniTextNode(text);
    },
    getElementById(id) {
      const find = (node) => {
        if (node.id === id) return node;
        for (const ch of node.children) {
          const hit = find(ch);
          if (hit) return hit;
        }
        return null;
      };
      return find(doc.documentElement);
    },
    querySelector(sel) {
      return doc.documentElement.querySelector(sel);
    },
    querySelectorAll(sel) {
      return doc.documentElement.querySelectorAll(sel);
    },
    addEventListener(type, fn) {
      if (!docListeners[type]) docListeners[type] = [];
      docListeners[type].push(fn);
    },
    removeEventListener(type, fn) {
      const arr = docListeners[type];
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    },
    execCommand() { return true; },
    _listeners: docListeners,
  };

  const root = new MiniElement('html', doc);
  const body = new MiniElement('body', doc);
  const panelEl = new MiniElement('section', doc);
  panelEl.id = 'panel';
  const botNameEl = new MiniElement('span', doc);
  botNameEl.id = 'botName';
  const micBtn = new MiniElement('button', doc);
  micBtn.id = 'micBtn';
  body.appendChild(botNameEl);
  body.appendChild(micBtn);
  body.appendChild(panelEl);
  root.appendChild(body);
  doc.documentElement = root;
  doc.body = body;

  const win = {
    document: doc,
    VeyraPanels: {},
    localStorage: {
      getItem: (k) => (Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null),
      setItem: (k, v) => { storage[k] = String(v); },
    },
    location: { reload: () => {} },
    navigator: {
      clipboard: { writeText: async () => {} },
    },
    matchMedia: () => ({ matches: false }),
    requestAnimationFrame: (fn) => fn(),
    getComputedStyle: (el) => ({
      getPropertyValue: (k) => (el && el.style && el.style.getPropertyValue(k)) || '#3b6ef6',
    }),
    confirm: () => true,
    setTimeout: (fn, ms) => {
      const id = setTimeout(fn, ms);
      timers.add(id);
      return id;
    },
    clearTimeout: (id) => {
      timers.delete(id);
      clearTimeout(id);
    },
    setInterval: (fn, ms) => {
      const id = setInterval(fn, ms);
      timers.add(id);
      return id;
    },
    clearInterval: (id) => {
      timers.delete(id);
      clearInterval(id);
    },
    addEventListener(type, fn) {
      if (!winListeners[type]) winListeners[type] = [];
      winListeners[type].push(fn);
    },
    removeEventListener(type, fn) {
      const arr = winListeners[type];
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    },
    _listeners: winListeners,
    innerWidth: 1280,
    innerHeight: 800,
    fetch: fetchHandler,
  };
  win.window = win;
  doc.defaultView = win;

  const sandbox = {
    window: win,
    document: doc,
    navigator: win.navigator,
    localStorage: win.localStorage,
    location: win.location,
    fetch: fetchHandler,
    Event: MiniEvent,
    CustomEvent: MiniEvent,
    MouseEvent: MiniEvent,
    KeyboardEvent: MiniEvent,
    Element: MiniElement,
    getComputedStyle: win.getComputedStyle,
    URL,
    URLSearchParams,
    setTimeout: win.setTimeout,
    clearTimeout: win.clearTimeout,
    setInterval: win.setInterval,
    clearInterval: win.clearInterval,
    console,
  };

  const UiUtils = require(path.join(STATIC_DIR, 'ui-utils.js'));
  win.UiUtils = UiUtils;
  sandbox.UiUtils = UiUtils;

  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features/action-feedback.js'), 'utf8'), sandbox);
  const panelFiles = fs.readdirSync(PANELS_DIR).filter((f) => f.endsWith('.js')).sort();
  for (const file of panelFiles) {
    vm.runInContext(
      fs.readFileSync(path.join(PANELS_DIR, file), 'utf8'),
      sandbox,
      { filename: `panels/${file}` }
    );
  }

  return {
    sandbox,
    win,
    doc,
    panelEl,
    botNameEl,
    cleanupTimers() {
      for (const id of timers) {
        clearTimeout(id);
        clearInterval(id);
      }
      timers.clear();
    },
  };
}

function makeMockBackend() {
  const calls = [];
  const state = {
    plans: { enabled: true, revision: 1 },
    gameVersion: 4, gameResolution: null,
    ui: {
      theme_mode: 'light',
      theme_light: 'studio',
      theme_dark: 'studio',
      theme_accent: '#3b6ef6',
      bubble_style: 'solid',
      bubble_color: '#eef2ff',
      bubble_angle: 135,
      chat_bg_style: 'solid',
      chat_bg_color: '#f4f5f8',
      chat_bg_angle: 135,
      chat_texture: 'none',
      chat_texture_opacity: 40,
      language: 'zh',
      bot_name: 'Veyra',
      font_size: 14,
      pet_enabled: false,
      pet_model: 'veyra_default',
      pet_width: 240,
      pet_bubble_font: 14,
      pet_bubble_width: 220,
      pet_interact: true,
      cua_enabled: true,
      cua_mode: 'ask',
      voice_enabled: false,
      voice_mode: 'ptt',
      voice_auto_send: false,
      voice_talk_hotkey: 'F2',
      voice_type_hotkey: 'F3',
      pet_models: [
        { id: 'veyra_default', name: '默认形象', kind: 'vrm', active: true, preview_url: '/api/pet/preview?id=veyra_default' },
        { id: 'veyra_alt', name: '学院风', kind: 'live2d', active: false, preview_url: '/api/pet/preview?id=veyra_alt' },
      ],
      pet_model_dir: 'assets/live2d',
    },
    config: {
      provider: 'deepseek',
      base_url: 'https://api.deepseek.com/v1',
      model: 'deepseek-flash',
      models: ['deepseek-flash', 'deepseek-v4-pro'],
      vision_model: '',
      desktop_vision_model: 'test-vision',
      vision_models: ['deepseek-vision'],
      has_key: true,
      api_key: 'sk-d…1234',
      thinking: 'disabled',
      proxy_mode: 'system',
      proxy_url: '',
      temperature: 0.7,
      max_tokens: 4096,
      owner_title: '主人',
      owner_name: '测试',
      memory_summary_every: 20,
      summary_max_chars: 1200,
      max_history_turns: 40,
      summary_base_url: '',
      summary_model: '',
      providers: [
        { id: 'deepseek', name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', models: ['deepseek-flash', 'deepseek-v4-pro'] },
        { id: 'openai', name: 'OpenAI', base_url: 'https://api.openai.com/v1', models: ['gpt-4o-mini', 'gpt-4.1'] },
      ],
    },
    sessions: [
      { key: 'web:main', title: '主会话', mode: 'chat', active: true, persona: '' },
      { key: 'web:work', title: '办公间', mode: 'work', active: false, persona: '高效助理' },
    ],
    proactive: { enabled: false, by_session: { 'web:main': true, 'web:work': false } },
    extensions: [
      { name: 'websearch', version: '1.0.0', description: '网页搜索', enabled: true, tools: ['web_search'], events: [], config: [] },
    ],
    games: {
      running: true,
      holder: 'maa',
      pid: 4321,
      started: '16:00',
      items: [
        { name: 'maa', title: '明日方舟', description: '自动日常', running: true, pid: 4321, config: [] },
      ],
    },
    notes: [
      { name: 'daily.md', chars: 12, updated: '2026-12-02' },
    ],
    profileItems: [
      { slot: 'preference', text: '喜欢简洁', pinned: true },
    ],
  };

  async function mockFetch(url, opts = {}) {
    const method = (opts && opts.method) || 'GET';
    let body = null;
    if (opts && opts.body) {
      try { body = JSON.parse(opts.body); } catch (_) { body = opts.body; }
    }
    calls.push({ url: String(url), method, body });

    const reply = (payload, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      json: async () => payload,
      text: async () => JSON.stringify(payload),
    });

    const u = String(url);
    if (u === '/api/config' && method === 'GET') return reply(state.config);
    if (u === '/api/config' && method === 'POST') {
      Object.assign(state.config, body || {});
      return reply({ ok: true, config: state.config });
    }
    if (u === '/api/onboarding') return reply({ configured: true, provider: state.config.provider });
    if (u === '/api/onboarding/test') return reply({ ok: true, latency_ms: 15 });
    if (u === '/api/models') return reply({ ok: true, models: ['deepseek-flash', 'deepseek-reasoner'] });
    if (u === '/api/schedules') return reply({
      ok: true,
      tasks: [
        { id: 'g', name: '游戏日常', enabled: true, action: { type: 'agent_prompt' },
          last_status: 'replied', last_result_status: 'unverified', last_summary: '已开始日常队列' },
        { id: 'b', name: '早报', enabled: true, action: { type: 'briefing' },
          last_status: 'ok', last_result_status: 'generated' },
      ],
      runs: [
        { task_id: 'g', status: 'replied', result_status: 'unverified', summary: '队列忙，启动失败' },
        { task_id: 'b', status: 'ok', result_status: 'generated', manual: true },
        { task_id: 'old', status: 'ok', summary: '旧记录' },
        { task_id: 'b', status: 'empty', result_status: 'failed' },
      ],
    });

    if (u === '/api/ui' && method === 'GET') {
      return reply({ ok: true, values: state.ui, models: state.ui.pet_models, ranges: {}, options: {}, path: 'config/ui.json' });
    }
    if (u === '/api/ui' && method === 'POST') {
      Object.assign(state.ui, body || {});
      return reply({ ok: true, values: state.ui, models: state.ui.pet_models });
    }
    if (u === '/api/remote' && method === 'GET') return reply({ enabled: false, running: false, urls: ['http://192.168.1.10:8765'], custom_url: '' });
    if (u === '/api/remote' && method === 'POST') return reply({ ok: true, enabled: Boolean(body && body.enabled), running: Boolean(body && body.enabled), urls: ['http://192.168.1.10:8765'], custom_url: (body && body.url) || '' });
    if (u === '/api/user-avatar') return reply({ ok: true, reset: true });

    if (u === '/api/tts/config') {
      state.tts ||= { backend: 'system', mode: 'auto', click_scope: 'line', cloud_voice: 'alloy' };
      if (method === 'GET') return reply(state.tts);
      Object.assign(state.tts, body);
      if (state.tts.breezeblue_api_key) {
        state.tts.breezeblue_api_key_set = true;
        state.tts.breezeblue_api_key = '…1234';
      }
      return reply({ ok: true, config: state.tts });
    }
    if (u === '/api/tts/status') return reply({ installed: false, running: false, url: 'http://127.0.0.1:9880' });
    if (u === '/api/tts/voices') return reply({ voices: [{ id: 'voc_demo', name: '小蓝 <demo>' }] });
    if (u === '/api/tts/server') return reply({ ok: true, running: true });
    if (u === '/api/tts') return reply({ ok: true, file: 'abcd1234' });

    if (u.startsWith('/api/usage')) {
      return reply({
        prices_path: 'config/prices.json',
        total: { turns: 3, prompt: 1200, completion: 400, cost: 0.025 },
        days: [{ date: '2026-12-02', turns: 3, prompt: 1200, completion: 400, cost: 0.025 }],
        models: [
          {
            model: 'deepseek-flash',
            turns: 3,
            prompt: 1200,
            completion: 400,
            cost: 0.025,
            days: [{ date: '2026-12-02', turns: 3, prompt: 1200, completion: 400, cost: 0.025 }],
          },
        ],
      });
    }

    if (u === '/api/tasks/options') return reply({ ok: true, options: {
      kb_read: [{ target: 'work:cv.md', label: '求职 / 简历.md' }], game_queue_run: [],
    } });
    if (u === '/api/tasks/draft-id') return reply({ ok: true, task: {
      id: 'draft-id', kind: 'draft', status: 'draft', goal: '面试准备', version: 0, criteria: '完成一轮练习',
      utc_offset: '+08:00', cadence: 'daily', due_at: '2027-01-01T14:00', reminder_until: '2027-01-01T12:00',
      follow_up_at: '2026-12-27T20:00',
      steps: [{ title: '修改建议', tool: 'kb_read', target: '', criteria: '对照简历提出建议' }],
    } });
    if (u === '/api/tasks/draft-id/save') return reply({ ok: true, id: 'plan-id' });
    if (u === '/api/tasks/plan-id') return reply({ ok: true, ...state.plans, task: {
      id: 'plan-id', kind: 'personal', status: 'waiting', goal: '面试准备', version: 6, criteria: '完成练习',
      utc_offset: '+08:00', cadence: 'daily', reminder_time: '20:00', followup_enabled: 1,
      follow_up_at: 1798545600, runs: [], events: [{ at: 1798459200, action: 'followup', reason: '随简报跟进' }],
      steps: [
        { position: 1, title: '修改建议', tool: 'kb_read', status: 'succeeded', output: '岗位要求 <script>引用' },
        { position: 2, title: '模拟面试', tool: '', status: 'pending' },
      ],
    } });
    if (['reschedule', 'snooze', 'mute_today'].some(a => u === '/api/tasks/plan-id/' + a))
      return reply({ ok: true, id: 'plan-id' });
    if (u === '/api/tasks/settings') {
      state.plans = { enabled: body.enabled, revision: state.plans.revision + 1 };
      return reply({ ok: true, ...state.plans });
    }
    if (u === '/api/tasks/a/runs/r/handle') {
      if (state.missingHandleRoute) return reply({ ok: false, error: "'没有此操作'" }, 404);
      state.gameResolution = body.handled ? 'manual' : null;
      state.gameVersion++;
      return reply({ ok: true, message: '处理状态已保存' });
    }
    if (u === '/api/tasks') return reply({ ok: true, ...state.plans, tasks: [
      { id: 'a', goal: '日常队列', run_id: 'r', version: state.gameVersion, status: 'partial',
        started_at: 110, origin: 'chat', resolution: state.gameResolution },
      { id: 'b', goal: '单跑日常', run_id: 's', version: 3, status: 'running', current_game: '游戏丙', started_at: 120 },
      { id: 'c', goal: '中断的日常', run_id: 't', version: 5, status: 'needs_review', started_at: 100 },
    ] });
    if (u === '/api/tasks/a') return reply({ ok: true, task: { version: state.gameVersion, runs: [
      { id: 'r', origin: 'chat', status: 'partial', started_at: 110, attempt: 1, games: [
        { name: '游戏甲', status: 'succeeded', report_ref: 'gone', summary: '领取完成' },
        { game_id: 'g2', name: '游戏乙', status: 'failed', error: '登录失败', report: { duration_s: 30, tail_logs: ['<script>'] },
          handled_at: state.legacyQueue ? undefined : state.gameResolution === 'manual' ? 120 : null,
          resolved_by: state.gameResolution === 'rerun' ? 'new-run' : null,
          rerun: state.gameResolution === 'rerun' ? { run_id: 'new-run', origin: 'chat', started_at: 145, summary: '补跑成功',
            report: { duration_s: 45, tail_logs: ['<script>'] } } : null },
      ] },
    ] } });
    if (u === '/api/tasks/c') return reply({ ok: true, task: { version: 5, runs: [
      { id: 't', origin: 'manager', status: 'needs_review', started_at: 100, attempt: 1,
        games: [{ game_id: 'g4', name: '游戏丁', status: 'needs_review' }] },
    ] } });
    if (['/api/tasks/a/runs/r/retry', '/api/tasks/b/runs/s/stop', '/api/tasks/c/runs/t/review'].includes(u)) return reply({ ok: true });
    if (u === '/api/games') return reply(state.games);
    if (u.startsWith('/api/games/reports')) return reply({ items: [] });
    if (u === '/api/games/queue/order') return reply({ ok: true });
    if (u === '/api/games/stop') {
      state.games.running = false;
      state.games.items[0].running = false;
      return reply({ ok: true, message: '已全部停止' });
    }

    if (u === '/api/extensions') return reply({ dir: 'data/extensions', items: state.extensions, manifest_example: { name: 'hello' } });
    if (u === '/api/extensions/toggle') {
      state.extensions[0].enabled = Boolean(body && body.enabled);
      return reply({ ok: true, extensions: { dir: 'data/extensions', items: state.extensions } });
    }

    if (u === '/api/cache') {
      return reply({
        images: { count: 2, bytes: 2048, dir: 'data/media' },
        text: { count: 4, archive_count: 1, bytes: 4096, dir: 'data/sessions' },
        tts: { count: 1, bytes: 1024, dir: 'data/tts' },
      });
    }
    if (u === '/api/cache/clear') return reply({ ok: true, cleared: 2, stats: { images: { count: 0, bytes: 0 }, text: { count: 4, archive_count: 1, bytes: 4096 }, tts: { count: 1, bytes: 1024 } } });
    if (u === '/api/backup' && method === 'GET') return reply({ dir: 'data/backups', items: [{ id: 'bak-1', ts: '2026-12-02', size: 1024 }] });
    if (u === '/api/backup' && method === 'POST') return reply({ ok: true, dir: 'data/backups', items: [{ id: 'bak-2', ts: '2026-12-02', size: 2048 }] });

    if (u === '/api/persona' && method === 'GET') return reply({ text: '你是简洁贴心的助手', source: 'memory', scope: 'web:main' });
    if (u === '/api/persona' && method === 'POST') return reply({ ok: true, persona: { text: (body && body.text) || '你是简洁贴心的助手' } });
    if (u === '/api/tools') return reply({ categories: [{ name: '搜索', tools: [{ name: 'web_search', description: '搜索网页' }] }] });

    if (u === '/api/memory') {
      return reply({
        sessions: [{ key: 'web:main', title: '主会话', turns: 5, live_turns: 5, archived_turns: 0, summary_chars: 10, active: true }],
        notes: state.notes,
      });
    }
    if (u.startsWith('/api/memory/session')) return reply({ key: 'web:main', summary: '测试摘要', turns: [{ role: 'user', text: 'hi' }], archived: [] });
    if (u.startsWith('/api/memory/profile') && method === 'GET') return reply({ key: 'web:main', items: state.profileItems });
    if (u === '/api/memory/profile' && method === 'POST') {
      state.profileItems = (body && body.items) || [];
      return reply({ ok: true, items: state.profileItems });
    }
    if (u === '/api/memory/notes') return reply({ items: state.notes });
    if (u === '/api/memory/note?name=' + encodeURIComponent('随手记')) {
      if (!state.jot) return reply({ error: '没有这个记忆文件：随手记' }, 404);
      return reply({ name: '随手记', text: state.jot, chars: state.jot.length });
    }
    if (u.startsWith('/api/memory/note?')) return reply({ name: 'daily.md', text: '# 笔记' });
    if (u === '/api/memory/note' && method === 'POST') return reply({ ok: true, note: { name: body.name, text: body.text } });
    if (u.startsWith('/api/memory/search')) return reply({ items: [{ key: 'web:main', snippet: '命中关键词' }] });
    if (u === '/api/versions?limit=20') return reply({ snapshots: [{ id: 'v1', ts: '2026-12-02', reason: 'manual' }], status: { count: 1, limit: 20 } });
    if (u === '/api/memory/preview') return reply({ ok: true, text: '注入预览结果' });

    if (u === '/api/sessions' && method === 'GET') return reply({ active: 'web:main', items: state.sessions });
    if (u === '/api/sessions/new') {
      const next = { key: 'web:new', title: (body && body.title) || '新对话', mode: 'chat', active: false };
      state.sessions.push(next);
      return reply({ ok: true, sessions: { active: 'web:main', items: state.sessions } });
    }
    if (u === '/api/sessions/switch') return reply({ ok: true, sessions: { active: body.key, items: state.sessions } });
    if (u === '/api/proactive' && method === 'GET') return reply(state.proactive);
    if (u === '/api/proactive' && method === 'POST') return reply({ ok: true, ...state.proactive });

    return reply({ ok: true });
  }

  return { state, calls, mockFetch };
}

function buildCtx(env, backend) {
  const events = [];
  const state = {
    hasAvatar: false,
    hasUserAvatar: false,
    avatarStamp: 1,
    userAvatarStamp: 1,
    botName: 'Veyra',
    voicePrefs: { enabled: false, mode: 'ptt', autoSend: false, talkHotkey: 'F2', typeHotkey: 'F3' },
    ttsBackend: 'system',
    ttsMode: 'auto',
    ttsClickScope: 'line',
  };
  const ctx = {
    panelEl: env.panelEl,
    botNameEl: env.botNameEl,
    state,
    PROVIDER_META: {
      deepseek: { mark: 'D', tone: '#3b6ef6', short: 'DeepSeek' },
      openai: { mark: '◎', tone: '#111827', short: 'OpenAI' },
      custom: { mark: '⚙', tone: '#6b7280', short: '自定义' },
    },
    PROVIDER_KEY_URLS: { deepseek: 'https://example.com/key' },
    THEMES: [
      { id: 'studio', name: '靛蓝', light: { bg: '#f4f5f8', panel: '#ffffff', accent: '#3b6ef6', text: '#141821' }, dark: { bg: '#0a0b0e', panel: '#15171d', accent: '#3b6ef6', text: '#f2f4f8' } },
      { id: 'canopy', name: '橄榄', light: { bg: '#f1f5ec', panel: '#ffffff', accent: '#8a8a2e', text: '#1c2114' }, dark: { bg: '#0b120c', panel: '#151f16', accent: '#8a8a2e', text: '#eef6e7' } },
    ],
    UIT: env.win.UiUtils,
    esc: (s) => env.win.UiUtils.escapeHtml(s),
    escapeHtml: (s) => env.win.UiUtils.escapeHtml(s),
    prettyKey: (k) => (k === 'web:main' ? '主会话' : k),
    confirmDialog: async () => true,
    saveUi: async (patch) => {
      events.push({ type: 'saveUi', patch });
      Object.assign(backend.state.ui, patch);
      return { ok: true, values: backend.state.ui };
    },
    applyUi: (v) => { events.push({ type: 'applyUi', v }); },
    applyAppearance: (v) => { events.push({ type: 'applyAppearance', v }); },
    refreshMeta: async () => { events.push({ type: 'refreshMeta' }); },
    loadHistory: async () => { events.push({ type: 'loadHistory' }); },
    setPanel: (name) => { events.push({ type: 'setPanel', name }); },
    i18nOptionsHtml: () => '<option value="zh">中文</option><option value="en">English</option>',
    pickAvatar: () => {},
    uploadUserAvatar: () => {},
    avatarUrl: () => '/avatar.png',
    userAvatarUrl: () => '/user-avatar.png',
    syncHeaderAvatar: () => {},
    refreshAvatarImages: () => {},
    refreshUserAvatars: () => {},
  };
  return { ctx, events };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

async function testAttachments(ok) {
  const pending = [];
  const env = createMiniEnv(() => { throw new Error('must not send while reading'); });
  const { doc, win, sandbox } = env;
  try {
    env.panelEl.innerHTML = '<div class="app"><footer><textarea></textarea><button></button>' +
      '<div id="attachPreview"></div><div id="attachStatus"></div></footer></div>' +
      '<div id="attachSheet" hidden><button class="sheet-item">照片</button><button id="attachCancel">取消</button></div>';
    sandbox.FileReader = class {
      readAsDataURL(file) { pending.push([this, file]); }
    };
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features/composer.js'), 'utf8'), sandbox);
    const footer = doc.querySelector('footer');
    const input = doc.querySelector('textarea');
    const status = doc.getElementById('attachStatus');
    const attachSheet = doc.getElementById('attachSheet');
    const attachBtn = footer.querySelector('button');
    const fileInput = doc.createElement('input');
    const docInput = doc.createElement('input');
    const picked = [];
    fileInput.addEventListener('click', () => picked.push('image'));
    docInput.addEventListener('click', () => picked.push('doc'));
    const composer = win.VeyraFeatures.composer({ footer, input, attachBtn, attachSheet, fileInput, docInput, sendBtn: footer.querySelector('button'), getBusy: () => false });
    attachBtn.click();
    ok(!attachSheet.hidden && composer.closeSheet() && attachSheet.hidden, 'back closes the attachment sheet');
    ok(!composer.closeSheet(), 'closed sheet does not consume the next back action');
    let picker;
    win.VeyraControls = {
      openAttachments(origin, choose) { picker = { origin, choose }; },
      closeAttachments() { const open = !!picker; picker = null; return open; },
    };
    attachBtn.click();
    ok(attachSheet.hidden && picker.origin === attachBtn, 'enhanced picker receives the trigger without opening a second sheet');
    picker.choose('image');
    ok(composer.closeSheet() && !composer.closeSheet(), 'enhanced picker only consumes one back action');
    attachBtn.click();
    picker.choose('doc');
    composer.closeSheet();
    ok(picked.join() === 'image,doc', 'enhanced choices click only the matching native file input');
    delete win.VeyraControls;
    const photo = { name: 'photo.png', type: 'image/png', size: 300 };
    const file = { name: 'Notes.PDF', type: 'application/pdf', size: 400 };
    const drop = new sandbox.Event('drop', { bubbles: true, cancelable: true });
    drop.dataTransfer = { types: ['Files'], files: [photo, file] };
    footer.dispatchEvent(drop);
    ok(pending.length === 2, 'mixed drop reads both files');
    composer.addImageFiles([photo, photo, photo]);
    ok(pending.length === 4 && status.textContent.includes('4'), 'reservations cap parallel reads');
    input.value = '草稿';
    await composer.send();
    ok(input.value === '草稿', 'send during reads preserves draft');
    pending.forEach(([reader, data], i) => {
      reader.result = i === 3 ? null : 'data:' + data.type + ';base64,QQ==';
      reader.onloadend();
    });
    ok(doc.querySelectorAll('.attach-item').length === 2 && doc.querySelector('.attach-doc-name').textContent === file.name,
      'ready attachments render correct previews');
    ok(status.textContent.includes('失败'), 'reader failure is visible');
    composer.addDocFiles([{ ...file, size: 21 * 1024 ** 2 }]);
    ok(status.textContent.includes('20 MB'), 'oversize doc rejected');
    composer.addImageFiles([{ ...photo, size: 6 * 1024 ** 2 }]);
    ok(status.textContent.includes('5 MB'), 'oversize image rejected');
    const paste = new sandbox.Event('paste', { cancelable: true });
    paste.clipboardData = { files: [file] };
    input.dispatchEvent(paste);
    ok(pending.length === 5, 'failed reads release quota for pasted document');
  } finally { env.cleanupTimers(); }
}

function testQuickSearch(ok) {
  const env = createMiniEnv();
  const { win, doc, sandbox } = env;
  try {
    const html = fs.readFileSync(path.join(STATIC_DIR, '..', 'chat.html'), 'utf8');
    env.panelEl.innerHTML = html.match(/<div class="brand">[\s\S]*?<\/div>/)[0];
    const trigger = doc.getElementById('quickOpen');
    trigger.isConnected = true;
    win.navigator.platform = 'Win32';
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'theater/interface.js'), 'utf8'), sandbox);
    let shown;
    const search = win.VeyraInterface.mount({ current: () => 'chat', navigate() {} });
    ok(!html.includes('sceneToggle'), 'theme selection stays in appearance');
    const dialog = doc.querySelector('.quick-dialog');
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; };
    ok(trigger.querySelector('svg') && !trigger.textContent.trim(), 'brand search uses only an icon');
    ok(trigger.getAttribute('aria-label') === '快速查找' && trigger.getAttribute('aria-keyshortcuts') === 'Control+K',
      'compact search exposes its label and shortcut');
    trigger.focus();
    trigger.onclick();
    ok(dialog.open && doc.activeElement === dialog.querySelector('input'), 'search works without the optional bundle');
    ok(search.close() && doc.activeElement === trigger, 'closing search returns focus to the icon');
    win.VeyraControls = { revealSearch(el) { shown = el; } };
    trigger.onclick();
    ok(shown === dialog && dialog.open, 'enhancement receives the open dialog');
  } finally { env.cleanupTimers(); }
}

async function testVoiceCall(ok) {
  const sent = [], played = [];
  let poll, block, recording = false, resolveAudio;
  const response = data => ({ ok: true, json: async () => data });
  const env = createMiniEnv(async (url, opts) => {
    if (url === '/api/tts/status') return response({ backend: 'cloud', mode: 'auto' });
    if (url === '/api/send') {
      sent.push(JSON.parse(opts.body));
      return response({ ok: true });
    }
    if (url === '/api/tts') return new Promise(resolve => { resolveAudio = resolve; });
    throw Error(url);
  });
  const { win, doc, sandbox } = env;
  const html = fs.readFileSync(path.join(STATIC_DIR, '..', 'chat.html'), 'utf8');
  env.panelEl.innerHTML = html.match(/<button id="voiceCallBtn"[\s\S]*?<\/button>/)[0] +
    html.match(/<dialog id="voiceCall"[\s\S]*?<\/dialog>/)[0];
  const get = id => doc.getElementById(id);
  const dialog = get('voiceCall');
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  get('callPause').value = '950';
  const frames = new Set();
  let now = 0;
  function nextFrame() {
    now += 64;
    for (const fn of [...frames]) {
      frames.delete(fn);
      fn(now);
    }
  }
  Object.assign(sandbox, {
    crypto: require('crypto').webcrypto, AbortController,
    requestAnimationFrame(fn) { frames.add(fn); return fn; },
    cancelAnimationFrame(fn) { frames.delete(fn); },
    setInterval(fn, ms) { if (ms === 60) poll = fn; return fn; },
    clearInterval(fn) { if (fn === poll) poll = null; },
    Audio: class {
      async play() { played.push(this); this.onplaying(); }
      pause() {}
    },
  });
  function tone(data, rate, hz) {
    for (let i = 0; i < data.length; i++) data[i] = .12 * Math.sin(2 * Math.PI * hz * i / rate);
    return data;
  }
  win.AudioContext = class {
    state = 'running';
    sampleRate = 48000;
    async resume() {}
    async close() {}
    createMediaElementSource() { return { connect() {}, disconnect() {} }; }
    createAnalyser() {
      return { connect() {}, getFloatTimeDomainData: data => tone(data, this.sampleRate, 2100) };
    }
  };
  win.VeyraAndroidMic = {
    start() { recording = true; return 'OK'; },
    takeSamples() { return block; },
    cancel() { recording = false; },
  };
  win.MineAgentVoice = {
    refreshConfig: async () => ({ active: 'sensevoice' }),
    decodeBase64Pcm16: value => value,
    transcribe: async (pcm, rate) => {
      ok(rate === 16000 && pcm.length < rate * 2, 'bounded pre-roll before speech');
      return '你好';
    },
  };
  for (const file of ['call-audio', 'call-spectrum', 'tts-player', 'voice-call']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features', file + '.js'), 'utf8'), sandbox);
  }
  const call = win.VeyraFeatures.voiceCall({
    canStart: () => true, busy: () => false, getName: () => '伙伴',
    getKey: () => 'web:voice', getAvatar: () => '/avatar.png',
    ...win.VeyraFeatures.ttsPlayer({ state: {} }),
  });
  function feed(amplitude, count) {
    block = new Float32Array(1024).fill(amplitude);
    for (let i = 0; i < count; i++) poll();
    return Number(dialog.style.getPropertyValue('--power'));
  }
  const mesh = () => get('callSpectrumMesh').getAttribute('d');
  function peakIndex() {
    const xy = mesh().split('Z')[0].slice(1).split(' ').map(Number);
    const radii = [];
    for (let i = 0; i < xy.length; i += 2) radii.push(Math.hypot(xy[i], xy[i + 1]));
    ok(radii.every(r => r >= 109 && r < 150), 'spectrum stays outside portrait and inside viewport');
    return radii.indexOf(Math.max(...radii));
  }
  try {
    get('voiceCallBtn').click();
    await flush();
    const transcript = get('callTranscript');
    ok(dialog.open && recording && transcript.hidden, 'start with captions off');
    feed(0, 40);
    ok(dialog.dataset.phase === 'listen' && !sent.length, 'silence sends nothing');
    const idle = mesh();
    ok(feed(.025, 3) < feed(.17, 3), 'louder audio produces a higher level');
    block = tone(new Float32Array(1024), 16000, 180);
    poll();
    nextFrame();
    ok(mesh() !== idle && peakIndex() < 5, 'low mic tone raises the low frequency bands');
    get('callMic').click();
    ok(mesh() === idle && !frames.size, 'mute resets the spectrum');
    ok(!recording && !poll && !sent.length, 'mute drops unfinished speech');
    get('callMic').click();
    feed(0, 40);
    feed(.1, 6);
    feed(0, 15);
    await flush();
    ok(!recording && sent.length === 1 && sent[0].session_key === 'web:voice', 'one turn per pause');
    const { call_id } = sent[0];
    get('callCaptions').click();
    call.handle({ type: 'reply', text: '主动提醒' });
    call.handle({ type: 'reply', call_id: 'other', text: '其他通话' });
    call.handle({ type: 'delta', call_id, text: '早' });
    ok(call_id && !transcript.hidden && transcript.textContent === '你好早' && !resolveAudio,
       'only the current call contributes captions and voice');
    call.handle({ type: 'reply', call_id, text: '早上好' });
    resolveAudio(response({ url: '/audio.wav' }));
    await flush();
    ok(transcript.textContent === '你好早上好' && played.length === 1 && !recording,
       'final captions replace partials and playback does not feed the mic');
    nextFrame();
    ok(peakIndex() > 20, 'higher playback tone raises a different part of the spectrum');
    played[0].onended();
    ok(mesh() === idle && !frames.size, 'playback ends without lingering frames');
    ok(recording && dialog.dataset.phase === 'listen', 'listen again after playback');
    feed(.1, 6);
    feed(0, 15);
    await flush();
    call.handle({ type: 'reply', call_id: sent[1].call_id, text: '新回复' });
    get('callEnd').click();
    resolveAudio(response({ url: '/late.wav' }));
    await flush();
    ok(!recording && !call.active() && !dialog.open && played.length === 1,
       'late audio stays silent after hangup');
    get('voiceCallBtn').click();
    await flush();
    call.handle({ type: 'session', key: 'web:other' });
    ok(!recording && !call.active() && !frames.size, 'switching partner stops the mic and spectrum');
  } finally {
    call.end();
    env.cleanupTimers();
  }
}

async function testCompanionFeedback(ok) {
  const env = createMiniEnv();
  const { doc, win, sandbox } = env;
  const timers = new Map();
  let nextTimer = 0;
  sandbox.setTimeout = (fn, ms) => { timers.set(++nextTimer, { fn, ms }); return nextTimer; };
  sandbox.clearTimeout = id => timers.delete(id);
  vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features/msg-actions.js'), 'utf8'), sandbox);
  const log = doc.createElement('div');
  doc.body.appendChild(log);
  log.innerHTML = '<div class="row bot"><button class="turn-copy">复制</button>' +
    '<div class="md-code-wrap"><button class="md-copy">复制</button>' +
    '<pre class="md-code"><code>let n = 3</code></pre></div></div>';
  const { feedback, msgActions } = win.VeyraFeatures;
  msgActions({ log });
  feedback.messageText.set(log.firstElementChild, '**消息原文**');
  const message = log.querySelector('.turn-copy');
  const code = log.querySelector('.md-copy');
  const writes = [];
  win.navigator.clipboard.writeText = async value => writes.push(value);
  message.click();
  await flush();
  ok(writes[0] === '**消息原文**' && message.dataset.result === 'done', 'message copy uses the original text');
  message.click();
  await flush();
  ok(timers.size === 1 && timers.get(nextTimer).ms === 1400, 'repeated clicks restart the single feedback timer');
  timers.get(nextTimer).fn();
  ok(!message.dataset.result && message.textContent === '复制' && !message.getAttribute('aria-label'),
    'feedback restores the original accessible name after 1.4 seconds');
  code.click();
  await flush();
  ok(writes.at(-1) === 'let n = 3' && code.dataset.result === 'done', 'code copy excludes headings and button labels');
  win.navigator.clipboard.writeText = async () => { throw new Error('denied'); };
  code.click();
  await flush();
  ok(code.dataset.result === 'failed' && code.getAttribute('aria-label') === '复制失败', 'denied clipboard never shows success');
  env.cleanupTimers();
}

async function runAllPanelTests() {
  let checks = 0;
  const ok = (cond, msg) => {
    assert(cond, msg);
    checks += 1;
  };

  const backend = makeMockBackend();
  const env = createMiniEnv(backend.mockFetch);
  const { ctx, events } = buildCtx(env, backend);
  const P = env.win.VeyraPanels;

  try {
    await testAttachments(ok);
    await testCompanionFeedback(ok);
    testQuickSearch(ok);
    await testVoiceCall(ok);
    // 1. start panel: render providers, toggle manual URL, switch proxy mode, save config
    const renderStart = P.start(ctx);
    await renderStart();
    await flush();
    const doc = env.doc;
    ok(doc.querySelectorAll('.provider-chip').length === 2, 'start renders provider chips');
    const stManual = doc.getElementById('stManual');
    ok(stManual.hidden === true, 'start manual box hidden by default');
    doc.getElementById('stManualBtn').click();
    ok(stManual.hidden === false, 'start manual button opens manual card');
    const stProxy = doc.getElementById('stProxyMode');
    stProxy.value = 'custom';
    stProxy.dispatchEvent(new env.sandbox.Event('change', { bubbles: true }));
    ok(doc.getElementById('stProxyUrlWrap').hidden === false, 'custom proxy shows proxy URL input');
    doc.getElementById('stProxyUrl').value = 'http://127.0.0.1:7897';
    doc.getElementById('stSave').click();
    await flush();
    ok(backend.calls.some((c) => c.url === '/api/config' && c.method === 'POST'), 'start save posts /api/config');

    // 2. models panel: render cards, select pet model triggers saveUi
    const renderModels = P.models(ctx);
    await renderModels();
    await flush();
    const modelCards = doc.querySelectorAll('.model-card');
    ok(modelCards.length === 2, 'models renders 2 pet cards');
    modelCards[1].click();
    await flush();
    ok(events.some((e) => e.type === 'saveUi' && e.patch.pet_model === 'veyra_alt'), 'models card click saves selected pet_model');

    // 3. habits panel: switch tab & update bot name
    const renderHabits = P.habits(ctx);
    await renderHabits();
    await flush();
    const hbTabs = doc.querySelectorAll('.hb-tab');
    ok(hbTabs.length >= 2, 'habits renders sub-tabs');
    hbTabs[1].click();
    ok(hbTabs[1].classList.contains('active'), 'habits tab click activates second tab');
    doc.getElementById('hbName').value = '小维';
    const imageOption = doc.getElementById('hbCuaImages');
    const visionHint = doc.getElementById('hbCuaVision');
    ok(imageOption.checked && visionHint.textContent.includes('test-vision'), 'preview desktop vision model');
    imageOption.checked = false;
    imageOption.onchange();
    ok(visionHint.textContent.includes('不截取'), 'text-only desktop mode disables screenshots');
    doc.getElementById('hbSave').click();
    await flush();
    ok(events.some(e => e.type === 'saveUi' && e.patch.cua_images === false), 'save text-only desktop mode');
    ok(events.some((e) => e.type === 'saveUi' && e.patch.bot_nickname === '小维'), 'habits save persists bot_nickname');
    ok(doc.getElementById('hbSave').dataset.result === 'done', 'successful preferences save shows a checkmark');
    doc.querySelector('[data-hbtab="schedules"]').click();
    await flush();
    const schedules = doc.getElementById('scList').textContent;
    ok(schedules.includes('已回复，结果未核实') && schedules.includes('已开始日常队列'), 'agent reply keeps its unverified label');
    ok(schedules.includes('简报已生成'), 'generated briefing is labelled separately');
    const runs = doc.getElementById('scRuns').querySelectorAll('.version-row');
    ok(runs[0].textContent.includes('已回复，结果未核实') && runs[0].textContent.includes('队列忙，启动失败'), 'run summary does not decide status');
    ok(runs[1].textContent.includes('简报已生成 · 试跑'), 'manual briefing retains trial label');
    ok(runs[2].textContent.includes('结果未核实') && runs[2].textContent.includes('旧记录'), 'legacy ok is not proof of completion');
    ok(runs[3].textContent.includes('简报生成失败'), 'empty briefing is not marked as generated');

    // 4. appearance panel: theme selection calls applyAppearance + saveUi
    const renderAppearance = P.appearance(ctx);
    await renderAppearance();
    await flush();
    const themeCards = doc.querySelectorAll('#themeSectionLight .theme-card');
    ok(themeCards.length === 2, 'appearance renders theme cards');
    ok(doc.querySelectorAll('.pv-window').length === 1 && doc.querySelector('.ap-preview .pv-window'),
      'appearance shares one pinned preview across theme, bubble and background controls');
    const bubbleField = doc.querySelector('.bubble-field');
    const bubbleModes = doc.getElementById('bubbleStyles');
    for (const mode of ['solid', 'gradient', 'accent']) {
      const button = bubbleModes.querySelector('[data-style="' + mode + '"]');
      button.click();
      await flush();
      ok(button.getAttribute('aria-pressed') === 'true' &&
        bubbleField.classList.contains('solid') === (mode === 'solid') &&
        bubbleField.classList.contains('gradient') === (mode === 'gradient'),
        'bubble editor switches in place for ' + mode);
    }
    const setField = (id, value, type = 'change') => {
      const input = doc.getElementById(id);
      input.value = value;
      input.dispatchEvent(new env.sandbox.Event(type, { bubbles: true }));
    };
    const saves = () => events.filter(e => e.type === 'saveUi');
    const beforePreview = saves().length;
    setField('appearanceAccent', '#5489ac', 'input');
    ok(doc.getElementById('appearanceAccentHex').value === '#5489ac' && saves().length === beforePreview,
      'color drag previews without saving');
    setField('appearanceAccent', '#5489ac');
    ok(saves().at(-1).patch.theme_accent === '#5489ac', 'accent commits at change');
    bubbleModes.querySelector('[data-style="solid"]').click();
    setField('bubbleColorHex', '#ABC');
    ok(saves().at(-1).patch.bubble_color === '#aabbcc' && saves().at(-1).patch.bubble_style === 'solid',
      'bubble hex input commits only bubble preferences');
    const prevCount = saves().length;
    setField('bgColorHex', 'invalid');
    ok(saves().length === prevCount && doc.getElementById('appearanceStatus').textContent.includes('色号'),
      'invalid background color is not saved');
    setField('bgColorHex', '#fe4321');
    ok(saves().at(-1).patch.chat_bg_color === '#fe4321' && !('bubble_color' in saves().at(-1).patch),
      'background uses its own color key');
    bubbleModes.querySelector('[data-style="gradient"]').click();
    doc.getElementById('bgStyles').querySelector('[data-bg="gradient"]').click();
    const handles = doc.querySelectorAll('.grad-stop');
    for (const [id, key, value] of [['gradAngle', 'bubble_angle', '225'], ['bgAngle', 'chat_bg_angle', '95']]) {
      setField(id, value, 'input');
      setField(id, value);
      ok(saves().at(-1).patch[key] === Number(value) && doc.getElementById(id + 'Out').textContent === value + '°',
        'angle change updates its own editor ' + key);
    }
    ok(handles.length >= 4 && handles.every(handle => env.panelEl.contains(handle)),
      'changing angles preserves the color stops of both gradients');
    ok(doc.querySelectorAll('#themeSectionLight .theme-card')[1] === themeCards[1],
      'appearance repaints preserve theme button identity');
    themeCards[1].click();
    await flush();
    ok(events.some((e) => e.type === 'saveUi' && e.patch.theme_light === 'canopy'), 'appearance theme click saves theme_light');
    doc.getElementById('resetChatBg').click();
    await flush();
    const cleared = events.filter(e => e.type === 'saveUi').pop().patch;
    ok(cleared.chat_bg_style === '' && cleared.chat_texture === '', 'reset clears chat background and texture');
    ok(!('theme_light' in cleared) && !('bubble_style' in cleared), 'background reset preserves palette and bubbles');

    // 5. voice panel: switch voice subtab & toggle autoSend
    const renderVoice = P.voice(ctx);
    await renderVoice();
    await flush();
    const vcTabs = doc.querySelectorAll('.hb-tab[data-vctab]');
    ok(vcTabs.length >= 2, 'voice renders sub-tabs');
    vcTabs[1].click();
    ok(vcTabs[1].classList.contains('active'), 'voice tab click switches pane');
    const voiceField = id => doc.getElementById('tts' + id);
    const changeVoice = (id, value) => {
      voiceField(id).value = value;
      voiceField(id).dispatchEvent(new env.sandbox.Event('change', { bubbles: true }));
    };
    changeVoice('Backend', 'cloud');
    changeVoice('CloudStyle', 'breezeblue');
    ok(!voiceField('BreezeFields').hidden && voiceField('OtherCloudFields').hidden &&
      !voiceField('BreezeVoice').value, 'BreezeBlue hides the other endpoint and clone controls');
    voiceField('BreezeKey').value = 'brz_test_1234';
    changeVoice('BreezeSource', 'default');
    voiceField('BreezeFetch').click();
    await flush();
    const voiceQuery = backend.calls.find(c => c.url === '/api/tts/voices' && c.method === 'POST');
    ok(voiceQuery.body.breezeblue_api_key === 'brz_test_1234' && voiceQuery.body.voice_type === 'default' &&
      !voiceField('BreezePicker').hidden && voiceField('BreezeOptions').textContent.includes('小蓝 <demo>'),
      'fetch public voices before saving and treat names as plain text');
    changeVoice('BreezeOptions', 'voc_demo');
    voiceField('BreezeInstructions').value = '语气温柔';
    voiceField('Test').click();
    ok(!backend.calls.some(c => c.url === '/api/tts'), 'unsaved provider cannot trigger synthesis on the old account');
    voiceField('Save').click();
    await flush();
    const savedTts = backend.calls.find(c => c.url === '/api/tts/config' && c.method === 'POST').body;
    ok(savedTts.cloud_style === 'breezeblue' && savedTts.breezeblue_voice === 'voc_demo' &&
      savedTts.breezeblue_instructions === '语气温柔' && !('cloud_api_key' in savedTts) &&
      !voiceField('BreezeKey').value && voiceField('BreezeKey').placeholder === '…1234',
      'save dedicated BreezeBlue settings, then show the masked key');
    changeVoice('CloudStyle', 'openai');
    ok(voiceField('BreezeFields').hidden && !voiceField('OtherCloudFields').hidden &&
      voiceField('CloudVoice').value === 'alloy', 'provider switch preserves the previous voice');

    // 6. usage panel: renders model breakdown & clicking model row filters view
    const renderUsage = P.usage(ctx);
    await renderUsage();
    await flush();
    const usageRow = doc.querySelector('.usage-model');
    ok(Boolean(usageRow), 'usage renders model breakdown row');
    const point = doc.querySelector('.usage-point');
    ok(point && point.getAttribute('aria-label').includes('2026-12-02'), 'daily usage is accessible without hovering');
    point.click();
    ok(doc.querySelector('.usage-day').textContent.includes('1600 tokens'), 'daily detail combines input and output');
    doc.querySelector('[data-metric="tokens"]').click();
    ok(doc.querySelector('[data-metric="tokens"]').getAttribute('aria-pressed') === 'true', 'token trend selected');
    doc.querySelector('.usage-model').click();
    ok(doc.querySelector('.usage-scope').textContent === 'deepseek-flash', 'usage chart follows selected model');
    ok(env.panelEl.textContent.includes('deepseek-flash'), 'usage model click keeps model visible');
    const oldRequest = renderUsage();
    env.panelEl.innerHTML = '<h2>其他页面</h2>';
    await oldRequest;
    ok(env.panelEl.textContent === '其他页面', 'late usage response cannot replace another page');

    // 7. games panel: renders game card, clicks stop all button, stops polling cleanly
    const gamesPanel = P.games(ctx);
    await gamesPanel.render();
    await flush();
    ok(doc.querySelectorAll('.game-card').length === 1, 'games renders game card');
    const reports = doc.getElementById('gameReportsDrawer');
    const allReports = doc.getElementById('gameHeadActions').querySelectorAll('button').find(b => b.textContent === '战报');
    const cardReports = doc.querySelector('.game-card-actions').querySelectorAll('button').find(b => b.textContent === '战报');
    allReports.click();
    cardReports.click();
    await flush();
    ok(!reports.hidden && reports.textContent.includes('运行战报：maa'), 'switching report scope keeps the selected game');
    cardReports.click();
    ok(reports.hidden, 'repeating same report scope closes the drawer');
    allReports.click();
    await flush();
    ok(!reports.hidden && reports.textContent.includes('最近 7 天运行战报'), 'global reports reopen after per-card reports');
    doc.getElementById('gameReportsClose').click();
    const queueProgress = doc.querySelector('.game-progress-bar');
    ok(queueProgress.classList.contains('is-running'), 'queue shimmer starts while a game runs at zero percent');
    const stopAll = doc.getElementById('gameStopAll');
    ok(Boolean(stopAll), 'games renders stop-all button when running');
    stopAll.click();
    await flush();
    ok(backend.calls.some((c) => c.url === '/api/games/stop' && c.method === 'POST'), 'games stop-all posts /api/games/stop');
    ok(doc.querySelector('.game-progress-bar') === queueProgress && !queueProgress.classList.contains('is-running'),
      'progress element survives repaint and stops shimmering while idle');
    gamesPanel.stopPoll();
    backend.state.games.items.push({ name: 'm7a', running: false });
    backend.state.games.queue = { done_today: 1, total_in_queue: 2, running: true };
    await gamesPanel.render();
    gamesPanel.stopPoll();
    const list = doc.getElementById('gameList');
    const [firstGame, secondGame] = list.children;
    const moves = [];
    for (const card of list.children) {
      card.offsetHeight = 120;
      Object.defineProperty(card, 'offsetTop', { get: () => list.children.indexOf(card) * 120 });
      card.getBoundingClientRect = () => ({ top: card.offsetTop, height: 120 });
      card.animate = frames => { moves.push([card.dataset.id, frames]); return { cancel() {} }; };
    }
    let capture = null;
    list.setPointerCapture = id => { capture = id; };
    list.hasPointerCapture = id => capture === id;
    list.releasePointerCapture = () => { capture = null; };
    list.getBoundingClientRect = () => ({ left: 0, right: 360, top: 0, bottom: 240 });
    env.panelEl.getBoundingClientRect = () => ({ top: 0, bottom: 600 });
    const handle = firstGame.querySelector('.game-drag-handle');
    const drag = (type, clientY, pointerId = 1) => (type === 'pointerdown' ? handle : list).dispatchEvent(Object.assign(
      new env.sandbox.Event(type, { bubbles: true, cancelable: true }),
      { clientY, clientX: 18, pointerType: 'touch', pointerId, isPrimary: true, button: 0 }));
    const orders = () => backend.calls.filter(c => c.url === '/api/games/queue/order');
    drag('pointerdown', 15);
    drag('pointermove', 222, 2);
    ok(capture === 1 && list.firstElementChild === firstGame, 'only the captured pointer can move cards');
    drag('pointermove', 222);
    ok(list.firstElementChild === secondGame && moves[0][0] === 'm7a' &&
      moves[0][1][0].transform === 'translateY(120px)', 'neighbor slides from the previous position');
    drag('pointercancel', 0);
    ok(capture === null && list.firstElementChild === firstGame && !orders().length, 'cancelled sort restores original order without saving');
    drag('pointerdown', 15);
    drag('pointermove', 212);
    drag('pointerup', 255);
    ok(list.firstElementChild === firstGame && !orders().length, 'release outside the queue cancels sorting');
    drag('pointerdown', 15);
    drag('pointermove', 212);
    drag('pointerup', 198);
    await flush();
    ok(orders().length === 1 && orders()[0].body.items.map(item => item.id).join() === 'm7a,maa',
      'accepted drop commits the visible queue order once');
    firstGame.offsetHeight = 210;
    drag('pointerdown', 135);
    drag('pointermove', 42);
    ok(list.firstElementChild === firstGame, 'a tall card can move above a shorter first card without leaving the list');
    drag('lostpointercapture', 42);
    ok(list.firstElementChild === secondGame && orders().length === 1, 'lost capture restores the saved order');
    ok(doc.querySelector('.game-progress-bar').getAttribute('aria-valuenow') === '50',
      'game progress reflects the new completed count');

    const tasks = P.tasks(ctx);
    await tasks.render();
    ok(doc.querySelectorAll('.task-card').length === 3 && env.panelEl.textContent.includes('游戏丙'), 'task list shows progress');
    doc.querySelector('[data-filter="waiting"]').click();
    ok(doc.querySelectorAll('.task-card').length === 2, 'waiting filter includes partial results and interrupted games');
    doc.querySelector('[data-expand="a"]').click();
    await flush();
    ok(env.panelEl.textContent.includes('原战报已过期') && env.panelEl.textContent.includes('领取完成'), 'expired report retains summary');
    ok(env.panelEl.textContent.includes('登录失败') && !env.panelEl.querySelector('script'), 'report errors shown and logs escaped');
    const retry = doc.querySelector('[data-action="retry"]');
    ok(retry.textContent === '仅重试游戏乙', 'retry only offers failed games');
    retry.click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/a/runs/r/retry' && c.body.version === 4 && !c.body.games), 'retry bound to run version');
    backend.state.legacyQueue = true;
    await tasks.refresh();
    ok(!doc.querySelector('[data-action="handle"]') && doc.querySelector('[data-action="retry"]') &&
      env.panelEl.textContent.includes('选择「重启」'), 'legacy server prompts for restart beside retry');
    backend.state.legacyQueue = false;
    backend.state.missingHandleRoute = true;
    await tasks.refresh();
    doc.querySelector('[data-action="handle"]').click();
    await flush();
    ok(doc.querySelector('.task-feedback').textContent.includes('选择「重启」') &&
      doc.querySelector('[data-action="handle"]'), 'unsupported action explains how to restart and retains the pending game');
    backend.state.missingHandleRoute = false;
    doc.querySelector('[data-filter="waiting"]').click();
    doc.querySelector('[data-action="handle"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/a/runs/r/handle' && c.body.version === 4 &&
      c.body.handled === true && c.body.game_id === 'g2'), 'manual resolution identifies the failed game and version');
    ok(doc.querySelectorAll('.task-card').length === 1 && doc.querySelector('[data-filter="ended"]').textContent.includes('1') &&
      env.panelEl.textContent.includes('详情中撤销处理'),
      'handled card leaves the waiting tab and increments the ended count');
    doc.querySelector('[data-filter="ended"]').click();
    ok(env.panelEl.textContent.includes('已手动处理') && env.panelEl.textContent.includes('登录失败') &&
      !doc.querySelector('[data-action="retry"]'), 'handled failures keep the original report without retry');
    doc.querySelector('[data-action="undo"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/a/runs/r/handle' && c.body.handled === false &&
      c.body.game_id === 'g2' && c.body.version === 5), 'undo is versioned');
    doc.querySelector('[data-filter="waiting"]').click();
    ok(doc.querySelectorAll('.task-card').length === 2 && doc.querySelector('[data-action="retry"]'), 'undo restores retry');
    backend.state.gameResolution = 'rerun';
    await tasks.refresh();
    doc.querySelector('[data-filter="ended"]').click();
    ok(env.panelEl.textContent.includes('已通过后续执行完成') && env.panelEl.textContent.includes('查看后续成功战报') &&
      env.panelEl.textContent.includes('登录失败') && env.panelEl.textContent.includes('补跑成功') && env.panelEl.textContent.includes('new-run') &&
      !doc.querySelector('[data-action]') && !doc.querySelector('script'), 'linked success keeps both reports and escapes logs');
    backend.state.gameResolution = null;
    await tasks.refresh();
    doc.querySelector('[data-filter="all"]').click();
    doc.querySelector('[data-stop="b"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/b/runs/s/stop' && c.method === 'POST'), 'stop bound to run');
    doc.querySelector('[data-expand="c"]').click();
    await flush();
    ok(!doc.querySelector('[data-action="retry"]'), 'unknown results cannot be retried');
    doc.querySelector('[data-action="missing"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/c/runs/t/review' && c.body.game_id === 'g4' &&
      c.body.succeeded === false && c.body.version === 5), 'review of a specific game is versioned');
    doc.querySelector('[data-toggle-plans]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/settings' && c.body.revision === 1 && c.body.enabled === false),
       'global switch requires the displayed version');
    ok(!doc.querySelector('[data-new-plan]') && !doc.querySelector('[data-action="missing"]') &&
      doc.querySelector('[data-stop="b"]'), 'disabled retains stop but removes new actions');
    doc.querySelector('[data-expand="a"]').click();
    await flush();
    ok(env.panelEl.textContent.includes('登录失败') && !doc.querySelector('[data-action="retry"]') &&
      !doc.querySelector('[data-action="handle"]'),
      'disabled retains history without retrying');
    doc.querySelector('[data-toggle-plans]').click();
    await flush();
    ok(backend.state.plans.enabled && doc.querySelector('[data-new-plan]'), 'switch reopens new plans');
    tasks.close();

    const dock = doc.createElement('aside');
    dock.id = 'planDock';
    doc.body.appendChild(dock);
    env.panelEl.dataset.panel = 'chat';
    const planner = P.tasks(ctx);
    await planner.onTask({ id: 'draft-id', action: 'draft' });
    ok(dock.textContent.includes('还缺第 1 步的资料'), 'draft makes missing files visible');
    ok(dock.textContent.includes('勿扰') && !dock.textContent.includes('暂不主动推送'), 'draft explains reminders');
    ok(dock.querySelector('[data-field="due_at"]').value === '2027-01-01T14:00' &&
       dock.querySelector('[data-field="utc_offset"]').value === '+08:00', 'draft shows concrete local time and zone');
    dock.querySelector('[data-field="target"]').value = 'work:cv.md';
    const literal = '计划 "A" <em>原文</em> &amp; 单引号\'';
    dock.querySelector('[data-field="goal"]').value = literal;
    dock.querySelector('[data-field="title"]').value = literal;
    dock.querySelector('[data-add]').click();
    dock.querySelector('[data-remove="1"]').click();
    ok(dock.querySelector('[data-field="goal"]').value === literal &&
      dock.querySelector('[data-jump="0"] b').textContent === '1 · ' + literal &&
      !dock.querySelector('em'), 'plan redraw preserves literal markup and entities through add/remove');
    dock.querySelector('[data-add]').click();
    const added = dock.querySelectorAll('[data-step]')[1];
    added.querySelector('[data-field="title"]').value = '模拟面试';
    added.querySelector('[data-field="criteria"]').value = '本人完成练习';
    dock.querySelector('[data-plan-do="save"]').click();
    await flush();
    const save = backend.calls.find(c => c.url === '/api/tasks/draft-id/save');
    ok(save.body.goal === literal && save.body.steps[0].title === literal, 'plan fields round-trip without HTML decoding');
    ok(save.body.steps.length === 2 && save.body.steps[0].target === 'work:cv.md' && !save.body.owner,
       'approval submits edited steps and selected file without owner');
    ok(dock.textContent.includes('模拟面试') && dock.textContent.includes('1/2'), 'chat card shows the next human step');
    dock.querySelector('[data-plan-do="show"]').click();
    ok(dock.textContent.includes('岗位要求') && !dock.querySelector('script'), 'task results escaped in expanded card');
    await planner.onTask({ id: 'plan-id', action: 'reschedule', version: 6, when: '2026-12-28T20:00' });
    dock.querySelector('[data-plan-do="defer"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/plan-id/reschedule' && c.body.version === 6 &&
       c.body.when === '2026-12-28T20:00' && !c.body.due_at), 'rescheduling preserves the deadline');
    await planner.onTask({ id: 'plan-id', action: 'refresh' });
    dock.querySelector('[data-plan-do="snooze"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/plan-id/snooze' && c.body.version === 6),
       'reminder offers a versioned 30 minute snooze');
    await planner.onTask({ id: 'plan-id', action: 'mute_today', version: 6 });
    ok(dock.textContent.includes('随简报跟进') && !backend.calls.some(c => c.url.endsWith('/mute_today')),
       'chat shows recent delivery and waits for confirmation');
    dock.querySelector('[data-plan-do="mute_today"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/plan-id/mute_today' && c.body.version === 6),
       'mute today is a distinct action');
    await planner.onTask({ id: 'plan-id', action: 'silence', version: 6 });
    dock.querySelector('[data-plan-do="silence"]').click();
    await flush();
    ok(backend.calls.some(c => c.url === '/api/tasks/plan-id/reschedule' && c.body.when === '' &&
       c.body.version === 6), 'stop reminders keeps the plan');
    await planner.onTask({ action: 'settings', enabled: false });
    ok(dock.hidden && !dock.textContent, 'switch clears other open chat cards');
    env.panelEl.dataset.panel = 'theater-chat';
    const beforeTheater = backend.calls.length;
    await planner.onTask({ id: 'plan-id', action: 'refresh' });
    ok(dock.hidden && beforeTheater === backend.calls.length, 'theater does not load companion task cards');
    planner.close();
    ok(dock.hidden && !dock.textContent, 'closing clears prior persona card');
    const pausedCard = doc.createElement('div');
    env.panelEl.appendChild(pausedCard);
    const cardView = P.planCards(ctx, async () => { throw new Error('暂时无法读取'); });
    const paused = { kind: 'personal', goal: '核对资料', status: 'paused', runs: [], events: [],
      steps: [{ title: '分析', tool: 'kb_read', status: 'needs_review' }] };
    await cardView.mount(pausedCard, paused, () => {});
    ok(pausedCard.querySelector('[data-plan-do="review"]') && !pausedCard.querySelector('[data-plan-do="resume"]'),
      'a paused interrupted analysis can be reviewed before resuming');
    paused.steps[0].status = 'pending';
    await cardView.mount(pausedCard, paused, () => {});
    pausedCard.querySelector('[data-plan-do="edit"]').click();
    await flush();
    ok(!cardView.editing(), 'failed option loading does not block future refreshes');

    // The chat bar must handle both queue events and existing worker events.
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features', 'message-render.js'), 'utf8'), env.sandbox);
    const bar = doc.createElement('div');
    bar.id = 'bgTaskBar';
    bar.hidden = true;
    const pill = doc.createElement('div');
    pill.className = 'bg-task-pill';
    bar.appendChild(pill);
    doc.body.appendChild(bar);
    const { handleBgTaskEvent } = env.win.VeyraFeatures.messageRender({ log: doc.createElement('div') });
    const task = { task_id: '42', status: 'running', title: '日常队列（游戏甲）' };
    handleBgTaskEvent({ action: 'start', task });
    ok(!bar.hidden && pill.querySelector('.bg-task-title').textContent === task.title,
      'queue start renders inside the task bar inner pill');
    handleBgTaskEvent({ action: 'update', task: { ...task, stage: '正在执行 1/1：游戏甲' } });
    ok(bar.querySelector('.bg-task-stage').textContent === '正在执行 1/1：游戏甲', 'queue updates chat bar stage');
    const originalFetch = env.sandbox.fetch;
    env.sandbox.fetch = async () => ({ ok: false, json: async () => ({ error: '暂时不可用' }) });
    bar.querySelector('.bg-task-stop').click();
    await flush();
    ok(!bar.classList.contains('is-leaving') && !bar.querySelector('.bg-task-stop').disabled,
      'failed stop without a task snapshot leaves the task visible and retryable');
    env.sandbox.fetch = originalFetch;
    bar.querySelector('.bg-task-stop').click();
    await flush();
    ok(backend.calls.some((c) => c.url === '/api/bg-tasks/42/stop' && c.method === 'POST'), 'chat bar stops queue by id');
    ok(bar.classList.contains('is-leaving'), 'stopped queue leaves chat bar');
    handleBgTaskEvent({ action: 'update', task: { ...task, task_id: '44', stopping: true } });
    ok(bar.querySelector('.bg-task-stop').disabled && !bar.hidden, 'stop request leaves bar visible until final event');
    handleBgTaskEvent({ action: 'stopped', task: { task_id: '44' } });
    handleBgTaskEvent({ action: 'started', task: { ...task, task_id: '43' } });
    handleBgTaskEvent({ action: 'progress', task: { ...task, task_id: '43', stage: '执行中' } });
    ok(bar.dataset.taskId === '43' && bar.querySelector('.bg-task-stage').textContent === '执行中', 'worker progress still renders');
    handleBgTaskEvent({ action: 'finished', task: { task_id: '43' } });
    ok(bar.classList.contains('is-leaving'), 'finished task leaves chat bar');
    const matchMedia = env.win.matchMedia;
    env.win.matchMedia = query => ({ matches: query.includes('reduced-motion') });
    handleBgTaskEvent({ action: 'started', task });
    handleBgTaskEvent({ action: 'finished', task });
    ok(bar.hidden && !bar.classList.contains('is-leaving') && !pill.textContent,
      'reduced motion dismisses the task bar immediately and clears the inner pill');
    env.win.matchMedia = matchMedia;

    // 服务重启后旧序号已失效，恢复快照期间到达的实时消息也不能被丢弃。
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, 'features', 'sse-client.js'), 'utf8'), env.sandbox);
    const deltas = [];
    const noop = () => {};
    const sse = env.win.VeyraFeatures.sseClient({
      clearStreamRow: noop, showTyping: noop, setActiveTurnLog: noop, setBusy: noop,
      refreshTurnActions: noop, appendStreamDelta: chunk => deltas.push(chunk),
      loadHistory: noop, refreshMeta: noop,
    });
    const delta = n => sse.handle({ type: 'delta', text: String(n), _seq: n });
    env.sandbox.fetch = async () => ({ ok: true, json: async () => ({ latest_seq: 0, busy: false }) });
    delta(400);
    await sse.restoreFromTurnState();
    delta(1);
    delta(1);
    ok(deltas.join() === '400,1', 'restart resets the cursor and still deduplicates frames');
    delta(401);
    sse.handle({ type: 'resync_required' });
    delta(2);
    await flush();
    delta(2);
    delta(3);
    ok(deltas.join() === '400,1,401,2,3', 'a delayed snapshot cannot rewind a live stream');
    env.sandbox.fetch = originalFetch;

    // 8. extensions panel: renders card & toggles enabled state
    const renderExtensions = P.extensions(ctx);
    await renderExtensions();
    await flush();
    const toggleBtn = doc.querySelector('#extList .ext-action button');
    ok(Boolean(toggleBtn), 'extensions renders toggle button');
    toggleBtn.click();
    await flush();
    ok(backend.calls.some((c) => c.url === '/api/extensions/toggle' && c.method === 'POST'), 'extensions click posts toggle');
    const savedExtensions = backend.state.extensions;
    backend.state.extensions = null;
    await renderExtensions();
    ok(doc.getElementById('extList').textContent.includes('暂时不可用'), 'malformed extension list reports a recoverable error');
    backend.state.extensions = savedExtensions;

    // 9. settings panel: renders cache stats & clears image cache
    const renderSettings = P.settings(ctx);
    await renderSettings();
    await flush();
    doc.getElementById('cacheClearImages').click();
    await flush();
    ok(
      backend.calls.some((c) => c.url === '/api/cache/clear' && c.body && c.body.kind === 'images'),
      'settings clear image button posts /api/cache/clear'
    );

    // 10. persona panel: edits persona text and saves
    const renderPersona = P.persona(ctx);
    await renderPersona();
    await flush();
    doc.getElementById('pText').value = '更新后的人设提示';
    doc.getElementById('pSave').click();
    await flush();
    ok(
      backend.calls.some((c) => c.url === '/api/persona' && c.method === 'POST' && c.body.text === '更新后的人设提示'),
      'persona save posts updated text'
    );

    // 11. memory panel: searches memory & opens note
    const memoryPanel = P.memory(ctx);
    await memoryPanel.render();
    await flush();
    doc.getElementById('mQ').value = '关键词';
    doc.getElementById('mGo').click();
    await flush();
    ok(
      backend.calls.some((c) => c.url.startsWith('/api/memory/search?q=')),
      'memory search button triggers /api/memory/search'
    );
    const advFold = doc.getElementById('mAdvFold');
    ok(advFold && !advFold.hasAttribute('open'), 'memory advanced settings folded by default');
    ok(Boolean(doc.getElementById('mEvery') && doc.getElementById('mPrevGo')), 'memory preview & threshold controls present');

    // 同一轮可拆成多个气泡，只有真实写入成功的条目才有入口。历史与实时共用跳转逻辑。
    const subtabs = doc.createElement('div');
    subtabs.id = 'panelSubtabs';
    doc.body.appendChild(subtabs);
    const log = doc.createElement('div');
    const chat = env.win.VeyraFeatures.messageRender({
      log, UIT: ctx.UIT, esc: ctx.esc, miniNode: () => doc.createElement('span'),
      getBusy: () => false, getPicking: () => false,
      openNote: note => memoryPanel.render(note),
    });
    const snapshot = text => ({ ok: true, json: async () => ({ items: [{ role: 'user', text }] }) });
    let deliver;
    env.sandbox.fetch = () => new Promise(resolve => { deliver = resolve; });
    const previousHistory = chat.loadHistory();
    env.sandbox.fetch = async () => snapshot('当前伙伴');
    await chat.loadHistory();
    deliver(snapshot('上个伙伴'));
    ok(!await previousHistory && log.textContent.includes('当前伙伴') && !log.textContent.includes('上个伙伴'),
      'late history cannot overwrite a newer conversation');
    env.sandbox.fetch = async () => ({ ok: false });
    ok(!await chat.loadHistory() && log.textContent.includes('当前伙伴'), 'failed refresh preserves chat');
    env.sandbox.fetch = async () => snapshot('旧消息');
    const staleHistory = chat.loadHistory();
    chat.emptyState();
    ok(!await staleHistory && !log.textContent, 'late history cannot undo a reset');
    env.sandbox.fetch = originalFetch;
    const midnight = new Date().setHours(0, 0, 0, 0) / 1000;
    const timeLabels = () => log.querySelectorAll('.chat-time').map(el => el.textContent);
    chat.renderHistoryItems([
      { id: 0, role: 'user', text: '旧消息' },
      { id: 1, role: 'event', text: '到点了', at: midnight - 60 },
      { id: 2, role: 'assistant', text: '第一段\n\n第二段', images: ['shot.png'], at: midnight },
      { id: 3, role: 'user', text: '继续', at: midnight + 240 },
      { id: 4, role: 'assistant', text: '好的', at: midnight + 480 },
    ]);
    ok(timeLabels().join('|') === '昨天 23:59|今天 00:00', 'group by adjacent messages and break at local midnight');
    ok(log.firstElementChild.dataset.id === '0' && log.querySelector('.sysnote').dataset.id === '1' &&
      log.querySelectorAll('.chat-time').every(el => el.dataset.id === undefined) &&
      log.querySelectorAll('.row').map(el => el.dataset.id).join() === '0,2,2,2,3,4',
      'legacy messages stay undated and time labels do not take message IDs');
    chat.addRow('user', '再聊聊', { at: midnight + 780 });
    chat.addRow('bot', '好呀', { at: midnight + 781 });
    ok(timeLabels().join('|') === '昨天 23:59|今天 00:00|今天 00:13', 'live messages resume history after five minutes');
    chat.renderHistoryItems([{ role: 'assistant', text: '还需要核对。', steps:
      ['pending', 'unknown', 'paused', 'error', 'done'].map(status => ({
        name: 'win_click', kind: 'desktop', status, label: '桌面操作', elapsed: 0.3,
      })),
    }]);
    ok(log.querySelectorAll('.proc-state').map(el => el.textContent).join() === '?,?,Ⅱ,✗,✓',
      'desktop actions only show completion when verified');
    chat.emptyState();
    const text = '模拟面试复盘 📝\n下次从知识库切块开始';
    const saved = { name: 'remember', kind: 'memory', status: 'done', detail_full: 'text: ' + text,
      summary: '【查询于 12-29 17:19:18】记到「随手记」里了：模拟面试复盘 📝 下次从知识库切块开始' };
    backend.state.jot = '# 随手记\n\n- 2026-12-28 10:00：' + text +
      '\n- 2026-12-29 17:19：' + text + '\n- 2026-12-29 18:00：另一条\n';
    chat.addRow('bot', '记好了。\n\n一起复盘吧。', { steps: [saved], actions: [['remember']] });
    const view = log.querySelector('.note-link');
    ok(timeLabels().length === 1 && /^今天 \d{2}:\d{2}$/.test(timeLabels()[0]), 'fresh chat dates a split reply once');
    const bubbles = log.querySelectorAll('.row');
    ok(log.querySelectorAll('.note-link').length === 1 && view.textContent === '查看笔记' &&
      bubbles.length === 2 && bubbles[1].contains(view), 'one shortcut under the last bubble');
    view.click();
    await flush();
    const editor = doc.getElementById('mNoteText');
    ok(!doc.getElementById('mPaneFiles').hidden && doc.getElementById('mTab-files').getAttribute('aria-selected') === 'true' &&
      doc.getElementById('mNoteName').value === '随手记', 'opens memory files and loads the saved note');
    ok(editor.selectionStart === backend.state.jot.lastIndexOf(text) &&
      editor.value.slice(editor.selectionStart, editor.selectionEnd) === text, 'timestamp locates exact multiline entry among duplicates');
    chat.renderHistoryItems([{ role: 'assistant', text: '记好了', steps: [
      { ...saved, status: 'error' }, { ...saved, name: 'search_notes' }, { ...saved, summary: '要记什么？' },
    ] }]);
    ok(!log.querySelector('.note-link'), 'no links on failed, empty or search operations');
    const longText = '资料'.repeat(500);
    chat.renderHistoryItems([{ role: 'assistant', text: '已保存', steps: [
      saved, { ...saved, detail_full: ('text: ' + longText).slice(0, 800), summary: '记到「随手记」里了：资料' },
    ] }]);
    const links = log.querySelectorAll('.note-link');
    ok(links.length === 2 && links[1].textContent === '查看笔记 2', 'history exposes separate links for multiple writes');
    backend.state.jot += '- 2026-12-29 18:02：' + longText + '\n';
    links[1].click();
    await flush();
    const longEditor = doc.getElementById('mNoteText');
    ok(longEditor.value.slice(longEditor.selectionStart, longEditor.selectionEnd) === longText, 'clipped arguments select the full note');
    backend.state.jot = '# 随手记\n- 2026-12-29 17:19：已替换\n';
    links[0].click();
    await flush();
    ok(doc.getElementById('mNoteStatus').textContent.includes('无法唯一定位'), 'edits do not select unrelated text');
    backend.state.jot = null;
    links[0].click();
    await flush();
    ok(doc.getElementById('mNoteStatus').textContent.includes('没有这个记忆文件'), 'missing file shows feedback');

    // 12. sessions panel: opens new session form & submits /api/sessions/new
    const renderSessions = P.sessions(ctx);
    const savedSessions = backend.state.sessions;
    backend.state.sessions = [];
    await renderSessions();
    ok(doc.getElementById('sList').textContent.includes('新建会话'), 'empty sessions explain the next step');
    backend.state.sessions = savedSessions;
    await renderSessions();
    await flush();
    doc.getElementById('sNew').click();
    ok(doc.getElementById('sNewBox').hidden === false, 'sessions new button reveals creation box');
    doc.getElementById('sNewName').value = '代码审查';
    doc.getElementById('sNewGo').click();
    await flush();
    ok(
      backend.calls.some((c) => c.url === '/api/sessions/new' && c.body && c.body.title === '代码审查'),
      'sessions create button posts /api/sessions/new'
    );

    console.log(`ok panels_dom: 13/13 panels, ${checks} assertions passed`);
  } finally {
    env.cleanupTimers();
  }
}

runAllPanelTests().catch((err) => {
  console.error(err);
  process.exit(1);
});
