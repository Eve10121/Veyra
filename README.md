# Veyra

![Veyra 双模式功能全景图（伙伴模式与剧场模式）](assets/veyra-overview.png)

[![CI](https://github.com/Eve10121/Veyra/actions/workflows/ci.yml/badge.svg)](https://github.com/Eve10121/Veyra/actions/workflows/ci.yml)

Veyra 是运行在本机的桌面 AI 伙伴，有独立的人格和记忆，能聊天、看图、联网搜索、读写 Word 文档和提醒日程。通过**跨天委托与主动跟进**，你可以把一件事拆成几步，随时查看成果，隔天接着做，让她在约好的时间询问进度。

在 Windows 上，**统一游戏日常队列**可以按顺序调度《明日方舟》《崩坏：星穹铁道》等游戏的日常脚本。聊天页上方的实时进度条会显示正在执行哪一款游戏。队列逐款生成战报，跑完可按设置自动收尾。Windows 还支持桌宠小窗和桌面控制。

独立的**剧场模式**兼容 SillyTavern 角色卡、世界书、预设、酒馆助手和第三方扩展，支持手机离线游玩与电脑双向同步。

> **只是想用起来** → 看 [使用说明.md](docs/使用说明.md)（启动、配模型、人格与记忆、扩展、手机访问、排错）。
> 这份 README 是给**改代码**的人看的。
> **手机用户** → 不用自己编译：到 [GitHub Releases](https://github.com/Eve10121/Veyra/releases) 下载 `Veyra-*-android.apk` 安装，首启填电脑端「设置 → 习惯 → 手机访问」里的地址与令牌即可。

> **免责声明（游戏脚本风险）**：Veyra 仅提供第三方开源游戏自动化脚本的本地调度、队列管理与下载封装，不包含亦不修改任何游戏客户端代码。使用任何第三方游戏自动化脚本本身均存在违反游戏服务条款、账号受限或封禁等风险，是否启用相关功能请自行评估并自行承担全部后果。

## 现在是什么样

| 能力 | 说明 |
|---|---|
| 入口与平台 | Windows：`Veyra.exe`（WebView2 窗口）+ 桌宠小窗；Linux / macOS：`./start.sh` 本地网页服务；三端均支持手机浏览器 / APK |
| 人格与会话 | 每个会话有独立的人设、会话与记忆，key 形如 `web:<人格名>`，彼此隔离 |
| 跨天委托与主动跟进 | 在聊天或任务中心确认目标、步骤和资料，查看每步成果，重启后从未完成的步骤继续。支持单次或每日跟进、改期、当天静默和停止提醒，完成或取消后不再催促（[试用指南](docs/PERSONAL-AGENT-TRIAL.md)） |
| 记忆 | 常驻摘要（≤600 字，专名锚定）→ 批次摘要（每 20 条一句，只追加）→ 归档原文检索（SQLite FTS5 + BM25 增量索引 + 按天时间衰减）；外加精简全量注入的长期慢变量档案与可读可编辑的 Markdown 记忆笔记 |
| 扩展 | 跨平台：提醒、待办、便签、天气、系统信息、`docgen` 写 Word；仅 Windows：MAA 明日方舟、三月七小助手（星铁）、关程序、桌宠、Windows 控制 |
| 统一游戏日常队列 | Windows 上的聊天指令、游戏管家和定时任务共用一条队列，支持多游戏按序调度。聊天页上方的实时进度条显示当前游戏和完成进度，可随时停止。任务中心可查看逐款战报、只重试失败项，跑完后可按设置自动收尾 |
| MCP | 扩展页「MCP 服务」可粘贴 Claude Desktop / Cursor 风格的 `mcpServers` JSON，接入文件系统、Obsidian、Playwright、GitHub 等外部 MCP；支持 stdio + Streamable HTTP、风险等级、对话模式隔离与子工具禁用（[说明](docs/MCP.md)） |
| 任务过程 | 干活时实时显示「思考 / 运行命令 / 桌面操作 / 文件 / 网页 / 游戏任务」每一步，带状态、耗时，点开可看参数和结果；刷新后历史里也能回看 |
| 文档 | **收** Word（.doc/.docx）/ Excel（.xlsx）/ PDF / 纯文本 → 抽正文进对话；**产** `.docx`（`write_doc`：可按模板套排版、填占位符、指定目录） |
| 搜索 | 三层：DeepSeek 原生服务端搜索（带引用摘要）→ 模型网关 `/tools/search` → Bing RSS / DuckDuckGo 抓取；启动日志会写走的是哪层 |
| 伙伴语音通话 | 点击聊天顶栏的电话图标开始通话。停顿后自动发送，伙伴朗读结束后继续收音，可开关双向字幕、静音或点击打断朗读。头像周围的环形频谱随麦克风和合成音频变化，浏览器系统朗读只显示说话状态 |
| 语音 | TTS（本地 GPT-SoVITS / 千问云端 / [BreezeBlue](https://breezeblue.ai/zh/app/developer) / OpenAI 兼容接口 / 浏览器 speechSynthesis，纯标准库实现，兼容 Python 3.13+）、ASR（sherpa-onnx + SenseVoice） |
| 手机 | 局域网 / Tailscale 浏览器直连，或从 Releases 下载 APK（`Veyra-*-android.apk`）安装；内置**手机离线剧场**，无电脑时也能直连模型 API 游玩，连回电脑后一键双向同步 |
| 剧场模式 | 与伙伴模式、主记忆和现实工具隔离。支持 SillyTavern V2/V3 角色卡（PNG/JSON）和预设（含 SPreset 工具流与消息压合），对齐酒馆宏、世界书高级规则和提示词管理器，支持 **Claude / Gemini 原生协议**。<br>**原生接管 MVU 变量更新**，支持 JSONPatch 路径约束、额外模型解析配置、逐条校验与自动恢复。<br>内置酒馆助手，可按全局、预设、角色卡或世界书管理脚本，查看提示词、变量和日志。支持正则与沙盒状态栏渲染（Vue / YAML / jQuery / Lodash），可通过 Git 链接安装第三方扩展（如柏宝书） |

## 快速开始

### Windows

```powershell
# 正常用：双击仓库根目录的 Veyra.exe

# 调试（纯服务模式，不自动退出；在仓库根目录执行）
python app/chat_web.py --no-open
```

### Linux / macOS

```bash
# 安装运行依赖（Python 3.12+）
pip install httpx python-docx

# 下载 zip 解压来的话可执行位会丢；git clone 下来的可以跳过这行
chmod +x start.sh

# 以本地服务模式启动，浏览器打开终端打印的带令牌 URL
./start.sh
```

### Docker（NAS / VPS 服务端部署）

```bash
# 一行启动，持久化挂载 ./data 目录，供手机或局域网浏览器访问
docker compose up -d --build

# 或者直接用发布好的镜像（不用 clone 仓库）
docker run -d --name veyra -p 8765:8765 -v "$PWD/data:/app/data" ghcr.io/eve10121/veyra:latest
```

> GHCR 镜像随每个 `v*` tag 发布。可指定版本（如 `ghcr.io/eve10121/veyra:0.5.0`），也可使用 `:latest`。

### 构建 Windows 分发包

```powershell
# 生成 dist\Veyra-<版本>-win64-portable.zip；本机装有 Inno Setup 6 时同步输出 .exe 安装包
powershell -ExecutionPolicy Bypass -File tools\build-installer.ps1
```

> Linux / macOS 暂不提供桌宠小窗、游戏自动化与 Win32 桌面控制，相关扩展与开关会自动过滤或提示禁用。
>
> Windows 的分发包已自带 WebView2 宿主（桌宠小窗、原生窗口开箱即用）；想加载 Live2D 模型的话，把 `Live2DCubismCore.dll` 放进 `runtime\webview\` 即可 —— 包内不附带，避免 Live2D 的单独许可。
>
> Windows 包还内置了 **Windows-MCP**（「电脑操纵」扩展依赖它）：独立的一份 Python 3.14 运行时 +
> `windows-mcp 0.9.1`，放在 `runtime\windows-mcp\python\`，不碰主程序用的 `.python`（3.12），
> 新用户装完即可用，不用自己 `uv tool install`。源码运行/本地打包前执行 `tools\vendor-windows-mcp.ps1` 生成这份运行时。

### 手机 App（Android APK）

**普通用户不用自己配 Android SDK 编译**：发版时 CI 会打一个通用调试版 APK 挂到
[GitHub Releases](https://github.com/Eve10121/Veyra/releases)，直接下载其中的 `Veyra-*-android.apk` 装到手机即可。

> 从 `v0.1.10` 起，APK 统一使用同一份 debug 证书签名，后续版本可直接覆盖安装。该证书仅用于侧载，不适合上架应用商店。

更新检查会先问电脑上的 `/api/app/version`；电脑没托管新包（或手机还没连电脑）时，
会自动回退到 GitHub Releases，直接下载公开的 APK 更新。

首次打开是连接页，填电脑端「设置 → 习惯 → 手机访问」里的那条地址与令牌（复制整条带 `?t=` 的链接），
保存后就直接进对话。只有要改壳里的原生代码（通知服务、图标、权限）时才需要本地编译，见 [mobile/README.md](mobile/README.md)。

首次使用要配模型：**设置 → 开始**。细节见 [使用说明.md](docs/使用说明.md)。

## 目录

| 路径 | 说明 |
|---|---|
| `app\` | 可运行副本，**所有改动都在这里** |
| `app\agent_core\` | 渠道无关内核：配置、会话、模型、工具表、记忆、检索、对话引擎 `engine\` |
| `app\services\` | `chat_bridge.py`（对话桥接）、`idle_watchdog.py`（宿主保活与单实例）、`task_*.py`（伙伴委托、持久化与跟进）、`bg_tasks.py`（后台任务注册、进度推送与停止）、`game_queue.py`（多游戏调度与自动收尾）、`game_reports.py`（战报存储与查询）。<br>另有 `theater*.py`（剧场会话、世界书、预设、Git 扩展与同步）、`tts/`（缓存、合成与进程管理）、记忆与检索、扩展、ASR、远程访问、版本快照及游戏锁 |
| `app\server\routes_*.py` | HTTP 接口（app / backup / chat / config / extensions / game_play / games / kb / mcp / media / memory / onboarding / persona / pet / proactive / schedules / sessions / tasks / theater / tts / ui / versions） |
| `app\chat_web.py` | 精简 HTTP 服务入口（Handler、日志与启动装配；核心桥接已拆至 `services/chat_bridge.py`） |
| `app\agent_setup.py` | 把 `Settings` 装配成 Agent（人格、记忆、工具表、扩展装载） |
| `app\web\` | 前端：`chat.html` + `static\app.js` + `styles/*.css` + `panels/*.js` + `features/*.js` + `static\theater\*`（PC 与手机离线端共用的剧场引擎、兼容壳与 UI），**零构建、无 npm** |
| `data\` | 本地数据，包括会话、记忆、归档、任务库、游戏战报、扩展、配置、日志、图片和版本快照 |
| `mobile\` | Capacitor 工程（Android APK） |
| `docs\` | 文档：`使用说明.md`（用户手册）、`ARCHITECTURE.md`、`handoff\`（开发日志）、`archive\`（历史归档） |
| `tools\` | 统一门禁 `check.py`、构建脚本（图标、启动器、快捷方式）、真对话冒烟、价格表同步（`sync-prices.py`）、版本号统一（`bump-version.py`）、QQ 记忆导入（历史用途） |
| `examples\extensions\` | 扩展示例（`hello` 工具型、`reminder` 事件型） |
| `runtime\` | 本地生成（不随仓库）：`asr-venv`（ASR 依赖，装不进便携 Python）、`webview` 宿主运行时 |
| `_removed\` | 本地留档（不随仓库）：下线组件与旧产物的历史副本 |
| `.python\` | 本地便携 Python（不随仓库；`tools/vendor-docx.py` 会往里装依赖） |
| `screenshots\` | 双模式功能全景图和历史界面截图 |
| `start.sh` | Linux / macOS 启动脚本（纯服务模式运行 `app/chat_web.py`） |
| `Veyra.exe` | Windows 启动器（`launcher.cs` 编译，`/target:winexe`，无控制台） |
| `desktop.pyw` | Windows 桌面入口：`pythonw` 跑它 → 接日志 → 进 `chat_web`（`--exit-if-idle 15`） |

## 架构要点

- **内核不认识渠道**：`agent_core` 只处理"一轮对话"；渠道（网页 / 终端 / 手机）只负责收与发。
  `app\chat_local.py` 是最小渠道示例（约 200 行）。
- **装配集中在一处**：`app\agent_setup.py`。加工具、改记忆策略、换摘要模型都从这里进。
- **前端零构建**：标准库 `http.server` + SSE，没有打包步骤；静态资源由服务端按内容哈希自动加 `?v=`，改完刷新页面即可（不要手写版本号）。
- **窗口双宿主**：优先 `host_webview.py`（WebView2，无 `--no-sandbox` 的安全债，支持托盘和桌宠窗）；
  WebView2 不可用时回退 Chrome/Edge 的 `--app` 应用窗口（这条老路必须带 `--no-sandbox`，
  原因见 [HANDOFF-T1.md](docs/handoff/HANDOFF-T1.md) §9）。参数集中在 `BROWSER_ARGS`，实际值写进日志。
- **进程内扩展**：`data\extensions\<名字>\` 一份 `manifest.json` + 处理函数，见下节。

## 安全边界

| 闸 | 挡什么 |
|---|---|
| 只绑 `127.0.0.1` | 外部直接访问 |
| Host 白名单 | DNS rebinding（`127.0.0.1` / `localhost`，否则 403） |
| Origin 校验 | 任意网页偷偷 POST 到本机（带外部 Origin → 403） |
| 启动令牌 | 别的本机程序调接口（`/api/*` 要 `?t=` 或 cookie） |

- 令牌：`data\config\server.token`（首次生成，重启沿用）。`/api/health` 是唯一公开接口。
- 手机访问是**另一个监听**（默认 8766，设置 → 习惯 → 手机访问 打开），同一套令牌；
  远程端只放行本机/局域网/Tailscale 的 Host。
- 扩展 = **允许它在本机跑代码**，只装自己信得过的。
- 高危工具（桌面键鼠、关机、游戏脚本、写文件等 `risk=confirm` 的工具）**默认不弹允许/拒绝确认卡，由模型直接执行**；可在「习惯 → 电脑操作」打开「执行高危工具前先问我」恢复确认。不放心时别在存有敏感数据的账号下开着 Veyra 跑自动化。

## 记忆（改这块之前先读）

```
L0 常驻摘要  ≤600 字，融合重写，承接当前状态、瞬时画面与近期走向
L1 批次摘要  每归档 20 条追加一句 30~60 字，写进 archive 批次的 digest，只追加不改写
L2 归档原文  本地 SQLite FTS5 + BM25 增量索引检索（memory_recall），命中按天衰减（半衰期 90 天、下限 0.25）
L3 长期档案  关系 / 偏好 / 约定 / 进行中四槽慢变量（每槽 ≤4 条、总数 ≤14 条、≤550 字），未过期条目默认全量注入
L4 记忆笔记  data\memory\notes\*.md，可读可编辑、带版本快照，自动参与每轮检索注入
```

- 一次压缩调用产出三段：`【这一批】` 一句话、`【摘要】` 当前状态、`【事实】` 跨周成立的慢变量事实（没有明确长期变化就留空）。
- **归档不是删除**：轮次打 `archived` 标记后移出上下文，聊天记录照旧可翻。
- **长期档案动静分离与全量注入**：瞬时场景动作归常驻摘要；长期档案只收跨周慢变量，要求写清主语并在校验层拦截瞬时画面与角色自身反应。档案收紧到 14 条 / 550 字以内，通过当轮 `recall_note` 默认全量注入未过期条目（不再靠关键词表漏召回，同时保持系统提示前缀缓存稳定）。
- **事实档案支持更新/删除、即时记住与整表维护**：抽取结果可带 `op`（`update` 要 `target`、`delete` 只要 `target`），`pinned` 永不覆盖或删除；用户说出「记住 / 过敏 / 约好了」等线索时当轮异步写入并推前端支持一键撤销；非钉住条目满 5 条且间隔 ≥2 小时后，自动复用摘要模型整表收口（合并同义重复、保留最新矛盾约定、清理瞬时残留）。
- **进行中 / 约定会过期**：30 / 45 天没再被提到就标 `retired`（不删、面板显示「（已过期）」、不再注入提示词）；这批对话里又提到会自动续命。
- **摘要防漂移**：每次重写会把上一版里的专名（含大写/数字的 ASCII 词、`《书名号》`）写进提示词要求保留，模型漏了还会在代码里补回末尾 —— 不然「用 Tailscale 连 Veyra」会被压成「远程控制桌面」，几轮之后细节就没了。
- **本地零依赖 FTS5 增量索引与快路径**：`recall_index.py` 内置 SQLite FTS5 + BM25，支持 append-only 尾部指纹增量追加、旧库自动补列与 `executemany` 批量写入，单文件与多文件检索统一走 FTS5（单字中文退回线性扫描）。每轮先走零延迟本地实体/直接关键词/笔记快路径，未命中且带旧事暗号时才调小模型改写查询；排序综合 BM25、90 天半衰期时间衰减（最低 0.25，无时间戳的导入副本不打折）、问答配对与长文本降权。
- 摘要调用显式 `thinking="disabled"`：开思考会把 token 烧在推理上，正文变空。
- 文件：`data\memory\{sessions,archive,imported,profiles,notes}\` 与 `data\memory\recall_fts.sqlite3`（全部按人格隔离）。

## 扩展协议（api: 1）

`data\extensions\<名字>\manifest.json` 声明四件事：

| 字段 | 作用 |
|---|---|
| `tools` | 模型能调的工具，`handler` 写 `文件名:函数名` |
| `events` | 自触发时机：`on_start` / `every N 秒` |
| `envPrompt` | 注入系统提示词的一段能力说明 |
| `config` | 声明式配置，界面自动出表单，存 `data\config\extensions.json` |
| `platforms` | 可选，支持的 `sys.platform` 列表（如 `["win32"]`）；不匹配当前系统时自动禁用且不注入模型 |

处理函数可多收一个 `ctx`：

```python
def tick(ctx):
    ctx.say("到点了：喝口水")       # 以她的人设起一轮对话
    ctx.path("state.json")          # 本扩展的数据文件
    ctx.config.get("max_pending")   # 面板里配的值
    ctx.bridge.emit({...})          # 需要推事件/图片给页面时
    ctx.log.info("...")
```

装了不等于启用：默认关，在「扩展」页逐个打开；启用/改配置会重建 Agent，工具表立刻生效。
坏 manifest 只在页面上报错，不影响其他扩展。

## 跑测试与 CI

```powershell
# Windows（推荐：统一门禁，含 Python AST、JS 语法、C# 宿主编译与全量测试）
python tools/check.py
# 若本地放了便携 Python（`.python\`，不随仓库）：.\.python\python.exe tools\check.py

# Linux / macOS（自动跳过 C# 宿主编译）
python3 tools/check.py
```

- GitHub Actions（`.github/workflows/ci.yml`）在 `windows-latest`、`ubuntu-latest`、`macos-latest` 三端矩阵上自动运行 `tools/check.py`。
- 发版：打 `v*` tag 触发 `release.yml`。打之前先把 `mobile\version.json` 的 `versionCode` 加一（本地跑 `mobile\build-apk.ps1` 会自动加），
  否则 `android-apk` 任务会以「versionCode 没有递增」失败 —— 装过旧包的手机会因此认不出新版本。
- 用例数**别在这里抄一份**（数字抄两处就会漂）；当前验收线统一维护在 `docs\NEW-SESSION-PROMPT.md` 铁律 2，由 `app\tests\test_doc_counts.py` 守卫。

### 真对话冒烟

```powershell
python tools/smoke-chat.py
```

测试里的模型全是假的：接口 200、页面能渲染、窗口能开，都不代表**真的能说话**。
宣布"做完了"之前，要么跑一次真对话，要么说明为什么没跑。

## 已知坑

- **便携版 Python 的 `sys.path` 里没有 `app\`**：新入口开头要自己把 `app\` 插到最前面，
  否则 `import agent_core` 会失败或落到别的副本。
- **`NO_PROXY` 里的 `[::1]`**：httpx 0.28 解析不了，报 `InvalidURL: Invalid port: ':1]'`；
  改成 `127.0.0.1,localhost`。
- **Edge 的应用窗口在这台机器上会崩**（页面灰屏）：和 Chrome 要 `--no-sandbox` 同源。
  现在优先 WebView2 宿主，真遇到灰屏用 Chrome 打开黑窗口里打印的地址。
- **MAA 扩展**：MAA 客户端和 Veyra 抢同一个游戏窗口，同时开着她会拒绝跑；
  改完 MAA 配置要退出 MAA 再让她跑（配置可能还没落盘）。
- **星铁扩展（m7a）**：走官方 `m7a.exe`（不需要管理员的 CLI），**判成败看退出码**，
  不要从输出里猜。跑任务要管理员权限：`elevation=task`（用户开过「免 UAC」）不弹窗，`uac` 会弹。
  它和 MAA **共用 `data\config\game-auto.lock`**，两边不会同时跑。
  它的设置是安装目录的 `config.yaml`（413 个键、每个键带中文注释，那份注释就是键 ↔ 中文的映射）；
  `m7a_config` 每次重读磁盘（无缓存），`m7a_set` 受 `feat_config_write` 开关控制（默认关），
  且**定时 / 开机自启 / 完成后关机循环永远不给改**。
- **改完代码要重启**：Python 改动重启 `pythonw.exe`；前端改动刷新页面即可（版本号由服务端按内容哈希自动注入）。
- **`/api/quit` 不会自己关窗口**（2026-11-21 已修）：宿主每 3 秒探 `/api/health`，连续 2 次失败就自退。
  这条探活依赖 `/api/health` 的路径且免令牌 —— 改那个端点时要同步 `tools\webview-host\host.cs`，
  否则窗口会"刚起就退"。
- **中文 JSON 只用「」**：`manifest.json` 的 `envPrompt` 里混进 ASCII 双引号会把 JSON 截断，
  扩展**静默消失**（面板里看不到它，只有 `ConvertFrom-Json` 才报错）。`test_m7a.py` 里有 3 条测试盯着这点。
- **`app_control`（关程序）只按白名单动手**：`_TARGETS` 里没有的进程永远关不掉（还带 `DENY`：
  pythonw / Veyra / explorer / 系统进程）。另外**沙箱里 `CreateToolhelp32Snapshot` 只看到 ~32 个进程**
  （受限视图），在 DSH 沙箱里验证 `app_find` 会误以为"没在跑" —— 要在非沙箱（MCP 的 PowerShell）里验。
- **关 MuMu 必须连主程序一起关**：只关实例（`control … shutdown`）时主窗口 `MuMuNxMain.exe` 还在，
  用户看到窗口没消失就是"没关"。所以还要 `MuMuManager main close`（不行再 `main kill`）。
  更关键的是**报告由 `mumu_report()` 生成**：分项里刻意不出现「全部关闭」四个字，
  那四个字只留给最终结论 —— 2026-11-21 就是因为分项说了"实例已全部关闭"，
  她把半句加工成「模拟器已经全部关掉了」，而主窗口还开着。
- **本地 `.python\`（不随仓库）里需要 python-docx**（`docgen` 扩展要用）：靠 `tools\vendor-docx.py` 从本机别的
  site-packages 拷进去，**每台机器一次**；`.python/` 是 gitignore 的，换机器要重跑。
  那个目录**沙箱写不进去** —— 要用沙箱外的 MCP PowerShell 跑，脚本自带 `--check`。
- **测网络延迟前先看系统代理**：`urllib` 默认走 Windows 系统代理。2026-11-28 开着
  `127.0.0.1:7897` 时云端 TTS 要 4~10 秒，关掉后 1~2.6 秒 —— 那几秒全是 VPN。
  （模型 API 可能需要代理，所以不能全局禁掉；真要禁也只针对国内服务。）
- **带附件的用户消息，正文会进 `turn["content"]`**（模型要读），页面显示的靠
  `services/doc_turn.display_for()` 折叠。改历史渲染时**不要直接吐 content**，否则刷新后整篇 Word 会糊在聊天里。

## 文档索引

| 文件 | 是什么 |
|---|---|
| [docs/使用说明.md](docs/使用说明.md) | 给使用者的完整手册 |
| [伙伴委托 · 七天试用](docs/PERSONAL-AGENT-TRIAL.md) | 跨天跟进、游戏日常、关闭与恢复、试用记录表 |
| [docs/MCP.md](docs/MCP.md) | 接入外部 MCP 服务、导入配置、测试连接与管理工具权限 |
| [docs/DOCGEN.md](docs/DOCGEN.md) | 让她写 Word：标记语法、套模板、保存目录、**来源闸**、搜索三层链 |
| [docs/UI-CODE-MAP.md](docs/UI-CODE-MAP.md) | 前端改动定位表（含 🔒「不能换的行」） |
| [docs/UI-BUTTON-BUBBLE.md](docs/UI-BUTTON-BUBBLE.md) | 只改按钮/气泡时的属性对照表 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层、契约、扩展点、现行目录与事件说明 |
| [docs/archive/appplan.md](docs/archive/appplan.md) | 早期阶段规划归档（Phase 划分，仅作追溯） |
| `docs\handoff\` | 开发交接日志（按日期），从 [docs/handoff/README.md](docs/handoff/README.md) 进；已归档任务单见 [docs/archive/](docs/archive/README.md) |
| [docs/handoff/HANDOFF-T1.md](docs/handoff/HANDOFF-T1.md) | 桌面宿主阶段（Chrome `--no-sandbox` 的由来） |
| [docs/NEW-SESSION-PROMPT.md](docs/NEW-SESSION-PROMPT.md) | 开新开发会话时贴给模型的提示词 |
