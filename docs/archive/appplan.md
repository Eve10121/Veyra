# MineAgent（人格A）对标 Coopanion 制作规划与实施方案（appplan.md）

> ⚠️ **历史文档**：这是 2026-10 阶段的规划稿，文中 `524/524` 是**当时的**用例数。
> 现行验收线只有一处：`docs\NEW-SESSION-PROMPT.md` 铁律 2（当前数量以那里为准，
> 别照这里的数字跑）。文中程序名（MineAgent / dsa-webview.exe）也已过期。

> **给执行本规划的下一个会话（Agent）的开场指令**：
> 1. 动手前先读 `HANDOFF-2026-10-25.md`（权限/托盘/TTS 现状）和 `docs/ARCHITECTURE.md`（L0~L5 分层契约）。
> 2. **四条铁律**：
>    - **不动 `agent\` 内核，不改 `app\tests\`，每次改动后必须跑 `524/524` 测试全绿**。
>    - **`D:\qqpet` 只读**，一个字节不许写。
>    - **零外部构建链**：坚持 Python 3.12 标准库 + Windows 自带 `csc.exe`（.NET Framework 4.x + WebView2）+ 零构建原生 JS/CSS。不引入 Node/Electron/npm/pip 新包。
>    - **注意文件完整性标签（极重要）**：`D:\Veyra` 目录带有 `(OI)(CI)Low` 标签，任何新编译生成的 `.exe`（如重编 `dsa-webview.exe` 或新增 `dsa-pet.exe`）都会继承 Low 标签，导致 `Shell_NotifyIcon` 报 `err=5`（托盘消失）或写不进 `%TEMP%`。重编 `.exe` 后必须提示用户在管理员终端对 `.exe` 重新打 `icacls <exe> /setintegritylevel Medium`，或者复用现有 `dsa-webview.exe` 文件名覆盖/重命名。

---

## 一、现状与差距总览（为什么要做这些）

经过与 **Pal-AI-Lab/Coopanion**（1.6k stars，基于 Cortico 的桌面 AI 桌宠）源码级比对，当前工作区 **MineAgent（人格A）** 的现状如下：

### 1.1 已经对齐甚至领先的部分（无需重造）
* **大脑与记忆内核（平齐）**：`agent\` 内核 + 多会话切换 + 会话摘要 + `facts` + `notes` 长期笔记扩展 + `data\versions\` SHA256 内容寻址快照与一键回滚。
* **闹钟与提醒（平齐）**：`data\extensions\reminder` 已支持「X 分钟后」和「每天/工作日/每周 HH:MM」定点闹钟，且支持关窗期间错过补发。
* **用量与计费（平齐）**：`app\services\usage.py` + `data\config\prices.json` 峰谷计费与 7 天图表。
* **语音朗读 TTS（大幅领先）**：`app\services\tts.py` 已接通本地 **GPT-SoVITS v4 LoRA（示例角色_ZH）** 真人音色克隆（带自动拉起兜底、峰值归一化、SHA256 缓存），远强于 Coopanion 的音节拼读声。
* **本地语音识别 ASR（底座已通）**：`app\web\static\voice.js` 已通过 `runtime\asr\`（`transformers.js` + `whisper-small` ONNX/WASM）实现纯本地离线语音转文字。

### 1.2 核心差距（按优先级排列的 4 大工程块）

| 编号 | 差距模块 | Coopanion 做到什么样 | MineAgent 当前状态 | 目标方案概述 |
| :--- | :--- | :--- | :--- | :--- |
| **P1** | **全局热键 + 随手语音/打字 + 厂商预设** | 任何窗口双击并按住 `LeftAlt` 直接跟桌宠说话（松手直发），双击 `LeftCtrl` 唤出打字框；内置 13 家模型服务商预设。 | 必须切到主窗口前台点「语音」按钮，转写后只填进输入框还需点发送；「开始」页需手填 URL 和模型名。 | Python `ctypes` 轮询全局按键 → SSE 推给前端直接开麦/直发；「开始」页加主流厂商预设字典。 |
| **P2** | **桌宠透明窗（`/pet`）+ 状态气泡 + 触摸互动** | 独立透明置顶窗口守在屏幕底边，只点中身体/气泡才收鼠标，其余点击穿透；头顶冒对话气泡、状态图标气泡（在想/在搜/在看）；可戳、摸头、拎起甩出。 | 只有传统矩形聊天/设置窗口（`chat.html`），立绘 `assets/figure.webp` 只是静态头像。 | `host.cs` 增加 `--pet` 无边框透明穿透模式 + 新增 `/pet` 桌宠舞台页（立绘呼吸/走动/表情切换 + 气泡 + 联动示例角色语音）。 |
| **P3** | **具身工具扩展（`desktop_pet`）** | 模型拥有 `pet_say`（含行内 `<动作>`）、`pet_ask`（选项气泡）、`pet_move_to`、`pet_act`、`pet_set`、`pet_quiet` 工具。 | 模型不知道自己有桌面身体，只能发文字和 16 种表情包标签。 | 新增 `data\extensions\desktop_pet\` 扩展，通过 SSE 驱动 `/pet` 页面做动作、走位、弹选项气泡、自己改人设/外观。 |
| **P4** | **PC 电脑操作（`pc_cua` 扩展）** | `pet_cua_*` 11 个工具（截屏、局部放大、点击、拖拽、滚轮、Unicode 打字、快捷键、列窗口、切焦点）+ 4 档权限询问 + **人一动键鼠立刻停手让位**。 | 只有操控 Android 模拟器的工具（`qqbot/android/`），不能看 PC 屏幕也不能操作 PC 键鼠。 | 用纯 Python `ctypes`（`user32` / `gdi32`）编写 `app\services\cua_win32.py` + `data\extensions\pc_cua\`，完整复刻安全权限与 `GetLastInputInfo` 让位机制。 |

---

## 二、分阶段详细实现指南（供新会话按步执行）

> 每个阶段（Phase）内部拆分为可独立提交的小步（Step）。**每完成一个 Step，必须跑通 `524/524` 测试**。

---

### Phase 1：全局热键、随手语音直发与模型厂商预设

**目标**：不改窗口形态，先实现「在任何软件里按键就能直接跟人格A说话并听到示例角色语音回复」，以及「开始页一键选模型厂商」。

#### Step 1.1：主流模型服务商预设表（后端 + 前端开始页）
1. **后端 `app\config_overlay.py`**：
   * 新增常量 `PROVIDERS: list[dict]`，包含常用服务商预设：
     * `deepseek`: `https://api.deepseek.com/v1`，推荐模型 `["deepseek-chat", "deepseek-reasoner"]`
     * `qwen`（通义千问）: `https://dashscope.aliyuncs.com/compatible-mode/v1`，模型 `["qwen-plus", "qwen-max", "qwen-turbo"]`
     * `kimi`（月之暗面）: `https://api.moonshot.cn/v1`，模型 `["kimi-k2-0711-preview", "moonshot-v1-auto"]`
     * `glm`（智谱）: `https://open.bigmodel.cn/api/paas/v4`，模型 `["glm-4.5", "glm-4-plus", "glm-4-flash"]`
     * `doubao`（豆包）: `https://ark.cn-beijing.volces.com/api/v3`，模型 `["doubao-seed-1-6-250615"]`
     * `minimax`: `https://api.minimaxi.com/v1`，模型 `["MiniMax-M1", "abab6.5s-chat"]`
     * `stepfun`（阶跃星辰）: `https://api.stepfun.com/v1`，模型 `["step-2-mini", "step-1-8k"]`
     * `openrouter`: `https://openrouter.ai/api/v1`，模型 `["deepseek/deepseek-chat", "anthropic/claude-sonnet-4"]`
     * `openai`: `https://api.openai.com/v1`，模型 `["gpt-4o", "gpt-4.1"]`
     * `custom`: 自定义兼容接口
   * 在 `app\server\routes_config.py` 的 `GET /api/config` 返回体中附带 `"providers": PROVIDERS`。
