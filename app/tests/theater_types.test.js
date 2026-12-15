'use strict';
const assert = require('node:assert/strict');
const types = require('../web/static/theater/preset-types.js');
assert.equal(globalThis.VeyraTheater.presetTypes.assertSupported, types.assertSupported);
const good = [
  { temperature: 0, top_p: 0.95, top_k: 40, frequency_penalty: 0, presence_penalty: -0.2, max_tokens: 2048 },
  { openai_max_context: 32768, openai_max_tokens: 2048, prompts: [], prompt_order: [] },
  { presets: { 'Default Chat': { temperature: 0.8, prompts: [], prompt_order: [] } } },
  { id: 'my-preset', updated_at: 1, temperature: 0.7, prompts: [], prompt_order: [] },
  { extensions: { SPreset: { ChatSquash: { enabled: true } } }, temperature: 0.8 },
  { prompts: [], extensions: { spreset: {} } },
  { prompt: { prompts: [], temperature: 0.7 }, extensions: { SPreset: { ChatSquash: {} } } },
  { prompts: [{ identifier: 'main', content: 'temperature: 0.7, prefix: reasoning template' }], top_k: 10 },
  { type: 'openai', prompts: [], temperature: 0.7 },
  { type: 'OpenAI Chat Completion', prompts: [], temperature: 0.7 },
  { prompts: [], temperature: 0.7, reasoning_effort: 'low' },
  { top_k: 40 }, { temperature: 0.7 }, { prompt_order: [] },
];
for (const raw of good) assert.doesNotThrow(() => types.assertSupported(raw), JSON.stringify(raw));
for (const [raw, hint] of [
  [{ story_string: 'You are {{char}}', chat_start: 'New chat' }, 'Context'],
  [{ input_sequence: 'Input: {{prompt}}', output_sequence: '{{char}}' }, 'Instruct'],
  [{ temp: 0.7, rep_pen: 1.1, top_k: 40 }, 'Text Generation'],
  [{ name: 'Actor', content: 'Act as {{char}}', post_history: '' }, 'System Prompt'],
  [{ reasoning_template: 'think first' }, 'Reasoning'],
  [{ name: 'Blank', prefix: '', suffix: '', separator: '\\n' }, 'Reasoning'],
  [{ type: 'instruct', prompts: [], top_k: 20 }, 'Instruct'],
  [{ type: 'textgenerationwebui', temperature: 0.7 }, 'Text Generation'],
  [{}, '未找到'],
  [null, 'JSON 对象'],
]) {
  assert.throws(() => types.assertSupported(raw), error => error instanceof Error && error.message.includes(hint), JSON.stringify(raw));
}
assert.equal(types.assertSupported({ temperature: 0.8, extensions: { SPreset: {} } }).kind, 'spreset');
assert.equal(types.assertSupported({ prompts: [], temperature: 0.8 }).kind, 'chat-completion');
console.log('ok theater_types: official-shaped formats classified');
