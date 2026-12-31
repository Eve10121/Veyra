# 前端代码定位

路径以 `app/web/static/` 为基准。设计令牌、布局和交互要求见[界面设计规范](UI-DESIGN-SPEC.md)。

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
| `app/web/static/styles/models-and-combo.css` | 形象页、模型预设与组合控件样式 | — |
| `app/web/static/theater/theater.css` 和 `theater-ui.js` | 剧场、角色卡、世界书、剧场设置 | 与手机离线版共用 |
| `app/web/static/theater/interface.css`、`interface.js` | 快速查找、剧场控件和离线外观 | 构建 APK 时复制到 `mobile/www/theater/`，离线入口单独维护 |
| `app/web/static/theater/offline-theme.css` | 连接页与离线剧场共用的七套配色、明暗变量 | 色相与 `styles/themes.css` 对齐。两页在 head 同步调用 `installLocalTheme()`，`theater-ui.js` 仅在离线设置页挂载选择器 |
| `app/web/static/app.js` | 入口与模块装配、面板切换、前后台切换 | SSE 在 `features/sse-client.js`，外观在 `features/appearance-runtime.js` |
| `app/web/static/panels/*.js` | 业务面板和委托卡 | `tasks.js` 管理任务列表，`plan-cards.js` 复用聊天与任务中心的卡片 |
| `app/web/static/features/*.js` | 独立交互子模块 | `avatar-crop.js`、`image-viewer.js` 等 |
| `app/web/static/ui-utils.js` | 纯函数（颜色/渐变、Markdown 渲染、节流辅助、闲置/夜间判断） | `app/tests/ui_utils.test.js` 在 Node 中直接测试 |

---

## 2. 主题与样式接口

| 位置 | 必须保持 | 换掉会怎样 |
|---|---|---|
| `.row.user .bubble` | `background: var(--user)`、`color: var(--on-user, var(--on-accent))` | 外观页的单色 / 渐变 / 角度全部失效 |
| `.pv-row.user .pv-bubble` | 同上 | 预览卡和真实气泡不一致 |
| `.send` | `background: var(--user)`、`color: var(--on-user, var(--on-accent))` | 发送键与气泡脱钩、淡色气泡时字看不见 |
| `#log` | `background-color` + `background-image`（长写）+ `background-attachment: local` | 写 `background:` 简写 = 纹理消失；丢 `local` = 滚到下面就看不见 |
| `:root[data-theme="…"]` | 七个 id 不能改名（`studio original canopy current hearth orchid classic`） | 用户 `data/config/ui.json` 已保存的主题失效 |
| JS 内联写入的变量 | `--accent --on-accent --user --on-user --chat-bg --tex-alpha` | 外观页设置不生效（内联优先级最高） |
| `body.is-idle` / `body.is-night` | 打盹只改呼吸时长与头像滤镜；夜间只用透明全屏覆盖层且不加祖先 `filter` | 主题失效或破坏 `position: fixed` 弹窗定位 |

自动检查见 `app/tests/test_css_contracts.py`。

### 按钮与气泡

| 调整内容 | 选择器或函数 | 代码位置 |
|---|---|---|
| 面板按钮的圆角、字号、内边距和禁用态 | `.panel button`、`:disabled`、`:focus-visible` | `styles/panels-core.css`、`styles/polish-and-motion.css` |
| 主按钮的底色、轮廓和文字 | `.panel button.primary`、`--btn-primary-bg`、`--btn-primary-border`、`--btn-primary-fg` | `styles/panels-core.css`、`styles/themes.css` |
| 开始页主按钮尺寸 | `#stSave`、`.panel .start-submit` | `panels/start.js`、`styles/panels-views.css` |
| 消息间距、头像和操作栏对齐 | `.row.user`、`.row.bot`、`.box`、`.turn-actions`、`--chat-avatar` | `styles/chat.css`、`styles/workspace.css` |
| 富文本正文和代码块 | `.bubble.is-md`、`.md-pre`、`.md-code`、`.md-table` | `styles/chat.css`、`ui-utils.js` |

验证时分别切换跟随主题、单色和渐变，核对预览、真实气泡和发送键。改变角度与纹理透明度后滚到聊天底部，检查背景、对比度和操作栏位置。

## 3. 令牌、主题与常见部件分布

### 3.1 全局令牌与主题

- 基础色板、边框三档 `--line*`、阴影 `--shadow*`、圆角 `--r-*`、字体 `--font-*`、动效 `--duration-*` / `--ease-*`：`styles/base.css`（`:root`）。
- 七套主题定义 `:root[data-theme="..."]`、亮色 `:root[data-mode="light"]`、暗色 `:root[data-mode="dark"]` 由 `styles/themes.css` 管理。聊天背景与预览共用 `styles/workspace.css` 的图层。
- 主题 id 保存在 `data/config/ui.json`，不要改名。