2. **前端 `app\web\static\app.js`（`renderStartPanel`）**：
   * 在「开始」面板顶部增加「服务商预设」下拉/胶囊按钮组。点击某一家时，自动填入对应的 `base_url` 并提供推荐 `model` 下拉提示（保留手动修改能力）。

#### Step 1.2：全局热键监听服务（纯 Python `ctypes`，零依赖）
1. **配置项扩展 `app\services\ui_prefs.py`**：
   * 在 `DEFAULTS` 中增加语音与快捷键偏好：
     ```python
     "voice_mode": "hold",          # hold(按住说) | toggle(按一下开关)
     "voice_auto_send": True,       # 识别出文字后是否直接发送（不需再点发送按钮）
     "talk_hotkey": "LeftAlt*2",    # 全局说话键：LeftAlt*2 / F8 / Ctrl+Space / off
     "type_hotkey": "LeftCtrl*2",   # 全局唤出打字键：LeftCtrl*2 / Alt+Space / off
     ```
2. **新增 `app\services\hotkey.py`**：
   * 使用 Windows 原生 `ctypes.windll.user32.GetAsyncKeyState` 在后台守护线程中每 `50ms` 轮询一次（只在 `sys.platform == "win32"` 启用，非 Windows 静默跳过）。
   * 支持解析单键（如 `F8`, `VK_F8=0x77`）、组合键（`Ctrl+Space`）以及连按按住语法（`LeftAlt*2`：第一下按放 ≤300ms，间隔 ≤400ms，第二下按住触发 `talk_down`，松开触发 `talk_up`；`LeftCtrl*2`：快速双击触发 `type_open`）。
   * 触发时通过 `bridge.emit({"type": "hotkey", "action": "talk_ready" | "talk_down" | "talk_up" | "type_open"})` 广播给前端页面；若是 `type_open`，同时在服务端调用 `host_webview.focus_window` 把窗口喚到前台并聚焦输入框。
