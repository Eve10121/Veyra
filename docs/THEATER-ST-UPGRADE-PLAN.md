# Veyra 剧场模式对齐 SillyTavern 1.19.1 优化方案

> 状态：方案草案，待确认后实施  
> 编写日期：2026-12-25  
> 对照基线：SillyTavern 1.19.1，commit `82b64a45c34facbc98ff4b9f33c067d3ccab6a17`（本机 `D:\SillyTavern`）  
> 范围：宏系统、世界书（World Info）高级规则、提示词管理器（Prompt Manager）、Claude / Gemini 官方原生协议  
> 明确不做：群聊（Group Chat）、酒馆自带媒体扩展（TTS / 图像生成 / 翻译 / 向量记忆等）全面移植

---

## 0. 决策摘要

推荐顺序：

| 顺序 | 工作包 | 解决的问题 | 影响面 | 工作量 | 依赖 |
|---|---|---|---|---|---|
| 1 | **P0-A 宏系统对齐** | 复杂预设/角色卡中的宏原样露出、条件失效、变量操作缺失 | 所有卡、所有预设、展示层、请求层、扩展脚本 | M | 无 |
| 2 | **P0-B 世界书高级规则** | 复杂世界书少触发/多触发、预算算法不一致、深度扫描缺失 | 复杂卡、长聊天、世界书作者 | M-L | 可与 P0-A 并行；内容渲染依赖 P0-A |
| 3 | **P0-C 提示词管理器** | 按角色保存的提示词顺序/开关丢失、无法在界面调整提示词 | 预设重度用户、每卡定制 | M | 无 |
| 4 | **P1-A 供应商协议抽象层** | 把供应商差异从主流程中抽出，统一 PC / 离线两端 | 所有模型调用 | M | 无（可提前做设计） |
| 5 | **P1-B Claude 官方原生协议** | 支持 Anthropic Messages API，而不只是 OpenAI 兼容层 | 使用 Claude 官方 API 的用户 | M | P1-A |
| 6 | **P1-C Gemini 官方原生协议** | 支持 Google Gemini `generateContent` / `streamGenerateContent` | 使用 Gemini 官方 API 的用户 | M | P1-A |
| 7 | **P1-D 离线端 / UI / 测试收口** | PC、Android 离线、模型列表、连接测试、配置迁移全部一致 | PC + 手机离线 | M | P1-B、P1-C |

建议执行方式：

1. **先做 P0-A → P0-B → P0-C**。这三块直接影响“同一个卡/预设发给模型的内容是否和酒馆一致”，而且全部可以离线验证，不需要真实外部 API Key。
2. **P1 的协议层可在 P0 进行期间并行做设计**。如果你日常主力是 Claude / Gemini 官方 API，可以把 P1-B / P1-C 提前到 P0-C 之前；如果主力仍是 DeepSeek 等 OpenAI 兼容网关，则按上表顺序即可。
3. 每个工作包都遵循“先写与酒馆对照的夹具/失败用例，再改实现”的节奏；不要把“导入不报错”当成兼容完成。

---

## 1. 基线与约束

### 1.1 酒馆侧参考实现

| 领域 | 酒馆源码 |
|---|---|
| 宏引擎 | `public/scripts/macros/engine/*`、`public/scripts/macros/definitions/*`、`public/scripts/macros.js` |
| 世界书 | `public/scripts/world-info.js` |
| 提示词管理器 | `public/scripts/PromptManager.js`、`public/scripts/openai.js` |
| Claude 协议 | `src/endpoints/backends/chat-completions.js`（Claude 段）、`src/prompt-converters.js`（`convertClaudeMessages`） |
| Gemini 协议 | `src/endpoints/backends/chat-completions.js`（MakerSuite / Google AI 段）、`src/prompt-converters.js`（`convertGooglePrompt`） |
| 全局设置 | `public/scripts/power-user.js`、`public/scripts/world-info.js`、`public/script.js` |

### 1.2 Veyra 侧当前实现

| 领域 | Veyra 源码 |
|---|---|
| 请求组装 | `app/web/static/theater/prompt-pipeline.js` |
| 预设解析/消息拼装 | `app/web/static/theater/preset-engine.js` |
| 宏 | `app/web/static/theater/macro-engine.js` |
| 世界书 | `app/web/static/theater/lorebook-engine.js` |
| PC 生成接口 | `app/services/theater.py` |
| PC 路由 | `app/server/routes_theater.py` |
| 在线/离线存储与传输 | `app/web/static/theater/theater-store.js`、`app/web/static/theater/theater-offline.js` |
| Android 原生桥 | `mobile/android/app/src/main/java/com/veyra/app/NativeLlmPlugin.java` |
| 剧场设置界面 | `app/web/static/theater/theater-ui.js` |

### 1.3 不可破坏的约束

1. **单角色卡、伙伴模式、手机离线模式零回归**。
2. **PC 与 Android 离线端共用同一份纯 JS 逻辑**，不引入新的运行时依赖（不引入 Moment、lodash、SDK 等）。
3. **不扩大安全边界**：EJS 仍在无权限沙盒；扩展脚本仍受安全模式/隔离约束；宏和世界书逻辑不得在主页面执行任意代码。
4. **不破坏既有存档格式**；新增字段要有默认值、旧数据可读、PC ↔ 手机 LWW 同步兼容。
5. **密钥不落日志、不进前端明文回显**；API 配置导出保持用户明确触发的流程。
6. **不直接复制酒馆代码**：按既有约定独立实现，用固定样本做行为对照。

### 1.4 验收方法

- 为每个工作包建立**请求/事件级对照夹具**：固定角色卡、预设、世界书、聊天历史、随机源、时间、模型配置，比较最终 `messages`、采样参数、激活词条与顺序。
- 宏和世界书增加**酒馆固定输出样本**（可直接记录酒馆 1.19.1 的输出），Veyra 用例断言一致。
- 协议层增加**本地 mock HTTP 服务器**测试：请求 URL、headers、body 与 SSE 事件解析全部在离线测试内完成，不依赖公网。
- 回归门禁：相关 `node --test`、Python 单测、`tools/check.py`；改动离线资源时再构建 APK 并核对包内资源。

---

## 2. P0-A：宏系统对齐酒馆 1.19.1

### 2.1 现状

Veyra 的 `macro-engine.js` 是自研递归解析器，已具备：

- `{{char}}`、`{{user}}`、`{{persona}}`、角色卡 description / personality / scenario / charPrompt / charInstruction / mesExamples
- `{{lastMessage}}` / `{{lastUserMessage}}` / `{{lastCharMessage}}` / `{{lastMessageId}}` / `{{lastSwipeId}}`
- `{{time}}` / `{{date}}` / `{{weekday}}` / `{{isotime}}` / `{{isodate}}`
- `{{if}}` / `{{else}}` / `{{/if}}`
- `{{setvar}}` / `{{getvar}}` / `{{addvar}}` / `{{incvar}}` / `{{decvar}}` 及 global 版本
- `{{random}}` / `{{pick}}` / `{{roll}}` / `{{outlet}}`
- `{{description}}` 等别名、`{{original}}`
- 嵌套、转义、注释、未知宏保留、展开量/递归/调用次数上限、EJS/Handlebars 检测提示

调用入口：

- 请求组装：`prompt-pipeline.js` 内 `macros.createRuntime(...)`，用于系统提示、角色字段、世界书内容、历史、对话示例、扩展提示词、展示层等。
- 展示层：`theater-ui.js` 的 `expandDisplayMacros`。
- 兼容层：`st-compat-shim.js` 的 `substituteParams`。

### 2.2 当前明确缺口

#### 2.2.1 缺失宏

