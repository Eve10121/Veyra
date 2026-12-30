# Veyra 前端设计与动效规范

> 更新时间：2026-12-10。
> 适用范围：Veyra 桌面端与移动端 Web UI（`app/web/chat.html`、`app/web/static/styles/*.css`、`app/web/static/panels/*.js`、`app/web/static/features/*.js`）。
> 配套文档：[UI-CODE-MAP.md](UI-CODE-MAP.md)（文件归属与选择器定位）、[UI-BUTTON-BUBBLE.md](UI-BUTTON-BUBBLE.md)（按钮与气泡属性对照）。

这份规范把「克制、精致、一致」全部写成具体数字。新增面板、调整组件或重做交互前，先对照本规范与红线契约，再动手改代码。

---

## 1. 视觉层级与色阶

Veyra 采用**三层明度阶梯**，不允许在卡片内再套深色或灰色底盒。

### 1.1 浅色模式（默认）

| 层级 | CSS 令牌 | 基准色值 | 用途 |
|---|---|---|---|
| 第一层 · 侧边栏 | `--rail-bg` | `#e7ebf2` | 左侧导航栏（带 `92%` 半透明与 `blur(22px)`） |
| 第二层 · 主画布 | `--canvas-bg` | `#f1f3f8` | 页面底布、顶栏与底部渐变过渡 |
| 第三层 · 卡片 | `--card-bg` | `#ffffff` | 表单卡片、列表卡片、气泡、弹窗 |
| 输入控件底 | `--surface-input` | `#f8f9fb` | 未聚焦的输入框与下拉框，聚焦后切回 `--card-bg` |
| 边框三档 | `--line-subtle` / `--line` / `--line-strong` | `#eef1f5` / `#e5e7eb` / `#d7dce4` | 卡片内分割线 / 常规描边 / 强调或悬浮框描边 |
| 文字四档 | `--text` / `--text-soft` / `--muted` / `--muted-dim` | `#141821` / `#3a4252` / `#6b7280` / `#9aa3b2` | 标题正文 / 表单标签 / 说明与次要信息 / 极弱提示 |
| 语义状态色 | `--good` / `--warn` / `--bad` | `#16a34a` / `#d97706` / `#e11d48` | 成功与在线 / 警告与打盹 / 错误与危险操作 |

### 1.2 深色模式（`:root[data-mode="dark"]`）

- 表面由低到高依次抬亮：`--rail-bg`（混入 `#090b10`）→ `--canvas-bg`（混入 `#10131a`）→ `--card-bg`（混入 `#191e28`）。
- 卡片顶部保留 `1px` 内高光：`inset 0 1px 0 rgba(255, 255, 255, 0.06)`。
- 文字提亮两档保障可读性：`--text: #f3f5f9`，`--text-soft: #cbd2df`，次要文字通过 `color-mix(in srgb, var(--text) 68%, var(--canvas-bg))` 维持清晰对比度。
- 语义状态色同步提亮：`--good: #34d399`，`--warn: #fbbf24`，`--bad: #fb7185`。

### 1.3 主题色使用规则

- 7 套预设主题 id（`studio` `original` `canopy` `current` `hearth` `orchid` `classic`）不可改名。
- 实心主按钮、选中滑块等填充块使用 `var(--accent-fill)` 与 `var(--on-accent)`；文字、边框、浅底高亮使用 `var(--accent)`。
- 选中胶囊、多选标签（如 `.sc-chip.is-on`、`.sc-day-pill.is-on`）使用浅主题底 `color-mix(in srgb, var(--accent) 12%, transparent)` 加主题色描边，**不用大面积高饱和实心色块**。

---

## 2. 布局与间距数字

### 2.1 容器宽度与页边距

| 区域 | 桌面端数值 | 手机端（`≤ 820px` / `≤ 600px`） |
|---|---|---|
| 所有功能面板 `#panel[data-panel]` | `max-width: 840px` 居中，`padding: 44px 36px 68px` | `padding: 24px 16px 48px` |
| 对话输入舱 `.composer` | `max-width: 860px` 居中 | 全宽，圆角 `20px` |
| 卡片内边距 `.form-card` | `padding: 22px 26px` | `padding: 16px` |
| 卡片垂直间距 | `margin-bottom: 18px` | `margin-bottom: 16px` |
| 两列表单网格 `.form-grid` | `grid-template-columns: repeat(2, minmax(0, 1fr))`，`gap: 16px 24px` | `1fr` 单列，`gap: 12px` |

### 2.2 控件间距规则

- 相邻按钮、芯片、独立操作控件之间的间距 **≥ 8px**（推荐 `8px` 或 `10px`），避免视觉粘连。
- 分段控制器内部选项间距为 `4px`，外框内边距 `4px`。
- 标签文字与下方输入框间距固定为 `6px`。
- 同角色连续消息合并间距为 `-10px`，隐藏后续头像但保留占位宽度。
- 卡片内多开关/多选项横排优先使用 `display: flex; flex-wrap: wrap; gap: 8px 14px`，避免用宽大固定列宽网格制造大片空白。

