# 交接：从这里继续（2026-10-27 深夜，Phase 3 完 / Phase 4 跑通）

> ⚠ **这张卡已经过期。最新起点卡是 [`HANDOFF-2026-10-29.md`](HANDOFF-2026-10-29.md)**
> （Phase 5：Live2D 真接进桌宠、形象可切换 + 预览、大小可调）。新对话先读那一份，
> 需要证据时再回本文件的 §12（Live2D 摸底）和 §13（接入细节）。

> 完整历史在 `HANDOFF-2026-10-25.md`，按节号查：
> §10–13 Phase 1 / 桌宠；§14 气泡字号根因；§15 滑块；§16 右键菜单；§17 双击 Ctrl；
> §18–19 置前后画面空白；§20 状态药丸 / 悬停按钮；§21 工具调用三连修；
> **§26 Phase 3 桌面身体**（26.1–26.13 逐轮实机）；**§27 Phase 4 PC 电脑操作**
> （27.1–27.21，**今晚 12 轮踩坑全在里面，动手前必读**）。
> 本文件是**起点卡**：现状、别踩的坑、怎么验。

---

## 0. 一句话现状

Phase 1（热键 + 语音）、Phase 2（桌宠）、Phase 3（桌面身体：走过去 / 做动作 / 弹选项 / 安静）
都完成并实机验过。**Phase 4（PC 电脑操作）今晚跑通了**：能看屏、开应用、开网址、站内搜索、
点击、打字、按键、切窗口，三道安全线（让位 / 四档授权 / 终端高危）都在。

最后一条实机验证（22:0x）：说「打开哔哩哔哩」→ `pc_open_url` 打开**首页**；
「在B站搜美食视频」→ `pc_search` 直接到搜索结果页。**这次对了。**

验收线：**524/524、exit 0**（每次改动后都跑过）；`agent\`、`app\tests\` **一个字节没动**。

---

## 1. 今晚新增的东西（都在 app 侧，`agent\` 只读）

### Phase 3：桌面身体（`data\extensions\desktop_pet\`）

| 文件 | 作用 |
|---|---|
| `app\chat_web.py` | `Bridge.publish_pet_cmd / pet_cmd_view / pet_act / pet_move_to / pet_ask / note_pet_answer / pet_quiet`；**命令队列**（一次轮询交一条） |
| `app\server\routes_chat.py` | `/api/pet/state` 加 3 个头（`X-Pet-Cmd` / `-Seq` / `-Arg`）、`/api/pet/answer`、`/api/pet/cmd`（手动验通道） |
| `tools\webview-host\petwindow.cs` | 命令执行、姿势（sit/sleep/happy/shy/angry）、走位（FlyBounds + 700ms 滑行）、提问卡；exe **75,264 字节**，已换、Medium |
| `app\agent_setup.py` | `enable_body_nudge()`：嘴上答应没调 pet_* 时补一句 |
| `app\chat_web.py` | `apply_body_fallback()`：补一句还不动，服务端替她做（只兜姿势/走位） |

### Phase 4：PC 电脑操作

| 文件 | 作用 |
|---|---|
| `app\services\cua_win32.py` | 引擎：截图（1024×640，光标画红圈）、zoom（1:1）、列窗口（带进程名）、open app、click/drag/scroll/type/keys、focus（三级抢前台）；**三道安全线** |
| `app\services\app_launcher.py` | 按名字开应用（Start Menu 132 个 .lnk + Store 别名表），**已经开着就切前台** |
| `app\services\web_sites.py` | 13 个站的首页 + 站内搜索模板（bilibili/百度/知乎/淘宝/GitHub/YouTube…） |
| `data\extensions\pc_cua\` | 12 个工具：`pc_look / pc_zoom / pc_open_app / pc_open_url / pc_search / pc_windows / pc_focus / pc_click / pc_drag / pc_scroll / pc_type / pc_keys` |
| `app\services\session_repair.py` | 认/剥工具标记、洗历史、`looks_like_sentence`、`action_summary` |
| `app\agent_setup.py` | 三层守卫（标记 → 电脑操作 → 身体动作），`build_agent` 里装配；`tool_rounds` 电脑操作时 6→12 |
| `app\web\static\app.js` | 「习惯」里的电脑操作卡片（总开关 + 四档 + 风险提示）+ `showCuaConfirm` 弹窗 |
| `app\server\routes_chat.py` | `POST /api/cua/confirm`（页面弹窗回执） |
| `app\services\ui_prefs.py` | `cua_permission` 四档（默认 **off**） |

---

## 2. 铁律（和以前一样，一条不少）

- **`app\tests` 524 个测试是验收线**，改动前后都跑，必须 524/524、`exit 0`；
  必须从 `app\` 跑（`cd D:\Veyra\app`，`$env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'`）。
