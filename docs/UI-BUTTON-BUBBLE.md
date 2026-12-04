# 只改「按钮」和「聊天气泡」：属性 → 代码 对照表

> 更新时间：2026-12-02。只想调整**面板主按钮**（例如「保存并开始」）或**对话气泡**样式时看这份对照表。
>
> ⚠ 原 `app.css` 已拆分为 `app/web/static/styles/*.css`（按 `app/web/chat.html` 中的 `<link>` 顺序加载）。同一个选择器若跨多层存在，**后加载文件里的定义生效**——改之前请搜全目录选择器的最后生效处，不要依赖固定行号。

---

## 0. 🔒 这些行不能换（改了就坏，已有测试守着）

下面这几处**不是普通样式参数**，是别的代码正在读写的接口。改形状、阴影、圆角都行，**这一行本身不能替换成别的写法**：

| 位置 | 必须保持 | 换掉会怎样 |
|---|---|---|
| `.row.user .bubble` | `background: var(--user)`<br>`color: var(--on-user, var(--on-accent))` | 外观页「跟主题 / 单色 / 渐变 / 角度」全部失效 |
| `.pv-row.user .pv-bubble` | 同上 | 外观页预览卡与真实气泡不一致 |
| `.send` | `background: var(--user)`<br>`color: var(--on-user, var(--on-accent))` | 发送键和气泡配色脱钩；浅底时文字看不清 |
| `#log` | `background-color` + `background-image` + `background-attachment: local` | 写 `background:` 简写会清空纹理；丢掉 `local` 滚动后纹理不跟随 |
| `:root[data-theme="…"]` | 七个 id：`studio original canopy current hearth orchid classic` | 改名会让 `data/config/ui.json` 里的已有选择失效 |
| JS 内联变量 | `--accent` `--accent-fill` `--on-accent` `--user` `--on-user` `--chat-bg` `--tex-alpha` | 外观面板设置失效 |

> 守着它们的测试是 `app/tests/test_css_contracts.py`（8 条），跑全量测试或 `tools/check.py` 时会自动检查。

### 改完自检

1. 外观页把气泡切「跟主题 → 单色 → 渐变」，三种都要真变，拖动角度实时跟随
2. 给聊天区选纹理并调透明度，滚到底部依然可见
3. 发送键保持实心填充态
4. 运行 `& 'D:\Veyra\.python\python.exe' 'D:\Veyra\tools\check.py'` 全绿通过

---

## 1. 面板主按钮（以「保存并开始」为例）

**DOM**：在 `app/web/static/panels/start.js` 里构造（搜 `start-submit` 或 `#stSave`）：

```html
<button type="button" class="primary start-submit" id="stSave">保存并开始</button>
```

### 1.1 样式落点（按 `styles/*.css` 搜选择器）

| 想改 | 选择器 | 所在文件（后加载优先） | 说明 |
|---|---|---|---|
| **主色填充与文字色** | `.panel button.primary` | `styles/panels-core.css`、`styles/themes.css`、`styles/polish-and-motion.css` | 使用 `var(--accent-fill)` 与 `var(--on-accent)` |
| 悬停 / 按下 / 禁用态 | `.panel button.primary:hover`、`.panel button:active`、`.panel button:disabled` | `styles/panels-core.css`、`styles/polish-and-motion.css` | 包含微位移与禁用透明度 |
| **圆角、字号与通用内边距** | `.panel button` | `styles/panels-core.css`、`styles/polish-and-motion.css` | 想一次调整全站面板按钮从这里改 |
| **开始页提交按钮专属尺寸** | `.panel .start-submit` | `styles/panels-views.css` | 覆盖高度与左右内边距 |
| 键盘焦点环 | `.panel button:focus-visible` | `styles/polish-and-motion.css` | 可访问性焦点边框与光晕 |

---

## 2. 聊天气泡

**DOM**：由 `app/web/static/app.js` 里的 `addRow()` / `addRowOne()` 生成：`.row.user` / `.row.bot` 内的 `.box` 挂载 `.bubble`（按需要附带 `.live-progress`、`.shot`、`.attach-strip`、`.mem-strip` 记忆提示和 `.turn-actions`）。

### 2.1 形状与内容排版（`styles/chat.css`、`styles/polish-and-motion.css`）

| 部位 | 选择器 | 作用 |
|---|---|---|
| 基础气泡 | `.bubble` | 内边距、圆角、行高、长句换行 |
| Markdown 富文本气泡 | `.bubble.is-md`、`.md-pre`、`.md-code`、`.md-table` | 代码块、复制按钮、表格、列表与加粗 |
| 她的气泡 | `.row.bot .bubble` | 卡片底 `var(--card-bg)`、边框、左下角形态与暗色阴影覆写 |
| 你的气泡 | `.row.user .bubble` | `background: var(--user)`、`color: var(--on-user, var(--on-accent))`、右下角形态 |
| 气泡下方记忆提示 | `.mem-strip`、`.mem-badge`、`.mem-undo` | 显示「想起旧事」「已记住」胶囊与一键撤銷 |

**颜色计算链**：

| 层 | 位置 | 说明 |
|---|---|---|
| 默认渐变 `--user` | `styles/base.css`、`styles/themes.css` | 随 `:root[data-theme]` 与 `:root[data-mode]` 变化 |
| 用户自定义颜色 / 渐变 | `app.js` 里的 `applyAppearance()` | 运行时内联写 `--user` / `--on-user`，优先级最高 |
| 渐变与对比度文字 | `app/web/static/ui-utils.js` | `bubblePaint()`、`gradientCss()`、`readableInk()` |

---

## 3. 相关设计令牌（`styles/base.css` 与 `styles/themes.css`）

| 令牌 | 管什么 |
|---|---|
| `--accent` / `--accent-fill` | 主色（文字、边框、焦点）与实心块填充 |
| `--on-accent` / `--on-user` | 按钮与用户气泡上的可读文字色 |
| `--card-bg` / `--text` | 她的气泡底色与正文文字色 |
| `--line` / `--line-subtle` / `--line-strong` | 三档边框与分隔线 |
| `--user` / `--chat-bg` / `--tex-image` | 用户气泡填充、聊天区背景、纹理叠加 |
| `--r-sm` / `--r-md` | 圆角档位 |

---

## 4. 改完必做

```powershell
# 1) 跑统一检查（含 JS 语法、CSS 契约、面板 DOM 与全量 Python 测试）
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\tools\check.py'

# 2) 不用改 ?v=：服务端按内容哈希自动注入，刷新页面即可
```

纯样式与 JS 改动**不用重启后端**，刷新页面即可看到新效果（版本戳自动更新）。

---

## 5. 三个必看的坑

1. **自定义主色时内联优先**：外观页手动设过主色后，`<html>` 上带内联 `--accent` / `--on-accent` / `--user`，会盖掉 CSS；调 CSS 前先点一次预设主题卡恢复主题态。
2. **注意样式表加载顺序**：`styles/polish-and-motion.css` 与 `styles/themes.css` 加载在 `chat.css` 与 `panels-core.css` 之后，改同选择器时以最后加载的规则为准。
3. **不要用 PowerShell 改前端源码**：用直接编辑 UTF-8 的工具修改 HTML/CSS/JS，避免 `$` 插值或编码问题。
