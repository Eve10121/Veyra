'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');

const pipeline = require('../web/static/theater/prompt-pipeline.js');
const presetEngine = require('../web/static/theater/preset-engine.js');
const stscript = require('../web/static/theater/stscript-engine.js');
const shim = require('../web/static/theater/st-compat-shim.js');

// ── 1. 渠道采样参数白名单过滤 + 高级参数导入保真 ───────────────────────────

test('preset import preserves advanced sampling without forcing defaults', () => {
  const imported = presetEngine.parseSillyTavernPreset({
    name: 'adv-test',
    temperature: 0.7,
    min_p: 0.05,
    top_k: 40,
    repetition_penalty: 1.08,
    presence_penalty: 0.2,
    frequency_penalty: 0.1,
    seed: 42,
    stop_strings: ['\nUser:', '</s>'],
    prompts: [{ identifier: 'main', name: 'Main', role: 'system', content: 'hi' }],
    prompt_order: [{ character_id: 100001, order: [{ identifier: 'main', enabled: true }] }],
  });
  assert.equal(imported.min_p, 0.05);
  assert.equal(imported.top_k, 40);
  assert.equal(imported.repetition_penalty, 1.08);
  assert.equal(imported.presence_penalty, 0.2);
  assert.equal(imported.frequency_penalty, 0.1);
  assert.equal(imported.seed, 42);
  assert.deepEqual(imported.stop_strings, ['User:', '</s>']);

  const sp = presetEngine.presetSampling(imported);
  assert.equal(sp.min_p, 0.05);
  assert.equal(sp.top_k, 40);
  assert.equal(sp.repetition_penalty, 1.08);
  assert.equal(sp.seed, 42);

  // 未显式启用的高级项绝不注入 null 或 0
  const plain = presetEngine.parseSillyTavernPreset({ name: 'plain', temperature: 0.8 });
  const plainSp = presetEngine.presetSampling(plain);
  for (const k of ['min_p', 'top_k', 'repetition_penalty', 'presence_penalty', 'frequency_penalty', 'seed', 'stop_strings']) {
    assert.equal(Object.prototype.hasOwnProperty.call(plainSp, k), false);
  }
});

