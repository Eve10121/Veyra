// P2.1 CharX (.charx ZIP) 与独立 Card V3 资源导入专项回归测试
'use strict';

const assert = require('node:assert/strict');
const zlib = require('node:zlib');

const charxParser = require('../web/static/theater/charx-parser.js');
const cardParser = require('../web/static/theater/png-card-parser.js');
const displayTransforms = require('../web/static/theater/display-transforms.js');

// 最小合法 1x1 PNG 字节（带完整签名与 IHDR/IDAT/IEND）
const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a8X8AAAAASUVORK5CYII=',
  'base64'
);
// 最小合法 GIF89a 文件头 + 填充
const TINY_GIF = Buffer.concat([Buffer.from('GIF89a'), Buffer.from([1, 0, 1, 0, 0, 0, 0, 0x3b])]);

/**
 * 极简 ZIP 构造器（支持 method=0 stored、method=8 deflate、故意篡改 declaredUncompressed 测炸弹）。
 */
function buildZip(entries) {
  const localParts = [];
  const cdParts = [];
  let offset = 0;

  for (const item of entries) {
    const nameBuf = Buffer.from(item.name, 'utf8');
    const rawBuf = Buffer.isBuffer(item.data) ? item.data : Buffer.from(String(item.data || ''), 'utf8');
    const method = item.method === 8 ? 8 : 0;
    const compBuf = method === 8 ? zlib.deflateRawSync(rawBuf) : rawBuf;
    const declaredUncomp = Number.isInteger(item.declaredUncompressed) ? item.declaredUncompressed : rawBuf.length;

    const lfh = Buffer.alloc(30);
    lfh.writeUInt32LE(0x04034b50, 0);
    lfh.writeUInt16LE(20, 4);
    lfh.writeUInt16LE(0, 6);
    lfh.writeUInt16LE(method, 8);
    lfh.writeUInt32LE(0, 14);
    lfh.writeUInt32LE(compBuf.length, 18);
    lfh.writeUInt32LE(declaredUncomp, 22);
    lfh.writeUInt16LE(nameBuf.length, 26);
    lfh.writeUInt16LE(0, 28);

    localParts.push(lfh, nameBuf, compBuf);

    const cdh = Buffer.alloc(46);
    cdh.writeUInt32LE(0x02014b50, 0);
    cdh.writeUInt16LE(20, 4);
    cdh.writeUInt16LE(20, 6);
    cdh.writeUInt16LE(0, 8);
    cdh.writeUInt16LE(method, 10);
    cdh.writeUInt32LE(0, 16);
    cdh.writeUInt32LE(compBuf.length, 20);
    cdh.writeUInt32LE(declaredUncomp, 24);
    cdh.writeUInt16LE(nameBuf.length, 28);
    cdh.writeUInt16LE(0, 30);
    cdh.writeUInt16LE(0, 32);
    cdh.writeUInt32LE(offset, 42);

    cdParts.push(cdh, nameBuf);
    offset += lfh.length + nameBuf.length + compBuf.length;
  }

  const cdBuf = Buffer.concat(cdParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, cdBuf, eocd]);
}

