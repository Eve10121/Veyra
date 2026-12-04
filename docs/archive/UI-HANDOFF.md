# UI 美化交接单（2026-11-26）

> 给接手的 coding agent。**先读完第 1、2、6 节再动手**。
> 这份文档里的行号都是 2026-11-26 的，改过一次就会漂——按选择器找，别盲信行号。
> **2026-11-28 又动过一轮外观面板**，行号/行数全部变了，先读下面这一节。

> 关联：[NEW-SESSION-PROMPT.md](../NEW-SESSION-PROMPT.md)（项目铁律）、
> [UI-REFACTOR-PLAN.md](UI-REFACTOR-PLAN.md)（上一轮施工单，批次 1–3 已完成）、
> [handoff/HANDOFF-2026-11-27.md](../handoff/HANDOFF-2026-11-27.md)（11-27/28 的坑，§12–§26）。

---

## 0′. 2026-11-28 增量速览（**先读这节**，前面 §1/§2 的行号已过时）

## 0″. 2026-11-28 傍晚~深夜增量（**再往后这一节，行号又过时了一轮**）

那批之后又动了一轮，主要不是我做的风格打磨，而是**功能性的 UI**：

| 做了什么 | 代码位置 |
|---|---|
| 手机端侧栏 → **抽屉**（默认收起，顶栏 ☰ 唤出，遮罩/选完即收） | `chat.html` 的 `#railOpen` / `.rail-scrim`；`app.css` 第 22 节（文件末尾）；`app.js` `initMobileRailDrawer()` |
| 面板态也保留汉堡键（`header` 被 `:has()` 整条藏掉的老问题） | `app.css` 第 22 节里的 `.app:has(#panel:not([hidden])) > header` |
| 桌面端侧栏**可拖宽**（右边缘把手、col-resize、双击复位、localStorage `ma_rail_width`） | `chat.html` 的 `.rail-resizer`；`app.css` 第 23 节；`app.js` `initRailResize()` |
| 输入舱改**附件面板**（照片 / 文档） | `chat.html` `.attach-sheet`；`app.css` 第 24 节；`app.js` `initMobileRailDrawer` 之后的 sheet 绑定 + `pendingDocs` |
| 附件按钮图标：图片 → **圆圈加号**；加号与麦克风换位；删掉占位里的提示 | `chat.html` 里 `#attachBtn` / `#micBtn` 的顺序与 SVG |
| 头像**正圆 44px**、按单行气泡高度 | `.row > .mini`（`--avatar-size`） |
| 气泡**统一圆角 16px**（去掉 4px 尖角尾巴与连续消息收窄） | `.row.bot .bubble` / `.row.user .bubble` 里显式 `border-radius` |
| 气泡宽度上限 ×0.9 | `.row .box` 的 `max-width` |
| 头像**跟第一条消息对齐** | `.row { align-items: flex-start }` + `.row > .mini { margin-top: 2px }` |

**新增的守卫**：`app/tests/test_css_contracts.py`（8 条；2026-11-29 加了「打盹只许放慢呼吸」「夜间色温只许是透明覆盖层」「羁绊抽屉关闭时不挡点击」三条）盯着 `.row.user .bubble` 的
`background: var(--user)`、`.send` 的实心、`#log` 的 `background-attachment: local`、
主题 id 集合。改这几处会让测试直接红。

**现在的规模**：`app.css` ≈ 5 740 行、`app.js` ≈ 6 600 行、测试基线 **926**。
配件级定位见 [UI-CODE-MAP.md](../UI-CODE-MAP.md) 与 [UI-BUTTON-BUBBLE.md](../UI-BUTTON-BUBBLE.md)。

## 0‴. 2026-11-29 增量：生物钟（打盹）+ 夜间色温 + 羁绊抽屉