3. **接入 `app\chat_web.py`**：
   * 在 `Bridge.__init__` 中启动 `HotkeyMonitor(self)`，在 `Bridge.shutdown` 中停止。

#### Step 1.3：前端随手语音直发与收音状态条
1. **前端 `app\web\static\app.js` & `voice.js`**：
   * 监听 SSE 的 `hotkey` 事件：
     * 收到 `talk_down`：即使窗口在后台，立即调用 `MineAgentVoice.start()` 开始收音，并在页面底部弹出明显的「正在倾听…（松开热键发送 / 点此取消）」浮动状态条。
     * 收到 `talk_up`：调用 `MineAgentVoice.stop()`，拿到识别文本后，若 `voice_auto_send == true` 且文本非空，**直接调用发送逻辑提交对话**（无需用户再切回窗口点发送），配合已有的 `tts.mode = "auto"`，实现全程免切窗语音对聊。
     * 收到 `type_open`：自动聚焦 `#input` 文本框并全选或移至末尾。
   * 在「语音输入」面板上半部分增加：`收音方式（按住说 / 按一下开关）`、`识别后直接发送`、`全局说话热键`、`全局打字热键` 四个设置项。

---

### Phase 2：桌宠透明窗（`/pet`）、状态气泡与触摸互动

**目标**：让人格A以透明无边框桌宠形态常驻屏幕右下角/底边，有呼吸和走动，头顶冒对话气泡和工作状态气泡，能戳、能摸头、能拎起来拖走。