- **`agent\` 只读，一个字节不许改**；改她行为只能走 app 侧包装 / 提示词 / 运行时改模块属性。
- **不要从你的会话启动 GUI**（报 1223）；让用户自己双击。**你可以**用 `/api/quit` 让她退出。
- 你的会话是 Low 完整性：`Get-CimInstance` / `tasklist` 被拒；**判端口一律 `Invoke-WebRequest`**；
  **`pwsh` 直连外网会 TLS 失败**，要查 GitHub 只能用 `web_fetch`（`raw.githubusercontent.com` 也不通，
  只有 `api.github.com` 通，内容是 base64）。
- 只看证据：日志、实测数字、对照实验。不说「应该可以」。
- 不改配置；非改不可就留还原命令（`data\config\*.json`）。
- 改 C# 只编到 `runtime\webview\dsa-webview-next.exe`，换正式文件和 icacls 打 Medium 是用户做；
  **绝不 `Remove-Item` + `Move-Item` 换 exe**；确认版本用哈希，别比字节数。

---

## 3. 今晚踩过的坑（**这些别再踩**，每条都有血）

### 3.1 方法论：别再用"词表"追模型的说法

我今晚为了"她只说不做"加过 5 轮词表（`先看一眼` → `已经开着` → `在B站` → `睡会` → `已经**在前面**了`…），
**每换一种说法就漏一次**。最后有用的两条是：

- **语义判据**：`cua_talks_desktop(回复)` = 她的回复里提到窗口/页面/浏览器/画面… 而这一轮没调 `pc_*`；
- **确定性工具**：开网站 `pc_open_url`、站内搜索 `pc_search`、开应用 `pc_open_app` —— 不让她猜坐标。

### 3.2 「工具调用写成正文」的真正来源：**内核轮数用满后的无工具收尾**

`agent\agent.py:418`：`tool_rounds` 用满后它会做一次**只给文字、不给工具**的调用。
她想继续动手却没工具，就把 `<｜…｜ calls><｜…｜ invoke name="pc_click">…` 当正文吐出来。
今晚 13 次泄漏**全在长任务末尾**。对策：电脑操作开着时 `tool_rounds` 6 → **12**；标记守卫再兜一层。

### 3.3 消毒器不能只判"有内容/长度"

- 剥完只剩一个词（`美食`）→ 屏幕上就一个词；
- 剥完只剩坐标（`464` / `29`）→ 屏幕上是两个数字；
- 剥完只剩 `enter`（5 个字母，长度检查放过）→ 屏幕上就一个 "enter"。
现在用 **`looks_like_sentence()`**（汉字 ≥4 / 字母 ≥8 / 或 ≥4 字母带空格 / 或句末标点且汉字 ≥2），
不合格一律换成 **`action_summary()`**：「（这轮做了：看屏 → 点击 → 打字。最后一句我没组织好…）」。

### 3.4 洗历史：**替换**，不要删除

删掉垃圾 assistant 轮会留下**连续两条 user**，模型会认为"这轮已经做过了"，于是只回一句「我先看一眼」。
占位话也必须中性：早先写「上一轮没成功，**我重来**」→ 模型会去补十分钟前的旧任务（只说"打开浏览器"，
它跑去做"搜美食"）。现在统一是「（上一条没执行成功，已作废，**不用再管**）」。

### 3.5 桌面任务必须**不进记忆**

`desktop_command(text)`（帮我/给我/你去/麻烦/替我 开头、含「打开」、或命中看/点/搜词表；**问句不算**）
为真 → 用 `desk:scratch` 会话并**每条先 `clear()`**。否则上一单没做完会一直拽着她
（20:57：只说"打开浏览器"，她跑去补"搜美食"，最后只吐一个"美食"）。

### 3.6 别指望她自己先看屏幕

`_tool_loop` 包装器在**调用内核之前**先 `ENGINE.screenshot()`，把图作为一条 user 消息塞进去。
一次约 100ms，换来"现在什么界面"永远来自真实像素。

### 3.7 其它硬教训

- **只看不动也算没做完**：最后一次 `pc_*` 是 `pc_look/pc_zoom/pc_windows` → 仍要补一句"看完就要动手"；
- **已经动过手就不重试**标记守卫，否则点击/打字会**重做一遍**；
- `pc_click` 要求 **30 秒内截过图**（先看再点）；
- 抢前台要**三级**：`SetForegroundWindow` → `AttachThreadInput` → **最小化再还原**（20:43 `ok=False`
  导致她另开了一个 Chrome）；
- 操作后等 **450ms** 再回（对方项目叫 `postActionWaitMs`），否则下一张截图是旧画面；
- 兜底顺序：**标记守卫 → 电脑操作兜底 → 身体动作兜底**，三层都幂等、外层带上内层标记；
- 会话列表里要**过滤 `desk:scratch`**，否则侧栏多一个空会话。

### 3.8 兜底别把"开好了再看一眼"当成"只看不动"（10-28 实机两次）
`pc_open_app` / `pc_open_url` / `pc_search` 是**一次调用就干完**的工具，它们返回的话里就写着
"用 pc_look 看一眼确认"。旧判据"最后一次是 look 就催"把这个正常收尾当成偷懒：
21:27:13 open_app 成功 → 21:27:26 look → 21:27:28 被催；22:04:15 open_url 成功（B站首页）→
22:04:19 look → 22:04:21 又被催，补话还让她去地址栏/点搜索框 —— 差点把刚打开好的页面弄乱。
现在这些工具**成功**后的 look 算确认，不催；失败/让位/没点头照旧催。详见 §8.2。

---

## 4. 环境事实（省得重新发现）

- 屏幕物理 2560×1600、逻辑 1707×1067（150%）；`Control.DeviceDpi` 恒 96，真实 DPI 问 `GetDpiForWindow`；
- 本会话（app 进程）是 **DPI-unaware**：`GetSystemMetrics` 给 1707×1067，和 `SetCursorPos` 同一坐标系
  → 截图坐标 ×1.67 才是物理像素，但点选只需按截图坐标换算，两者自洽；
- 托盘/语音子进程要求 `MineAgent.exe`、`.python\python*.exe`、`dsa-webview.exe` 是 **Medium**；
- 桌宠日志 `runtime\webview\webview-host-pet.log`（每次启动重写）；主日志 `data\logs\chat_web.log`；
- 会话文件 `data\memory\sessions\*.json`（`key` 字段才是会话名，文件名是哈希）。

---

## 5. 当前配置与数据状态

```
data\config\extensions.json  desktop_pet=true, pc_cua=true （其余不变）
data\config\ui.json          pet_enabled=true, cua_permission=ask-once, bubble_font=1.1
exe                          dsa-webview.exe = next = 75,264 字节（同哈希、Medium）
会话                          web:main 192 轮；desk:scratch 0 轮（桌面操控不进主会话）
备份                          sessions\*.json.bak-desktrim（今晚清理前）、*.bak-toolmark
```

---

## 6. 怎么验（不用起 GUI）

```powershell
cd D:\Veyra\app
$env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'
$env:PYTHONIOENCODING='utf-8'      # 必须：verify_cua.py 会 print '✓'，GBK 控制台直接 UnicodeEncodeError 假失败
& 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'        # 必须 524/524、exit 0

# Phase 4 的离线验收（全绿才动这块代码）
# 注意：verify_ext.py / agent-check.py 要在 app\ 下跑（.env 在 app\，否则 ConfigError: 缺少 DEEPSEEK_API_KEY）
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_cua.py'      # 引擎/PNG/让位/授权
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_ext.py'      # 12 工具/off 隐藏/闸门/确认两条路
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_open.py'     # 按名字开应用/窗口匹配
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_nudge2.py'   # 只说不做的兜底
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_markup.py'   # 标记残渣/洗历史
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_sites.py'    # 站点/URL 规则
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_yieldlog.py' # 让位必须留日志（10-28 加）
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_nudge_oneshot.py' # 兜底不误伤"开好了再看一眼"（10-28 加）
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-cua\verify_narrate.py'       # 边做边说：抄送/清洗/不串台（10-28 加）

