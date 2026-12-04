# 交接：把网页对话封装成桌面 App（T1）

> 写给**新会话**。读完这一份就够，不需要重读 `agent/` 内核和 `dispatcher.py`。
> 上一阶段（把 QQ 机器人内核抽成 Agent）已经完成并全绿，不要回退它。

## 0. 一句话目标

把现在已经能用的本地网页对话，封装成**双击就开、关窗就退**的桌面程序：

```
DeepSeekAgent.exe ──► pythonw（无控制台）──► 本地服务 ──► Chrome 应用窗口（无地址栏）
```

**T1 不引入任何需要联网安装的依赖**（这台机器没有 pip）。只用 Windows 自带的 `csc.exe` + 已有的 Chrome。

## 1. 现状（已核实）

工作区 `D:\Veyra`（git 仓库，HEAD `a32138b`）：

| 路径 | 内容 |
|---|---|
| `app\qqbot\` | 原 QQ 机器人（改造过的副本，只在接 QQ 时才用） |
| `agent\` | Agent 内核：`context` / `agent` / `persona` / `tools` / `pre_actions` / `memory` |
| `app\chat_web.py` | **本地网页对话服务**（标准库 `http.server` + SSE），本次改造对象 |
| `app\web\chat.html` | 单文件前端（无 npm、无外部请求） |
| `app\chat_local.py` | 终端对话（同一套内核，另一个渠道） |
| `app\agent_setup.py` | 把 `Settings` 装配成 Agent，两个本地入口共用 |
| `app\.env` | 配置（含真实 API key，已 gitignore） |
| `assets\figure.webp` | 大肥鱼的透明底立绘（头像/空状态/图标都用它） |
| `data\` | 会话、日志、浏览器 profile（已 gitignore） |
| `.python\` | 便携版 Python 3.12 + 依赖（**没有 pip、没有 ensurepip**） |

### 启动方式（现状）

```powershell
Set-Location D:\Veyra\app
& 'D:\Veyra\.python\python.exe' chat_web.py      # 8765，自动开 Chrome 应用窗口
```

或双击 `app\网页对话.cmd`。

### `chat_web.py` 已经有的行为

- 端口默认 `127.0.0.1:8765`，被占用时自动顺延
- **单实例**：端口上已有本程序 → 只打开窗口，然后自己退出
- 打开窗口的顺序：**Chrome 应用窗口 → Edge → 系统默认浏览器**
- 日志：`data\logs\chat_web.log`；会话：`data\sessions\`（相对 `SESSION_DIR` 会被改到这里）
- 端点：`/`、`/api/meta`、`/api/history`、`/api/events`(SSE)、`/api/send`、`/api/reset`、`/api/sticker`、`/avatar.png`

## 2. T1 要做什么（验收标准）

1. 双击 `DeepSeekAgent.exe`：**不出现任何控制台窗口**
2. 1–3 秒内出现 Chrome 应用窗口（无地址栏），页面正常渲染
3. 窗口/任务栏图标是大肥鱼的立绘
4. **关掉这个窗口 → 服务在 ~15 秒内退出**（任务管理器里 `pythonw.exe` 消失）
5. 重复双击：不启动第二个服务，只把已有窗口叫出来
6. 桌面和开始菜单有快捷方式
7. 整个文件夹拷到别的路径能跑（至少测一次含中文的路径）
8. `app\tests\run_tests.py` 仍然 **524/524**
9. 现有命令行用法不破坏（`chat_web.py`、`chat_local.py` 单独跑仍可用）

## 3. 实现建议

### 3.1 心跳退出（最关键）

页面现在不会定期报到，所以服务不知道窗口关没关。做法：

1. `chat.html`：每 2 秒 `POST /api/ping`（页面 `visibilitychange` 时也发一次）
2. `chat_web.py`：
   - 新增 `/api/ping`，记录 `last_ping = time.monotonic()`
   - 新增 `--exit-if-idle <秒>`（默认关闭；launcher 启动时传 15）
   - 后台线程每 3 秒检查：`已连过至少一个页面` 且 `超过 15 秒没 ping` → `server.shutdown()` + 退出
   - 注意：**只在实际收到过 ping 之后才启用**，否则命令行 `--no-open` 调试会被误杀
3. 这样“用户在普通 Chrome 标签页里手动打开”也能保活；关标签页同样会退出

### 3.2 启动器 `launcher.cs`（用 Windows 自带的 csc 编译）

- 极简 WinForms 或控制台程序，`WinMain` 里：
  - 单实例检查可以交给 `chat_web.py`（已有），launcher 只管启动
  - `CreateProcess` 启动 `..\.python\pythonw.exe desktop.pyw`（工作目录设为 launcher 所在目录）
  - 立即退出（不等待），这样双击后不留进程
- 编译：
  ```powershell
  & 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe' /target:winexe /win32icon:app.ico /out:DeepSeekAgent.exe launcher.cs
  ```
- 目录：`DeepSeekAgent.exe` 放工作区根（和 `.python\`、`app\`、`assets\`、`data\` 平级）

### 3.3 `desktop.pyw`

- `pythonw` 运行（无控制台）
- 内部：`os.chdir(APP_DIR)` → 起 `chat_web`（可以直接 `import chat_web; chat_web.main([...])`，传 `--no-open --exit-if-idle 15`，窗口由它自己开）
- 异常写 `data\logs\desktop.log`

### 3.4 图标 `.ico`

立绘是 `.webp`，**System.Drawing 读不了 webp**。可行路径：

1. 无头 Chrome 把一张只包含该图片的 HTML 渲染成 512×512 PNG：
   `chrome --headless=new --disable-gpu --screenshot=icon.png --window-size=512,512 file:///.../icon.html`
