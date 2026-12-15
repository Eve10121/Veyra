# 剧场扩展兼容性与验收

本文记录 [路线图](THEATER-COMPATIBILITY.md) 第 5 节的实现范围。酒馆本体的预设、角色卡和第三方扩展分别验收。以下分级依据本地桥接代码和合成测试，不代表对某个扩展版本的完整兼容承诺。

## 5.1 TavernHelper API 分级

| 分级 | 接口 | 已验证能力与边界 |
|---|---|---|
| 已实现 | `getScriptButtons`、`appendInexistentScriptButtons`、`replaceScriptButtons`、`getButtonEvent` | 读取声明、动态增删、同名去重、隐藏、向所属运行帧派发、卸载清理。登记单位为运行帧，同组脚本共享列表。 |
| 已实现 | `eventOn`、`eventOnce`、`eventOff`、`eventMakeFirst`、`eventClear*`、`eventEmit` | 帧内事件总线、跨帧广播。宿主发出的两个生成前事件支持异步回执。普通广播无完成承诺。 |
| 已实现 | `getVariables`、`getAllVariables`、`replaceVariables`、`updateVariablesWith`、`insert*Variables`、`deleteVariable`、`registerVariableSchema` | 快照读写和宿主持久化。`message`（含按 `swipe_id` 分槽 `extra.swipeVariables`）、`chat`、`script`（按 `script_id` 隔离）与 `global` 四类作用域分别落盘，不污染请求内临时宏变量。Schema 校验仍属轻量兼容。 |
| 部分实现 | `getChatMessages`、`setChatMessages`、`createChatMessages`、`deleteChatMessages`、`rotateChatMessages`、`refreshOneMessage` | 消息快照和宿主回调；`refreshOneMessage` 已支持按 `message_id` 单行局部刷新。完整分页依赖宿主。 |
| 部分实现 | 角色、Persona、预设、正则、世界书的 `get*`、`replace*`、`update*With` | 读取当前快照或调用宿主 RPC。部分变更只更新运行时状态或忽略 RPC 失败，需要另测重载后结果。 |
| 部分实现 | `injectPrompts`、`uninjectPrompts`、`generate`、`generateRaw`、`getModelList`、`stopGenerationById`、`stopAllGeneration` | 注入由宿主组装，生成能力依赖已注册的 RPC。等待回执的取消与模型传输取消分别处理。 |
| 部分实现 | `triggerSlash`、`registerMacroLike`、`substituteMacros`、`initializeGlobal`、`waitGlobalInitialized` | 受限命令、局部宏与同一运行帧共享对象。跨帧不共享任意 JS 对象。 |
| 占位或固定值 | `retrieveDisplayedMessage`、`getTavernHelperVersion`、`getSillyTavernVersion`、`isCharacterTavernRegexesEnabled` | 空集合、固定版本或固定布尔值。脚本不应据此推断真实安装版本或页面控制能力。 |
| 缺失 | 全量 STscript 解释器、完整扩展管理器、酒馆前端 DOM、任意宿主模块导入 | 依赖这些接口的卡需要单独适配。 |

### 页面与脚本约定

[脚本运行器](../app/web/static/theater/tavern-script-runner.js) 将同作用域的启用脚本放入同一隐藏帧。`button.enabled !== false` 时 `button.buttons` 中的 `{name, visible}` 用作初始列表。每帧最多 64 项，名称去除首尾空白后为 1–128 个 UTF-16 代码单元。追加保留既有同名项，替换空数组清空。

```js
appendInexistentScriptButtons([{ name: '查看状态', visible: true }]);
eventOn(getButtonEvent('查看状态'), () => triggerSlash('/echo 已点击'));
```

宿主在已有的 `setIframeBridgeHandlers` 或 `installIframeResizeListener` 回调对象上增加 `onScriptButtonsChanged(buttons)`，接收完整列表。首次渲染可调用 `listScriptButtons()`。每项包含 `frameId`、`name`、`visible`、`event`。以 `frameId` 和 `name` 共同标识按钮，过滤隐藏项，用 `textContent` 设置名称，点击时调用 `clickScriptButton(frameId, name)`。返回值只表示派发是否成功。退出会话时调用运行器 `destroyAll()` 清理旧帧、按钮和等待。

## 5.2 生成前回执

```js
const result = await renderer.broadcastToIframesAndWait(event, args, snapshot, {
  timeoutMs: 1500, signal: controller.signal,
});
```

