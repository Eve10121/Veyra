/* 前端纯函数的单测（node 直接跑，不需要浏览器、不需要依赖）
 *
 *   node app/tests/ui_utils.test.js
 *
 * 由 app/tests/test_ui_utils.py 代跑，所以这些断言也算进 Python 那套验收线。
 */
'use strict';

const UIT = require('../web/static/ui-utils.js');

let passed = 0;
const failures = [];

function check(name, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (ok) {
    passed += 1;
  } else {
    failures.push(`${name}\n    期望 ${JSON.stringify(expected)}\n    实际 ${JSON.stringify(actual)}`);
  }
}

// —— escapeHtml：属性/文本里最要紧的四个字符 ——
check('escape &', UIT.escapeHtml('a & b'), 'a &amp; b');
check('escape <>', UIT.escapeHtml('<script>x</script>'), '&lt;script&gt;x&lt;/script&gt;');
check('escape quote', UIT.escapeHtml('say "hi"'), 'say &quot;hi&quot;');
check('escape 不动中文', UIT.escapeHtml('她说：好'), '她说：好');
check('escape 单引号保持原样（沿用旧行为）', UIT.escapeHtml("it's"), "it's");
check('escape null 不炸', UIT.escapeHtml(null), 'null');

// —— fmtBytes ——
check('0 B', UIT.fmtBytes(0), '0 B');
check('1023 B', UIT.fmtBytes(1023), '1023 B');
check('1024 → 1.0 KB', UIT.fmtBytes(1024), '1.0 KB');
check('1536 → 1.5 KB', UIT.fmtBytes(1536), '1.5 KB');
check('1 MiB', UIT.fmtBytes(1048576), '1.0 MB');
check('1 GiB', UIT.fmtBytes(1073741824), '1.00 GB');
check('坏值当 0', UIT.fmtBytes('abc'), '0 B');

// —— fmtWhen：用本地时间构造时间戳，避免时区影响 ——
const at = (y, mo, d, h, mi) => new Date(y, mo, d, h, mi, 0).getTime() / 1000;
const now = new Date(2026, 10, 22, 18, 0, 0);   // 2026-11-22 18:00 本地

check('0 → 破折号', UIT.fmtWhen(0), '—');
check('今天', UIT.fmtWhen(at(2026, 10, 22, 9, 5), now), '今天 09:05');
check('昨天', UIT.fmtWhen(at(2026, 10, 21, 23, 59), now), '昨天 23:59');
check('今年其它日子', UIT.fmtWhen(at(2026, 2, 5, 10, 0), now), '3月5日 10:00');
check('跨年只给日期', UIT.fmtWhen(at(2025, 11, 1, 8, 30), now), '2025-12-01');
check('聊天跨年仍显示时分', UIT.fmtWhen(at(2025, 11, 1, 8, 30), now, true), '2025-12-01 08:30');
check('补零：9:5 → 09:05', UIT.fmtWhen(at(2026, 10, 22, 9, 5), now), '今天 09:05');

// —— i18nLookup：语言包命中 ——
const strings = { '对话': '会話', '设置': '設定' };
const patterns = [['^(\\d+) 条对话$', '{1} 件の会話']];

check('精确命中', UIT.i18nLookup(strings, patterns, '对话'), '会話');
check('首尾空白照样命中', UIT.i18nLookup(strings, patterns, '  对话  '), '会話');
check('没命中返回 null（调用方保持原文）', UIT.i18nLookup(strings, patterns, '不存在'), null);
check('空串返回 null', UIT.i18nLookup(strings, patterns, '   '), null);
check('null 返回 null', UIT.i18nLookup(strings, patterns, null), null);
check('正则命中', UIT.i18nLookup(strings, patterns, '3 条对话'), '3 件の会話');
check('正则不匹配返回 null', UIT.i18nLookup(strings, patterns, '3 个对话'), null);
check('坏正则跳过、不影响后面的',
  UIT.i18nLookup({}, [['([', 'x'], ['^(\\d+) 条$', '{1} 条']], '5 条'), '5 条');
check('坏 pattern 结构跳过', UIT.i18nLookup({}, [['only-one']], '对话'), null);
check('undefined 数据不炸', UIT.i18nLookup(undefined, undefined, '对话'), null);