2. 用 PowerShell/C# 的 `System.Drawing` 读 PNG → `GetHicon`/`Icon.FromHandle` 生成多尺寸 ico（16/32/48/64/128/256），写 `assets\app.ico`
3. launcher 用 `/win32icon`，快捷方式指向 exe 即可继承

### 3.5 快捷方式

```powershell
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut("$env:USERPROFILE\Desktop\大肥鱼.lnk")
$sc.TargetPath = "D:\Veyra\DeepSeekAgent.exe"
$sc.WorkingDirectory = "D:\Veyra"
$sc.IconLocation = "D:\Veyra\DeepSeekAgent.exe,0"
$sc.Save()
```

开始菜单同理（`$env:APPDATA\Microsoft\Windows\Start Menu\Programs`）。

## 4. 硬约束

- **不要动 `agent\` 内核**，也不要改 `app\qqbot\`（除非 T1 必需，且必须说明理由）
- **不改测试**；每完成一块跑一次全量测试，必须 524/524
- `D:\qqpet` **只读**，一个字节都不许写
- T1 不联网装依赖（没有 pip）；只用 `csc.exe`、Chrome、现有 Python
- 现有命令行入口（`chat_web.py` / `chat_local.py` / `main.py`）行为不能变
- 运行时数据只写 `data\`，不要往 `app\` 里写

## 5. 这台机器的坑（都踩过）

1. **便携 Python 的 `_pth` 不含脚本目录**，也不会加 app 目录 → 每个入口脚本开头要
   `sys.path.insert(0, APP_DIR)`（`main.py` / `chat_local.py` / `chat_web.py` 都有先例）
2. **没有 pip、没有 ensurepip**，`python -m pip` 直接报错
3. **沙箱里 Chrome/Edge 起不来**（crashpad `OpenProcess` 拒绝访问）→ 需要不受限命令才能实测浏览器行为；
   无头截图同理（`--headless=new` 也要不受限）
4. **`Get-NetTCPConnection` / `Get-CimInstance` 在沙箱里不可靠**（会假报“没在监听”/空结果）→
   判断服务是否在跑，用 `Invoke-WebRequest http://127.0.0.1:8765/api/meta` 或 Python 的 socket
5. **Edge 的应用窗口在这台机器上渲染进程会崩**（标题显示「已崩溃」，页面全灰）→ 已改成 Chrome 优先
6. **`.cmd` 必须单行 ASCII**：之前多行 + 中文 + `chcp` 曾让 cmd 把 `cd /d` 解析成 `d`；
   现在 `网页对话.cmd` 是单行，`.gitattributes` 里也锁了 `*.cmd text eol=crlf`
7. **Windows 的 `mimetypes` 不认识 `.webp`**，会把图片当 `image/png` 发 → Chrome 不渲染；
   `chat_web.py` 里已用显式 `IMAGE_MIME` 表修掉，别再改回 `mimetypes.guess_type`
8. `app\` 目录的写权限不稳（历史 ACL 问题），所以会话/日志都挪到了 `data\`
9. 页面用了 `backdrop-filter`，无头截图要用 `--disable-gpu` 才稳

## 6. 验证命令

```powershell
# 服务是否在跑（最可靠）
Invoke-WebRequest http://127.0.0.1:8765/api/meta -UseBasicParsing

# 起了几个 python
Get-Process pythonw,python -ErrorAction SilentlyContinue