| 类别 | 酒馆 1.19.1 已有、Veyra 缺失 | 影响 |
|---|---|---|
| 核心工具 | `{{space::n}}`、`{{newline::n}}`、`{{noop}}`、`{{reverse::...}}`、`{{input}}`、`{{maxPrompt}}`、`{{maxContext}}`、`{{maxResponse}}` | 预设/角色卡里的条件输出、格式控制失效 |
| 角色环境 | `{{charDescription}}`、`{{charPersonality}}`、`{{charScenario}}`（别名/全名兼容）、`{{charDepthPrompt}}`、`{{charCreatorNotes}}`、`{{charFirstMessage}}`、`{{charVersion}}` | 复杂卡的角色字段宏原样露出 |
| 群聊/参与者的单人退化语义 | `{{group}}`、`{{groupNotMuted}}`、`{{notChar}}` | 许多单卡预设也会写这些宏；单人聊天时应与酒馆一样退化为角色/用户 |
| 状态 | `{{lastGenerationType}}`、`{{isMobile}}`、`{{hasExtension::name}}` | 生成类型区分、移动端卡片适配失败 |
| 聊天范围 | `{{firstIncludedMessageId}}`、`{{firstDisplayedMessageId}}`、`{{lastSwipeId}}`（1-based 语义）、`{{currentSwipeId}}`、`{{allChatRange}}` | 当前 `lastSwipeId` 传的是 0-based `swipe_id`，与酒馆不一致 |
| 时间 | `{{time::UTC+2}}`、`{{datetimeformat::YYYY-MM-DD HH:mm:ss}}`、`{{idleDuration}}` / `{{idle_duration}}`、`{{timeDiff::a::b}}` | 时间格式和空闲时间宏不支持或结果不同 |
| 变量 | `{{hasvar}}` / `{{varexists}}`、`{{deletevar}}` / `{{flushvar}}`、`{{setvarkey}}`、`{{getvarkey}}` 及 global 版本（`setglobalvarkey` / `getglobalvarkey` 等） | 对象/数组变量操作、变量存在性判断失效 |
| 指令/系统 | `{{systemPrompt}}`、`{{instructSystemPrompt}}` 等 instruct 宏 | 使用 Instruct/系统提示预设时失效 |
| 文本补全 | `{{banned::word}}` | 聊天补全场景影响小，但会作为未知宏露出；可收集为诊断 |

> 注：`{{description}}`、`{{personality}}`、`{{scenario}}` 目前已有，但别名大小写、`charDescription` 等全名需要统一覆盖并测试。

#### 2.2.2 已存在但语义要校准的宏

1. **`{{lastSwipeId}}` / `{{currentSwipeId}}`**
   - 酒馆 `getLastSwipeId()` 返回**最后一个消息的 swipe 总数（1-based 概念）**；`getCurrentSwipeId()` 返回 `swipe_id + 1`。
   - Veyra 目前在 `prompt-pipeline.js` 传的是 `rawSessionMsgs.at(-1)?.swipe_id`（0-based），与酒馆不一致。
   - 需要统一改为 1-based，并保留无 swipe 时的空/默认行为测试。

2. **`{{if}}` 真值判断与延迟求值**
   - 酒馆 `delayArgResolution` 只解析被选中分支，`{{if}}` 支持变量简写 `.var` / `$var`、自动解析宏名、`{{else}}`、`!` 取反、以及 `#` 保留空白标志。
   - Veyra 目前会先 `arg(0)` 求值，部分与酒馆一致，但需补齐 `||` 边界、`{{else}}` 写法、空白 trim 与未知宏行为。

3. **`{{trim}}`**
   - 酒馆有“宏后处理 trim”和 scoped `{{trim::content}}` 两类用法；Veyra 当前只处理前一类。

4. **`{{//}}` 注释**
   - 酒馆支持 `{{// comment}}` 与 scoped `{{//}}...{{///}}` 多行注释；Veyra 当前只处理单宏注释，需补 scoped 注释。

5. **`{{random}}` / `{{pick}}` 的稳定性**
   - 酒馆 `pick` 的选取与聊天/宏位置相关（有稳定 seed 与 `/reroll-pick`）；Veyra 目前是单次 runtime 内 `picks` Map，跨请求可能重新抽。
   - 需要决定并固定行为：默认按 `chat id + 宏出现文本` 生成稳定索引，`random` 保持每次展开重抽。

6. **JSON/对象变量**
   - Veyra 当前变量是字符串值，`getvar` 结果直接 `format`；酒馆变量可以是 object/array，`getvarkey/setvarkey` 需要结构化读写、保真 JSON，且不污染原型链。

7. **未知宏/诊断**
   - 酒馆新引擎有宏目录和未知宏处理；Veyra 目前未知宏保留原文并写入 `diagnostics`。保持“保留原文 + 诊断”的方向，但要确保新宏不是漏实现后误报未知。

### 2.3 目标设计

#### 2.3.1 保持轻量解析器，增加声明式宏表

不移植酒馆的 Chevrotain 编译器，保留 Veyra 现有手写解析器和安全上限；在 `macro-engine.js` 内部增加清晰的宏定义表：

```js
const MACROS = {
  // name: { aliases, args, needsRuntime, handler }
  hasvar: { args: 1, handler: ({ arg, vars }) => ... },
  ...
};
```

要求：

- 宏名大小写不敏感，支持 `{{MACRO}}`、`{{macro::arg}}`、`{{macro arg}}` 兼容写法（以酒馆样本为准）。
- 宏参数仍按现有 `::` 解析；支持嵌套宏参数。
- 有副作用的宏（`setvar`/`setvarkey`/`deletevar`/`banned` 等）写入当前 runtime 的写入层，请求成功后才提交到实际变量；`dryRun` 绝不写回。
- 解析/展开失败保持“原文 + diagnostics”，不中断整轮生成。
- 保持现有 `MAX_DEPTH=32`、`MAX_CHARS=1048576`、`MAX_CALLS=8192` 上限，必要时补充参数长度上限。

#### 2.3.2 扩展运行时上下文（`vars`）

在 `createRuntime` 现有 `charName/userName/personaDescription/messageVariables/cardData/model/maxPrompt` 之外增加：

- `chatMessages`：本轮可见的原始消息数组（含隐藏状态、swipe、`send_date`、`is_user`/`is_system` 标记）。
- `lastGenerationType`：由 `theater-ui.js` 在每次生成类型确认后设置（`normal` / `regenerate` / `continue` / `impersonate` / `quiet` / `swipe`），切换会话清空；显示层预览保持当前状态。
- `isMobile`：由平台能力注入（Android/移动 UA 或 Capacitor 标志），离线/PC 行为一致。
- `inputText`：当前输入框草稿（可选），用于 `{{input}}`；显示层预览可传入输入框值。
- `provider` / `model`：请求使用的实际模型信息。
- `maxContext` / `maxResponse` / `maxPrompt`：由 `prompt-pipeline` 的实际预算解析后传入，避免宏读错旧值。
- `extensionEnabled(name)`：供 `{{hasExtension}}`，由扩展加载器提供已加载/启用清单，安全模式下返回 false。
- `chatId` / `chatMetadata`：用于 `pick` 稳定种子及聊天范围宏。
- `instructConfig`：来自剧场配置/预设的 Instruct 文本（如无则为空字符串）。

#### 2.3.3 单角色语境下的群聊宏退化

即使不做群聊，也要让含 `{{group}}` 等宏的单卡预设行为与酒馆一致：

- `{{group}}`：单卡时为当前角色名（酒馆单聊退化为 char）。
- `{{groupNotMuted}}`：单卡时为当前角色名。
- `{{notChar}}`：单卡时为当前用户（酒馆语义排除当前角色后的参与者）。
- 若未来接入群聊，只需替换 env 构造，不改宏解析器。

