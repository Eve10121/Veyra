# Veyra 剧场扩展兼容性扩展方案

> 状态：方案文档，先归档再实施  
> 编写日期：2026-12-25  
> 关联文档：`docs/THEATER-EXTENSIONS.md`、`docs/THEATER-COMPATIBILITY.md`、`docs/THEATER-ST-UPGRADE-PLAN.md`  
> 目标：在不扩展到群聊、不导入酒馆主题、不破坏现有安全边界的前提下，让 Veyra 能逐步兼容更多 SillyTavern 第三方扩展

---

## 0. 目标与边界

### 0.1 目标

把当前以「酒馆助手（JS-Slash-Runner）+ 柏宝书（ST-BaiBai-Book）」为主的定向兼容，升级为：

1. 有明确的**酒馆扩展兼容契约**；
2. 有可复用的**上下文 / 事件 / 设置 / 消息 / 生成 / STscript 兼容层**；
3. 有扩展加载后的**兼容性诊断和兼容矩阵**；
4. 对依赖酒馆内部 DOM 或私有模块的重型扩展提供**按扩展 ID 的适配器机制**；
5. PC 在线、Android 离线共用同一套扩展兼容逻辑。

### 0.2 明确不做

- 不做群聊（Group Chat）。
- 不导入酒馆主题、整体 UI、布局和 `custom_css`；此前已确认舍弃主题/UI 适配。
- 不承诺直接兼容所有酒馆扩展；以「通用层 + 少数适配器 + 实测矩阵」推进。
- 不向角色卡模板/EJS 扩大主页面执行权限；不把任意远程脚本引入主页面。
- 不改伙伴模式，不把剧场扩展接入伙伴记忆或现实工具。

### 0.3 当前基线与已验证范围

已有能力：

- 通用扩展加载器：`app/web/static/theater/theater-extensions.js`
  - PC 从 `/api/theater/extensions` 获取安装列表并动态 import；
  - 手机离线使用 IndexedDB 中的扩展包和 blob URL；
  - 支持 CSS 注入、扩展设置持久化、安全模式、加载错误记录。
- 酒馆兼容层：`app/web/static/theater/st-compat-shim.js`
  - 提供 `window.SillyTavern.getContext()`、事件总线、`extensionSettings`、`setExtensionPrompt`、`generateQuietPrompt`、`substituteParams` 等部分接口。
- 脚本和模板兼容：
  - 酒馆助手（JS-Slash-Runner）脚本运行器与 `TavernHelper` API 子集；
  - 酒馆助手脚本按钮、变量、MVU、SPreset 工具声明、部分 STscript 命令；
  - 沙盒内 EJS 模板子集；ST-Prompt-Template 1.17.9 有对照基线，但不等同于完整扩展兼容。
- 已验证的扩展样本：
  - `JS-Slash-Runner 4.13.0`
  - `ST-BaiBai-Book 1.3.7`
  - `ST-Prompt-Template 1.17.9`（模板/脚本能力对照）

当前限制：

- 扩展通用加载器存在，但兼容层只实现酒馆前端的一小部分；
- 事件、`getContext()` 字段、消息 API、生成 API、STscript 命令、DOM 挂载点均不完整；
- 扩展设置 UI 缺少标准酒馆挂载容器；
- 依赖酒馆完整 DOM、内部模块 import、前端 Prompt Manager 结构的扩展需要逐个适配。

---

## 1. 兼容性分级

后续每个扩展都按以下等级记录，避免把「能加载」说成「兼容」：

| 等级 | 定义 | 验收标准 |
|---|---|---|
| L0 未验证 | 未安装或未运行 | 无 |
| L1 可加载 | 扩展脚本不抛异常、能出现在扩展列表 | 控制台无致命错误，设置可保存 |
| L2 核心可用 | 按钮/设置/事件/提示词注入至少一项按预期工作 | 固定卡和固定会话中可复现 |
| L3 功能对齐 | 主要交互在 PC 与手机离线行为一致 | 对比样本与自动回归通过 |
| L4 完整兼容 | 包含扩展 UI、设置迁移、边界场景 | 作为目标扩展进入兼容矩阵和真机验证 |
| 单独适配 | 依赖酒馆内部实现，通用层无法覆盖 | 有独立适配器、明确支持版本和限制 |