# Phase 3 的
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-phase3\verify.py'
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-phase3\body-nudge.py'
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\.testtmp\pet-phase3\agent-check.py'
```

> 10-28 更正：原来那 9 个脚本按原样跑会挂 3 个 —— `verify_cua.py` 是 '✓' 撞 GBK（**测试逻辑本身没问题**），
> `verify_ext.py` / `agent-check.py` 在仓库根目录跑找不到 `app\.env`。加这两行环境就全绿，已实测。

日志判据（实机）：

| 想确认 | 看这一行 |
|---|---|
| 电脑操作开了 | `电脑操作已开：工具轮数 12` |
| 开局自动截图 | `桌面指令开局自动截图：1024x640（xxx ms）` |
| 兜底推了她一把 | `电脑操作：说要动手却没调 pc_ 工具…` / `看了一眼却没动手…` |
| 标记泄漏 | `模型把工具调用写成了正文（<｜…｜>），重试一次` |
| 重试还坏 | `回复里混进了工具标记，已改成动作摘要（不重试，免得重复操作）` |
| 让位生效 | `cua | 已停手：检测到主人正在使用鼠标/键盘，操作已让位（本次操作没有做）` |
| 桌面不走记忆 | `桌面操控：一次性上下文（不进对话记忆）` |

> 10-28 更正：让位这行以前**根本不在日志里** —— `YIELD_TEXT` 只作为工具结果回给模型，
> 所以 22:04 那次她嘴上说「你自己在动鼠标，那我就停手了」，日志一条都没有，事后没法证明。
> 现在 `_precheck` / 拖拽中途 / 打字中途三处都走 `_yield()`，必落一行 INFO；
> `verify_yieldlog.py` 就是锁这个的（6 条动手路径 + 不忙时不误报）。

---

## 7. 下一步（按优先级）

1. **实际用几天 Phase 4**，把"她卡住/乱点"的原话收下来 —— 现在改判据比改结构便宜；
2. **`toolResultPrune`**：对方项目（`mini-yifan/dsh-orb-cordis`）会剪掉旧的工具结果（含截图），
   我们做不到（图片在 `_tool_loop` 内部追加，`agent\` 只读）。**如果哪天 `agent\` 可改，这条最该补**；
3. **"边做边说"** —— ✅ 2026-10-28 做完（§9）。做法是在 app 侧包一层 LLM 代理抄 `chat_raw` 的文本，
   **没有改 `agent\`**；页面实时一行 + 回复里折叠「过程 · N 步」 + 日志 `过程：…`；
4. **Phase 5**：形象包（分帧图 `assets\pet\<pose>.webp`，同尺寸、同底边、带 alpha，缺图回退单图）
   + 绿色打包。用户已明确「等 Phase 5 一起做」；
5. 可选：跨 DPI 副屏（`per-monitor v2`）、甩出速度 clamp。

---

## 8. 2026-10-28 接手改动（判据/证据两处，都在 app 侧；**无 C#、无配置、exe 不用换**）

> 功能性的第三处（边做边说，Phase 4.5）单独写在 §9。

复查基线：524/524 + exit 0；`dsa-webview.exe` 与 `next` 同哈希
`7E9EB0CDC62DCE09A08A97DE2728A59ACD1C3D0F609C7D6013A1AE7CC8EA0D5F`、75,264 字节；
`agent\`、`app\tests\` 各 0 处改动；12 个离线脚本全绿。

### 8.1 让位要能落到日志（`app\services\cua_win32.py`，+14 行）

**问题（实测）**：`YIELD_TEXT` 只作为工具结果回给模型，`chat_web.log` 里**一行都没有**。
22:04:53 `工具：pc_drag` → 22:04:55 她回「你自己在动鼠标，那我就停手了」——
事后查日志没有任何让位记录，分不清是引擎让位还是她随口编的。§6 表却让人去 grep 一行不存在的日志。

**改法**：新增 `_yield(detail)`（`logger.info` 一行 + 返回 `YIELD_TEXT`），用在
`_precheck()`（move/click/drag/scroll/type/keys 的总闸）、拖拽中途、打字中途三处。
日志形如 `cua | 已停手：检测到主人正在使用鼠标/键盘，操作已让位（本次操作没有做）`。

**证据**：`.testtmp\pet-cua\verify_yieldlog.py` 8 项全绿 —— 6 条动手路径都返回让位话且各写 1 行日志；
主人不动时不写日志、`_precheck` 返回空串。

**还原**：删 `_yield` 方法；`return self._yield("本次操作没有做")` → `return YIELD_TEXT`；
`"error": self._yield("拖拽中途松手")` → `"error": YIELD_TEXT`；
`"error": self._yield(f"已输入 {typed} 个字符")` → `f"{YIELD_TEXT}（已输入 {typed} 个字符）"`。

### 8.2 兜底不再误伤"开好了再看一眼"（`app\agent_setup.py`，+18 行）

**问题（实机两次，都是正常收尾被当成偷懒）**：

| 时间 | 序列 | 结果 |
|---|---|---|
| 21:27:13 | `pc_open_app` 切前台 ok=True → 21:27:26 `pc_look` | 21:27:28 被催「看了一眼却没动手」 |
| 22:04:15 | `pc_open_url` 打开 B站首页 → 22:04:19 `pc_look` | 22:04:21 同样被催 |

补话（`_cua_continue_text`）是"去地址栏 / 点搜索框 / 换应用"—— 对着一个**已经打开正确的首页**
说这话，等于把她往"点进某个视频"上推。每次白烧一轮（prompt 8.0k/8.7k、约 1.5 秒）。

**改法**：`_CUA_ONE_SHOT = (pc_open_app, pc_open_url, pc_search)` —— 一次调用就把事做完的工具。
这些工具**成功**时（`_cua_looks_ok()` 判的是**我们自己工具返回的固定话**，不是模型的措辞），
跟在后面的 look 算确认，不补话。失败 / 让位 / 没点头 → 照旧补话；click/type/keys 之后只 look → 照旧补话
（21:09 那种"点错地方还在瞎点"仍会被推一把）。

**证据**：`.testtmp\pet-cua\verify_nudge_oneshot.py` 8 项全绿 —— 前 5 条是今晚真实序列（不该催），
后 3 条是必须仍然触发的（open_url 失败、click+type+keys 后只看、一个 pc_ 都没调）。

**还原**：删 `_CUA_ONE_SHOT` / `_CUA_FAILED_MARKS` / `_cua_looks_ok`；
把 `observing_only = (... and not done_upstream)` 换回
`observing_only = bool(pc_names) and pc_names[-1] in _CUA_LOOK_ONLY`；
`pc_calls` 那段换回原来的 `pc_names = [...]`。

### 8.3 交接卡自身两处错（已改，别再踩）

1. §6 的 9 个脚本按原样跑会挂 3 个：`verify_cua.py` 是 `print('✓')` 撞 GBK 控制台
   （`UnicodeEncodeError: 'gbk' codec can't encode character '\u2713'`，**逻辑没问题**）；
   `verify_ext.py` / `agent-check.py` 不在 `app\` 跑就找不到 `.env`（`ConfigError: 缺少 DEEPSEEK_API_KEY`）。
   现在 §6 开头加了 `PYTHONIOENCODING=utf-8` 和目录说明，实测 11/11 全绿。
2. §6 表里「让位生效」那行以前是**查不到的**（见 8.1），现在才真有。

### 8.4 还没做的（原地不动）

- Phase 5 形象包：`assets\pet\` **不存在，0 张分帧图**；而且现在的姿势
  （sit/sleep/happy/shy/angry）是 `petwindow.cs` 用缩放/倾斜/染色/头顶记号**画出来的**，
  换成分帧图要动 C# → 编 `dsa-webview-next.exe` → 你换。**等你出图（6 张，同尺寸/同底边/带 alpha）再动**。
- `toolResultPrune`：要改 `agent\`（图片在 `_tool_loop` 内部追加），仍然做不了。
- "边做边说"原本也卡在这条，**10-28 用 LLM 代理绕过去了**（见 §9）。
- 跨 DPI 副屏、甩出速度 clamp：没动。

### 8.5 停在这里（10-28 12:35，用户定：先实机用几天）

**基线是绿的**：524/524 + exit 0、12 个离线脚本全绿、exe 双份同哈希、`agent\` 与 `app\tests\` 0 改动。
下一次进来**先原样跑 §6**，对不上就先别动代码。

**用户这边**：纯 Python + 前端改动，**托盘退出 → 双击重开**才生效（页面刷新即可看到新的 app.js，静态文件是 `no-store`）。

**用几天要看的三个数**（以后改判据就看它们）：

1. `grep 已停手` 的行数 —— 以前是 0（它只在工具结果里），现在有行才算真让位；
2. `grep 看了一眼却没动手` —— 我预期**下降**（open/搜索成功后的确认图不再触发）。
   如果它还在 `pc_open_url` / `pc_open_app` / `pc_search` 之后出现，说明 `_cua_looks_ok` 认错了失败词；
3. `grep 过程：` —— 这是 §9 新加的"她每步的判断"，卡住的时候直接看她当时想干什么，比猜强。

**收原话的格式**（越具体越省我时间）：原话 + 大概时间点（或 `chat_web.log` 里那行）。
最好带上：她**停在哪一步**、屏幕上**当时是什么**、你本来想让她做什么。

---

## 9. Phase 4.5：边做边说（2026-10-28，已完成离线验收，待实机看一眼）

### 9.1 为什么能不改 `agent\` 就做到

内核 `agent\agent.py:311-318` 每一轮都是**先要一段 assistant 文本、再要工具调用**：

```python
message = await client.chat_raw(convo, ...)
last_text = str(message.get("content") or "").strip()   # ← "此时在B站首页，我去点搜索框"
calls = all_calls(message)
```

这段文本进了上下文、也决定了下一步，但**主人只看得到最后一轮**（`:375` 的 `return last_text`，
或轮数用满后 `:420` 那次纯文本收尾）。`agent\` 只读，改不了它 —— 但 `chat_raw` 是**注入进来的
client** 上的方法，所以可以在 app 侧包一层透明代理抄一份。这正是铁律允许的"运行时改模块属性"。

### 9.2 改了哪几个文件（全部 app 侧，**无 C#、无配置、不用换 exe**）

| 文件 | 改动 |
|---|---|
| `app\services\narration.py`（新增 116 行） | `NarratingLLM` 代理（只抄 `chat_raw`，`chat` 原样转发；`__getattr__` 转发 `last_usage`/`model`）；`clean()` 清洗；`note()` 抄送；sink 用 **ContextVar**（两个会话同时跑不串台） |
| `app\agent_setup.py` | `llm = narration.wrap(DeepSeekClient(settings))`（1 行） |
| `app\chat_web.py` | `_turn()` 里挂 sink：`emit({"type":"step","text":…})` + `logger.info("过程：%s")`；`reply` 事件多带 `steps` |
| `app\web\static\app.js` | SSE 加 `step`（复用 `showTyping(true, 文字)` 那一行）；`reply` 渲染折叠块「过程 · N 步」 |
| `app\web\static\app.css` | `.steps` / `.step` 样式（默认收起） |

### 9.3 两道清洗（不然会把脏东西播到屏幕上）

1. **工具标记一律丢**：中间轮也会吐 `<｜…｜ calls>`，`looks_like_tool_markup` 命中就不显示；
2. **太短的不算一步**：`looks_like_sentence` 之后再加一道 —— 汉字 ≥4 或字母 ≥12，
   否则 `好的。` 这种也会被抄成一行（`looks_like_sentence` 对"句末标点+2 汉字"是放行的，那是给最终回话用的）。
   行宽压到 80 字，一轮最多 12 步。

### 9.4 证据

```
verify_narrate.py：21 项全绿
  清洗 5 例（正常句 / "好的。" / 工具标记 / 多空格 / 短句）+ 截断 80 + 空白压缩 + None 不炸
  没挂 sink 不发 / 挂上只发一次 / 标记不发给 sink / sink 自己抛异常不冒泡
  代理：chat_raw 原样返回、chat 原样返回、只抄 chat_raw 不抄最终回答、last_usage 照旧转发、wrap 幂等
  并发：两个任务各挂各的 sink，甲只收到甲的、乙只收到乙的