具体以酒馆 `MacroEnvBuilder` 和 `env-macros.js` 的样本输出为准，实施前先跑一遍酒馆固定样本记录结果。

#### 2.3.4 时间宏与 Moment 兼容

不引入 Moment 依赖；实现一个受控的格式化层：

- `time` 支持 `{{time}}` 和 `{{time::UTC+2}}` 偏移，`HH:mm` 形式；本地化格式以浏览器/运行时 locale 为准，测试固定 TZ + locale。
- `date` / `weekday` / `isotime` / `isodate` 保持现有格式，补齐与酒馆差异的测试（避免 Node 与浏览器 `toLocaleDateString` 差异导致不稳定）。
- `datetimeformat`：支持常用 Moment token 子集：`YYYY/YY`、`MMMM/MMM/MM/M`、`DD/D`、`dddd/ddd`、`HH/H`、`mm/m`、`ss/s`、`A/a`、`LT/LTS/L/LL/LLL/LLLL` 等；未支持的 token 保留原文并写诊断，不抛异常。
- `idleDuration`：按酒馆逻辑找最后一条非 system 用户消息前的用户消息时间差，无 `send_date` 返回 `just now`；同时兼容 Veyra 消息的 `created_at` 秒/毫秒字段。
- `timeDiff`：接受时间字符串/时间戳，返回绝对差值的可读英文描述（与酒馆 `moment.duration(...).humanize(true)` 保持同文案；若本地化有差异，固定表决定并写测试）。

#### 2.3.5 变量操作与安全

扩展变量宏：

- `hasvar` / `varexists`：存在性判断返回 `'true'` / `'false'`。
- `deletevar` / `flushvar`：删除局部/全局变量。
- `setvarkey` / `setvarindex`、`getvarkey` / `getvarindex`：对象键或数组下标读写；自动创建对象/数组；数字下标转为数组。
- global 版本：`hasglobalvar` / `deleteglobalvar` / `setglobalvarkey` / `getglobalvarkey` 等。
- 对象读写必须使用自有属性判断，拒绝 `__proto__`、`constructor`、`prototype` 路径；`JSON.stringify` 不丢数据、不执行 getter。
- 保持 Veyra 现有“只在当前 runtime 的写入层合并、dryRun 不落盘”的语义，避免宏在预览阶段改变 MVU/聊天变量。
- 显示层（`theater-ui.js`）与请求层（`prompt-pipeline.js`）共用同一宏实现，防止展示与发送不一致。

#### 2.3.6 Instruct 宏与 `banned`

- `systemPrompt` / `instructSystemPrompt` / `instructSystemPromptName` 等：从预设字段或剧场设置中的 instruct/system prompt 配置取；没有配置时返回空字符串并记录一次诊断（不要保留原宏）。
- `banned`：聊天补全请求不发送 `banned` 字段，但把词收集到 `context.diagnostics` / `context.bannedWords`，方便调试；未来接文本补全时再使用。

#### 2.3.7 修改文件

- `app/web/static/theater/macro-engine.js`：注册表、缺失宏、变量对象、时间格式化、chat 状态、单角色 group 宏、注释/trim 语义。
- `app/web/static/theater/prompt-pipeline.js`：向 runtime 注入 `chatMessages`、`lastGenerationType`、`isMobile`、`inputText`、`provider`、`maxContext`、`maxResponse`、`extensionEnabled`、`instructConfig`；修正 `lastSwipeId` 为 1-based。
- `app/web/static/theater/theater-ui.js`：维护并传入 `lastGenerationType`/`inputText`；展示层宏使用同一 runtime 字段。
- `app/web/static/theater/st-compat-shim.js`：`substituteParams` 透传新上下文，扩展调用与酒馆行为一致。
- `app/tests/theater_macros.test.js`、`app/tests/theater_core.test.js`：新增宏夹具。
- 同步 `mobile/www/theater/`（构建脚本会同步，仓库改动需同步提交）。
- 文档：更新 `docs/THEATER-COMPATIBILITY.md` 中 2.x 状态。

#### 2.3.8 测试与完成标准

- [ ] 每个新增宏至少 1 个正向用例 + 边界用例（空参数、嵌套宏、缺失上下文、转义）。
- [ ] 记录酒馆 1.19.1 对同一组宏输入的输出，Veyra 输出一致（允许明确记录 locale/TZ 差异）。
- [ ] `lastSwipeId` / `currentSwipeId` / `lastMessage*` / 隐藏消息 / system 消息行为与酒馆一致。
- [ ] `dryRun` 展开不改变变量、不写入聊天元数据；真实请求才提交变量变更。
- [ ] 未知宏保留原文且诊断可见；`MAX_CALLS`/`MAX_CHARS` 防爆测试通过。
- [ ] 现有 S2 EJS 与 MVU 测试、`theater_core`、`theater_bridge` 全部回归通过。

---

## 3. P0-B：世界书（World Info）高级规则

### 3.1 现状

`lorebook-engine.js` 已实现：

- 位置 0–7（before/after、AN top/bottom、atDepth、EM top/bottom、outlet）、`depth`、`role`
- `scanDepth`、`caseSensitive`、`matchWholeWords`
- `probability`、`selectiveLogic`（AND_ANY / NOT_ALL / NOT_ANY / AND_ALL）
- 分组、组权重、组覆盖、组评分（`useGroupScoring`）
- `sticky` / `cooldown` / `delay`、按 swipe 保存计时器快照
- `delayUntilRecursion`、`excludeRecursion`、`preventRecursion`、递归扫描
- `outletName`
- 单本 `token_budget`、`recursive_scanning`
- 角色卡内嵌 `character_book` 提取与去重

酒馆侧（`public/scripts/world-info.js`）还支持以下高级规则，是当前差距：

### 3.2 当前明确缺口

#### 3.2.1 全局扫描/预算设置

| 设置 | 酒馆默认/行为 | Veyra 现状 |
|---|---|---|
| `world_info_budget` | 占上下文预算百分比，默认 25% | 无全局预算；只有单本 `token_budget` |
| `world_info_budget_cap` | 预算上限（0 不限制） | 无 |
| `world_info_min_activations` | 激活词条数不足时继续向更早聊天扫描 | 无 |
| `world_info_min_activations_depth_max` | 最小激活扫描深度上限 | 无 |
| `world_info_max_recursion_steps` | 递归步数上限（0 不限） | 当前固定 `maxRecursionDepth` 逻辑，无全局配置 |
| `world_info_recursive` | 全局递归开关 | 只按每本 `recursive_scanning` |
| `world_info_case_sensitive` | 全局默认大小写敏感 | 只在词条层有 `caseSensitive`，无全局默认 |
| `world_info_match_whole_words` | 全局默认整词匹配 | 只在词条层有 `matchWholeWords`，无全局默认 |
| `world_info_use_group_scoring` | 全局默认组评分 | 只在词条层有 `useGroupScoring`，无全局默认 |
| `world_info_include_names` | 扫描文本是否带消息角色名 | 无配置 |
| `world_info_character_strategy` | 角色世界书/全局世界书的插入策略（evenly / character_first / global_first） | 当前只按 `collectEntries` 顺序追加，无策略参数 |
| `world_info_overflow_alert` | 预算溢出提醒 | 无 |

#### 3.2.2 词条级字段

