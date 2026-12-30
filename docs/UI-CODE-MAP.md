# Veyra 前端改动定位表（外观 / 视觉）

> 更新于 2026-12-30。修改视觉细节或交互逻辑时，先在表里查归属模块，再按选择器或函数名检索。
>
> 配套：[UI-DESIGN-SPEC.md](UI-DESIGN-SPEC.md)（视觉色阶、尺寸档位、动效参数与禁止事项规范）、
> [UI-BUTTON-BUBBLE.md](UI-BUTTON-BUBBLE.md)（按钮与气泡属性对照）、
> [archive/UI-HANDOFF.md](archive/UI-HANDOFF.md)（早期拆分前交接记录，仅追溯）、
> [archive/FRONTEND-TASK.md](archive/FRONTEND-TASK.md)（已归档视觉任务单）。

---

## 1. 文件清单（原生页面和可选组件包）

| 文件 | 管什么 | 说明 |
|---|---|---|
| `app/web/static/styles/workspace.css` | 聊天宽度和侧栏顶部搜索 | `--chat-gutter` 同步消息与输入区边距，`--chat-avatar` 控制头像直径，`rail-brand` 容器按可用空间隐藏品牌文字 |
| `app/web/static/features/appearance-runtime.js` | 对话背景和图片 | 颜色、纹理由偏好保存。本机图片单独保存在 IndexedDB，运行时使用临时对象 URL，角色自选背景仍由剧场管理 |
| [tools/ui-components](../tools/ui-components/README.md) | Magic UI Dock、Magic Card 和 Radix Toolbar、Tooltip、Dialog | 改 `controls.jsx` 后重新构建。共享样式在 `interface.css` 的 `.vd-*` 规则中 |
| `app/web/static/theater/interface.js` | 接入欢迎页、离线导航和快速查找 | `mountDock` 绑定已有入口，`setActive` 同步剧场当前页。附件由 `features/composer.js` 交给原文件输入框 |
| `app/web/chat.html` | DOM 骨架 + CSS/JS 加载顺序 | **不写 `?v=`**：服务端按内容哈希自动注入，手写会被测试拒绝 |
| `app/tests/css_manifest.py` | 联网端样式的加载顺序 | 改顺序要同时改 `chat.html`，测试会盯着两边一致 |
| `app/web/static/styles/base.css` | 全局 `:root` 设计令牌、字体、圆角、基础排版 | — |
| `app/web/static/styles/chat.css` | 对话舞台、气泡形态、Markdown、流式进度、气泡记忆提示 `.mem-strip`、行内编辑 | — |
| `app/web/static/styles/panels-core.css` | 面板容器、通用按钮、表单开关、布局网格 | — |
| `app/web/static/styles/themes.css` | 七套基础配色、亮暗令牌、`#log` 背景与纹理契约 | 后加载覆写令牌 |
| `app/web/static/styles/panels-views.css` | 各面板专属卡片（设置缓存、记忆折叠 `.mm-fold`、开始按钮 `.start-submit`） | — |
| `app/web/static/styles/chat-overlays.css` | 弹窗、头像裁剪/大图查看器、模式菜单、快捷键浮条 | — |
| `app/web/static/styles/voice-call.css` | 伙伴通话、字幕与频谱 | — |
| `app/web/static/styles/polish-and-motion.css` | 视觉精修覆写、打盹 `body.is-idle`、夜间 `body.is-night`、手机抽屉、侧栏拖宽、附件面板 | 后加载视觉覆写 |
| `app/web/static/styles/bond.css` | 羁绊悬浮球 `#bondBall`、浮窗 `.bond-pop` 与详情卡 | — |
| `app/web/static/styles/models-and-combo.css` | 形象页、模型预设与组合控件样式 | — |
| `app/web/static/theater/theater.css` 和 `theater-ui.js` | 剧场、角色卡、世界书、剧场设置 | 与手机离线版共用 |
| `app/web/static/theater/interface.css`、`interface.js` | 快速查找、剧场控件和离线外观 | 构建 APK 时复制到 `mobile/www/theater/`，离线入口单独维护 |
| `app/web/static/styles/workspace.css` | 伙伴页面、用量趋势、手机联网导航 | 排在共用样式后 |
| `app/web/static/app.js` | 对话主流程、SSE 事件循环、`applyAppearance()`、面板装配 | 约 2 935 行 |
| `app/web/static/panels/*.js` | 12 个独立设置/功能面板 | `start / models / habits / voice / usage / games / extensions / appearance / settings / persona / memory / sessions` |
| `app/web/static/features/*.js` | 独立交互子模块 | `avatar-crop.js`、`bond-drawer.js`、`image-viewer.js` |
| `app/web/static/ui-utils.js` | 纯函数（颜色/渐变、Markdown 渲染、节流辅助、闲置/夜间判断） | `app/tests/ui_utils.test.js` 在 Node 中直接测试 |