test('filterSamplingForProvider applies whitelists for openai/deepseek/gemini/claude/custom', () => {
  const raw = {
    model: 'gpt-4o',
    temperature: 0.8,
    top_p: 0.9,
    max_tokens: 1024,
    min_p: 0.05,
    top_k: 40,
    repetition_penalty: 1.1,
    presence_penalty: 0.2,
    frequency_penalty: 0.3,
    seed: 99,
    stop: ['END'],
  };

  // OpenAI: keep temp/top_p/max_tokens/presence/frequency/seed/stop, drop top_k/min_p/repetition_penalty
  const oa = pipeline.filterSamplingForProvider(raw, { provider: 'openai', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o' });
  assert.equal(oa.provider, 'openai');
  assert.equal(oa.sampling.seed, 99);
  assert.deepEqual(oa.sampling.stop, ['END']);
  assert.equal(oa.sampling.top_k, undefined);
  assert.equal(oa.sampling.min_p, undefined);
  assert.equal(oa.sampling.repetition_penalty, undefined);
  assert.ok(oa.filtered.includes('top_k'));
  assert.ok(oa.filtered.includes('min_p'));
  assert.ok(oa.filtered.includes('repetition_penalty'));

  // DeepSeek chat vs reasoner
  const ds = pipeline.filterSamplingForProvider(raw, { baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat' });
  assert.equal(ds.provider, 'deepseek');
  assert.equal(ds.sampling.presence_penalty, 0.2);
  assert.equal(ds.sampling.seed, undefined);
  assert.equal(ds.sampling.top_k, undefined);

  const dsr = pipeline.filterSamplingForProvider(raw, { baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-reasoner' });
  assert.equal(dsr.provider, 'deepseek');
  assert.equal(dsr.sampling.temperature, undefined);
  assert.equal(dsr.sampling.top_p, undefined);
  assert.equal(dsr.sampling.max_tokens, 1024);
  assert.ok(dsr.filtered.includes('temperature'));

  // Gemini OpenAI compat
  const gm = pipeline.filterSamplingForProvider(raw, { baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-pro' });
  assert.equal(gm.provider, 'gemini');
  assert.equal(gm.sampling.temperature, 0.8);
  assert.equal(gm.sampling.repetition_penalty, undefined);
  assert.equal(gm.sampling.min_p, undefined);
  assert.equal(gm.sampling.seed, undefined);

  // Claude compat: maps stop -> stop_sequences, keeps top_k, drops presence/frequency/min_p
  const cl = pipeline.filterSamplingForProvider(raw, { baseUrl: 'https://api.anthropic.com/v1', model: 'claude-sonnet-4' });
  assert.equal(cl.provider, 'claude');
  assert.equal(cl.sampling.top_k, 40);
  assert.deepEqual(cl.sampling.stop_sequences, ['END']);
  assert.equal(cl.sampling.stop, undefined);
  assert.equal(cl.sampling.presence_penalty, undefined);
  assert.equal(cl.sampling.frequency_penalty, undefined);
  assert.equal(cl.sampling.min_p, undefined);

  // Custom: preserves all configured non-empty sampling keys
  const cu = pipeline.filterSamplingForProvider(raw, { provider: 'custom', baseUrl: 'http://127.0.0.1:8000/v1', model: 'local-llama' });
  assert.equal(cu.provider, 'custom');
  assert.equal(cu.sampling.min_p, 0.05);
  assert.equal(cu.sampling.top_k, 40);
  assert.equal(cu.sampling.repetition_penalty, 1.1);
  assert.equal(cu.filtered.length, 0);
});

test('dryRun buildTheaterRequest exposes samplingInfo and emits zero events', () => {
  const fired = [];
  const ctx = shim.getContext();
  const types = shim.EVENT_TYPES;
  for (const name of Object.values(types)) {
    ctx.eventSource.on(name, () => fired.push(name));
  }

  const req = pipeline.buildTheaterRequest({
    dryRun: true,
    card: { data: { name: '小夏', description: '测试' } },
    session: { id: 's1', messages: [{ role: 'user', content: '你好' }], chat_metadata: {} },
    settings: {
      provider: 'openai',
      base_url: 'https://api.openai.com/v1',
      model: 'gpt-4o',
      min_p: 0.05,
      top_k: 32,
      seed: 7,
    },
  });

  assert.equal(req.context.dryRun, true);
  assert.equal(req.context.samplingInfo.provider, 'openai');
  assert.equal(req.context.samplingInfo.sent.seed, 7);
  assert.ok(req.context.samplingInfo.filtered.includes('min_p'));
  assert.ok(req.context.samplingInfo.filtered.includes('top_k'));
  assert.deepEqual(fired, []);
});

// ── 2. 生命周期事件类型 & generateQuietPrompt 超时与取消 ────────────────────

test('EVENT_TYPES exposes full lifecycle events and generateQuietPrompt enforces timeout', async () => {
  for (const k of [
    'CHAT_CHANGED',
    'GENERATION_STARTED',
    'USER_MESSAGE_RENDERED',
    'MESSAGE_RECEIVED',
    'CHARACTER_MESSAGE_RENDERED',
    'GENERATION_ENDED',
    'GENERATION_STOPPED',
    'MESSAGE_UPDATED',
    'MESSAGE_DELETED',
    'MESSAGE_SWIPED',
  ]) {
    assert.ok(typeof shim.EVENT_TYPES[k] === 'string' && shim.EVENT_TYPES[k].length > 0, `missing ${k}`);
  }

  const ctx = shim.getContext();
  assert.equal(typeof ctx.generateQuietPrompt, 'function');

  // Verify timeout fires with AbortSignal
  let signalAborted = false;
  shim.configureHost({
    completeFn: (_msgs, _sampling, opts) => new Promise((_resolve, reject) => {
      opts.signal.addEventListener('abort', () => {
        signalAborted = true;
        reject(new Error('aborted'));
      });
    }),
  });
  await assert.rejects(
    () => ctx.generateQuietPrompt({ quietPrompt: 'hi', timeoutMs: 1000 }),
    /超时/
  );
  assert.equal(signalAborted, true);

  // Verify immediate return on normal host completeFn
  shim.configureHost({
    completeFn: async (msgs) => `OK:${msgs[msgs.length - 1].content}`,
  });
  const ok = await ctx.generateQuietPrompt('ping');
  assert.equal(ok, 'OK:ping');
  shim.configureHost({ completeFn: null });
});

// ── 3. 高频 STscript 命令与并发互斥 ─────────────────────────────────────────

test('STscript /del enforces MAX_DEL_COUNT=10 cap', async () => {
  let deleted = 0;
  const okRes = await stscript.execute('/del 3', {
    onDel: (n) => { deleted = n; return n; },
  });
  assert.equal(okRes.ok, true);
  assert.equal(deleted, 3);
  assert.equal(okRes.pipe, '3');

  const overRes = await stscript.execute('/del 11', {
    onDel: () => { throw new Error('should not be called'); },
  });
  assert.equal(overRes.ok, false);
  assert.match(overRes.error, /10/);
});

test('STscript /buttons and /input pipe values and handle cancel', async () => {
  const bRes = await stscript.execute('/buttons labels=["接受","拒绝"] 请选择 | /echo 选择了：{{pipe}}', {
    onButtons: async (labels, prompt) => {
      assert.deepEqual(labels, ['接受', '拒绝']);
      assert.equal(prompt, '请选择');
      return labels[1];
    },
  });
  assert.equal(bRes.ok, true);
  assert.equal(bRes.pipe, '选择了：拒绝');

  const cancelRes = await stscript.execute('/input default="旧值" 请输入名字', {
    onInput: async (_prompt, def) => {
      assert.equal(def, '旧值');
      return '';
    },
  });
  assert.equal(cancelRes.ok, true);
  assert.equal(cancelRes.pipe, '');
});

test('STscript /sys /flushvar /len /trimtokens work safely', async () => {
  const sysNotes = [];
  const flushed = [];
  const res = await stscript.execute('/sys 剧情提示 | /flushvar key=hp | /pass 你好世界测试 | /len | /pass abcdefghij | /trimtokens limit=2', {
    onSys: (t) => sysNotes.push(t),
    flushVar: (k, scope) => flushed.push(`${scope}:${k}`),
    countTokens: (s) => s.length,
  });
  assert.equal(res.ok, true);
  assert.deepEqual(sysNotes, ['剧情提示']);
  assert.deepEqual(flushed, ['chat:hp']);
  assert.equal(res.pipe.length, 2);
});

test('STscript /gen enforces global isGenerating mutex and MAX_GENERATIONS=1', async () => {
  const busyRes = await stscript.execute('/gen 你好', {
    isGenerating: () => true,
    onGenerate: () => { throw new Error('must not run while generating'); },
  });
  assert.equal(busyRes.ok, false);
  assert.match(busyRes.error, /生成中/);

  const multiRes = await stscript.execute('/gen 第一句 | /continue', {
    isGenerating: () => false,
    onGenerate: () => ({ ok: true, text: 'done' }),
  });
  assert.equal(multiRes.ok, false);
  assert.match(multiRes.error, /上限/);
});

// ── 4. 扩展一键安全模式 ─────────────────────────────────────────────────────

test('extension safe mode skips mount and interceptors without losing enabled state', async () => {
  const extPath = require.resolve('../web/static/theater/theater-extensions.js');
  delete require.cache[extPath];
  const prevStorage = globalThis.localStorage;
  const mem = new Map();
  globalThis.localStorage = {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
    removeItem: (k) => mem.delete(k),
  };
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).includes('extension-settings')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, settings: {} }) };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        extensions: [{
          id: 'baibai-book',
          display_name: '柏宝书',
          enabled: true,
          js: 'index.js',
          generate_interceptor: 'bbBookIntercept',
        }],
      }),
    };
  };

  try {
    globalThis.VeyraTheater = globalThis.VeyraTheater || {};
    require('../web/static/theater/theater-extensions.js');
    const loader = globalThis.VeyraTheater.extensions;

    assert.equal(loader.setSafeMode(true), true);
    assert.equal(loader.isSafeMode(), true);
    const list = await loader.bootOnce();
    assert.equal(list.length, 1);
    assert.equal(list[0].enabled, true); // 原启用清单未被篡改
    assert.equal(loader.isLoaded('baibai-book'), false);
    assert.deepEqual(loader.getEnabledInterceptors(), []);
    assert.equal(loader.getStatusSummary('baibai-book', true).status, 'safe-mode');

    // 关闭安全模式后，原启用清单与拦截器立即恢复
    assert.equal(loader.setSafeMode(false), false);
    assert.deepEqual(loader.getEnabledInterceptors(), ['bbBookIntercept']);
    assert.equal(loader.getStatusSummary('baibai-book', true).status, 'pending');
  } finally {
    globalThis.fetch = prevFetch;
    globalThis.localStorage = prevStorage;
    delete globalThis.__VEYRA_EXT_SAFE_MODE__;
    delete require.cache[extPath];
  }
});