// —— splitBubbles：和内核 split_messages 同一套规则（按单换行拆、最多 N 条）——
check('单句不拆', UIT.splitBubbles('一句话', 4), ['一句话']);
check('两行拆两条', UIT.splitBubbles('第一句\n第二句', 4), ['第一句', '第二句']);
check('空行不产生空气泡', UIT.splitBubbles('一\n\n二\n', 4), ['一', '二']);
check('CRLF 也认', UIT.splitBubbles('一\r\n二', 4), ['一', '二']);
check('超过上限并进最后一条',
  UIT.splitBubbles('a\nb\nc\nd\ne', 4), ['a', 'b', 'c', 'd e']);
check('上限 1 = 不拆', UIT.splitBubbles('a\nb', 1), ['a b']);
check('空白返回空数组', UIT.splitBubbles('  \n  ', 4), []);
check('换行夹空格照样拆', UIT.splitBubbles('  一  \n  二  ', 4), ['一', '二']);
// 多个占位符：{1}/{2} 都要替换（原来的实现会把 {1} 原样吐出来）
const multi = [['^(\\d+) 条对话 · 摘要 (\\d+) 字$', '{1} 件の会話 · 要約 {2} 文字']];
check('两个占位符都替换',
  UIT.i18nLookup({}, multi, '12 条对话 · 摘要 345 字'), '12 件の会話 · 要約 345 文字');
check('超出捕获组的占位符保持原样',
  UIT.i18nLookup({}, [['^(\\d+) 条$', '{1}/{9}']], '7 条'), '7/{9}');

// 自定义主色的十六进制输入（2026-11-28）
check('hex with #', UIT.normalizeHex('#4F6EF7'), '#4f6ef7');
check('hex without #', UIT.normalizeHex('4f6ef7'), '#4f6ef7');
check('hex short form', UIT.normalizeHex('#ABC'), '#aabbcc');
check('hex padded', UIT.normalizeHex('   #fff   '), '#ffffff');
check('hex wrong length', UIT.normalizeHex('#12345'), null);
check('hex not hex', UIT.normalizeHex('#gggggg'), null);
check('hex empty', UIT.normalizeHex(''), null);
check('hex null', UIT.normalizeHex(null), null);

// 聊天气泡（2026-11-28）：bubblePaint(style, color, stops, accent)
check('bubble accent -> null', UIT.bubblePaint('accent', '', '', '#4f6ef7'), null);
check('bubble solid', UIT.bubblePaint('solid', '#12ab34', '', '#4f6ef7'), '#12ab34');
check('bubble solid falls back to accent', UIT.bubblePaint('solid', '', '', '#4F6EF7'), '#4f6ef7');
check('bubble gradient auto', UIT.bubblePaint('gradient', '#808080', '', '#4f6ef7'),
  'linear-gradient(135deg, #808080 0%, #5c5c5c 100%)');
check('bubble gradient stops', UIT.bubblePaint('gradient', '', '#4f6ef7@0,#ff8a3d@100', ''),
  'linear-gradient(135deg, #4f6ef7 0%, #ff8a3d 100%)');
check('bubble gradient three stops',
  UIT.bubblePaint('gradient', '', '#000000@0,#ffffff@50,#ff0000@100', ''),
  'linear-gradient(135deg, #000000 0%, #ffffff 50%, #ff0000 100%)');
check('bubble nothing usable', UIT.bubblePaint('solid', '', '', ''), null);
check('mix hex half', UIT.mixHex('#ffffff', '#000000', 0.5), '#808080');

// 渐变站点
check('parse stops sorted', UIT.parseStops('#ff8a3d@100,#4f6ef7@0'),
  [{ c: '#4f6ef7', p: 0 }, { c: '#ff8a3d', p: 100 }]);
check('parse stops clamps', UIT.parseStops('#4f6ef7@150,#ff8a3d@0'),
  [{ c: '#ff8a3d', p: 0 }, { c: '#4f6ef7', p: 100 }]);
check('parse stops one is invalid', UIT.parseStops('#4f6ef7@0'), []);
check('parse stops junk is invalid', UIT.parseStops('red@0,blue@100'), []);
check('format stops', UIT.formatStops([{ c: '#4F6EF7', p: 0.4 }, { c: '#ff8a3d', p: 100 }]),
  '#4f6ef7@0,#ff8a3d@100');
check('gradient css', UIT.gradientCss([{ c: '#000000', p: 0 }, { c: '#ffffff', p: 50 }]),
  'linear-gradient(135deg, #000000 0%, #ffffff 50%)');
check('stop color at middle',
  UIT.stopColorAt([{ c: '#000000', p: 0 }, { c: '#ffffff', p: 100 }], 50), '#808080');
check('stop color beyond ends',
  UIT.stopColorAt([{ c: '#123456', p: 20 }, { c: '#abcdef', p: 80 }], 5), '#123456');

