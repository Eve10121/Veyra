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
console.log('ok theater_macros');
