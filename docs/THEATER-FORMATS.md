# Veyra 剧场：酒馆预设与角色资源格式边界

本文基于 [SillyTavern 1.19.1 · release 快照 `82b64a45`](https://github.com/SillyTavern/SillyTavern/tree/82b64a45c34facbc98ff4b9f33c067d3ccab6a17)，以及 Veyra 当前导入和请求组装代码。此评估用于设定兼容边界，不表示未列出的酒馆扩展或每个模型后端都已兼容。

## 预设：为什么要先判格式

酒馆的 UI 在 [preset-manager.js](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/preset-manager.js#L553-L578) 区分 Text Generation、Chat Completion、Context、Instruct、System Prompt 和 Reasoning 预设，切换保存路径也分别处理，见同文件 [L655-L672](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/preset-manager.js#L655-L672)。单看 `.json` 扩展名或温度参数无法识别格式。

| 官方内置分类/示例 | 可辨字段 | Veyra 剧场当前行为 | 本次边界 |
|---|---|---|---|
| OpenAI / Chat Completion，`default/content/presets/openai/Default.json` | `prompts`、`prompt_order`、`openai_max_context`、`openai_max_tokens`、`wi_format` 等 | 有提示词排序、角色/世界书注入与通用采样管线 | 支持常用 Chat Completion 形状；不承诺每个供应商专属选项有同一含义 |
| 仅 Chat Completion 采样参数 | `temperature`、`top_p`、`top_k`、惩罚项、token 上限 | 无 prompt 块仍可作为项目采样设置 | 必须接受，包括合法的 0；不能仅因缺 `prompts` 拒绝 |
| Text Completion Context，`context/Adventure.json` | `story_string`、`example_separator`、`story_string_position/depth/role` | 请求组装器不解释完整 context 模板 | 不支持；导入时给出类别明确的中文错误 |
| Instruct，`instruct/Adventure.json` | `input_sequence`、`output_sequence`、`system_sequence`、activation regex 等 | 没有成对 sequence 模板引擎 | 不支持；不要将其悄悄当 Chat Completion 使用 |
| Text Generation / Kobold / Novel，例：`textgen/Default.json`、`kobold/Neutral.json`、`novel/Asper-Kayra.json` | `temp`、`rep_pen`、`sampler_order`、`tail_free_sampling` 等及各类专有 sampler | 仅支持项目映射的部分 Chat Completion 参数 | 不支持整套 sampler / logits 语义；错误注明检测到的模板类型 |
| System Prompt，`sysprompt/Actor.json` | `content`、`post_history` | 角色卡覆盖和预设主提示并非该预设类型的完整 UI 生命周期 | 不支持独立 System Prompt 预设格式 |
| Reasoning，`reasoning/Blank.json` | `prefix`、`suffix`、`separator` | 仅消费 Chat Completion 请求上的有限 reasoning 配置 | 不支持此独立模板文件；不能把常规提示词中的同名字段当格式标记 |
| SPreset 扩展 | `extensions.SPreset`，如 ChatSquash、工具/最终请求处理 | preset-engine 有单独 SPreset 路径 | 可在 Chat Completion 请求上兼容已实现的 SPreset 子集；不是新预设类型，也不应被拒绝 |

版本化格式守卫在 `app/web/static/theater/preset-types.js`。调用约定：

```js
// 在读取文件后、任何保存或规范化之前
const typeInfo = T.presetTypes.assertSupported(parsed);
// typeInfo.kind: "chat-completion" | "spreset"
// 不支持时抛 Error，message 为给用户看的中文说明；捕获后提示并跳过这个文件。
```

DOM 文件导入建议接入点：`theater-ui.js` 的 `psFileEl.onchange`，在 `JSON.parse(await file.text())` 之后、`applyImportFileName` 和 `storage().savePreset` 之前调用 `T.presetTypes.assertSupported(parsed)`。桌面与 Android 使用同一份前端导入函数。设置表单中的普通采样值和历史自有项目预设不是酒馆导入文件，不应不加上下文地套用同一守卫。若预设包是 `{presets:{...}}`，按其首个或被用户选择的子项判断；不能只因根对象有包容器就拒绝。若同一对象含已知其他格式字段和 Chat Completion 字段，拒绝模板字段的静默误解释，后续再考虑显式转格式功能。

## 角色卡 / CharX / V3

### 目前已有

- PNG `chara` / `ccv3` 元数据及 JSON 卡解析；卡片未知字段尽可能保留。
- Card V3 的 `alternate_greetings`、`character_book`、`extensions` 等属于卡数据，独立于预设分类器，不得因守卫不识别而删除。

### V3 不是独立的 ZIP 角色包

V3 JSON 卡承载较多扩展数据；当内容为 data URL 或位于卡里的角色卡字段时，需要按 UTF-8/PNG 元数据导入、保留 `spec_version` 和未知字段，并按资源引用语义展示或明确报告未处理资源。上游 Card V3 解析集中于 [character-card-parser.js:L1-L55](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/character-card-parser.js#L1-L55)，角色数据导入、替代开场及世界书字段见 [characters.js:L572-L705](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/endpoints/characters.js#L572-L705)。保留字段和渲染/执行资源是不同兼容等级；卡内脚本仍须遵循 Veyra 沙盒与权限隔离。

### CharX：当前不解包

`.charx` 是 ZIP 包，不是改后缀的 PNG。酒馆实现会读取 `card.json`、解析卡内 assets 的 URI，再按资源类型取图标、表情/动作资源、背景与其他资源并写入角色资源目录：[charx.js:L10-L13](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L10-L13)、[L63-L108](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L63-L108)、[L173-L208](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L173-L208)、[L251-L285](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L251-L285)，并经 [characters.js:L758-L765](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/endpoints/characters.js#L758-L765) 导入。目前本工作不实现 ZIP/CharX 解包。UI 应将 `.charx` 明确提示为“暂不支持此打包格式；可在导出端另外取得 PNG 或 JSON 卡”，不可静默把 ZIP 字节当 PNG/JSON 读入。

### V3 / CharX 后续实现约束

后续若实现 CharX，单独评审 ZIP 炸弹、路径穿越、重复文件、超大资源、MIME/图片解码边界、外部 URI、重复 asset 名称、导入回滚与 Android 存储授权；只读取 `card.json` 声明且路径规范化验证通过的包内资源。资源读写不能让角色卡脚本穿透 iframe 沙盒或访问桌面文件系统。独立 V3 JSON 卡的引用资源不自动等于 CharX ZIP assets，须分开验收。

## 群聊角色卡：独立 P3 能力

群聊不只是把几个角色卡内容拼成一个 prompt。酒馆有明确的 activation strategy 与 generation mode 枚举，见 [group-chats.js:L122-L135](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/group-chats.js#L122-L135)，分组生成运行入口见 [L945-L1035](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/group-chats.js#L945-L1035)。各模式可能影响自然/名单/池式/手动选择、成员启用、轮次和说话者路由。当前路线图将其列作 P3：不阻塞单角色卡、单预设兼容；需另建真实 UI 设计、成员/共享历史模型、调度器、分支状态与中断/重生成测试。本次不实现，也不把群聊数据猜成单角色卡。

## 验收与限制

本次分类器专项测试覆盖官方形状的 Context、Instruct、TextGen/Kobold/Novel、System Prompt、Reasoning、Chat Completion、采样-only、包装导出、嵌入式 SPreset，以及有相似字段文字的普通 prompt。可运行：

```sh
node app/tests/theater_types.test.js
```

字段嗅探用于安全拒绝已知异类，不是酒馆 JSON 完整 schema 验证。模板可能加版本或别名；遇到未识别格式宁可报告“未识别预设结构”，也不可宣称兼容。分类器不解析执行 SPreset、不转换 Context/Instruct、不验证供应商能力、不导入资源、不运行卡片脚本。本次评估是源码对照和字段样本测试，不是把全部上游预设导入活体酒馆做运行时对跑。