async function runTests() {
  let passed = 0;
  async function test(name, fn) {
    await fn();
    passed += 1;
    console.log(`  PASS: ${name}`);
  }

  await test('1. 正常 CharX 解包：正文、主头像、Deflate 图片、重名去重、缺失/外部/SVG 拒绝、未声明文件不解包', async () => {
    const cardJson = {
      spec: 'chara_card_v3',
      spec_version: '3.0',
      data: {
        name: '星野璃',
        description: '携带本地资源的 CharX 测试卡',
        first_mes: '欢迎！![开心](embeded://assets/emotions/happy.png) ![缺失](embedded://assets/missing.png)',
        assets: [
          { type: 'icon', name: 'main', uri: 'embeded://assets/icon/main.png', ext: 'png' },
          { type: 'emotion', name: 'happy', uri: 'embeded://assets/emotions/happy.png', ext: 'png' },
          { type: 'emotion', name: 'happy', uri: 'embedded://assets/emotions/happy2.gif', ext: 'gif' },
          { type: 'background', name: 'missing_bg', uri: 'embedded://assets/missing.png', ext: 'png' },
          { type: 'background', name: 'ext_bg', uri: 'https://example.com/bg.png', ext: 'png' },
          { type: 'icon', name: 'evil_svg', uri: 'embeded://assets/evil.png', ext: 'png' },
          { type: 'icon', name: 'default_icon', uri: 'ccdefault:', ext: 'png' },
        ],
      },
    };
    const zip = buildZip([
      { name: 'card.json', data: JSON.stringify(cardJson), method: 8 },
      { name: 'assets/icon/main.png', data: TINY_PNG, method: 8 },
      { name: 'assets/emotions/happy.png', data: TINY_PNG, method: 0 },
      { name: 'assets/emotions/happy2.gif', data: TINY_GIF, method: 8 },
      { name: 'assets/evil.png', data: '<svg onload=alert(1)></svg>', method: 0 },
      { name: 'assets/undeclared_secret.png', data: TINY_PNG, method: 0 },
    ]);

    const parsed = await charxParser.parseCharxCard(zip);
    assert.equal(parsed.spec, 'chara_card_v3');
    assert.equal(parsed.data.name, '星野璃');
    assert.ok(parsed.avatar_data_url.startsWith('data:image/png;base64,'), '主头像应从 icon:main 提取');
    assert.equal(parsed.card_assets.length, 3, '仅 3 个合法声明位图应被导入，未声明文件与伪造 SVG 必须排除');
    assert.equal(parsed.asset_report.missing.length, 1);
    assert.equal(parsed.asset_report.external.length, 1);
    assert.equal(parsed.asset_report.rejected.length, 1);
    assert.equal(parsed.asset_report.duplicates.length, 1);
    assert.equal(parsed.asset_report.duplicates[0].assignedName, 'happy_2');
    assert.equal(parsed.asset_report.defaults.length, 1);
    assert.equal(charxParser.resolveCardAssetUri(parsed, 'embeded://assets/undeclared_secret.png'), '');

    // 验证 Markdown 本地图片渲染与缺失资源占位
    const rendered = displayTransforms.applyDisplayTransforms(parsed.data.first_mes, { card: parsed });
    assert.ok(rendered.includes('<img class="th-card-asset-img" src="data:image/png;base64,'), '本地图片应渲染为安全 img');
    assert.ok(rendered.includes('th-asset-missing') && rendered.includes('缺失资源'), '缺失本地资源应显示友好占位');
    assert.ok(!rendered.includes('<svg'), '被拒的 SVG 不得进入渲染输出');
  });

  await test('2. 拒绝路径穿越、绝对路径与包内重复路径', async () => {
    const baseCard = JSON.stringify({ spec: 'chara_card_v3', spec_version: '3.0', data: { name: 'BadPath' } });

    const traversalZip = buildZip([
      { name: 'card.json', data: baseCard },
      { name: '../evil.png', data: TINY_PNG },
    ]);
    await assert.rejects(() => charxParser.parseCharxCard(traversalZip), /路径穿越/);

    const absZip = buildZip([
      { name: 'card.json', data: baseCard },
      { name: '/etc/passwd', data: 'root' },
    ]);
    await assert.rejects(() => charxParser.parseCharxCard(absZip), /越界绝对路径/);

    const winAbsZip = buildZip([
      { name: 'card.json', data: baseCard },
      { name: 'C:\\Windows\\win.ini', data: 'bad' },
    ]);
    await assert.rejects(() => charxParser.parseCharxCard(winAbsZip), /越界绝对路径/);

    const dupZip = buildZip([
      { name: 'card.json', data: baseCard },
      { name: 'assets/A.png', data: TINY_PNG },
      { name: 'assets/a.png', data: TINY_PNG },
    ]);
    await assert.rejects(() => charxParser.parseCharxCard(dupZip), /重复路径/);
  });

  await test('3. 防 ZIP 炸弹：超文件数、超声明解压体积、高压缩比、以及头部谎报真实解压超限', async () => {
    const baseCard = JSON.stringify({ spec: 'chara_card_v3', spec_version: '3.0', data: { name: 'Bomb' } });

    // 超文件数
    const manyEntries = [{ name: 'card.json', data: baseCard }];
    for (let i = 0; i < 6; i += 1) manyEntries.push({ name: `f_${i}.txt`, data: 'x' });
    const manyZip = buildZip(manyEntries);
    await assert.rejects(
      () => charxParser.parseCharxCard(manyZip, { limits: { maxEntryCount: 5 } }),
      /文件数超出上限/
    );

    // 真实高压缩比炸弹（2 MB 全 0 数据 deflate 后仅 ~2 KB，压缩比 > 900）
    const bombBuf = Buffer.alloc(2 * 1024 * 1024, 0);
    const ratioCard = JSON.stringify({
      spec: 'chara_card_v3',
      spec_version: '3.0',
      data: {
        name: 'RatioBomb',
        assets: [{ type: 'icon', name: 'main', uri: 'embeded://bomb.png' }],
      },
    });
    const ratioZip = buildZip([
      { name: 'card.json', data: ratioCard },
      { name: 'bomb.png', data: bombBuf, method: 8 },
    ]);
    await assert.rejects(() => charxParser.parseCharxCard(ratioZip), /疑似 ZIP 炸弹/);

    // 头部谎报 uncompressedSize=10，实际解压 120 KB 超过限额 64 KB
    const spoofZip = buildZip([
      { name: 'card.json', data: ratioCard },
      { name: 'bomb.png', data: Buffer.alloc(120 * 1024, 0x41), method: 8, declaredUncompressed: 10 },
    ]);
    await assert.rejects(
      () => charxParser.parseCharxCard(spoofZip, { limits: { maxSingleUncompressedBytes: 64 * 1024 } }),
      /超出安全上限/
    );
  });

  await test('4. 损坏包与缺少 card.json 给出明确错误', async () => {
    await assert.rejects(() => charxParser.parseCharxCard(Buffer.from('not a zip at all')), /ZIP/);
    const noCardZip = buildZip([{ name: 'readme.txt', data: 'hello' }]);
    await assert.rejects(() => charxParser.parseCharxCard(noCardZip), /缺少根目录 card\.json/);
    const badJsonZip = buildZip([{ name: 'card.json', data: '{broken json' }]);
    await assert.rejects(() => charxParser.parseCharxCard(badJsonZip), /card\.json 格式损坏/);
  });

  await test('5. 独立 V3 JSON 卡资源与 CharX 分开验收：接受安全 data URL，拒绝 SVG，标记缺失 embeded:// 与外部 URL', async () => {
    const v3Json = {
      spec: 'chara_card_v3',
      spec_version: '3.0',
      data: {
        name: '独立V3卡',
        description: '仅 JSON 导入',
        first_mes: '你好 ![头像](icon:main)',
        assets: [
          { type: 'icon', name: 'main', uri: `data:image/png;base64,${TINY_PNG.toString('base64')}`, ext: 'png' },
          { type: 'emotion', name: 'missing_local', uri: 'embeded://assets/only_in_zip.png', ext: 'png' },
          { type: 'background', name: 'remote', uri: 'https://cdn.example.com/bg.webp', ext: 'webp' },
          { type: 'icon', name: 'bad_svg', uri: 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=', ext: 'svg' },
        ],
      },
    };
    const base = cardParser.parseJsonCard(JSON.stringify(v3Json));
    const enriched = charxParser.extractV3CardAssets(base);
    assert.equal(enriched.asset_report.source, 'v3_json');
    assert.equal(enriched.card_assets.length, 1);
    assert.ok(enriched.avatar_data_url.startsWith('data:image/png;base64,'));
    assert.equal(enriched.asset_report.missing.length, 1);
    assert.equal(enriched.asset_report.external.length, 1);
    assert.equal(enriched.asset_report.rejected.length, 1);

    const rendered = displayTransforms.applyDisplayTransforms(enriched.data.first_mes, { card: enriched });
    assert.ok(rendered.includes('<img class="th-card-asset-img" src="data:image/png;base64,'));
  });

  await test('6. 内容指纹稳定性（用于重复导入检测）', async () => {
    const zip1 = buildZip([
      { name: 'card.json', data: JSON.stringify({ spec: 'chara_card_v3', spec_version: '3.0', data: { name: 'Dup' } }) },
    ]);
    const zip2 = Buffer.from(zip1);
    const p1 = await charxParser.parseCharxCard(zip1);
    const p2 = await charxParser.parseCharxCard(zip2);
    assert.equal(p1.import_meta.source_hash, p2.import_meta.source_hash);
    assert.ok(p1.import_meta.source_hash.length === 16);
  });

  console.log(`\nALL ${passed} CHARX & V3 ASSET TESTS PASSED`);
}

runTests().catch((err) => {
  console.error(err);
  process.exit(1);
});
