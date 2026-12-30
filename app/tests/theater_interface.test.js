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
  const window = { matchMedia: () => ctx.media };
  vm.runInNewContext(source, { window, ...ctx });
  return window.VeyraInterface;
};

test('联网索引覆盖现有页面，离线搜索集只含本机剧场', () => {
  const { findPages } = load();
  const live = findPages('', false, 'chat');
  assert.equal(new Set(live.map(p => p.id)).size, 18);
  assert.equal(findPages(' APPEArance ', false, 'chat')[0].id, 'appearance');
  assert.equal(findPages('模型连接', false, 'chat')[0].id, 'start');
  assert.equal(findPages('世界书', false, 'chat')[0].id, 'theater-lorebooks');
  assert.equal(findPages('剧场 预设', true, 'theater-chat')[0].id, 'theater-settings');
  assert.equal(findPages('语音', true, 'theater-chat').length, 0);
  assert.equal(findPages('<script>', false, 'chat').length, 0);
  const online = fs.readFileSync(path.join(base, '../../chat.html'), 'utf8');
  const offline = fs.readFileSync(path.join(mobile, 'index.html'), 'utf8');
  const tabs = Array.from(offline.matchAll(/data-tab="([^"]+)"/g), m => m[1]).sort();
  assert.deepEqual(Array.from(findPages('', true, 'theater-chat'), p => p.id).sort(), tabs);
  for (const html of [online, offline, fs.readFileSync(path.join(mobile, '../index.html'), 'utf8')]) {
    assert.doesNotMatch(html, /sceneToggle|localTheme|lakeside\.jpg|horizon\.svg|palette\.css/);
  }
  for (const file of ['interface.js', 'interface.css']) {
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

test('离线外观独立记忆明暗，设置面板重建后恢复选中状态', () => {
  let onChange;
  const saved = new Map();
  const buttons = ['system', 'light', 'dark'].map(choice => ({
    dataset: { choice }, setAttribute(k, v) { this[k] = v; },
  }));
  const pane = { querySelectorAll: () => buttons };
  const document = { documentElement: { dataset: {}, style: {} } };
  const api = load({
    document,
    media: { matches: true, addEventListener: (_, fn) => { onChange = fn; } },
    localStorage: { getItem: k => saved.get(k), setItem: (k, v) => saved.set(k, v) },
  });
  api.installLocalTheme()(pane);
  const root = document.documentElement.dataset;
  assert.equal(root.mode, 'dark');
  assert.equal(root.theme, undefined);
  buttons[1].onclick();
  assert.equal(root.mode, 'light');
  assert.equal(saved.get('veyra_offline_theme'), 'light');
  assert.equal(saved.has('veyra_offline_palette'), false);
  api.installLocalTheme()(pane);
  onChange();
  assert.equal(root.mode, 'light');
  assert.equal(buttons[1]['aria-pressed'], 'true');
  buttons[0].onclick();
  onChange();
  assert.equal(root.mode, 'dark');
  assert.equal(saved.get('veyra_offline_theme'), 'system');
});