524/524、exit 0（改完跑过）；12 个离线脚本全绿
```

### 9.5 顺带修的一处"验收脚本自己误报"

`verify_cua.py` 的「截图不是空白」原来只取 `pixels[0:30000]`（**顶部 7 行**）。
2026-10-28 13:0x 全屏播 B 站视频时顶部整条是黑边 → 801KB 的正常截图被判成"空白"。
改成上/中/下三段取样（真空白仍是 1 种颜色，正常桌面 230 种）。
**这不是本次改动引起的**：同一次运行里 `dbg_blank.py` 抓到的图就是 801KB、11 个窗口。

### 9.6 实机怎么看（你双击重开后）

1. 说「打开B站」→ 页面**正在输入那行**会跟着她的话变：
   `此时在桌面上，我应该先打开浏览器…` → `B 站已经打开，接下来搜点东西。`
2. 回复下面多一个 **`▸ 过程 · N 步`**，点开就是这一轮每一步的判断（默认收起）。
3. 日志里每步一行：`过程：此时在B站首页，我去点搜索框。`（直接 `grep 过程` 就能看她当时怎么想的）

**已知边界**：过程**不落历史**（刷新/切会话就没了，只在当场 + 日志）。要留就得改会话存储，
暂时没做 —— 先看看这个形状对不对，再决定要不要存。

**还原**：`git` 救不了（`chat_web.py`/`agent_setup.py` 本来就未提交）。要撤就
删 `app\services\narration.py`、把 `llm = narration.wrap(DeepSeekClient(settings))` 换回
`llm = DeepSeekClient(settings)`、删 `_turn()` 里 `steps/_step/narration_token` 那 14 行
和 `finally` 里那行、删 app.js 的 `step` 分支 + `steps` 渲染块、删 app.css 的 `.steps` 段。

---

## 10. 事故：双击 Ctrl 把 DSH 叫到前面（2026-10-28 13:0x，已修）

### 10.1 现场

用户在 DSH 里跟我说话，按 `Ctrl×2`（`type_hotkey`）想叫出输入框，结果 **DSH 自己被提到最前**。
`data\logs\chat_web.log` 记着热键确实触发了：

```
13:07:51 hotkey | 热键事件：type_open
13:09:25 hotkey | 热键事件：type_open     ← 这次之后她没起来
```

13:0x 的窗口列表（`get_window` 实测）：

| 进程 | 窗口类 | 标题 |
|---|---|---|
| `dsh next` | **`Chrome_WidgetWin_1`** | **你现在接手 MineAgent（桌面版叫「人格A」）— DeepSeek Harness** |
| `dsa-webview` | `WindowsForms10…` | 人格A · 本地对话 |

### 10.2 根因（不是这次改的代码）

`chat_web.window_titles()` 的候选是 `["人格A · 本地对话", "MineAgent"]`，
而 `window_host._match_titles()` 原来是：

- 标题 **子串**匹配（`item in title.lower()`）
- 只看窗口类前缀 `Chrome_WidgetWin`
- **不看进程**

DSH 是 Electron → 窗口类正好是 `Chrome_WidgetWin_1`；它的标题是**会话名**，而这次会话名
（用户的第一句话）里就有 "MineAgent" → 命中 → `_raise(hwnd)` 把 DSH 提到最前，
`focus_window()` 还因为"找到了"直接 `return True`，**再也不会去试 WebView2 那条路**。

`window_host.py` / `hotkey.py` 的 mtime 还是 **10/25 18:12**，这次一行没动过 ——
但我这边 DSH 窗口的标题是今天才带上 "MineAgent" 的，所以今天才炸。
（更险的是 `focus_window` 会把第二个匹配当"重复窗口" `WM_CLOSE` 掉，再晚一点可能关掉 DSH。）

### 10.3 修法（两处，都在 app 侧）

| 文件 | 改动 |
|---|---|
| `app\window_host.py` | 新增 `_is_ours()`（纯函数）：**标题前缀** + 窗口类 + **进程白名单**；`_process_name()` 用 `GetWindowThreadProcessId + OpenProcess + QueryFullProcessImageNameW`（HANDLE 必须声明 restype，否则 64 位下会被截断） |
| `app\chat_web.py` | `focus_window()` 改成**按候选顺序试**：先是「人设 · 本地对话」，泛的 "MineAgent" 排最后 |

进程白名单：Chrome 宿主 `chrome/msedge/brave/chromium.exe`；WebView2 宿主 `dsa-webview.exe`。
**进程读不出来（空串）时放行** —— 这道只是多一层防线，不能让它反过来把自家窗口认丢
（认丢的后果是双击又开一个新窗）。

### 10.4 证据

`.testtmp\pet-cua\verify_focus_match.py` 11 项全绿，其中三条是直接复现场景：

```
ok  现场那个 DSH 窗口（旧逻辑会认领）        认领=False 期望=False
ok  我们自己的主窗                          认领=True  期望=True
ok  我们的主窗但进程认不出来（放行）          认领=True  期望=True
ok  标题里只是提到 MineAgent 的其它 Chromium 窗口  认领=False 期望=False
ok  桌宠窗（别被主窗认领）                    认领=False 期望=False
+ 旧逻辑复算：EnumWindows 里仍能命中 DSH 那条标题（证明修的是真问题，不是猜的）
```

`524/524、exit 0`；13 个离线脚本全绿。

### 10.5 怎么验证（用户做，10 秒）

托盘退出 → 双击重开（纯 Python 改动，不用换 exe）→ 按 `Ctrl×2`：
窗口应该**跳到「人格A · 本地对话」**，DSH 不动。
如果还错，先看日志 `热键事件：type_open` 有没有，再看是不是又冒出一个新的同名窗口。
**2026-10-28 13:1x 用户实测：热键正常了。**

---

## 11. Phase 4.6：桌宠头顶输入条（2026-10-28，编好 next，**等换 exe**）

### 11.1 要解决的

「发命令给她必须打开 app 窗口，而 app 窗口挡住屏幕一多半」—— 要能在桌宠头上直接打字，
不把主窗叫出来。

### 11.2 为什么是**独立小窗**，不是画进分层窗

中文必须走系统输入法。分层窗是 `UpdateLayeredWindow` 贴的一张位图，里面没有真正的 Edit 控件 ——
自己用 GDI+ 画输入框只能收 `WM_CHAR`，**打不了中文**（IME 的组合串/候选框根本没地方接）。
所以做成一个独立的无边框 `Form` + 真 `TextBox`：拼音、候选、中文全由系统给。
代价是它是个独立 HWND，位置要跟着桌宠走。

### 11.3 改了哪几个文件

| 文件 | 改动 |
|---|---|
| `tools\webview-host\petwindow.cs` | 新增 `PetInputBar`（~230 行）：无边框圆角小窗 + TextBox + Enter/Esc + `POST /api/send`；`PetForm` 加 `_sendUrl`/`ShowInput()`/`ShowNote()`/`OnLocationChanged`（跟着走）/`OnVisibleChanged`；`ExecuteCommand` 加 `case "input"`；右键「打字」和悬停打字按钮改成**本地弹条**（不再叫主窗） |
| `tools\webview-host\host.cs` | 拼 `sendUrl = Origin + "/api/send?t=" + token` 传给桌宠 |
| `app\chat_web.py` | `PET_CMDS` 加 `"input"`；新增 `_focus_for_hotkey(action)` / `_pet_can_take_text()`：Ctrl×2 且桌宠开着 → 发 `input` 命令；否则老办法叫主窗 |
| `app\services\hotkey.py` | `focus_type` 改成带 `action` 参数（`talk_down` 仍然叫主窗，只有 `type_open` 走桌宠） |

### 11.4 抢前台这件事（不做的话"条子弹出来但打字进不去"）

热键是**别的窗口**收到输入之后我们才被唤醒的：我们不是前台进程、也没有"最后一次输入"，
Windows 的前台锁会直接拒绝 `SetForegroundWindow`，`Activate()` 在这条路上经常是空转。
所以 `PetInputBar.ForceForeground()` 用了和 `window_host._raise()` 同一招：
`AttachThreadInput(我的线程, 前台线程)` → `SetForegroundWindow` → 解绑。

### 11.5 交互

- `Ctrl×2`（`type_hotkey`）→ 头顶弹出输入条，**不叫主窗**
- 桌宠右键「打字」/ 悬停的打字按钮 → 同样弹条（本地开，不绕服务端）
- `Enter` 发送 → POST `/api/send`，成功就收起，她的回复照旧走气泡
- `Esc` 关掉；点到别处自动收起
- 发送失败（比如她正在忙，409）→ 输入条不关，头顶气泡显示「没发出去：…」
- 桌宠被拖动/走位时，输入条跟着走；桌宠收起时，输入条一起收

### 11.6 证据

```
csc 编译 exit 0
dsa-webview-next.exe  82,432 字节  2C2937A71032F116713FB0B84D0A1568605E92DFD83B1D83477E0A3D447A404B
dsa-webview.exe       81,920 字节  FC46E7…（用户已换过两版：744D82 跑通功能、FC46E7 修位置）