// ── 5. 离线直连消息清理与 PC 端对齐 ──────────────────────────────────────────

test('offline sanitizeMessagesForLlm strips think blocks, drops empty system, preserves preset tools', () => {
  const offline = require('../web/static/theater/theater-offline.js');
  const raw = [
    { role: 'system', content: '' },
    { role: 'system', content: '系统设定', extraField: 'should-drop' },
    { role: 'assistant', content: '<think>内心独白</think>\n真正正文' },
    { role: 'tool', content: '工具输出', tool_call_id: 'call_1', name: 'fmt' },
    { role: 'user', content: '继续' },
  ];

  const plain = offline.sanitizeMessagesForLlm(raw, false);
  assert.equal(plain.length, 3);
  assert.equal(plain[0].role, 'system');
  assert.equal('extraField' in plain[0], false);
  assert.equal(plain[1].content, '真正正文');
  assert.equal(plain[2].role, 'user');

  const withTools = offline.sanitizeMessagesForLlm(raw, true);
  assert.equal(withTools.length, 4);
  assert.equal(withTools[2].role, 'tool');
  assert.equal(withTools[2].tool_call_id, 'call_1');

  const tr = offline.createNativeLlmTransport({ getConfig: async () => ({}) });
  assert.ok(tr, 'createNativeLlmTransport must return transport instance');
  assert.equal(tr.kind, 'native-llm');
  assert.equal(typeof tr.stream, 'function');
  assert.equal(typeof tr.complete, 'function');
  assert.equal(typeof tr.abort, 'function');
});