| 做了什么 | 代码位置 |
|---|---|
| 30 分钟没有任何输入 → `body.is-idle`：呼吸 **4s → 11s**、头像压暗（`filter: saturate(.72) brightness(.84)`） | `app.css` 第 20.5 节 |
| 打盹判定用纯函数（边界 / 时钟回拨 / 坏值都当「刚动过」） | `web/static/ui-utils.js` 的 `isIdle`；断言在 `tests/ui_utils.test.js` |
| 任何输入立即恢复：`pointerdown`/`pointermove`/`keydown`/`wheel`/`touchstart` + 从后台切回 | `app.js` 末尾 `IDLE_AFTER_MS` / `noteInput()` / 15 秒比对 |
| 本地 **22:00–06:00** → `body.is-night`：整页盖一层暖色（`fixed` 全屏、`pointer-events:none`、2.4s 淡入） | `app.css` 第 20.6 节；`app.js` 的 `NIGHT_START` / `NIGHT_END` / `syncNight()`（每分钟 + 切回前台对表） |
| 夜间时段判定用纯函数（跨零点 / 不跨零点 / `start===end` / 坏值） | `ui-utils.js` 的 `isNightHour`；断言在 `tests/ui_utils.test.js` |
| **羁绊悬浮球 + 浮窗**（聊天区右下角一颗 44px 的球，点开在球上方展开只读事实档案：关系/偏好/约定/进行中分组、切会话刷新、点外面或 Esc 关闭；面板打开时球自动隐藏） | `chat.html` `#bondBall` / `#bondPop`；`app.css` 第 25 节；`app.js` `initBondPopover()`；`ui-utils.js` `groupBondItems()`；`test_css_contracts.py` 第 8 条 |
| **手机键盘顶上去**（键盘拉起时聊天内容要跟着平滑上移。**每一次高度变化立刻处理**：贴底就钉 `scrollTop = scrollHeight`、没贴底就按这一步的高度差顶；别再改成「等动画结束再结算」——那会先顿一下再跳。键盘动画期间用 rAF 跟随 0.7~1.2 秒，覆盖不发 resize 的 WebView） | `app.js` 末尾 `followKeyboard()` / `startFollow()`（window + visualViewport resize，focus 后跟随 1.2s）；纯函数 `ui-utils.anchorScrollTop`；`app.css` 的 `.shell { height: var(--app-h, 100%) }`；`chat.html` viewport 加 `interactive-widget=resizes-content` |

**两条禁令**（`test_css_contracts.py` 第 6、7 条守着）：

- 打盹只许改 `--duration-breath` 和头像 `filter`，**不许动颜色变量**（`--user` 等一改，主题和外观页静默失效）；
- 夜间色温只许是**透明覆盖层**：不许改颜色令牌，也**不许用 `filter`**（祖先带 filter 会改变 `position: fixed`
  后代的包含块，弹窗/遮罩会错位）。

---

### 规模变了

| 文件 | 现在的行数 | 那天的 |
|---|---|---|
| `app/web/static/app.js` | **约 6 240** | 5655 |
| `app/web/static/app.css` | **约 4 900** | 4020 |
| `app/web/static/ui-utils.js` | 202 | 已有，纯函数 + node 断言 |
| `app/web/chat.html` | 106 | 106 |

> §1 说「这次不用改 app.js」已经作废：外观面板现在有大量 HTML 字符串和交互在 `app.js` 里。

### 新增的功能（都在这两个文件里，改样式时别把它们压掉）

外观面板（`renderAppearance()`，`app.js` 里搜这个函数）：

- 7 套预设，**中文名**（靛蓝/玫红/橄榄/青碧/赭石/紫罗兰/藕荷），id 仍是
  `studio original canopy current hearth orchid classic`（**别改 id**，它存在 `data/config/ui.json`）
- 只显示当前模式的预设（浅色/深色/系统）
- 自定义主色：色板 + 十六进制输入（`#appearanceAccent` / `#appearanceAccentHex`）
- 聊天气泡：跟主题 / 单色 / 渐变；渐变有**拖点编辑器**（拖位置、双击换色、点空白加点、右键删点、角度滑块）
- 聊天背景：跟主题 / 单色 / 渐变（同一个编辑器组件，`EDITORS.bubble` / `EDITORS.bg`）
- 聊天纹理：`dots / grid / diagonal / paper` + 透明度 0~80
- 顶部**实时预览**（`.pv-window` / `.pv-log`），全部用主题变量画

相关 CSS 一律按选择器找：`.pv-*`、`.tex-*`、`.grad-*`、`.bubble-field`、`.bubble-styles`。

### 新硬约束（都是这两天踩过的，违反会白改）

1. **`#log` 就是 `<main id="log">`，而且是滚动容器**。
   - 它的背景/纹理必须写在 `#log` 上（id 选择器压过 `main`）；
   - 想覆盖整个可滚动区域要用 `background-attachment: local`；
   - ❌ 别用 `#log::before { position:absolute; inset:0 }` 当背景层 —— 那一层只有一屏高、
     钉在内容顶端，聊天滚到底就再也看不见了（§26 的原事故）。