# 全量测试（必须在 app 目录下）
Set-Location D:\Veyra\app
$env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\app\tests\run_tests.py'
```

## 7. 省 token 的建议

- 只读这一份 + 需要改的那个文件；**不要**重读 `app\qqbot\dispatcher.py`（1800 行）、`app\tests\` 全量
- 不要 `Get-ChildItem -Recurse` 整个工作区（`data\browser-chrome` 里有几千个文件）
- 改完一块就跑测试，不要攒到最后

## 8. 交接开场提示（可直接粘给新会话）

> 我要把 `D:\Veyra` 里的本地网页对话封装成桌面程序（T1）。
> 请先完整读 `D:\Veyra\HANDOFF-T1.md`，按里面的「T1 验收标准」和「实现建议」做。
> 硬约束：不引入需要联网安装的依赖（没有 pip，只用 Windows 自带的 csc + 已有 Chrome）；
> 不动 `agent\` 内核；不改测试；`D:\qqpet` 只读；每完成一块跑一次全量测试，必须 524/524。
> 这台机器的坑都写在 HANDOFF-T1.md 第 5 节，先看再动手。做完先给我看验收结果。

## 9. 实测补记（2026-10-22 晚，T1 实施期间）

**Chrome 从 Python 启动必须加 `--no-sandbox`，否则进程秒退。** 两个会话各自独立复现：

| 启动参数 | 结果 |
|---|---|
| 默认（沙箱开） | 进程立即退出，退出码 `2147483651` = `0x80000003`（STATUS_BREAKPOINT）；profile 里只剩 Crashpad 文件，窗口不出现 |
| `--no-sandbox` | 正常存活、窗口打开 |

复现脚本（约 20 行）：用 `subprocess.Popen` 启动 Chrome，`--user-data-dir` 指向工作区内的临时目录，
`--app=about:blank`，等 7 秒后看 `poll()`。两条腿各跑一次即可。

结论与取舍：

- 这不是 GPU 问题，也不是 Edge 专有——是这台机器上 Chromium 子进程**沙箱初始化失败**。
  之前 README 里“Edge 渲染进程崩溃”的判断不完整，本质相同。
- 该窗口只加载 `127.0.0.1` 的本地页面、不访问外网、用独立 profile，因此 `--no-sandbox`
  对“本机自用”是可接受的降级；**但要写进 README，且 T3 对外分发前必须重新评估**
  （届时换 WebView2/pywebview 宿主，或在不触发该问题的机器上验证）。
- `--test-type` 用来去掉“不受支持的命令行标记”黄条；它同时会关掉一些安全检查，同样只在本地页面场景可接受。
- 启动参数集中在一处常量里，并把实际使用的参数打印进 `data\logs\`，方便以后排查。
- 所有启动路径（launcher / desktop / 回退分支）参数必须一致，别只改一处。

## 10. 路线图：T1 / T2 / T3 的边界

> **本轮只做 T1。** T2 / T3 是留档，不要提前动，否则预算和风险都会失控。

| 阶段 | 目标 | 关键工作 | 前置条件 | 量级 |
|---|---|---|---|---|
| **T1**（本轮） | 双击 exe → 无控制台 + Chrome 应用窗口，关窗即退 | `launcher.cs` + `.ico` + 心跳退出 + 快捷方式 | 无（`csc.exe`、Chrome 已具备） | 2–3 小时 |
| **T2** | 像样的桌面小产品 | 原生窗口（pywebview / WebView2）、托盘、开机自启、设置页（模型 / key / 人设 / 立绘）、首次引导、安装包 | **需要 pip**（本机没有，要先联网引导）；pywebview 还要 pythonnet | 8–12 人日 |
| **T3** | 对外分发 | 代码签名证书、自动更新、崩溃上报、杀软误报处理、隐私说明、跨平台 | T2 完成 + 证书 + 分发渠道 | 3–6 周 |

### 阶段之间的硬规则

1. **T1 允许 `--no-sandbox`**（本机自用，理由见 §9）；**T2 就要评估换成 WebView2 宿主**，
   **T3 必须去掉**——对外发布的 exe 不能带这个降级。
2. **T2 开始前先验证 pip**：能引导成功再谈 pywebview / PyInstaller；装不上就停在 T1。
   T1 的价值不依赖 T2，它是一个可以长期用的终点。
3. **T3 的钱不在代码**：OV 证书约 ¥2–4k/年、EV 约 ¥4–8k/年，加上杀软误报逐个提白；
   没做好签名的 exe，用户下载时会被 SmartScreen 拦。
4. 每一阶段结束都要：跑通验收、更新 README、单独提交；不要跨阶段混着改。
5. 数据目录（`data\`）的兼容性从 T1 就要守住：升级只换程序，不覆盖 `data\`。


