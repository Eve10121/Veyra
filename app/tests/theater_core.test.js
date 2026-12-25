'use strict';

const assert = require('assert');
const path = require('path');

const theaterDir = path.join(__dirname, '..', 'web', 'static', 'theater');
const cardParser = require(path.join(theaterDir, 'png-card-parser.js'));
const pipeline = require(path.join(theaterDir, 'prompt-pipeline.js'));
const transforms = require(path.join(theaterDir, 'display-transforms.js'));
const regexRenderer = require(path.join(theaterDir, 'regex-renderer.js'));
const offlineMod = require(path.join(theaterDir, 'theater-offline.js'));
const stCompatMod = require(path.join(theaterDir, 'st-compat-shim.js'));
const scriptRunnerMod = require(path.join(theaterDir, 'tavern-script-runner.js'));

function buildFakePngWithTextChunk(keyword, text) {
  const sig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const kwBuf = Buffer.from(keyword, 'ascii');
  const txtBuf = Buffer.from(text, 'ascii');
  const chunkData = Buffer.concat([kwBuf, Buffer.from([0]), txtBuf]);

  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(chunkData.length, 0);
  const typeBuf = Buffer.from('tEXt', 'ascii');
  const crcBuf = Buffer.alloc(4); // parser skips CRC

  const iend = Buffer.from([0, 0, 0, 0, 0x49, 0x45, 0x4e, 0x44, 0, 0, 0, 0]);
  return Buffer.concat([sig, lenBuf, typeBuf, chunkData, crcBuf, iend]);
}

// 1. PNG tEXt chara V2 无损解析（含中文 UTF-8 与 character_book）
{
  const cardPayload = {
    spec: 'chara_card_v2',
    spec_version: '2.0',
    data: {
      name: '星野露',
      description: '守灯塔的人，认识 {{user}}。',
      personality: '温柔沉静',
      scenario: '暴风雨夜的灯塔顶层',
      first_mes: '*海风吹响门铃* 你终于来了，{{user}}。',
      alternate_greetings: ['雨停了吗，{{user}}？'],
      character_book: { entries: [{ keys: ['灯塔'], content: '建于百年前' }] },
      extensions: { custom: 42 },
    },
  };
  const b64 = Buffer.from(JSON.stringify(cardPayload), 'utf8').toString('base64');
  const pngBuf = buildFakePngWithTextChunk('chara', b64);
  const parsed = cardParser.parsePngCard(pngBuf, { avatarDataUrl: 'data:image/png;base64,AA==' });

  assert.strictEqual(parsed.spec, 'chara_card_v2');
  assert.strictEqual(parsed.data.name, '星野露');
  assert.strictEqual(parsed.data.character_book.entries[0].content, '建于百年前');
  assert.strictEqual(parsed.data.alternate_greetings[0], '雨停了吗，{{user}}？');
  assert.strictEqual(parsed.data.extensions.custom, 42);
  assert.strictEqual(parsed.avatar_data_url, 'data:image/png;base64,AA==');
}

// 2. prompt-pipeline.js 宏替换、swipes 选取与零工具隔离
{
  const card = {
    spec: 'chara_card_v2',
    data: {
      name: '星野露',
      description: '{{char}} 喜欢和 {{user}} 看海。',
      post_history_instructions: '保持第二人称沉浸感，不要出戏。',
    },
  };
  const session = {
    messages: [
      { role: 'assistant', content: '旧版', swipes: ['旧版', '你好，{{user}}！'], swipe_id: 1 },
      { role: 'user', content: '晚上好，{{char}}。' },
    ],
  };
  const req = pipeline.buildTheaterRequest({
    card,
    session,
    settings: { user_name: '阿明', temperature: 0.88, max_tokens: 1024, model: 'rp-v1' },
  });

  assert.strictEqual(req.messages[0].role, 'system');
  assert.ok(req.messages[0].content.includes('星野露 喜欢和 阿明 看海'));
  assert.strictEqual(req.messages[1].content, '你好，阿明！');
  assert.strictEqual(req.messages[2].content, '晚上好，星野露。');
  assert.strictEqual(req.messages[3].role, 'system');
  assert.ok(req.messages[3].content.includes('保持第二人称沉浸感'));
  assert.strictEqual(req.sampling.temperature, 0.88);
  assert.strictEqual(req.sampling.model, 'rp-v1');
  assert.strictEqual('tools' in req, false);
}

// 3. displayTransforms 管道钩子（预留酒馆正则）与 XSS 转义
{
  transforms.registerDisplayTransform(
    (text) => text.replace(/<thinking>[\s\S]*?<\/thinking>/g, ''),
    { id: 'hide_thinking', stage: 'pre', order: 10 }
  );
  const html = transforms.applyDisplayTransforms(
    '<thinking>内部推理</thinking>*轻声说* **你好** <script>alert(1)</script>'
  );
  assert.ok(!html.includes('内部推理'));
  assert.ok(!html.includes('<script>'));
  assert.ok(html.includes('<em class="th-action">轻声说</em>'));
  assert.ok(html.includes('<strong>你好</strong>'));
  transforms.unregisterDisplayTransform('hide_thinking');
}

// 4. regex-renderer.js: /pattern/flags 解析、trimStrings、{{match}} + 捕获组、minDepth/maxDepth、损坏正则容错
{
  const scripts = [
    {
      scriptName: '损坏正则不应崩溃',
      findRegex: '/[unclosed(/g',
      replaceString: 'BROKEN',
      placement: [2],
      disabled: false,
    },
    {
      scriptName: 'promptOnly 不在展示层执行',
      findRegex: '/HP/g',
      replaceString: 'SHOULD_NOT_RUN',
      placement: [2],
      promptOnly: true,
    },
    {
      scriptName: '仅限最新两层(depth<=1)生效',
      findRegex: '/\\[old-tag\\]/g',
      replaceString: 'NEW',
      placement: [2],
      minDepth: 0,
      maxDepth: 1,
    },
    {
      scriptName: 'trimStrings + {{match}} + $1',
      findRegex: '/<note>(.*?)<\\/note>/gis',
      trimStrings: ['<note>', '</note>'],
      replaceString: '[笔记:{{match}}|组:$1]',
      placement: [2],
    },
  ];

  // depth=0 触发 maxDepth=1，损坏正则被安全跳过，promptOnly 被忽略
  const outLatest = regexRenderer.applyRegexScripts(
    'HP [old-tag] <note>风起云涌</note>',
    scripts,
    { role: 'assistant', depth: 0, markHtml: false }
  );
  assert.strictEqual(outLatest, 'HP NEW [笔记:风起云涌|组:风起云涌]');

  // depth=3 超出 maxDepth=1，[old-tag] 不应被替换
  const outOld = regexRenderer.applyRegexScripts(
    '[old-tag]',
    scripts,
    { role: 'assistant', depth: 3, markHtml: false }
  );
  assert.strictEqual(outOld, '[old-tag]');

  // placement=[2] 不应作用于 user 消息
  const outUser = regexRenderer.applyRegexScripts(
    '<note>用户输入</note>',
    scripts,
    { role: 'user', depth: 0, markHtml: false }
  );
  assert.strictEqual(outUser, '<note>用户输入</note>');
}

// 5. <ap_status> 经 regex_scripts 替换为 <style>/<script> 状态栏 -> Markdown + sandbox="allow-scripts" iframe，且原始消息与 LLM 上下文不受污染
{
  const statusRegex = {
    scriptName: 'AP 状态栏渲染',
    findRegex: '/<ap_status>([\\s\\S]*?)<\\/ap_status>/gi',
    trimStrings: ['<ap_status>', '</ap_status>'],
    replaceString:
      '<style>.ap-card{padding:12px;border-radius:10px;background:#1e293b;color:#f8fafc;}</style>' +
      '<div class="ap-card" id="ap"><h4>{{user}} 状态与行囊（{{char}}）</h4>$1</div>' +
      '<script>document.getElementById("ap").dataset.ready="1";</script>',
    placement: [2],
    disabled: false,
    markdownOnly: true,
    promptOnly: false,
  };

  const rawAssistantMsg = '夜色渐深，她推开了酒馆的木门。\n\n<ap_status>HP: 95/100 | 好感: 72</ap_status>\n\n**“今晚喝点什么？”**';
  const card = {
    spec: 'chara_card_v2',
    data: {
      name: '艾琳',
      description: '酒馆调酒师',
      extensions: { regex_scripts: [statusRegex] },
    },
  };
  const session = {
    messages: [
      { id: 'm1', role: 'assistant', content: rawAssistantMsg },
      { id: 'm2', role: 'user', content: '来一杯热的。' },
    ],
  };

  // 流式完成后渲染：拆分为 Markdown + sandboxed iframe + Markdown
  const rendered = regexRenderer.renderMessageWithRegex(rawAssistantMsg, {
    scripts: card.data.extensions.regex_scripts,
    role: 'assistant',
    depth: 1,
    charName: '艾琳',
    userName: '旅人',
    isStreaming: false,
    isDark: true,
    renderMarkdown: (md) => transforms.applyDisplayTransforms(md),
  });

  assert.ok(rendered.includes('夜色渐深，她推开了酒馆的木门。'));
  assert.ok(rendered.includes('<strong>“今晚喝点什么？”</strong>'));
  assert.ok(rendered.includes('<iframe class="th-html-frame"'));
  assert.ok(rendered.includes('sandbox="allow-scripts"'));
  assert.strictEqual(rendered.includes('allow-same-origin'), false, '严禁出现 allow-same-origin');
  assert.ok(rendered.includes('veyra-theater-iframe-resize'));
  assert.ok(rendered.includes('HP: 95/100 | 好感: 72'));
  assert.ok(rendered.includes('旅人 状态与行囊（艾琳）'));
  assert.strictEqual(rendered.includes('{{user}}'), false);
  assert.strictEqual(rendered.includes('{{char}}'), false);
  // 这条状态栏用的是 getElementById，没碰 $，就不该塞 87KB 的 jQuery
  assert.strictEqual(rendered.includes('data-veyra-jquery'), false, '没引用 $ 的状态栏不注入 jQuery');

  // 带 jQuery 的前端状态栏：整条展示管线（regex -> 分段 -> iframe）都要内联本地 jQuery
  const jqRegex = {
    scriptName: 'jQuery 状态栏',
    findRegex: '/<jq_status>([\\s\\S]*?)<\\/jq_status>/gi',
    trimStrings: ['<jq_status>', '</jq_status>'],
    replaceString: '<div class="ap-card" id="jqAp">$1</div><script>$("#jqAp").attr("data-jq", jQuery.fn.jquery);</script>',
    placement: [2],
    disabled: false,
    markdownOnly: true,
    promptOnly: false,
  };
  const jqRaw = '夜深了。\n\n<jq_status>HP: 80/100</jq_status>';
  const jqRendered = regexRenderer.renderMessageWithRegex(jqRaw, {
    scripts: [jqRegex],
    role: 'assistant',
    depth: 1,
    isDark: true,
    renderMarkdown: (md) => transforms.applyDisplayTransforms(md),
    jquerySource: 'window.jQuery=window.$=function(){return {};};jQuery.fn={jquery:"3.7.1"};',
  });
  assert.ok(jqRendered.includes('<iframe class="th-html-frame"'));
  assert.ok(jqRendered.includes('data-veyra-jquery'), '带 jQuery 的状态栏要内联本地 3.7.1');
  // srcdoc 是 HTML 属性，引号会被转义成 &quot;，所以只校验无引号的那段源码确实进去了
  assert.ok(jqRendered.includes('window.jQuery=window.$=function(){return {};}'), '源码必须真的内联进 srcdoc');;
  assert.strictEqual(/data-veyra-jquery[^>]*src=/.test(jqRendered), false, '沙盒取不到同源脚本，只能用内联');

  // 流式生成中防闪烁：不挂载 iframe
  const streamingHtml = regexRenderer.renderMessageWithRegex(rawAssistantMsg, {
    scripts: card.data.extensions.regex_scripts,
    role: 'assistant',
    depth: 0,
    isStreaming: true,
    renderMarkdown: (md) => transforms.applyDisplayTransforms(md),
  });
  assert.strictEqual(streamingHtml.includes('<iframe'), false);
  assert.ok(streamingHtml.includes('th-frame-pending'));

  // 原始消息与发给 LLM 的上下文保持原始 <ap_status>，绝不塞入替换后的 HTML/CSS/JS
  assert.strictEqual(session.messages[0].content, rawAssistantMsg);
  const llmReq = pipeline.buildTheaterRequest({ card, session, settings: { user_name: '旅人' } });
  const assistantCtx = llmReq.messages.find((m) => m.role === 'assistant');
  assert.strictEqual(assistantCtx.content, rawAssistantMsg);
  assert.strictEqual(assistantCtx.content.includes('<style>'), false);
  assert.strictEqual(assistantCtx.content.includes('<script>'), false);
}

// 6. normalizeRegexScripts 同时兼容单个对象与数组格式
{
  const single = regexRenderer.normalizeRegexScripts({ scriptName: '单条', findRegex: '/a/g', replaceString: 'b' });
  const arr = regexRenderer.normalizeRegexScripts([
    { scriptName: '第一条', findRegex: '/x/g', replaceString: 'y' },
    { scriptName: '第二条', findRegex: '/z/g', replaceString: 'w' },
  ]);
  assert.strictEqual(single.length, 1);
  assert.strictEqual(single[0].scriptName, '单条');
  assert.strictEqual(arr.length, 2);
}

// 7. theater-offline.js: 直连请求拼装（含 opencode.ai 网关头与零工具隔离）
{
  const req = offlineMod.buildDirectRequest(
    { base_url: 'https://opencode.ai/zen/v1', model: 'rp-mobile' },
    'sk-mobile-test',
    [{ role: 'user', content: '你好' }],
    { temperature: 0.92, top_p: 0.9, max_tokens: 1500 }
  );
  assert.strictEqual(req.url, 'https://opencode.ai/zen/v1/chat/completions');
  assert.strictEqual(req.headers.Authorization, 'Bearer sk-mobile-test');
  assert.strictEqual(req.headers['x-opencode-session'], 'veyra');
  assert.strictEqual(req.body.stream, true);
  assert.strictEqual('tools' in req.body, false);

  const parsedPc = offlineMod.parsePcServerUrl('http://192.168.1.8:8766/?t=abc123');
  assert.strictEqual(parsedPc.baseUrl, 'http://192.168.1.8:8766');
  assert.strictEqual(parsedPc.token, 'abc123');
}