verify_pet_input_route.py  8 项全绿
  ok  桌宠在 → 发 input ['input'] / 不叫主窗 / 返回 True
  ok  pref 关 → 叫主窗
  ok  窗口没了 → 叫主窗
  ok  说话（Alt×2）→ 叫主窗，不弹输入条
  ok  发命令失败 → 仍然叫主窗（热键不会变成没反应）
  ok  读偏好崩了 → 不当桌宠
524/524、exit 0；14 个离线脚本全绿
```

### 11.6 实机第一轮反馈（13:45）："这输入条太靠上了" —— 两处都修了

桌宠日志给了硬数字（`webview-host-pet.log` 13:44:49）：

```
pet window ready 474x625 at 1043,891
bubble css ... area=315 (scale=1.50 fontMul=1.10)
```

| 问题 | 根因 | 改法 |
|---|---|---|
| 太靠上 | 原来用**窗口顶边**做锚（`Top = owner.Top - Height - 8`）。可 625 高的窗口里有 **315px 是气泡区**，鱼只占下面 310px —— 条子飘到气泡上面去了 | 锚点改成 **鱼顶**：`owner.Top + (Height - _fishHeight) - barH - 6`。按实测尺寸算，条子从屏幕 y=843 落到 **y=1142**（正好压在她头顶上方 6px 处；再用 WIC 探针量了 `figure.webp` 的 alpha 包围盒：顶上只有 27px 透明留白 = 1.3%，折算 4px，不用另补偏移） |
| 字太小 | 用 `new Font(..., 10.5f)` = **磅**，这台机器 DeviceDpi 恒 96 → 渲染成 14px；而她的气泡字是 **24px**（14.5 CSS × 1.5 × 1.1） | 和气泡统一成 **像素单位**：`new Font(..., 15*scale, GraphicsUnit.Pixel)` → 22px；条高 58、左右内边距 21、圆角 15，全部 ×1.5 |

条子实测尺寸：**474×58**（跟着桌宠窗口宽度走）。开条时日志会打 `input open (head top 315px, bar top 1142)`，位置不对可以直接从这行读。

### 11.6.1 第二轮反馈（14:0x）："刚好挡住那两个悬停按钮了"

悬停按钮的位置是算出来的（`LayoutButtons()`，和绘制共用同一份矩形）：

```
scale 1.50 → 按钮 size = round(34×1.5) = 51，gap = 18
y = area(315) - PillH(39) - max(2, PillGap/2=4) = 272   → 按钮占 272..323
鱼顶 = 625 - 310 = 315
```

按钮**比鱼顶还高 43px**（"紧贴鱼头"就是这么设计的），所以只按鱼顶贴必然盖住它们。
改成两个锚点取上：`anchor = min(鱼顶, 按钮顶) = 272`，条子底边离它 6px：

| | 屏幕 y |
|---|---|
| 条子 | **1099..1157**（原来 1142..1200） |
| 悬停按钮 | 1163..1214 |

留了 6px，刚好不挡。日志改成 `input open (anchor 272px, bar top 1099, bottom 1157)`，
下次要微调直接看这三个数，不用来回描述。

**14:24 用户实机确认：「现在刚刚好」。** 证据：

```
dsa-webview.exe = dsa-webview-next.exe = 82,432 字节 / 2C2937A7…（已换）
webview-host-pet.log  14:16:50  input open (anchor 272px, bar top 1099, bottom 1157)
```
位置和算出来的完全一致（预测 1099..1157）。

**还没在实机跑过的一条腿**：`Enter → POST /api/send`。判据是桌宠日志里出现
`input send: …` 再 `input sent`；只看到 `input open` 说明还没真的发过一次。
（`Ctrl×2 → input 命令` 这条 13:59 已经实测通过：`桌宠输入条：type_open → 命令 #3`。）

### 11.7 怎么换（这一步照旧）

**旧 exe 不认识 `input` 命令**（会在桌宠日志里写 `cmd ignored: input`），而新的 Python 侧
已经不再叫主窗了 —— 所以：

1. 托盘退出（桌宠进程也会退，文件才不锁）；
2. `dsa-webview-next.exe` → 覆盖 `dsa-webview.exe`，`icacls` 打 Medium（老规矩，**别 Remove+Move**）；
3. 双击 `MineAgent.exe` 启动。

验证两条日志（都只要一行）：

- 服务端 `data\logs\chat_web.log`：`桌宠输入条：type_open → 命令 #N`
- 桌宠 `runtime\webview\webview-host-pet.log`：`cmd #N input (no args)` + `input open`

**已知边界**：① 抢前台失败时（极少见）条子可见但键盘还在别的窗口，点一下条子即可；
② 只在主屏算位置（副屏没做，和 Phase 4 的已知限制一致）；③ 输入条**不吃历史**，发出去就是一条普通消息
（桌面指令仍走 `desk:scratch`）。

