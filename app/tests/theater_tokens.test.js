// P2.2 精确 Token 计数（cl100k_base）与无匹配估算回退、超限告警专项回归测试
'use strict';

const assert = require('node:assert/strict');
const tokenCounter = require('../web/static/theater/token-counter.js');
const promptPipeline = require('../web/static/theater/prompt-pipeline.js');

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`  PASS: ${name}`);
}

test('1. cl100k_base 词表加载与英文/中文/混排/缩写/代码/Emoji 精确 BPE 编码', () => {
  assert.equal(tokenCounter.isCl100kReady(), true, 'Node 环境应同步加载内置 cl100k_base.json');

  // 与 OpenAI tiktoken cl100k_base 官方真值逐 ID 核对
  assert.deepEqual(tokenCounter.encodeCl100k('hello world'), [15339, 1917]);
  assert.deepEqual(tokenCounter.encodeCl100k("Don't stop! IT'S 2026."), [8161, 956, 3009, 0, 8871, 13575, 220, 2366, 21, 13]);
  assert.equal(tokenCounter.countCl100kText(''), 0);

  // 中文 RP、中英混排、Emoji、30 轮长历史、工具声明 JSON（均已对照官方 tiktoken 1.0.22 cl100k_base 0 误差核验）
  assert.equal(
    tokenCounter.countCl100kText('“就是……就是觉得，现在这样不好吗？”她终于有些熬不住这股近在咫尺的压迫感，澄澈的紫瞳闪烁着羞涩与不安。'),
    75
  );
  assert.equal(
    tokenCounter.countCl100kText('```json\n{"hp": 85, "gold": 25, "note": "星野璃的背包里放着 3 瓶药水"}\n```\n**注意**：请勿跳过角色设定。'),
    59
  );
  assert.equal(tokenCounter.countCl100kText('🐱✨🎉🚀 © 2026 — ±×÷ ≈ ≠ ≤ ≥'), 25);
  const longHistoryText = Array.from(
    { length: 30 },
    (_, i) => `Turn ${i + 1}: 用户说“我们去老街买便当吧”，角色回答：“好呀，今天想吃炸鸡排还是鳗鱼饭？”\n`
  ).join('');
  assert.equal(tokenCounter.countCl100kText(longHistoryText), 1680);
  const toolsJson = JSON.stringify([{
    type: 'function',
    function: {
      name: 'update_state',
      description: 'Update HP, mood, and inventory for roleplay character.',
      parameters: {
        type: 'object',
        properties: {
          hp: { type: 'integer' },
          mood: { type: 'string', enum: ['happy', 'shy', 'angry'] },
          items: { type: 'array', items: { type: 'string' } },
        },
        required: ['hp'],
      },
    },
  }]);
  assert.equal(tokenCounter.countCl100kText(toolsJson), 78);
});

test('2. 模型匹配与诚实回退：gpt-4/gpt-3.5 走 exact，deepseek/claude/gpt-4o/空模型走 estimate', () => {
  for (const exactModel of ['gpt-4', 'gpt-4-turbo', 'openai/gpt-4-0613', 'gpt-3.5-turbo', 'cl100k_base']) {
    const info = tokenCounter.resolveModelTokenizer(exactModel);
    assert.equal(info.mode, 'exact', `${exactModel} 应匹配 exact`);
    assert.equal(info.tokenizer, 'cl100k_base');
    assert.ok(info.label.includes('cl100k_base'));
  }

  for (const fallbackModel of ['', 'deepseek-v4.1-flash', 'claude-3-7-sonnet', 'gemini-2.5-pro', 'gpt-4o', 'gpt-4.1']) {
    const info = tokenCounter.resolveModelTokenizer(fallbackModel);
    assert.equal(info.mode, 'estimate', `${fallbackModel || '(empty)'} 应回退 estimate`);
    assert.equal(info.tokenizer, 'heuristic');
    assert.ok(info.label.includes('估算'));
    assert.ok(info.reason.length > 0);
  }
});