// 8. st-compat-shim.js: chat/extra/chatMetadata/extensionSettings、setExtensionPrompt 注入、generate_interceptor 中止、宏替换
(async () => {
  const compat = stCompatMod.createCompatInstance();
  let savedSession = null;
  let savedSettings = null;
  compat.configureHost({
    saveSessionFn: async (s) => { savedSession = JSON.parse(JSON.stringify(s)); return savedSession; },
    saveSettingsFn: async (st) => { savedSettings = JSON.parse(JSON.stringify(st)); },
  });
  compat.setLoadedExtensionSettings({ bbs: { enabled: true } });

  const card = { id: 'card_1', data: { name: '艾琳', description: '调酒师' } };
  const session = {
    id: 'sess_1',
    card_id: 'card_1',
    chat_metadata: { bbs_meta: 1 },
    messages: [
      { id: 'm1', role: 'assistant', content: '欢迎光临。', extra: {} },
      { id: 'm2', role: 'user', content: '来一杯热的。', extra: {} },
    ],
  };
  compat.syncFromSession(session, card, [card], { user_name: '旅人' });

  const ctx = compat.getContext();
  assert.strictEqual(ctx.name1, '旅人');
  assert.strictEqual(ctx.name2, '艾琳');
  assert.strictEqual(ctx.substituteParams('{{user}} 与 {{char}}'), '旅人 与 艾琳');
  assert.strictEqual(ctx.getCurrentChatId(), 'sess_1');
  assert.strictEqual(ctx.chat.length, 2);

  // 修改 extra.bbs_leaf 与 chatMetadata 后通过 saveChat / saveMetadata 落盘
  ctx.chat[0].extra.bbs_leaf = { summary: '初遇摘要' };
  ctx.chatMetadata.bbs_meta = 2;
  await ctx.saveChat();
  assert.strictEqual(savedSession.messages[0].extra.bbs_leaf.summary, '初遇摘要');
  assert.strictEqual(savedSession.chat_metadata.bbs_meta, 2);

  // extensionSettings 保存
  ctx.extensionSettings.bbs.depth = 3;
  await compat.saveSettingsNow();
  assert.strictEqual(savedSettings.bbs.depth, 3);

  // setExtensionPrompt 注入到 prompt-pipeline.js (position=1, depth=1 -> 倒数第一条之前)
  ctx.setExtensionPrompt('bbs_summary', '前情提要：{{user}}刚到酒馆。', 1, 1, false, 0);
  const req = pipeline.buildTheaterRequest({
    card,
    session: savedSession,
    settings: { user_name: '旅人' },
    extensionPrompts: compat.getExtensionPrompts(),
  });
  // messages: [system, assistant(m1), system(bbs_summary), user(m2)]
  assert.strictEqual(req.messages.length, 4);
  assert.strictEqual(req.messages[2].role, 'system');
  assert.strictEqual(req.messages[2].content, '前情提要：旅人刚到酒馆。');

  // value 为空时移除槽位
  ctx.setExtensionPrompt('bbs_summary', '');
  assert.strictEqual(compat.getExtensionPrompts().length, 0);

  // generate_interceptor 调用 abort(true) 中止生成
  globalThis.__test_bbs_interceptor = async (chat, _maxCtx, abort) => {
    assert.strictEqual(chat.length, 2);
    abort(true);
  };
  const inter = await compat.runGenerateInterceptors(['__test_bbs_interceptor'], 'normal');
  assert.strictEqual(inter.aborted, true);
  delete globalThis.__test_bbs_interceptor;

  // 9. MVU <UpdateVariable> 解析与楼层变量快照隔离
  const varUtils = stCompatMod.variables;
  const initVars = varUtils.extractInitialCardVariables({
    data: {
      extensions: {
        tavern_helper: {
          variables: { stat_data: { hp: 100, gold: 10, bag: ['面包'] } },
        },
      },
      first_mes: '开场\n<UpdateVariable>_.set(\'stat_data.location\', \'新芽山谷\');</UpdateVariable>',
    },
  });
  assert.strictEqual(initVars.stat_data.hp, 100);
  assert.strictEqual(initVars.stat_data.location, '新芽山谷');

  const floor1 = varUtils.applyUpdateVariableBlock(
    initVars,
    '战斗结束！\n<UpdateVariable>\n_.set(\'stat_data.hp\', 85);\n_.assign(\'stat_data\', {"gold": 50, "mood": "兴奋"});\n_.unset(\'stat_data.bag\');\n</UpdateVariable>'
  );
  assert.strictEqual(floor1.changed, true);
  assert.strictEqual(floor1.variables.stat_data.hp, 85);
  assert.strictEqual(floor1.variables.stat_data.gold, 50);
  assert.strictEqual(floor1.variables.stat_data.mood, '兴奋');
  assert.strictEqual('bag' in floor1.variables.stat_data, false);
  // 上一楼快照绝不被原地篡改
  assert.strictEqual(initVars.stat_data.hp, 100);
  assert.deepStrictEqual(initVars.stat_data.bag, ['面包']);

  // 10. TavernHelper 运行时：getVariables / getChatMessages 范围解析 / triggerSlash('/send ...') / srcdoc 注入
  const posted = [];
  const rt = regexRenderer.createTavernHelperRuntime(
    {
      messages: [
        { message_id: 0, name: '艾琳', role: 'assistant', is_hidden: false, message: '楼0', data: initVars },
        { message_id: 1, name: '旅人', role: 'user', is_hidden: false, message: '楼1', data: initVars },
        { message_id: 2, name: '艾琳', role: 'assistant', is_hidden: false, message: '楼2', data: floor1.variables },
      ],
      currentMessageId: 2,
      lastMessageId: 2,
      chatVariables: floor1.variables,
      globalVariables: { theme: 'star' },
      charName: '艾琳',
      userName: '旅人',
    },
    (msg) => posted.push(msg)
  );

  assert.strictEqual(rt.getLastMessageId(), 2);
  assert.strictEqual(rt.getCurrentMessageId(), 2);
  assert.strictEqual(rt.substitudeMacros('{{user}}-{{char}}-{{lastMessageId}}'), '旅人-艾琳-2');
  assert.strictEqual(rt.getVariables({ type: 'chat' }).stat_data.hp, 85);
  assert.strictEqual(rt.getVariables({ type: 'message', message_id: 0 }).stat_data.hp, 100);
  assert.strictEqual(rt.getVariables({ type: 'message', message_id: -1 }).stat_data.hp, 85);
  assert.strictEqual(rt.getVariables({ type: 'message', message_id: '{{lastMessageId}}' }).stat_data.gold, 50);
  assert.strictEqual(rt.getVariables({ type: 'global' }).theme, 'star');

  const allMsgs = rt.getChatMessages('0-{{lastMessageId}}');
  assert.strictEqual(allMsgs.length, 3);
  const lastOnly = rt.getChatMessages(-1);
  assert.strictEqual(lastOnly.length, 1);
  assert.strictEqual(lastOnly[0].message, '楼2');

  rt.insertOrAssignVariables({ stat_data: { gold: 99 } }, { type: 'chat' });
  assert.strictEqual(rt.getVariables({ type: 'chat' }).stat_data.gold, 99);
  await rt.triggerSlash('/send {{user}} 查看行囊');
  assert.ok(posted.some((m) => m.type === 'veyra-theater-th-vars' && m.mode === 'assign'));
  assert.ok(posted.some((m) => m.type === 'veyra-theater-th-slash' && m.command === '/send 旅人 查看行囊'));

  const srcdoc = regexRenderer.buildSandboxedSrcdoc('<div id="s"></div>', {
    frameId: 'thf_test',
    thSnapshot: { currentMessageId: 0, lastMessageId: 0, chatVariables: { hp: 100 } },
  });
  assert.ok(srcdoc.includes('window.TavernHelper=rt'));
  assert.ok(srcdoc.includes('window._=rt._'));

  // 11. tavern_helper 双格式解析（元组数组 + 对象）与启停状态写回
  const tupleCard = {
    id: 'card_tuple',
    data: {
      extensions: {
        tavern_helper: [
          ['scripts', [
            { id: 'sc_mvu', name: '关系机制与 MVU · 国内入口', content: 'eventEmit("mvu_ready", { ok: true });', enabled: true },
            { id: 'sc_off', name: '停用脚本', content: 'console.log(1);', enabled: false },
          ]],
          ['variables', { stat_data: { bond: 30 } }],
        ],
      },
    },
  };
  const parsedTuple = varUtils.parseTavernHelperExtension(tupleCard);
  assert.strictEqual(parsedTuple.scripts.length, 2);
  assert.strictEqual(parsedTuple.scripts[0].name, '关系机制与 MVU · 国内入口');
  assert.strictEqual(parsedTuple.scripts[0].enabled, true);
  assert.strictEqual(parsedTuple.scripts[1].enabled, false);
  assert.strictEqual(parsedTuple.variables.stat_data.bond, 30);

  assert.strictEqual(varUtils.updateCardScriptEnabled(tupleCard, 'sc_mvu', false), true);
  assert.strictEqual(varUtils.parseTavernHelperExtension(tupleCard).scripts[0].enabled, false);
  assert.strictEqual(varUtils.updateCardScriptEnabled(tupleCard, 'sc_mvu', true), true);

  const objCard = {
    id: 'card_obj',
    data: {
      extensions: {
        tavern_helper: {
          scripts: [{ id: 's1', name: '模块脚本', content: 'import { x } from "./a.js"; console.log(x);', enabled: true }],
          variables: { hp: 99 },
        },
      },
    },
  };
  const parsedObj = varUtils.parseTavernHelperExtension(objCard);
  assert.strictEqual(parsedObj.scripts.length, 1);
  assert.strictEqual(parsedObj.variables.hp, 99);

  // 12. 隐藏脚本运行器 srcdoc 与 module 检测、以及跨 iframe 事件广播 + 变量热同步（无回环）
  assert.strictEqual(scriptRunnerMod.needsModuleScript('import x from "y";'), true);
  assert.strictEqual(scriptRunnerMod.needsModuleScript('console.log(getScriptName());'), false);

  const runnerDoc = scriptRunnerMod.buildRunnerSrcdoc(parsedObj.scripts[0], {
    frameId: 'thrun_1',
    snapshot: { chatVariables: { hp: 99 } },
    buildInlineBridge: regexRenderer.buildTavernHelperInlineScript,
  });
  assert.ok(runnerDoc.includes('<script type="module">'));
  assert.ok(runnerDoc.includes('getScriptId'));
  assert.ok(runnerDoc.includes('getScriptName'));
  assert.strictEqual(runnerDoc.includes('allow-same-origin'), false);

  // 模拟两个独立 iframe：后台机制脚本 runner 与前端状态栏 statusBar，通过中央总线互通且无死循环
  let statusBarReceived = null;
  let runnerEchoCount = 0;
  const busQueue = [];
  const bgRunner = regexRenderer.createTavernHelperRuntime(
    { scriptId: 'sc_mvu', scriptName: '关系机制与 MVU', chatVariables: { bond: 30 } },
    (msg) => busQueue.push({ from: 'runner', msg })
  );
  const statusBar = regexRenderer.createTavernHelperRuntime(
    { chatVariables: { bond: 30 } },
    (msg) => busQueue.push({ from: 'status', msg })
  );
  assert.strictEqual(bgRunner.getScriptId(), 'sc_mvu');
  assert.strictEqual(bgRunner.getScriptName(), '关系机制与 MVU');

  bgRunner.eventOn('mvu_ping', () => { runnerEchoCount++; });
  statusBar.eventOn('mvu_ping', (payload) => { statusBarReceived = payload; });

  bgRunner.insertOrAssignVariables({ bond: 55 }, { type: 'chat' });
  bgRunner.eventEmit('mvu_ping', { bond: 55 });

  // 父页面中央路由：转发给非发送方 iframe
  for (const item of busQueue) {
    if (item.from === 'runner' && item.msg.type === regexRenderer.VARS_MSG_TYPE) {
      statusBar._syncSnapshot({ chatVariables: { bond: 55 } });
    } else if (item.from === 'runner' && item.msg.type === regexRenderer.EMIT_MSG_TYPE) {
      statusBar._emitLocal(item.msg.event, ...item.msg.args);
    }
  }
  assert.strictEqual(runnerEchoCount, 1); // 仅本地触发一次，不回环
  assert.deepStrictEqual(statusBarReceived, { bond: 55 });
  assert.strictEqual(statusBar.getVariables({ type: 'chat' }).bond, 55);

  // 13. jquery-loader.js：只在剧场按需加载的本地 jQuery 3.7.1（伙伴模式永不触发）
  {
    const loader = require(path.join(theaterDir, 'jquery-loader.js'));
    assert.strictEqual(loader.version, '3.7.1');
    assert.ok(loader.src.endsWith('/static/theater/vendor/jquery-3.7.1.min.js'), loader.src);
    assert.strictEqual(loader.isReady(), false);
    assert.strictEqual(loader.injectedTag(), null);
    assert.strictEqual(loader.sourceText(), '');
    // 没有 document 时 ensure() 直接给 null：不发请求、不报错
    assert.strictEqual(await loader.ensure(), null);
  }

  // 14. 沙盒状态栏 iframe：引用了 $ / jQuery 才内联本地 3.7.1，且排在 TavernHelper 桥接之前
  {
    assert.strictEqual(regexRenderer.referencesJQuery('const s = `a ${b}`;'), false, '模板字符串 ${} 不算引用');
    assert.strictEqual(regexRenderer.referencesJQuery('if (/\\$/.test(raw)) {}'), false, '正则里的 \\$ 不算引用');
    assert.strictEqual(regexRenderer.referencesJQuery('const html = "<div></div>";'), false);
    assert.strictEqual(regexRenderer.referencesJQuery('$("#bar").text("x");'), true);
    assert.strictEqual(regexRenderer.referencesJQuery('jQuery(function(){ $(".hp").hide(); });'), true);
    assert.strictEqual(regexRenderer.referencesJQuery('$.getJSON("/x", function(){});'), true);

    // 假源码：沙盒 iframe 里取不到同源 <script src>，只能内联，所以断言内联内容
    const fakeJq = 'window.jQuery=window.$=function(){return {};};jQuery.fn={jquery:"3.7.1"};';

    const withJq = regexRenderer.buildSandboxedSrcdoc(
      '<div id="bar"></div><script>$("#bar").text("x");</script>',
      { frameId: 'thf_jq1', jquerySource: fakeJq }
    );
    assert.ok(withJq.includes('data-veyra-jquery'), '引用 $ 时应内联本地 jQuery');
    assert.ok(withJq.includes('jQuery.fn={jquery:"3.7.1"}'), '源码必须真的内联进 srcdoc');
    assert.strictEqual(/<script[^>]*data-veyra-jquery[^>]*src=/.test(withJq), false, '不要再用外链 src');
    assert.ok(
      withJq.indexOf('data-veyra-jquery') < withJq.indexOf('data-veyra-tavern-helper'),
      'jQuery 必须排在 TavernHelper 桥接之前，否则桥接里的 $ 兜底桩会顶掉真 jQuery'
    );

    const noJq = regexRenderer.buildSandboxedSrcdoc('<div id="bar"></div>', {
      frameId: 'thf_jq2',
      jquerySource: fakeJq,
    });
    assert.strictEqual(noJq.includes('data-veyra-jquery'), false, '没引用 $ 就不该白塞 87KB');

    // 没取到源码（fetch 失败）时给空串，桥接的 $ 兜底桩顶上，卡脚本不至于直接崩
    const noSource = regexRenderer.buildSandboxedSrcdoc('<script>$(function(){});</script>', { frameId: 'thf_jq3' });
    assert.strictEqual(noSource.includes('data-veyra-jquery'), false);
    assert.ok(noSource.includes('data-veyra-tavern-helper'));

    const optedOut = regexRenderer.buildSandboxedSrcdoc('<script>$(function(){});</script>', {
      frameId: 'thf_jq4',
      jquery: false,
      jquerySource: fakeJq,
    });
    assert.strictEqual(optedOut.includes('data-veyra-jquery'), false);

    // 完整 html 文档分支同样要注入
    const fullDoc = regexRenderer.buildSandboxedSrcdoc(
      '<!DOCTYPE html><html><head><title>t</title></head><body><script>$("body").show();</script></body></html>',
      { frameId: 'thf_jq5', jquerySource: fakeJq }
    );
    assert.ok(fullDoc.includes('data-veyra-jquery'));
    assert.ok(fullDoc.indexOf('data-veyra-jquery') < fullDoc.indexOf('</head>'));
  }

  // 15. tavern_helper 隐藏沙盒脚本：引用 $ 时同样内联本地 jQuery，且排在桥接脚本之前
  {
    const fakeJq = 'window.jQuery=window.$=function(){return {};};';
    const jqScript = scriptRunnerMod.buildRunnerSrcdoc(
      { id: 'sc_jq', name: '带 jQuery 的脚本', content: '$(".hp").text("ok");' },
      { frameId: 'thrun_jq', jquerySource: fakeJq }
    );
    assert.ok(jqScript.includes('data-veyra-jquery'), '脚本引用 $ 时应内联本地 jQuery');
    assert.ok(jqScript.includes('window.jQuery=window.$=function(){return {};};'));
    assert.ok(jqScript.indexOf('data-veyra-jquery') < jqScript.indexOf('data-veyra-tavern-helper'));

    const plainScript = scriptRunnerMod.buildRunnerSrcdoc(
      { id: 'sc_plain', name: '普通脚本', content: 'console.log("hi");' },
      { frameId: 'thrun_plain', jquerySource: fakeJq }
    );
    assert.strictEqual(plainScript.includes('data-veyra-jquery'), false);

    // 源码里带 </script> 时必须转义，不能把 srcdoc 里的脚本标签提前闭合
    const closing = scriptRunnerMod.buildRunnerSrcdoc(
      { id: 'sc_close', name: '转义', content: '$(function(){});' },
      { frameId: 'thrun_close', jquerySource: 'var s = "</script>";' }
    );
    assert.ok(closing.includes('<\\/script>'), '源码里的 </script> 要转义');
  }

  // 16. lorebook-engine：归一化 / 关键词 / 四种 selectiveLogic / 递归 / 预算 / atDepth
  {
    const lb = require(path.join(theaterDir, 'lorebook-engine.js'));

    // 数组与字典两种 entries；空关键词过滤；disable 与 enabled 的优先级；位置与角色映射
    const fromDict = lb.normalizeLorebookEntries({
      entries: {
        '1': { key: ['B'], content: 'b', position: 1, order: 5 },
        '0': { keys: ['A', ''], keysecondary: ['x'], content: 'a', disable: true, depth: 2, role: 1 },
      },
    });
    assert.strictEqual(fromDict.length, 2);
    assert.deepStrictEqual(fromDict[0].keys, ['A'], '空关键词要被过滤，字典按数字序展开');
    assert.strictEqual(fromDict[0].enabled, false, 'disable: true 等价于停用');
    assert.strictEqual(fromDict[0].depth, 2);
    assert.strictEqual(fromDict[0].role, 'user');
    assert.strictEqual(fromDict[0].selective, true, '有次级关键词时默认 selective');
    assert.strictEqual(fromDict[1].position, 'after_char');
    assert.strictEqual(fromDict[1].order, 5);

    const fromArr = lb.normalizeLorebookEntries({
      entries: [
        { content: 'c', enabled: false },
        { content: 'd', disable: false, enabled: false },
        { content: 'e', position: 'at_depth', extensions: { depth: 6, role: 'assistant' } },
      ],
    });
    assert.strictEqual(fromArr[0].enabled, false, 'enabled: false 生效');
    assert.strictEqual(fromArr[1].enabled, true, 'disable 是布尔时优先于 enabled');
    assert.strictEqual(fromArr[2].position, 'at_depth');
    assert.strictEqual(fromArr[2].depth, 6);
    assert.strictEqual(fromArr[2].role, 'assistant');
    assert.strictEqual(fromArr[2].order, 100, '缺省插入顺序 100');

    // 关键词：普通子串（可大小写敏感）与 /pattern/flags 正则，坏正则不抛
    assert.strictEqual(lb.matchKeyword('一条龙飞过', '龙', false), true);
    assert.strictEqual(lb.matchKeyword('一条龙飞过', '龍', false), false);
    assert.strictEqual(lb.matchKeyword('Dragon', 'dragon', false), true);
    assert.strictEqual(lb.matchKeyword('Dragon', 'dragon', true), false);
    assert.strictEqual(lb.matchKeyword('龙族骑士', '/龙{1,2}族/i', false), true);
    assert.strictEqual(lb.matchKeyword('abc', '/(/', false), false, '坏正则返回 false 不抛');

    // 四种 selectiveLogic（主关键词「甲」命中，次关键词 乙/丙）
    const logicBook = (logic) => ({
      enabled: true,
      entries: [{
        keys: ['甲'],
        secondary_keys: ['乙', '丙'],
        selectiveLogic: logic,
        content: `logic${logic}`,
        position: 1,
      }],
    });
    const hit = (logic, text) => lb.evaluateLorebooks({
      books: [logicBook(logic)],
      messages: [{ role: 'user', content: text }],
      scanDepth: 4,
    }).activatedCount;
    assert.strictEqual(hit(0, '甲丙'), 1, 'AND_ANY：任一命中');
    assert.strictEqual(hit(0, '甲'), 0, 'AND_ANY：一个都不中');
    assert.strictEqual(hit(1, '甲丙'), 1, 'NOT_ALL：没全中');
    assert.strictEqual(hit(1, '甲乙丙'), 0, 'NOT_ALL：全中');
    assert.strictEqual(hit(2, '甲'), 1, 'NOT_ANY：一个都没中');
    assert.strictEqual(hit(2, '甲丙'), 0, 'NOT_ANY：中了一个');
    assert.strictEqual(hit(3, '甲乙丙'), 1, 'AND_ALL：全中');
    assert.strictEqual(hit(3, '甲丙'), 0, 'AND_ALL：缺一个');

    // 递归扫描：A 命中后它的正文里有 B 的关键词
    const recursionBook = {
      enabled: true,
      entries: [
        { keys: ['龙'], content: '龙会提到古堡', order: 1 },
        { keys: ['古堡'], content: '古堡在山上', order: 2 },
      ],
    };
    const cyclicBook = {
      enabled: true,
      entries: [
        { keys: ['甲'], content: '甲提到乙', order: 1 },
        { keys: ['乙'], content: '乙提到甲', order: 2 },
      ],
    };
    const recursive = lb.evaluateLorebooks({
      books: [recursionBook],
      messages: [{ role: 'user', content: '一条龙飞过' }],
      scanDepth: 4,
    });
    assert.strictEqual(recursive.activatedCount, 2, '递归扫描要能激活第二层词条');
    const noRecursive = lb.evaluateLorebooks({
      books: [recursionBook],
      messages: [{ role: 'user', content: '一条龙飞过' }],
      scanDepth: 4,
      recursiveScanning: false,
    });
    assert.strictEqual(noRecursive.activatedCount, 1);
    const cyclic = lb.evaluateLorebooks({
      books: [cyclicBook],
      messages: [{ role: 'user', content: '甲' }],
      scanDepth: 4,
      maxRecursionDepth: 8,
    });
    assert.strictEqual(cyclic.activatedCount, 2, '互相引用不能无限递归');

    // token 预算：constant 优先，其次 order 从大到小；每条 24 字 ≈ 10 token
    const budgetBook = {
      enabled: true,
      entries: [
        { keys: ['k'], content: '低优先级'.repeat(6), order: 1 },
        { keys: ['k'], content: '高优先级'.repeat(6), order: 50 },
        { constant: true, content: '常驻设定'.repeat(6), order: 0 },
      ],
    };
    const budgeted = lb.evaluateLorebooks({
      books: [budgetBook],
      messages: [{ role: 'user', content: 'k' }],
      scanDepth: 4,
      tokenBudget: 25,
    });
    assert.strictEqual(budgeted.activatedCount, 2, '超预算的词条要被丢掉');
    assert.deepStrictEqual(budgeted.beforeChar, ['常驻设定'.repeat(6), '高优先级'.repeat(6)]);

    // at_depth 分组
    const depthBook = {
      enabled: true,
      entries: [
        { keys: ['雾'], content: '深度系统', position: 4, depth: 1, role: 0, order: 3 },
        { keys: ['雾'], content: '深度用户', position: 4, depth: 2, role: 1, order: 1 },
      ],
    };
    const depthRes = lb.evaluateLorebooks({
      books: [depthBook],
      messages: [{ role: 'user', content: '起雾了' }],
      scanDepth: 4,
    });
    assert.strictEqual(depthRes.atDepth.length, 2);
    assert.strictEqual(depthRes.atDepth[0].depth, 2, '组内按 order 升序');
    assert.strictEqual(depthRes.atDepth[0].role, 'user');
    assert.strictEqual(depthRes.atDepth[1].role, 'system');

    // 角色卡内嵌 character_book 自动生效，且 scope 绑定判断正确
    const cardWithBook = {
      id: 'card_lb',
      data: {
        name: '露',
        character_book: { entries: [{ keys: ['灯塔'], content: '内嵌世界书' }] },
      },
    };
    const embedded = lb.evaluateLorebooks({
      books: [],
      card: cardWithBook,
      messages: [{ role: 'user', content: '灯塔亮着' }],
      scanDepth: 4,
    });
    assert.deepStrictEqual(embedded.beforeChar, ['内嵌世界书']);

    const boundBook = {
      enabled: true,
      scope: 'character',
      character_ids: ['card_other'],
      entries: [{ keys: ['灯塔'], content: '别的卡的书' }],
    };
    const notBound = lb.evaluateLorebooks({
      books: [boundBook],
      card: cardWithBook,
      messages: [{ role: 'user', content: '灯塔亮着' }],
      scanDepth: 4,
    });
    assert.strictEqual(notBound.activatedCount, 1, '只算内嵌的，不串别的卡');
  }

  // 17. prompt-pipeline：世界书接进最终请求（before/after 位置 + atDepth 插入）
  {
    const lb = require(path.join(theaterDir, 'lorebook-engine.js'));
    const seatBook = {
      id: 'lb_seat',
      name: '站位',
      enabled: true,
      scope: 'global',
      entries: [
        { keys: ['雾'], content: '雾里有灯', position: 0, order: 1 },
        { keys: ['雾'], content: '雾散了', position: 1, order: 2 },
        { keys: ['雾'], content: '深度插话', position: 4, depth: 1, role: 2, order: 3 },
      ],
    };
    const seatCard = { id: 'card_seat', data: { name: '露', description: '守灯塔的人' } };
    const seatSession = {
      messages: [
        { role: 'user', content: '外面起雾了' },
        { role: 'assistant', content: '嗯，灯塔会亮。' },
      ],
    };
    const built = pipeline.buildTheaterRequest({
      card: seatCard,
      session: seatSession,
      settings: {},
      lorebooks: [seatBook],
      evaluateLorebooks: lb.evaluateLorebooks,
    });
    const sys = built.messages[0].content;
    assert.ok(sys.includes('雾里有灯'), 'beforeChar 要进系统提示');
    assert.ok(sys.includes('雾散了'), 'afterChar 要进系统提示');
    assert.ok(sys.indexOf('雾里有灯') < sys.indexOf('守灯塔的人'), 'worldInfoBefore 在角色设定之前');
    assert.ok(sys.indexOf('雾散了') > sys.indexOf('守灯塔的人'), 'worldInfoAfter 在角色设定之后');
    // 深度插话：历史 2 条，depth 1 → 插在最后一条之前（system 之后第 2 条）
    assert.strictEqual(built.messages.length, 4);
    assert.strictEqual(built.messages[2].content, '深度插话');
    assert.strictEqual(built.messages[2].role, 'assistant');
    assert.strictEqual(built.messages[3].content, '嗯，灯塔会亮。');

    // 没有世界书时保持原样（零回归）
    const plainBuilt = pipeline.buildTheaterRequest({ card: seatCard, session: seatSession, settings: {} });
    assert.strictEqual(plainBuilt.messages.length, 3);
    assert.ok(!plainBuilt.messages[0].content.includes('雾里'));
  }

  // 18. preset-engine：酒馆预设解析（character_id 100001 / order.enabled 覆盖 / marker 展开 / 混合深度）
  {
    const presetEngine = require(path.join(theaterDir, 'preset-engine.js'));
    const stPreset = {
      temperature: 0.9,
      top_p: 0.95,
      openai_max_tokens: 2048,
      openai_max_context: 32768,
      prompts: [
        { identifier: 'main', name: 'Main', role: 'system', content: '主提示 {{char}}', enabled: true },
        { identifier: 'worldInfoBefore', content: '', enabled: true },
        { identifier: 'chatHistory', enabled: true },
        { identifier: 'jailbreak', role: 'system', content: '', enabled: true },
        { identifier: 'nsfw', role: 'system', content: '防八股', enabled: false },
        { identifier: 'depthNote', role: 'user', content: '深度注入', injection_position: 1, injection_depth: 2, injection_order: 5, enabled: true },
      ],
      prompt_order: [
        { character_id: 100000, order: [{ identifier: 'main', enabled: true }] },
        {
          character_id: 100001,
          order: [
            { identifier: 'main', enabled: true },
            { identifier: 'worldInfoBefore', enabled: true },
            { identifier: 'chatHistory', enabled: true },
            { identifier: 'depthNote', enabled: true },
            { identifier: 'nsfw', enabled: true },
            { identifier: 'jailbreak', enabled: false },
          ],
        },
      ],
    };
    const parsed = presetEngine.parseSillyTavernPreset(stPreset, '导入预设');
    assert.strictEqual(parsed.name, '导入预设');
    assert.strictEqual(parsed.temperature, 0.9);
    assert.strictEqual(parsed.top_p, 0.95);
    assert.strictEqual(parsed.max_tokens, 2048, 'openai_max_tokens 映射成 max_tokens');
    assert.strictEqual(parsed.max_context, 32768);
    assert.strictEqual(parsed.prompt_order.length, 6, '必须用 character_id 100001 那份顺序');
    assert.strictEqual(parsed.raw.openai_max_tokens, 2048, '原始 JSON 完整保留');
    assert.strictEqual(parsed.prompts.length, 6);

    const card = {
      data: {
        name: '白百合',
        description: '安静的少女',
        personality: '内向',
        scenario: '教室',
        mes_example: '<START>',
        post_history_instructions: '不要出戏',
      },
    };
    const historyMessages = [
      { role: 'user', content: '早' },
      { role: 'assistant', content: '早呀' },
      { role: 'user', content: '今天去哪' },
    ];
    const lorebookResult = {
      beforeChar: ['世界书前'],
      afterChar: ['世界书后'],
      atDepth: [{ depth: 1, role: 'system', content: '世界书深度', order: 10 }],
    };
    const built = presetEngine.buildMessagesWithPreset({
      preset: parsed,
      card,
      historyMessages,
      userPersona: '我是旅人',
      lorebookResult,
      extensionPrompts: [{ value: '扩展注入', depth: 2, role: 'system' }],
      substituteParams: (s) => String(s || '').replace(/\{\{char\}\}/g, '白百合'),
    });

    assert.strictEqual(built.messages[0].content, '主提示 白百合', '普通条目按顺序展开并替换宏');
    assert.strictEqual(built.messages[1].content, '世界书前', 'worldInfoBefore marker');
    // 历史 + 三类深度条目（世界书 atDepth / 扩展注入 / 预设 @depth）按 depth 合并
    const chat = built.messages.slice(2, 8).map((m) => m.content);
    assert.deepStrictEqual(chat, ['早', '扩展注入', '深度注入', '早呀', '世界书深度', '今天去哪']);
    assert.strictEqual(built.messages[8].content, '防八股', 'order.enabled 覆盖 prompt.enabled');
    assert.strictEqual(built.messages.some((m) => m.content === '不要出戏'), false, 'jailbreak 被 order 关掉');
    assert.strictEqual(built.samplingParams.temperature, 0.9);
    assert.strictEqual(built.samplingParams.top_p, 0.95);
    assert.strictEqual(built.samplingParams.max_tokens, 2048);
    assert.strictEqual('top_k' in built.samplingParams, false, '未定义的采样参数不传');

    // jailbreak 打开且正文为空时回落到角色卡的 post_history_instructions
    const jailbreakOn = presetEngine.buildMessagesWithPreset({
      preset: Object.assign({}, parsed, {
        prompt_order: [{ identifier: 'jailbreak', enabled: true }],
      }),
      card,
      historyMessages,
      substituteParams: (s) => String(s || ''),
    });
    assert.strictEqual(jailbreakOn.messages[0].content, '不要出戏');

    // 预设大全导出格式（{ presets: { name: {...} } }）
    const bundled = presetEngine.parseSillyTavernPreset({ presets: { 我的预设: { temperature: 0.5, prompts: [] } } });
    assert.strictEqual(bundled.name, '我的预设');
    assert.strictEqual(bundled.temperature, 0.5);
  }

  // 19. prompt-pipeline：选中预设后走 buildMessagesWithPreset，并把采样参数带进请求
  {
    const presetEngine = require(path.join(theaterDir, 'preset-engine.js'));
    const preset = {
      id: 'ps_1',
      name: '测试预设',
      temperature: 0.65,
      top_p: 0.8,
      max_tokens: 1024,
      prompts: [
        { identifier: 'main', role: 'system', content: '预设主提示' },
        { identifier: 'chatHistory', enabled: true },
      ],
      prompt_order: [{ identifier: 'main', enabled: true }, { identifier: 'chatHistory', enabled: true }],
    };
    const card = { data: { name: '露', description: '守灯塔的人' } };
    const session = { messages: [{ role: 'user', content: '你好' }] };
    const withPreset = pipeline.buildTheaterRequest({
      card,
      session,
      settings: { model: 'rp-model', temperature: 1.2 },
      preset,
      evaluateLorebooks: (() => { throw new Error('不该走到世界书引擎'); }),
    });
    assert.deepStrictEqual(withPreset.messages, [
      { role: 'system', content: '预设主提示' },
      { role: 'user', content: '你好' },
    ]);
    assert.strictEqual(withPreset.sampling.temperature, 0.65, '预设采样覆盖剧场设置');
    assert.strictEqual(withPreset.sampling.top_p, 0.8);
    assert.strictEqual(withPreset.sampling.max_tokens, 1024);
    assert.strictEqual(withPreset.sampling.model, 'rp-model');

    // 没有预设时仍走默认管线（零回归）
    const noPreset = pipeline.buildTheaterRequest({ card, session, settings: { temperature: 1.2 } });
    assert.strictEqual(noPreset.sampling.temperature, 1.2);
    assert.ok(noPreset.messages[0].content.includes('守灯塔的人'));
  }

  // 20. 预设列表标题：优先 prompts[].name，其次标准 marker 中文名，最后才退到 identifier（UUID）
  {
    const presetEngine = require(path.join(theaterDir, 'preset-engine.js'));
    const uuid = '9f1c2b3d-4e5f-6789-abcd-ef0123456789';
    const preset = {
      prompts: [
        { identifier: uuid, name: '我的文笔块', content: '正文', role: 'system', injection_position: 0 },
        { identifier: 'main', name: 'Main Prompt', content: '主', role: 'system' },
        { identifier: 'charDescription', name: '', content: '描述' },
        { identifier: 'worldInfoBefore', content: '' },
        { identifier: 'chatHistory' },
        { identifier: 'jailbreak', content: '' },
        { identifier: 'post_history_instructions', content: '' },
        { identifier: 'scenario' },
        { identifier: 'personaDescription' },
        { identifier: 'dialogueExamples' },
        { identifier: 'charPersonality' },
        { identifier: 'no-name-custom-marker' },
      ],
      prompt_order: [
        { identifier: uuid, enabled: true },
        { identifier: 'main', enabled: true },
      ],
    };

    // 自定义块显示 name，绝不显示 UUID
    assert.strictEqual(presetEngine.presetPromptTitle(preset, uuid), '我的文笔块');
    // 有 name 就用 name（哪怕它是标准 marker）
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'main'), 'Main Prompt');
    // 没 name 的标准 marker 用中文兜底
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'charDescription'), '角色描述');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'charPersonality'), '角色性格');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'scenario'), '场景设定');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'personaDescription'), '玩家人设');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'worldInfoBefore'), '世界书（前）');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'worldInfoAfter'), '世界书（后）');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'dialogueExamples'), '对话示例');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'chatHistory'), '聊天历史');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'jailbreak'), '后置指令');
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'post_history_instructions'), '后置指令');
    // 没有 name 也不是标准 marker：才退到 identifier
    assert.strictEqual(presetEngine.presetPromptTitle(preset, 'no-name-custom-marker'), 'no-name-custom-marker');

    // 导入解析必须原样保留 name / role / injection_position（标题才能显示出来）
    const parsed = presetEngine.parseSillyTavernPreset({
      prompts: [
        { identifier: uuid, name: '我的文笔块', content: '正文', role: 'assistant', injection_position: 1, injection_depth: 3 },
        { identifier: 'main', content: '主提示' },
      ],
    }, '导入预设');
    const kept = parsed.prompts.find((p) => p.identifier === uuid);
    assert.strictEqual(kept.name, '我的文笔块');
    assert.strictEqual(kept.role, 'assistant');
    assert.strictEqual(kept.injection_position, 1);
    assert.strictEqual(kept.injection_depth, 3);
    assert.strictEqual(presetEngine.presetPromptTitle(parsed, uuid), '我的文笔块');
  }

  // 21. 内嵌 character_book 提取成世界书：source_card_id、老卡补提取、去重注入、词条开关
  {
    const lb = require(path.join(theaterDir, 'lorebook-engine.js'));
    const card = {
      id: 'card_emb',
      data: {
        name: '白百合',
        character_book: {
          name: '白百合设定集',
          entries: [
            { keys: ['教室'], comment: '教室场景', content: '教室在二楼', insertion_order: 900, position: 1 },
            { key: ['樱花'], content: '校门口的樱花树', constant: true },
            { keys: ['社团'], content: '被手动停用的词条', disable: true },
            { keys: ['旧宅'], secondary_keys: ['夜'], content: '旧宅设定', position: 4, depth: 2 },
          ],
        },
      },
    };

    const book = lb.extractCardLorebook(card);
    assert.strictEqual(book.scope, 'character');
    assert.deepStrictEqual(book.character_ids, ['card_emb']);
    assert.strictEqual(book.source_card_id, 'card_emb', '必须记住来源角色卡 ID');
    assert.strictEqual(book.name, '白百合设定集');
    assert.strictEqual(book.enabled, true);
    assert.strictEqual(book.entries.length, 4, '词条要整份提取');
    assert.strictEqual(book.entries[0].comment, '教室场景', 'comment 原样保留');
    assert.strictEqual(book.entries[0].insertion_order, 900);
    assert.strictEqual(book.entries[3].depth, 2);

    // 无内嵌 / 空词条 → 不生成世界书
    assert.strictEqual(lb.extractCardLorebook({ id: 'c2', data: { name: 'x' } }), null);
    assert.strictEqual(lb.extractCardLorebook({ id: 'c3', data: { name: 'y', character_book: { entries: [] } } }), null);

    // 没写 name 时用「角色名 · 角色世界书」
    const unnamed = lb.extractCardLorebook({
      id: 'card_unnamed',
      data: { name: '露', character_book: { entries: [{ keys: ['灯塔'], content: '灯塔' }] } },
    });
    assert.strictEqual(unnamed.name, '露 · 角色世界书');

    // 老卡补提取：库里没有就待补；有（含软删除）就跳过
    assert.deepStrictEqual(lb.findCardsNeedingExtraction([card], []).map((c) => c.id), ['card_emb']);
    assert.deepStrictEqual(lb.findCardsNeedingExtraction([card], [{ id: 'lb1', source_card_id: 'card_emb' }]), []);
    assert.deepStrictEqual(
      lb.findCardsNeedingExtraction([card], [{ id: 'lb1', source_card_id: 'card_emb', deleted: true }]),
      [],
      '软删除也算已提取过'
    );
    assert.strictEqual(lb.hasLorebookForCard([{ id: 'x', source_card_id: 'card_emb', deleted: true }], 'card_emb'), true);

    // 提取后：完全以库里那份为准，卡内 character_book 不再重复读
    const stored = {
      id: 'lb_emb',
      name: book.name,
      scope: 'character',
      character_ids: ['card_emb'],
      source_card_id: 'card_emb',
      enabled: true,
      entries: book.entries,
    };
    const messages = [{ role: 'user', content: '教室里的樱花和旧宅' }];
    const extractedRes = lb.evaluateLorebooks({ books: [stored], card, messages, scanDepth: 4 });
    const embeddedFallback = lb.evaluateLorebooks({ books: [], card, messages, scanDepth: 4 });
    assert.strictEqual(extractedRes.activatedCount, 2, '教室（关键词）+ 樱花（常驻）');
    assert.strictEqual(embeddedFallback.activatedCount, 2, '没提取时仍读内嵌（兜底路径）');
    const joined = extractedRes.beforeChar.concat(extractedRes.afterChar)
      .concat(extractedRes.atDepth.map((d) => d.content));
    assert.strictEqual(joined.filter((c) => c === '教室在二楼').length, 1, '同一批词条不能注入两遍');

    // 库里那条被停用 / 软删除后，卡内那份也不能偷偷复活
    const disabled = lb.evaluateLorebooks({
      books: [Object.assign({}, stored, { enabled: false })], card, messages, scanDepth: 4,
    });
    assert.strictEqual(disabled.activatedCount, 0, '停用世界书 = 这批词条彻底不注入');
    const deleted = lb.evaluateLorebooks({
      books: [Object.assign({}, stored, { deleted: true })], card, messages, scanDepth: 4,
    });
    assert.strictEqual(deleted.activatedCount, 0, '软删除后同样不注入');

    // 手动关掉单条词条要真的生效
    const oneOff = Object.assign({}, stored, {
      entries: stored.entries.map((e, i) => (i === 0 ? Object.assign({}, e, { disable: true, enabled: false }) : e)),
    });
    const oneOffRes = lb.evaluateLorebooks({ books: [oneOff], card, messages, scanDepth: 4 });
    assert.strictEqual(oneOffRes.activatedCount, 1);
    assert.strictEqual(oneOffRes.afterChar.indexOf('教室在二楼'), -1, '关掉的词条不能再出现');

    // 词条标题与位置标签
    assert.strictEqual(lb.entryTitle(book.entries[0], 0), '教室场景');
    assert.strictEqual(lb.entryTitle({ keys: ['a', 'b'], content: 'x' }, 0), 'a, b');
    assert.strictEqual(lb.entryTitle({ content: 'x' }, 0), '未命名词条');
    assert.strictEqual(lb.entryPositionLabel(book.entries[0]), '角色定义后 · 顺序 900');
    assert.strictEqual(lb.entryPositionLabel(book.entries[3]), '深度 @2');
    assert.strictEqual(lb.entryPositionLabel(book.entries[1]), '角色定义前 · 顺序 100');
  }

  // 22. msg-edit：编辑用户消息「保存并重新生成」要截断后续楼层并标记重新生成
  {
    const msgEdit = require(path.join(theaterDir, 'msg-edit.js'));
    const mkMessages = () => ([
      { id: 'm1', role: 'user', content: '原来的话', variables: { bond: 10 } },
      { id: 'm2', role: 'assistant', content: '回复一', swipes: ['回复一', '回复一备选'], swipe_id: 1, variables: { bond: 30 } },
      { id: 'm3', role: 'user', content: '后来又说', variables: { bond: 40 } },
      { id: 'm4', role: 'assistant', content: '回复二' },
    ]);

    // 用户消息 + 重新生成：截断该楼之后的所有楼层，变量回滚到编辑楼层
    const m1 = mkMessages();
    const r1 = msgEdit.applyMessageEdit({ messages: m1, index: 0, content: '改过的话', mode: 'regenerate' });
    assert.strictEqual(r1.ok, true);
    assert.strictEqual(r1.shouldRegenerate, true, '用户消息必须触发生成');
    assert.strictEqual(r1.removedCount, 3);
    assert.strictEqual(m1.length, 1, '后续楼层要全删掉');
    assert.strictEqual(m1[0].content, '改过的话');
    assert.deepStrictEqual(r1.variables, { bond: 10 }, '楼层变量回滚到编辑楼层');

    // 仅保存：不截断、不生成，但 content 与当前 swipe 都要同步
    const m2 = mkMessages();
    const r2 = msgEdit.applyMessageEdit({ messages: m2, index: 1, content: '改过的回复', mode: 'save' });
    assert.strictEqual(r2.shouldRegenerate, false);
    assert.strictEqual(r2.removedCount, 0);
    assert.strictEqual(m2.length, 4, '仅保存不能删楼层');
    assert.strictEqual(m2[1].content, '改过的回复');
    assert.strictEqual(m2[1].swipes[1], '改过的回复', '当前 swipe 要一起改');
    assert.strictEqual(m2[1].swipes[0], '回复一', '其它 swipe 不动');

    // 用户消息仅保存：同样不删后续、不生成
    const m3 = mkMessages();
    const r3 = msgEdit.applyMessageEdit({ messages: m3, index: 0, content: '只改错别字', mode: 'save' });
    assert.strictEqual(r3.shouldRegenerate, false);
    assert.strictEqual(m3.length, 4);
    assert.strictEqual(m3[0].content, '只改错别字');

    // 对 AI 楼层请求 regenerate 也只改文本（AI 楼层不触发重新生成）
    const m4 = mkMessages();
    const r4 = msgEdit.applyMessageEdit({ messages: m4, index: 1, content: 'x', mode: 'regenerate' });
    assert.strictEqual(r4.shouldRegenerate, false);
    assert.strictEqual(m4.length, 4);

    // 越界下标不炸
    const r5 = msgEdit.applyMessageEdit({ messages: [], index: 3, content: 'x', mode: 'regenerate' });
    assert.strictEqual(r5.ok, false);
    assert.strictEqual(r5.shouldRegenerate, false);
    assert.strictEqual(r5.removedCount, 0);

    // 变量回滚工具：没有楼层变量时给空对象
    assert.deepStrictEqual(msgEdit.resolveFloorVariables([{ role: 'user', content: 'a' }], 0), {});
    assert.deepStrictEqual(msgEdit.resolveFloorVariables([], 0), {});
  }

  // 23. MVU 世界书桥接：快照含停用词条（[InitVar]）+ TavernHelper 读取 API
  {
    const lb = require(path.join(theaterDir, 'lorebook-engine.js'));
    const books = [
      {
        id: 'lb_main', name: '主世界书', scope: 'character', character_ids: ['card_x'],
        source_card_id: 'card_x', enabled: true,
        entries: [
          { comment: '[InitVar] 初始变量', content: '{}', disable: true, constant: true, key: [] },
          { keys: ['灯塔'], content: '灯塔设定', position: 'before_char' },
        ],
      },
      { id: 'lb_extra', name: '附加世界书', scope: 'character', character_ids: ['card_x'], enabled: true, entries: [{ keys: ['a'], content: 'b' }] },
      { id: 'lb_global', name: '全局书', scope: 'global', enabled: true, entries: [{ keys: ['g'], content: 'h' }] },
      { id: 'lb_off', name: '停用全局书', scope: 'global', enabled: false, entries: [{ keys: ['x'], content: 'y' }] },
      { id: 'lb_del', name: '已删除', scope: 'global', enabled: true, deleted: true, entries: [] },
    ];
    const snap = lb.buildWorldbookSnapshot(books, { id: 'card_x', data: { name: '卡' } });
    assert.strictEqual(snap.primaryName, '主世界书', 'source_card_id 命中的优先当主世界书');
    assert.deepStrictEqual(snap.additionalNames, ['附加世界书']);
    assert.deepStrictEqual(snap.globalNames, ['全局书'], '停用的全局书不进列表');
    assert.strictEqual(Object.keys(snap.booksByName).indexOf('已删除'), -1, '软删除的书不带');

    const mainEntries = snap.booksByName['主世界书'];
    assert.strictEqual(mainEntries.length, 2, '停用词条（[InitVar]）也必须带上');
    const initVar = mainEntries[0];
    assert.strictEqual(initVar.enabled, false);
    assert.strictEqual(initVar.disable, true, '新旧字段都要有');
    assert.strictEqual(initVar.constant, true);
    assert.strictEqual(initVar.name, '[InitVar] 初始变量');
    assert.strictEqual(initVar.comment, '[InitVar] 初始变量');
    assert.deepStrictEqual(initVar.keys, []);
    assert.deepStrictEqual(initVar.key, []);
    assert.deepStrictEqual(initVar.secondary_keys, []);
    assert.strictEqual(initVar.strategy.type, 'constant');
    assert.deepStrictEqual(initVar.strategy.keys_secondary.keys, []);
    assert.strictEqual(mainEntries[1].strategy.type, 'selective');

    const rt = regexRenderer.createTavernHelperRuntime({ worldbooks: snap }, () => {});
    assert.deepStrictEqual(rt.getCharWorldbookNames('current'), {
      primary: '主世界书',
      additional: ['附加世界书'],
    });
    assert.strictEqual(rt.getCurrentCharPrimaryLorebook(), '主世界书');
    assert.deepStrictEqual(rt.getGlobalWorldbookNames(), ['全局书'], '停用的全局书不算启用');
    assert.deepStrictEqual(
      rt.getWorldbookNames(),
      ['主世界书', '附加世界书', '全局书', '停用全局书'],
      'booksByName 收录所有未删除的世界书（启停由 globalNames/条目控制）'
    );
    assert.deepStrictEqual(rt.getLorebooks(), rt.getWorldbookNames(), 'getLorebooks 是别名');

    const got = await rt.getWorldbook('主世界书');
    assert.strictEqual(got.length, 2);
    assert.strictEqual(got[0].disable, true, '被停用的 [InitVar] 也要读得到');
    got[0].content = 'mutated';
    assert.strictEqual((await rt.getWorldbook('主世界书'))[0].content, '{}', '必须返回深拷贝');
    assert.deepStrictEqual(await rt.getLorebookEntries('没有这本'), []);
    assert.strictEqual(await rt.getChatWorldbookName('current'), '主世界书');

    // 快照热更新：广播新快照后 iframe 内的 API 立刻跟着变
    rt._syncSnapshot({ worldbooks: { primaryName: '附加世界书', additionalNames: [], globalNames: [], booksByName: { '附加世界书': [] } } });
    assert.strictEqual(rt.getCurrentCharPrimaryLorebook(), '附加世界书');
  }

  // 24. Git 扩展离线包：loading_order 计划、Blob URL 入口、fetch 命中缓存文件
  {
    require(path.join(theaterDir, 'theater-extensions.js'));
    const helpers = globalThis.VeyraTheater.extensionsOffline;
    assert.ok(helpers && typeof helpers.buildOfflineExtensionPlan === 'function');

    assert.strictEqual(helpers.stripVer('dist/index.js?ver=1.3.5'), 'dist/index.js');
    assert.strictEqual(helpers.stripVer('/dist/a.css#x'), 'dist/a.css');

    const records = [
      { id: 'ext_b', enabled: true, meta: { id: 'ext_b', js: 'dist/index.js?ver=2', css: 'dist/index.css', loading_order: 200 }, files: { 'dist/index.js': 'code-b', 'dist/index.css': 'css-b' } },
      { id: 'ext_a', enabled: true, meta: { id: 'ext_a', js: 'index.js', loading_order: 50 }, files: { 'index.js': 'code-a' } },
      { id: 'ext_off', enabled: false, meta: { id: 'ext_off', js: 'x.js', loading_order: 1 }, files: { 'x.js': 'code-off' } },
      { id: 'ext_nocode', enabled: true, meta: { id: 'ext_nocode', js: 'missing.js', loading_order: 10 }, files: {} },
    ];
    const plan = helpers.buildOfflineExtensionPlan(records);
    assert.deepStrictEqual(plan.map((p) => p.id), ['ext_a', 'ext_b'], '按 loading_order 升序，跳过停用与缺入口代码的');
    assert.strictEqual(plan[1].jsPath, 'dist/index.js', '入口路径剥掉 ?ver=');
    assert.strictEqual(plan[1].css, 'css-b');

    const created = [];
    const fakeUrl = {
      createObjectURL: (blob) => { created.push(blob); return 'blob:veyra-test'; },
      revokeObjectURL: () => {},
    };
    const blobUrl = helpers.createExtensionBlobUrl('code-a', { URL: fakeUrl, Blob: globalThis.Blob });
    assert.strictEqual(blobUrl, 'blob:veyra-test');
    assert.strictEqual(created.length, 1, '入口代码必须走 Blob URL');

    globalThis.__VEYRA_OFFLINE_EXT_FILES__ = {
      ext_b: { 'dist/index.js': 'code-b', 'dist/index.css': 'css-b' },
    };
    try {
      assert.strictEqual(
        helpers.matchOfflineFile('/api/theater/extensions/ext_b/files/dist/index.css').text,
        'css-b'
      );
      assert.strictEqual(
        helpers.matchOfflineFile('https://localhost/theater/dist/index.css?ver=2').text,
        'css-b',
        '扩展内部用相对路径 fetch 自己的样式也要命中'
      );
      assert.strictEqual(helpers.matchOfflineFile('/api/other/thing'), null);
      assert.strictEqual(helpers.offlineMime('a.css'), 'text/css; charset=utf-8');
    } finally {
      delete globalThis.__VEYRA_OFFLINE_EXT_FILES__;
    }
  }

  // 25. 手机端扩展同步计划：该拉的拉、PC 删掉的就清
  {
    const offline = require(path.join(theaterDir, 'theater-offline.js'));
    assert.ok(offline && typeof offline.planExtensionSync === 'function');

    const remote = [
      { id: 'ext_new', enabled: true, updated_at: 200, deleted: false },
      { id: 'ext_same', enabled: false, updated_at: 100, deleted: false },
      { id: 'ext_old', enabled: true, updated_at: 50, deleted: false },
    ];
    const local = [
      { id: 'ext_same', updated_at: 100, meta: { id: 'ext_same' } },
      { id: 'ext_gone', updated_at: 300, meta: { id: 'ext_gone' } },
    ];
    const plan = offline.planExtensionSync(remote, local);
    assert.deepStrictEqual(plan.pull.map((p) => p.id), ['ext_new', 'ext_old'], '没有的/更旧的才拉');
    assert.deepStrictEqual(plan.remove, ['ext_gone'], 'PC 上已不存在的要清掉');
    assert.strictEqual(plan.pull[1].enabled, true);

    // 空输入不炸
    assert.deepStrictEqual(offline.planExtensionSync([], []), { pull: [], remove: [] });
    assert.deepStrictEqual(offline.planExtensionSync(null, null), { pull: [], remove: [] });
  }

  // 26. 手机扩展记录：bundle / 原生插件结果 → IndexedDB 记录（同步与直装同一套字段）
  {
    const offline = require(path.join(theaterDir, 'theater-offline.js'));
    const record = offline.buildExtensionRecord({
      meta: {
        id: 'st-baibai-book',
        display_name: '柏宝书',
        version: '1.3.5',
        js: 'dist/index.js?ver=1.3.5',
        repo_url: 'https://github.com/x/y.git',
      },
      files: { 'dist/index.js': 'code' },
    }, { enabled: true, updated_at: 123 });
    assert.strictEqual(record.id, 'st-baibai-book');
    assert.strictEqual(record.enabled, true);
    assert.strictEqual(record.updated_at, 123);
    assert.strictEqual(record.deleted, false);
    assert.strictEqual(record.meta.repo_url, 'https://github.com/x/y.git', '更新按钮要靠 repo_url 重新拉');
    assert.strictEqual(record.meta.enabled, true);
    assert.strictEqual(record.files['dist/index.js'], 'code');
    assert.strictEqual(offline.buildExtensionRecord({ meta: {}, files: {} }), null, '缺少 id 不能落库');
  }

  // 27. 预设内嵌正则：提取 + 三层合并顺序（全局 → 预设 → 角色卡）
  {
    const presetEngine = require(path.join(theaterDir, 'preset-engine.js'));
    assert.deepStrictEqual(
      presetEngine.extractPresetRegexScripts({ raw: { extensions: { regex_scripts: [{ scriptName: 'raw-ext' }] } } }),
      [{ scriptName: 'raw-ext' }],
      'raw.extensions.regex_scripts 要能提出来'
    );
    assert.deepStrictEqual(
      presetEngine.extractPresetRegexScripts({ extensions: { regex_scripts: [{ scriptName: 'ext' }] } }),
      [{ scriptName: 'ext' }]
    );
    assert.deepStrictEqual(
      presetEngine.extractPresetRegexScripts({ raw: { regex_scripts: [{ scriptName: 'raw' }] } }),
      [{ scriptName: 'raw' }]
    );
    assert.deepStrictEqual(
      presetEngine.extractPresetRegexScripts({ regex_scripts: [{ scriptName: 'top' }] }),
      [{ scriptName: 'top' }]
    );
    assert.deepStrictEqual(presetEngine.extractPresetRegexScripts({}), []);
    assert.deepStrictEqual(presetEngine.extractPresetRegexScripts(null), []);

    const preset = { raw: { extensions: { regex_scripts: [{ scriptName: 'preset-rx' }] } } };
    const merged = presetEngine.mergeRegexScripts(
      [{ scriptName: 'global-rx' }],
      preset,
      [{ scriptName: 'card-rx' }]
    );
    assert.deepStrictEqual(
      merged.map((item) => item.scriptName),
      ['global-rx', 'preset-rx', 'card-rx'],
      '合并顺序必须是 全局 → 预设 → 角色卡'
    );

    // 真渲染：预设正则把 <options> 换成带样式的 HTML
    const rendered = regexRenderer.renderMessageWithRegex('选择：<options>甲|乙</options>', {
      scripts: [{
        scriptName: 'options-rx',
        findRegex: '/<options>([\\s\\S]*?)<\\/options>/gi',
        replaceString: '<div class="opts-card">$1</div>',
        placement: [2],
        markdownOnly: true,
        disabled: false,
      }],
      role: 'assistant',
      depth: 0,
      renderMarkdown: (s) => s,
      isDark: true,
      thSnapshot: null,
      cardId: 'card_rx',
    });
    assert.ok(rendered.includes('th-html-frame'), '替换出的 HTML 要进沙盒 iframe');
    assert.ok(rendered.includes('opts-card'), '预设内嵌正则必须真的执行');
  }

  // 28. 沙盒 iframe 的虚拟 localStorage / sessionStorage（没有 allow-same-origin 也能用）
  {
    const fakeStore = new Map();
    const fakeWindow = {
      localStorage: {
        getItem: (k) => (fakeStore.has(String(k)) ? fakeStore.get(String(k)) : null),
        setItem: (k, v) => fakeStore.set(String(k), String(v)),
      },
    };
    const prevWindow = globalThis.window;
    globalThis.window = fakeWindow;
    try {
      assert.strictEqual(
        regexRenderer.cardStorageKey('card_ls'),
        'veyra_theater_card_ls::card_ls'
      );
      regexRenderer.saveCardVirtualStorage('card_ls', { agree: '1' });
      assert.deepStrictEqual(regexRenderer.loadCardVirtualStorage('card_ls'), { agree: '1' });
      assert.deepStrictEqual(regexRenderer.loadCardVirtualStorage('card_missing'), {});
    } finally {
      if (prevWindow === undefined) delete globalThis.window;
      else globalThis.window = prevWindow;
    }

    // 父页面处理 iframe 发来的变更消息
    const prevWindow2 = globalThis.window;
    const store2 = new Map();
    globalThis.window = {
      localStorage: {
        getItem: (k) => (store2.has(String(k)) ? store2.get(String(k)) : null),
        setItem: (k, v) => store2.set(String(k), String(v)),
      },
    };
    try {
      assert.strictEqual(regexRenderer.applyVirtualStorageMessage({
        type: 'veyra-th-localstorage', cardId: 'card_msg', op: 'set', key: 'agree', value: true,
      }), true);
      assert.deepStrictEqual(regexRenderer.loadCardVirtualStorage('card_msg'), { agree: 'true' });
      regexRenderer.applyVirtualStorageMessage({ cardId: 'card_msg', op: 'remove', key: 'agree' });
      assert.deepStrictEqual(regexRenderer.loadCardVirtualStorage('card_msg'), {});
      regexRenderer.applyVirtualStorageMessage({ cardId: 'card_msg', op: 'set', key: 'a', value: '1' });
      regexRenderer.applyVirtualStorageMessage({ cardId: 'card_msg', op: 'clear' });
      assert.deepStrictEqual(regexRenderer.loadCardVirtualStorage('card_msg'), {});
      assert.strictEqual(regexRenderer.applyVirtualStorageMessage({ cardId: 'x', op: 'nope' }), false);
    } finally {
      if (prevWindow2 === undefined) delete globalThis.window;
      else globalThis.window = prevWindow2;
    }

    // 垫片本身：在「没有 allow-same-origin」的假 window 里跑一遍，不抛异常且发出消息
    const posted = [];
    const sandboxWindow = {
      parent: { postMessage: (msg) => posted.push(msg) },
    };
    const shimCode = regexRenderer.buildVirtualStorageShimCode('card_shim', { agree: '1' });
    assert.ok(shimCode.includes('veyra-th-localstorage'));
    new Function('window', shimCode)(sandboxWindow);

    const ls = sandboxWindow.localStorage;
    const ss = sandboxWindow.sessionStorage;
    assert.strictEqual(ls.getItem('agree'), '1', '初始数据要注入');
    assert.strictEqual(ls.length, 1);
    ls.setItem('k', 'v');
    assert.strictEqual(ls.getItem('k'), 'v');
    assert.strictEqual(ls.k, 'v', '属性访问也要能读到');
    ls.foo = 'bar';
    assert.strictEqual(ls.getItem('foo'), 'bar', 'localStorage.foo = "bar" 要落到存储里');
    ls.removeItem('foo');
    assert.strictEqual(ls.getItem('foo'), null);
    ls.clear();
    assert.strictEqual(ls.length, 0);
    ss.setItem('tmp', '1');
    assert.strictEqual(ss.getItem('tmp'), '1');

    const ops = posted.map((msg) => `${msg.type}|${msg.cardId}|${msg.op}`);
    assert.ok(ops.includes('veyra-th-localstorage|card_shim|set'));
    assert.ok(ops.includes('veyra-th-localstorage|card_shim|remove'));
    assert.ok(ops.includes('veyra-th-localstorage|card_shim|clear'));
    assert.strictEqual(posted.every((msg) => msg.cardId === 'card_shim'), true);
    assert.strictEqual(
      posted.some((msg) => msg.key === 'tmp'),
      false,
      'sessionStorage 不回传父页面（按会话隔离）'
    );
  }

  // 29. 世界书预算 0 = 不限制，且不再被截断到 32768
  {
    const lb = require(path.join(theaterDir, 'lorebook-engine.js'));
    const book = {
      enabled: true,
      token_budget: 0,
      entries: [
        { keys: ['k'], content: '低优先级'.repeat(60), order: 1 },
        { keys: ['k'], content: '中优先级'.repeat(60), order: 20 },
        { constant: true, content: '常驻设定'.repeat(60), order: 0 },
      ],
    };
    const unlimited = lb.evaluateLorebooks({
      books: [book],
      messages: [{ role: 'user', content: 'k' }],
      scanDepth: 4,
      tokenBudget: 0,
    });
    assert.strictEqual(unlimited.activatedCount, 3, 'tokenBudget=0 时一条都不许截断');

    const limited = lb.evaluateLorebooks({
      books: [book],
      messages: [{ role: 'user', content: 'k' }],
      scanDepth: 4,
      tokenBudget: 30,
    });
    assert.ok(limited.activatedCount < 3, '有限预算仍要截断');

    assert.strictEqual(lb.resolveTokenBudget([{ token_budget: 0 }, { token_budget: 131072 }]), 0);
    assert.strictEqual(lb.resolveTokenBudget([{ token_budget: 131072 }]), 131072);
    assert.strictEqual(lb.resolveTokenBudget([], 2048), 2048);
    assert.strictEqual(lb.resolveTokenBudget([{ token_budget: null }], 4096), 4096);
  }

  // 30. 思维链折叠：<think> 提取、发给 LLM 的历史已剥离
  {
    const split = transforms.extractThinkBlocks('前言\n<think>我想了很久</think>\n正文');
    assert.strictEqual(split.reasoning, '我想了很久');
    assert.strictEqual(split.body, '前言\n\n正文');
    assert.strictEqual(split.streaming, false);

    const streaming = transforms.extractThinkBlocks('正文开头<thinking>还没想完');
    assert.strictEqual(streaming.streaming, true);
    assert.strictEqual(streaming.reasoning, '还没想完');
    assert.strictEqual(streaming.body, '正文开头');
    assert.strictEqual(transforms.stripThinkBlocks('a<think>b</think>c'), 'ac');

    // 发给模型的 assistant 历史不能带思考块（省 token / 防污染）
    const card = { data: { name: '露', description: '守灯塔的人' } };
    const session = {
      messages: [
        { role: 'user', content: '早' },
        { role: 'assistant', content: '<think>内心戏</think>早安，风有点大。' },
      ],
    };
    const built = pipeline.buildTheaterRequest({ card, session, settings: {} });
    const assistantMsg = built.messages.find((m) => m.role === 'assistant');
    assert.strictEqual(assistantMsg.content, '早安，风有点大。');
    assert.strictEqual(built.messages.some((m) => String(m.content).indexOf('<think>') >= 0), false);
    // 落盘原文不动
    assert.ok(session.messages[1].content.includes('内心戏'));
  }

  // 31. 多玩家马甲：按卡绑定自动选中 + 宏展开
  {
    const personaEngine = require(path.join(theaterDir, 'persona.js'));
    const personas = [
      { id: 'p_default', name: '默认旅人', description: '无处不在的旅人' },
      { id: 'p_card', name: '风早神人', description: '高三学生，偶尔毒舌', bound_card_ids: ['card_a'] },
      { id: 'p_deleted', name: '已删除', deleted: true, bound_card_ids: ['card_a'] },
    ];
    const picked = personaEngine.resolveActivePersona({ personas, defaultPersonaId: 'p_default', cardId: 'card_a' });
    assert.ok(picked, '需要 persona 模块');
    assert.strictEqual(picked.id, 'p_card', '绑定当前卡的优先于默认马甲');
    assert.strictEqual(
      personaEngine.resolveActivePersona({ personas, defaultPersonaId: 'p_default', cardId: 'card_other' }).id,
      'p_default'
    );
    assert.strictEqual(
      personaEngine.resolveActivePersona({ personas, defaultPersonaId: 'p_default', sessionPersonaId: 'p_default', cardId: 'card_a' }).id,
      'p_default',
      '会话显式选择优先级最高'
    );
    assert.strictEqual(personaEngine.resolveActivePersona({ personas: [], cardId: 'x' }), null);
    assert.strictEqual(personaEngine.personaDisplayName(null, '全局昵称'), '全局昵称');
    assert.strictEqual(personaEngine.personaDisplayName({ name: '风早' }, '全局昵称'), '风早');

    // 马甲驱动 {{user}} 与预设 personaDescription
    const persona = picked;
    const built = pipeline.buildTheaterRequest({
      card: { data: { name: '露', description: '守灯塔的人' } },
      session: { messages: [{ role: 'user', content: '我是 {{user}}，设定是 {{persona}}' }] },
      settings: { user_name: '全局昵称' },
      userPersona: { name: persona.name, description: persona.description },
    });
    const userMsg = built.messages.find((m) => m.role === 'user');
    assert.ok(userMsg.content.includes('风早神人'), '{{user}} 用马甲名');
    assert.ok(userMsg.content.includes('高三学生'), '{{persona}} 用马甲设定');
    assert.ok(built.messages[0].content.includes('风早神人'), '系统提示里的人设也用马甲');
  }

  // 32. 酒馆 .jsonl：导出再导入无损（正文 / swipes / extra / chat_metadata）
  {
    const jsonl = require(path.join(theaterDir, 'st-jsonl.js'));
    const text = jsonl.buildSillyTavernJsonl({
      card: { data: { name: '白百合' } },
      session: {
        created_at: 1700000000000,
        chat_metadata: { variables: { bond: 30 } },
        messages: [
          { role: 'user', content: '早', name: '风早', extra: {} },
          {
            role: 'assistant',
            content: '早呀',
            swipes: ['早呀', '早上好'],
            swipe_id: 1,
            variables: { bond: 31 },
            reasoning: '想一想',
          },
        ],
      },
      userName: '风早',
    });
    const lines = text.trim().split('\n');
    assert.strictEqual(lines.length, 3, '1 行元数据 + 2 行消息');
    const header = JSON.parse(lines[0]);
    assert.strictEqual(header.user_name, '风早');
    assert.strictEqual(header.character_name, '白百合');
    assert.deepStrictEqual(header.chat_metadata.variables, { bond: 30 });

    const parsed = jsonl.parseSillyTavernJsonl(text);
    assert.strictEqual(parsed.messages.length, 2);
    assert.strictEqual(parsed.messages[0].role, 'user');
    assert.strictEqual(parsed.messages[0].content, '早');
    assert.strictEqual(parsed.messages[1].content, '早上好', 'mes 取当前 swipe');
    assert.deepStrictEqual(parsed.messages[1].swipes, ['早呀', '早上好']);
    assert.strictEqual(parsed.messages[1].swipe_id, 1);
    assert.deepStrictEqual(parsed.messages[1].variables, { bond: 31 });
    assert.strictEqual(parsed.messages[1].extra.reasoning, '想一想');
    assert.deepStrictEqual(parsed.chatMeta.variables, { bond: 30 });
    // 没有元数据行（直接从消息开始）也能吃
    const bare = jsonl.parseSillyTavernJsonl('{"mes":"hi","is_user":true}\n');
    assert.strictEqual(bare.messages.length, 1);
    assert.strictEqual(bare.messages[0].role, 'user');
  }

  // 33. 离线页保险：<body> 一定带上 mode-theater（否则 ST 扩展挂点被 CSS 藏掉）
  {
    const offline = require(path.join(theaterDir, 'theater-offline.js'));
    const classes = new Set();
    const fakeDoc = { body: { classList: { add: (c) => classes.add(c) } } };
    assert.strictEqual(offline.ensureTheaterModeClass(fakeDoc), true);
    assert.ok(classes.has('mode-theater'));
    assert.strictEqual(offline.ensureTheaterModeClass(null), false, '没有 document 时安静返回');
    assert.strictEqual(
      offline.ensureTheaterModeClass({}), false, '没有 body 时也不炸'
    );
  }

  // 34. MVU 兼容：getCharLorebooks 别名 + [InitVar] 自动解析 + characters[].data.extensions.world
  {
    const snapshot = {
      primaryName: '白百合·世界书',
      additionalNames: ['额外书'],
      globalNames: ['全局书'],
      booksByName: { '白百合·世界书': [], '额外书': [], '全局书': [] },
    };
    const rt = regexRenderer.createTavernHelperRuntime({ worldbooks: snapshot });
    assert.strictEqual(typeof rt.getCharLorebooks, 'function', 'TavernHelper 要有 getCharLorebooks');
    const names = rt.getCharLorebooks();
    assert.strictEqual(names.primary, '白百合·世界书');
    assert.deepStrictEqual(names.additional, ['额外书']);
    // 兼容 await
    Promise.resolve(rt.getCharLorebooks()).then((value) => {
      assert.strictEqual(value.primary, '白百合·世界书');
    });
    const inline = regexRenderer.buildTavernHelperInlineScript('f_th', { worldbooks: snapshot });
    assert.ok(inline.includes('"getCharLorebooks"'), '内联脚本要把别名挂到 window 上');
    assert.ok(inline.includes('window.TavernHelper=rt'));

    // [InitVar]：停用词条 + markdown 围栏也要能解析
    const book = {
      id: 'lb_init',
      name: '白百合·世界书',
      source_card_id: 'card_bai',
      enabled: true,
      entries: [
        { comment: '普通设定', content: '不是 JSON' },
        {
          comment: '[InitVar] 初始状态',
          content: '```json\n{"好感度": 10, "地点": "旧宅"}\n```',
          disable: true,
          enabled: false,
        },
      ],
    };
    const card = { id: 'card_bai', data: { name: '白百合' } };
    const lorebook = require(path.join(theaterDir, 'lorebook-engine.js'));
    const initVar = lorebook.extractInitVarFromWorldbooks([book], card);
    assert.deepStrictEqual(initVar, { 好感度: 10, 地点: '旧宅' }, '停用词条里的 [InitVar] 要能解析');

    // 裸 JSON 也能吃；正文不是对象就当没有
    assert.deepStrictEqual(lorebook.parseInitVarJson('{"a":1}'), { a: 1 });
    assert.strictEqual(lorebook.parseInitVarJson('[1,2,3]'), null);
    assert.strictEqual(lorebook.parseInitVarJson('随便写点'), null);

    // 卡没绑书时兜底扫全库；完全找不到返回 null
    const other = { id: 'lb_free', name: '散装世界书', entries: [{ name: '[initvar]', content: '{"hp": 5}' }] };
    assert.deepStrictEqual(
      lorebook.extractInitVarFromWorldbooks([other], { id: 'card_none', data: {} }),
      { hp: 5 },
      '兜底扫描要忽略大小写'
    );
    assert.strictEqual(lorebook.extractInitVarFromWorldbooks([{ name: '空书', entries: [] }], card), null);
    // 其他角色卡专属世界书的 [InitVar] 绝不能串卡注入到无关角色卡的新会话
    assert.strictEqual(
      lorebook.extractInitVarFromWorldbooks([book], { id: 'card_other', data: { name: '无关卡' } }),
      null,
      '角色卡专属世界书的 [InitVar] 不能泄漏给其他角色卡'
    );

    // characters[].data.extensions.world 要指向绑定主世界书
    const shim = require(path.join(theaterDir, 'st-compat-shim.js'));
    const inst = typeof shim.createCompatInstance === 'function' ? shim.createCompatInstance() : shim;
    inst.configureHost({
      cards: [card],
      lorebooks: [book],
      activeCard: card,
      activeSession: null,
      config: {},
    });
    const chars = inst.getContext().characters;
    assert.strictEqual(chars.length, 1);
    assert.strictEqual(chars[0].data.extensions.world, '白百合·世界书');
  }

  // 35. 手机离线扩展：Blob 模块的 import.meta.url 要换成可解析的虚拟地址（否则柏宝书 mount 直接炸）
  {
    const fs = require('fs');
    const src = fs.readFileSync(path.join(theaterDir, 'theater-extensions.js'), 'utf8');
    // 这个脚本是 IIFE(root=globalThis)，只能挂到 Node 的 globalThis 上，测完再还原
    const prevTheater = globalThis.VeyraTheater;
    globalThis.VeyraTheater = {};
    new Function(src + '\n')();
    const off = globalThis.VeyraTheater.extensionsOffline;
    try {
      const base = off.offlineExtensionBaseUrl('st-x', 'dist/index.js', 'https://localhost');
      assert.strictEqual(base, 'https://localhost/__veyra_ext__/st-x/dist/index.js');

      const rewritten = off.rewriteImportMetaUrl('const u = import.meta.url;', base);
      assert.strictEqual(/import\.meta\.url/.test(rewritten), false, '源码里不能再留 import.meta.url');
      assert.ok(rewritten.includes('https://localhost/__veyra_ext__/st-x/dist/index.js'));
      // 换完之后 new URL('./index.css', base) 必须能解析（真 bug 就死在这一步）
      assert.strictEqual(
        new URL('./index.css', base).href,
        'https://localhost/__veyra_ext__/st-x/dist/index.css'
      );

      const plan = off.buildOfflineExtensionPlan([{
        id: 'st-x',
        meta: { js: 'dist/index.js?ver=9', css: '', loading_order: 100 },
        files: { 'dist/index.js': 'const u = import.meta.url;', 'dist/index.css': '.a{color:red}' },
      }], { origin: 'https://localhost' });
      assert.strictEqual(plan.length, 1);
      assert.strictEqual(plan[0].css, '.a{color:red}', 'manifest 没写 css 也要能兜到 dist/index.css');
      assert.strictEqual(plan[0].baseUrl, 'https://localhost/__veyra_ext__/st-x/dist/index.js');
      assert.ok(plan[0].code.includes('https://localhost/__veyra_ext__/st-x/dist/index.js'));
      // 关掉的扩展不进加载计划
      assert.strictEqual(off.buildOfflineExtensionPlan([{
        id: 'st-off', enabled: false, meta: { js: 'index.js' }, files: { 'index.js': 'x' },
      }]).length, 0);
    } finally {
      globalThis.VeyraTheater = prevTheater;
    }
  }

  // 36. 手机软键盘检测：viewport 骤降时给 body 打 keyboard-open（底部 Tab 据此隐藏）
  {
    const offline = require(path.join(theaterDir, 'theater-offline.js'));
    assert.strictEqual(typeof offline.installKeyboardInsetWatcher, 'function');

    const bodyClasses = new Set();
    const docHandlers = {};
    const vvHandlers = {};
    const fakeDoc = {
      body: {
        classList: {
          add: (c) => bodyClasses.add(c),
          remove: (c) => bodyClasses.delete(c),
          toggle: (c, on) => (on ? bodyClasses.add(c) : bodyClasses.delete(c)),
        },
      },
      addEventListener: (type, fn) => { docHandlers[type] = fn; },
      removeEventListener: () => {},
    };
    const fakeWin = {
      innerHeight: 800,
      addEventListener: () => {},
      removeEventListener: () => {},
      visualViewport: {
        height: 800,
        addEventListener: (type, fn) => { vvHandlers[type] = fn; },
        removeEventListener: () => {},
      },
    };

    const dispose = offline.installKeyboardInsetWatcher(fakeDoc, fakeWin);
    assert.strictEqual(bodyClasses.has('keyboard-open'), false, '一开始不该有该类');

    // 键盘弹起：可用高度只剩 60%
    fakeWin.visualViewport.height = 480;
    vvHandlers.resize();
    assert.ok(bodyClasses.has('keyboard-open'), '键盘弹起要加 keyboard-open');

    // 键盘收起：恢复全高
    fakeWin.visualViewport.height = 800;
    vvHandlers.resize();
    assert.strictEqual(bodyClasses.has('keyboard-open'), false, '键盘收起要移除该类');

    // 轻微缩水（地址栏折叠之类）不该误判
    fakeWin.visualViewport.height = 700;
    vvHandlers.resize();
    assert.strictEqual(bodyClasses.has('keyboard-open'), false, '只缩水一点不算键盘');

    // 输入框聚焦的兜底分支：focusin 后会重新检测
    fakeWin.visualViewport.height = 800;
    assert.strictEqual(typeof docHandlers.focusin, 'function');
    assert.strictEqual(typeof docHandlers.focusout, 'function');

    fakeWin.visualViewport.height = 460;
    docHandlers.focusin({ target: { id: 'send_textarea' } });
    await new Promise((resolve) => setTimeout(resolve, 320));
    assert.ok(bodyClasses.has('keyboard-open'), '聚焦输入框后也要能判定键盘弹起');

    // Android adjustResize：窗口与可视视口同步变矮，编辑框仍须留在消息区内。
    fakeWin.visualViewport.height = 800;
    const log = { scrollTop: 100, getBoundingClientRect: () => ({ top: 110, bottom: 400 }) };
    const box = { getBoundingClientRect: () => ({ top: 360, bottom: 550, height: 190 }) };
    fakeDoc.activeElement = {
      classList: { contains: (name) => name === 'th-edit-area' },
      closest: (sel) => sel === '.th-log' ? log : box,
      getBoundingClientRect: () => ({ top: 360, bottom: 450 }),
    };
    docHandlers.focusin({ target: fakeDoc.activeElement });
    fakeWin.innerHeight = fakeWin.visualViewport.height = 480;
    vvHandlers.resize();
    assert.ok(bodyClasses.has('keyboard-open'));
    assert.strictEqual(log.scrollTop, 250, '编辑框和按钮完整露出');
    fakeWin.innerHeight = fakeWin.visualViewport.height = 800;
    fakeDoc.activeElement = null;
    vvHandlers.resize();
    assert.strictEqual(bodyClasses.has('keyboard-open'), false);
    assert.strictEqual(log.scrollTop, 250, '失焦后不再滚动历史消息');
    dispose();
    assert.strictEqual(bodyClasses.has('keyboard-open'), false, 'dispose 要清掉该类');
  }

  // 37. 预设导入用文件名命名 + 卡片 iframe 的 no-referrer / 错误透传 / 存储垫片
  {
    const presetEngine = require(path.join(theaterDir, 'preset-engine.js'));
    // 酒馆预设 JSON 没有 name：用去后缀文件名兜底
    assert.strictEqual(
      presetEngine.applyImportFileName({}, '小猫之神-0.9.3.json').name,
      '小猫之神-0.9.3'
    );
    assert.strictEqual(
      presetEngine.applyImportFileName({}, 'D:\\presets\\冰火.json').name,
      'D: presets 冰火'.replace(/\\\\/g, ' ')
    );
    // 已有 name 不覆盖
    assert.strictEqual(
      presetEngine.applyImportFileName({ name: '自带名字' }, 'x.json').name,
      '自带名字'
    );
    // 没有文件名就保持原样
    assert.strictEqual(presetEngine.applyImportFileName({}, '').name, undefined);

    const srcdoc = regexRenderer.buildSandboxedSrcdoc('<div>状态栏</div>', {
      frameId: 'f_err',
      cardId: 'card_err',
    });
    assert.ok(srcdoc.includes('name="referrer" content="no-referrer"'), 'srcdoc 要有 no-referrer');
    // 垫片必须排在所有卡片脚本之前
    const shimIdx = srcdoc.indexOf('data-veyra-virtual-storage');
    const trapIdx = srcdoc.indexOf('data-veyra-card-error-trap');
    assert.ok(shimIdx > 0 && trapIdx > shimIdx, '垫片在最前，错误捕获紧随其后');
    assert.ok(srcdoc.includes('Window.prototype'), 'window 上装不上时要退到 Window.prototype');
    const trap = regexRenderer.buildCardErrorTrapScript('f_err');
    assert.ok(trap.includes('veyra-card-error'));
    assert.ok(trap.includes('unhandledrejection'));
  }

  // 38. 全局 Vue：引用探测 + 内联注入（MVU Zod 脚本 / 用 Vue 的状态栏）
  {
    assert.strictEqual(regexRenderer.referencesVue('<script>Vue.createApp({}).mount("#a")</script>'), true);
    assert.strictEqual(regexRenderer.referencesVue('<script>const v = Vue.ref(1)</script>'), true);
    // 裸引用（Vue.version / 把 Vue 传进函数）也要识别
    assert.strictEqual(regexRenderer.referencesVue('<script>console.log(Vue.version)</script>'), true);
    assert.strictEqual(regexRenderer.referencesVue('<script>setup(Vue)</script>'), true);
    assert.strictEqual(regexRenderer.referencesVue('<div>{{ msg }}</div>'), false);
    assert.strictEqual(typeof regexRenderer.loadVueSource, 'function');

    // 缓存里塞一份假源码，验证 srcdoc 会不会内联
    const fakeVue = 'window.Vue={createApp:function(){}};';
    regexRenderer.buildVueScriptTag(fakeVue);
    const doc = regexRenderer.buildSandboxedSrcdoc('<script>Vue.createApp({});</script>', {
      frameId: 'f_vue',
      cardId: 'c_vue',
    });
    assert.ok(doc.includes('data-veyra-vue'), '有缓存时一律内联 Vue');
    assert.ok(doc.includes('window.Vue={createApp'), '内联的是 vendored 源码');
    // 外挂脚本（<script src>）正文里看不到 Vue，也必须带上；显式 vue:false 才不带
    const external = regexRenderer.buildSandboxedSrcdoc('<script src="./status.js"></script>', {
      frameId: 'f_ext',
      cardId: 'c_vue',
    });
    assert.ok(external.includes('data-veyra-vue'), '外挂脚本也要有 Vue');
    const opted = regexRenderer.buildSandboxedSrcdoc('<div>纯 HTML</div>', {
      frameId: 'f_plain',
      cardId: 'c_vue',
      vue: false,
    });
    assert.strictEqual(opted.includes('data-veyra-vue'), false, 'vue:false 才跳过');

    // YAML 同款：有缓存就内联（世界书开关脚本常用 YAML.load）
    regexRenderer.buildYamlScriptTag('window.YAML={load:function(){return {};}};');
    const yamlDoc = regexRenderer.buildSandboxedSrcdoc('<script>YAML.load("a: 1")</script>', {
      frameId: 'f_yaml',
      cardId: 'c_yaml',
    });
    assert.ok(yamlDoc.includes('data-veyra-yaml'), '有缓存时内联 YAML');
    assert.ok(yamlDoc.includes('window.YAML={load'), '内联的是 vendored js-yaml');
    assert.strictEqual(typeof regexRenderer.loadYamlSource, 'function');
  }

  // 39. 沙盒里的 lodash 垫片：debounce（leading/trailing/cancel/flush）与常用小函数
  {
    const rt = regexRenderer.createTavernHelperRuntime({ messages: [] });
    const _ = rt._;
    assert.strictEqual(typeof _.debounce, 'function');
    assert.strictEqual(typeof _.throttle, 'function');

    // 基础防抖：连续调用只执行最后一次
    let calls = 0;
    const d = _.debounce(() => { calls += 1; }, 30);
    d(); d(); d();
    await new Promise((r) => setTimeout(r, 80));
    assert.strictEqual(calls, 1, '0 延迟窗口内多次调用只执行一次');
    assert.strictEqual(typeof d.cancel, 'function');
    assert.strictEqual(typeof d.flush, 'function');

    // cancel：取消后不再执行
    calls = 0;
    const d2 = _.debounce(() => { calls += 1; }, 40);
    d2();
    d2.cancel();
    await new Promise((r) => setTimeout(r, 90));
    assert.strictEqual(calls, 0, 'cancel 后不该执行');

    // flush：立即执行并返回结果
    calls = 0;
    const d3 = _.debounce((n) => { calls += 1; return n * 2; }, 40);
    d3(21);
    assert.strictEqual(d3.flush(), 42, 'flush 要立刻执行并返回结果');
    assert.strictEqual(calls, 1);

    // leading：首次立即执行；trailing:false 时尾部不再补一次
    let lead = 0;
    const d4 = _.debounce(() => { lead += 1; }, 30, { leading: true, trailing: false });
    d4();
    assert.strictEqual(lead, 1, 'leading 首次立即执行');
    await new Promise((r) => setTimeout(r, 70));
    assert.strictEqual(lead, 1, 'trailing:false 时不该再执行一次');

    // throttle：高频调用被压到窗口一次，且有 cancel
    let thr = 0;
    const t = _.throttle(() => { thr += 1; }, 40);
    t(); t(); t();
    await new Promise((r) => setTimeout(r, 90));
    assert.ok(thr >= 1 && thr <= 2, `throttle 窗口内最多一两次，实际 ${thr}`);
    assert.strictEqual(typeof t.cancel, 'function');
    t.cancel();

    // 小函数
    assert.strictEqual(_.isEqual({ a: [1, { b: 2 }] }, { a: [1, { b: 2 }] }), true);
    assert.strictEqual(_.isEqual({ a: 1 }, { a: 2 }), false);
    assert.strictEqual(_.isEmpty({}), true);
    assert.strictEqual(_.isEmpty({ a: 1 }), false);
    assert.strictEqual(_.isEmpty([]), true);
    assert.strictEqual(_.isPlainObject({}), true);
    assert.strictEqual(_.has({ a: { b: 1 } }, 'a.b'), true);
    assert.deepStrictEqual(_.pick({ a: 1, b: 2, c: 3 }, ['a', 'c']), { a: 1, c: 3 });
    assert.deepStrictEqual(_.omit({ a: 1, b: 2 }, ['b']), { a: 1 });
    assert.deepStrictEqual(_.uniq([1, 2, 2, 3, 1]), [1, 2, 3]);
    assert.strictEqual(_.clamp(15, 0, 10), 10);
    assert.strictEqual(_.clamp(-3, 0, 10), 0);
    assert.deepStrictEqual(_.assign({ a: 1 }, { b: 2 }), { a: 1, b: 2 });
    assert.deepStrictEqual(
      _.defaultsDeep({ a: { b: 1 } }, { a: { b: 9, c: 2 } }),
      { a: { b: 1, c: 2 } },
      'defaultsDeep 只补空缺，不覆盖已有值'
    );
    const updObj = { stats: { hp: 10 } };
    _.update(updObj, 'stats.hp', (n) => (n || 0) + 5);
    _.update(updObj, 'stats.mp', (n) => (n || 0) + 3);
    assert.deepStrictEqual(updObj, { stats: { hp: 15, mp: 3 } });
    assert.deepStrictEqual(_.pickBy({ a: 1, b: 0, c: 2 }, (v) => v > 0), { a: 1, c: 2 });
    assert.deepStrictEqual(_.omitBy({ a: 1, b: 0, c: 2 }, (v) => v === 0), { a: 1, c: 2 });
    const r = _.random(1, 5);
    assert.ok(Number.isInteger(r) && r >= 1 && r <= 5);
  }

  // 40. TavernHelper 补丁 API：版本号 + 世界书动态更新
  {
    const posts = [];
    const snap = { worldbooks: { primaryName: '书A', additionalNames: [], globalNames: [], booksByName: { 书A: [{ comment: 'x', enabled: true }, { comment: 'y', enabled: true }] } } };
    const rt = regexRenderer.createTavernHelperRuntime(snap, (msg) => posts.push(msg));
    assert.strictEqual(rt.getTavernHelperVersion(), '4.0.0');
    assert.strictEqual(rt.getSillyTavernVersion(), '1.13.0');
    assert.strictEqual(rt.getTavernHelperExtensionId(), 'JS-Slash-Runner');
    assert.strictEqual(rt.errorCatched(() => 1)(), 1);
    assert.strictEqual(rt.errorCatched(() => { throw new Error('x'); })(), undefined);

    const next = await rt.updateWorldbookWith('书A', (entries) => entries.map((e) => Object.assign({}, e, { enabled: e.comment === 'x' ? false : true })));
    assert.strictEqual(next.length, 2);
    assert.strictEqual(next.find((e) => e.comment === 'x').enabled, false);
    const now = await rt.getWorldbook('书A');
    assert.strictEqual(now.find((e) => e.comment === 'x').enabled, false, '快照要同步更新');
    assert.ok(posts.some((m) => m.type === 'veyra-th-worldbook-replace' && m.name === '书A'), '要通知父页面落盘');
    const created = await rt.createWorldbookEntries('书A', [{ comment: 'z' }]);
    assert.strictEqual(created.length, 3);
    const removed = await rt.deleteWorldbookEntries('书A', (e) => e.comment === 'z');
    assert.strictEqual(removed.length, 2);
  }

  // 41. buildSandboxedSrcdoc 注入完整 HTML 文档时，绝不把内联 jQuery 里的 $1 / $& 当正则替换符破坏掉
  {
    const fakeJq = '/* jQuery 3.7.1 */ var a = t.replace(ve, "$1"); var b = t.replace(U, "-$&");';
    const fullDoc = '<!DOCTYPE html><html><head><title>t</title></head><body><script>$(document).on("click", "#ok", fn);</script></body></html>';
    const srcdoc = regexRenderer.buildSandboxedSrcdoc(fullDoc, { jquerySource: fakeJq, cardId: 'c1' });
    assert.ok(srcdoc.includes('t.replace(ve, "$1")'), '内联 jQuery 的 $1 必须原样保留（否则事件委托匹配失效）');
    assert.ok(srcdoc.includes('t.replace(U, "-$&")'), '内联 jQuery 的 $& 必须原样保留（绝不能被替换成 <head>）');
    assert.strictEqual(srcdoc.includes('-<head>'), false);

    const noHeadDoc = '<html><body><script>$("#x")</script></body></html>';
    const srcdoc2 = regexRenderer.buildSandboxedSrcdoc(noHeadDoc, { jquerySource: fakeJq, cardId: 'c1' });
    assert.ok(srcdoc2.includes('t.replace(ve, "$1")'));
    assert.ok(srcdoc2.includes('t.replace(U, "-$&")'));
  }

  // 42. iframe 内 SillyTavern.getContext() 必须提供稳定的 characters[characterId].avatar，且不覆盖宿主透传的 SillyTavern
  {
    const srcdoc = regexRenderer.buildSandboxedSrcdoc('<div>ok</div>', {
      cardId: 'card_lily_123',
      thSnapshot: {
        charName: '白百合',
        userName: '你',
        cardId: 'card_lily_123',
        cardAvatar: 'card_lily_123.png',
        chatId: 'sess_456',
      },
    });
    const m = srcdoc.match(/<script data-veyra-tavern-helper>([\s\S]*?)<\/script>/);
    assert.ok(m, '应包含 tavern-helper 内联脚本');
    // 场景 A：无 parent.SillyTavern（严格沙盒）→ 兜底 stContext() 必须带 avatar 与 chatId
    const fakeWinA = { addEventListener: () => {}, parent: { postMessage: () => {} } };
    new Function('window', 'document', m[1])(fakeWinA, { readyState: 'complete', addEventListener: () => {} });
    const ctxA = fakeWinA.SillyTavern.getContext();
    assert.strictEqual(ctxA.characters[ctxA.characterId].avatar, 'card_lily_123.png');
    assert.strictEqual(ctxA.chatId, 'sess_456');

    // 场景 B：有 parent.SillyTavern（可信卡透传）→ 绝不能被兜底覆盖
    const hostST = { getContext: () => ({ characters: [{ avatar: 'host_avatar.png' }], characterId: 0 }) };
    const fakeWinB = { addEventListener: () => {}, parent: { postMessage: () => {}, SillyTavern: hostST } };
    new Function('window', 'document', m[1])(fakeWinB, { readyState: 'complete', addEventListener: () => {} });
    assert.strictEqual(fakeWinB.SillyTavern, hostST, '不得覆盖从父页面透传的 SillyTavern');
  }

  // 43. getAllVariables 合并全局/会话/楼层变量，且 applyUpdateVariableBlock 支持 MVUbeta 的 <JSONPatch>
  {
    const base = { stat_data: { 世界: { 当前时间: '2024-01-01 12:00' }, 小程序: { 帖子列表: [] } } };
    const msgText =
      '剧情正文\n<UpdateVariable>\n<Analysis>更新</Analysis>\n<JSONPatch>\n' +
      '[{"op":"replace","path":"/世界/当前时间","value":"2024/9/27 18:42"},' +
      '{"op":"replace","path":"/小程序/帖子列表","value":[{"client":"苏梦","price":200}]},' +
      '{"op":"add","path":"/小程序/帖子列表/-","value":{"client":"林溪","price":250}}]\n' +
      '</JSONPatch>\n</UpdateVariable>';
    const res = stCompatMod.variables.applyUpdateVariableBlock(base, msgText);
    assert.strictEqual(res.changed, true);
    assert.strictEqual(res.applied, true);
    assert.strictEqual(res.variables.stat_data.世界.当前时间, '2024/9/27 18:42');
    assert.strictEqual(res.variables.stat_data.小程序.帖子列表.length, 2);
    assert.strictEqual(res.variables.stat_data.小程序.帖子列表[1].client, '林溪');

    const rt = regexRenderer.createTavernHelperRuntime({
      globalVariables: { g: 1 },
      chatVariables: res.variables,
      currentMessageId: 0,
      messages: [{ message_id: 0, data: { stat_data: { 主角: { 金钱: 500 } } } }],
    });
    const all = rt.getAllVariables();
    assert.strictEqual(all.g, 1);
    assert.strictEqual(all.stat_data.世界.当前时间, '2024/9/27 18:42');
    assert.strictEqual(all.stat_data.主角.金钱, 500);
    assert.strictEqual(all.stat_data.小程序.帖子列表.length, 2);
  }

  // 44. extractInitialCardVariables 必须读取 enabled:false 的 YAML [initvar] 条目，并支持 JSONPatch delta
  {
    const card = {
      data: {
        character_book: {
          entries: [
            {
              comment: '[initvar]变量初始化勿开',
              enabled: false,
              content: '世界:\n  当前时间: "2024-09-06 17:30"\n主角:\n  金钱: 100\n小程序:\n  帖子列表:\n    - client: "夏沫"\n      price: 500\n',
            },
          ],
        },
      },
    };
    const init = stCompatMod.variables.extractInitialCardVariables(card);
    assert.strictEqual(init.stat_data.世界.当前时间, '2024-09-06 17:30');
    assert.strictEqual(init.stat_data.主角.金钱, 100);
    assert.strictEqual(init.stat_data.小程序.帖子列表.length, 1);
    assert.strictEqual(init.stat_data.小程序.帖子列表[0].client, '夏沫');

    const deltaRes = stCompatMod.variables.applyUpdateVariableBlock(
      init,
      '<UpdateVariable><JSONPatch>[{"op":"delta","path":"/主角/金钱","value":500}]</JSONPatch></UpdateVariable>'
    );
    assert.strictEqual(deltaRes.changed, true);
    assert.strictEqual(deltaRes.variables.stat_data.主角.金钱, 600);
  }

  // 45. 官方 lodash 注入、Proxy SillyTavern 展开、新增 TavernHelper API 与 MVU 变量宏展开
  {
    const fs = require('fs');
    const lodashSrc = fs.readFileSync(path.join(theaterDir, 'vendor', 'lodash.min.js'), 'utf8');
    assert.ok(lodashSrc.length > 50000, 'vendor/lodash.min.js 应为完整官方压缩版');
    const tag = regexRenderer.buildLodashScriptTag(lodashSrc);
    assert.ok(tag.includes('data-veyra-lodash'));

    const srcdoc = regexRenderer.buildSandboxedSrcdoc('<!DOCTYPE html><html><head></head><body>ok</body></html>', {
      cardId: 'card_proxy_test',
      thSnapshot: { cardId: 'card_proxy_test', chatId: 'sess_proxy', charName: '测试角色', userName: '玩家' },
    });
    assert.ok(srcdoc.includes('data-veyra-lodash'), '完整 HTML srcdoc 应注入官方 lodash');
    const m = srcdoc.match(/<script data-veyra-tavern-helper>([\s\S]*?)<\/script>/);
    const fakeWin = { addEventListener: () => {}, parent: { postMessage: () => {} } };
    new Function('window', 'document', m[1])(fakeWin, { readyState: 'complete', addEventListener: () => {} });
    assert.strictEqual(fakeWin.SillyTavern.getCurrentChatId(), 'sess_proxy');
    assert.strictEqual(fakeWin.SillyTavern.name2, '测试角色');
    assert.strictEqual(fakeWin.getCurrentCharacterName(), '测试角色');
    assert.strictEqual(fakeWin.getCurrentPersonaName(), '玩家');
    assert.strictEqual(fakeWin.__VUE_PROD_DEVTOOLS__, true);
    fakeWin.insertVariables({ a: 1, b: 2 });
    fakeWin.insertVariables({ a: 99, c: 3 });
    assert.deepStrictEqual(fakeWin.getVariables(), { a: 1, b: 2, c: 3 });
    const delRes = fakeWin.deleteVariable('b');
    assert.strictEqual(delRes.delete_occurred, true);
    assert.deepStrictEqual(fakeWin.getVariables(), { a: 1, c: 3 });

    // prompt-pipeline MVU 变量宏展开
    const built = pipeline.buildTheaterRequest({
      card: { data: { name: '角色A', system_prompt: '当前金钱：{{get_message_variable::stat_data.主角.金钱}}\n<vars>{{format_message_variable::stat_data}}</vars>' } },
      session: {
        chat_metadata: { variables: { stat_data: { 主角: { 金钱: 320 } } } },
        messages: [{ role: 'user', content: '你好' }],
      },
      settings: {},
    });
    assert.ok(built.messages[0].content.includes('当前金钱：320'));
    assert.ok(built.messages[0].content.includes('"金钱": 320'));
  }

  // 46. coercePreset 不得把已有预设的 raw 套娃，且 extractPresetRegexScripts 兼容解包旧套娃
  {
    const pe = require(path.join(theaterDir, 'preset-engine.js'));
    const orig = {
      id: 'ps_cat',
      name: '小猫之神',
      prompts: [{ identifier: 'main', role: 'system', content: 'hi' }],
      prompt_order: [{ identifier: 'main', enabled: true }],
      raw: { extensions: { regex_scripts: [{ scriptName: '前端综合面板', findRegex: '/<options>/', replaceString: '<div>ok</div>' }] } },
    };
    const once = pe.coercePreset(orig);
    const twice = pe.coercePreset(once);
    assert.strictEqual(pe.extractPresetRegexScripts(once).length, 1);
    assert.strictEqual(pe.extractPresetRegexScripts(twice).length, 1);
    assert.strictEqual(Boolean(twice.raw && twice.raw.raw), false, 'coercePreset 不得把 raw 套娃');
    // 兼容旧手机 IndexedDB 里已经套娃的预设
    const legacyWrapped = { id: 'ps_old', raw: { raw: orig.raw } };
    assert.strictEqual(pe.extractPresetRegexScripts(legacyWrapped).length, 1);
  }

  // 47. 角色卡内嵌世界书在全局世界书为空时也会评估，且未设 token_budget 时默认不截断
  {
    const longBio = '【白百合档案】' + '详细设定。'.repeat(1200);
    const card = {
      data: {
        name: '白百合',
        description: '',
        character_book: {
          name: '内嵌书',
          entries: [
            { enabled: true, constant: true, position: 'after_char', content: '基础规则'.repeat(400) },
            { enabled: true, constant: true, position: 'after_char', content: longBio },
          ],
        },
      },
    };
    const built = pipeline.buildTheaterRequest({
      card,
      session: { messages: [{ role: 'user', content: '你好' }] },
      lorebooks: [],
      settings: {},
    });
    assert.ok(built.messages[0].content.includes('【白百合档案】'), '大体积角色卡内嵌世界书不得被默认 2048 预算截断');
  }

  // 48. ST 标准宏（注释/trim/lastUserMessage）与发给模型前的 promptOnly 正则过滤
  {
    const expanded = pipeline.replaceMacros('{{// 这是注释}}\n  {{trim}} 前言：{{lastUserMessage}}', {
      charName: '百合',
      userName: '神人',
      lastUserMessage: '你怎么想的',
    });
    assert.strictEqual(expanded.trim(), '前言：你怎么想的');

    const scripts = [
      { scriptName: '隐藏思维链', findRegex: '/<think_nya>[\\s\\S]*?<\\/think_nya>/gi', replaceString: '', placement: [2], markdownOnly: false, promptOnly: true },
      { scriptName: '双开规则', findRegex: '/<options>[\\s\\S]*?<\\/options>/gi', replaceString: '', placement: [2], markdownOnly: true, promptOnly: true },
    ];
    const promptOut = regexRenderer.applyPromptRegexScripts('<think_nya>密语</think_nya>正文<options>选项</options>', scripts, { role: 'assistant', depth: 0 });
    assert.strictEqual(promptOut, '正文', 'promptOnly 正则应在发给模型前生效');
    assert.strictEqual(regexRenderer.shouldRunScript(scripts[0], { role: 'assistant', depth: 0, mode: 'display' }), false);
    assert.strictEqual(regexRenderer.shouldRunScript(scripts[1], { role: 'assistant', depth: 0, mode: 'display' }), true, 'markdownOnly && promptOnly 应在展示层生效');

    const built = pipeline.buildTheaterRequest({
      card: { data: { name: '百合', description: '设定' } },
      session: {
        messages: [
          { role: 'assistant', content: '<think_nya>旧思考</think_nya>真实剧情<options>旧选项</options>' },
          { role: 'user', content: '继续' },
        ],
      },
      regexScripts: scripts,
      settings: {},
    });
    const histAssistant = built.messages.find((m) => m.role === 'assistant');
    assert.strictEqual(histAssistant.content, '真实剧情', '发给模型的历史应已过滤 promptOnly 块');
  }

  // 49. SPreset ChatSquash + ToolBindings + FinalRequestProcessing + toolCallFormatter 流式拼装
  {
    const pe = require(path.join(theaterDir, 'preset-engine.js'));
    const spPreset = {
      id: 'ps_sp_test',
      name: 'SPreset Test',
      prompts: [
        { identifier: 'main', role: 'system', content: '<|merge|>主体规则' },
        { identifier: 'chatHistory', marker: true },
      ],
      prompt_order: [
        { identifier: 'main', enabled: true },
        { identifier: 'chatHistory', enabled: true },
      ],
      raw: {
        openai_max_tokens: 65535,
        reasoning_effort: 'low',
        extensions: {
          SPreset: {
            ChatSquash: {
              enabled: true,
              conditional_enabled: true,
              conditional_tag: '<|merge|>',
              role: 'system',
              user_prefix: '|用户|\n',
              char_prefix: '|角色|\n',
            },
            ToolBindings: {
              t1: {
                enabled: true,
                form: {
                  name: 'reply_tool',
                  description: 'reply',
                  parameters: [{ name: 'body', type: 'string', description: 'text', required: true }],
                },
              },
            },
            FinalRequestProcessing: {
              enabled: true,
              script: '({ request }) => ({ ...request, tool_choice: "required" });',
            },
            OutputPreprocessing: {
              enabled: true,
              toolCallFormatter: {
                enabled: true,
                script: '({ calls }) => calls.map(c => { try { const a = JSON.parse(c.arguments); return "<game>" + a.body + "</game>"; } catch { return c.arguments; } }).join("");',
              },
            },
          },
        },
      },
    };
    const req = pipeline.buildTheaterRequest({
      card: { data: { name: '百合' } },
      session: { messages: [{ role: 'user', content: '你好' }] },
      preset: spPreset,
      settings: {},
    });
    assert.strictEqual(req.messages.length, 1, 'ChatSquash 应压合为单条消息');
    assert.ok(req.messages[0].content.includes('|用户|\n你好'));
    assert.strictEqual(req.sampling.tool_choice, 'required');
    assert.strictEqual(req.sampling.reasoning_effort, 'low');
    assert.strictEqual(req.sampling.tools[0].function.name, 'reply_tool');

    const fmt = pe.createSPresetToolCallFormatter(spPreset);
    assert.ok(fmt);
    fmt.pushDelta([{ index: 0, id: 'call_1', function: { name: 'reply_tool', arguments: '{"body":"' } }]);
    fmt.pushDelta([{ index: 0, function: { arguments: '你好世界"}' } }]);
    assert.strictEqual(fmt.hasCalls(), true);
    assert.strictEqual(fmt.format(''), '<game>你好世界</game>');
  }

  // 50. 多条正则串联时，整条消息锚点正则 ^...$ 在已有 HTML 沙盒块存在时也只匹配一次，不重复渲染多份状态栏
  {
    const scripts = [
      { scriptName: '思考块', findRegex: '/<think_nya>([\\s\\S]*?)<\\/think_nya>/gi', replaceString: '<div>思考：$1</div>', placement: [2], markdownOnly: true, promptOnly: false },
      { scriptName: '选项块', findRegex: '/<options>([\\s\\S]*?)<\\/options>/gi', replaceString: '<div>选项：$1</div>', placement: [2], markdownOnly: true, promptOnly: false },
      { scriptName: '缺占位符时补状态栏', findRegex: '/^(?![\\s\\S]*<StatusPlaceHolderImpl\\/>)([\\s\\S]*)$/i', replaceString: '$1\n<StatusPlaceHolderImpl/>', placement: [2], markdownOnly: true, promptOnly: false },
      { scriptName: '状态栏', findRegex: '/<StatusPlaceHolderImpl\\/>/gi', replaceString: '<div>白百合状态栏</div>', placement: [2], markdownOnly: true, promptOnly: false },
    ];
    const html = regexRenderer.renderMessageWithRegex('<think_nya>想</think_nya>正文<options>选</options>', {
      scripts,
      role: 'assistant',
      depth: 0,
      isStreaming: false,
      renderMarkdown: (t) => t,
    });
    const statusMatches = html.match(/白百合状态栏/g) || [];
    assert.strictEqual(statusMatches.length, 1, '状态栏必须只渲染 1 份，不能因前序 HTML 分段渲染 3 份');
  }

  // 51. replaceVariables / insertOrAssignVariables 写回楼层变量时同步更新 swipes_data[swipe_id]
  {
    const rt = regexRenderer.createTavernHelperRuntime({
      messages: [
        { message_id: 0, role: 'assistant', message: 'hi', swipe_id: 0, swipes: ['hi'], data: { rev: 0 }, swipes_data: [{ rev: 0 }] },
      ],
      currentMessageId: 0,
      lastMessageId: 0,
    });
    rt.replaceVariables({ rev: 1, done: true }, { type: 'message', message_id: 0 });
    const m1 = rt.getChatMessages(0, { include_swipes: true })[0];
    assert.strictEqual(m1.data.rev, 1);
    assert.strictEqual(m1.swipes_data[0].rev, 1, 'replaceVariables 必须同步更新 swipes_data[swipe_id]');
    assert.strictEqual(m1.swipes_data[0].done, true);

    rt.insertOrAssignVariables({ extraFlag: 42 }, { type: 'message', message_id: 0 });
    const m2 = rt.getChatMessages(0, { include_swipes: true })[0];
    assert.strictEqual(m2.swipes_data[0].extraFlag, 42, 'insertOrAssignVariables 也必须同步更新 swipes_data[swipe_id]');
  }

  // 52. regex-renderer 支持命名捕获组 $<name> 替换
  {
    const out = regexRenderer.applyRegexScripts(
      '<think_nya>里面有个<foo>标签</think_nya>',
      [{ scriptName: '命名组转义', findRegex: '/<(?<tag>foo)>/g', replaceString: '&lt;$<tag>&gt;', placement: [2], markdownOnly: true, promptOnly: false }],
      { role: 'assistant', depth: 0, markHtml: false }
    );
    assert.strictEqual(out, '<think_nya>里面有个&lt;foo&gt;标签</think_nya>');
  }

  // 53. JS-Slash-Runner P0 核心接口（消息增删旋转 / 宏注册 / Schema / Lorebook 别名 / 跨 iframe RPC）
  {
    const posted = [];
    const rt = regexRenderer.createTavernHelperRuntime({
      messages: [
        { message_id: 0, role: 'assistant', message: 'm0', swipe_id: 0, swipes: ['m0'], data: {}, swipes_data: [{}] },
        { message_id: 1, role: 'user', message: 'm1', swipe_id: 0, swipes: ['m1'], data: {}, swipes_data: [{}] },
      ],
      currentMessageId: 1,
      lastMessageId: 1,
      charName: '百合',
      userName: '神人',
      worldbooks: { booksByName: { 主书: [{ uid: 1, comment: '条目1', content: '内容' }] } },
    }, (msg) => {
      posted.push(msg);
      if (msg.type === 'veyra-th-rpc') {
        if (msg.action === 'generateRaw') {
          setTimeout(() => rt._resolveRpc({ reqId: msg.reqId, ok: true, result: '补全结果' }), 5);
        } else {
          setTimeout(() => rt._resolveRpc({ reqId: msg.reqId, ok: true, result: true }), 5);
        }
      }
    });

    // 消息增删旋转
    await rt.createChatMessages([{ role: 'assistant', message: 'm2' }]);
    assert.strictEqual(rt.getLastMessageId(), 2);
    await rt.rotateChatMessages(0, 1, 3);
    assert.strictEqual(rt.getChatMessages(0)[0].message, 'm1');
    await rt.deleteChatMessages([2]);
    assert.strictEqual(rt.getLastMessageId(), 1);

    // 自定义宏注册与注销
    rt.registerMacroLike(/\{\{hp\}\}/g, '100');
    assert.strictEqual(rt.substitudeMacros('{{user}} 血量={{hp}}'), '神人 血量=100');
    rt.unregisterMacroLike(/\{\{hp\}\}/g);
    assert.strictEqual(rt.substitudeMacros('{{hp}}'), '{{hp}}');

    // Schema 注册自动补默认值
    const schema = rt.z.object({ gold: rt.z.number().default(50) });
    rt.registerVariableSchema(schema, { type: 'chat' });
    assert.strictEqual(rt.getVariables({ type: 'chat' }).gold, 50);

    // 世界书新建与旧版 Lorebook 别名
    await rt.createWorldbook('新书', [{ uid: 1, content: 'x' }]);
    assert.ok(rt.getWorldbookNames().includes('新书'));
    assert.strictEqual(typeof rt.replaceLorebookEntries, 'function');
    assert.strictEqual(typeof rt.updateLorebookEntriesWith, 'function');
    assert.strictEqual(typeof rt.createLorebookEntries, 'function');
    assert.strictEqual(typeof rt.deleteLorebookEntries, 'function');

    // 跨 iframe RPC 调用 generateRaw
    const genOut = await rt.generateRaw({ prompt: 'hi' });
    assert.strictEqual(genOut, '补全结果');
    assert.strictEqual(rt.isCharacterTavernRegexesEnabled(), true);
  }

  // 54. 酒馆助手多作用域脚本管理（全局 / 预设 / 角色卡 / 世界书）、JSON 导入与正则搜索
  {
    // 单脚本、文件夹、元组数组导入解析
    const singleImp = scriptRunnerMod.parseImportedScripts(JSON.stringify({
      type: 'script',
      id: 'sc_one',
      name: '单条脚本',
      content: 'console.log(1);',
      enabled: true,
      info: '测试说明',
    }));
    assert.strictEqual(singleImp.length, 1);
    assert.strictEqual(singleImp[0].id, 'sc_one');

    const folderImp = scriptRunnerMod.parseImportedScripts([
      {
        type: 'folder',
        name: '合集目录',
        enabled: false,
        scripts: [
          { type: 'script', id: 'f_1', name: '子脚本A', content: 'var a=1;', enabled: true },
        ],
      },
      { type: 'script', id: 's_2', name: '独立脚本B', content: 'var b=2;', enabled: true },
    ]);
    assert.strictEqual(folderImp.length, 2);
    assert.strictEqual(folderImp[0].enabled, false, '文件夹停用时子脚本应继承停用');
    assert.strictEqual(folderImp[0].folderName, '合集目录');
    assert.strictEqual(folderImp[1].enabled, true);

    const tupleImp = scriptRunnerMod.parseImportedScripts([
      ['scripts', [{ id: 't_1', name: '元组脚本', content: 'console.log(2);', enabled: true }]],
      ['variables', { hp: 10 }],
    ]);
    assert.strictEqual(tupleImp.length, 1);
    assert.strictEqual(tupleImp[0].name, '元组脚本');

    // 预设 / 世界书 / 角色卡读写回（保留元组格式与 variables）
    const fakePreset = { id: 'ps_1', name: 'Meow', raw: { extensions: {} } };
    scriptRunnerMod.writeScriptsToContainer(fakePreset, [{ id: 'p1', name: 'SPreset', content: 'void 0;', enabled: true }], 'preset');
    assert.strictEqual(scriptRunnerMod.extractScriptsFromContainer(fakePreset).scripts.length, 1);

    const fakeBook = { id: 'lb_1', name: '世界书A', raw: {} };
    scriptRunnerMod.writeScriptsToContainer(fakeBook, [{ id: 'w1', name: '书脚本', content: 'void 0;', enabled: true }], 'worldbook');
    assert.strictEqual(scriptRunnerMod.extractScriptsFromContainer(fakeBook).scripts[0].name, '书脚本');

    const tupleCard = {
      id: 'c_1',
      data: {
        extensions: {
          tavern_helper: [
            ['scripts', [{ id: 'c1', name: '旧脚本', content: '1', enabled: true }]],
            ['variables', { keep: 42 }],
          ],
        },
      },
    };
    scriptRunnerMod.writeScriptsToContainer(tupleCard, [{ id: 'c1', name: '新脚本', content: '2', enabled: false }], 'card');
    assert.ok(Array.isArray(tupleCard.data.extensions.tavern_helper), '写回后应保留原元组数组格式');
    assert.strictEqual(tupleCard.data.extensions.tavern_helper[1][1].keep, 42, 'variables 不得丢失');
    assert.strictEqual(scriptRunnerMod.extractScriptsFromContainer(tupleCard).scripts[0].name, '新脚本');

    // 普通与 /正则/ 搜索
    assert.strictEqual(scriptRunnerMod.matchesScriptSearch({ name: 'SPreset', info: '' }, 'spres'), true);
    assert.strictEqual(scriptRunnerMod.matchesScriptSearch({ name: '邦多利主题合集', info: '' }, '/^邦多利/'), true);
    assert.strictEqual(scriptRunnerMod.matchesScriptSearch({ name: 'SPreset', info: '' }, '/^邦多利/'), false);
    assert.strictEqual(scriptRunnerMod.matchesScriptSearch({ name: '[bad', info: '' }, '/[/'), false);

    // 多作用域沙盒隔离挂载
    const mounted = [];
    const fakeHost = {
      innerHTML: '',
      appendChild(el) { mounted.push(el); },
    };
    const origDoc = globalThis.document;
    globalThis.document = {
      createElement(tag) {
        return {
          tagName: tag,
          dataset: {},
          style: {},
          attrs: {},
          setAttribute(k, v) { this.attrs[k] = v; },
          remove() {},
        };
      },
    };
    try {
      const mgr = scriptRunnerMod.createRunnerManager({ getContainer: () => fakeHost });
      const nFrames = mgr.mountForSession(
        { id: 'card_1', data: { extensions: { tavern_helper: { scripts: [{ id: 'c1', name: '卡', content: '1', enabled: true }] } } } },
        { id: 'sess_1' },
        {},
        true,
        {
          globalEnabled: true,
          presetEnabled: true,
          globalScripts: [{ id: 'g1', name: '全局', content: '1', enabled: true }],
          presetScripts: [{ id: 'p1', name: '预设', content: '1', enabled: true }],
          worldbookScripts: [{ id: 'w1', name: '世界书', content: '1', enabled: true }],
        }
      );
      assert.strictEqual(nFrames, 4, '全局/预设/世界书/角色卡应分别挂载在 4 个独立沙盒 iframe');
      assert.strictEqual(mgr.getActiveScriptCount(), 4);
      assert.ok(mounted.every((f) => f.attrs.sandbox === 'allow-scripts'), '默认全部严格隔离，不给 allow-same-origin');

      mounted.length = 0;
      const nSp = mgr.mountForSession(
        { id: 'card_1', data: {} },
        { id: 'sess_1' },
        {},
        true,
        {
          globalEnabled: true,
          presetEnabled: true,
          globalScripts: [],
          presetScripts: [
            { id: 'sp_1', name: 'SPreset', content: 'function injectScript(iframe){let p=iframe.parentElement;}', enabled: true },
          ],
          worldbookScripts: [],
        }
      );
      assert.strictEqual(nSp, 0, '已被 Veyra 原生接管的 SPreset 注入壳脚本应自动跳过，避免沙盒报错');

      mounted.length = 0;
      const nOff = mgr.mountForSession(
        { id: 'card_1', data: {} },
        { id: 'sess_1' },
        {},
        true,
        {
          globalEnabled: false,
          presetEnabled: false,
          globalScripts: [{ id: 'g1', name: '全局', content: '1', enabled: true }],
          presetScripts: [{ id: 'p1', name: '预设', content: '1', enabled: true }],
          worldbookScripts: [],
        }
      );
      assert.strictEqual(nOff, 0, '总开关关闭后不应挂载全局与预设脚本');
    } finally {
      globalThis.document = origDoc;
    }
  }

  // 55. 通用未渲染 XML/HTML 外壳标签清理：任意自定义标签均自动剥离，同时保留正文、代码块与数学比较符号
  {
    const sample = [
      '<brand_new_preset_tag attr="1">',
      '她抬头看了你一眼，低声说 a < b 且 3 > 1。',
      '</brand_new_preset_tag>',
      '<inline_wrap>行内正文</inline_wrap>',
      '行内代码 `<keep_tag>` 保留',
      '```html',
      '<keep_block>代码块原样保留</keep_block>',
      '```',
    ].join('\n');
    const out = transforms.applyDisplayTransforms(sample);
    assert.ok(!out.includes('brand_new_preset_tag'), '未知块级标签应自动剥离');
    assert.ok(!out.includes('inline_wrap'), '未知行内标签应自动剥离');
    assert.ok(out.includes('她抬头看了你一眼，低声说 a &lt; b 且 3 &gt; 1。'), '正文与比较符号应保留');
    assert.ok(out.includes('行内正文'), '标签内正文应保留');
    assert.ok(out.includes('&lt;keep_tag&gt;'), '行内代码里的标签应保留');
    assert.ok(out.includes('&lt;keep_block&gt;'), '围栏代码块里的标签应保留');

    // 人物对话“…” / 「…」独立高亮，场景描述保持原色，代码块内不误伤
    const dlg = transforms.applyDisplayTransforms('“就是这样。”她轻声说，「真的。」代码 `“不变”`');
    assert.ok(dlg.includes('<span class="th-dialogue">“就是这样。”</span>她轻声说，'), '中文双引号对话应包裹 th-dialogue');
    assert.ok(dlg.includes('<span class="th-dialogue">「真的。」</span>'), '直角引号对话应包裹 th-dialogue');
    assert.ok(dlg.includes('<code>“不变”</code>'), '行内代码内的引号不应被包裹');
  }

  // 56. 显式深度 0、短历史及触发类型必须体现在最终请求里。
  {
    const session = { messages: ['a', 'b', 'c', 'd', 'e'].map(content => ({ role: 'user', content })) };
    const depth = (id, n, order = 100) => ({ identifier: id, content: id, injection_position: 1, injection_depth: n, injection_order: order });
    const preset = { prompts: [
      { identifier: 'chatHistory', marker: true }, depth('default'), depth('zero', 0, 110), depth('string', '0', 90),
      { ...depth('regen', 0, 80), injection_trigger: ['regenerate'] },
      { identifier: 'continue', content: 'continue', injection_trigger: ['continue'] },
      { identifier: 'common', content: 'common', injection_trigger: [] },
    ] };
    const build = (generationType, history = session) => pipeline.buildTheaterRequest({ preset, session: history, generationType,
      extensionPrompts: [{ value: 'extension', depth: 0 }] }).messages.map(x => x.content);
    const expected = ['a', 'default', 'b', 'c', 'd', 'e', 'zero', 'extension', 'string'];
    assert.deepStrictEqual(build(), [...expected, 'common']);
    assert.deepStrictEqual(build('regenerate'), [...expected, 'regen', 'common']);
    assert.deepStrictEqual(build('continue'), [...expected, 'continue', 'common']);
    for (const type of ['swipe', 'quiet', 'impersonate']) assert.deepStrictEqual(build(type, { messages: [] }), ['default', 'zero', 'extension', 'string', 'common']);
  }

  // 57. 角色提示覆盖保留 original，两个开关独立，不能绕过禁用或禁止覆盖。
  {
    const card = { data: { name: 'Alex', system_prompt: 'card:{{original}}', post_history_instructions: 'post:{{original}}',
      extensions: { depth_prompt: { prompt: 'note:{{char}}', role: 'assistant', depth: 0 } } } };
    const preset = { prompts: [{ identifier: 'main', content: 'main:{{char}}' }, { identifier: 'chatHistory' }, { identifier: 'jailbreak', content: 'tail' }] };
    const session = { messages: [{ role: 'user', content: 'hello' }] };
    const run = (settings, selected = preset) => pipeline.buildTheaterRequest({ card, session, preset: selected, settings }).messages;
    const contents = settings => run(settings).map(m => m.content);
    assert.deepStrictEqual(contents(), ['card:main:Alex', 'hello', 'note:Alex', 'post:tail']);
    assert.deepStrictEqual(contents({ prefer_character_prompt: false }), ['main:Alex', 'hello', 'note:Alex', 'post:tail']);
    assert.deepStrictEqual(contents({ prefer_character_jailbreak: false }), ['card:main:Alex', 'hello', 'note:Alex', 'tail']);
    for (const selected of [preset, null]) {
      const messages = run({}, selected);
      assert.deepStrictEqual(messages.filter(m => m.content === 'note:Alex'), [{ role: 'assistant', content: 'note:Alex' }]);
      assert(!JSON.stringify(messages).includes('{{original}}'));
    }
    preset.prompts[0].forbid_overrides = true;
    preset.prompts[2].enabled = false;
    assert.deepStrictEqual(contents(), ['main:Alex', 'hello', 'note:Alex']);
    assert.strictEqual(preset.prompts[0].content, 'main:{{char}}');
  }

  // 58. 内嵌世界书的完整位置保存在 extensions，外层 after_char 只是兼容值。
  {
    const lore = require(path.join(theaterDir, 'lorebook-engine.js'));
    const entries = [
      { content: 'before', constant: true, position: 'after_char', extensions: { position: 0 } },
      { content: 'depth', constant: true, position: 'after_char', extensions: { position: 4, depth: 0, role: 2 } },
      { content: 'top', constant: true, extensions: { position: 2 } },
      { content: 'bottom', constant: true, extensions: { position: 3 } },
      { content: 'case', keys: ['ABC'], extensions: { case_sensitive: true } },
      { content: 'all', keys: ['abc'], selective: true, secondary_keys: ['one','two'], extensions: { selectiveLogic: 3 } },
    ];
    const card = { id: 'test', data: { name: 'Alex', character_book: { entries } } };
    const session = { messages: [{ role: 'user', content: 'abc one' }] };
    const book = lore.extractCardLorebook(card);
    const preset = { prompts: ['worldInfoBefore','worldInfoAfter','chatHistory'].map(identifier => ({ identifier, marker: true })) };
    for (const lorebooks of [[], [book]]) {
      for (const selected of [preset, null]) {
        const { messages } = pipeline.buildTheaterRequest({ session, card, lorebooks, preset: selected });
        assert.deepStrictEqual(messages.at(-1), { role: 'assistant', content: 'depth' });
        const text = messages.map(m => m.content).join('\n');
        for (const word of ['before','top','bottom']) assert.strictEqual(text.split(word).length, 2);
        assert(text.indexOf('top') < text.indexOf('bottom'));
        assert(!text.includes('case') && !text.includes('all'));
      }
    }
    const match = lore.evaluateLorebooks({ card, messages: [{ role: 'user', content: 'ABC one two' }] });
    assert.deepStrictEqual(match.beforeChar, ['before', 'case', 'all']);
  }

  // 59. 采样预设与完整预设的回退一致，数值 0 不等同于未设置。
  {
    const engine = require(path.join(theaterDir, 'preset-engine.js'));
    const settings = { temperature: 1, top_p: 0.84, max_tokens: 1600 };
    for (const prompts of [[], [{ identifier: 'chatHistory' }]]) {
      const preset = engine.parseSillyTavernPreset({ prompts, temperature: 0, top_p: null, max_tokens: '', top_k: 34, frequency_penalty: 0, presence_penalty: -0.2 });
      const { sampling, messages } = pipeline.buildTheaterRequest({ settings, preset });
      const expected = { temperature: 0, top_p: 0.84, max_tokens: 1600, top_k: 34, frequency_penalty: 0, presence_penalty: -0.2 };
      assert.deepStrictEqual(sampling, expected);
      const cfg = { ...settings, base_url: 'https://example.invalid', model: 'test' };
      const { body } = offlineMod.buildDirectRequest(cfg, '', messages, sampling);
      for (const [k,v] of Object.entries(expected)) assert.strictEqual(body[k], v);
      preset.max_tokens = 0;
      const unlimited = pipeline.buildTheaterRequest({ settings, preset }).sampling;
      assert.strictEqual(unlimited.max_tokens, 0);
      assert(!('max_tokens' in offlineMod.buildDirectRequest(cfg, '', messages, unlimited).body));
    }
  }

  // 60. 上下文上限只裁剪本次请求，保留系统定义和最新消息，不改写原会话。
  {
    const messages = Array.from({ length: 100 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `h${i}-` + 'x'.repeat(1000) }));
    const session = { messages: messages.map(m => ({ ...m })) };
    const req = pipeline.buildTheaterRequest({ session, settings: { max_context: 512, max_tokens: 64 }, card: { data: { name: 'A', description: 'D' } } });
    assert(req.context.trimmed);
    assert(req.messages.length < messages.length);
    assert(req.messages[0].content.includes('[角色名]'));
    assert(req.messages.at(-1).content.includes('h99'));
    assert.strictEqual(session.messages.length, 100);
  }

  // 61. 变量、随机和递增宏只作用于本轮临时上下文，支持连续展开。
  {
    const out = pipeline.replaceMacros('{{setvar::m::42}}{{incvar::m}}|{{getvar::m}}/{{setglobalvar::g::ok}}{{getglobalvar::g}}/{{pick::a::b}}/{{roll::1d1}}', { random: () => 0, macroVars: {}, globalMacroVars: {} });
    assert.strictEqual(out, '43|43/ok/a/1');
    assert.strictEqual(pipeline.replaceMacros('{{getvar::m}}', { macroVars: {}, globalMacroVars: {} }), '');
  }

  // 62. 后置指令不能挤掉最新输入。超限应在发送前报错，预览仍保留必要块。
  {
    const preset = { max_context: 512, max_tokens: 64, prompts: [
      { identifier: 'main', content: 'rules' }, { identifier: 'charDescription' }, { identifier: 'dialogueExamples' },
      { identifier: 'chatHistory' }, { identifier: 'jailbreak', content: 'tail' }] };
    const card = { data: { description: 'keep', mes_example: 'x'.repeat(3000) } };
    const session = { messages: [{ role: 'user', content: 'old' }, { role: 'assistant', content: 'x'.repeat(3000) }, { role: 'user', content: 'latest' }] };
    const build = () => pipeline.buildTheaterRequest({ preset, card, session });
    assert.deepStrictEqual(build().messages.map(m => m.content), ['rules', 'keep', 'latest', 'tail']);
    assert.strictEqual(build().context.dropped, 3);
    session.messages.at(-1).content = '最新'.repeat(500);
    assert(build().context.overBudget);
    assert.equal(build().messages.at(-2).content, session.messages.at(-1).content);
    session.messages = [];
    assert.equal(build().context.overBudget, false);
    preset.prompts[3].enabled = false;
    assert(build().context.diagnostics.some(d => d.includes('chatHistory')));
  }
  // 63. 同一请求内共享宏状态，下一次生成从相同冻结输入重新求值。
  {
    const session = { chat_metadata: { global_variables: Object.freeze({ g: 1 }) } };
    const card = { data: { name: 'Alex', description: 'town', character_book: { entries: [
      { constant: true, content: 'secret', extensions: { position: 7, outlet_name: 'info' } },
      { constant: true, content: 'top', extensions: { position: 5 } },
      { constant: true, content: 'bottom', extensions: { position: 6 } }] }, mes_example: 'sample' } };
    const preset = { prompts: [{ identifier: 'main', content: '{{incglobalvar::g}}{{if description}}{{charDescription}} {{outlet::info}}{{/if}}' },
      { identifier: 'custom', content: '{{getglobalvar::g}}' }, { identifier: 'dialogueExamples' }, { identifier: 'chatHistory' }] };
    for (let i = 0; i < 2; i++) {
      const req = pipeline.buildTheaterRequest({ session, card, preset });
      assert.deepStrictEqual(req.messages.map(m => m.content), ['2town secret','2','top','sample','bottom']);
      assert.equal(session.chat_metadata.global_variables.g, 1);
    }
  }
  console.log('ok theater_core: 63/63 passed');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
