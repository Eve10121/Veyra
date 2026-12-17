'use strict';
const assert = require('node:assert/strict');
const stscript = require('../web/static/theater/stscript-engine.js');
const shim = require('../web/static/theater/st-compat-shim.js');
const presetEngine = require('../web/static/theater/preset-engine.js');

(async () => {
  // 1. /echo、/setinput、/send 逐条验证：输入内容、发送次数、失败反馈与单次 /send 上限
  const echoes = [];
  const inputs = [];
  const sends = [];
  const vars = { score: 1, hp: 100 };
  const globals = { g: 10 };
  const baseOpts = () => ({
    getVar: (k, scope) => (scope === 'global' ? globals[k] : vars[k]) ?? '',
    setVar: (k, v, scope) => { if (scope === 'global') globals[k] = v; else vars[k] = v; },
    onEcho: (t) => echoes.push(t),
    onSetInput: (t) => inputs.push(t),
    onSend: (t) => { sends.push(t); return { ok: true }; },
    closures: {
      bump: '/incvar hp | /echo HP={{pipe}}',
      loop: '/run loop',
    },
  });

  const rEcho = await stscript.execute('/echo 提示到达', baseOpts());
  assert.equal(rEcho.ok, true);
  assert.equal(rEcho.pipe, '提示到达');
  assert.deepEqual(echoes, ['提示到达']);

  const rInput = await stscript.execute('/setinput 填入草稿', baseOpts());
  assert.equal(rInput.ok, true);
  assert.deepEqual(inputs, ['填入草稿']);

  const rSend = await stscript.execute('/send 行动一下', baseOpts());
  assert.equal(rSend.ok, true);
  assert.equal(rSend.sends, 1);
  assert.deepEqual(sends, ['行动一下']);

  // 单次脚本内连续两次 /send 必须被 MAX_SENDS=1 拦住
  const rDoubleSend = await stscript.execute('/send 第一次 | /send 第二次', baseOpts());
  assert.equal(rDoubleSend.ok, false);
  assert.equal(rDoubleSend.sends, 1);
  assert.match(rDoubleSend.error, /\/send 上限/);

  // /send 失败时必须返回明确错误反馈
  const rFailSend = await stscript.execute('/send 失败测试', {
    ...baseOpts(),
    onSend: () => ({ ok: false, error: '当前正在生成中' }),
  });
  assert.equal(rFailSend.ok, false);
  assert.equal(rFailSend.error, '当前正在生成中');

  // 2. 变量命令、管道、/if 条件分支与 /run 闭包
  const rPipe = await stscript.execute('/getvar score | /addvar key=score 4 | /incvar score | /setvar key=copy | /getvar copy', baseOpts());
  assert.equal(rPipe.ok, true);
  assert.equal(rPipe.pipe, '6');
  assert.equal(vars.score, 6);
  assert.equal(vars.copy, '6');

  const rGlobal = await stscript.execute('/incglobalvar g | /getglobalvar g', baseOpts());
  assert.equal(rGlobal.ok, true);
  assert.equal(rGlobal.pipe, '11');
  assert.equal(globals.g, 11);

  const rIfTrue = await stscript.execute('/getvar score | /if left={{pipe}} rule=gte right=6 {: /run bump :} else={: /echo 跳过 :}', baseOpts());
  assert.equal(rIfTrue.ok, true);
  assert.equal(vars.hp, 101);
  assert.equal(echoes.at(-1), 'HP=101');

  const rIfFalse = await stscript.execute('/if left=2 rule=eq right=9 {: /echo 不应触发 :} else={: /pass 走分支二 :}', baseOpts());
  assert.equal(rIfFalse.ok, true);
  assert.equal(rIfFalse.pipe, '走分支二');

  // 3. 未实现命令明确提示；步数与嵌套深度受限
  const unsupportedSeen = [];
  const rUnsupported = await stscript.execute('/sysgen 偷偷生成', {
    ...baseOpts(),
    onUnsupported: (cmd) => unsupportedSeen.push(cmd),
  });
  assert.equal(rUnsupported.ok, false);
  assert.deepEqual(rUnsupported.unsupported, ['sysgen']);
  assert.deepEqual(unsupportedSeen, ['sysgen']);
  assert.match(rUnsupported.error, /暂不支持的 STscript 命令：\/sysgen/);

  const rDepth = await stscript.execute('/run loop', { ...baseOpts(), maxDepth: 3 });
  assert.equal(rDepth.ok, false);
  assert.match(rDepth.error, /嵌套深度超过上限/);

  const rSteps = await stscript.execute('/pass a | /pass b | /pass c | /pass d', { ...baseOpts(), maxSteps: 3 });
  assert.equal(rSteps.ok, false);
  assert.match(rSteps.error, /执行步数超过上限/);

  // 3b. /trigger 触发生成并共享单次触发上限
  let triggered = 0;
  const rTrig = await stscript.execute('/trigger', {
    ...baseOpts(),
    onTrigger: async () => { triggered += 1; return { ok: true }; },
  });
  assert.equal(rTrig.ok, true);
  assert.equal(triggered, 1);
  assert.equal(rTrig.sends, 1);

  const rDoubleTrig = await stscript.execute('/trigger | /trigger', {
    ...baseOpts(),
    onTrigger: async () => ({ ok: true }),
  });
  assert.equal(rDoubleTrig.ok, false);
  assert.match(rDoubleTrig.error, /超出 \/trigger 上限/);

  // 4. 宿主 st-compat-shim 接口与 MVU / 宏 / 世界书 / 原始生成边界
  const saved = [];
  const session = { id: 's1', messages: [{ id: 'm1', role: 'user', content: 'hi' }], chat_metadata: { variables: { score: 1 } } };
  const inst = shim.createCompatInstance();
  inst.configureHost({
    activeSession: session,
    activeCard: { id: 'c1', data: { name: 'Alex' } },
    config: { user_name: 'U' },
    userName: 'U',
    charName: 'Alex',
    saveSessionFn: async (s) => { saved.push(JSON.parse(JSON.stringify(s))); return s; },
    completeFn: async (messages, sampling) => `${messages.length}:${sampling.max_tokens || 0}`,
  });
  const ctx = inst.getContext();
  assert.equal(ctx.substituteParams('{{char}}/{{user}}'), 'Alex/U');
  ctx.setExtensionPrompt('note', 'hello', 1, 0, false);
  assert.equal(inst.getExtensionPrompts()[0].value, 'hello');
  assert.equal(await ctx.generateRaw({ prompt: 'ping', responseLength: 12 }), '1:12');
  assert.deepEqual(await ctx.getWorldInfoPrompt(), { worldInfoString: '', worldInfoBefore: '', worldInfoAfter: '', worldInfoDepth: [] });
  assert.deepEqual(await inst.Mvu.getMvuData(), { score: 1 });
  await inst.Mvu.replaceMvuData({ score: 2 });
  await new Promise((r) => setTimeout(r, 300));
  assert.equal(saved.at(-1).chat_metadata.variables.score, 2);
  const ev = [];
  ctx.eventSource.on('x', (v) => ev.push(v));
  ctx.eventSource.emit('x', 3);
  assert.deepEqual(ev, [3]);

  // 宿主 executeSlashCommandsWithOptions 现已接通有界 STscript 引擎（不再返回空管道）
  const hostSlash = await ctx.executeSlashCommandsWithOptions('/getvar score | /addvar key=score 5 | /getvar score');
  assert.equal(hostSlash.ok, true);
  assert.equal(hostSlash.pipe, '7');
  assert.equal(session.chat_metadata.variables.score, 7);

  // 5. SPreset 工具流式增量组装与异常兜底格式化
  const spPreset = {
    raw: {
      extensions: {
        SPreset: {
          OutputPreprocessing: {
            enabled: true,
            toolCallFormatter: {
              enabled: true,
              script: 'function(ctx){ return ctx.calls.map(c => "[" + c.name + ":" + c.arguments + "]").join("+"); }',
            },
          },
        },
      },
    },
  };
  const fmt = presetEngine.createSPresetToolCallFormatter(spPreset);
  assert.ok(fmt);
  assert.equal(fmt.hasCalls(), false);
  fmt.pushDelta([{ index: 0, id: 'c0', function: { name: 'nar', arguments: '{"a":' } }]);
  fmt.pushDelta([{ index: 0, function: { arguments: '1}' } }, { index: 1, id: 'c1', function: { name: 'opt', arguments: '["go"]' } }]);
  assert.equal(fmt.hasCalls(), true);
  assert.equal(fmt.format('fallback'), '[nar:{"a":1}]+[opt:["go"]]');

  const brokenFmt = presetEngine.createSPresetToolCallFormatter({
    raw: { extensions: { SPreset: { OutputPreprocessing: { enabled: true, toolCallFormatter: { enabled: true, script: 'function(){ throw new Error("boom"); }' } } } } },
  });
  brokenFmt.pushDelta([{ index: 0, function: { name: 'x', arguments: 'raw_arg' } }]);
  assert.equal(brokenFmt.format('safe_default'), 'safe_default');
  assert.equal(brokenFmt.format(''), 'raw_arg');

  console.log('ok theater_stscript: bounded STscript, host bridge, MVU and SPreset formatter verified');
})().catch((err) => { console.error(err); process.exitCode = 1; });