2. **`background` 简写会把 `background-image` 重置成 `none`**。`#log` 现在同时用
   `background-color`（聊天背景）和 `background-image`（纹理），别再往上写简写。
3. **`pointerdown` 里 `preventDefault()` 会吞掉 `click` / `dblclick`**（Chromium）。
   滑块/圆点这类拖拽控件，拖动默认行为交给 `touch-action:none` + `user-select:none`。
4. **拖动过程中不要重建 DOM**，否则第二次 `click` 打到新节点、`dblclick` 失效。
5. `<input type="color">` 的系统调色板**锚在元素框上**：别把它做成 1px 隐藏元素
   （对话框会弹到窗口外），要给它一个可见的小方块。
6. 面板是 flex 列，**卡片类元素要写 `flex: none`**，否则会被压成 0 高（预览卡事故）。
7. **`.ps1` 必须纯 ASCII**：PowerShell 5.1 按 ANSI 读无 BOM 脚本，中文注释会解出多余括号。
8. **别用 PowerShell 改 HTML/JS/CSS**（插值吃 `$`、GBK 解码炸中文）。用会写 UTF-8 的编辑器工具。
9. **用户说「大小/宽度不一致」时，宽和高一起量，而且优先量用户截图。**
   2026-11-30 的羁绊胶囊事故：用户说「宽度不一样」，我只在自己 DOM 里量了 width
   （四片都是 176），于是一直在宽度方向改（半径、hover、min/max），实际上差的是
   **高度 10px** —— 折叠态 `.bond-petal-inner` 的 `padding-bottom` 在 `grid-template-rows:0fr`
   下行高是 0、padding 仍然算进盒模型，有内容那片就高 10px。教训：
   - 先在自己的页面里**同时量 width/height**，再用用户截图的像素对一遍；
   - 折叠态容器别留纵向 padding（要的话放到 `.is-open` 里）；
   - 用户描述是「长宽」时，别默认问题在长边。

### 改完怎么验（这套流程没有构建，但也不是随手一改）

```powershell
# 1) 语法
node --check app\web\static\app.js

# 2) 测试基线：923/923，改完必须还是全绿
$env:QQBOT_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
& 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'

# 3) 改过 app.css / app.js 必须 bump chat.html 里的 ?v=，否则浏览器（max-age=60）还是旧的
# 4) 重启（在沙箱外的 shell 里跑；沙箱里起子进程会被杀）
tools\restart-veyra.ps1
```

规矩：**别在跑测试的同时重启**；测试进程和 app 同名（`.python\python.exe`），
脚本靠 `CommandLine -notmatch 'run_tests.py'` 区分。

### 别动