test('3. prompt-pipeline 集成：精确模式长历史裁剪 + 工具声明计入 + 标注字段', () => {
  const card = {
    spec: 'chara_card_v2',
    data: {
      name: '江念',
      description: '温柔克制的学妹，擅长物理与记忆长段剧情。',
      first_mes: '学长，今天也要一起复习吗？',
    },
  };
  const history = [];
  for (let i = 1; i <= 12; i += 1) {
    history.push({ role: 'user', content: `第 ${i} 轮用户输入：我们在图书馆讨论了很久的量子力学和电磁学问题。` });
    history.push({ role: 'assistant', content: `第 ${i} 轮角色回复：她轻轻翻开笔记本，在草稿纸上写下推导步骤。` });
  }
  const tools = [
    {
      type: 'function',
      function: {
        name: 'roll_dice',
        description: 'Roll an N-sided dice for tabletop roleplay checks.',
        parameters: {
          type: 'object',
          properties: { sides: { type: 'integer' }, reason: { type: 'string' } },
          required: ['sides'],
        },
      },
    },
  ];

  const reqExact = promptPipeline.buildTheaterRequest({
    card,
    session: { messages: history },
    settings: { model: 'gpt-4-turbo', max_context: 512, max_tokens: 128 },
    preset: {
      max_context: 512,
      max_tokens: 128,
      extensions: { SPreset: { tools } },
    },
  });

  assert.equal(reqExact.context.counting, 'exact');
  assert.equal(reqExact.context.tokenizer, 'cl100k_base');
  assert.ok(reqExact.context.tokenizerLabel.includes('精确'));
  assert.equal(reqExact.context.budget, 384);
  assert.equal(reqExact.context.reserved, 128);
  assert.equal(reqExact.context.trimmed, true, '长历史应被裁剪');
  assert.ok(reqExact.context.dropped > 0);
  assert.equal(reqExact.context.overBudget, false);
  assert.ok(reqExact.context.estimatedTokens <= 384, `裁剪后总 token 应 <= budget (${reqExact.context.estimatedTokens})`);

  // 验证同样输入下，未匹配模型回退估算并明确标注
  const reqEst = promptPipeline.buildTheaterRequest({
    card,
    session: { messages: history },
    settings: { model: 'deepseek-v4.1-flash', max_context: 512, max_tokens: 128 },
  });
  assert.equal(reqEst.context.counting, 'estimate');
  assert.equal(reqEst.context.tokenizer, 'heuristic');
  assert.ok(reqEst.context.tokenizerLabel.includes('估算'));
  assert.ok(reqEst.context.countingReason.includes('deepseek-v4.1-flash'));
});

test('4. 工具声明计数随 tools 变化准确增加', () => {
  const counter = tokenCounter.createCounter('gpt-4');
  assert.equal(counter.countTools([]), 0);
  const t1 = counter.countTools([{ type: 'function', function: { name: 'ping', parameters: { type: 'object' } } }]);
  const t2 = counter.countTools([
    { type: 'function', function: { name: 'ping', parameters: { type: 'object' } } },
    {
      type: 'function',
      function: {
        name: 'update_inventory',
        description: 'Update character items and gold amount',
        parameters: { type: 'object', properties: { item: { type: 'string' }, delta: { type: 'number' } } },
      },
    },
  ]);
  assert.ok(t1 > 10 && t2 > t1 + 20, `工具声明计数应随复杂度增长（t1=${t1}, t2=${t2}）`);
});

test('5. 必要内容超限时标记 overBudget 并输出清晰可操作的中文提示', () => {
  const hugeDesc = '这是一段非常长且不可裁剪的核心角色设定。'.repeat(80);
  const req = promptPipeline.buildTheaterRequest({
    card: { spec: 'chara_card_v2', data: { name: '长设定卡', description: hugeDesc } },
    session: { messages: [{ role: 'user', content: '你好' }] },
    settings: { model: 'gpt-4', max_context: 256, max_tokens: 128 },
  });
  assert.equal(req.context.overBudget, true);
  assert.equal(req.context.counting, 'exact');
  assert.ok(req.context.diagnostics.length >= 1);
  const diag = req.context.diagnostics[0];
  assert.ok(diag.includes('精确计数'), `诊断应注明计数方式：${diag}`);
  assert.ok(diag.includes('可用 128'), `诊断应注明可用预算：${diag}`);
  assert.ok(diag.includes('上下文上限 256'), `诊断应注明上下文上限：${diag}`);
});

console.log(`\nALL ${passed} TOKEN COUNTER TESTS PASSED`);