#### Step 2.1：C# WebView2 宿主增加 `--pet` 透明穿透模式
1. **修改 `tools\webview-host\host.cs`**（保持单 `dsa-webview.exe` 二进制，通过命令行参数区分主控制台窗口与桌宠窗口，避免维护两套工程）：
   * 新增命令行参数 `--pet`：
     * 窗口样式：`form.FormBorderStyle = FormBorderStyle.None;`、`form.TopMost = true;`、`form.ShowInTaskbar = false;`。
     * 窗口尺寸与位置：覆盖当前主显示器的工作区（`Screen.PrimaryScreen.WorkingArea`），或固定为屏幕底边一条宽幅透明舞台（推荐全工作区透明舞台，这样人格A可以在屏幕底边任意横向走动，拎起时也能满屏飞）。
     * **WebView2 全透明**：`web.DefaultBackgroundColor = Color.Transparent;`（`Color.FromArgb(0, 0, 0, 0)`）。
     * **Win32 鼠标点击穿透（核心机制）**：
       * P/Invoke 引入 `GetWindowLong` / `SetWindowLong`（`GWL_EXSTYLE = -20`，`WS_EX_LAYERED = 0x80000`，`WS_EX_TRANSPARENT = 0x20`）和 `GetCursorPos`。
       * 页面通过 `window.chrome.webview.postMessage`（或标题/本地轻量接口）向宿主汇报当前可交互区域的矩形列表 `hitRects`（鱼身体 `rect` + 气泡 `rect` + 悬停按钮/右键菜单 `rect`）。
       * 宿主用一个 `80ms` 的 `System.Windows.Forms.Timer` 读取当前鼠标屏幕坐标 `(cx, cy)`：
         * 若 `(cx, cy)` 落在任一 `hitRect` 内 → 移除 `WS_EX_TRANSPARENT`（窗口接收点击、悬停、拖拽）；
         * 若不在任何 `hitRect` 内 → 加上 `WS_EX_TRANSPARENT`（鼠标完全穿透到后面的桌面或软件，绝不挡用户干活）。
2. **重要提醒（编译与权限）**：
   * 修改 `host.cs` 后跑 `tools\webview-host\build.ps1`。
   * **必须提醒用户**在管理员 PowerShell 运行 `icacls "D:\Veyra\runtime\webview\dsa-webview.exe" /setintegritylevel Medium`，并检查 `webview-host.log` 中 `probe NIM_ADD ok=True`。

#### Step 2.2：桌宠前端页面 `/pet`（舞台、身体、对话气泡、状态气泡）
1. **路由注册 `app\server\routes_chat.py`**：
   * 新增 `GET /pet` → 返回 `app\web\pet.html`。
   * 新增 `POST /api/pet/open-console` → 调用 `host_webview.focus_window` 打开或置前主设置窗口。
2. **新增 `app\web\pet.html` + `app\web\static\pet.css` + `app\web\static\pet.js`**：
   * **身体渲染（第一阶段用立绘+表情包，立即可用）**：
     * 默认加载 `/avatar.png`（即 `assets/figure.webp`）作为人格A身体，站在屏幕底边（`bottom: 0`）。
     * CSS/Canvas 实现流畅的**待机呼吸缩放**、**走动时的轻快颠簸与左右翻转**、**说话时的张嘴/晃动反馈**、**倾听时的歪头动画**。
     * 当回复带有 `sticker`（16 个表情标签之一）或动作指令时，身体旁或面部切换对应表情动图。
     * 随机漫步（Roam）：每隔一段空闲时间，沿屏幕底边慢走一小段（可在「习惯」页调节走动频率：常走 / 偶尔 / 站定）。
   * **头顶状态气泡（对标 Coopanion 的 `statusBubble`）**：
     * 监听 `/api/events` 的 SSE 流：
       * `{"type": "status", "state": "thinking"}`（持续 >0.5s）→ 头顶冒小气泡：`💭 在想…`（三点起伏动画）
       * `{"type": "tool", "name": "web_search"}` → `🔍 在搜…`
       * `{"type": "tool", "name": "fetch_page"}` → `📄 在看网页…`
       * `{"type": "tool", "name": "search_memory" | "note_*"}` → `📖 在翻记忆…`
       * `{"type": "tool", "name": "add_reminder" | "add_alarm"}` → `⏰ 在定闹钟…`
       * `{"type": "tool", "name": "pc_*"}` → `🖱️ 在操作电脑…`
     * 状态气泡全程点击穿透；一旦有正式回复气泡（`reply`）到达，状态气泡立即让位。
   * **头顶对话气泡与语音同步**：
     * 收到 `reply` 事件时，在头顶弹出圆角带尖角的漫画气泡，按打字机速度（约 20 字/秒）逐字打出，并自动调用 `/api/tts` 播放示例角色语音；语音播放完毕或文字读完后停留数秒淡出。
     * 用户刚才说的那句话（语音转写或迷你框打字），在鱼侧面显示为小号虚线气泡，回答结束后淡出。
   * **悬停小按钮与右键圆钮菜单**：
     * 鼠标停在人格A身上时，身旁浮出两个小圆钮：`💬 打字`（点开鱼身旁的迷你打字框）、`🎤 语音`（点一下开/关收音）。
     * 右键人格A弹出紧凑的 2×3 菜单：`💬 打字`、`🎤 语音`、`🔇 静音/开声`、`🚶 走动/站定`、`⚙️ 打开设置`、`🙈 隐藏桌宠`。