| 字段 | 酒馆行为 | Veyra 现状 |
|---|---|---|
| `matchPersonaDescription` | 激活时扫描 persona 描述 | 无 |
| `matchCharacterDescription` | 扫描角色描述 | 无 |
| `matchCharacterPersonality` | 扫描角色性格 | 无 |
| `matchCharacterDepthPrompt` | 扫描角色 depth prompt | 无 |
| `matchScenario` | 扫描场景 | 无 |
| `matchCreatorNotes` | 扫描作者注 | 无 |
| `characterFilter.names` / `.tags` / `.isExclude` | 按当前角色名/标签包含/排除词条 | 无 |
| `ignoreBudget` | 预算溢出时也强制注入 | 无 |
| `vectorized` | 标记为向量检索词条，需 Vector 扩展激活 | 无处理；当前可能当作普通词条/被忽略 |
| `scanDepth` / `caseSensitive` / `matchWholeWords` / `useGroupScoring` | 词条覆盖全局 | 已有 `scanDepth`/`caseSensitive`/`matchWholeWords`/`useGroupScoring` 部分字段（需核对 ST 原始字段映射） |

### 3.3 目标设计

#### 3.3.1 配置字段与迁移

在剧场配置中新增（PC + 离线共享 schema）：

```json
{
  "world_info_budget": 25,
  "world_info_budget_cap": 0,
  "world_info_min_activations": 0,
  "world_info_min_activations_depth_max": 0,
  "world_info_max_recursion_steps": 0,
  "world_info_recursive": true,
  "world_info_case_sensitive": false,
  "world_info_match_whole_words": false,
  "world_info_use_group_scoring": false,
  "world_info_include_names": true,
  "world_info_character_strategy": 1,
  "world_info_overflow_alert": false
}
```

兼容策略：

- 这些字段缺省时使用上表默认值；由于 Veyra 旧行为是“每本 `recursive_scanning` 默认 true”，**方案建议 `world_info_recursive` 默认保留现有 Veyra 行为（true）**，避免升级后既有卡片突然失去递归；同时在设置页注明与酒馆默认（false）的差别，导入酒馆全局设置时采用酒馆值。
- `world_info_budget` 默认值按酒馆 25；若现有用户只想保留单本 `token_budget`，设置项提供“按书预算”兼容模式或让 0 表示关闭全局预算（需在实现前与用户确认一次默认行为）。
- 所有数值在 Python `save_config` 和离线 `saveConfig` 两侧做钳制/类型校验，避免同步时非法数据。
- 新配置纳入 `compute_sync_diff().pc_config` 与离线 `syncWithPc()` 合并，保证 PC 改设置后手机离线端使用相同扫描规则。

#### 3.3.2 词条归一化

在 `normalizeEntry` 中读取并规范化：

- `matchPersonaDescription`（兼容 `match_persona_description` / `extensions.match_persona_description`）
- `matchCharacterDescription` / `matchCharacterPersonality` / `matchCharacterDepthPrompt` / `matchScenario` / `matchCreatorNotes`
- `characterFilter`（对象；`names`、`tags`、`isExclude`）
- `ignoreBudget`
- `vectorized`
- 保持未知字段与 `raw` 不丢失，PC `theater_lorebooks.py` 保存原始字段（现有实现已是原样保存，需补测试确认不会因新字段被裁剪）。

#### 3.3.3 扫描上下文

新增 `scanContext`，由 `prompt-pipeline.js` 传入：

- 当前角色卡：`name`、`description`、`personality`、`scenario`、`creator_notes`、`extensions.depth_prompt.prompt`、`tags`
- 当前 persona 描述
- 聊天消息（含 role 名与否由 `world_info_include_names` 决定）
- 当前卡内嵌 character_book 与外部世界书

词条匹配文本按酒馆规则拼接；`match*` 开关打开时，把对应字段加入扫描 haystack；`characterFilter` 在候选阶段先判定包含/排除：

- `isExclude=false`：只允许 `names` 命中当前角色名或 `tags` 命中当前角色标签（若无筛选条件不限制）
- `isExclude=true`：命中则排除
- 角色标签只按当前 `card.data.tags` 字符串匹配（若后续引入标签对象/ID 需兼容映射）

#### 3.3.4 预算算法

把当前单书 `token_budget` 逻辑升级为统一预算解析：

1. 计算全局预算：`budget = floor(maxContext * world_info_budget / 100)`，若 `world_info_budget_cap > 0` 则 `min(budget, cap)`。
2. 如果全局预算开关关闭（或旧数据兼容模式），保留当前 `book.token_budget` 行为。
3. 逐条激活按现有顺序排序；对每条：
   - `ignoreBudget=true`：跳过预算检查，仍计入激活结果（并可在诊断中标记“忽略预算”）。
   - 普通词条：加入后若超预算则跳过并记录 `超出预算` 诊断；是否需要提前按 ST 的 token 累计口径调整（以渲染后文本计数，避免宏展开后变长）在实现前先用酒馆样本校准。
4. 现有 `resolveTokenBudget` 保留导出接口，新增可注入配置的重载，避免破坏 `theater_core` 旧用例。
5. 诊断输出包含：预算来源（全局/单书）、使用量、上限、被拒词条及原因。

#### 3.3.5 最小激活循环（min activations）

参照酒馆 `scan_state.MIN_ACTIVATIONS`：

- 当 `world_info_min_activations > 0` 且首次扫描激活条数不足时，扩大扫描深度（每次 +1，直到达到 `min_activations` 或达到 `world_info_min_activations_depth_max`）继续扫描。
- 每一轮不得重复激活同一词条；sticky/constant/已激活条目不重复计数。
- 与递归扫描的交互：每轮先完成递归扫描，再推进最小激活深度（与酒馆状态机一致，需按酒馆样本验证）。
- 结束条件：达到最小激活数、达到深度上限、没有新词条、或预算溢出（非 ignoreBudget 项无法再加入）。
- 每个词条诊断记录：初始匹配、递归轮次、最小激活轮次、被预算拒绝、被角色过滤、未命中关键词等。

#### 3.3.6 递归与全局默认

- `world_info_recursive` 作为全局总开关；每本 `recursive_scanning` 为单书开关，二者为 AND 关系（具体以酒馆行为校准）。
- `world_info_max_recursion_steps` 控制总递归轮数；当前 `maxRecursionDepth` 固定值改为由配置注入。
- 全局 `case_sensitive` / `match_whole_words` / `use_group_scoring` 作为词条未设置时的默认；词条显式值优先。
- `world_info_character_strategy`：实现 evenly / character_first / global_first 三种排序策略，结果顺序与酒馆对照；内部仍按 `source_card_id`/角色绑定识别角色书。
- `world_info_include_names`：决定扫描聊天消息时是否拼接发言者名字；不得改变最终注入内容的 role/位置。

#### 3.3.7 vectorized 处理

Veyra 当前没有向量记忆扩展。建议：

- 识别 `vectorized=true` 的词条，默认不参与关键词激活（与酒馆无向量扩展时一致），在诊断中标注“vectorized 未启用向量检索，已跳过”；
- 保留字段原样，为将来向量检索扩展预留 `semanticProviders` 接口；
- 不把 vectorized 词条当普通关键词词条注入，避免和酒馆行为产生更大差异。

#### 3.3.8 修改文件

- `app/web/static/theater/lorebook-engine.js`：归一化字段、scanContext、角色过滤、预算、min activations、递归配置、诊断。
- `app/web/static/theater/prompt-pipeline.js`：把 `settings` 中的 WI 全局配置、角色卡/ persona/作者注/tags、`maxContext` 交给 `lorebook.evaluate`；保留 `resolveTokenBudget` 兼容。
- `app/web/static/theater/theater-ui.js`：世界书编辑页增加高级字段；剧场设置页增加“世界书扫描与预算”全局设置；dry-run 诊断展示预算/过滤/最小激活原因；世界书编辑 UI 需要保存原始字段。
- `app/services/theater.py`：`DEFAULT_CONFIG`、`save_config` 校验、`compute_sync_diff`/`export_mobile_api_config` 纳入新配置。
- `app/web/static/theater/theater-offline.js`：`DEFAULT_OFFLINE_CONFIG`、`saveConfig`、`syncWithPc` 合并新字段。
- `app/tests/theater_lore_advanced.test.js`、`app/tests/theater_core.test.js`、`app/tests/test_theater.py`：新增引擎与配置/同步用例。

