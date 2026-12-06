'use strict';

// 手机返回键导航栈：先关侧边栏，再按面板历史回退。
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.join(__dirname, '..', 'web', 'static', 'features', 'mobile-back.js');
const sandbox = { window: { VeyraFeatures: {} } };
vm.runInNewContext(fs.readFileSync(SRC, 'utf8'), sandbox);

let railOpen = false;
let panel = 'chat';
let closes = 0;
const back = sandbox.window.VeyraFeatures.mobileBack({
  isRailOpen: () => railOpen,
  closeRail: () => { railOpen = false; closes += 1; },
  getPanel: () => panel,
  setPanel: (name) => { panel = name; },
});

// 对话首页：交给原生退到后台
assert.strictEqual(back.handle(), false);

// 侧边栏开着：只关侧边栏，面板不变
railOpen = true;
assert.strictEqual(back.handle(), true);
assert.strictEqual(railOpen, false);
assert.strictEqual(closes, 1);
assert.strictEqual(panel, 'chat');

// 「对话 → 习惯 → 开始」后按返回：先回习惯，再回对话
back.notePanel('habits');
panel = 'habits';
back.notePanel('start');
panel = 'start';
assert.strictEqual(back.handle(), true);
assert.strictEqual(panel, 'habits');
assert.strictEqual(back.handle(), true);
assert.strictEqual(panel, 'chat');
assert.strictEqual(back.handle(), false);

// 从「习惯」点开侧边栏再返回：仍留在习惯，不会跳连接页
panel = 'habits';
back.notePanel('habits', true);
railOpen = true;
assert.strictEqual(back.handle(), true);
assert.strictEqual(panel, 'habits');
assert.strictEqual(railOpen, false);

console.log('mobile_back ok');
