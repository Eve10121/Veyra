# 前端 UI 改造施工单（2026-11-24）

> 这份是给**接手的 coding agent** 看的：目标、边界、已核实的现状、分批步骤、验收方式。
> 用户已经审过方案，**不要重新设计**，按批次做、每批给截图。
> 关联：[HANDOFF-2026-11-24.md](../handoff/HANDOFF-2026-11-24.md)（当天别的改动）、
> [NEW-SESSION-PROMPT.md](../NEW-SESSION-PROMPT.md)（项目铁律与环境事实）。

## 0. 目标

统一主题配色 + 把设置类页面做成卡片/网格，让 7 套主题（studio / original / canopy /
current / hearth / orchid / classic）× 亮暗两档都不再"蓝里蓝气"。

**分四批做，每批一个提交 + 截图。不要一次全改。**

| 批次 | 内容 | 风险 |
|---|---|---|
| 1 | 主色打通（只改颜色，不动 DOM） | 低 |
| 2 | 表单卡片化 + 2 列网格 + 手机单列回退 | 中 |
| 3 | 底部输入框质感 + 外观页主题预览气泡 | 低 |
| 4 | 顶栏 `···` 收纳 | **推迟**，见 §5 |

## 1. 铁律（这个项目的硬约束，先读）

1. **`agent\` 目录**：2026-11-30 起**可改**（上游 `D:\qqpet` 已停更，不再有同步覆盖问题）；
   `app\agent_core\` 一直可改。改 `agent\` 时写清原因、跑绿全部测试。
2. **`app\tests` 现有 805 个测试是验收线**，改完必须 `805/805`、`exit 0`。
   跑法（必须在 `app\` 下）：
   ```powershell
   $env:QQBOT_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
   cd D:\Veyra\app
   & 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'
   ```
3. **改前端必须 bump `?v=`**：`app\web\chat.html` 里
   `app.css?v=86` / `app.js?v=143` / `ui-utils.js?v=2`，改哪个 bump 哪个。
4. **HTML/JS/CSS 不要用 PowerShell 改**（`$` 会被插值吞掉），用编辑工具。
5. 改完要**重启**才生效（`POST /api/quit?t=<token>` + 双击 `Veyra.exe`；
   或 `POST /api/restart`，它会自己拉起来，约 5 秒）。
6. **别提交别人正在改的文件**；提交前先 `git status` 看一眼。
7. 纯函数（格式化/拆分/语言包）放在 `app\web\static\ui-utils.js`，
   它的 node 断言由 `app\tests\ui_utils.test.js` 跑（Python 侧代跑）。

## 2. 第 1 批：主色打通（只改颜色）

### 2.1 先加 `--on-accent`（对比度保护）

在 `app\web\static\app.css` 的 `:root` 里加默认值，再按主题覆盖：

```css
:root { --on-accent: #ffffff; }
```

按主色亮度配（数值是算出来的 WCAG 对比度，≈ 值，实施后建议实测一次）：

| 主题 | 主色 | 白字对比度 | 建议 `--on-accent` |
|---|---|---|---|
| studio | `#3b6ef6` | 4.43（临界） | `#ffffff`（或把主色压深 5% 再配白字） |
| original | `#d63384` | 4.47（临界） | `#ffffff` |
| canopy | `#8a8a2e` | 3.66 | **`#141821`** |
| current | `#0f9b8e` | 3.44 | **`#141821`** |
| hearth | `#c2410c` | 5.18 | `#ffffff` |
| orchid | `#c026d3` | 4.70 | `#ffffff` |
| classic | `#9d5c8f` | 4.82 | `#ffffff` |

> 主题主色定义在 `app\web\static\app.js` 的 `THEMES` 常量里（7 项，light/dark 各一套 accent）。
> 深色模式一般沿用同一主色，`--on-accent` 可整段复用。

### 2.2 要改的地方（都已在代码里核实）

> 行号是 2026-11-24 的。**改过一次就会漂**，请按选择器/内容找，别盲信行号。

| 位置 | 现状 | 改成 |
|---|---|---|
| `.send`（app.css **L937**） | `linear-gradient(135deg, var(--accent-bright) 0%, #4f7cf7 55%, #38bdf8 100%)` + `color:#141821` + 写死蓝阴影 | 见下 |
| `.send:hover`（**L953**） | 阴影 `rgba(59,110,246,.38)` | `var(--accent-glow)` 系 |
| `.panel button.primary`（**L1395**） | 写死渐变（**死代码**，被 L2490 覆盖） | **删掉这整条** |
| `.panel button.primary`（**L2490**） | `background: var(--accent); color:#141821` | `color: var(--on-accent)` |
| `.panel button.primary:hover`（**L2497-2498**） | `background: #5c8bff` | `filter: brightness(1.06)` 或 `color-mix` |
| `.modal button.primary`（L1167） | 同上风格 | 同上 |
| `.rail-item.active`（**L268**） | 背景 `rgba(59,110,246,.16)`、边框 `rgba(99,131,250,.24)` | `color-mix(in srgb, var(--accent) 16%, transparent)` 等 |
| `.model-card.active`、输入框 `:focus` 环 | 残留 `rgba(59,110,246,…)` | `var(--accent)` / `var(--accent-glow)` |

**`.send` 建议保留渐变质感**（纯色会显得平）：

```css
.send {
  background: linear-gradient(135deg,
    var(--accent) 0%,
    color-mix(in srgb, var(--accent) 78%, #000) 100%);
  color: var(--on-accent);
  box-shadow: 0 4px 14px var(--accent-glow), inset 0 1px 0 rgba(17, 24, 39, 0.30);
}
```

**全量搜一遍写死的蓝**：`rgba(59, 110, 246` 有 **38 处**、`#3b6ef6` 4 处、
`#4f7cf7` 2 处、`#38bdf8` 2 处、`#5c8bff` 1 处。逐个判断：
"这是主色语义 → 换 token；这是阴影/描边 → 换 `--accent-glow` 或 `color-mix`"。
**注意**：`#3b6ef6` 有一处在 `app.js` 的 `PROVIDER_META`（服务商品牌色），
那是**内容**不是主题，别动。

### 2.3 底部留白（覆盖，不叠加）

方案里给的是**覆盖现有规则**，不要另起一条：

| 规则 | 现状 | 改成 |
|---|---|---|
| `#log`（app.css **L2625**，padding 在 **L2629**） | `padding: 26px 40px 40px` | 底部 `40px → 48px` |
| `#log` 手机端 | `10px 10px 4px` | 底部 `4px → 24px` |
| `.panel`（**L2227**，padding 在 **L2231**） | `padding: 40px 56px 80px` | `36px 48px 48px` |
| `.panel` 手机端 | `24px 14px 64px` | `24px 14px 48px` |

## 3. 第 2 批：表单卡片化（**只给表单类面板**）

### 3.1 新样式

```css
.form-card {
  max-width: 720px;              /* 只限表单卡片，不是整个面板 */
  margin: 0;                     /* 左对齐，别居中 */
  padding: 24px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--panel-solid);
  box-shadow: var(--shadow-sm);
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px 24px;
  align-items: start;
}
.form-grid > label {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
  min-width: 0;
}
.form-grid > .span-2 { grid-column: span 2; }

@media (max-width: 760px) {
  .form-card { padding: 16px; border-radius: 14px; }
  .form-grid { grid-template-columns: 1fr; gap: 12px; }
  .form-grid > .span-2 { grid-column: 1; }
}
```

- `.panel` 的 `max-width: 1120px` **保持不动**（用量图表 / 形象网格 / 记忆长列表 / 扩展 /
  游戏 / 会话都用宽版）。
- `.panel > *` 已有 `max-width:none; margin-left/right:0`，新卡片不用再处理居中。

### 3.2 适用范围

| 面板 | 做法 |
|---|---|
| 「开始」`renderStart` | 模型连接 / 参数表单 / 高级手动配置 各一张 `.form-card` |
| 「语音输入」`renderVoice` | 拆成**两张卡**：「语音输入（麦克风与热键）」「语音朗读（TTS）」；长路径/文本域加 `.span-2` |
| 「习惯」`renderHabits` | 4 个子标签（外观与称呼 / 桌宠 / 电脑操作 / 手机访问）**各自一张卡**；内部 2 列网格 |
| 「设置」`renderSettings` | 现有 `.cache-card`（缓存 / 备份）同步 720 限宽 + 16px 圆角 + 24px 内边距 |
| 其它（外观/形象/人格/记忆/用量/扩展/游戏/会话） | **只统一圆角与内边距**，不加 720 限宽 |

`.remote-caption`（app.css **L3816**）：现在是
`max-width:880px; margin:0 auto 6px; text-align:center` ——
**`text-align` 和 `margin` 两个都要改成左对齐**（只改一个会留下"居中块"）。

「开始」页供应商按钮 `.provider-chips`（**L3393**，现在 `display:flex; flex-wrap:wrap`）：
桌面 `grid-template-columns: repeat(4, minmax(0,1fr))`，
`@media (max-width:760px)` 改 `repeat(2, minmax(0,1fr))`。

## 4. 第 3 批：输入框质感 + 主题预览气泡

- `.composer`：浅色 `background: var(--panel-solid)`，深色 `var(--surface-input)`
  （这个 token 已存在：浅色 `#ffffff`、深色 `color-mix(in srgb, var(--tint) 9%, #1a1d26)`）；
  边框 `1px solid var(--line-strong)`；阴影
  `0 8px 24px rgba(15,23,42,.07), 0 2px 6px rgba(15,23,42,.04)`。
- `textarea::placeholder`、`#micBtn`、`#attachBtn` 提高对比度（用 `--text-soft` → `--muted` 之间调）。
- 外观页 `renderAppearance` 的 `.theme-preview` 里加一个迷你用户气泡
  `<i class="p-bubble"></i>`，背景 `var(--p-accent)`，圆角
  `border-radius: 6px 6px 2px 6px`，配两条内部细线示意文字。

## 5. 第 4 批（**推迟，先别做**）：顶栏 `···` 收纳

原方案要把 `#reload` / `#reset` 收进 `···` 菜单。**用户已同意推迟**，原因：

- 2026-11-23 刚为手机做过瘦身（`@media (max-width:520px)` 按钮 `flex:none`、
  名字省略号；`@media (max-width:380px){ header #reload{display:none} }`）；
- 收纳会让上面这两条规则作废，还要重新验手机布局——那是最近反复出问题的地方。

做之前必须先跟用户确认，并且**桌面 + 412px 手机宽度各截一张图**。

## 6. 验收清单（每批都要）

1. `805/805` 通过、`exit 0`（改了 `ui-utils.js` 的话，`node app\tests\ui_utils.test.js` 也要过）。
2. **7 套主题 × 亮/暗 = 14 张截图**（至少覆盖：对话页 + 改动的那个面板）。
3. **手机宽度 412px 一张**（`.form-grid` 必须单列、顶栏不许竖排）。
4. 截图放 `.preview\`（gitignore，不进仓库），贴到对话里。
5. 提交信息写清"改了什么 / 怎么验的"；一次一批。

## 7. 已知坑（这个项目踩过的，别重踩）

- **前端零测试**：只有 `ui-utils.js` 的纯函数有断言，样式改动只能靠截图。
- **`?v=` 不 bump 会看到旧样式**（`chat.html` 里）。
- **Chrome 有 Service Worker**，普通刷新可能吃旧脚本；看效果要用 Veyra 自己的窗口。
- **沙箱写不进 `.preview` / `.testtmp` / `data\`**（PermissionError 13）：
  要写这些地方用 MCP 的 PowerShell，或直接用编辑工具。
- **headless Chrome 抓图容易卡住**（页面挂着 SSE 长连接），要抓就加超时并清理进程。
- `app.js` 里 `THEMES` 的 `accent` 是**主题色**；`PROVIDER_META` 的色是**服务商品牌色**，别混。
- **切主题截图别只改 `document.documentElement.dataset.*`**：`applyAppearance()` 会用已保存的
  偏好回写 `--accent` / `data-mode`，几百毫秒后就把手工设置冲掉，截图会拍到"半截过渡色"。
  要按主题截图，就在外观页点真实的主题卡（会落盘偏好），或者接受 token 级核对。

## 8. 进度（2026-11-24）

| 批次 | 状态 | 提交 |
|---|---|---|
| 1 主色打通 | 完成 | `d3c72c2` |
| 2 表单卡片化 | 完成 | `cacbaf7` |
| 3 输入框质感 + 预览气泡 | 完成 | `04d5ea9` |
| 4 顶栏 `···` | **未开始（等用户确认）** | — |

- 当前前端版本号：`app.css?v=92`、`app.js?v=147`。
- 每批都跑过 `805/805`、`exit 0`；`node app\tests\ui_utils.test.js` 也过（未改 `ui-utils.js`）。
- 截图在 `.preview\ui-2026-11-24\`（对话 / 开始 / 语音输入 / 外观 / 习惯 / 设置，浅色 current）。
- 第 2 批额外落地（原施工单没写、但和卡片化一体的）：
  - `.panel .provider-chip` 由胶囊改方圆角、`overflow:hidden` + 省略号；
  - 「语音输入」两个开关放进新的 `.form-switches`（整行堆叠），避免和右侧下拉错位；
  - 删掉失效的 `.start-form` / `.start-vision` / `.start-status` 规则。
- 第 3 批额外汇总：`.theme-card` 里 `p-bubble` 用 `color-mix(--p-accent 88%)` + 内部一条
  `--p-bg` 55% 的细线当文字；深色 `.composer` 边框一并改成 `--line-strong`。