- `agent\`（只读内核）、`app\server\`（路由）、`static\pet.*`（桌宠独立窗口）
- `chat.html` 里脚本顺序：`ui-utils.js` → `voice.js` → `app.js`（`UiUtils` 先于使用者）
- `<link rel="icon" href="/favicon.ico">`：那个路由发 `assets\app.ico`，
  Chrome 回退窗口的图标靠它（§10）
- `notifyHostTheme()`：颜色必须从 `THEMES` 的已知 hex 取，**别读 `color-mix` 的计算值**，
  否则原生标题栏会被染成怪色

### 建议顺手补的（现在没做）

focus-visible 焦点环、渐变编辑器的键盘可达性、`prefers-reduced-motion`、
暗色下长文本对比度、手机端触控目标 ≥44px、超长会话的渲染性能（108 条已能感觉到）。

---

## 0. 一句话结论

这个项目**没有框架、没有构建、没有 Tailwind**：原生 HTML + 原生 CSS 变量 + 原生 JS，
面板的 HTML 是 `app.js` 里的字符串拼出来的。所以需求里那些 `max-w-4xl mx-auto`、
`border-slate-200/80`、`shadow-xs`、`px-4 py-2.5` 都要**翻译成本项目的 token 和像素值**
（对照表见第 5 节），不能直接抄类名。

**好消息**：这次 4 条需求全都能用**纯 CSS** 落地，一行 JS 都不用改（见第 3 节核对表），
正好满足"功能逻辑、事件绑定、数据结构完全不变"。

---

## 1. 只碰这三个文件（其余一律不看）

| 文件 | 行数 | 管什么 | 这次要不要改 |
|---|---|---|---|
| [app/web/chat.html](../../app/web/chat.html) | 106 | DOM 骨架 + `?v=` 版本号 | **只改版本号**（第 4 行、第 102–104 行） |
| [app/web/static/app.css](../../app/web/static/app.css) | 4020 | 全部样式 | **主要战场** |
| [app/web/static/app.js](../../app/web/static/app.js) | 5655 | 面板 HTML 字符串 + 逻辑 | **这次不用改** |

明确**不要**扫：`agent\`（只读内核）、`node_modules\`、`mobile\`（APK 壳）、
`app\server\`（后端路由）、`app\web\static\pet.*`（桌宠独立窗口）、
`app.css.bak-dark-2026-11-10`（旧备份）。

### 文件内部怎么找

`app.css` 开头就是目录（第 1–8 节），后面是按日期追加的补丁节：

```
1  设计令牌 :root                 L17      2  容器 .shell / 侧栏 .rail    L111
3  顶栏 header                    L345     4  对话区 #log / 气泡          L455
5  输入舱 .composer               L824     6  横幅 / 热键 / modal         L1030
7  面板系统 .panel                L1182    8  响应式 / 动效               L1726
11 设置面板重做（11-10）          L2228    12 浅色收尾                    L2559
13 对话区重排（11-10）            L2626    14 配色主题                    L2693
15 手机端 ≤600px                  L2794    16 外观：7 套配色（11-12）     L2926
```

⚠️ **同一个选择器后面常有一条"重排"覆盖**（比如 `.row` 在 L503 和 L2653 各定义一次，
L2653 才是实际生效的）。改之前先搜一遍选择器，确认哪条最后生效。

---

## 2. 当前状态速览（改之前先认这些）

| 事实 | 值 / 位置 |
|---|---|
| 主题切换 | `app.js` `THEMES` L1654、`applyAppearance()` L1690；`:root[data-mode="dark"]` 在 `app.css` L2964 |
| 主色令牌 | `--accent` `--accent-bright` `--accent-2` `--accent-glow` `--on-accent`（L40–44） |
| 面板宽度 | `.panel` `max-width:1120px`（L2237），子元素 `max-width:none`（L2247，上一轮特意改的左对齐） |
| 表单卡片 | `.form-card` L3277：`max-width:720px; padding:24px; border-radius:16px; border:1px solid var(--line); box-shadow:var(--shadow-sm)` |
| 对话行 | `#log` L2631：`display:flex; flex-direction:column; gap:12px; padding:26px 40px 48px`；`.row` L2653：`margin:0`（`#log > *{margin:0!important}` L2644 压死，**别用 margin 调间距**） |
| 气泡 | `.bubble` L579：`padding:13px 18px; border-radius:18px; line-height:1.68` |
| 输入舱 | `.composer` L835；聚焦环 `:focus-within` L851 |
| 侧栏 active | `.rail-item.active` L269：**渐变底 + inset 3px 左条 + 描边**（这次要换掉） |
| 顶栏按钮 | `#modeBtn`（在 `.mode-wrap` 里）、`#sessionsBtn`、`#reload`、`#reset`，见 `chat.html` L40–57 |
| 面板切换钩子 | `setPanel()` `app.js` L4274，已经会写 `panelEl.dataset.panel = name` → **CSS 可以按 `#panel[data-panel="..."]` 定位** |

---

## 3. 需求 ↔ 现状核对（**先看这张，别重复劳动**）

| # | 需求 | 现状 | 结论 |
|---|---|---|---|
| 1 | 设置类页面限宽 + 上下留白 | `.panel` 现在是 1120 全宽、左对齐；`.form-card` 720 | **要做**（限宽是新的，且和上一轮"改左对齐"的决定相反，按本次需求为准） |
| 1 | 表单卡片 1px 细边 + 极柔阴影 + 14–16 圆角 | 已有：`--line` + `--shadow-sm` + 16px | **微调**（换更柔的 `--shadow-xs`，深色加明度阶梯） |
| 2 | 顶栏操作按钮只在对话页显示 | 没做，四个按钮常驻 | **要做**（纯 CSS，用 `:has()`） |
| 2 | 侧栏 active 改半透明胶囊 + 左微条 | 现在是渐变 + 3px 实条 + 描边 | **要做** |
| 2 | 底部功能区上方加淡分割线 | 有 `.rail-spacer`（L326，`flex:1`）可用 | **要做**（一行 CSS） |
| 3 | 同角色连续消息合并头像 | 每条 `.row` 都建一个 `.mini`（`app.js` L509/L588） | **要做**（纯 CSS `+` 选择器，不改 JS） |
| 3 | 气泡 `px-4 py-2.5`、`leading-relaxed` | 现在 13/18、1.68 | **要做**：`10px 16px` / `1.625` |
| 3 | 输入框胶囊质感 + focus 发光环 | 已有（批次 3 做过 `:focus-within` 环） | **补一处**：深色模式的覆盖把环**打没了**（见 §4.3-3） |
| 4 | 深色模式下主题预览底色 | 代码上深色网格用的是 `theme.dark`（`app.js` L3937–3939），`--p-bg` 就是深色 | **先复现**：见 §4.4，不要盲改 |