#### 3.3.9 测试与完成标准

- [ ] 记录酒馆对固定世界书样本的激活列表、顺序、最终插入位置；Veyra 输出一致。
- [ ] `matchPersonaDescription` / 角色字段匹配 / `characterFilter` 包含与排除 / `ignoreBudget` / 预算百分比与 cap / `min_activations` 多轮扫描 / 全局递归开关 / `world_info_character_strategy` 每个都有独立用例。
- [ ] `sticky` / `cooldown` / `delay` 与新配置叠加、切换 swipe、分支、重生成状态不串。
- [ ] 旧版只有 `token_budget` 的存档仍可运行；默认行为有明确兼容策略，不静默破坏现有卡。
- [ ] PC ↔ 手机同步后新配置一致；离线端与 PC 端使用同一套 JS 引擎（`mobile/www/theater` 与 PC 同步）。
- [ ] dry-run 不写 `loreState` / 计时器，不修改会话。
- [ ] 诊断能说明“为什么没激活/为什么被预算拒绝/为什么被角色过滤”。

---

## 4. P0-C：提示词管理器（Prompt Manager）

### 4.1 现状

Veyra 当前已支持：

- 预设导入和保留 `raw`、`prompts`、`prompt_order`
- 主要提示词项（`main`、`worldInfoBefore/After`、`charDescription`、`charPersonality`、`scenario`、`personaDescription`、`chatHistory`、`dialogueExamples`、`jailbreak` 等）
- `injection_position` / `injection_depth` / `injection_order`
- `injection_trigger`（按生成类型过滤）
- `forbid_overrides`、`{{original}}`
- 角色优先开关 `prefer_character_prompt` / `prefer_character_jailbreak`（全局）
- 预设导入时的 `prompt_order` 归一化

缺口：

1. `resolvePromptOrder` 只找 `character_id === 100001`，否则取最后一项，再否则 `prompts` 原顺序；**不支持按 Veyra 卡片/角色保存不同的 `prompt_order`**。
2. 没有真正的“提示词管理器”界面：只能导入预设 JSON，不能逐项开关、拖拽排序、编辑内容/role/注入位置/depth/order/trigger。
3. 酒馆 `PromptManager` 的部分字段/行为仍需核对补齐：
   - `enhanceDefinitions`、`bias`、`quietPrompt`、`impersonate` 等内置块在 Veyra 的等价/顺序
   - `pin_examples`（示例是否固定排在历史前）
   - `continue_postfix`、`send_if_empty`、`continue_nudge_prompt` 的完整边界
   - 每个提示词项的 `enabled`、`system_prompt`、`marker`、`injection_trigger` 组合行为
4. 影子复制/导出/重置：用户从酒馆导入的 per-character prompt order（按 ST 内部角色 id）无法直接映射到 Veyra 卡片；需要明确迁移规则并 UI 提示。

### 4.2 目标设计

#### 4.2.1 数据模型

复用预设记录里的 `prompt_order`，保持与酒馆结构兼容：

```json
"prompt_order": [
  { "character_id": 100001, "order": [ { "identifier": "main", "enabled": true }, ... ] },
  { "character_id": "card_xxx", "order": [ ... ] }
]
```

规则：

- Veyra 卡片的 per-character 覆盖使用 Veyra 稳定 `card_id` 字符串作为 `character_id`（`card_id` 来自 `data/theater/cards/<id>.json` 的 `id`）。
- 查找顺序：
  1. 当前卡片 id 精确匹配的 `prompt_order` 项；
  2. `character_id === 100001`（酒馆默认/通用）；
  3. 最后一项（兼容旧导入）；
  4. `prompts` 原顺序。
- 导入酒馆预设中带有其他数字 `character_id` 的条目时：原样保留在 `raw`/`prompt_order` 中不删除，但当前不尝试猜测映射到 Veyra 卡片；在 UI 标注“该角色专属顺序来自酒馆数字 id，当前使用默认顺序，可另存为本卡专属”。
- 预设同步自动携带 `prompt_order`（已包含在 presets LWW 中，无需新增同步表）；注意 `theater_presets.py` 的 `_clean_prompt_order` 当前保留 dict，但需补：
  - 允许 `character_id` 为字符串或数字；
  - 限制条数/长度（防止同步大对象）；
  - 删除/软删除清理行为一致。

#### 4.2.2 引擎对齐

- `resolvePromptOrder(preset, { cardId })` 按上面规则选择；所有调用方传入当前卡 id（请求组装、dry-run、预览、显示层计算）。
- 保持 `prompts` 中每项原始对象（不要丢掉 `injection_trigger`、`injection_position`、`injection_depth`、`injection_order`、`forbid_overrides`、`system_prompt`、`role`、`marker` 等）。
- 实现缺失的酒馆行为：
  - `enhanceDefinitions`：若预设启用该标识项，按酒馆位置输出；无内容时跳过并保持位置。
  - `pin_examples`：配置项（默认 false），开启时将 `dialogueExamples` 固定到 `chatHistory` 之前（按酒馆 `populateChatHistory` / `populateDialogueExamples` 顺序），可从预设/设置读取。
  - `quietPrompt` / `impersonate`：单卡下 `impersonate` 已支持；`quietPrompt` 用于扩展 `generateQuietPrompt` 路径，不能污染正常聊天请求。
  - `continue_postfix` / `send_if_empty` / `continue_nudge_prompt`：补齐边界测试。
  - 对无效/未知 identifier：保留但不注入，诊断中列出；不要静默丢整条。
- `forbid_overrides` 与角色主提示词/后置指令优先开关保持现有逻辑，补齐与酒馆一致的 `{{original}}` 行为测试。

#### 4.2.3 提示词管理器 UI

在剧场设置“预设”页增加/扩展（PC 与手机共用 UI）：

- 当前预设提示词列表，按当前生效顺序显示：
  - 每项：名称/identifier、角色（system/user/assistant）、内容摘要、Token 数、启用开关。
  - 标识为系统/预设项（marker、worldInfo、chatHistory 等）不能删除，只能开关/调整顺序（与酒馆一致）。
- 支持：
  - 拖拽/上下移动排序
  - 开关启用/禁用
  - 编辑内容、role、`injection_position`、`injection_depth`、`injection_order`、`forbid_overrides`
  - 编辑 `injection_trigger`（normal/regenerate/continue/swipe/impersonate/quiet）
  - 切换“默认顺序 / 仅当前角色卡”作用域；当前角色卡作用域写入 `card_id` 对应 `prompt_order`
  - 重置当前作用域、复制默认顺序
  - 导入/导出原始预设 JSON（保留未知字段），显示“已保留但未识别的字段”诊断
- 手机端注意布局：折叠卡片、避免横向溢出；编辑后与 PC 通过现有预设同步机制传递。

#### 4.2.4 修改文件

- `app/web/static/theater/preset-engine.js`：`resolvePromptOrder(preset, { cardId })`、prompt order 选择、`pin_examples`、缺失 marker 处理。
- `app/web/static/theater/prompt-pipeline.js`：传入 `cardId`，在 dry-run / 请求 / 预览统一使用。
- `app/web/static/theater/theater-ui.js`：提示词管理器 UI、保存到 `savePreset`、预览诊断。
- `app/services/theater_presets.py`：校验/保留 `prompt_order` 的 `character_id` 字符串与数字、大小上限。
- `app/tests/theater_core.test.js`、`app/tests/test_theater.py`：per-card order、marker 禁用、`forbid_overrides`、导入导出保真。
- 新增建议 `app/tests/theater_prompt_manager.test.js`（纯 JS 引擎/选择逻辑）。

#### 4.2.5 测试与完成标准

