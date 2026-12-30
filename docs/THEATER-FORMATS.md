# Veyra 剧场：酒馆预设与角色资源格式边界

本文基于 [SillyTavern 1.19.1 · release 快照 `82b64a45`](https://github.com/SillyTavern/SillyTavern/tree/82b64a45c34facbc98ff4b9f33c067d3ccab6a17)，以及 Veyra 当前导入和请求组装代码。此评估用于设定兼容边界，不表示未列出的酒馆扩展或每个模型后端都已兼容。

## 预设：为什么要先判格式

酒馆的 UI 在 [preset-manager.js](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/preset-manager.js#L553-L578) 区分 Text Generation、Chat Completion、Context、Instruct、System Prompt 和 Reasoning 预设，切换保存路径也分别处理，见同文件 [L655-L672](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/public/scripts/preset-manager.js#L655-L672)。单看 `.json` 扩展名或温度参数无法识别格式。

| 官方内置分类/示例 | 可辨字段 | Veyra 剧场当前行为 | 导入限制 |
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

普通采样表单和既有项目设置与外部预设文件分开处理。包装格式 `{presets:{...}}` 按选中的子项判断。混合多种模板字段的文件需要先核对导出类型。

## 角色卡 / CharX / V3

### 目前已有

- PNG `chara` / `ccv3` 元数据及 JSON 卡解析；卡片未知字段尽可能保留。
- Card V3 的 `alternate_greetings`、`character_book`、`extensions` 等属于卡数据，独立于预设分类器，不得因守卫不识别而删除。

### V3 不是独立的 ZIP 角色包

V3 JSON 卡承载较多扩展数据；当内容为 data URL 或位于卡里的角色卡字段时，需要按 UTF-8/PNG 元数据导入、保留 `spec_version` 和未知字段，并按资源引用语义展示或明确报告未处理资源。上游 Card V3 解析集中于 [character-card-parser.js:L1-L55](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/character-card-parser.js#L1-L55)，角色数据导入、替代开场及世界书字段见 [characters.js:L572-L705](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/endpoints/characters.js#L572-L705)。保留字段和渲染/执行资源是不同兼容等级；卡内脚本仍须遵循 Veyra 沙盒与权限隔离。

### CharX：当前不解包

`.charx` 是 ZIP 包，不是改后缀的 PNG。酒馆实现会读取 `card.json`、解析卡内 assets 的 URI，再按资源类型取图标、表情/动作资源、背景与其他资源并写入角色资源目录：[charx.js:L10-L13](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L10-L13)、[L63-L108](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L63-L108)、[L173-L208](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L173-L208)、[L251-L285](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/charx.js#L251-L285)，并经 [characters.js:L758-L765](https://github.com/SillyTavern/SillyTavern/blob/82b64a45c34facbc98ff4b9f33c067d3ccab6a17/src/endpoints/characters.js#L758-L765) 导入。Veyra 暂不解包 CharX。请从导出端获取 PNG 或 JSON 角色卡，直接改文件后缀无效。

## 排查显示问题

- 先在楼层的「原文」里确认模型是否输出了独立正文。若原文只有思考标记和占位符，切换展示样式无法补出正文。
- 老存档只会在能识别初始化截断痕迹时补齐缺失字段。核对候选、变量路径和预览后，再决定是否使用「修复选中」。
- 仅在信任来源时开启角色卡信任。未受信任的脚本受隔离限制，可能无法访问共用资源。脚本能力见[剧场扩展](THEATER-EXTENSIONS.md)。

## 验证格式识别

在仓库根目录运行 `node app/tests/theater_types.test.js`。格式识别用于区分已知文件结构。它不会执行卡片脚本、导入外部资源或验证模型供应商的能力。
