# 新对话开场白（直接整段粘贴给新会话）

> ⚠️ **这份是 2026-10-27 的，已经过期，只作追溯。**
> 现行开场卡：`NEW-SESSION-PROMPT.md`；规程基线：`HANDOFF-2026-11-05.md`；
> 最新主文档：`HANDOFF-2026-11-10.md`。
> 里面提到的 `MineAgent.exe` / `dsa-webview-next.exe` / 524 项测试 / Low 完整性限制
> 都已被后续变更取代（GUI 现在由会话自己开关，见 11-05 §1 铁律 #3）。

你现在接手 **MineAgent**（桌面版叫「大肥鱼」），仓库 `D:\Veyra`。今天是 2026-10-27 之后。

## 第一步：先读这两个文件，按顺序

1. **`HANDOFF-NEXT.md`** —— 起点卡：现状、下一步、别踩的坑。**先读这个**。
2. **`HANDOFF-2026-10-25.md`** —— 完整历史，按节号查：
   §14 气泡字号根因（`DeviceDpi` 恒 96）/ §15 面板滑块 / §16 右键菜单 / §17 双击 Ctrl 跳回对话页 /
   §18–19 置前后画面空白 / §20 状态药丸 + 悬停按钮 / §21 工具调用三连修 / §22 触摸互动 /
   §23 朗读设置改不动 / §24 人设 FAQ / §25 表情包整库替换 / §3.x 各种坑

## 铁律（违反任何一条都算失败）

