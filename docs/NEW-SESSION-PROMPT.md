接手 `D:\Veyra` 的「Veyra」本地 AI 桌面助手（2026-11-03 由 MineAgent / 人格A 改名而来）。

> 本文在 `docs\`；交接日志都在 `docs\handoff\`。

## 先读（**就这五份**，按顺序；其余的按需再翻）

| # | 文件 | 读什么 |
|---|---|---|
| 1 | `docs\NEW-SESSION-PROMPT.md`（本文） | 铁律、环境事实、会话用途 |
| 2 | `docs\handoff\README.md` + `docs\handoff\HANDOFF-2026-11-28.md` | 交接日志入口与最近一阶段功能详情 |
| 3 | `docs\ARCHITECTURE.md` | 现行分层契约、路由拆分、SSE 事件与数据目录 |
| 4 | `docs\handoff\HANDOFF-2026-11-05.md` | **规程基线**（铁律的来历，第 1 节） |
| 5 | `docs\handoff\HANDOFF-2026-11-10.md` | 主文档（最厚）。按节号查：**§86 坑总表**、§88 归档不删、§94.5 检索判据、§96 摘要两层、§98–§101 MAA 同步、§100 证据规矩、§104–§109 电脑操作与 win_look、§110 扩展工具体检 |

**按需三份**（只有碰到对应的事才读，别一上来全看）：

| 文件 | 什么时候读 |
|---|---|
| `docs\DOCGEN.md` | 要动「她写 Word」那条线（`write_doc` / 套模板 / 搜索来源闸 / 三层搜索链） |
| `docs\UI-CODE-MAP.md` + `docs\UI-BUTTON-BUBBLE.md` | 要改外观/按钮/气泡（先看 🔒「不能换的行」，有测试守着） |
| `README.md` | 要动扩展协议、记忆、架构边界 |

> 已归档规划/探针/早期前端施工单见 `docs\archive\`；其余 `HANDOFF-2026-10-*.md`、`HANDOFF-NEXT.md`、`HANDOFF-OPENING.md` 只作追溯，内容已过期。

## 铁律（2026-11-21 修订，以这份为准）

1. **`app\agent_core\engine\`（原根目录 `agent\`）可改**。上游 `D:\qqpet` 已永久停更（用户确认：
   不再使用、不会再更新），这份就是唯一版本，不存在"同步/覆盖会丢改动"的问题。
   改内核时守三条：
   - 提交说明里写清**为什么改**（以前靠"不许改"挡着，现在靠记录）；
   - 改完 `885/885` 必须全绿；
   - 文案类（提示词段落）直接改内核更干净；逻辑类如果 app 层能包装，**优先包装**
     —— 包装能删，改原地不能。

   历史注记：2026-10-22 从 qqbot 内核快照进来时设成只读，是为了保护上游同步；
   上游目录 `D:\qqpet` 里的结构后来已经改成 `qqbot\dispatcher.py`，那份同步关系
   早已名存实亡，本次一并取消。
2. **`app\tests` 现有 885 个测试是验收线**，改完必须 `885/885`、`exit 0`（推荐直接跑统一门禁 `tools\check.py`，含 AST、JS 语法与 C# 编译校验）：

   ```powershell
   & 'D:\Veyra\.python\python.exe' 'D:\Veyra\tools\check.py'
   # 或单独跑 Python 测试套件：
   $env:VEYRA_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'   # 别用 D:\Veyra\.testtmp
   cd D:\Veyra\app
   & 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'
   ```

3. **Veyra 的开关自己做**：
   - 退出：`POST http://127.0.0.1:8765/api/quit?t=<token>`（令牌在 `data\logs\desktop.log` 的窗口 URL）
   - 启动：windows-mcp 的 PowerShell → `Start-Process 'D:\Veyra\Veyra.exe' -WorkingDirectory 'D:\Veyra'`
     （用户正在操作键鼠时会被 `USER_CONTROL` 拒；等 10~20 秒重试，或请用户双击）
   - 改后端 Python 必须重启；改前端刷新即可（静态资源按内容哈希自动加 `?v=`，别手写）
   - **用户授权（2026-11-22）**：看到键鼠空闲就**自己重启，不用每次问**。
     退出用 `/api/quit`，起来用 windows-mcp 的 `Start-Process`；被 `USER_CONTROL`
     拒了就等 10~20 秒重试，别改成"问用户要不要重启"。