---

## 3. 控件高度与尺寸档位

全站交互控件收敛为**三档高度**，禁止随意新增零碎高度（如 `31px`、`35px`、`38px`）。

| 档位 | 高度 | 适用控件 |
|---|---|---|
| 紧凑档（Compact） | `30px` – `32px` | 卡片内小按钮（`.game-card-actions button`）、分段选项、芯片（`.sc-chip`）、星期圆点（`32×32`） |
| 标准档（Standard） | `40px` | 单行输入框、下拉选择框 `<select>`、表单行内开关行高、主/次常规表单按钮、与输入框并排的操作按钮（需 `align-self: end` 对齐） |
| 强调档（Prominent） | `44px` – `48px` | 页面级主提交按钮（如开始页 `.start-submit`）、对话发送舱主动作区 |

### 3.1 按钮层级规则

- **每页或每张卡片最多 1 个实心主按钮（`.primary`）**，其余操作统一为白底描边次要按钮（`background: var(--card-bg)` + `border: 1px solid var(--line-strong)`）。
- 底部保存栏（如 `.hb-save`）仅在存在未保存改动（`button.is-dirty`）时吸底浮起并显式强调，未改动时保持静默透明，不遮挡卡片底边。
- 危险操作按钮仅在 hover 或明确警告场景使用 `--bad`，平时保持克制描边。

### 3.2 开关尺寸

| 场景 | 轨道尺寸 | 内部圆点 | 选中位移 |
|---|---|---|---|
| 常规设置页开关 | `36px × 20px` | `14px × 14px` | `translateX(16px)` |
| 游戏卡内紧凑开关 | `30px × 18px` | `12px × 12px` | `translateX(12px)` |

- 行内开关标签统一使用 `.check-inline`（`display: inline-flex; flex-direction: row; align-items: center; gap: 8px`），不得竖排堆叠或居中悬空。

---

## 4. 圆角与排版规范

### 4.1 圆角体系

| 令牌 / 数值 | 像素 | 适用部件 |
|---|---|---|
| `--r-xs` | `8px` | 紧凑小按钮、状态标签、小徽章 |
| 芯片/控件 | `9px` – `11px` | 多选芯片（`9px`）、标准按钮与侧栏项（`10px`）、表单输入框与下拉框（`11px`） |
| `--r-md` | `14px` | 发送按钮、附件按钮、折叠区、用量小卡 |
| 气泡与主题卡 | `16px` | 对话气泡（四角统一 `16px`，无尖角尾巴）、主题预览卡 |
| `--r-lg` | `18px` | 页面主卡片 `.form-card` / `.cache-card` |
| 全圆角 | `999px` | 开关轨道、头像、状态点、星期切换圆点 |

### 4.2 字号与字号缩放

- 页面大标题 `.panel h2`：`28px`，`font-weight: 700`，`letter-spacing: -0.025em`（手机端 `24px`）。
- 卡片标题 `.panel h3` / `.cache-title`：`15px`，`font-weight: 650`。
- 对话正文与输入框：`14.5px`，行高 `1.625`。
- 表单控件与侧栏项：`13.5px`。
- 表单标签与卡片描述：`13px`。
- 次要说明与时间戳：`.muted` `12.5px`，`.meta-line` / `.steps summary` `12px`。
- **字号设置（小 / 标准 / 大）只缩放文字**，通过 `:root[data-font-size]` 与 `--font-scale`（`0.9` / `1` / `1.12`）作用于文字元素；**严禁使用 `zoom` 缩放整页布局**。
- 本地自定义字体由 `data/fonts/` 扫描并经 `/api/fonts/<name>` 动态注入 `@font-face`，未选时回退到 `--font-sans` 系统字体栈。

---

## 5. 动效物理参数与组件动作

常规界面使用 CSS 过渡和关键帧。欢迎页快捷栏、离线底栏和附件选择卡使用本地打包的 Magic UI。Radix 管理工具栏焦点、提示和附件弹窗。保持触控区与文字位置固定，只对支持悬停、精确指针且未要求减少动态效果的设备放大图标。欢迎页提示朝下，离线底栏提示朝上。组件包不可用时保留原生操作。

### 5.1 时长与缓动令牌（`styles/base.css`）

| 令牌 | 数值 | 用途 |
|---|---|---|
| `--duration-fast` | `150ms` | 透明度、颜色、边框、阴影、焦点环过渡 |
| `--duration-normal` | `300ms` | 常规平滑过渡 |
| `--duration-breath` | `4s`（打盹 `11s`） | 对话顶栏头像呼吸光晕 |
| `--ease-out-expo` | `cubic-bezier(0.22, 1, 0.36, 1)` | 伙伴模式消息、菜单、弹窗、侧栏、后台任务条与游戏排序让位 |
| `--ease-spring` | `cubic-bezier(0.34, 1.32, 0.64, 1)` | 按钮、开关拨杆与选项卡滑动胶囊 |
| `--duration-spring-snappy` / `--duration-spring` / `--duration-spring-gentle` | `320ms` / `400ms` / `420ms` | 保留三档时长。伙伴模式的 `--ease-spring-snappy` 指向弹性曲线，`--ease-spring-gentle` 和 `--ease-smooth` 指向入场曲线 |

