'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const persona = require('../web/static/theater/persona.js');

const BASE_PERSONAS = [
  { id: 'p_global', name: '王宇浩', description: '全局默认马甲设定', bound_card_ids: [] },
  { id: 'p_bound', name: '绑定马甲', description: '绑定到指定卡的马甲', bound_card_ids: ['card_a'] },
];

test('角色卡开局设定优先于全局默认马甲，未填项回落到底层马甲', () => {
  // 只填了名字（夏沫），没填人设：名字用夏沫，人设回落默认马甲
  const resNameOnly = persona.resolveActivePersona({
    personas: BASE_PERSONAS,
    defaultPersonaId: 'p_global',
    sessionPersonaId: '',
    cardId: 'card_other',
    sessionVariables: { 开局设定: { 名字: '夏沫', 人设: '' } },
    fallbackName: '你',
  });
  assert.equal(resNameOnly.source, 'card');
  assert.equal(resNameOnly.name, '夏沫');
  assert.equal(resNameOnly.description, '全局默认马甲设定');

  // 名字和人设都填了：两项均使用角色卡设定
  const resBoth = persona.resolveActivePersona({
    personas: BASE_PERSONAS,
    defaultPersonaId: 'p_global',
    sessionPersonaId: '',
    cardId: 'card_a',
    sessionVariables: { 开局设定: { 名字: '夏沫', 人设: '搬到怡湾的大学女生' } },
    fallbackName: '你',
  });
  assert.equal(resBoth.source, 'card');
  assert.equal(resBoth.name, '夏沫');
  assert.equal(resBoth.description, '搬到怡湾的大学女生');
});

test('角色卡 MVU stat_data 主角姓名生效，且过滤占位词', () => {
  const resValid = persona.resolveActivePersona({
    personas: BASE_PERSONAS,
    defaultPersonaId: 'p_global',
    sessionPersonaId: '',
    cardId: 'card_b',
    sessionVariables: { stat_data: { 主角: { 姓名: ['林栖', '主角名'] } } },
  });
  assert.equal(resValid.source, 'card');
  assert.equal(resValid.name, '林栖');

  const resPlaceholder = persona.resolveActivePersona({
    personas: BASE_PERSONAS,
    defaultPersonaId: 'p_global',
    sessionPersonaId: '',
    cardId: 'card_b',
    sessionVariables: { stat_data: { 主角: { 姓名: '待更新:根据开局填写' } } },
  });
  assert.equal(resPlaceholder.id, 'p_global');
  assert.equal(resPlaceholder.name, '王宇浩');
});

test('用户手动在顶栏指定马甲时仍尊重显式选择', () => {
  const res = persona.resolveActivePersona({
    personas: BASE_PERSONAS,
    defaultPersonaId: 'p_global',
    sessionPersonaId: 'p_bound',
    cardId: 'card_a',
    sessionVariables: { 开局设定: { 名字: '夏沫' } },
  });
  assert.equal(res.id, 'p_bound');
  assert.equal(res.name, '绑定马甲');
});

test('PC 与手机端 persona.js 保持同步', () => {
  const rootDir = path.resolve(__dirname, '..', '..');
  const pc = fs.readFileSync(path.join(rootDir, 'app', 'web', 'static', 'theater', 'persona.js'), 'utf8');
  const mob = fs.readFileSync(path.join(rootDir, 'mobile', 'www', 'theater', 'persona.js'), 'utf8');
  assert.equal(pc, mob);
});

test('STscript 支持酒馆本体语义的 /note 系列命令与 /bg 命令', async () => {
  const stscript = require('../web/static/theater/stscript-engine.js');
  const noteState = { text: '', depth: '4', interval: '1', role: 'system' };
  const onNote = (field, val) => {
    if (val) noteState[field] = val;
    return noteState[field];
  };
  let bgName = '';
  const onBg = (target) => {
    if (target) bgName = target;
    return bgName;
  };

  const r1 = await stscript.execute('/note 保持第一人称细腻心理描写 | /note-depth 2 | /note-frequency 1 | /note-role system', { onNote });
  assert.equal(r1.ok, true);
  assert.equal(noteState.text, '保持第一人称细腻心理描写');
  assert.equal(noteState.depth, '2');
  assert.equal(noteState.interval, '1');
  assert.equal(noteState.role, 'system');

  const r2 = await stscript.execute('/note', { onNote });
  assert.equal(r2.ok, true);
  assert.equal(r2.pipe, '保持第一人称细腻心理描写');

  const r3 = await stscript.execute('/bg bedroom_night', { onBg });
  assert.equal(r3.ok, true);
  assert.equal(r3.pipe, 'bedroom_night');
  assert.equal(bgName, 'bedroom_night');
});

test('展示层正则与气泡宏展开支持读取会话变量', () => {
  const regexRenderer = require('../web/static/theater/regex-renderer.js');
  const pipeline = require('../web/static/theater/prompt-pipeline.js');
  const expand = (s) => pipeline.replaceMacros(s, {
    charName: '角色',
    userName: '夏沫',
    personaDescription: '搬到怡湾的大学女生',
    messageVariables: { 开局设定: { 名字: '夏沫', 住处: '月光里公寓' } },
  });

  assert.equal(expand('欢迎{{getvar::开局设定.名字}}来到{{getvar::开局设定.住处}}'), '欢迎夏沫来到月光里公寓');

  const out = regexRenderer.applyRegexScripts('住处：[HOME]', [{
    id: 'r1',
    scriptName: 'home',
    findRegex: '/\\[HOME\\]/g',
    replaceString: '{{getvar::开局设定.住处}}',
    placement: [2],
    markdownOnly: true,
    disabled: false,
  }], {
    role: 'assistant',
    depth: 0,
    charName: '角色',
    userName: '夏沫',
    substituteParams: expand,
  });
  assert.equal(out, '住处：月光里公寓');
});