---

## 2. 总体架构

### 2.1 通用兼容层

保持现有文件职责，避免把逻辑堆进 `theater-ui.js`：

- `app/web/static/theater/st-compat-shim.js`
  - 补齐 `SillyTavern.getContext()`、事件桥、设置读写、消息/生成/世界书/提示词等宿主 API。
- `app/web/static/theater/theater-extensions.js`
  - 扩展发现、加载、启用/禁用、安全模式、CSS/设置面板挂载、错误隔离。
- `app/web/static/theater/stscript-engine.js`
  - 扩展常用 STscript 命令和管道。
- `app/web/static/theater/prompt-pipeline.js`
  - 生成前/生成后事件和扩展提示词、世界书、工具声明接入点。
- `app/web/static/theater/theater-ui.js`
  - 扩展设置区域、挂载容器、诊断面板和用户可见状态。

新增建议模块：

- `app/web/static/theater/extension-diagnostics.js`（纯 JS，可 PC/Android 共用）
  - 记录扩展使用的宿主 API/事件/命令/DOM selector；
  - 汇总缺失项，生成兼容性报告。
- `app/web/static/theater/extension-adapters.js`
  - 按扩展 ID 的适配器注册表；
  - 适配器可做设置映射、生命周期钩子、渲染兼容和降级逻辑。

### 2.2 加载与隔离原则

- 已安装的第三方扩展继续按现有扩展加载方式执行，但需要：
  - 加载失败只影响该扩展，不阻断剧场；
  - 每个扩展单独记录加载错误、缺失 API 和事件异常；
  - 安全模式下不加载、不挂事件、不注入设置面板。
- 卡片内嵌 EJS / 模板仍走沙盒，不因为扩展兼容而放宽权限。
- 兼容层默认不向扩展暴露伙伴记忆、本地文件系统、原生桥或 API Key。
- 涉及网络请求的扩展继续通过现有宿主 API/代理桥接，不直接放行任意跨域访问。

---

## 3. 分阶段实施

### 阶段 0：兼容诊断与矩阵（先做）

目的：先知道目标扩展到底缺什么，再补接口，避免盲猜。

交付：

1. 扩展诊断记录器：
   - 记录 `getContext()` 被访问的字段；
   - 记录扩展注册/触发的事件名；
   - 记录调用的 STscript 命令和 `TavernHelper` API；
   - 记录失败的 DOM selector / 设置面板挂载；
   - 收集异常、警告和加载失败信息。
2. 兼容矩阵文档（建议 `docs/THEATER-EXTENSION-MATRIX.md`）：
   - 扩展 id / 名称 / 版本 / L 等级；
   - 用到的 API、事件、命令、DOM；
   - PC / 手机离线状态；
   - 已知限制和回归用例。
3. 选择首批 3～5 个真实目标扩展（优先用户实际使用的扩展）。

验收：

- 在不修改扩展源码的情况下，能输出一份可读的「缺失 API/事件/命令」诊断；
- `JS-Slash-Runner` 和 `ST-BaiBai-Book` 的现有行为不回归；
- 测试中不依赖真实网络，使用固定夹具或本地 mock。

### 阶段 1：补齐上下文与事件契约

交付：

- 补全 `SillyTavern.getContext()` 的常用字段与稳定 getter：
  - 会话、角色、Persona、群组字段占位（不做群聊功能，但不优先生成未知结构）；
  - `chat`、`chatMetadata`、`characters`、`characterId`、`name1`、`name2`；
  - `eventSource`、`eventTypes` / `event_types`；
  - `extensionSettings`、`saveSettingsDebounced`、`getRequestHeaders`；
  - 常用 `promptManager` / `presetManager` 只读或代理接口（按扩展需求增量补）。