#### Step 2.3：触摸互动（戳、摸头、拎起甩出）与事件防抖合成
1. **前端手势识别（`pet.js`）**：
   * **戳一戳（`poke`）**：单击身体（位移 <5px）→ 播放弹跳惊吓动画。
   * **摸摸头（`pet`）**：鼠标在身体上半部来回水平划动 ≥3 次 → 冒小爱心 + 眯眼享受动画。
   * **拎起与甩出（`drag` / `throw`）**：按住身体拖动 → 身体悬空晃荡跟着鼠标走；松手时根据最后 100ms 的速度矢量做重力抛物线落回屏幕底边（速度过快落地时触发短暂「摔晕转圈」动画）。
2. **2.5 秒防抖合并投递**：
   * 同一类互动在 `2.5 秒` 内连续发生时合并计数，合成为一条文本刺激调用 `POST /api/send`：
     * 例如：`（互动）主人刚戳了你 3 下` 或 `（互动）主人温柔地摸了摸你的头`。
   * 在「习惯」页提供 `互动回应模式` 开关：`只戳唤醒（默认）` / `全部唤醒` / `仅做动作不发消息（省 token）`。

---

### Phase 3：具身工具扩展（`desktop_pet`）—— 让人格A自己控制身体

**目标**：不动 `agent\` 内核，利用现有的 `data\extensions\` 机制，给人格A装上控制自己身体的工具。

#### Step 3.1：新建 `data\extensions\desktop_pet\` 扩展
1. **目录结构**：
   * `data\extensions\desktop_pet\manifest.json`
   * `data\extensions\desktop_pet\pet_tools.py`
2. **工具定义（`manifest.json`）**：
   * `pet_move_to(target)`：走到屏幕指定位置（`left` 左边 / `center` 中间 / `right` 右边 / `cursor` 鼠标旁边）。执行时通过 `ctx._bridge.emit({"type": "pet_cmd", "cmd": "move_to", "target": target})` 通知桌宠页走过去。
   * `pet_act(action)`：做一个持续动作或表情（`sit` 坐下 / `sleep` 趴着睡觉 / `happy` 开心转圈 / `shy` 害羞 / `angry` 生气鼓腮 / `stand` 恢复站立）。
   * `pet_ask(question, option1, option2, option3)`：在桌宠头顶弹出一个带 2~3 个按钮的提问气泡（同时支持键盘按 `1`/`2`/`3` 秒选），用户点击后作为下一轮回复送达。
   * `pet_quiet(minutes)`：临时安静模式（关闭主动开口、停止走动、静音 `minutes` 分钟，到点自动恢复）。
   * `pet_set(field, value)`：当主人在对话里和她商量改称呼、改说话习惯或走动频率时，她可以自己调用该工具修改配置或追加人设备注。
3. **`envPrompt` 注入**：
   * 在 `manifest.json` 的 `envPrompt` 中写明：「你在桌面底边有一个桌宠身体。主人让你走过来、去角落、坐下、睡觉，或者你想用肢体动作表达情绪时，可调用 `pet_move_to` / `pet_act`；需要给主人几个明确选项做决定时调用 `pet_ask`；主人说要专心工作别打扰时调用 `pet_quiet`。」

---

### Phase 4：PC 电脑操作扩展（`pc_cua` / Computer Use）

**目标**：对标 Coopanion 的 `src/cua/`，让人格A能看懂你的 Windows 电脑屏幕、帮你点按钮、滚页面、打字、切窗口，并且**绝对安全、人一动鼠标立刻停手**。

#### Step 4.1：纯标准库 Win32 屏幕与键鼠引擎 `app\services\cua_win32.py`
使用 Python 标准库 `ctypes` 直接调用 `user32.dll` 和 `gdi32.dll`，不装任何第三方包：
1. **屏幕感知**：
   * `screenshot(max_width=1280, max_height=800)`：用 `GetDC(0)` + `CreateCompatibleBitmap` + `BitBlt`（含 `CAPTUREBLT`）截取主显示器画面，在当前光标位置画一个醒目的红圈准星，转为 PNG/JPEG 字节流，并记下缩放比例 `(scale_x, scale_y)`。
   * `zoom(x, y, w, h)`：按原始物理像素裁剪最近一次截图的局部区域（供模型看清小字），不缩放直出。
   * `list_windows()`：`EnumWindows` + `IsWindowVisible` + `GetWindowTextW` 列出当前可见顶层窗口的标题、矩形坐标与是否为前台窗口（`GetForegroundWindow`）。
2. **键鼠注入**：
   * `click(x, y, button="left", clicks=1)`：将截图坐标按 `(scale_x, scale_y)` 换算回屏幕物理像素，`SetCursorPos` + `mouse_event` / `SendInput` 执行左/右/中键单双击。
   * `move(x, y)` / `drag(x1, y1, x2, y2)` / `scroll(x, y, down=3)`。
   * `type_text(text)`：使用 `SendInput` 的 `KEYEVENTF_UNICODE` 逐字符发送（每次最多 16 个字符一段），不受当前中文/英文输入法状态影响；`\n` 自动转回车。
   * `press_keys(keys)`：解析 `"ctrl+s"`、`"alt+tab"`、`"enter"` 等按键序列并发送。
   * `focus_window(title_part)`：按标题子串匹配窗口，`ShowWindow(SW_RESTORE)` + `SetForegroundWindow` 切到前台。

#### Step 4.2：安全闸门与「使用者动键鼠立即让位」机制（核心安全线）
在 `cua_win32.py` 中实现与 Coopanion 完全一致的三道安全防线：
1. **使用者空闲检测（Yield to User）**：
   * 调用 `user32.GetLastInputInfo` 获取系统最后一次键鼠输入时间戳。
   * 引擎记录自己最后一次注入键鼠的时间戳 `last_injected_tick` 和最后放下的鼠标坐标 `last_cursor_pos`。
   * **判定规则**：若系统最后输入晚于 `last_injected_tick`，或当前鼠标位置偏离 `last_cursor_pos` 超过 5px，且距离现在不足 `2.0 秒`（`user_idle_seconds = 2.0`），说明**主人正在动鼠标或键盘**！
   * 此时引擎最多等待 `10 秒`；若主人仍在操作，或者在 `type_text` 分段打字途中检测到主人动了键鼠，**立即中止本次操作**，向模型返回 `"已停手：检测到主人正在使用鼠标/键盘，操作已让位"`。
2. **四档授权模式（存 `data\config\ui.json` 的 `cua_permission`）**：
   * `off`（默认关闭）：不暴露 CUA 工具。
   * `ask-each-turn`：每轮第一次看屏或操作前弹窗/弹气泡询问。
   * `ask-once`（开启后的默认档）：截图和列窗口不问；**第一次动鼠标键盘前在页面/桌宠气泡弹出确认「允许人格A操作鼠标键盘吗？（同意后 30 分钟内有效）」**。
   * `never-ask`：直接操作。
3. **高危命令强制拦截**：
   * 无论处于哪一档，只要检测到当前前台窗口是终端（`cmd.exe`、`powershell.exe`、`pwsh.exe`、`WindowsTerminal.exe`）且要执行 `type_text` / `press_keys`，或者按键中包含 `win+r`，**必须单独弹出一次确认**，绝不静默在命令行里敲命令。

#### Step 4.3：封装为 `data\extensions\pc_cua\` 扩展并在「习惯」页加总开关
1. **扩展工具视觉回传支持（`app\ext_tools.py` 小幅增强）**：
   * 目前 `ExtToolRegistry.run`（`app\ext_tools.py:48`）固定返回 `(await tool.call(args), None, False)`。
   * 只需加 5 行兼容判断：若扩展工具返回的是 `(note, png_bytes, send_to_user)` 三元组，则原样透传给 `agent.py` 的 `_tool_loop`！这样 `agent\` 内核原本为 Android 截图写好的**「工具返回图片 → 自动切视觉模型看图理解」**链路就能 **100% 零修改直接复用到 PC 电脑操作上**！
2. **「习惯」面板增加「电脑操作（Computer Use）」卡片**：
   * 提供「允许人格A操作这台电脑」总开关（开启时弹出风险提示说明）与四档询问时机选择。

---

### Phase 5：人格A Live2D 式分件形象包、窗口攀爬与绿色打包（进阶打磨）

在 Phase 1~4 全部跑通并日常稳定使用后，按需推进以下三项视觉与分发升级：

1. **分件骨骼动画与换装页（`/dress`）**：
   * 参照 Coopanion `packages/cortico-world-desktop-pet/web/rig` 与 `figure.json`（`manifest: 2, api: 2`），在 `/pet` 中支持分件网格变形渲染，支持人格A多套配色与饰品切换，支持拖入 `.zip` 形象包到 `data\figures\`。
2. **桌面窗口顶边感知与攀爬（`ledges`）**：
   * 在 `cua_win32.py` 或 `host.cs` 中每 `0.7s` 计算一次当前桌面上可见窗口的顶边线段 `[{x0, x1, y}]` 传给 `/pet`，让人格A不仅能走屏幕底边，还能跳到你正在看的浏览器或编辑器窗口顶框上坐着。
3. **OBS 透明源（`/overlay`）与一键打包脚本（`tools\pack-release.ps1`）**：
   * 新增 `/overlay` 只读透明画面页，供 OBS 浏览器源直接采集桌宠与气泡。
   * 编写 `tools\pack-release.ps1`：打包便携版发布目录，自动剔除 `app\.env`、`data\config\secret.json`、`.testtmp`，并生成 `首次运行修复权限.bat`（自动给可执行文件打 `Medium` 完整性标签）。

---

## 三、给新会话的执行与验收 Checklist

新会话在开始写代码时，请按以下顺序推进并汇报：

1. **开场确认**：
   * 先跑一次基线测试确认 `524/524` 全绿：
     ```powershell
     Set-Location D:\Veyra\app
     $env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'
     & 'D:\Veyra\.python\python.exe' 'D:\Veyra\app\tests\run_tests.py'
     ```
   * 询问用户：「`appplan.md` 已就绪。我们现在是从 **Phase 1（全局热键 + 随手语音直发 + 厂商预设）** 开始，还是直接切入 **Phase 2（桌宠透明穿透窗 `/pet`）** 或 **Phase 4（PC 电脑操作 CUA）**？」
2. **每步验收标准**：
   * `524/524` 单元测试全过（0 失败）。
   * 新增的模块（如 `hotkey.py`、`cua_win32.py`、`desktop_pet` 扩展）配有独立的自测验证输出。
   * 跑一次 `tools\smoke-chat.py` 确认真实模型对话链路未受影响。
   * 若重编了 `dsa-webview.exe`，必须给出管理员终端恢复 `Medium` 完整性标签的命令，并验证 `webview-host.log` 的 `probe NIM_ADD ok=True`。
