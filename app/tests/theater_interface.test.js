// 共享导航与离线外观可以不启动后端独立验证。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const base = path.resolve(__dirname, '../web/static/theater');
const mobile = path.resolve(__dirname, '../../mobile/www/theater');
const source = fs.readFileSync(path.join(base, 'interface.js'), 'utf8');
const load = (ctx = {}) => {
  const window = { matchMedia: () => ctx.media, addEventListener: ctx.listen };
  vm.runInNewContext(source, { window, ...ctx });
  return window.VeyraInterface;
};

test('联网索引覆盖现有页面，离线入口只保留四个剧场标签页', () => {
  const { findPages } = load();
  const live = findPages('', 'chat');
  assert.equal(new Set(live.map(p => p.id)).size, 18);
  assert.equal(findPages(' APPEArance ', 'chat')[0].id, 'appearance');
  assert.equal(findPages('模型连接', 'chat')[0].id, 'start');
  assert.equal(findPages('世界书', 'chat')[0].id, 'theater-lorebooks');
  assert.equal(findPages('剧场 预设', 'theater-chat')[0].id, 'theater-settings');
  assert.equal(findPages('<script>', 'chat').length, 0);
  const online = fs.readFileSync(path.join(base, '../../chat.html'), 'utf8');
  const offline = fs.readFileSync(path.join(mobile, 'index.html'), 'utf8');
  const tabs = Array.from(offline.matchAll(/data-tab="([^"]+)"/g), m => m[1]);
  assert.deepEqual(tabs, ['theater-chat', 'theater-cards', 'theater-lorebooks', 'theater-settings']);
  for (const html of [online, offline, fs.readFileSync(path.join(mobile, '../index.html'), 'utf8')]) {
    assert.doesNotMatch(html, /sceneToggle|localTheme|lakeside\.jpg|horizon\.svg|palette\.css/);
  }
  for (const file of ['interface.js', 'interface.css', 'theater.css']) {
    if (/\.(js|css)$/.test(file)) {
      assert.ok(online.includes('/static/theater/' + file));
      assert.ok(offline.includes('./' + file));
    }
    const content = fs.readFileSync(path.join(base, file));
    assert.doesNotMatch(content.toString(), /veyra_lakeside|lakeside\.jpg|horizon\.svg/);
    if (fs.existsSync(path.join(mobile, 'theater-ui.js'))) {
      assert.deepEqual(fs.readFileSync(path.join(mobile, file)), content, '请先同步离线资源 ' + file);
    }
  }
});

test('两个入口使用本地组件包，离线副本包含相同的代码与版权说明', () => {
  const bundle = 'vendor/veyra-controls.min.js';
  const notices = 'vendor/veyra-controls.LICENSE.txt';
  for (const [page, prefix] of [[path.join(base, '../../chat.html'), '/static/theater/'], [path.join(mobile, 'index.html'), './']]) {
    const html = fs.readFileSync(page, 'utf8');
    assert.ok(html.includes('<script defer src="' + prefix + bundle + '"></script>'));
  }
  if (!fs.existsSync(path.join(base, bundle))) return; // 未构建时保留原生入口。
  const licenses = fs.readFileSync(path.join(base, notices), 'utf8');
  for (const library of ['Magic UI', '@radix-ui/react-toolbar', '@radix-ui/react-tooltip', '@radix-ui/react-dialog']) {
    assert.ok(licenses.includes(library), library);
  }
  if (fs.existsSync(path.join(mobile, 'theater-ui.js'))) {
    for (const file of [bundle, notices]) {
      assert.ok(fs.readFileSync(path.join(base, file)).equals(fs.readFileSync(path.join(mobile, file))), file);
    }
  }
});

test('离线剧场使用单行顶栏，模式切换收入菜单且不再渲染本机徽章和搜索入口', () => {
  const html = fs.readFileSync(path.join(mobile, 'index.html'), 'utf8');
  const interfaceCss = fs.readFileSync(path.join(base, 'interface.css'), 'utf8');
  const ui = fs.readFileSync(path.join(base, 'theater-ui.js'), 'utf8');
  assert.equal((html.match(/class="th-offline-menu"/g) || []).length, 1);
  for (const removed of ['id="quickOpen"', 'id="btnCompanion"', 'id="mTheater"', 'class="m-header"', 'class="m-mode-pill"', 'class="m-badge"', 'quick-open']) {
    assert.ok(!html.includes(removed), '离线剧场不应再包含 ' + removed);
  }
  assert.match(html, /id="offlineHeaderHost"/);
  assert.match(html, /id="offlineModeMenu"/);
  assert.match(html, /当前：本机离线/);
  assert.match(html, /id="offlineGoCompanion"/);
  assert.match(html, /电脑在线时切回伙伴；离线时前往连接页/);
  assert.match(ui, /offlineHeaderHost/);
  assert.match(ui, /class="th-offline-menu"/);
  assert.ok(!/\.m-header\b|\.m-badge\b|\.m-mode-pill\b/.test(interfaceCss));
});