- 事件生命周期：
  - 消息发送、接收、编辑、滑动、删除；
  - 生成开始/结束/中止；
  - 会话切换、设置加载完成、角色选择、世界书更新、提示词管理更新；
  - 异步事件需要等待回执的场景沿用现有 `broadcastToIframesAndWait` 机制。
- 扩展设置持久化：
  - `extension_settings[extId]` 与 `extensionSettings` 的读写一致；
  - PC 与离线 IndexedDB 同步保留设置；
  - 保存失败时扩展侧能看到错误，而不是静默丢设置。

验收：

- 常用事件 payload 与酒馆语义对照；
- 至少两个目标扩展能在 Veyra 中触发关键事件；
- `theater_bridge.test.js` 增加事件与设置回归用例。

### 阶段 2：消息、生成、世界书与提示词 API

交付：

- 会话消息 API：
  - `getChatMessages`、`setChatMessages`、`createChatMessages`、`deleteChatMessages`、`rotateChatMessages`、`refreshOneMessage`；
  - `mes` / `rolev` / `is_user` / `is_system` / `swipes` / `swipe_id` / `extra` 字段一致；
  - 隐藏消息、系统消息、当前候选不串。
- 生成 API：
  - `generate`、`generateQuietPrompt`、`generateRaw`；
  - 停止生成、请求中止和超时；
  - 生成前拦截器与扩展提示词注入。
- 世界书 / 角色 / 预设 / 正则 API：
  - 按扩展需要补齐常用读取和更新接口；
  - 世界书写回需区分能力状态，失败不能伪报成功。
- 扩展提示词：
  - `setExtensionPrompt` 等接口继续接入 `prompt-pipeline.js` 的请求组装；
  - 保留排序、深度、位置和生成类型过滤。

验收：

- 扩展注入的提示词能在请求预览和真实请求中看到；
- dry-run 不污染消息、世界书计时器或扩展设置；
- PC/离线管线结果一致；
- 现有 `theater_core.test.js`、`theater_s2_ejs.test.js`、`theater_s3_s4.test.js` 不回归。

### 阶段 3：扩展设置 UI 与最小 DOM 兼容

说明：这是扩展自己的设置面板，不是导入酒馆整体 UI/主题。

交付：

- 在剧场设置页提供标准挂载区：
  - `#extensions_settings`、`#extensions_settings2`、扩展菜单/按钮挂载点；
  - 扩展面板可折叠，异常只影响单个面板。
- 最小 DOM/jQuery 兼容：
  - 扩展常用的选择器、`append`、`on`、`off`、`val`、`text`、`html`、`show/hide`、`find`、`closest` 等；
  - 不把酒馆页面的完整 DOM 结构伪装出来，只实现明确需要的子集；
  - 缺失 selector 写入诊断，便于补接口。
- 扩展设置读取/保存：
  - 设置加载完成后再挂载扩展面板；
  - 设置迁移或版本变化时不丢未知字段；
  - 手机窄屏布局不横向溢出。

验收：

- 至少一个带设置面板的目标扩展能在 Veyra 设置页完成打开、修改、保存、重载；
- 卸载/禁用扩展时移除面板和事件监听；
- 安全模式下不挂载任何扩展面板。

### 阶段 4：STscript 与模板覆盖

交付：

- 按扩展需求扩充 `stscript-engine.js` 白名单：
  - 优先 `/buttons`、`/input`、`/gen`、`/sys`、`/injectprompt`、`/uninjectprompt`、`/listvar`、`/trigger` 等；
  - 管道、变量、条件继续遵守步数和深度上限；
  - 未支持命令输出明确诊断，不静默失败。