---

## 2. 🔒 先看红线段：这些不是样式参数，是接口

| 位置 | 必须保持 | 换掉会怎样 |
|---|---|---|
| `.row.user .bubble` | `background: var(--user)`、`color: var(--on-user, var(--on-accent))` | 外观页的单色 / 渐变 / 角度全部失效 |
| `.pv-row.user .pv-bubble` | 同上 | 预览卡和真实气泡不一致 |
| `.send` | `background: var(--user)`、`color: var(--on-user, var(--on-accent))` | 发送键与气泡脱钩、淡色气泡时字看不见 |
| `#log` | `background-color` + `background-image`（长写）+ `background-attachment: local` | 写 `background:` 简写 = 纹理消失；丢 `local` = 滚到下面就看不见 |
| `:root[data-theme="…"]` | 七个 id 不能改名（`studio original canopy current hearth orchid classic`） | 用户 `data/config/ui.json` 已保存的主题失效 |
| JS 内联写入的变量 | `--accent --on-accent --user --on-user --chat-bg --tex-alpha` | 外观页设置不生效（内联优先级最高） |
| `body.is-idle` / `body.is-night` | 打盹只改呼吸时长与头像滤镜；夜间只用透明全屏覆盖层且不加祖先 `filter` | 主题失效或破坏 `position: fixed` 弹窗定位 |

> 这 8 条契约由 `app/tests/test_css_contracts.py` 守着 —— 改坏会直接失败。
> 更细的按钮/气泡对照见 [UI-BUTTON-BUBBLE.md](UI-BUTTON-BUBBLE.md)。

---

## 3. 令牌、主题与常见部件分布

### 3.1 全局令牌与主题

- 基础色板、边框三档 `--line*`、阴影 `--shadow*`、圆角 `--r-*`、字体 `--font-*`、动效 `--duration-*` / `--ease-*`：`styles/base.css`（`:root`）。
- 七套主题定义 `:root[data-theme="..."]`、亮色 `:root[data-mode="light"]`、暗色 `:root[data-mode="dark"]` 由 `styles/themes.css` 管理。聊天背景与预览共用 `styles/workspace.css` 的图层。
- 主题 id 保存在 `data/config/ui.json`，不要改名。

### 3.2 按部件查模块

