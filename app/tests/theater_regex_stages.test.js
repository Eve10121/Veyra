'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const rx = require('../web/static/theater/regex-renderer.js');
const source = rx.applySourceRegexScripts;
const prompt = rx.applyPromptRegexScripts;
const display = (text, rules, extra) => rx.applyRegexScripts(text, rules, { sourceApplied: true, ...extra });
const make = (suffix, extra) => Object.freeze({ findRegex: '/x/g', replaceString: `x${suffix}`, placement: [2], ...extra });

const thoughtRules = [
  make('', {findRegex:'/([\\s\\S]*)<\\/(think_?fox~?)>/', markdownOnly:true,
    replaceString:'<details><summary>思考</summary>$1</details>', maxDepth:2}),
  make('', {findRegex:'/([\\s\\S]*?)<\\/(think_?fox~?)>\\s*?/g', markdownOnly:true, minDepth:3, replaceString:''}),
  make('', {findRegex:'/([\\s\\S]*?)<\\/(think_?fox~?)>\\s*?/g', promptOnly:true, replaceString:''}),
];
const statusRule = make('', {findRegex:'<StatusPlaceHolderImpl/>',markdownOnly:true,replaceString:'<div>状态栏</div>'});

test('后置思考不会吞掉正文，近楼折叠、旧楼隐藏和模型历史都保留剧情',()=>{
  const rules = [...thoughtRules,statusRule];
  const story = '<content>桌上有一本书。</content>';
  const thought = '<think_fox~>内部记录</think_fox~>';
  const text = story+thought+'<StatusPlaceHolderImpl/>';
  const parts = rx.segmentMixedContent(display(text,rules));
  assert.deepEqual(parts.map(p=>p.type),['markdown','html','html']);
  assert.equal(parts[0].content,story);
  assert.match(parts[1].content,/内部记录/);
  assert.doesNotMatch(parts[1].content,/桌上/);
  assert.equal(parts[2].content,'<div>状态栏</div>');
  assert.equal(display(story+thought,rules,{depth:3}),story);
  assert.equal(prompt(story+thought,rules,{role:'assistant'}),story);
  assert.equal(prompt(thought+story,rules),story);
  assert.equal(prompt('开头'+thought+'中间'+thought+'结尾',rules),'开头中间结尾');
  assert.equal(prompt('未配对</think_fox~>结尾',rules),'结尾');
  assert.equal(prompt(story+thought,[{...thoughtRules[2],placement:[1]}],{role:'user'}),'');
  assert.equal(source(story+thought,[{...thoughtRules[2],promptOnly:false}]),'');
  assert.equal(display(story+thought,[make('',{findRegex:'/([\\s\\S]*)<\\/content>/',markdownOnly:true,replaceString:''})]),thought);
});

test('分隔符规则回填内联标签时正文仍走 Markdown，后续变量和状态栏规则各执行一次',()=>{
  const rules = [
    make('',{findRegex:'([\\s\\S]*)\\[OS\\]([\\s\\S]*)',replaceString:'$1[OS]$2\n',markdownOnly:true}),
    ...thoughtRules,
    make('',{findRegex:'/<UpdateVariable>(.*?)<\\/UpdateVariable>/s',markdownOnly:true,
      replaceString:'<details><summary>变量</summary>$1</details>'}),
    statusRule,
  ];
  const story = '<content>开门。[OS]<div class="note">纸条</div>关门。</content>';
  const text = '<think_fox~>内部记录</think_fox~>'+story+'<UpdateVariable>补丁</UpdateVariable><StatusPlaceHolderImpl/>';
  const parts = rx.segmentMixedContent(display(text,rules));
  assert.deepEqual(parts.map(p=>p.type),['html','markdown','html','html']);
  assert.equal(parts[1].content,story);
  assert.match(parts[2].content,/补丁/);
  assert.equal(parts[3].content,'<div>状态栏</div>');
  const {applyDisplayTransforms} = require('../web/static/theater/display-transforms');
  const plain = [];
  const output = rx.renderMessageWithRegex(text,{scripts:rules,renderMarkdown:md=>{
    plain.push(md);
    return applyDisplayTransforms(md);
  }});
  assert.deepEqual(plain,[story]);
  assert.match(output,/开门。.*纸条.*关门。/);
  assert.equal((output.match(/<iframe /g)||[]).length,3);
  const passthrough = make('',{findRegex:'/(.+)/',replaceString:'$1',markdownOnly:true});
  assert.deepEqual(rx.segmentMixedContent(display('<div>面板</div>',[passthrough])),[{type:'html',content:'<div>面板</div>'}]);
});

test('普通、展示、发送与双开规则按阶段执行，不污染原文或重复处理', () => {
  const rules = Object.freeze([make('S'), make('D', { markdownOnly: true }), make('P', { promptOnly: true }), make('B', { markdownOnly: true, promptOnly: true })]);
  const raw = 'x';
  const body = source(raw, rules);
  assert.equal(body, 'xS');
  assert.equal(display(body, rules), 'xBDS');
  assert.equal(prompt(body, rules), 'xBPS');
  assert.equal(rx.applyRegexScripts(raw, rules), 'xBDS');
  assert.equal(raw, 'x');
  assert.equal(source('{{char}}', [], { charName: 'Alex' }), '{{char}}');
});