// 聊天背景（2026-11-28）
check('bg follow theme -> null', UIT.bgPaint('', '', '', '#4f6ef7'), null);
check('bg solid', UIT.bgPaint('solid', '#f6f7f9', '', ''), '#f6f7f9');
check('bg solid falls back to accent', UIT.bgPaint('solid', '', '', '#4F6EF7'), '#4f6ef7');
check('bg gradient stops', UIT.bgPaint('gradient', '', '#000000@0,#ffffff@100', ''),
  'linear-gradient(135deg, #000000 0%, #ffffff 100%)');
check('bg gradient without stops -> derived gradient',
  UIT.bgPaint('gradient', '#000000', '', ''),
  'linear-gradient(135deg, #000000 0%, #b8b8b8 100%)');

// 渐变角度（2026-11-28）
check('gradient css angle', UIT.gradientCss([{ c: '#000000', p: 0 }, { c: '#ffffff', p: 100 }], 45),
  'linear-gradient(45deg, #000000 0%, #ffffff 100%)');
check('bubble gradient angle', UIT.bubblePaint('gradient', '', '#000000@0,#ffffff@100', '', 90),
  'linear-gradient(90deg, #000000 0%, #ffffff 100%)');
check('bg gradient angle', UIT.bgPaint('gradient', '', '#000000@0,#ffffff@100', '', 180),
  'linear-gradient(180deg, #000000 0%, #ffffff 100%)');

// 气泡文字色：按底色挑黑白（2026-11-28）
check('ink on dark teal', UIT.readableInk('#0c7c72'), '#ffffff');
check('ink on pale cyan', UIT.readableInk('#81e4fd'), '#141821');
check('ink on black', UIT.readableInk('#000000'), '#ffffff');
check('ink on white', UIT.readableInk('#ffffff'), '#141821');
check('ink on junk', UIT.readableInk('nope'), null);

// —— 生物钟 isIdle（2026-11-29）：30 分钟阈值，边界和坏值都要稳 ——
const idleLimit = 30 * 60 * 1000;
check('刚动过不睡', UIT.isIdle(1000, 1000, idleLimit), false);
check('29 分 59 秒还在', UIT.isIdle(0, idleLimit - 1000, idleLimit), false);
check('正好 30 分钟算睡', UIT.isIdle(0, idleLimit, idleLimit), true);
check('超过 30 分钟算睡', UIT.isIdle(0, idleLimit * 2, idleLimit), true);
check('时钟回拨（last 在未来）不睡', UIT.isIdle(2000, 1000, idleLimit), false);
check('阈值给了 0 不睡', UIT.isIdle(0, idleLimit, 0), false);
check('NaN 不睡', UIT.isIdle('x', 1000, idleLimit), false);

// —— 夜间时段 isNightHour（2026-11-29）：22:00–06:00 跨零点 ——
check('22 点是夜间', UIT.isNightHour(22, 22, 6), true);
check('23 点是夜间', UIT.isNightHour(23, 22, 6), true);
check('凌晨 3 点是夜间', UIT.isNightHour(3, 22, 6), true);
check('6 点整结束', UIT.isNightHour(6, 22, 6), false);
check('中午不是夜间', UIT.isNightHour(12, 22, 6), false);
check('21:59 还没到', UIT.isNightHour(21, 22, 6), false);
check('不跨零点：20–22 里的 21 点', UIT.isNightHour(21, 20, 22), true);
check('不跨零点：22 点已经结束', UIT.isNightHour(22, 20, 22), false);
check('start === end 视为没有夜间', UIT.isNightHour(23, 22, 22), false);
check('小时越界不当夜间', UIT.isNightHour(24, 22, 6), false);
check('坏值不当夜间', UIT.isNightHour('x', 22, 6), false);

// groupBondItems
const emptyBond = UIT.groupBondItems(null);
check('空羁绊总数为0', emptyBond.total, 0);
check('空羁绊保留四槽顺序', emptyBond.groups.map((g) => g.slot), ['关系', '偏好', '约定', '进行中']);