---

## 4. 逐条施工单

### 4.1 布局与留白收敛

**目标**：开始 / 习惯 / 外观 / 语音输入 / 用量 这五个面板，主内容区收在 ≈896px（= `max-w-4xl`）
居中，上下多留白；表单卡片边框更细、阴影更柔。

**落点**：`app.css` 末尾追加一节（不要改 L2237 的原规则，避免影响记忆 / 形象 / 扩展等宽版面）。

```css
/* ── 17. 设置类面板限宽（2026-11-26） ───────────────────────── */
#panel[data-panel="start"],
#panel[data-panel="habits"],
#panel[data-panel="appearance"],
#panel[data-panel="voice"],
#panel[data-panel="usage"] {
  max-width: 896px;          /* max-w-4xl */
  margin-left: auto;
  margin-right: auto;
  padding-top: 48px;
  padding-bottom: 64px;
}
/* ID 选择器会盖掉手机端 @media 里的 .panel padding，必须补回来 */
@media (max-width: 820px) {
  #panel[data-panel="start"],
  #panel[data-panel="habits"],
  #panel[data-panel="appearance"],
  #panel[data-panel="voice"],
  #panel[data-panel="usage"] {
    padding: 24px 16px 48px;
  }
}
```

**卡片质感**（改 `.form-card` L3277 / `.cache-card` L3231，或追加覆盖）：

```css
:root {
  /* 比 --shadow-sm 更淡一档；只给卡片用，不动全局 --shadow-sm */
  --shadow-xs: 0 1px 2px rgba(17, 24, 39, 0.04), 0 1px 1px rgba(17, 24, 39, 0.02);
}
.form-card,
.cache-card {
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: 16px;               /* 14–16 都在区间内，统一 16 */
  box-shadow: var(--shadow-xs);
  background: var(--panel-solid);
}
```

深色：**只覆盖卡片，别动全局 token**（`--panel-solid` 一改，输入框、气泡、modal 全跟着变）：

```css
:root[data-mode="dark"] .form-card,
:root[data-mode="dark"] .cache-card {
  background: color-mix(in srgb, var(--tint) 11%, #16181f);   /* 比 --bg 亮一档 */
  border-color: color-mix(in srgb, var(--line) 70%, transparent);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
}
```

> 为什么不用 `--panel-solid`：深色下它是 `color-mix(tint 7%, #14161d)`，和 `--bg`
> (`tint 8%, #0b0c10`) 只差一点点明度，卡片"浮"不起来；但直接改 token 会波及全站。
> 想全局提阶梯再另开一批，**一次只改一类**。

### 4.2 顶栏与侧边栏精简

#### 4.2-1 顶栏操作按钮只在对话页显示（**纯 CSS，不改 JS**）

`chat.html` 的结构是 `.app > header + banner + main#log + section.panel`，而 `setPanel()`
已经给面板写了 `data-panel`、给面板切了 `hidden`。所以用 `:has()` 就能判断"当前不在对话页"：

```css
/* 切到任何面板时，顶栏只留头像/名字/模式胶囊，操作按钮收起 */
.app:has(#panel:not([hidden])) header .mode-wrap,
.app:has(#panel:not([hidden])) header #sessionsBtn,
.app:has(#panel:not([hidden])) header #reload,
.app:has(#panel:not([hidden])) header #reset {
  display: none;
}
```

- `:has()` 在 WebView2 / 手机 Chrome（Chromium 105+）都支持；万一要兼容旧内核，
  就在 `setPanel()` 里补 `document.querySelectorAll(...).forEach(el => el.hidden = !chat)`
  ——但**优先纯 CSS**，少动逻辑。