伙伴模式的玻璃效果仅用于局部表面，使用 `--glass-blur` 与 `--glass-shadow`。遮罩不做整屏模糊，不支持背景模糊时使用实色底。减少动态效果时关闭流光、排序位移和进退场动画，保留复制与保存结果图标。

### 5.2 一个组件只做一个动作

| 组件 | 唯一主动作 | 禁止的叠加动作 |
|---|---|---|
| 按钮 | 悬停轻抬 `translateY(-1px)`，按压微缩 `scale(0.96)` | 禁止晃动、脉冲发光、渐变位移 |
| 开关 | 内部圆点沿轨道平滑翻转，按压微反馈 | 禁止整行抖动或外扩光波 |
| 选项卡 / 分段栏 | 选中底板平滑切换或滑移 | 禁止同时缩放文字与跳变高度 |
| 弹层 / 菜单 / 面板 | `veyra-rise-in` 单向轻浮淡入（位移 `6px` – `10px`） | 禁止旋转、弹跳多次 |
| 状态点（`.avatar-presence`） | 在线绿 `#22c55e` / 思考中主题色呼吸 / 打盹琥珀 `#f59e0b` | 禁止常驻高频闪烁 |
| 搜索框 | 有输入内容时再显式提供清除动作，平时极简 | 禁止空态常驻多余图标 |

---

## 6. 文案与交互克制原则

1. **去掉括号废话**：标签、开关名、按钮文案和卡片说明尽量一句说清，不在后面括号解释「留空默认」「已内置」「按需开启」等实现细节。
2. **能选就不手填**：枚举值有限的字段（如识别语言、主题、字号、字体、星期、时间）一律用 `<select>`、原生 `time` / `datetime-local` 或切换芯片，不要求用户手敲代码或格式字符串。
3. **默认态少噪音**：消息操作条 `.turn-actions` 在桌面端默认隐藏、悬停显现，在触屏设备（`@media (hover: none)`）常驻显示。
4. **保持原生窗口协调**：桌面端保留系统原生标题栏与原有左侧 `Veyra` 品牌区，窗口标题随当前面板动态同步，不强行改色割裂侧边栏。

---

## 7. 禁止事项（不要什么）

每次做新页面或改样式时，以下行为直接禁止：

1. **禁止暗黑炫技与廉价光晕**：不加霓虹描边、大面积紫色渐变、网格背景线、十字准星或无意义的技术读数装饰。
2. **禁止白卡套灰盒**：表单折叠区、配置区、开关组直接融在卡片内用 `1px` 分割线分隔，不再套一层灰色圆角底盒。
3. **禁止整页 `zoom`**：任何缩放只改文字变量，不破坏窗口与侧栏比例。
4. **禁止破坏 8 条外观红线契约**（由 `app/tests/test_css_contracts.py` 强制守护）：
   - `.row.user .bubble` 与 `.pv-row.user .pv-bubble` 必须保持 `background: var(--user)` 及 `--on-user` / `--on-accent` 兜底。
   - `.send` 必须保持实心主色/气泡色填充。
   - `#log` 必须使用长写 `background-color` + `background-image: var(--tex-image)` + `background-attachment: local`，**严禁写 `background` 简写**。
   - 7 个主题 id 不可改名。
   - `body.is-idle` 与 `body.is-night` 不得篡改主题颜色令牌，不得给祖先元素加 `filter`。
5. **禁止破坏响应式层叠顺序**（由 `app/tests/test_css_order.py` 强制守护）：
   - `@media (max-width: ...)` 必须写在它覆盖的基础规则之后。
   - 更窄的断点（如 `600px`）必须写在更宽的断点（如 `820px`）之后。
   - 修改样式加载顺序时，必须同步更新 `app/web/chat.html` 与 `app/tests/css_manifest.py`。剧场共享资源还需核对 `mobile/www/theater/index.html`。
6. **禁止引入重型渲染特效**：不在日常桌面 UI 中引入 WebGL2 玻璃折射、RGB 色散等高 GPU 占用效果。

---

## 8. 改 UI 时的标准检查流程

1. **改前定位**：查 [UI-CODE-MAP.md](UI-CODE-MAP.md) 确认目标选择器最后生效的样式层。
2. **对照数字**：检查高度是否落在 `32 / 40 / 48` 三档、间距是否 `≥ 8px`、按钮层级是否每卡最多 1 个主按钮、文案是否有括号废话。
3. **双模式核对**：同时确认浅色与深色模式下的文字对比度、卡片边界与悬停态。
4. **运行质量门禁**：执行 `.\.python\python.exe tools/check.py`，确保 CSS 顺序测试、外观契约测试、JS 语法检查与全量单测全部通过。
