'use strict';
const assert = require('node:assert/strict');
const { createRuntime } = require('../web/static/theater/macro-engine.js');
assert.equal(globalThis.VeyraTheater.macros.createRuntime, createRuntime);
const vars = Object.freeze({
  charName: '百合', userName: '旅人', personaDescription: '访客', lastMessageId: 2,
  lastUserMessage: '你怎么想的', lastCharMessage: '好', lastMessage: '你好',
  model: 'test', maxPrompt: 512, now: new Date(2025, 0, 2, 9, 7, 3),
  cardData: { description: '{{char}}的家', personality: '内向', scenario: '雨', system_prompt: '规则',
    post_history_instructions: '后置', mes_example: '{{user}}: Hi' },
  macroVars: Object.freeze({ x: 1 }), globalMacroVars: Object.freeze({ x: 10 }),
  messageVariables: { stat_data: { money: 0 }, x: 3 }, random: () => 0,
  outlets: { town: ['one','two'] }, extensions: { join: (...args) => args.join('|') },
});
const rt = createRuntime(vars);
const run = rt.expand;
assert.equal(run('{{// 这是注释}}\n  {{trim}} 前言：{{lastUserMessage}}'), '前言：你怎么想的');
assert.equal(run('{{setvar::m::42}}{{incvar::m}}|{{getvar::m}}/{{setglobalvar::g::ok}}{{getglobalvar::g}}/{{pick::a::b}}/{{roll::1d1}}'), '43|43/ok/a/1');
assert.equal(run('{{getvar::stat_data.money}}/{{get_message_variable::/stat_data/money}}'), '0/0');
assert.equal(run('{{format_message_variable::stat_data}}'), '{\n  "money": 0\n}');
assert.equal(run('{{incvar::x}},{{decglobalvar::x}}|{{getvar::x}}/{{getglobalvar::x}}/{{get_message_variable::x}}'), '2,9|2/9/3');
assert.equal(createRuntime(vars).expand('{{getvar::x}}/{{getglobalvar::x}}/{{getvar::m}}'), '1/10/');
assert.equal(run('{{addvar::x::3}}{{getvar::x}}{{addglobalvar::x::2}}{{getglobalvar::x}}'), '511');
assert.equal(run('{{setvar::key::city}}{{setvar::{{getvar::key}}::{{char}}}}{{addvar::city::镇}}{{getvar::city}}'), '百合镇');
assert.equal(run('{{description}}|{{personality}}|{{scenario}}|{{charPrompt}}|{{charInstruction}}|{{mesExamples}}|{{mesExamplesRaw}}'), '百合的家|内向|雨|规则|后置|旅人: Hi|{{user}}: Hi');
assert.equal(run('<BOT>/<USER>/<bot>/<user>/<char>/<CHAR>/<<user>>/{{persona}}/{{lastMessageId}}/{{lastMessage}}/{{lastCharMessage}}/{{model}}/{{maxPrompt}}'), '百合/旅人/百合/旅人/百合/百合/<旅人>/访客/2/你好/好/test/512');
assert.equal(run('{{if {{getvar::x}}}}A{{if::false}}B{{else}}C{{/if}}{{else}}{{setvar::x::bad}}{{/if}}{{getvar::x}}'), 'AC5');
assert.equal(run('{{if::0::{{setvar::x::oops}}::{{getvar::x}}}}'), '5');
assert.equal(run('{{// {{incvar::x}} }}{{getvar::x}}'), '5');
assert.equal(run('{{outlet::town}}/{{join::{{char}}::{{user}}}}'), 'one\ntwo/百合|旅人');
assert.equal(run(String.raw`\{{char}} {{join::one\::two::three}}`), '{{char}} one::two|three');
assert.equal(run('{{isodate}} {{isotime}}'), '2025-01-02 09:07');
assert.equal(run('{{roll::2d6+1}}/{{random::a::b}}'), '3/a');
assert.equal(createRuntime({ random: () => 0.999 }).expand('{{roll 2d6-1}}/{{random::a::b}}'), '11/b');
assert.equal(run('{{ if ::false }}{{incvar::x}}{{ else }}{{ getvar :: x }}{{ /if }}'), '5');
let draws = 0;
const stable = createRuntime({ random: () => (draws++ % 2) * 0.99 });
assert.equal(stable.expand('{{pick::a::b}}{{pick::a::b}}{{random::a::b}}'), 'aab');
assert.equal(stable.expand('{{if false}}{{roll::2d6}}{{else}}ok{{/if}}'), 'ok');
assert.equal(draws, 2);
assert.deepEqual(rt.diagnostics, []);
assert.equal(run('{{missing::{{incvar::x}}}}{{getvar::x}}'), '{{missing::{{incvar::x}}}}5');
assert(rt.diagnostics.some(d => d.includes('missing')));
assert.equal(run('{{if false}}{{incvar::x}}'), '{{if false}}{{incvar::x}}');
assert.equal(run('{{getvar::x}}'), '5');
assert.equal(run('{{getvar::constructor}}'), '');
const deep = '{{join::'.repeat(100) + 'x' + '}}'.repeat(100);
assert.equal(run(deep), deep);
const recursive = createRuntime({ cardData: { description: '{{description}}' } });
assert.equal(recursive.expand('{{description}}'), '{{description}}');
assert(recursive.diagnostics.length);
const limited = createRuntime({ extensions: { huge: () => 'x'.repeat(2000000) } });
limited.expand('{{incvar::x}}{{huge}}');
assert(limited.diagnostics.length);
assert.equal(limited.expand('{{getvar::x}}'), '');
// 未支持的 EJS / Handlebars 块模板必须在诊断中明确提示，且按原文保留绝不在主页面执行
const tplRt = createRuntime(vars);
assert.equal(tplRt.expand('<% const x = 1; %>{{char}} {{#each items}}a{{/each}}'), '<% const x = 1; %>百合 {{#each items}}a{{/each}}');
assert(tplRt.diagnostics.some(d => d.includes('EJS')));
assert(tplRt.diagnostics.some(d => d.includes('Handlebars')));