- `message_sent` 和 `generation_started` 分别等待当时挂载的隐藏运行帧。展示帧仍接收普通广播。无运行帧时立即返回。其他事件沿用普通广播。
- 逐帧核对消息来源、帧 ID、事件和请求序号。监听器按注册顺序启动，等待其返回的 Promise 和回执之前送达宿主的变量、消息、提示词更新。`eventOnce` 保留返回值。任何一个监听器拒绝都会将该帧计为失败。
- 返回的 `sent`、`acked`、`failed`、`timedOut` 按帧统计，`cancelled` 为布尔值。默认等待 1500 毫秒，上限 5000 毫秒。中止信号、等待中的运行帧卸载都会取消本轮等待。宿主应在取消或切换会话后停止旧请求，超时或失败时提示用户并按业务策略决定是否继续。
- 脚本须返回异步工作对应的 Promise。独立定时器、未返回的后台工作、世界书保存和被动展示帧更新不在回执范围内。停止等待无法撤销已提交的更新，也不能终止任意同步脚本。模型传输仍由宿主单独取消。

## 5.3 STscript、模板和依赖评估

| 类别 | 可行范围 | 后续验收建议 |
|---|---|---|
| 单条命令与管道 | 已由 `stscript-engine.js` 统一接通沙盒 `onTriggerSlash` 与宿主 `executeSlashCommandsWithOptions`，支持 `/echo`、`/setinput`、`/send`、`/pass`、`/getvar`、`/setvar`、`/addvar`、`/incvar`、`/decvar`（含全局变体）、`/if`、`/run` 与 `|` 管道、`{{pipe}}` 插值。 | 已在 `theater_stscript.test.js` 验证步数上限（64）、嵌套深度上限（8）、单次 `/send` 上限（1）及未实现命令明确诊断。未在白名单的命令（如 `/sysgen`、`/trigger`）明确提示不支持。 |
| 变量与流程控制 | 上述白名单命令、具名/位置参数与 `{: ... :}` 闭包已支持；更复杂的自定义宏闭包、跨卡全局快捷键仍未承诺。 | 按真实角色卡需求在白名单内增量扩展，保持零 `eval` 与步数深度边界。 |
| 模板 | 剧场宏与局部宏可表达字段、变量和有限条件；`macro-engine.js` 已对未支持的 EJS（`<% ... %>`）与 Handlebars 块模板（`{{#each/with/unless}}`）输出非执行诊断并保留原文。 | 绝不在主页面执行卡片模板代码；依赖完整 `ST-Prompt-Template 1.17.9` 运行时的卡单独标明。 |
| MVU 与 SPreset | 支持按候选分槽的消息/聊天/脚本/全局变量持久化、工具声明、`createSPresetToolCallFormatter` 流式增量组装与异常兜底。已对 `JS-Slash-Runner 4.13.0`、`ST-BaiBai-Book 1.3.7`、`ST-Prompt-Template 1.17.9` 记录对照基线。 | 依赖酒馆宿主 DOM 或完整扩展生命周期的第三方插件仍需单独适配。 |
| 第三方依赖 | 本地 jQuery、Vue、YAML、Lodash 按可用资源注入，缺失时写入 `本地依赖` 警告日志区分离线缺包与脚本运行异常。 | 远程模块、跨域资源及离线缓存命中不能保证，避免把外部脚本载入主页面。 |

新按钮和回执沿用 `postMessage`，默认沙盒 `allow-scripts`。已有的显式可信卡同源开关独立存在，本次未新增权限。默认模式下不向扩展提供主页面、本地文件、伙伴记忆或原生桥接口。

## 可复现验证

运行 `node app/tests/theater_bridge.test.js` 和 `node app/tests/theater_stscript.test.js`。跨端固定样本运行 `node app/tests/theater_cross_end.test.js`，上游函数对照运行 `gh api repos/SillyTavern/SillyTavern/contents/public/scripts/openai.js?ref=82b64a45c34facbc98ff4b9f33c067d3ccab6a17 -H 'Accept: application/vnd.github.raw+json' | node app/tests/theater_cross_end.test.js --upstream`。测试在独立 JS 上下文执行实际生成的桥接脚本，通过模拟 DOM 和 `postMessage` 验证按钮事件、双帧隔离、异步消息变量保存、SPreset 工具声明、取消、超时和切换会话。另运行 `node app/tests/theater_core.test.js` 检查已有集成行为。两者均不证明实际浏览器中的按钮布局、手机触控、真实模型取消或任意第三方扩展兼容。