4. 改 C# 只编到 `runtime\webview\Veyra-next.exe`；换正式文件用 `Copy-Item -Force` +
   `icacls … /setintegritylevel Medium`。**禁止** `Remove-Item` + `Move-Item` 换 exe。
5. 比版本**只比 SHA-256**，不比字节数。
6. 改配置（`data\config\*.json`）必须**同时给出恢复命令**。
7. **报告只写证据**：日志、实测数字、对照实验。不写「应该可以」。
   **说「A 和 B 一致」之前必须比过两边的来源**（App 的核心日志 / 官方文档）——§100。
8. `.ps1` 存成 **UTF-8 带 BOM**，否则 Windows PowerShell 5.1 按 GBK 读会语法错。
9. **HTML/JS/CSS 不要用 PowerShell 改**（`$` 会被插值吞掉），用编辑工具。
10. **扩展不是 app 模块**：没有 `logger`/`settings`/`paths`。日志用模块自己的
    `logging.getLogger` 或 `ctx.log`（§105 就因为这个 NameError 让日常启动崩过）。

## 环境事实（2026-11-21 核对）

- 服务 `127.0.0.1:8765`；手机访问 `8766`（地址必须带 `?t=` 令牌）
- **桌面端是单用户**（2026-11-29）：QQ 时代的「主人 / 群友」标记已经关掉
  （`bootstrap.drop_owner_marker()` 清空 `owner_qqs`）。`.env` 里的 `OWNER_QQ` 不再进提示词，
  用户消息也不会再被加 `【名字】` 前缀 —— 别再把「主人」概念加回来（`agent\` 现在可改了，
但这条是产品决定，不是技术限制）。
- **提示词结构（2026-11-29 整理过）**：`web:main` 人设压到约 1.8k 字；行为规矩
  （查东西 / 收尾）改由 `chat_web._apply_persona()` 每轮追加，只给 `web:main`，
  角色扮演会话不加。**情绪标记 `[[emotion:happy|shy|sad|angry|excited]]` 全局启用**
  （所有会话，由 `agent_setup.wrap_system_prompt()` 固定在系统提示最后一段；
  `session_repair.split_emotion()` 会在显示前剥掉并驱动桌宠表情；`history()` 渲染旧消息时
  也会剥（存的是模型原文）。**标记率实测（2026-11-30）**：主对话 3/3，角色扮演会话 1/6
  （情绪平淡时按规则「不带」是合规的）——所以「没标记」按 `normal` 处理，别当 bug。
- **情绪 → 音色**（2026-11-30）：`data\config\tts.json` 的 `emotion_voices` 是「情绪 → 音色 ID」
  映射，**五种情绪都配了千问克隆音色**（happy/shy/sad/excited/angry，ID 见该文件；
  `data\config` 不进 git，换机器要重配）；没配的情绪回落 `cloud_voice`。
  **只认模型明确带的标签**，关键词猜出来的情绪不参与音色路由（`tts.voice_for()`）。
  朗读请求走 `/api/tts` 的 `emotion` 字段；气泡上带 `data-emotion`，历史里也存了 `turn["emotion"]`。
  **点消息时念多少**（2026-12-01）：`tts.json` 的 `click_scope` = `line`（只念点的那条，默认）
  或 `reply`（念整段回复）。同一轮被拆成多条气泡时，每条都带同一个情绪和分组号，
  选 `reply` 就按整段文本合成 —— 以前只有第一条有情绪，点第二、三条会用回主音色。
- **事实档案会定期整理**（2026-11-30）：抽取是增量的，同一件事的旧说法会和新说法并排躺着
  （例如「下次去酒馆比试」和「今晚比试完了」）。`memory_profile.consolidate()` 在
  非 pinned 条目 ≥6 条、距上次 ≥12 小时时跑一次，合并重复说法、删掉已完成的旧约定；
  pinned 一律不动，模型返回空数组时保持原样。抽取提示词里也补了「先说 delete 再写新的」。
- 前端版本：样式为 `styles/*.css`（9 份，加载顺序的唯一声明在 `app/tests/css_manifest.py`）；脚本为 `app.js`、`ui-utils.js`、`voice.js`、`panels/*.js`（12 份）、`features/*.js`（12 份）。**`chat.html` 不写 `?v=`**：服务端按内容哈希自动注入，`/static/` 只在 `?v=` 与当前内容匹配时给 immutable 缓存，否则 `no-store`；测试禁止手写版本号。
- APK：`mobile\dist\veyra-debug.apk`，versionCode 19
- 模型：`deepseek-v4.1-flash`（`thinking=disabled`），当前走 `opencode.ai` 网关；
  `base_url` / key 在 `data\config\{settings,secret}.json`，摘要走副 API `deepseek-flash`
- **搜索三层**（2026-11-28）：`services/search_deepseek.py`（DeepSeek 原生服务端搜索，质量最高）
  → 模型网关 `/tools/search` → `services/search_fallback.py`（Bing RSS → DuckDuckGo）。
  启动日志有一行 `搜索自检：… 走的是哪一层`；**网关不支持 `/tools/search`（第三方网关常见）时别以为搜索坏了**
- **TTS**：当前是千问云端（`maas.qianwenaiapi.com`，`cloud_style=qwen`）。无代理时 1~2.6 秒；
  **开着系统代理会变 4~10 秒**（`urllib` 默认走系统代理）——测网络延迟前先看代理
- **`.python` 里 vendor 了 python-docx**（`docgen` 扩展要用，`tools\vendor-docx.py`，每台机器一次）；
  该目录**沙箱写不进**，要用 MCP 的 PowerShell
- 沙箱（DSH 自己的工具链）是 **Low**：python/命令写不进 `.testtmp`、`.preview`、`.memsearch`、`data\`
  （`PermissionError 13`），`Get-Process` 也看不到 `Veyra`/`pythonw`
- **windows-mcp 的 PowerShell 是 Medium**（2026-11-22 用户装好并授权）：上面这几处**直接可写**，
  也能起 headless Chrome（DSH 沙箱里 Chrome 会因命名管道被禁直接崩，`platform_channel.cc` 拒绝访问）。
  **凡是沙箱拒绝的写入/截图，一律走 MCP 的 PowerShell，不必再申请 DSH 提权**
  - Medium ≠ 管理员：删计划任务、改防火墙、写 `Program Files` 仍然要 UAC
  - MCP 有 `USER_CONTROL` 门：用户在操作电脑时调用会返回 `USER_CONTROL` + `wait_seconds`，
    等 ~10 秒重试即可（它不会自己排队）
- **memsearch 语义检索**（记忆召回 `memsearch search`）要写索引 `~\.memsearch\milvus.db` 的 `LOCK`；
  该目录默认只给沙箱**只读** ACE，沙箱内会报 `PermissionError 13`（**EACCES，不是锁冲突、不是索引坏**）。
  修法在沙箱外跑 `tools\fix-memsearch-acl.ps1`（`-Check` 看状态 / `-Apply` 修 / `-Revert` 还原；
  只动 `milvus.db` 目录：稳定沙箱 SID + 低完整性，与工作区同款）。
  注意：MCP 的 PowerShell **不许直接执行 `.ps1`**（报 `AuthorizationManager check failed`），
  要用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File <脚本> -Check`。
- 手机连接：局域网自动查找（udp/47667 广播）；外网走 Tailscale
- **桌宠形象（2026-12-02 整理后）**：「形象」面板里有 **分件形象（新版）`__rig__`**（5 表情 + 坐姿 + 说话口型，
  数据驱动）。正式数据文件与 74 张分件纹理已迁入 `D:\Veyra\assets\pet\rig\pet.data.json`（临时 `.preview` 目录已清除），
  宿主读这份 JSON，**加表情不用重编 exe**。
  `runtime\webview` 目录已设 Medium 继承，**换 exe 不再需要 UAC**（`Copy-Item` + SHA-256 比对即可）。
- **两个人格**：`web:main` / `web:persona-a` 记忆**互不相干**，检索/摘要/档案以及带 `- 会话：` 头的导出笔记都不能串
- **会话用途（2026-11-24 用户说明，改提示词前必看）**：
  - `web:main` = 主对话，日常/干活（搜索、跑脚本、电脑操作都在这）；
  - `web:persona-a`（人格A）、`web:1000000002`（人格B）= **用户角色扮演用的会话**。
    **别给这两段加「工具规矩 / 收尾问一句 / 别编数值」这类元规则**——那里人设主导才是对的，
    一刀切会把角色扮演弄坏。要加也只加给 `web:main`，或者做成按会话的开关。
- **记忆系统（2026-12-02 三批优化后）**：常驻摘要 ≤600 字、每 20 条压一次、批次摘要 `digest` 只追加；含明确线索时当轮异步轻量抽取（`wants_quick_extract` + `schedule_quick_facts`）并推 `memory_saved` 气泡与一键 `/api/memory/profile/undo`；档案配额将常驻项与领域同义词簇情境召回分开计算；归档/导入记忆走内置 SQLite FTS5 + BM25（`data\memory\recall_fts.sqlite3`）并问答成对注入；`data\memory\notes\*.md` 自动参与本地召回与记忆面板搜索。
- 电脑操作：只有 windows_mcp 的 15 个 `win_*`（`pc_cua` 已下线到 `_removed\`）；
  `win_look` 取 UIA 元素树要 **13~16 秒**，只要画面用 `win_shot`（0.6 秒）
- MAA 扩展：任务参数与连接设置都跟随 MAA App；**改完 MAA 要退出再让她跑**；
  MAA 客户端开着时她会拒绝开跑
- **星铁扩展 `m7a`**（2026-11-21 接入，第二个游戏脚本）：本体在
  `D:\gamescript\March7thAssistant_full`（v2026.11.20），走官方 `m7a.exe`（不需要管理员的 CLI），
  **成败看退出码**；6 个工具（status / panel / config / set / daily / stop）；
  四个开关默认只有「日常」是开的（周常 / 更新 / 改配置都关）；
  与 `maa` 共用 `data\config\game-auto.lock`；它的设置是安装目录的 `config.yaml`
  （413 键、中文注释即映射）；`elevation=task`（用户开过免 UAC，跑任务不弹窗）
- **关程序扩展 `app_control`**（2026-11-21 接入）：`app_find` / `app_close`，
  只按白名单关（星铁 → `StarRail.exe`；三月七 → `March7th *.exe`；MAA → `MAA.exe`；
  **明日方舟/MuMu → 模拟器实例 + 主程序**：`MuMuManager control … shutdown` 再 `main close`，
  因为方舟没有独立进程）；
  先优雅关、不强杀，`force=true` 才强杀；有任务在跑会拒绝。
  **报告必须由 `mumu_report()` 给**（三行：实例 / 主程序 / 后台服务），「全部关闭」只留给结论行 ——
  2026-11-21 因为分项说了"实例已全部关闭"，她把半句加工成"模拟器全关了"，主窗口其实还开着。
  **沙箱里看不到全部进程（~32 个），验 `app_find` 要用 MCP 的 PowerShell 在非沙箱里跑**

## 我这次要做的是

<在这里写你的目标>