- [ ] 同一预设、两张 Veyra 卡片分别保存不同 `prompt_order`，请求组装各自生效；未定制卡回退默认。
- [ ] 导入含 `character_id=100001` 的酒馆预设与旧版 Veyra 预设行为不变。
- [ ] 开关/排序/编辑后，`messages` 顺序、role、depth 注入位置与酒馆样本一致。
- [ ] `injection_trigger` 在 `normal` / `regenerate` / `continue` / `impersonate` 下的过滤正确；dry-run 预览与真实请求一致。
- [ ] 预设同步（PC/离线）与 JSON 导出不丢 `prompt_order` 未知字段。
- [ ] 提示词管理器界面在 PC 和手机窄屏可用，不破坏现有预设导入/切换流程。

---

## 5. P1：Claude / Gemini 官方原生协议

### 5.1 现状与问题

Veyra 当前所有请求都在：

- `app/services/theater.py` 的 `resolve_endpoint` / `stream_completion` / `complete_once` / `list_models` / `test_connection`
- `app/web/static/theater/theater-offline.js` 的 `buildDirectRequest` / `createNativeLlmTransport` / `completeWithNative`
- `mobile/android/app/src/main/java/com/veyra/app/NativeLlmPlugin.java`

只构建/解析 OpenAI 兼容的 `/chat/completions`。`provider` 字段目前主要只是采样白名单过滤的一个标签（`openai/deepseek/gemini/claude/custom`），设置页也标成“Gemini 兼容 / Claude 兼容”。

Claude / Gemini 官方 API 的关键差异：

| 项目 | OpenAI 兼容 | Claude（Anthropic Messages） | Gemini（Google Generative Language） |
|---|---|---|---|
| 端点 | `/chat/completions` | `/v1/messages` | `/v1beta/models/{model}:generateContent` / `:streamGenerateContent?alt=sse` |
| 鉴权 | `Authorization: Bearer` | `x-api-key` + `anthropic-version` | `x-goog-api-key`（或 `?key=`） |
| system | `messages` 中 system role | 顶层 `system` | 顶层 `systemInstruction` |
| system 位置 | system 消息散落在 messages | 只取消息序列开头连续 system 提为顶层；后续 system 需转 role | 合并为 `systemInstruction`，`contents` 只含 user/model |
| 角色名 | `name` | 不支持，需要拼入 content 或保留规则 | 不支持，需要拼入 content |
| tool calling | `tools` + `tool_calls` | `tools`（`input_schema`）+ `tool_use`/`tool_result` 内容块 | `functionDeclarations` + `functionCall` / `functionResponse` |
| 采样 | temperature/top_p/top_k/min_p/penalties/seed 等 | 支持 temperature/top_p/top_k/max_tokens/stop_sequences；不支持 penalties 等 | `generationConfig`：temperature/topP/topK/maxOutputTokens/stopSequences/seed 等 |
| 思考 | `reasoning_content`/`reasoning` | thinking content blocks / SSE `thinking_delta` | `thought: true` parts / `includeThoughts` |
| 流式 | `data: {choices:[{delta}]}` + `[DONE]` | SSE `message_start` / `content_block_*` / `message_delta` / `message_stop` | `data: {candidates:[{content:{parts}}], usageMetadata}` |

### 5.2 配置语义与向后兼容

**不能直接把已有 `provider=claude` / `provider=gemini` 全改成原生协议**：现在 Veyra 用户可能把 `https://generativelanguage.googleapis.com/v1beta/openai` 作为 OpenAI 兼容地址，且设置页里的“Gemini 兼容”就是这种用法。建议新增显式字段：

```json
{
  "provider": "claude",        // 继续保留：采样/渠道能力提示
  "api_protocol": "auto"       // 新增：auto | openai | anthropic | gemini
}
```

规则：

- `api_protocol = "openai"`：始终 OpenAI 兼容（旧行为）。
- `api_protocol = "anthropic"`：Anthropic Messages 原生。
- `api_protocol = "gemini"`：Gemini 原生。
- `api_protocol = "auto"`（默认）：
  - base_url 是官方 Anthropic host 且无 OpenAI 兼容路径 → `anthropic`；
  - base_url 是官方 Google Generative Language host 且路径不是 `/openai`（如 `/v1beta`）→ `gemini`；
  - 其他（含现有本地网关/OpenAI 兼容反向代理）→ `openai`。
- UI 默认仍显示“OpenAI 兼容”，另提供“Anthropic 原生（Claude 官方）”“Gemini 原生（Google AI Studio）”选项；对已有配置保持原行为，不因升级突然改变端点。
- 若 `use_companion_api=true`：仅在 OpenAI 兼容协议下沿用伙伴配置；选择原生协议时提示用户填写独立 API 地址/Key/模型，避免把 DeepSeek 的 Key 发往 Anthropic/Google。API Key 仍走 `secret.json` / 离线 `secretStore`，不写入日志。

### 5.3 统一适配层设计

#### 5.3.1 抽象接口

PC Python（建议新文件 `app/services/theater_providers.py`）：

```python
class ProviderAdapter:
    protocol: str
    default_base_url: str
    def build_request(endpoint, messages, sampling, *, stream: bool) -> RequestSpec: ...
    def parse_stream_event(event_name, data) -> list[NormalizedEvent]: ...
    def parse_complete(payload) -> CompletionResult: ...
    def list_models(endpoint) -> list[str]: ...
    def test_connection(endpoint) -> dict: ...
```

离线 JS（建议新文件 `app/web/static/theater/provider-adapters.js`，PC 与 Android 共用，纯 JS）：

- `buildRequest(protocol, cfg, messages, sampling, {stream})` → `{url, headers, body}`
- `parseSseEvent(protocol, eventName, dataStr)` → `{delta?, reasoning?, tool_calls?, done?, error?, usage?}`
- `parseComplete(protocol, json)` → `{text, reasoning?, tool_calls?}`
- `listModels(protocol, cfg)` / `testConnection(protocol, cfg)`
- `normalizeSamplingForProtocol(protocol, sampling)`（由现有 `filterSamplingForProvider` 扩展，不破坏已有 provider 白名单测试）

统一事件契约保持不变：UI 只消费 `delta` / `reasoning` / `tool_calls` / `done(text, aborted, reasoning)` / `error`。

#### 5.3.2 Claude 原生（Anthropic Messages API）

请求：

- URL：`{base}/v1/messages`（base 默认 `https://api.anthropic.com`；允许用户自定义代理地址，但明确 `api_protocol=anthropic`）
- Headers：`content-type: application/json`、`x-api-key: <key>`、`anthropic-version: 2023-06-01`（可选 `anthropic-beta` 后续再评估；第一版不强制 beta 头）
- 消息转换：
  - 开头连续 system 消息 → 顶层 `system`（文本块数组或字符串，保留顺序）
  - 后续 system → 按酒馆规则转 user（或合并到 system，需按酒馆样本验证）
  - assistant 的 `tool_calls` → `tool_use` block（`id`,`name`,`input`）
  - `role=tool` → user 的 `tool_result` block（`tool_use_id`,`content`）
  - `name` 属性拼入内容前缀（`Name: content`），因为 Claude 不支持 name 字段
  - 空消息/连续同 role 消息按 Anthropic 要求合并/补位，不能出现空 `messages` 或首条 assistant
- 参数映射：
  - `max_tokens` 必填：Veyra `max_tokens=0`（不限）时使用稳定默认（建议 4096，可配置；不要发出 0）
  - `temperature`、`top_p`、`top_k`、`stop_sequences`；过滤 penalties / min_p / repetition_penalty / seed 等
  - `tools`：`function` schema → `input_schema`；`tool_choice` 映射 `auto`/`any`/`tool`/`none`
  - 思考：第一版透传 `temperature` 等基础参数，`reasoning_effort` 可按模型能力映射 `thinking`（后续迭代，不在第一版强依赖模型名硬编码；先记诊断）