const groupedBond = UIT.groupBondItems([
  { slot: '未知', text: '忽略' },
  { slot: '偏好', text: '   ' },
  { slot: '偏好', text: '普通偏好', pinned: false, retired: false },
  { slot: '偏好', text: '过期偏好', pinned: true, retired: true },
  { slot: '偏好', text: '钉住偏好', pinned: true, retired: false },
  { slot: '进行中', text: '准备旅行', pinned: false, retired: false },
  { slot: '关系', text: '叫你老板', pinned: true, retired: false },
]);
check('羁绊过滤无效项后总数', groupedBond.total, 5);
check('羁绊槽位顺序固定', groupedBond.groups.map((g) => g.slot), ['关系', '偏好', '约定', '进行中']);
check('偏好槽排序：钉住→普通→已过期', groupedBond.groups[1].items.map((x) => x.text), ['钉住偏好', '普通偏好', '过期偏好']);
check('已过期条目保留retired标记', groupedBond.groups[1].items[2].retired, true);
check('空槽约定数量为0', groupedBond.groups[2].items.length, 0);

// —— isNearBottom（2026-11-29）：手机键盘压矮视口后要不要重新贴底 ——
check('正好在底部', UIT.isNearBottom(1000, 800, 200, 140), true);
check('离底 139px 算贴着', UIT.isNearBottom(1000, 661, 200, 140), true);
check('离底 140px 不算', UIT.isNearBottom(1000, 660, 200, 140), false);
check('内容不够一屏', UIT.isNearBottom(100, 0, 300, 140), true);
check('坏值返回 false', UIT.isNearBottom('x', 0, 200, 140), false);
check('不给 slack 时默认 140', UIT.isNearBottom(1000, 661, 200), true);

// —— anchorScrollTop（2026-11-29）：键盘压矮窗口时把内容一起顶上去 ——
check('压矮 400 顶 400', UIT.anchorScrollTop(1000, 400, 5000), 1400);
check('回到顶部夹到 0', UIT.anchorScrollTop(100, 400, 5000), 500);
check('到顶后不越界', UIT.anchorScrollTop(0, 400, 300), 300);
check('键盘收起往回退', UIT.anchorScrollTop(1000, -400, 9000), 600);
check('退回也不低于 0', UIT.anchorScrollTop(100, -400, 9000), 0);
check('坏值归 0', UIT.anchorScrollTop('x', 100, 500), 0);

// —— cleanStreamPreview：流式打字预览剥掉情绪/工具标记及其半截前缀 ——
check('cleanStreamPreview 保留普通文本', UIT.cleanStreamPreview('你好呀'), '你好呀');
check('cleanStreamPreview 剥完整情绪标记', UIT.cleanStreamPreview('好呀！[[emotion:happy]]'), '好呀！');
check('cleanStreamPreview 剥末尾半截情绪标记', UIT.cleanStreamPreview('今天真开心[[emo'), '今天真开心');
check('cleanStreamPreview 剥末尾半截工具标记', UIT.cleanStreamPreview('我看看<｜DSML'), '我看看');

// —— hasRichMarkdown / renderMarkdown：流式未闭合代码块、块级格式与 XSS 防护 ——
check('普通闲聊不算富 Markdown', UIT.hasRichMarkdown('今天天气真好\n去散步吧'), false);
check('单条短横线不算富列表', UIT.hasRichMarkdown('- 好的'), false);
check('两条列表识别为富 Markdown', UIT.hasRichMarkdown('- 第一项\n- 第二项'), true);
check('围栏代码块识别为富 Markdown', UIT.hasRichMarkdown('看这段：\n```python\nprint(1)'), true);
check('未闭合流式代码块仍渲染复制头', UIT.renderMarkdown('示例：\n```py\nx = 1 + 2', { streaming: true }).includes('<pre class="md-code"><code>x = 1 + 2</code></pre>'), true);
check('闭合代码块包含语言标签与复制按钮', UIT.renderMarkdown('```js\nalert("<x>")\n```').includes('<span class="md-lang">js</span><button type="button" class="md-copy">复制</button>'), true);
check('脚本标签必须转义不执行', UIT.renderMarkdown('<script>alert(1)</script>').includes('<script>'), false);
check('javascript 伪链接必须被拒绝', UIT.renderMarkdown('[点我](javascript:alert(1))').includes('href="javascript:'), false);
check('安全 https 外链保留 target=_blank', UIT.renderMarkdown('[官网](https://example.com/a?x=1)').includes('href="https://example.com/a?x=1" target="_blank"'), true);
check('标题与引用渲染', UIT.renderMarkdown('## 小节\n> 提示内容').includes('<div class="md-h md-h2">小节</div><blockquote class="md-quote">提示内容</blockquote>'), true);

if (failures.length) {
  console.error(`FAIL ${failures.length}/${passed + failures.length}`);
  for (const item of failures) {
    console.error('  - ' + item);
  }
  process.exit(1);
}
console.log(`ok   ui-utils：${passed} 条断言全过`);