### 3.2 按部件查模块

| 部件 | 主要选择器 | 所在样式文件 | 对应 JS 模块 |
|---|---|---|---|
| 气泡与 Markdown 正文 | `.bubble`、`.row.bot .bubble`、`.row.user .bubble`、`.bubble.is-md` | `styles/chat.css`、`styles/polish-and-motion.css`、`styles/themes.css` | `features/message-render.js`（`addRowOne`）、`ui-utils.js`（`renderMarkdown`） |
| 记忆召回与写入提示 | `.mem-strip`、`.mem-badge`、`.mem-undo` | `styles/chat.css` | `features/message-render.js`（`buildRecallStrip`、`appendMemorySavedBadge`） |
| 工具进度折叠与操作条 | `.live-progress`、`.turn-actions`、`.inline-edit` | `styles/chat.css` | `features/message-render.js`（`syncTurnStepsBlock`、`refreshTurnActions`） |
| 复制与保存反馈 | `.turn-copy`、`.md-copy`、`[data-feedback="save"]` | `styles/polish-and-motion.css` | `features/action-feedback.js`（`copy` / `saved`），`features/msg-actions.js` |
| 后台任务条、游戏进度与排序 | `#bgTaskBar`、`.game-progress-bar`、`.game-drag-handle` | `styles/chat.css`、`styles/panels-views.css`、`styles/workspace.css` | `features/message-render.js`、`panels/games.js` |
| 面板与按钮 | `.panel`、`.panel button`、`.panel button.primary`、`.panel .start-submit` | `styles/panels-core.css`、`styles/panels-views.css`、`styles/themes.css` | `panels/*.js` |
| 记忆面板折叠与预览 | `.mm-fold`、`.mm-fold-body`、`.mm-prev-out` | `styles/panels-views.css` | `panels/memory.js` |
| 渐变编辑器 / 纹理 / 预览 | `.grad-editor`、`.tex-swatch`、`.pv-window` | `styles/panels-core.css`、`styles/themes.css` | `panels/appearance.js` |
| 手机抽屉 / 侧栏拖宽 / 附件 | `.shell.rail-open`、`.rail-resizer`、`.attach-sheet` | `styles/polish-and-motion.css` | `app.js`（`initMobileRailDrawer`、`initRailResize`） |
| 打盹与夜间色温 | `body.is-idle`、`body.is-night::after` | `styles/polish-and-motion.css` | `app.js`（`IDLE_AFTER_MS`、`syncNight`）、`ui-utils.js` |

---

## 4. 运行时会被 JS 覆盖的状态

| 文件 | 函数 / 常量 | 它写什么 |
|---|---|---|
| `features/appearance-runtime.js` | `applyAppearance()` | 内联写 `--accent`、`--accent-bright`、`--accent-2`、`--accent-glow`、`--on-accent`、`--user`、`--on-user`、`--chat-bg`、`--tex-alpha` 及 `data-theme` / `data-mode` / `data-texture` |
| `panels/appearance.js` | 主题卡和独立对话背景编辑器 | 外观面板 HTML、七套预设卡片、渐变与纹理控件事件 |
| `ui-utils.js` | `bubblePaint` / `bgPaint` / `readableInk` / `gradientCss` | 运行时计算渐变背景、聊天底图与可读文字色 |
| `services/doc_turn.py` | `display_for()` | 历史记录里把附件正文折叠为简要文档标签 |

> ⚠ 设了「自定义主色」时，`--accent` / `--on-accent` 是**内联值**，优先级高于 CSS。
> 改 CSS 前先到外观页切回任一主题卡或清空自定义色号。

---

## 5. 预览与检查

修改原生 JS 或 CSS 后刷新页面，修改 Python 后重启服务。服务端按内容哈希注入 `?v=`，匹配当前哈希时使用长缓存。运行 `node app/tests/panels_dom.test.js` 检查面板交互，提交前运行 `python tools/check.py`。

## 6. 常见坑

- **多样式层覆盖**：同一选择器可能在 `chat.css` / `panels-core.css` / `polish-and-motion.css` / `themes.css` 里都有定义，按 `chat.html` 引入顺序**最后加载的那条生效**。改之前先全局搜选择器确认最终覆盖点。
- `#log` 是 `<main id="log">` 滚动容器：背景写在 `#log` 上并保持 `background-attachment: local`，不要写 `background:` 简写。
- 别用 PowerShell 重定向改 HTML/JS/CSS（`$` 插值与编码容易出错），使用编辑器工具直接修改 UTF-8 文件；`.ps1` 保持纯 ASCII 或 UTF-8 BOM。
- 面板是 flex 列，卡片类元素保持 `flex: none`，避免高度被压缩。