- 流式解析：
  - `message_start`（usage / role）
  - `content_block_start`（`text` / `thinking` / `tool_use`）
  - `content_block_delta`：`text_delta` → `delta`；`thinking_delta` → `reasoning`；`input_json_delta` 累积 tool input
  - `content_block_stop`、`message_delta`（stop_reason / usage）、`message_stop` → `done`
  - `error` 事件 → `error`，保留 HTTP 错误体前 300 字符
- 非流式：`complete_once` / `chat/complete` 解析 `content[]`（text/tool_use）并返回文本（必要时扩展返回 reasoning/tool 状态，保持旧 API 字段兼容）。

#### 5.3.3 Gemini 原生（Google Generative Language API）

请求：

- URL：`{base}/v1beta/models/{model}:streamGenerateContent?alt=sse`（非流式 `:generateContent`；base 默认 `https://generativelanguage.googleapis.com`）
- 鉴权：`x-goog-api-key` 请求头（不把 key 放查询串更安全；用户明确使用 Vertex/代理时可扩展）
- 请求体：
  - `systemInstruction`：合并 system 消息为 `parts`
  - `contents`：`role` 映射 `user` / `model`（assistant→model）；每轮 `parts` 包含文本、tool call/response（第一版先支持文本+基础工具声明，图像/多模态后续）
  - `generationConfig`：`temperature`、`topP`、`topK`、`maxOutputTokens`（`max_tokens` 映射）、`stopSequences`、`candidateCount:1`、`seed`（如果提供）
  - 按模型能力过滤：某些新模型不接受 temperature/topP/topK（例如版本规则），第一版先按 ST `sendMakerSuiteRequest` 的规则做最小过滤：遇到 `gemini-3.6/3.7-flash`、`3.5-flash-lite` 等不接受采样参数的模型时过滤采样并记录诊断；不要静默发送会导致 400 的字段
  - `tools`：OpenAI function schema → `functionDeclarations`；`tool_choice` → `toolConfig.functionCallingConfig`
- 流式解析：
  - SSE `data: {...}` 每块解析 `candidates[0].content.parts[]`：普通 `text` → delta；`thought: true` 的 part → reasoning；`functionCall` → tool_calls
  - `usageMetadata` 收集（若 UI/日志需要）；`finishReason` / 流结束 → done
  - 错误响应（非 200 JSON）→ error 并截断错误详情
- 非流式：解析 `candidates[0].content.parts[].text` 拼接文本。

#### 5.3.4 模型列表 / 连接测试

| 协议 | list models | test connection |
|---|---|---|
| OpenAI 兼容 | `GET {base}/models` + Bearer | 现有逻辑 |
| Claude | `GET {base}/v1/models`（x-api-key + anthropic-version） | 发送最小 Messages 请求或模型列表请求，返回明确错误 |
| Gemini | `GET {base}/v1beta/models`（x-goog-api-key） | `generateContent` 最小提示或 `/models` 校验 |

UI 需按协议给出不同默认 placeholder / 提示；模型下拉仍可手动输入模型名（不强制依赖模型接口）。

#### 5.3.5 PC、离线与 Android 实现路径

| 端 | 实现 |
|---|---|
| PC 在线 | `theater.py` 通过 Python adapters 构建请求/解析流；`routes_theater.py` 契约（`chat/stream`、`chat/complete`、`models`、`config/test`）不变 |
| PC 前端 | 仍把 `provider` / `api_protocol` 传给后端，不需要浏览器直连 Anthropic/Google |
| 手机离线 | `theater-offline.js` 用共享 JS `provider-adapters.js` 构建请求与解析流；`NativeLlmPlugin` 增加通用原始 SSE 透传（保留现有 OpenAI 专用 `stream` 兼容旧行为），或扩展为按协议返回原始事件；`completeWithNative` 用通用 `request` 返回 JSON 后交给 JS adapter 解析 |
| Android 原生 | 新增/扩展现有 `stream`：不要在主页面 WebView 直连 Anthropic/Google（CORS/密钥暴露风险）；通过原生插件发请求、可中止；错误信息保留状态码与响应体前段 |
| 测试 | Python mock HTTP 服务器 + JS 相同 fixture；Android 手动验证可稍后做，但必须有离线 JS 的 mock 流测试 |

#### 5.3.6 修改文件

- `app/services/theater_providers.py`（新增）：协议适配器、消息转换、SSE 解析、模型列表。
- `app/services/theater.py`：`resolve_endpoint` 增加 `api_protocol`；`stream_completion`/`complete_once`/`list_models`/`test_connection` 转发到 adapter；保留 OpenAI 兼容旧路径。
- `app/server/routes_theater.py`：透传 `api_protocol`（如 payload/config 已带）；无需改路由形状。
- `app/web/static/theater/prompt-pipeline.js`：`filterSamplingForProvider` 支持 `api_protocol`，与 `provider` 白名单兼容。
- `app/web/static/theater/theater-offline.js`：配置字段、`buildDirectRequest` 调用 JS adapter，流解析调用 JS adapter；`completeWithNative` 支持新协议。
- `app/web/static/theater/provider-adapters.js`（新增，纯 JS UMD 风格，与现有模块一致）。
- `mobile/android/app/src/main/java/com/veyra/app/NativeLlmPlugin.java`：通用 SSE 透传/请求支持。
- `app/web/static/theater/theater-ui.js`：协议选择、默认 URL/模型提示、模型列表/测试按钮、错误展示。
- `app/services/theater.py` 的 `export_mobile_api_config` / `compute_sync_diff`：包含 `provider`/`api_protocol`（不含 API Key 明文导出到日志；导出 API 配置保持明确用户操作）。
- `app/tests/test_theater.py`、`app/tests/theater_s3_s4.test.js`、新增 `app/tests/theater_providers.test.js`。

#### 5.3.7 测试与完成标准

- [ ] OpenAI 兼容路径完全回归：现有 `test_theater.py` 的 SSE/complete/模型列表/采样透传测试全部通过。
- [ ] `api_protocol=auto` 兼容旧配置：旧 `provider=gemini` + Google `/v1beta/openai` base_url 仍走 OpenAI 兼容；旧 gateway 不受影响。
- [ ] Claude mock 服务器：
  - 验证 URL、`x-api-key`、`anthropic-version`、`system` 顶层化、system 顺序、role 合并、`max_tokens` 必填、采样过滤、tools/tool_use/tool_result 映射。
  - 验证 SSE `text_delta`、`thinking_delta`、`tool_use`、`message_stop`、错误事件。
- [ ] Gemini mock 服务器：
  - 验证 URL（`streamGenerateContent?alt=sse` / `generateContent`）、`x-goog-api-key`、`systemInstruction`、`contents` role 转换、`generationConfig` 映射与采样过滤、function declaration/tool config。
  - 验证 SSE 文本块、`thought` reasoning、functionCall、错误事件。
- [ ] `complete_once` / `chat/complete` 对 Claude/Gemini 返回非空文本并正确报错；模型列表/连接测试有 mock 用例。
- [ ] 手机离线端 JS 测试使用同一套 Claude/Gemini 响应夹具，验证与 PC adapter 输出事件序列一致。
- [ ] 设置页切换协议时默认地址/提示正确，旧配置不破坏，Key 不回显、不写日志。
- [ ] Android 原生插件可编译，`tools/check.py` 通过，必要时构建 APK 并核对包内资源。

---

## 6. 优先级之外建议跟进的事（P2，非本方案主目标）

这些不阻塞上面四块，但和“更接近酒馆本体”相关：