**还原**：`dsa-webview.exe` 换回旧哈希那份；`chat_web.py` 把 `_focus_for_hotkey` 的 `type_open`
分支删掉、`PET_CMDS` 去掉 `"input"`；`hotkey.py` 的 `self._focus_type(action)` 改回 `self._focus_type()`。

---

## 12. Phase 5 上半场：Live2D 模型接入（2026-10-28 深夜，**卡在透明验证**）

### 12.1 来源与授权

用户给的 `D:\qqpet\头像\示例模型\DS鼠控版`（VTube Studio 版）。**和现在桌宠的立绘是同一张画**：

```
D:\qqpet\头像\d279a1f2….png   3640×3764
assets\figure.webp            2013×2082（0.553 降采样）
归一化后 sha256 = 1CEBCEC0…  = figure.webp 逐字节一致
```

授权 **CC BY-NC-SA 4.0**：商用直播 √、自印物料 √、禁止盗用与出售；
模型 B站@氵六青（11272072），形象版权 @上善无形 & @ZipZipPin。
→ **绿色打包随包分发时**必须带 `assets\live2d\example_model\README-license.txt`（已写好）。

### 12.2 已做：搬进仓库 + 补清单（不需要 Cubism Editor）

| 项 | 结果 |
|---|---|
| 位置 | `assets\live2d\example_model\`（57 个文件 / **3.94 MB**） |
| 原模型的坑 | `model3.json` 里**只有** Moc/Textures/Physics/DisplayInfo —— VTube 靠 `按键表.txt` 自己找文件，标准 Cubism SDK 打开就是"零动作零表情" |
| 补了什么 | `FileReferences.Motions`（Idle=idle，Extra=另外 6 个）、`FileReferences.Expressions`（12 个情绪类）、`Groups.LipSync.Ids = ["ParamMouthOpenY"]`（原来是空的） |
| 保持原样 | `.moc3` / 贴图 / 动作 / 表情**一个字节没改** |

校验 `.testtmp\live2d\verify_model.py` 全绿：

```
引用文件 24 个全在 · 两张贴图都是 8 位 RGBA（2048² / 1024²）
moc3 v4（Cubism 4.2/5 导出，必须配 Web SDK 4.2+ 的 core）
要驱动的 13 个参数齐全 · EyeBlink/LipSync 组非空且参数都存在
7 个动作都能解析（idle 4s/89 曲线）· 12 个表情都能解析 · 247 个参数
```

### 12.3 姿势怎么映射（上半身模型，没有腿/鞋/裙摆）

部件表 100 个：`脖子/身体/衣服/手L/手R/尾巴翅膀` + `键盘桌/鼠标垫/桌布/蛋包饭/点菜板/手机`
—— 这是"桌面上半身"的 VTS 模型，所以 `sit/sleep` 没有对应美术。

| `pet_act` | 素材 |
|---|---|
| stand | `motions/idle`（4s 循环） |
| happy | 表达式 **开心兴奋** + `ParamBodyAngleY` 小跳 |
| shy | 表达式 **脸红** |
| angry | 表达式 **生气** |
| sleep | 表达式 **闭眼口水** + 呼吸变慢 + 整体下沉 ~8% |
| sit | 表达式 **呆呆眼** + 下沉 4%（用户没定，先这么写，改一行的事） |

### 12.4 卡点：这台机器上 WebView2 到底能不能透

**技术事实**：WebView2 的窗口模式（WinForms 默认）是子 HWND，**拿不到逐像素 alpha**；
官方支持透明的路径是 **composition controller（visual hosting）**，要自己搭 D3D11 + DirectComposition。
而桌宠要的三件事（逐像素 alpha / 点空白穿透 / 60fps）现在这个 `UpdateLayeredWindow` 窗全都白给。

所以先花 10 分钟做一个**最便宜的否定测试**：`.testtmp\live2d\spike.exe`

```powershell
cd D:\Veyra\.testtmp\live2d
.\spike.exe 1     # 普通窗
.\spike.exe 2     # WS_EX_LAYERED + SetLayeredWindowAttributes(255)
.\spike.exe 3     # WS_EX_NOREDIRECTIONBITMAP（Chromium 透明窗走的那条）
```

看**圆外能不能看见桌面**；圆内能拖动、圆外点了能不能点到桌面图标。
日志在同目录 `spike.log`（记了 exstyle、SDK 版本、导航结果）。

**结果分支**：

- 任一变体真透明 → 走 WebView2 路线，约 2–3 天（页面 + 遮罩点穿 + 命令桥）；
- 全都不行 → 只剩两条：**Cubism Native 渲染成 RGBA 帧、喂给现在这个分层窗**（约 1 周，C++ 工程 + 回读），
  或**回到拆件方案**（分层切片 + GDI+ 变换，2–3 天，不用 Live2D）。

**没有第三条路**：分层窗里塞不进任何"网页/GL 直接上屏"的东西，这是 `petwindow.cs` 第一行注释就写死的前提。

### 12.5 实测结论（2026-10-29 00:xx）：窗口模式不透明，视觉托管的托管 API 是残的

1. **窗口模式不透明**：用户跑 `spike.exe`，整块**亮绿** + 蓝圆 —— 页面渲染出来了，
   但窗口模式的 WebView2 是子 HWND，拿不到逐像素 alpha。拖不动也正常（鼠标被 WebView2 吃掉）。
2. **视觉托管的 .NET 包装不完整**（用反射 dump 过 `Microsoft.Web.WebView2.Core.dll` 1.0.2365.46）：

```
CoreWebView2CompositionController  （base Object）
  props: RootVisualTarget, Cursor, SystemCursorId
  meths: SendMouseInput, SendPointerInput, DragLeave     ← 没有 CoreWebView2 / Bounds / IsVisible / DefaultBackgroundColor