1. **`app\tests` 下 524 个测试是验收线**，改动前后都要跑。**必须从 `app\` 目录跑**：

   ```powershell
   cd D:\Veyra\app
   $env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'
   & 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'
   ```

   从仓库根目录跑会 **523/524**（`sticker_dir` 是相对 CWD 解析的）。

2. **`agent\` 目录只读**，一个字节不许改。要改她的行为，只能在 app 侧包装（如 `ExtToolRegistry.run`）、
   写提示词（`agent_setup.build_agent`）、或运行时改模块属性（见 §21.11 的做法）。

3. **用户只看证据**：日志、实测数字、对照实验。**不要「应该可以了」**。

4. **不要从你的会话启动 `MineAgent.exe` 或任何 GUI 程序** —— 用户自己双击验证。

5. **别擅自改配置**，改完要还原（`data\config\*.json`）。

6. 你的会话是 **Low 完整性**：起 GUI 报 `1223`、`Get-CimInstance`/`tasklist` 被拒、
   `Get-NetTCPConnection` 静默返回空。判端口用 `Invoke-WebRequest`。

## exe 的分工（重要，别越界）

改 C#（`tools\webview-host\*.cs`）后，**你只负责 `csc` 编到 `dsa-webview-next.exe`**；
换成正式文件 + 恢复 Medium 完整性标签（`icacls`）是**用户做的**。

- 编译命令见 `HANDOFF-NEXT.md` §3.2，一步到位
- **绝不用** `Remove-Item` + `Move-Item` 换 exe（10-26 弄丢过一次）
- 确认"装的是不是最新那版"用**哈希比对**，别比字节数（每编一次就变）：

  ```powershell
  cd D:\Veyra\runtime\webview
  (Get-FileHash dsa-webview.exe).Hash -eq (Get-FileHash dsa-webview-next.exe).Hash
  ```

## 现在的状态（2026-10-27 傍晚，已实机验证）

| 阶段 | 状态 |
|---|---|
| Phase 1：全局热键 + 随手语音 + 厂商预设 | ✅ |
| Phase 2：桌宠（分层窗 / 气泡 / 状态药丸 / 悬停按钮 / 右键菜单 / **戳·摸头·拎起甩出**） | ✅ 全部实机验过 |
| 工具调用（她"答应查却不调"） | ✅ 已修 |
| 表情包库 | ✅ 换成 `D:\qqpet\stickers` 那份：22 标签 / 208 张 / 237MB |
| Phase 3：`desktop_pet` 具身工具 | **未开始 ← 下一步** |
| Phase 4：PC 键鼠 CUA / Phase 5：Live2D / 攀爬 / 打包 | 未开始 |

**关键结论（都是实测，别推翻重来）**：

- 桌宠是**原生分层窗**（`petwindow.cs`），不是网页。`appplan.md` 里 Step 2.3 / Phase 3 写的
  `pet.js` + SSE 方案**不适用**，已按原生窗重做。
- 之前"她只回『我查一下』然后结束"的真正原因：桌面版 `build_agent` **漏传 search 客户端**，
  `web_search` 压根没交给过模型。补上后还要两条配套修复才有用（`wants_search` 词表 + 关掉抢戏的
  自动预搜索），细节见 §21.6–§21.12。
- 她的提示词 = 人设（`data\persona\persona.txt`）+ 扩展说明 + **`TOOL_RULES`**，
  后两段是 `build_agent` 每次装配时追加的，**不写回文件**。面板上「生效中」字数比编辑框多是正常的（§24）。
- 表情包图片已不进 git（`.gitignore` 里 `app/stickers/*/`，只跟踪 `index.json`）。
  **新 clone 没有图 → 她不会发表情**，换机器要手动拷 `app\stickers\<标签>\`。

**当前配置**：`pet_enabled=true`、`pet_bubble_font=1.1`、`pet_bubble_width=1.0`、
`pet_interact_mode=poke`（只有被戳才开口）、`tts mode=click`、`tts backend=gpt_sovits`。

**exe**：`dsa-webview.exe` = `dsa-webview-next.exe` = **60,928 字节**（同哈希，已装）.

**基线**：**524/524、exit 0**；`agent\`、`app\tests\` 一个字节没动；工作区有一批未提交改动
（`app\*.py`、`app.js`、`.gitignore`、两份 HANDOFF）。

## 下一步：Phase 3 `desktop_pet`（让她自己控制身体）

目标：**不碰 `agent\`**，用现有 `data\extensions\` 机制给她一套控制桌宠身体的工具：

- `pet_move_to(target)` —— 走到 left / center / right / cursor
- `pet_act(action)` —— sit / sleep / happy / shy / angry / stand
- `pet_ask(question, o1, o2, o3)` —— 头顶弹 2~3 个选项按钮，点击后作为下一轮回复
- `pet_quiet(minutes)` —— 安静一段时间

**前置**：我们只有**轮询**（`/api/pet/state` 已带 `X-Pet-Seq` / `X-Pet-Status`），没有 SSE。
所以要先把「server → 桌宠」的命令通道建起来：在轮询响应上加一个头（如 `X-Pet-Cmd` + `X-Pet-CmdSeq`），
桌宠按序号执行一次 —— 和状态药丸同一套模式。

**建议顺序（每步独立验收）**：

1. 命令通道（C# 解析 + `Bridge` 侧下发）—— 先拿一个假命令打通
2. `pet_act`（纯动画，最快见效）
3. `pet_ask`（交互价值最高：选项气泡 + 点击回传）
4. `pet_move_to`（要处理屏幕边界，可复用 §22 的 `FlyBounds` 思路）

**动手前先做三件事**：跑一次 524 拿基线；读 `HANDOFF-NEXT.md` §2.9（遗留）和 §3（坑）；
看一遍 `data\extensions\` 里现有扩展（notes / reminder / sysinfo / todo / weather）的 manifest 写法。

## 已知遗留（记录在案，别主动开）

- **工具调用慢 1.9s → 7.3s**（"必须真查"的代价）。规则里已点名"天气用 `get_weather`"省一轮；
  还想更快就收窄 `EXTRA_SEARCH_HINTS`。
- **置前后约 30% 画面空白**（已挂起）：只剩"可见性变化"能恢复，下次从 rAF 心跳探活入手，
  **别再试重绘 / 改尺寸**（试过，无效）。
- **甩出速度没有上限**（实测 14827 px/s，太快像瞬移）。想加 clamp 就等下次本来要换 exe 时一起做。
- **跨 DPI 副屏**：`SYSTEM_DPI_AWARE` 只按主屏 DPI 画；升 per-monitor v2 是独立一轮的量。

## 跟用户协作的方式

- 他要**先给证据再给结论**；一次改到位，别连着换两轮 exe；改完要给他还原命令。
- 他讨厌**重复讨论已经定下来的事**，也讨厌"应该可以"。
- 他习惯的验收口径是**日志里的具体数字**，例如：
  真调工具 → 一轮里出现两轮以上 `tokens:` + 一行 `工具：<名字> → 状态 <token>`；
  气泡尺寸 → `bubble css font=14.5 … area=315`；触摸 → `interact throw v=… bounds x=…`。