test('离线配色与桌面色相一致，连接页和离线剧场在首屏绘制前加载同一套外观', () => {
  const css = fs.readFileSync(path.join(base, 'offline-theme.css'), 'utf8');
  const desktop = fs.readFileSync(path.join(base, '../styles/themes.css'), 'utf8');
  const hues = text => Array.from(text.matchAll(/:root\[data-theme="(\w+)"\][^{]*\{\s*--tint: (#[\da-f]+);\s*--accent: (#[\da-f]+);/g), m => m.slice(1));
  assert.equal(hues(css).length, 7);
  assert.deepEqual(hues(css), hues(desktop));
  for (const file of ['index.html', '../index.html']) {
    const head = fs.readFileSync(path.join(mobile, file), 'utf8').split('</head>')[0];
    assert.match(head, /name="theme-color"/);
    assert.match(head, /offline-theme\.css[^]*interface\.js[^]*VeyraInterface\.installLocalTheme\(\)/);
  }
  if (fs.existsSync(path.join(mobile, 'theater-ui.js'))) {
    assert.equal(fs.readFileSync(path.join(mobile, 'offline-theme.css'), 'utf8'), css);
  }
});

test('在线和离线剧场共用浅染色用户气泡，明暗模式均沿用正文色', () => {
  const css = fs.readFileSync(path.join(base, 'theater.css'), 'utf8');
  const bubble = css.match(/^\.th-row\.is-user > \.th-bubble\s*\{([^}]+)\}/m)[1];
  const dark = css.match(/:root\[data-mode="dark"\] \.th-row\.is-user > \.th-bubble\s*\{([^}]+)\}/)[1];
  assert.ok(bubble.includes('background: color-mix(in srgb, var(--accent) 14%, var(--card-bg))'));
  assert.ok(bubble.includes('border: 1px solid color-mix(in srgb, var(--accent) 24%, transparent)'));
  assert.ok(dark.includes('background: color-mix(in srgb, var(--accent) 20%, var(--card-bg))'));
  assert.ok(dark.includes('border-color: color-mix(in srgb, var(--accent) 30%, transparent)'));
  assert.match(bubble, /color:\s*var\(--text\)/);
  assert.match(bubble, /box-shadow:\s*none/);
  assert.doesNotMatch(bubble + dark, /--accent-fill|--on-accent/);
});

function startAppearance(saved) {
  const root = { dataset: {}, style: {} };
  const meta = {};
  const events = {};
  const listen = (type, fn) => { events[type] = fn; };
  const media = { matches: true, addEventListener: listen };
  const document = { documentElement: root, querySelector: () => meta, getElementById: () => null };
  const bind = load({
    document, media, listen,
    getComputedStyle: () => ({ backgroundColor: root.dataset.theme + '-' + root.dataset.mode }),
    localStorage: { getItem: k => saved.get(k), setItem: (k, v) => saved.set(k, v) },
  }).installLocalTheme();
  function mount() {
    const groups = { '.appearance-mode': {}, '.offline-themes': {} };
    const buttons = {};
    const pane = {
      querySelector: selector => groups[selector],
      querySelectorAll(selector) {
        const key = selector.includes('choice') ? 'choice' : 'palette';
        const html = groups[key === 'choice' ? '.appearance-mode' : '.offline-themes'].innerHTML;
        return Array.from(html.matchAll(/<button type="button" data-\w+="(\w+)"/g), ([, id]) =>
          buttons[id] ??= { dataset: { [key]: id }, setAttribute(k, v) { this[k] = v; } });
      },
    };
    bind(pane);
    return { buttons, select: id => pane.onclick({ target: { closest: () => buttons[id] } }) };
  }
  return { root, meta, media, events, mount };
}

test('主题与明暗独立保存，重建控件、重启和系统切换时保持一致', () => {
  const saved = new Map();
  const { root, media, meta, events, mount } = startAppearance(saved);
  assert.deepEqual(root.dataset, { theme: 'studio', mode: 'dark' });
  const { select, buttons } = mount();
  assert.equal(buttons.system['aria-pressed'], 'true');
  assert.equal(buttons.studio['aria-pressed'], 'true');
  for (const id of ['studio', 'original', 'canopy', 'current', 'hearth', 'orchid', 'classic']) {
    select(id);
    assert.equal(meta.content, id + '-dark');
    assert.equal(saved.get('veyra_offline_theme'), id);
  }
  select('light');
  events.change();
  assert.equal(root.style.colorScheme, 'light');
  assert.equal(saved.get('veyra_offline_mode'), 'light');
  assert.equal(mount().buttons.classic['aria-pressed'], 'true');
  assert.equal(startAppearance(saved).mount().buttons.light['aria-pressed'], 'true');
  select('system');
  assert.equal(meta.content, 'classic-dark');
  media.matches = false;
  events.change();
  assert.equal(meta.content, 'classic-light');
  saved.set('veyra_offline_theme', 'current');
  events.pageshow({ persisted: true });
  assert.equal(meta.content, 'current-light');
});

test('迁移旧版明暗键，存储损坏或不可用时仍能切换', () => {
  for (const mode of ['light', 'dark', 'system']) {
    const saved = new Map([['veyra_offline_theme', mode]]);
    const { root, mount } = startAppearance(saved);
    assert.equal(saved.get('veyra_offline_theme'), 'studio');
    assert.equal(saved.get('veyra_offline_mode'), mode);
    assert.equal(mount().buttons[mode]['aria-pressed'], 'true');
    assert.equal(root.dataset.mode, mode === 'light' ? 'light' : 'dark');
  }
  for (const storage of [new Map([['veyra_offline_theme', 'unknown'], ['veyra_offline_mode', '?']]), null]) {
    const { root, mount } = startAppearance(storage);
    assert.deepEqual(root.dataset, { theme: 'studio', mode: 'dark' });
    const { select } = mount();
    select('light');
    select('orchid');
    assert.deepEqual(root.dataset, { theme: 'orchid', mode: 'light' });
  }
});