- ⚠️ **`[hidden]` 压不过 `display:flex`**（本项目踩过，§5.5）：`.mode-wrap` 是 `display:flex`，
  如果用 `hidden` 属性方案，必须补 `.mode-wrap[hidden]{display:none!important}`。
  上面用 `display:none` 直接写死，绕开这个坑。
- 记得验证：在「会话」面板里，`#sessionsBtn` 被隐藏后，回对话页只能点左侧栏「对话」——
  这是可接受的（会话面板本身有返回入口），但**要在截图里确认一次**。

#### 4.2-2 侧栏 active 态（改 `.rail-item.active` L269–279）

现状是渐变底 + `inset 3px 0 0 var(--accent)` + 描边，偏重。换成克制的胶囊 + 左侧微条：

```css
.rail-item.active {
  color: var(--text);
  background: color-mix(in srgb, var(--accent) 11%, transparent);  /* 半透明胶囊 */
  border-color: transparent;                                       /* 去掉描边 */
  box-shadow: none;                                                /* 去掉渐变与内阴影 */
  font-weight: 600;
}
.rail-item.active::before {           /* 原有的左侧图标，保留但更淡 */
  background-color: var(--accent);
  opacity: 1;
}
.rail-item.active::after {            /* 新增：2px 左侧微指示条 */
  content: "";
  position: absolute;
  left: 0;
  top: 50%;
  width: 2px;
  height: 16px;
  border-radius: 2px;
  background: var(--accent);
  transform: translateY(-50%);
}
```

- `.rail-item` 已经是 `position: relative`（L167），`::after` 不用额外定位上下文。
- `::before` 被图标占用了（`-webkit-mask-image`，见 L250 附近），所以指示条只能用 `::after`。
- 深色下 `color-mix(... 11%)` 会自动跟着 `--accent` 走，不用单独写覆盖。

#### 4.2-3 底部功能区上方分割线

`.rail-spacer`（L326，`flex:1`）就是"上面那组"和"扩展/游戏/设置/收起"之间的空档：

```css
.rail-spacer {
  flex: 1;
  margin: 6px 4px 8px;
  border-bottom: 1px solid var(--line-subtle);   /* 极淡 */
}
```

> 侧栏折叠成图标轨道时（`≤820px` 的 `.rail:not(:hover)`）这条线也会在，宽度跟着变窄，正常。

### 4.3 对话流与输入框

#### 4.3-1 合并同角色连续消息的头像（**纯 CSS**）

`.row` 的结构固定是 `<div class="row bot"><div class="mini"></div><div class="box">…`，
相邻消息就是相邻兄弟节点，所以：

```css
/* 她连发多条时，只有第一条显示头像；后面的靠 visibility 占位，气泡仍与上一条左对齐 */
.row.bot + .row.bot > .mini {
  visibility: hidden;
}
```

- 用 `visibility:hidden` 而不是 `display:none`：`display:none` 会把 32px + 12px gap 一起收掉，
  第二条气泡会往左跳，看着像错位。要真收掉就得给 `.box` 补 `margin-left:44px`，更麻烦。
- **为什么不改 JS**：`addRow()` 会把一条回复按 `splitBubbles()` 拆成最多 4 个 `.row`
  （`app.js` L485–503），本来就会产生"连续 bot 行"；用兄弟选择器判定，删除消息、
  重载历史之后也会自动重算，不需要在删除逻辑里补代码。
- 中间的 `.sysnote`（事件行）会打断相邻关系——这是对的，中间有事件就不该合并。

#### 4.3-2 气泡内边距与行高（改 `.bubble` L579）

```css
.bubble {
  padding: 10px 16px;      /* 原 13px 18px —— px-4 py-2.5 */
  line-height: 1.625;      /* 原 1.68 —— leading-relaxed */
}
```

> 行距现在由 `#log` 的 `gap:12px` 负责（`.row` 的 `margin` 被 `!important` 压死了）。
> 觉得组与组之间太松，改 `#log` 的 `gap`，**不要加 margin**。

#### 4.3-3 输入框胶囊 + focus 发光环

聚焦环**已经存在**（`.composer:focus-within` L851，3px `--accent` 14%），但
**深色模式把它覆盖掉了**——L3144 的 `:root[data-mode="dark"] .composer:focus-within`
把 `box-shadow` 整个换成 `var(--shadow-float), var(--inner-glow)`，环消失。这是真 bug：

```css
:root[data-mode="dark"] .composer:focus-within {
  background: var(--surface-input);
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  box-shadow:
    0 8px 24px rgba(0, 0, 0, 0.35),
    0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent),
    var(--inner-glow);
}
```