// ── SillyTavern 1.19.1 宏补齐：环境/聊天/时间/变量对象/指令/工具宏 ──
const richVars = {
  charName: '角色', userName: '用户', personaDescription: '访客',
  now: new Date(2025, 0, 2, 9, 7, 3),
  cardData: {
    description: '描述', personality: '性格', scenario: '场景', system_prompt: '卡系统', post_history_instructions: '卡后置',
    mes_example: '{{user}}: hi', first_mes: '开场白', alternate_greetings: ['备选一', '备选二'],
    creator_notes: '作者注', character_version: '1.2.3',
    extensions: { depth_prompt: { prompt: '深度提示' } },
  },
  macroVars: { obj: { a: 1 }, arr: ['x', 'y'] },
  messageVariables: { m: 2 },
  chatMessages: [
    { role: 'user', is_user: true, content: '问', created_at: new Date(2025, 0, 2, 9, 2, 0).getTime() },
    { role: 'assistant', content: '答', swipes: ['甲', '乙', '丙'], swipe_id: 1 },
  ],
  isMobile: true, inputText: '输入框草稿', lastGenerationType: 'swipe',
  extensionEnabled: (name) => name === 'ext',
  instructEnabled: true,
  instructConfig: { input_sequence: 'U:', output_sequence: 'A:', sysprompt: { enabled: true, content: 'SYS' } },
  preferCharacterPrompt: false, systemPrompt: 'SYS',
  random: () => 0,
};
const rich = createRuntime(richVars);
const rr = rich.expand;
assert.equal(rr('{{charDescription}}|{{charPersonality}}|{{charScenario}}|{{charPrompt}}|{{charInstruction}}|{{charDepthPrompt}}|{{charCreatorNotes}}|{{charVersion}}'),
  '描述|性格|场景|卡系统|卡后置|深度提示|作者注|1.2.3');
assert.equal(rr('{{charFirstMessage}}|{{charFirstMessage::1}}|{{charFirstMessage::2}}|{{charFirstMessage::9}}'), '开场白|备选一|备选二|');
assert.equal(rr('{{group}}|{{groupNotMuted}}|{{notChar}}'), '角色|角色|用户');
assert.equal(rr('{{isMobile}}|{{lastGenerationType}}|{{input}}|{{hasExtension::ext}}|{{hasExtension::nope}}'), 'true|swipe|输入框草稿|true|false');
assert.equal(rr('{{space::3}}|{{newline::2}}|{{noop}}|{{reverse::abc}}'), '   |\n\n||cba');
assert.equal(rr('{{maxPrompt}}|{{maxContext}}|{{maxResponse}}|{{char}}'), '|||角色');
assert.equal(rr('{{firstIncludedMessageId}}|{{firstDisplayedMessageId}}|{{lastSwipeId}}|{{currentSwipeId}}|{{allChatRange}}'), '||3|2|0-1');
assert.equal(rr('{{idleDuration}}'), '5 minutes');
assert.equal(rr('{{datetimeformat::YYYY-MM-DD HH:mm:ss}}'), '2025-01-02 09:07:03');
assert.equal(rr('{{timeDiff::2025-01-02 12:00:00::2025-01-02 09:00:00}}'), 'in 3 hours');
assert.equal(rr('{{systemPrompt}}|{{instructUserPrefix}}|{{instructAssistantPrefix}}'), 'SYS|U:|A:');
assert.equal(rr('{{trim::  hi  }}|{{//}}隐藏{{incvar::m}}{{///}}{{getvar::m}}'), 'hi|2');
assert.equal(rr('{{setvarkey::obj::b::2}}{{getvarkey::obj::b}}/{{setvarkey::arr::1::z}}{{getvarkey::arr::1}}/{{getvarkey::obj::__proto__}}'), '2/z/');
assert.equal(rr('{{hasvar::m}}/{{hasvar::missing}}/{{deletevar::m}}{{hasvar::m}}/{{getvar::m}}'), 'true/false/false/');
assert.equal(rr('{{setglobalvarkey::g::k::v}}{{hasglobalvar::g}}/{{getglobalvarkey::g::k}}/{{deleteglobalvar::g}}{{hasglobalvar::g}}'), 'true/v/false');
console.log('ok theater_macros');
