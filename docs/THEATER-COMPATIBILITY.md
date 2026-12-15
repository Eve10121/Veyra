# 剧场模式：SillyTavern 预设与角色卡兼容路线图

目标：同一份角色卡、预设、世界书和历史，在相同设置下，尽量产生与酒馆相同的模型输入。导入成功、字段保留、脚本不报错均不能单独作为验收依据。

对照基线：[SillyTavern 1.19.1 · release 快照 82b64a4](https://github.com/SillyTavern/SillyTavern/tree/82b64a45c34facbc98ff4b9f33c067d3ccab6a17)。重点比对 `public/scripts/PromptManager.js`、`openai.js`、`world-info.js`、`macros/`、`extensions/regex/engine.js` 和 `public/script.js`。独立实现行为，不移植上游应用。第三方扩展另行验收。

## 执行约定

- 按编号顺序推进。`[ ]` 未完成；`[x]` 已有实现和可复跑的回归测试。部分完成写在进度表里。优先先写能复现错误的用例，再改实现。
- PC 与 Android 离线端共用纯 JS，不引入新运行依赖。不改伙伴模式、沙盒权限或原始存档；裁剪只作用于临时请求。用合成夹具，不对真实卡片、消息或世界书做写入测试。
- 每批运行 `node app/tests/theater_core.test.js` 和 `.\.python\python.exe tools/check.py`，核对最终 messages 的角色、顺序、正文及 sampling。涉及离线包时再运行 `mobile/build-apk.ps1`，检查包内资源。不要把本地单测当成上游对跑或真机验证。

## 1 · P0 请求组装正确性

- [x] 1.1 深度：预设和扩展显式 0（含字符串）在末条历史之后，缺省回退 4；测试同深度顺序和短历史。
- [x] 1.2 触发条件：从生成入口传入类型；过滤普通块及绝对深度块。未设、空数组保持通用；区分 normal、regenerate、continue、swipe、impersonate、quiet，不新增无实现的生成按钮。
- [x] 1.3 角色覆盖：main、jailbreak 分别遵守角色优先开关、forbid_overrides 和禁用状态；支持 {{original}}；角色 extensions.depth_prompt 在有无预设时均只注入一次，保留 role 和 depth。
- [x] 1.4 世界书基础：角色卡 extensions.position 优先，保留显式 0；归一化内嵌选择逻辑、大小写、深度、角色；检查作者注释两侧在预设与默认管线均不丢失。
- [x] 1.5 采样：区分缺失、null、空串和 0；有无 prompts 统一回退及传递 top_k、惩罚项；验证 PC/离线序列化。
- [x] 1.6 上下文预算：预留回复空间，区分精确计数与估算；保留必要定义及最新输入，按预算选择示例与历史，检查深度注入后的总量；必要内容超限明确提示。缺失/禁用 chatHistory 需诊断，不盲目补写。验证 512 上限与 100×1000 字历史、空历史、超长单条、原会话不变。

## 2 · P0 宏系统

- [x] 2.1 统一解析器和注册表：嵌套、转义、注释、trim、未知宏保留与诊断，限制递归及展开量；沿用已有变量读取接口。
- [x] 2.2 角色、玩家和聊天环境：description、personality、scenario、charPrompt、charInstruction、mesExamples、lastMessage 系列、model、预算信息。
- [x] 2.3 会话/全局/消息变量隔离：set/get/add/inc/dec、条件与分支；预览不落盘、失败不重复写入，切换会话不串值。
- [x] 2.4 random、pick、roll、时间、日期、扩展宏与 outlet；可注入随机源和时钟，验证预览与生成副作用边界。

## 3 · P0 世界书激活与状态

- [x] 3.1 补齐位置 0–7：角色定义、作者注释、深度、示例前后、命名出口；验证未引用出口不污染正文。
- [x] 3.2 单词条 scanDepth、全词、概率、选择逻辑与递归排除/阻断/延迟；概率 0/100 边界及递归环回归。
- [x] 3.3 group、weight、override、scoring 与预算竞争；同组结果可重现。
- [x] 3.4 sticky、cooldown、delay 与回溯、分支、重生成、切换回复的状态恢复；提供逐条激活或排除理由。

## 4 · P0 正则 / P1 请求格式

- [x] 4.1 正则区分普通输入输出、显示、发给模型、编辑、开场白；覆盖 placement 1/2/3/5/6、旧版 0、runOnEdit、substituteRegex 三种模式；保留原文，避免重复执行。
- [x] 4.2 拆分多段 <START> 示例、名称和多行对话，处理示例预算、新对话/示例分隔、scenario_format、personality_format、wi_format。
- [x] 4.3 系统消息合并、names_behavior、空消息、续写和预填充；按模型能力处理，不向所有服务强发专属参数。补全作者注释频率及马甲注入位置。

## 5 · P1 扩展兼容（独立于酒馆本体）

- [x] 5.1 盘点 TavernHelper 实现、部分实现、占位、缺失；验证按钮渲染和事件回传，不以接口存在为通过。
- [x] 5.2 有界异步完成信号替代固定等待，验证 MVU 变量、SPreset 工具、生成取消、超时和跨会话隔离。
- [x] 5.3 评估常用 STscript 命令、模板与第三方依赖；不开放主页面、本地文件、伙伴记忆或原生桥权限。

## 6 · P2 格式扩展与持续验收

- [x] 6.1 识别 Chat Completion、Text Completion、Context、Instruct、System Prompt、Reasoning 类型；未支持的类型明确提示，不静默按聊天预设处理。
- [x] 6.2 评估 CharX 及 V3 内嵌资源；群聊另列 P3，不阻塞单角色卡兼容。
- [x] 6.3 在请求预览中列出未解析宏、禁用块、词条来源、正则阶段、预算与裁剪。建立普通卡、多开场白、复杂世界书、前端卡、宏与长历史的跨端固定样本，按基线对跑，并记录版本差异。

## 进度和证据

| 批次 | 状态 | 证据与剩余事项 |
|---|---|---|
| 1.1–1.3 | 第一批通过 | `app/tests/theater_core.test.js` 56–57 先复现再通过，合计 57/57；全量门禁 1072/1072，Ruff 未安装跳过。优先角色主提示与后置指令默认开启，可在剧场预设页分别关闭。仅 normal/regenerate 已有实际界面入口，其他触发类型为引擎测试。尚未做真机和上游运行时对跑。 |
| 1.4–1.6 | 第二批通过 | `app/tests/theater_core.test.js` 58–60 先复现后通过，合计 60/60；全量门禁 1072/1072。修复 extensions.position、作者注释合并、采样空值回退、top_k/惩罚项透传和临时请求上下文裁剪。上下文计数为稳定估算，不是模型 tokenizer 精确计数；尚未做真机及完整酒馆运行时对跑。 |
| 1.6 复核 | 修正 | 原先仅保首尾会被后置指令挤掉输入。现在按来源保留必要块和最新历史，按连续历史、示例组分配剩余预算，SPreset 后检查最终消耗，超限不发请求。预览含计数方式、预留量及诊断。默认仍为估算。 |
| 2.1–2.4 | 引擎通过 | `node app/tests/theater_macros.test.js`、剧场用例 61–63：独立解析器替换原正则，嵌套、惰性条件和变量回滚均已验证。修复直接写入会话全局变量的缺陷。变量仅在一次请求中共享，不跨请求持久化；扩展宏为注入接口，未桥接第三方脚本。pick 仅在本次请求内稳定。 |
| 3.1–3.4 | 已通过 | `node app/tests/theater_lore_advanced.test.js` 10/10；`node app/tests/theater_core.test.js` 63/63。世界书状态仅在非空且未取消的成功生成后写入会话，按消息前缀过滤旧分支。新增每条 swipe 候选的 loreTimers 快照，并在组装前按当前 swipe_id 恢复；仍需真机验证。全量 1072/1072；Ruff 未安装跳过。未打包、未真机或上游运行时对跑。 |
| 4.1–4.3 | 已通过 | `theater_regex_stages.test.js` 7/7、`theater_formats.test.js` 9/9、`theater_core.test.js` 63/63。正则阶段、示例分组、名称模式、续写/预填充、作者注释和预算回归均通过。模型能力只由运行时设置提供，导入预设不能自行开启预填充。 |
| 5.1–5.3 | 已通过范围 | `theater_bridge.test.js` 5/5、`theater_stscript.test.js` 通过。脚本按钮、MVU 异步保存、SPreset 工具声明、超时、取消、宏、原始生成、世界书读取和事件总线边界均已验证。完整 STscript 解释器和第三方依赖生命周期仍未承诺。 |
| 6.1–6.3 | 已通过 | `theater_types.test.js` 通过。`theater_cross_end.test.js` 覆盖普通卡、多开场白、复杂世界书、前端卡、宏、禁用块、作者注、人设、长历史和 PC/Android 独立环境一致性。通过 SillyTavern 1.19.1 固定提交 `82b64a45c34facbc98ff4b9f33c067d3ccab6a17` 的 `openai.js` 名称模式、示例解析和消息顺序对照。请求预览含宏、世界书、正则、跳过块、预算和裁剪诊断。CharX 仅完成评估，未实现 ZIP 资源导入。 |
| 基线 | 已审查 | 官方 Default.json + 合成历史复现：深度 0 被当作 4、continue 块混入普通请求、内嵌深度词条走 afterChar、无 prompts 的 null 被当作 0、512 上限仍组装 10 万字符。未作完整上游运行时对跑。 |