1. **导入酒馆全局设置**：`settings.json` / `power_user` 中的 world info 全局配置、names_behavior、persona description position/depth/role、examples pin 等。用于让从酒馆迁来的用户少手工配置。
2. **Tokenizer 扩充**：当前 `token-counter.js` 只有 `cl100k_base` 精确计数；可增加 `o200k_base` / DeepSeek 词表（按需懒加载），减少临界上下文裁剪差异。
3. **世界书/预设编辑器体验**：高级字段编辑、批量导入导出、每角色 prompt 顺序的 UI 可视化；Veyra 现有编辑器功能较基础。
4. **诊断统一面板**：请求预览里集中显示宏展开、世界书激活/拒绝理由、预算、正则阶段、采样过滤；对排查复杂卡最有用。
5. **扩展兼容事件与 API 补全**：继续补 `ST-Prompt-Template` / `ST-BaiBai-Book` / `JS-Slash-Runner` 之外的高频事件/API；注意保持沙盒安全边界。
6. **长会话/性能**：宏 runtime、世界书多轮扫描、流式渲染在大历史下的性能基线，避免为了对齐语义引入明显卡顿。

---

## 7. 建议的落地批次与验收节奏

### 批次 1：P0-A 宏系统

- 先固化酒馆宏样本输出 → 扩 `macro-engine.js` → 接入 `prompt-pipeline.js` / `theater-ui.js` / `st-compat-shim.js`
- 验收：`theater_macros.test.js`、`theater_core.test.js`、`theater_s2_ejs.test.js`、`theater_bridge.test.js`、`theater_s3_s4.test.js` 全部通过
- 交付后跑 `tools/check.py`

### 批次 2：P0-B 世界书高级规则

- 先定全局配置默认与兼容策略 → 引擎归一化/扫描上下文/预算/最小激活/角色过滤 → UI 与同步 → 诊断
- 验收：`theater_lore_advanced.test.js`、`theater_core.test.js`、`test_theater.py`、`theater_cross_end.test.js`，并更新 `THEATER-COMPATIBILITY.md` 3.x 记录

### 批次 3：P0-C 提示词管理器

- 先补 `resolvePromptOrder` 与 per-card 存储 → 引擎边界（pin_examples 等）→ 管理器 UI → 同步保真测试
- 验收：新增提示词管理器测试 + 预设导入/同步/跨端回归

### 批次 4：P1 供应商协议

- 先抽象 adapter + 保持 OpenAI 路径 100% 回归 → Claude mock → Gemini mock → 离线 JS / Android 原生 → UI/配置迁移
- 验收：Python + JS 双侧契约测试、`tools/check.py`、APK 构建与包内资源检查；真实 API 端到端测试由用户提供/授权 Key 后单独进行

### 每个批次的统一 Definition of Done

- 功能实现 + 对应固定夹具 + 正反向测试
- PC 与 `mobile/www/theater/` 同步（涉及共享 theater 资源时）
- 旧存档/旧配置可读，无静默迁移破坏
- `tools/check.py` 全绿
- 更新实现文档/兼容清单，记录**已验证**与**未验证（例如真实 API / 真机）**的边界

---

## 8. 风险与待确认决策

### 已确认决策（2026-12-25）

1. **世界书全局预算默认**：先保留 Veyra 旧单书 `token_budget` 逻辑作为默认行为；全局预算（`world_info_budget` / `world_info_budget_cap`）作为显式开关启用，不强制改变旧用户行为。
2. **Claude / Gemini 第一版范围**：必须包含 tool calling 与 thinking 解析，不后置。
3. **协议选择 UI**：直接新增「接口协议」选择（`api_protocol`），保留旧 `provider` 语义，先做出来再按实际体验调整。
4. **酒馆全局设置**：需要同步从酒馆导入 `world_info` 全局设置与 `power_user` 提示词设置，因此 P0-B/P0-C 一并覆盖设置导入。
5. **基础主题与 UI 适配**：后续明确舍弃，不导入酒馆主题、布局、UI 行为设置与 `custom_css`；扩展设置也不做全局自动导入，只保留未来按扩展单独迁移的可能。

### 风险

1. **宏对内容展开的二次影响**：宏在系统提示/世界书/历史/正则替换前后被多次展开，需避免双重展开导致变量副作用或输出膨胀；保持现有“每次展开一个 runtime、写入事务化”的原则并加回归。
2. **世界书全局预算默认值兼容**：旧用户可能依赖“单书 token_budget / 无限递归”行为；需要明确默认或提供兼容模式。
3. **Provider 配置迁移**：旧 `provider=gemini/claude` 可能实际是 OpenAI 兼容网关；必须用 `api_protocol` 显式区分，避免升级后端点变更导致全部请求失败。
4. **离线端原生插件复杂度**：Android 侧需要重新编译与真机验证；第一版可先让 PC 在线端完整支持并保持离线回退明确报错，但目标是两端一致，不能默默把原生协议降级成 OpenAI 兼容请求。
5. **模型参数变体**：Claude/Gemini 不同模型对采样、thinking 支持不同；第一版采用白名单 + 模型规则过滤，宁可少传不支持字段，并把过滤结果写入诊断。

### 实施前建议确认的问题

1. **世界书全局预算默认值**：是否接受“默认按酒馆 25% 全局预算 + cap=0”，还是先保留 Veyra 旧单书 `token_budget` 为主、把全局预算设为显式开关？
2. **Claude/Gemini 第一版范围**：是否必须包含 tool calling / thinking 解析，还是先做普通流式文本 + reasoning + 基础工具透传，后续再补模型特定 thinking 参数？
3. **`api_protocol` 命名/UI**：是否直接新增“接口协议”选择（推荐），还是改成新的 provider 枚举值（会改变旧配置语义，不推荐）？
4. **是否需要同步从酒馆导入 world_info 全局设置和 `power_user` 提示词设置**：这会决定 P0-B/P0-C 是否顺带做设置导入，还是留给后续批次。

---

*本方案只覆盖单卡核心引擎与供应商协议，不包含群聊。实际实施时应以 SillyTavern 1.19.1 固定样本输出为准，逐项补充 `docs/THEATER-COMPATIBILITY.md` 中的验证证据。*

---

## 9. 实施记录（2026-12-25）

已完成实施并通过回归：

- **P0-A 宏系统**：补齐角色/聊天/时间/变量对象/指令宏、单卡 group 退化语义、`lastSwipeId` 1-based 语义，并统一展示层、请求层与 ST 兼容层运行上下文。
- **P0-B 世界书高级规则**：新增全局预算显式开关（默认保留旧单书 `token_budget`）、预算百分比/上限、`min_activations` 深度扫描、最大递归步数、全局大小写/整词/分组评分、角色/标签过滤、扩展扫描源、`ignoreBudget`、`vectorized` 跳过诊断、角色/全局书插入策略；PC 配置同步与离线端字段已打通。
- **P0-C 提示词管理器**：支持按 Veyra 角色卡保存独立 `prompt_order`、默认/当前角色作用域切换、重置为默认、提示词块角色/注入方式/深度/顺序/触发类型/覆盖保护编辑，补齐 `pin_examples` 固定示例，并提供酒馆 `settings.json` 导入（世界书全局设置与 `power_user` 提示词设置）。
- **P1 原生协议**：新增 `api_protocol`（auto/openai/anthropic/gemini），PC Python、离线 JS 与 Android `NativeLlmPlugin` 支持 Claude Messages 与 Gemini GenerateContent 原生请求，包含 tool calling、thinking/reasoning 请求与 SSE 解析；模型列表、连接测试、配置导出/同步和 UI 接口协议选择均已接入。
- **验证**：`tools/check.py` 全量通过（Python 1125/1125，JS 语法与 C# 宿主编译通过）；全部 `theater_*.test.js` 通过；`versionCode=163` 的 Android APK 构建成功。