test('位置显式覆盖角色，世界书、命令、推理互不混用', () => {
  const rules = [1,2,3,5,6].map(code => make(code, { placement: [String(code)] }));
  for (const placement of [1,2,3,5,6]) assert.equal(source('x', rules, { placement }), `x${placement}`);
  assert.equal(source('x', rules, { role: 'user' }), 'x1');
  assert.equal(source('x', rules), 'x2');
  assert.equal(source('x', make('!', { placement: [] })), 'x');
  assert.equal(source('x', make('!', { placement: [4] }), { placement: 3 }), 'x!');
  assert.equal(prompt('x', make('!', { placement: [5], promptOnly: true }), { placement: 5 }), 'x!');
});

test('旧 0 对齐酒馆迁移为展示和请求双开，不触发普通阶段', () => {
  const rule = make('!', { placement: [0] });
  assert.equal(source('x', rule), 'x');
  assert.equal(display('x', [rule], { role: 'user' }), 'x!');
  assert.equal(display('x', [rule], { placement: 0 }), 'x!');
  assert.equal(prompt('x', rule, { placement: 6 }), 'x!');
  assert.equal(prompt('x', make('!', { placement: [0,2] }), { role: 'user' }), 'x');
  assert.deepEqual(rule.placement, [0]);
});

test('手动编辑仅应用 runOnEdit，-1 不限制最大深度', () => {
  const rules = [make('a'),make('b',{ runOnEdit: true, minDepth: 1, maxDepth: -1 }),make('c',{ disabled: true, runOnEdit: true })];
  assert.equal(source('x', rules, { isEdit: true, depth: 0 }), 'x');
  assert.equal(source('x', rules, { isEdit: true, depth: 20 }), 'xb');
  assert.equal(source('x', rules, { depth: 20 }), 'xba');
});

test('查找宏模式 0 不展开，1 原样，2 仅转义宏值', () => {
  const run = (mode, text, context={ charName: 'A.B' }) => source(text, make('!', { substituteRegex: mode, findRegex: '/^({{char}})$/g', replaceString: '[$1]' }), context);
  assert.equal(run('0', '{{char}}'), '[A.B]');
  assert.equal(run(0, 'A.B'), 'A.B');
  assert.equal(run(1, 'AxB'), '[AxB]');
  assert.equal(run('2', 'AxB'), 'AxB');
  assert.equal(run(2, 'A.B'), '[A.B]');
  const special = '[]{}()/*?$|+\\\t\n';
  assert.equal(run(2, special, { charName: special }), `[${special}]`);
  const ctx = { substituteParams: s => s.replace('{{getvar::{{char}}}}', 'A+B') };
  assert.equal(source('A+B', make('', { findRegex: '/^{{getvar::{{char}}}}$/g', substituteRegex: 2 }), ctx), 'x');
});

test('所有捕获组都执行 trimStrings，宏与捕获内容中的 $ 不重复替换', () => {
  const rule = make('', { findRegex: '/(?<v>Alex\\$1)/g', replaceString: '{{match}}/$0/$1/$<v>', trimStrings: ['{{char}}'] });
  assert.equal(source('Alex$1', rule, { charName: 'Alex' }), '$1/$1/$1/$1');
});

test('普通 HTML 状态栏的渲染副本保留沙盒标记，原文和请求不带标记', () => {
  const rules = [make('', { replaceString: '<div>状态</div>' }), make('', { markdownOnly: true, findRegex: '/状态/g', replaceString: '破坏' })];
  const body = source('x', rules);
  assert.equal(body, '<div>状态</div>');
  assert.equal(prompt(body, rules), body);
  const marked = source('x', rules, { markHtml: true });
  assert.deepEqual(rx.segmentMixedContent(display(marked, rules)), [{ type: 'html', content: body }]);
  const html = rx.renderMessageWithRegex(marked, { scripts: rules, sourceApplied: true });
  assert.equal((html.match(/<iframe /g) || []).length, 1);
  assert.match(html, /sandbox="allow-scripts"/);
  assert.doesNotMatch(html, /破坏/);
});

test('链式多面板状态栏保留围栏外的 <StatusPlaceHolderImpl/>，后续面板全部按序渲染', () => {
  const rules = [
    make('', {
      markdownOnly: true,
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '\n\n```\n<head><style>.a{}</style></head><body><div>面板A</div><script>const s="```";</script></body>\n```\n\n<StatusPlaceHolderImpl/>',
    }),
    make('', {
      markdownOnly: true,
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '<StatusPlaceHolderImpl/>\n\n```\n<html><body><div>行为选项</div></body></html>\n```\n',
    }),
    make('', {
      markdownOnly: true,
      findRegex: '<StatusPlaceHolderImpl/>',
      replaceString: '```\n<head><style>.m{}</style></head><body><div>MVU主状态栏</div></body>\n```',
    }),
  ];
  const out = display('剧情正文\n\n<StatusPlaceHolderImpl/>', rules);
  const segs = rx.segmentMixedContent(out);
  const htmlSegs = segs.filter(s => s.type === 'html');
  assert.equal(htmlSegs.length, 3);
  assert.match(htmlSegs[0].content, /面板A/);
  assert.match(htmlSegs[1].content, /MVU主状态栏/);
  assert.match(htmlSegs[2].content, /行为选项/);
  for (const seg of htmlSegs) {
    assert.doesNotMatch(seg.content, /^\s*```/);
    assert.doesNotMatch(seg.content, /<StatusPlaceHolderImpl\/>/);
  }
});
