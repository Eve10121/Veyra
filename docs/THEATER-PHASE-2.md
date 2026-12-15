# Veyra 剧场第二阶段：酒馆兼容实测与收尾计划

**状态：P0、P1 与 P2 全部验收完成（含 Android 真机 iQOO Neo 11 至尊版 / Android 17 / WebView 158.0.8127.92 联网与离线复测）；P3（群聊）待按需排期。**

第一阶段已完成本地实现和自动化回归。上次项目门禁为 1072/1072，Ruff 未安装跳过。PC 与 Android 离线脚本在独立 JS 环境通过了 10 个合成场景。酒馆源码对照覆盖四种名称模式、历史顺序和多行示例。以上结果不代表完整酒馆运行时、真实扩展或 Android 真机已通过。

第二阶段先回答三个问题：同样的卡和预设送给模型的内容是否一致？切换回复、取消和重启后状态能否恢复？手机离线模式能否复现 PC 的行为？

## 执行顺序

| 优先级 | 交付结果 | 完成条件 |
|---|---|---|
| P0 | 完整请求差异表、关键流程实测记录、真机报告 | 无未解决的丢消息、错序、串会话、重复写入或离线资源缺失问题 |
| P1 | MVU、前端卡、常用脚本的兼容清单与修复 | 每项标明支持、部分支持或不支持，已支持行为有可复跑用例 |
| P2 | CharX 资源导入和更准确的上下文计数 | 分项验收，失败可恢复，回退方式可见 |
| P3 | 群聊独立方案 | 明确需求后单独排期，不阻塞单角色验收 |

约定：只有留下验收证据才勾选。缺少样本、设备或授权时记为“待验证”。每个缺陷先固化最小复现，再修复、复测并更新记录。保持伙伴模式与剧场隔离，PC 和 Android 优先共用同一份逻辑，不扩大脚本沙盒权限。

## P0 · 先验证实际使用链路

### 1. 准备固定样本与对照环境

