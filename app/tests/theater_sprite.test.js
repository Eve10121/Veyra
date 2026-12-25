'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const spriteEngine = require('../web/static/theater/sprite-engine.js');
const stscript = require('../web/static/theater/stscript-engine.js');

const SAFE_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';

test('extractCardSprites 提取角色卡自带表情并过滤不安全资源', () => {
  const card = {
    card_assets: [
      { key: 'icon:main', type: 'icon', name: 'main', data_url: SAFE_PNG },
      { key: 'background:bg1', type: 'background', name: 'bg1', data_url: SAFE_PNG },
      { key: 'emotion:happy', type: 'emotion', name: 'happy', data_url: SAFE_PNG },
      { key: 'emotion:neutral', type: 'emotion', name: 'neutral', data_url: SAFE_PNG },
      { key: 'sprite:shy', type: 'sprite', name: 'shy', data_url: SAFE_PNG },
      { key: 'emotion:bad_svg', type: 'emotion', name: 'evil', data_url: 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=' },
      { key: 'emotion:ext', type: 'emotion', name: 'ext', data_url: 'https://evil.example/a.png' },
    ],
  };
  const sprites = spriteEngine.extractCardSprites(card);
  assert.equal(sprites.length, 3);
  assert.deepEqual(sprites.map((s) => s.name), ['happy', 'neutral', 'shy']);
  assert.equal(spriteEngine.getDefaultSprite(sprites).name, 'neutral');
});

test('extractCardSprites 支持路径推断与通用非头像资源回落', () => {
  const inferredCard = {
    card_assets: [
      { key: 'icon:main', type: 'icon', name: 'main', data_url: SAFE_PNG },
      { key: 'x-risu-asset:a', type: 'x-risu-asset', name: 'a', zip_path: 'assets/emotions/smile.png', data_url: SAFE_PNG },
      { key: 'misc:angry', type: 'misc', name: 'char_angry_01', data_url: SAFE_PNG },
    ],
  };
  const sprites = spriteEngine.extractCardSprites(inferredCard);
  assert.equal(sprites.length, 2);
  assert.equal(sprites[0].name, 'a');
  assert.equal(sprites[1].name, 'char_angry_01');
});

test('matchSpriteByName 支持精确匹配与中英文表情别名互通', () => {
  const sprites = spriteEngine.extractCardSprites({
    card_assets: [
      { key: 'emotion:neutral', type: 'emotion', name: 'neutral', data_url: SAFE_PNG },
      { key: 'emotion:happy', type: 'emotion', name: 'happy', data_url: SAFE_PNG },
      { key: 'emotion:shy', type: 'emotion', name: 'shy', data_url: SAFE_PNG },
      { key: 'emotion:angry', type: 'emotion', name: 'angry', data_url: SAFE_PNG },
    ],
  });
  assert.equal(spriteEngine.matchSpriteByName(sprites, 'HAPPY').name, 'happy');
  assert.equal(spriteEngine.matchSpriteByName(sprites, '开心').name, 'happy');
  assert.equal(spriteEngine.matchSpriteByName(sprites, '害羞').name, 'shy');
  assert.equal(spriteEngine.matchSpriteByName(sprites, 'blush').name, 'shy');
  assert.equal(spriteEngine.matchSpriteByName(sprites, '生气').name, 'angry');
  assert.equal(spriteEngine.matchSpriteByName(sprites, '不存在的表情'), null);
});

test('detectExpressionFromText 优先识别显式标签并取最后一次切换', () => {
  const sprites = spriteEngine.extractCardSprites({
    card_assets: [
      { key: 'emotion:neutral', type: 'emotion', name: 'neutral', data_url: SAFE_PNG },
      { key: 'emotion:happy', type: 'emotion', name: 'happy', data_url: SAFE_PNG },
      { key: 'emotion:shy', type: 'emotion', name: 'shy', data_url: SAFE_PNG },
      { key: 'emotion:angry', type: 'emotion', name: 'angry', data_url: SAFE_PNG },
    ],
  });

  const multi = '[expression: happy] 她先是笑了笑，随后又有些不好意思。[表情: 害羞]';
  assert.equal(spriteEngine.detectExpressionFromText(multi, sprites).name, 'shy');

  const xmlTag = '她哼了一声 <emotion>angry</emotion>';
  assert.equal(spriteEngine.detectExpressionFromText(xmlTag, sprites).name, 'angry');

  const imgMacro = '欢迎回来 {{img::happy}}';
  assert.equal(spriteEngine.detectExpressionFromText(imgMacro, sprites).name, 'happy');

  const bracket = '【害羞】别这样看着我啦。';
  assert.equal(spriteEngine.detectExpressionFromText(bracket, sprites).name, 'shy');

  const cueOnly = '她低下头，脸颊泛红，小声嘟囔了一句。';
  assert.equal(spriteEngine.detectExpressionFromText(cueOnly, sprites).name, 'shy');
});

test('STscript 支持 /sprite 与 /expression 命令并透传回调', async () => {
  const seen = [];
  const res1 = await stscript.execute('/sprite shy', {
    onSprite: (name) => {
      seen.push(name);
      return `ok:${name}`;
    },
  });
  assert.equal(res1.ok, true);
  assert.equal(res1.pipe, 'ok:shy');

  const res2 = await stscript.execute('/pass 开心 | /expression', {
    onSprite: (name) => {
      seen.push(name);
      return name;
    },
  });
  assert.equal(res2.ok, true);
  assert.equal(res2.pipe, '开心');
  assert.deepEqual(seen, ['shy', '开心']);
});

test('PC 与手机离线端已同步加载 sprite-engine.js 与立绘脚本', () => {
  const rootDir = path.resolve(__dirname, '..', '..');
  const pcHtml = fs.readFileSync(path.join(rootDir, 'app', 'web', 'chat.html'), 'utf8');
  const mobHtml = fs.readFileSync(path.join(rootDir, 'mobile', 'www', 'theater', 'index.html'), 'utf8');
  assert.ok(pcHtml.includes('/static/theater/sprite-engine.js'));
  assert.ok(mobHtml.includes('./sprite-engine.js'));

  const syncFiles = [
    'sprite-engine.js',
    'stscript-engine.js',
    'st-compat-shim.js',
    'theater-ui.js',
    'theater.css',
  ];
  for (const name of syncFiles) {
    const a = fs.readFileSync(path.join(rootDir, 'app', 'web', 'static', 'theater', name), 'utf8');
    const b = fs.readFileSync(path.join(rootDir, 'mobile', 'www', 'theater', name), 'utf8');
    assert.equal(a, b, `PC 与手机端 ${name} 必须保持一致`);
  }
});