| 部件 | 主要选择器 | 所在样式文件 | 对应 JS 模块 |
|---|---|---|---|
| 气泡与 Markdown 正文 | `.bubble`、`.row.bot .bubble`、`.row.user .bubble`、`.bubble.is-md` | `styles/chat.css`、`styles/polish-and-motion.css`、`styles/themes.css` | `app.js`（`addRowOne`）、`ui-utils.js`（`renderMarkdown`） |
| 记忆召回与写入提示 | `.mem-strip`、`.mem-badge`、`.mem-undo` | `styles/chat.css` | `app.js`（`buildRecallStrip`、`appendMemorySavedBadge`） |
| 工具进度折叠与操作条 | `.live-progress`、`.turn-actions`、`.inline-edit` | `styles/chat.css` | `app.js`（`syncTurnStepsBlock`、`refreshTurnActions`） |
| 复制与保存反馈 | `.turn-copy`、`.md-copy`、`[data-feedback="save"]` | `styles/polish-and-motion.css` | `features/action-feedback.js`（`copy` / `saved`），`features/msg-actions.js` |
| 后台任务条、游戏进度与排序 | `#bgTaskBar`、`.game-progress-bar`、`.game-drag-handle` | `styles/chat.css`、`styles/panels-views.css`、`styles/workspace.css` | `features/message-render.js`、`panels/games.js` |
| 面板与按钮 | `.panel`、`.panel button`、`.panel button.primary`、`.panel .start-submit` | `styles/panels-core.css`、`styles/panels-views.css`、`styles/themes.css` | `panels/*.js` |
| 记忆面板折叠与预览 | `.mm-fold`、`.mm-fold-body`、`.mm-prev-out` | `styles/panels-views.css` | `panels/memory.js` |
| 渐变编辑器 / 纹理 / 预览 | `.grad-editor`、`.tex-swatch`、`.pv-window` | `styles/panels-core.css`、`styles/themes.css` | `panels/appearance.js` |
| 手机抽屉 / 侧栏拖宽 / 附件 | `.shell.rail-open`、`.rail-resizer`、`.attach-sheet` | `styles/polish-and-motion.css` | `app.js`（`initMobileRailDrawer`、`initRailResize`） |
| 打盹与夜间色温 | `body.is-idle`、`body.is-night::after` | `styles/polish-and-motion.css` | `app.js`（`IDLE_AFTER_MS`、`syncNight`）、`ui-utils.js` |
| 羁绊悬浮球与浮窗 | `#bondBall`、`.bond-pop`、`.bond-detail` | `styles/bond.css` | `features/bond-drawer.js`、`ui-utils.js`（`groupBondItems`） |

---

## 4. 运行时会被 JS 覆盖的状态

| 文件 | 函数 / 常量 | 它写什么 |
|---|---|---|
| `app.js` | `applyAppearance()` | 内联写 `--accent`、`--accent-bright`、`--accent-2`、`--accent-glow`、`--on-accent`、`--user`、`--on-user`、`--chat-bg`、`--tex-alpha` 及 `data-theme` / `data-mode` / `data-texture` |
| `panels/appearance.js` | 主题卡和独立对话背景编辑器 | 外观面板 HTML、七套预设卡片、渐变与纹理控件事件 |
| `ui-utils.js` | `bubblePaint` / `bgPaint` / `readableInk` / `gradientCss` | 运行时计算渐变背景、聊天底图与可读文字色 |
| `features/bond-drawer.js` | `placeBall` / 浮窗刷新逻辑 | 悬浮球贴底位置计算、按 `avatarKey` 拉取并分组渲染四槽长期档案 |
| `services/doc_turn.py` | `display_for()` | 历史记录里把附件正文折叠为简要文档标签 |

> ⚠ 设了「自定义主色」时，`--accent` / `--on-accent` 是**内联值**，优先级高于 CSS。
> 改 CSS 前先到外观页切回任一主题卡或清空自定义色号。

---

## 5. 改完必做

```powershell
# 1) 跑统一检查（含 Python AST、全部 JS 语法检查、C# 编译、全量测试与 DOM/CSS 契约）
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\tools\check.py'

# 2) 确认 tests 通过（现行验收数字仅维护在 docs\NEW-SESSION-PROMPT.md 铁律 2）

# 3) 前端资源不用手动改版本号：服务端按内容哈希注入 ?v=，刷新页面即可

# 4) 改了 .py 需要重启服务；纯前端改完刷新页面即可
```

静态文件按内容哈希注入 `?v=`：匹配当前哈希时给 `immutable` 长缓存，否则 `no-store`；改完刷新即可，**不要手写 `?v=`**。

---

## 6. 常见坑

- **多样式层覆盖**：同一选择器可能在 `chat.css` / `panels-core.css` / `polish-and-motion.css` / `themes.css` 里都有定义，按 `chat.html` 引入顺序**最后加载的那条生效**。改之前先全局搜选择器确认最终覆盖点。
- `#log` 是 `<main id="log">` 滚动容器：背景写在 `#log` 上并保持 `background-attachment: local`，不要写 `background:` 简写。
- 别用 PowerShell 重定向改 HTML/JS/CSS（`$` 插值与编码容易出错），使用编辑器工具直接修改 UTF-8 文件；`.ps1` 保持纯 ASCII 或 UTF-8 BOM。
- 面板是 flex 列，卡片类元素保持 `flex: none`，避免高度被压缩。