- [x] 以 [SillyTavern 1.19.1 固定提交](https://github.com/SillyTavern/SillyTavern/tree/82b64a45c34facbc98ff4b9f33c067d3ccab6a17) 为基线，记录 Veyra 版本、扩展版本、模型、上下文上限、回复预留量、角色名和用户名。
  - 已记录基线：SillyTavern 1.19.1 (`82b64a45`，隔离 `--dataRoot` 禁用第三方扩展纯本体对照；本地已装扩展版本 `JS-Slash-Runner 4.13.0`、`ST-BaiBai-Book 1.3.7`、`ST-Prompt-Template 1.17.9`)、Veyra `v0.4.12` (`fcc4690`)、模型 `deepseek-v4.1-flash`、预设上下文 `2000000`（Veyra 预设上限 `1000000`）、回复预留量 `81920`（用户原存档设过 `0` 不限，同配对齐为 `81920`）、角色名 `江念`、用户名 `风早神人`。
- [x] 优先使用公开许可样本或经授权的脱敏副本。使用独立测试会话，不改原卡、原存档或伙伴记忆。仓库只保留可分享的最小夹具，日志移除密钥和私人对话。
- [x] 首轮选普通卡与复杂预设各一份，建立对照流程后再扩到下表。固定历史、时间与随机条件。无法固定的字段单独记录，避免把随机差异当成错误。

| 样本 | 操作 | 重点观察 |
|---|---|---|
| 普通 V2/V3 单角色卡 | 导入、首轮发送、重新生成 | 角色定义、示例、首条用户输入、后置指令 |
| 多开场白卡 | 选择第二开场、切换回复、重载 | 仅当前候选进入请求，候选索引恢复正确 |
| 复杂预设与世界书 | 触发关键词、撤回、改写后重发 | 禁用块、深度 0、递归、分组、作者注、冷却与来源 |
| MVU 状态卡 | 更新数值、取消、切分支、重启 | 每轮只更新一次，旧分支和其他会话不受影响 |
| HTML 状态栏卡 | 渲染、点按钮、编辑、切会话 | 显示与发送正则分离，按钮只作用于所属卡 |
| 长历史与宏 | 接近预算上限、超长输入、预览后发送 | 最新输入保留，裁剪可解释，预览无写入副作用 |

### 2. 对比完整请求，定位第一处差异

- [x] 让实际运行的酒馆和 Veyra 指向同一个本地模拟模型接口，返回固定回复。采集最终请求体，并与剧场请求预览交叉核对。无需把样本上传到第三方模型。
- [x] 逐条比较 `messages` 的顺序、`role`、`name` 和正文，检查 `tools`、采样参数、回复上限和上下文裁剪。保留原始顺序与换行，只忽略明确列出的动态字段。
- [x] 普通发送、重新生成各跑一次。续写等仅有引擎入口的功能单列，避免把函数测试记作界面验收。
- [x] 将差异分为实现缺陷、配置差异、模型限制或暂不支持。记录首个不同的消息索引、原因与复测结果。修复后同时跑 PC 和离线脚本样本。

**通过条件：** 每个样本都有请求对照记录，关键内容无意外丢失、重复或错序。任何保留差异都能说明触发条件和用户影响。

### 3. 验证取消、切换和存档恢复

- [x] 在脚本等待回执时取消生成或切到另一会话，确认旧请求不会继续发送，迟到的回调不会污染新会话，预览不会显示旧内容。
- [x] 模拟脚本超时、模型失败和重试，检查输入、MVU 变量和世界书计时器。失败时不重复提交，超时有可见提示。
- [x] 切换两条候选回复，分别编辑、重新生成和重启，核对各自变量与世界书状态。再进入伙伴模式，确认没有剧场提示词或变量残留。

### 4. Android 打包与真机复测

- [x] 打包前确认版本变更。`mobile/build-apk.ps1` 会更新版本号，获得确认后再执行。记录构建版本、设备型号、Android 与 WebView 版本。
  - 已记录：最新构建版本 `v0.4.12`（`versionCode=138`，`mobile/dist/veyra-debug.apk`，`5,333,472` 字节，SHA-256 `a6abb5d80ca7f68f428799c0d6e81f1980287e739502810798fad73a02f06bde`；真机连续实测跨越 `135→138`）；实测真机型号 `iQOO Neo 11 至尊版`、系统 `Android 17`、WebView `158.0.8127.92`。
- [x] 核对 APK 内脚本、样式和本地依赖，检查离线冷启动、导入、历史读取、前端卡渲染和触控。断网时仅验收本地功能，模型请求另接可达的测试接口。
  - 已验证：APK `assets/public/theater/` 共 25 项资产与 `app/web/static/theater/` 零差异；独立离线壳 `42/42` 资源 200 且零报错；真机（`iQOO Neo 11 至尊版` / `Android 17`）实测断网页面显示正常、状态栏正常渲染，联网发送与重新生成正常，彻底关闭 App 重启后聊天记录与副 API 均完整保留。过程中修复了 `preset-types.js` 误拒 ST 官方 Chat Completion 预设的缺陷。
- [x] 分别验证手机连接 PC 服务与手机独立离线模式。使用同一份样本，对比 PC、手机联网和手机独立模式的请求、状态与重启恢复。
  - 手机连 PC 在线模式真机已复测通过（`iQOO Neo 11 至尊版` 确认江念下柏宝书按钮与脚本按钮共存且首轮回复正常放行）。
  - 手机独立离线模式真机已复测通过（32/32 消息与参数同 PC/ST 1.19.1 零差异，发送/重生成/重启保留记录与副 API、首轮柏宝书自动摘要与浮窗提示均通过）；并修复了真机暴露的柏宝书 1.5s 防抖 `ctx.saveChat()` 在流式期间抹掉正在生成的助手消息竞态（`applyChatArrayBackToSession` 原地保留 `_streaming` 占位且不提前落盘），补 `theater_bridge.test.js`（10/10）回归并构建 `v0.4.12 (138)`。

**P0 收尾条件：** 以上四步有记录，阻断性缺陷清零，自动化回归通过。没有真机记录时保留“真机待验收”。

## P1 · 按样本暴露的问题补扩展

- [x] **MVU 与变量持久化：** 区分一次请求内的宏变量和需要保存的聊天、消息、脚本变量。验证连续多轮、分支回退、重启、失败回滚与跨卡隔离。避免将临时变量全部写入存档。
  - 已实现并验证：`macro-engine.js` 请求内临时变量不落盘；`theater-ui.js` 与 `regex-renderer.js` 将 `message`（含 `extra.swipeVariables` 按候选分槽）、`chat`（`chat_metadata.variables`）、`script`（`chat_metadata.script_variables[script_id]`）与 `global`（`chat_metadata.global_variables`）四类持久化作用域严格隔离；`lorebook-engine.js` 阻断跨卡 `[InitVar]` 串卡泄漏。回归见 `theater_bridge.test.js`（6/6）与 P0.3 双候选活体实测。
- [x] **前端卡与 TavernHelper：** 验证动态按钮、异步回执、局部刷新、旧帧销毁、本地依赖和离线降级。记录所测扩展版本及缺失 API。
  - 已实现并验证：动态按钮、异步回执与旧帧销毁见 `theater_bridge.test.js` 及白百合/P0.3 活体实测；`refreshOneMessage` 改为按 `message_id` 单行局部刷新（`upsertMessageRow`）；本地 jQuery/Vue/YAML/Lodash 缺失时写入 `本地依赖` 警告日志区分离线资源缺失与脚本异常；已测上游扩展版本（`JS-Slash-Runner 4.13.0`、`ST-BaiBai-Book 1.3.7`、`ST-Prompt-Template 1.17.9`）与兼容边界同步更新至 [扩展兼容边界](THEATER-EXTENSIONS.md)。
- [x] **STscript：** 先逐条实测 `/echo`、`/setinput`、`/send`，确认输入内容、发送次数与失败反馈。区分沙盒 `triggerSlash` 和当前返回空管道的宿主接口。再按样本需求排期 `/getvar`、`/setvar`、`/if`、管道和 `/run`。未实现命令明确提示，限制执行步数与嵌套深度。
  - 已实现并验证：新增纯 JS 有界引擎 `app/web/static/theater/stscript-engine.js`（PC 与 Android 离线端共用），支持 `/echo`、`/setinput`、`/send`、`/pass`、`/getvar`、`/setvar`、`/addvar`、`/incvar`、`/decvar` 及全局变体、`/if`、`/run` 与 `|` 管道、`{{pipe}}` 插值；硬性限制 `MAX_STEPS=64`、`MAX_DEPTH=8`、`MAX_SENDS=1`、`MAX_INPUT_CHARS=32768`，未实现命令明确提示并记录日志；同时接通沙盒 `onTriggerSlash` 与宿主 `st-compat-shim.js` `executeSlashCommandsWithOptions`。回归见 `theater_stscript.test.js`。
- [x] **SPreset 与模板：** 覆盖工具增量、取消、回复格式化及不支持的模板依赖。模型能力由运行时决定，不让预设自行开启专属能力。模板代码不得在主页面执行。
  - 已实现并验证：`theater_stscript.test.js` 覆盖 `createSPresetToolCallFormatter` 流式 `pushDelta` 增量拼接与异常兜底格式化；`theater_formats.test.js` 与 `theater_cross_end.test.js` 验证预设不能自行声明 `assistantPrefill`/`continuePrefill` 等模型能力；`macro-engine.js` 新增 EJS (`<% ... %>`) 与 Handlebars 块模板 (`{{#each/with/unless}}`) 非执行检测诊断，按原文保留且绝不在主页面执行。回归见 `theater_macros.test.js`。

## P2 / P3 · 后续独立功能

- [x] **P2 CharX 与 V3 资源：** 先支持卡片正文、头像与本地图片引用。限制解包体积和文件数，拒绝越界路径。验证缺失资源、损坏包、重复导入和失败回滚。第一阶段仅完成评估。
  - 已实现并验证：新增纯 JS 零外部依赖模块 `app/web/static/theater/charx-parser.js`（PC 与 Android 离线端共用），仅解析 ZIP Central Directory，限制包体积 50 MB / 条目数 200 / 单文件 10 MB / 总解压 32 MB / 高压缩比炸弹与流式实际解压上限，严格拒绝 `..` 路径穿越、绝对路径、盘符与包内重复路径；仅解包 `card.json` 声明且通过真实文件头魔数校验的 PNG/JPEG/WebP/GIF 位图存入 `card_assets` Data URL（绝不写桌面路径或穿透沙盒）；支持主头像选取、重名自动编号、缺失/外部/不安全资源诊断、重复导入保留原卡与保存失败自动回滚；独立 V3 JSON 资源（`extractV3CardAssets`）与 CharX ZIP 分开验收；`display-transforms.js` 支持安全渲染本地图片引用与缺失占位；`app/services/theater.py` 同步校验 `card_assets`。回归见 `app/tests/theater_charx.test.js`（6/6）与 `app/tests/test_theater.py`。
- [x] **P2 Token 计数：** 先选一个可验证的模型接入对应计数器，对照中英文、长历史和工具声明。无匹配计数器时继续估算并明确标注，必要内容超限时提示用户。
  - 已实现并验证：新增纯 JS Byte-Level BPE 计数器 `app/web/static/theater/token-counter.js` 并内置 MIT 许可 `vendor/cl100k_base.json`（PC 与 Android 离线端共用），对 `gpt-4` / `gpt-4-turbo` / `gpt-3.5-turbo` 等 `cl100k_base` 模型提供真实精确计数（对照官方 `tiktoken 1.0.22 cl100k_base` 在英文、大写缩写、中文 RP、中英混排 Markdown、Emoji、30 轮长历史 1680 tokens、OpenAI tools schema JSON 78 tokens 等 7 类样本 100% 逐 token ID 零误差一致）；其余未匹配模型诚实回退估算并标明原因；`prompt-pipeline.js` 与 `theater-ui.js` 提示词查看器及浮窗告警在必要内容超限时输出精确/估算数值与调整建议。回归见 `app/tests/theater_tokens.test.js`（5/5）。
- [ ] **P3 群聊：** 单列发言顺序、成员身份、群组提示词、世界书作用域及存档迁移设计，确认需求后再实施。

## 每批复测与记录

在仓库根目录执行。跨端测试依赖已同步的 `mobile/www/theater` 静态副本，先核对其版本。单独同步静态文件即可，不必为测试触发 APK 构建。

```powershell
foreach ($suite in 'core','macros','lore_advanced','regex_stages','formats','bridge','types','stscript','charx','tokens','cross_end') {
    node "app/tests/theater_$suite.test.js"
    if ($LASTEXITCODE) { throw "剧场专项失败：$suite" }
}
$env:VEYRA_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
$env:PYTHONIOENCODING = 'utf-8'
.\.python\python.exe tools/check.py
if ($LASTEXITCODE) { throw '项目门禁失败' }
git diff --check
```

每个样本复制一行，附脱敏差异或对应回归用例。结果填“通过 / 失败 / 待验证 / 不适用”，不适用需注明原因。

| 样本与版本 | 操作 | 酒馆预期 | PC | 手机联网 | 手机独立 | 首处差异与影响 | 修复及复测证据 |
|---|---|---|---|---|---|---|---|
| 江念 (V2) + FemirisDS_11 (2)；ST 1.19.1 `82b64a45` vs Veyra `v0.4.12` (`fcc4690`+) | 首轮发送 | 32 条 messages；`temp=1, top_p=1, pres=0.04, freq=0, max_tokens=81920` | 通过（32/32 消息一致；`top_k=300` 与 `reasoning_effort="high"` 为保留参数差异） | 真机待验收 | 独立离线壳 32/32 消息与参数同 PC 一致（`003_offline.json`）；真机待验收 | 首处差异在 `MSG #0`：小写 `<user>` 未展开（5 条受影响）；次处为预设提示词被 `.trim()` 吃掉首尾换行与合并空行（5 条受影响）及 `strip_think_blocks` 误裁剪无思考标签的助手块（2 条受影响）；参数项 `top_k`/`reasoning_effort` 酒馆对 Custom OpenAI 省略，Veyra 透传 | 修复 `macro-engine.js`、`regex-renderer.js` 大小写不敏感 `<user>/<bot>/<char>`；`prompt-pipeline.js` 预设管线改传 `runtime.expand`；`theater.py` 无思考块不 `.strip()`。新增 `theater_macros.test.js`、`theater_formats.test.js`、`test_theater.py` 回归；PC 与离线壳活体对跑均 32/32 零差异，且与 `#thHelpOpenPrompt` 预览一致 |
| 江念 (V2) + FemirisDS_11 (2)；ST 1.19.1 `82b64a45` vs Veyra `v0.4.12` (`fcc4690`+) | 重新生成 | 与首轮同为 32 条 messages | 通过（32/32 消息一致） | 待验证 | 离线 JS 同管线通过；真机待验收 | 同上；修复后 32/32 消息逐字节一致，仅保留 `top_k`/`reasoning_effort` 透传差异 | 活体对跑 `006_st.json` vs `010_veyra.json` 32/32 零差异 |
| 白百合 (V3 多开场白 + 21 词条 + 6 正则 + HTML 状态栏) + FemirisDS_11 (2)；ST 1.19.1 `82b64a45` vs Veyra `v0.4.12` (`eec0e32`+) | 切开场 2/4、首轮、重生成 2/2、切候选、重载、次轮 | 首轮/重生成 32 条，次轮 33 条；仅当前开场与当前候选进入请求，HTML 状态栏不泄漏 | 通过（核心 32/32、33/33 对齐；另含酒馆助手脚本注入的 `<current_state>` 1 条） | 待验证 | 离线 JS 同管线同步；真机待验收 | 1) 世界书条目经 `macro` 误裁剪 4 处尾部换行（9/25903 字符）；2) 次轮第 0 楼 `……` vs `…` 属非破坏性原文存盘与酒馆原地改写的已知边界；3) 触发暴露跨卡 `[InitVar]` 串卡泄漏缺陷 | 修复 `prompt-pipeline.js` 世界书改用 `runtime.expand` 不裁剪；修复 `lorebook-engine.js` `extractInitVarFromWorldbooks` 禁止读取其他角色卡专属世界书，并补 `theater_core.test.js` 串卡回归；刷新后开场 `2/4` 与候选 `2/2` 均完整恢复 |
| 合成卡 `P0-WB-Test` + `P0-WB-Preset`（深度 0、递归、分组覆盖、冷却=3、禁用块、编辑重发）；ST 1.19.1 `82b64a45` vs Veyra `v0.4.12` | 首轮、次轮冷却拦截、编辑重发 | 首轮 10 条、次轮 12 条（冷却拦截 `[COOLDOWN]`）、编辑重发 7 条 | 通过（首轮 10/10、次轮 12/12、编辑重发 7/7 消息与参数 100% 逐字节一致） | 待验证 | 离线 JS 同管线同步；真机待验收 | 初轮抓包发现旧会话泄漏白百合 `stat_data`（串卡缺陷）；同时核实酒馆 `cooldown` 按消息数计（单轮加 2 条消息，需设 3 才跨轮拦截） | 修复 `lorebook-engine.js` 跨卡 `[InitVar]` 隔离与 `theater-ui.js` 切卡先销毁旧脚本帧；复跑确认 `vars_keys=[]` 零串卡且 `EXACT_FULL=True` |
| 合成卡 `P0-MVU-HTML-Card` + `P0-WB-Preset`（MVU JSONPatch + 沙盒 HTML 状态栏按钮） | 首轮、点 iframe 按钮、重生成、建分支、次轮、重载 | 每轮只更新一次，显示与发送正则分离，按钮触发 `/setinput`，分支与他卡隔离 | 通过（`hud_leak=False`；首轮 100/10→85/25，重生成不叠加→60/40，次轮携带 60/40；按钮精准填入输入框；他卡 `vars={}`） | 待验证 | 离线 JS 同管线同步；真机待验收 | 观察到 `messages[i].variables` 当前未按 `swipe_id` 分槽保存（`loreTimers` 已按候选分槽），纳入 P0.3 候选切换变量核验 | 活体抓包 `s45` 1/2/3 与落盘会话 `sess_49cc...`/`sess_6f05...` 核验通过 |
| 合成卡 `P0-WB-Test` + `P0-Budget-Preset`（13 条长历史、1024 上限/256 预留、递增宏、禁用块）；ST 1.19.1 `82b64a45` vs Veyra `v0.4.12` | 第 7 轮发送 + 提示词查看器核验 | 保留系统块与第 7 轮最新输入，裁剪旧历史，展开 `{{incvar}}` 返回新值 `2` | 通过（最新输入保留、`trimmed=true, dropped=10, reserved=256`、原 15 条存档与变量零污染） | 待验证 | 离线 JS 同管线同步；真机待验收 | 1) 首处差异在 `MSG #0`：酒馆 `{{incvar}}/{{decvar}}` 返回递增/递减后的数值，Veyra 原返回空串；2) 酒馆真实 tokenizer 留 10 条、Veyra 估算留 9 条（1 条边界差，属 P2 精确计数范围） | 修复 `macro-engine.js` `inc/dec` 返回新值并同步更新 `theater_macros`/`theater_core`/`theater_formats` 用例 |
| P0.3 取消/切会话/超时/500失败重试（`P03-慢脚本卡` 2400ms 延迟脚本 + `P03-干净对照卡`） | 等待回执时停止、切卡、超时+HTTP 500+重试 | 停止与切卡均不发模型请求、无迟到回调污染、预览不串旧会话；超时可见提示，500 不锁冷却，重试恢复 | 通过（停止与切卡均为 0 请求发出；对照卡 `vars=None`、预览提示未发起请求；日志见 `脚本回执超时`；500 未提前落盘冷却，重试 `has_SLOW_CD=True` 且正常回复） | 待验证 | 同源码已同步；真机待验收 | 审查发现 `theater-ui.js` 原未传 `AbortController.signal` 给 `broadcastToIframesAndWait`、等待期间未置 `streaming=true`、忽略超时返回值、重生成失败残留空候选槽位 | 修复 `theater-ui.js` 统一 `abortPendingGeneration`、`sessionEpoch` 防旧回调、传递 `signal` 与超时提示、重生成失败回滚空槽位 |
| P0.3 双候选变量/世界书重载与伙伴隔离（`P03-双候选状态卡`） | 首轮 `1/2`、重生成 `2/2`、切回 `1/2` 改补丁为 `77/33`、切 `2/2` 刷新重载、切回 `1/2` 次轮发送、切回伙伴模式 | 两条候选变量与世界书计时独立恢复，编辑与重载后精准携带 `HP=77 GOLD=33` 且冷却生效，伙伴模式 0 剧场残留 | 通过（`swipeVariables={'0': 77/33, '1': 40/99}`、`loreTimers` 按候选分槽、次轮实发 `HP=77 GOLD=33` 且 `has_TREASURE=False`；切伙伴模式后剧场 iframe 数 `0`、0 提示词残留） | 真机待验收 | 同源码已同步；真机待验收 | 审查发现单条消息 `variables` 原未按 `swipe_id` 分槽，且分支未拷贝回滚后的 `chat_metadata` | 在 `theater-ui.js` 新增 `recordSwipeVariables`/`resolveSwipeVariables` 按候选分槽持久化与切候选/编辑回写，分支补齐 `chat_metadata` 继承 |
| P0.4 APK 构建与真机复测（`v0.4.12` / `versionCode=135→138`；`iQOO Neo 11 至尊版` / `Android 17` / WebView `158.0.8127.92`；`江念` + `FemirisDS_11 (2)` + 柏宝书） | 真机断网/离线发送重生成/重启恢复 + 手机连 PC 在线模式 + 离线首轮摘要与拦截通知 | 离线冷启动、状态栏、发送/重生成、重启保留聊天记录与副 API；在线/离线保留柏宝书入口、首轮自动摘要后连续输出正文、拦截时有可见浮窗与提示楼 | 通过 | 通过（真机确认柏宝书按钮恢复且浮窗可见） | 通过（32/32 一致、发送/重生成/重启保留记录与副 API、首轮自动摘要与浮窗提示通过；v138 修复流式期间 `ctx.saveChat` 抹掉回复竞态） | 1) `onScriptButtonsChanged` 清空 `#extensionsMenu`；2) `syncFromSession` 重建 `ctx.chat` 与拦截器顺序倒置；3) 离线端原跳过 `generate_interceptor`；4) `window.toastr` 原仅打 console 且未接 `/sendas`/`/hide`；5) 柏宝书首轮摘要 1.5s 后触发 `ctx.saveChat()` 把流式中的 `targetMsg` 从 `session.messages` 抹掉导致首轮摘要后无回复 | 修复 `theater-ui.js`、`st-compat-shim.js`、`theater-extensions.js`、`theater.css`（DOM 浮窗 `toastr`、`/sendas`、`/hide`、流式期间 `applyChatArrayBackToSession` 保留 `_streaming` 占位与 `saveSessionFn` 保护）；补 `theater_bridge.test.js`（10/10）并构建 v138 APK（`a6abb5d8…`） |

**第一阶段参考：** [兼容路线图](THEATER-COMPATIBILITY.md) · [扩展兼容边界](THEATER-EXTENSIONS.md) · [格式与资源评估](THEATER-FORMATS.md)