浅色想更"浮"一点（可选）：

```css
.composer {
  border-radius: 20px;                       /* 胶囊感更强，原来是 --r-lg=18 */
  box-shadow:
    0 10px 28px rgba(15, 23, 42, 0.08),
    0 2px 6px rgba(15, 23, 42, 0.04),
    var(--inner-glow);
}
```

发送按钮（`.send` L940）与提示文字（`.hint` L1018）现在已经是主色渐变 + `--on-accent`，
**建议只微调，不要重做**：`.hint` 的字号 11.5px 偏小，可升到 12px、颜色从 `--muted-dim` 提到 `--muted`。

### 4.4 外观页深色主题预览（**先复现再改**）

代码上这块**看起来已经是对的**：`renderAppearance()`（`app.js` L3863）把 7 套主题
按 `light` / `dark` 分两组渲染，`cardHtml(t, 'dark')` 用的是 `theme.dark` 的
`bg/panel/accent/text`（L3894–3905），`--p-bg` 就是深色；`.theme-preview`（`app.css` L3047）
的背景是 `var(--p-bg)`，没有写死白色。

所以**第一步是拿一张深色模式的外观页截图确认**。如果确实看到白底，按这三处查：

1. **是不是看错了组**：页面上有「浅色」「深色」两组网格，浅色组的缩略图本来就该是白的。
2. **`.theme-card` 的底色**：L3029 是 `background: var(--panel)`，深色下被 L3166 的
   `:root[data-mode="dark"] .theme-card` 覆盖成深色——如果那条被别的规则压掉，
   卡片会白，看起来像"缩略图白"。
3. **`--tint` 没生效**：深色 token 全是 `color-mix(in srgb, var(--tint) …)`，
   `--tint` 由 `applyAppearance()` 写在 `:root` 上；手动改 `dataset` 不调这个函数就会拿到默认值。

如果只是想"深色界面里别嵌一块亮框"，最小改动是让**预览外框**跟当前模式走（预览内容仍是主题本身）：

```css
:root[data-mode="dark"] .theme-preview {
  border-color: color-mix(in srgb, var(--text) 12%, transparent);
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.35);
}
```

> ⚠️ **切主题截图别手改 `document.documentElement.dataset.*`**：`applyAppearance()`
> 会用已保存的偏好回写，几百毫秒后把你的设置冲掉，截出来是"半截过渡色"。
> 要截某个主题，就点外观页那张真实的主题卡（会落盘偏好）。

---

## 5. Tailwind 语气 → 本项目写法对照

| 需求里写的 | 本项目怎么写 |
|---|---|
| `max-w-4xl` | `max-width: 896px` |
| `mx-auto` | `margin-left:auto; margin-right:auto` |
| `border-slate-200/80` | `color-mix(in srgb, var(--line) 80%, transparent)`（`--line` = `#e5e7eb`） |
| `shadow-xs` | 新增 `--shadow-xs: 0 1px 2px rgba(17,24,39,.04)`（`--shadow-sm` 是 `0 4px 14px .07`，偏重） |
| `rounded-2xl`（16px） | `border-radius: 16px`（项目已有 `--r-md:14px` / `--r-lg:18px`，卡片固定用 16） |
| `px-4 py-2.5` | `padding: 10px 16px` |
| `leading-relaxed` | `line-height: 1.625` |
| `ring` / `ring-2 ring-primary/20` | `box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent)` |
| `bg-white/70` | `color-mix(in srgb, var(--panel) 70%, transparent)`（本项目更爱用 `--panel-solid` 不透明） |
| `dark:` 前缀 | `:root[data-mode="dark"] .xxx`（模式挂在 `<html>` 上，不是 class） |
| `text-slate-500` | `var(--muted)`（色阶：`--text` / `--text-soft` / `--muted` / `--muted-dim`） |

**新代码一律用 token，不要写死 `#fff` / `rgba(59,110,246,…)`**。上一轮就是因为
38 处写死蓝色，7 套主题一切就"蓝里蓝气"（见 [UI-REFACTOR-PLAN.md](UI-REFACTOR-PLAN.md) §2）。

---

## 6. 硬约束（违反会出事）