CoreWebView2Controller            ← 这些都在"窗口模式"的那个类上
```

   也就是说：拿它导航/设背景，必须把 RCW 切回**原始 COM**：
   `ICoreWebView2Controller`(4D00C0D1…)、`ICoreWebView2Controller2`(C979903E…)、`ICoreWebView2`(76ECEACB…)。
   而这些 Raw 类型在本机用 `csc /r:` 引不了（CS1748 嵌入互操作类型），`/link:` 也不行（CS1759/CS1747）。
   → 只能**自己手写 `[ComImport]` 接口**（vtable 顺序错一个槽就是 AccessViolation，而且我无法自测）。
3. **Cubism SDK 本机可用**：`D:\CubismSdkForWeb-5-r.5`，`Core/live2dcubismcore.min.js` 228KB
   **明确在可再分发清单里**（Live2D Proprietary Software License）；但 `Framework\src` 是 TypeScript 源码，
   `package.json` 里 `build = tsc` —— 本机**没有 Node**，要么装 Node（约 30MB）编一次，要么自己写 core-only 渲染。

**所以 Live2D 的两条真路都要额外前置**：WebView2 视觉托管 = 手写 COM + 无自测；Cubism Native = 装 MSVC（本机没有）。

### 12.6 转折（2026-10-29 00:20）：Steam 里的 Live2DViewerEX 给了钥匙

`D:\steam\steamapps\common\Live2DViewerEX` 是个 **Unity + CEF** 的应用，里面的
`bin\lw\lw_Data\Plugins\x86_64\Live2DCubismCore.dll`（240,656 字节、x64）就是**官方 Cubism Core**
（同一份二进制）。实测可以直接 P/Invoke 用：

```
core version: 5.1.0
revive -> ok, sizeofModel 573,776
canvas 4068x4068 px, origin 2034,2034, ppu 4068
params 247 / drawables 269 / textures 2 / indices 45,498
默认姿势下“可见”的 drawable 只有 93 个（3,731 个顶点）—— 大量是道具/切换件
顶点坐标是归一化单位：x[-0.372..0.476] y[-0.658..0.480]，乘 ppu 得像素，y 要翻
```

**两个坑（都踩过）**：
1. moc3 缓冲区必须 **64 字节对齐**，否则 `csmReviveMocInPlace` 直接 AV 崩溃；
2. **5.x 没有 `csmCreateModel`** 了，顺序是
   `csmReviveMocInPlace(buf,size) → csmGetSizeofModel → csmInitializeModelInPlace`。

**新方案（取代 A/B 两条）**：C# 直接 P/Invoke 这个 core，自己把三角形画出来
（93 个可见 drawable、约 1.8k 三角形，软件光栅化在这个尺寸够用），然后照旧塞进
`UpdateLayeredWindow` 的那块 DIB。好处：

- 分层窗、逐像素 alpha、点空白穿透、拖拽/甩出/气泡/悬停按钮/输入条 —— **一行不改**；
- 不要 Node、不要 MSVC、不要 WebView2、不要 Electron；
- **我能离线把帧渲成 PNG 自己看**，不用用户当测试机。

授权：Steam 里这份本机测试没问题；**要随包分发**得去 live2d.com 注册、下载免费的
Cubism SDK for Native，用官方那份同名 DLL（Core 允许再分发，附 Live2D 授权说明）。

### 12.7 渲染器状态（2026-10-29 13:xx，**卡住**）

已实现：`Live2DCubismCore.dll` P/Invoke + 纯 C# 光栅化（预乘 alpha、双线性、Part 透明度、
蒙版 clipping、motion 曲线求值）。**官方样例 Haru 画出来是对的**（人形、比例、顺序都对），
所以管线本身没问题。

**但 示例模型 这套模型画出来是散的**：五官/头发/道具各自错位（例：`face_m2` 的 bbox 是
`y[-0.06,0.32]`，而眼睛在 `y[-0.19,-0.04]` —— 脸整体比眼睛高了约 0.2 单位）。
用户在 Live2DViewerEX 里看是**正常拼好的**。

已排除（都实测过，画面不变或更差）：

| 尝试 | 结果 |
|---|---|
| Part 透明度 + 父级链 | 这套模型 Part 全是 1，无变化 |
| 道具参数按最小值关掉 | 少 128 个三角形，构图没变 |
| 蒙版 `csmGetDrawableMaskCounts/Masks`（16 个） | 填充像素 233k→215k，构图没变 |
| 参数复位到 default | 逐字节相同 |
| idle 动作第一帧 / 第 1.5 秒（89 条曲线，求值正确） | 逐字节相同 |
| `csmResetDrawableDynamicFlags` + 二次 `csmUpdateModel`（官方顺序） | 相同 |
| 渲染顺序反着来 | 冒出盘子/放大镜等道具，更乱 → 升序是对的 |
| 二次预乘 | 修掉后颜色更正，几何没变 |
| 整体放大 2×/3×/4×（怀疑缩放太小） | 只是变大，仍然不拼 |
| 全部 247 个参数逐个推到 min/max，用连通块数当判据 | **基线就是 1 块**（说明部件全挤在中心、互相重叠，不是"散开有缝"） |

核对过的事实：源 moc3 与 `assets\live2d\example_model\c_0120.moc3` **哈希一致**
（`37D62CC7…`）；`DS面捕版.zip` 里的 moc3 大小相同；`c_0120.vtube.json` 里没有
per-artmesh 的位移/缩放（只有参数映射和 hotkey）。

**下一步候选**：① 读 `CubismSdkForWeb-5-r.5\Framework\src\model\cubismmodel.ts` 与核心 JS 的
`Model.update`，找出我漏的那一步（时间不确定）；② 先落地拆件版（分层 PNG + GDI+ 变换），
Live2D 这条线留着以后啃。

### 12.8 ✅ 破了（2026-10-29 15:4x）：是 **UV 的 V 轴方向**

用 Node 直接跑官方核心 JS（`live2dcubismcore.js` 是 Emscripten 模块，`vm.runInThisContext`
+ 等 `csmGetVersion()>0` 就能用，**不需要浏览器**），把同一批数据导出来对账：

```
浏览器/Node 核心                     我的 C#
canvas 4068x4068 origin 2034,2034 ppu 4068    完全相同
face_m2      x[-0.170,0.151] y[-0.065,0.323]  完全相同
ArtMesh201   x[-0.070,0.078] y[-0.187,-0.044] 完全相同
YM_hair_B_2  x[-0.269,0.316] y[-0.285,0.350]  完全相同
renderOrders len=269，ro[235]=0、去重 269 个   完全相同
```

**所以顶点数据、渲染顺序都没错。** 差别在采样：Live2D 的 UV 是 **V 轴朝上**（OpenGL 约定），
而我把 PNG 按从上往下读、UV 直接当 v 用 —— 每个 mesh 都采到了贴图里"上下翻转后"的那一块，
所以位置对、内容全错，看起来像散架。

**修法一行**：`v = 1 - v`（`l2drender.cs` 里 `g.TV[k] = 1f - ...`）。修完 600px 的那张和
官方 Web SDK 截图**肉眼一致**。

**性能实测**（软件光栅化，含 16 个蒙版）：

| 输出 | 耗时 |
|---|---|
| 300px | **15 ms** |
| 400px | 21 ms |
| 600px | 39 ms |

300px 下 60fps 太紧（16.7ms 预算），**30fps 稳**；要 60fps 得再优化（蒙版只算一次、按 bbox 裁、
span 光栅化）。

**下一步**：接进 `petwindow.cs`（把那块静态 `figure.webp` 换成 Live2D 渲染帧），
再往上加参数驱动（呼吸 `ParamBreath`、眨眼 `ParamEyeLOpen/ROpen`、跟鼠标 `ParamAngleX/Y`、
口型 `ParamMouthOpenY`）和 `pet_act` → 表情（兴奋/脸红/生气/闭眼口水）。







---

## 13. Phase 5 第一刀：Live2D 接进桌宠（2026-10-29 下午，**next 已编好，等换 exe**）

### 13.1 改了什么

| 文件 | 改动 |
|---|---|
| `tools\webview-host\live2d.cs`（新增 ~470 行） | `Live2DPet`：P/Invoke Cubism Core + 贴图预乘/翻转 + 每帧参数 → 光栅化出预乘 BGRA。**UV 的 V 轴朝上，贴图在加载时上下翻转**（§12.8 的坑） |
| `tools\webview-host\petwindow.cs` | 构造时尝试加载模型；成功就用 `_liveBmp` 贴到鱼的位置（30fps 节流），失败原样退回静态图（日志会写原因）。姿势的缩放/位移**先保留**，第二刀才换表情/动作 |
| `runtime\webview\Live2DCubismCore.dll` | 新增：x64 的官方 Core（**必须和 exe 同目录**） |

### 13.2 第一刀的范围（说清楚，别期待过头）

- ✅ **待机**：呼吸（`ParamBreath`，3.5s）、眨眼（每 2.5–6.5s 一次、160ms）、头/眼跟鼠标（`ParamAngleX/Y/Z` + `ParamEyeBallX/Y`）
- ⚠️ **姿势**（sit/sleep/happy/shy/angry）还是老办法：整张图缩放/位移 + 头顶小记号；模型本身不换表情（第二刀）
- ✅ 拖拽/甩出/戳/摸头/气泡/悬停按钮/提问卡/头顶输入条 —— **一行没动**
- 失败即回退：模型目录缺、DLL 缺、渲染抛异常 → 自动回到老的静态图，日志有原因

### 13.3 性能

```
300px 渲染一帧：15–17 ms（含 16 个蒙版 drawable）
节流到 30fps；窗口本身还是 60fps（气泡/按钮照旧）
```

要 60fps 得再优化：蒙版只算一次、按 drawable bbox 裁、span 光栅化。

### 13.4 换 exe（用户做）

```
dsa-webview-next.exe  96,256 字节  546BE4352AB9B826…
dsa-webview.exe       82,432 字节  2C2937A71032F116…（上一版，留着回滚）
```

1. 托盘退出（桌宠进程也退，文件才不锁）；
2. `dsa-webview-next.exe` → 覆盖 `dsa-webview.exe` + `icacls /setintegritylevel Medium`；
3. **确认 `runtime\webview\Live2DCubismCore.dll` 在**（已经拷进去了）；
4. 双击 `MineAgent.exe`。

判据（桌宠日志 `runtime\webview\webview-host-pet.log`）：

```
live2d core 5.1.0  model ok
live2d canvas 4068x4068 -> 300x300
live2d textures 2  (2048x2048, 1024x1024)
live2d drawables 93 / 269（带蒙版 16）
桌宠形象：Live2D（300x300）
```

看不到这五行、而是 `Live2D 不可用，退回静态图：…` → 把那行发我（原因会写在冒号后面）。

### 13.5 授权（随包分发时才需要）

模型是 **CC BY-NC-SA 4.0**（§12.1）：绿色打包必须带
`assets\live2d\example_model\README-license.txt`，不得商用。

### 13.6 第二刀（还没做）

`pet_act` → 表情（兴奋/脸红/生气/闭眼口水/呆呆眼）、`ParamMouthOpenY` 接说话口型、
把姿势从"整图缩放"改成表情 + 轻微位移、帧率优化到 60fps。

### 13.7 实机第一轮反馈：「模型正常，就是太小」→ 420

- `host.cs` 的 `petWidth` **300 → 420**（模型渲染分辨率、窗口鱼区、静态图回退都跟着变）。
  420 设备像素 ≈ 280 CSS 像素，比原来大一档半。
- 蒙版改成**半分辨率**（`_maskBuf` 是宽高的 1/2，取样时右移一位）：300px 从 17ms → 14ms。
- 顺手修了颜色合成：蒙版系数之前只乘了 alpha、没乘预乘颜色，边缘会偏亮；现在 opacity/mask 一起折进 `k`。

实测（`l2dtest.exe`，含 16 个蒙版）：

| 输出 | 耗时 |
|---|---|
| 300px | 14 ms |
| 420px | **19 ms** |
| 480px | 23 ms |

420 下 30fps ≈ 半个核。如果要更省，下一步是 span 光栅化（预计 2–3 倍）或把蒙版隔帧更新。

### 13.8 大小做成可调（2026-10-29 16:1x，`--pet-width=` 链路）

用户反馈 420 还是小，且不想每次改大小都重编 exe。链路（和气泡字号同一条）：

```
习惯面板滑块（240~720，步长 20）
  → POST /api/ui  {pet_width}
  → ui_prefs.RANGES["pet_width"] = (240, 720)（超界夹住，非数字报错）
  → routes_ui：BUBBLE_KEYS 加上 pet_width → 值变了就 bridge.apply_pet_style()
  → chat_web.pet_style() → {"pet_width": N}
  → host_webview.spawn_pet_window(..., pet_width=N) → `--pet-width=N`
  → host.cs 解析（160~1200 之间才认）→ PetWindow.Run(petWidth=N)