- 模板：
  - 继续使用沙盒内 EJS/宏子集；
  - 不把模板代码搬入主页面；
  - 对不能支持的 EJS/Handlebars 语法保留原文并提示。

验收：

- `theater_stscript.test.js` 覆盖新增命令；
- 目标扩展不需要主页面执行任意代码；
- 手机离线与 PC 行为一致。

### 阶段 5：按扩展适配器与逐项验收

交付：

- `extension-adapters.js` 注册机制：
  - 按扩展 id 提供 `setup`、`migrateSettings`、`ui`、`degrade` 等钩子；
  - 适配器不修改通用层语义；
  - 兼容层失败时回退到禁用/错误提示。
- 对每个目标扩展：
  1. 安装固定版本；
  2. 跑诊断；
  3. 记录 L1～L4；
  4. 补通用层缺口或写适配器；
  5. 加回归测试/固定样本；
  6. 更新兼容矩阵。

验收：

- 兼容矩阵列出每个扩展的验证边界；
- 重型扩展有单独适配器，明确不支持的功能和提示；
- `tools/check.py` 全绿；
- Android APK 构建通过，必要时真机验证。

---

## 4. 测试策略

### 4.1 单元/合成测试

- `st-compat-shim.js`：
  - 字段存在性、事件 payload、设置读写、消息 API、异步回执。
- `theater-extensions.js`：
  - 加载顺序、启用/禁用、安全模式、错误隔离、设置面板挂载与清理。
- `stscript-engine.js`：
  - 新命令、管道、上限、错误诊断。
- `extension-adapters.js`：
  - 每个适配器的设置映射和降级路径。

### 4.2 端到端固定样本

- 用固定角色卡、固定会话、固定扩展版本和固定设置；
- 对比 PC 在线、PC 离线页面、Android 离线页面；
- 对扩展行为做请求/消息级断言，不只看「没有报错」；
- 需要第三方扩展源码时只在本机安装测试，不把第三方代码提交进仓库。

### 4.3 回归门禁

每阶段完成后运行：

```powershell
node app\tests\theater_*.test.js
.\.python\python.exe tools\check.py
```

涉及 Android 扩展加载/资源时再运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\mobile\build-apk.ps1
```

---

## 5. 安全与存储约束

1. 扩展脚本仍按可信安装扩展管理；卡片脚本/EJS 继续走沙盒。
2. 不新增向扩展暴露 API Key、伙伴记忆、本地文件、原生桥的能力。
3. 扩展设置与扩展包走现有存储：
   - PC：`data/theater/extensions`、`extension_settings`；
   - 离线：IndexedDB + 同步；
   - 新字段需兼容旧存档。
4. 扩展面板的 HTML/DOM 操作优先使用安全文本接口；需要 html 的地方必须限制来源并保留诊断。
5. 安全模式必须继续能一键禁用所有第三方扩展及其面板/事件/拦截器。

---

## 6. 进度记录约定

为避免上下文压缩后丢失执行记忆，每完成一项必须同时更新：

- 本文件对应阶段的复选框/完成记录；
- 涉及文件与验证结果；
- 兼容矩阵中目标扩展的 L1～L4 状态；
- 未验证项单独标明，不用「应该可用」代替实测。

### 当前阶段

- [ ] 阶段 0：扩展诊断与兼容矩阵
- [ ] 阶段 1：上下文与事件契约
- [ ] 阶段 2：消息/生成/世界书/提示词 API
- [ ] 阶段 3：扩展设置 UI 与最小 DOM 兼容
- [ ] 阶段 4：STscript 与模板覆盖
- [ ] 阶段 5：逐扩展适配器与验收

### 待确认

1. 首批要兼容的 3～5 个扩展名单及版本。
2. 是否优先支持带设置面板的界面型扩展，还是优先支持只依赖上下文/生成 API 的扩展。
3. 对无法完全兼容的扩展，是接受「部分可用 + 明确提示」，还是只纳入完全适配清单。