1. **`agent\` 目录只读**，一个字节都不能改。
2. **`app\tests` 807/807、`exit 0` 是验收线**，改完必须跑：
   ```powershell
   $env:QQBOT_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
   cd D:\Veyra\app
   & 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'
   ```
   本次是纯 CSS，理论上不影响用例；但**仍然要跑**，证明你没误伤。
3. **改哪个前端文件就 bump 那个 `?v=`**（`chat.html` 第 4、102–104 行）：
   `app.css?v=97` → `?v=98`，`app.js` 没改就别动。不 bump 会看到旧样式。
4. **HTML/JS/CSS 不要用 PowerShell 改**（`$` 会被插值吞掉），用编辑工具。
5. **`.panel label` 是全局面板里 `flex-direction:column` 的**（`app.css` L1254，优先级 0-1-1）。
   任何要横排的 `<label>` 都得写 `.panel .xxx`（0-2-0），否则**静默失效**——
   2026-11-26 游戏卡开关变竖排就是这个坑。
6. **CSS 的顺序规则（有测试盯着，见 `app/tests/test_css_order.py`）**：
   - 媒体块（`@media (max-width: …)`）里的声明，**后面不许再有无条件声明把它盖掉**——
     新值要么写进基础规则（媒体块之前），要么套 `@media (min-width: …)`。
   - 同一属性出现在多个媒体块时，**窄的写在后面**。
   - 违反这两条，`test_css_order` 会直接失败并指出行号。
     2026-11-26 手机端「很挤」就是第一条：第 17 段追加在末尾，把手机内边距全盖了。
7. **不要动**：`agent\`、`app\server\`、`pet.html/pet.css/pet.js`、`app.css.bak-*`、
   `PROVIDER_META`（`app.js` L1621，服务商品牌色，不是主题色）。
8. 沙箱（DSH 工具）写不进 `.preview` / `.testtmp` / `data\`；要写这些地方走 MCP 的 PowerShell。
9. 截图放 `.preview\`（gitignore，不进仓库），贴到对话里。

---

## 7. 验收清单

- [ ] `807/807` 通过、`exit 0`
- [ ] **7 套主题 × 亮/暗 = 14 张截图**（至少覆盖：对话页 + 改动过的面板）
- [ ] **手机 412px** 一张：表单单列、顶栏不竖排、侧栏不挤成图标错位
- [ ] 深色模式下：卡片与背景有明度差、输入框 focus 环**存在**、主题预览不刺眼
- [ ] 连续多条回复：只有第一条有头像，其余气泡左边缘对齐
- [ ] 切到任意面板：顶栏只剩头像/名字/模式胶囊
- [ ] `git status` 里没有 `.preview`、没有临时探针页

### 想不点鼠标就量尺寸？用探针页

headless Chrome 跑真 `app.css` + 真 DOM 结构，比反复截图快：

```powershell
# 放一个 app\web\static\__probe.html（用完删掉，别提交），用 <link href="/static/app.css">，
# 里面复刻目标 DOM，脚本里 getComputedStyle 打出来，再：
& 'C:\Program Files\Google\Chrome\Application\chrome.exe' --headless=new --disable-gpu `
  --window-size=412,900 --virtual-time-budget=3000 --dump-dom `
  --user-data-dir="$env:TEMP\probe" http://127.0.0.1:8765/static/__probe.html
```

⚠️ **headless Chrome 窗口最小约 500px**：要量 412 手机宽度，得把 `body` 自己钉成
`width:412px`，否则实际按 512 排版、截图只截左边 412，看着像"右边被裁掉"（2026-11-26 踩过）。

---

## 8. 建议的提交切分

一次一批，每批一个 commit，信息写清"改了什么 / 怎么验的"：

| 批次 | 内容 | 文件 |
|---|---|---|
| A | 设置类面板限宽 + 卡片质感（含深色） | `app.css`、`chat.html`（bump） |
| B | 顶栏按钮收纳 + 侧栏 active/分割线 | `app.css`、`chat.html`（bump） |
| C | 对话头像合并 + 气泡内边距行高 + 输入框环 | `app.css`、`chat.html`（bump） |
| D | 外观页深色预览（**先复现**，可能不需要改） | `app.css`（如需要） |

---

## 9. 改完请回报

1. 改动文件清单（含 `?v=` 新值）
2. 每条需求：改了哪个选择器 / 行号，为什么这么改
3. 截图路径 + `807/807` 结果
4. 有没有发现"需求和现状冲突"的地方（比如这次限宽和上一轮的"左对齐"决定冲突，
   按本次需求为准，但要在回报里写明）