```

要点：
- 窗口宽度是**启动时**定的，没有热重载 → 改大小会**重开桌宠**（约 300ms），`_restart_pet` 会把它挪回原来的位置；
- 桌宠没开着时改，只是记下来，下次开窗生效；
- 默认值 `pet_width=420` 写进 `ui_prefs.DEFAULTS`，删掉 ui.json 也回到 420。

实测：`ui_prefs.clean({"pet_width":"999"})` → 720；`"abc"` → 报错「pet_width 要是数字」。
`524/524、exit 0`。

### 13.9 形象可切换（2026-10-29 17:2x，`--pet-model=` 链路）

```
assets\live2d\
    models.json                  {"example_model": "示例模型", ...}  ← 显示名（可选）
    example_model\c_0120.model3.json   ← 目录名 = id，必须有 model3.json
    haru\...                      ← SDK 自带样例，用来验证"换一套模型也能跑"
习惯面板「桌宠形象」下拉（后端扫目录生成，静态图永远排第一当兜底）
  → ui_prefs.pet_model（只校验是不是安全目录名）
  → routes_ui.BUBBLE_KEYS 加上 pet_model（变了就重开桌宠）
  → chat_web.pet_style() → host_webview `--pet-model=`
  → host.cs → PetWindow.Run(modelDir) → Live2DPet.Load 读 model3.json
```

渲染器不再写死 `c_0120.*`：`Load` 现在读 `*.model3.json` 的 `Moc` / `Textures`，
读不到就退回"目录里第一个 .moc3 / 所有 texture_*.png"。`model3.json` 的解析是
自写的最小扫描器（不引 JSON 库）。

**顺手解决的一个坑**：高瘦模型（Haru 是 2400×4500）按宽度算会把窗口顶出屏幕，
现在 `Load(..., maxHeight)` 会按"屏幕工作区 − 气泡区 − 16"反算宽度：
420 宽的 Haru 会被缩到 **320×600**（实测）。

**换模型的语义**：和改大小一样——**重开桌宠**（约 1 秒，位置不变）；
桌宠没开着时改只是记下来。模型目录被删了 → 静默退回静态图（不会白屏）。
表情/动作（`pet_act`）还只对 示例模型做过映射，换别的模型时先只有待机。

### 13.10 「形象」独立面板 + 预览图（2026-10-29 17:4x）

用户要求：别塞进「习惯」，侧边栏单独一格；而且要能看见每个形象长什么样。

- **侧栏新增「形象」**（`chat.html` 的 `data-panel="models"`）；「习惯」里的下拉已删掉，只留一句"形象在左边的形象页里换"。
- **卡片墙**（`app.js renderModels()`）：`auto-fill minmax(150px,1fr)` 网格，每张卡一张预览图 + 名字，
  当前那套有蓝框和「使用中」。点一张就 `saveUi({pet_model})` → 重开桌宠。
- **预览图怎么来的**：`/api/pet/preview?id=<id>` → `services\live2d_models.preview()`
  - 有 `preview.png` 就发它；
  - 没有就**用同一个 C# 渲染器现场渲一张**：
    `dsa-webview.exe --render-preview=<dir> --preview-out=<png> --preview-width=420`
    （`host.cs` 的 `RenderPreview`：不建窗口、渲一帧、预乘还原成直通 alpha 存 PNG，退出码 0=成功）
  - 渲不出来 → 404，卡片显示「无预览」（CSS `.model-card.nopreview::before`）。
- **防呆**：老 exe 会把 `--render-preview=...` 当成 URL 去开窗。所以调用前先扫 exe 二进制里有没有这个字符串
  （UTF-16 + ASCII 都查，`_supports_preview()`），没有就**根本不调**——换 exe 之前预览显示"无预览"，不会弹窗。
- 静态图那项直接发 `assets\figure.webp`。

测试：`524/524、exit 0`；`_supports_preview()` 在换 exe 前返回 False（实测），换完才生成。
预览图缓存在 `assets\live2d\<id>\preview.png`（第一次看会慢约 1 秒，之后就发缓存）。

### 13.11 尺寸滑块挪进「形象」页（2026-10-29 18:4x）

用户：选完形象还要回「习惯」调大小，反直觉。

- 「形象」页顶部多一行 `桌宠大小 420px` 滑块（240–720，步长 20），**松手即生效**
  （`onchange` → `saveUi({pet_width})` → 重开桌宠），不用再点保存；
- 「习惯」里那个滑块已删除，只留一句"桌宠大小在左边的「形象」页里调"；
- 尺寸仍是**全局**一份（不是每个模型各记一个）。换到高瘦模型时同一宽度会更高，
  在同一个页面里立刻能拖回去——如果以后觉得该"每套模型各记一个"，再加。

`524/524、exit 0`（这次只改前端 + 之前的 Python 链路，exe 不用重编）。
