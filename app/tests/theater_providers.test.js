'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const pa = require('../web/static/theater/provider-adapters.js');
const offline = require('../web/static/theater/theater-offline.js');

test('原生协议自动识别不破坏 OpenAI 兼容网关', () => {
  assert.equal(pa.resolveProtocol('https://api.anthropic.com', '', 'auto'), 'anthropic');
  assert.equal(pa.resolveProtocol('https://generativelanguage.googleapis.com/v1beta/openai', '', 'auto'), 'openai');
  assert.equal(pa.resolveProtocol('https://generativelanguage.googleapis.com', '', 'auto'), 'gemini');
  assert.equal(pa.resolveProtocol('https://api.deepseek.com/v1', 'gemini', 'auto'), 'openai');
  assert.equal(pa.resolveProtocol('https://anthropic.com.evil.example/v1', '', 'auto'), 'openai');
  assert.equal(pa.resolveProtocol('https://notanthropic.com/v1', '', 'auto'), 'openai');
  assert.equal(pa.resolveProtocol('https://generativelanguage.googleapis.com.evil.example', '', 'auto'), 'openai');
});

test('Claude Messages 请求转换：system、tool_use/tool_result、工具与思考', () => {
  const req = pa.buildAnthropicRequest({
    base_url: 'https://api.anthropic.com', model: 'claude-sonnet-4-5',
  }, 'sk-ant', [
    { role: 'system', content: 'SYS' },
    { role: 'user', content: 'Weather?' },
    { role: 'assistant', content: '', tool_calls: [{ id: 'call_1', type: 'function', function: { name: 'get_weather', arguments: '{"city":"Rome"}' } }] },
    { role: 'tool', tool_call_id: 'call_1', name: 'get_weather', content: 'sunny' },
  ], {
    temperature: 0.4, top_p: 0.9, top_k: 50, max_tokens: 2048, reasoning_effort: 'medium', tool_choice: 'auto',
    tools: [{ type: 'function', function: { name: 'get_weather', description: 'weather', parameters: { type: 'object', properties: { city: { type: 'string' } } } } }],
  }, true, 'claude-sonnet-4-5');
  assert.equal(req.url, 'https://api.anthropic.com/v1/messages');
  assert.equal(req.headers['x-api-key'], 'sk-ant');
  assert.equal(req.headers['anthropic-version'], '2023-06-01');
  assert.deepEqual(req.body.system, [{ type: 'text', text: 'SYS' }]);
  assert.equal(req.body.tools[0].name, 'get_weather');
  assert.equal(req.body.tools[0].input_schema.type, 'object');
  assert.deepEqual(req.body.tool_choice, { type: 'auto' });
  assert.equal(req.body.thinking.type, 'enabled');
  assert.ok(req.body.max_tokens > req.body.thinking.budget_tokens);
  assert.equal('temperature' in req.body, false);
  assert.ok(req.body.messages.some(m => m.role === 'assistant' && m.content.some(b => b.type === 'tool_use')));
  assert.ok(req.body.messages.some(m => m.role === 'user' && m.content.some(b => b.type === 'tool_result')));
  assert.equal(req.body.messages[0].role, 'user');
});

test('Gemini GenerateContent 请求转换：systemInstruction、generationConfig、工具与思考', () => {
  const req = pa.buildGeminiRequest({
    base_url: 'https://generativelanguage.googleapis.com', model: 'gemini-2.5-flash',
  }, 'gm', [
    { role: 'system', content: 'SYS' },
    { role: 'user', content: 'Hi' },
  ], {
    temperature: 0.2, top_p: 0.85, top_k: 20, max_tokens: 1024, reasoning_effort: 'high', tool_choice: 'auto',
    tools: [{ type: 'function', function: { name: 'get_weather', description: 'weather', parameters: { type: 'object', properties: { city: { type: 'string' } } } } }],
  }, true, 'gemini-2.5-flash');
  assert.equal(req.url, 'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse');
  assert.equal(req.headers['x-goog-api-key'], 'gm');
  assert.deepEqual(req.body.systemInstruction, { parts: [{ text: 'SYS' }] });
  assert.equal(req.body.contents[0].role, 'user');
  assert.equal(req.body.generationConfig.temperature, 0.2);
  assert.equal(req.body.generationConfig.topP, 0.85);
  assert.equal(req.body.generationConfig.topK, 20);
  assert.equal(req.body.generationConfig.maxOutputTokens, 1024);
  assert.equal(req.body.generationConfig.thinkingConfig.includeThoughts, true);
  assert.equal(req.body.tools[0].functionDeclarations[0].name, 'get_weather');
  assert.equal(req.body.toolConfig.functionCallingConfig.mode, 'AUTO');
});

test('SSE 解析：Claude thinking/tool delta 与 Gemini thought/functionCall', () => {
  const a = [
    pa.parseStreamData('anthropic', { type: 'content_block_delta', index: 0, delta: { type: 'thinking_delta', thinking: 'think' } }),
    pa.parseStreamData('anthropic', { type: 'content_block_delta', index: 1, delta: { type: 'text_delta', text: 'Hi' } }),
    pa.parseStreamData('anthropic', { type: 'content_block_start', index: 2, content_block: { type: 'tool_use', id: 'toolu_1', name: 'fn' } }),
    pa.parseStreamData('anthropic', { type: 'content_block_delta', index: 2, delta: { type: 'input_json_delta', partial_json: '{"a":1}' } }),
  ];
  assert.equal(a[0][0].type, 'reasoning');
  assert.equal(a[0][0].text, 'think');
  assert.equal(a[1][0].type, 'delta');
  assert.equal(a[2][0].type, 'tool_calls');
  assert.equal(a[2][0].tool_calls[0].function.name, 'fn');
  assert.equal(a[3][0].tool_calls[0].function.arguments, '{"a":1}');
  const g = pa.parseStreamData('gemini', { candidates: [{ content: { parts: [
    { text: 'think', thought: true }, { text: 'Hi' }, { functionCall: { name: 'fn', args: { city: 'Paris' } } },
  ] } }] });
  assert.deepEqual(g.map(x => x.type), ['reasoning', 'delta', 'tool_calls']);
  assert.equal(g[2].tool_calls[0].function.name, 'fn');
  assert.deepEqual(JSON.parse(g[2].tool_calls[0].function.arguments), { city: 'Paris' });
});

test('离线 buildDirectRequest 按 api_protocol 走原生协议并保留流式标记', () => {
  const cfg = { base_url: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', api_protocol: 'anthropic', max_tokens: 1024 };
  const spec = offline.buildDirectRequest(cfg, 'sk-ant', [{ role: 'system', content: 'SYS' }, { role: 'user', content: 'Hi' }], { max_tokens: 1024, tools: [] }, true);
  assert.equal(spec.protocol, 'anthropic');
  assert.equal(spec.url, 'https://api.anthropic.com/v1/messages');
  assert.equal(spec.body.stream, true);
  assert.deepEqual(spec.body.system, [{ type: 'text', text: 'SYS' }]);
  const openaiCompat = offline.buildDirectRequest({
    base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', api_protocol: 'auto', max_tokens: 1024,
  }, 'gm', [{ role: 'user', content: 'Hi' }], {}, true);
  assert.equal(openaiCompat.protocol, 'openai');
  assert.match(openaiCompat.url, /\/chat\/completions$/);
});
