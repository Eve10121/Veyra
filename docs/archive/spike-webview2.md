# WebView2 宿主 spike（2026-10-23）

## 一句话结论

**能换，而且不用联网、不用装依赖。** 用本机已有的 WebView2 Runtime + Office 自带的 .NET Framework 版 SDK，
`csc.exe` 现场编出一个 8.7KB 的宿主 exe；SSE、麦克风、关窗退出三项全过，真实页面渲染与 Chrome 一致，
全程 **零 Chrome 进程**。

## 环境（实测）

| 项 | 值 |
|---|---|
| WebView2 Runtime | `155.0.4283.62`（`C:\Program Files (x86)\Microsoft\EdgeWebView\Application`）|
| 可用的 SDK | `Microsoft.Web.WebView2` **1.0.2365.46**（.NET Framework 版，来自 Office Power Query）|
| 编译器 | `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe` |
| `dotnet` CLI | 没有（也不需要）|
| pip 依赖 | 无（`pywebview` / `pythonnet` / `comtypes` 都没装，也不需要）|

## 踩到的坑

1. **游戏自带的 WebView2 SDK 是 .NET Core 版**，`csc /r:` 直接报 `CS0012`（引 `System.Runtime 4.2.1.0`）。
   《鸣潮》和 Office 各带一套：Office 那份才是 .NET Framework 版，经典 `csc` 能消费。
   `tools\webview-spike\stage.ps1` 按「Office → 游戏」顺序找，找到哪套用哪套。
2. **SDK 比 Runtime 老不影响**（2365 vs 155）：WebView2 向后兼容，实测启动正常。
3. **宿主是 `winexe`，没有控制台**：诊断必须落文件。spike 里所有关键事件写 `webview-host.log`，
   否则「窗口没起来」时无从查起——这正是上一轮 Chrome 那个坑的同类问题。

## 实测结果

| 验证项 | 结果 |
|---|---|
| 宿主编译 | 8,704 字节，`csc` 现场编，零网络 |
| 冷启动出窗 | **0.27 秒**（探针页）/ **0.27 秒**（真实页面）|
| SSE 长连接 | 13 秒收到 13 条消息，无断线、无重连 |
| getUserMedia | 拿到真麦克风「默认值 - 麦克风 (Senary Audio)」，1 track；权限走 `PermissionRequested` 自动放行 |
| 页面主线程 | 每秒 tick，连续 12 次 |
| 关窗退出 | 宿主 **0.22 秒**退出，页面事件流随即结束 |
| 残留进程 | **0**（残留的 `msedgewebview2` 都是 Windows 搜索自己的）|
| 真实页面保活 | 页面心跳让 `--exit-if-idle 15` 的服务活过 20 秒 |
| 关窗后服务退出 | **17.0 秒**（15 秒阈值 + 轮询粒度）|
| Chrome 依赖 | **0 个 chrome 进程** |

证据截图：`.testtmp\webview-spike\app-in-webview.png`（真实页面在 WebView2 里的渲染）。
`reports.jsonl` 是探针事件流水（`sse_open` / `sse_msg` ×13 / `mic_ok` / `tick` ×12）。

## 这对产品意味着什么

1. **`--no-sandbox` 的安全债随 Chrome 一起消失** —— 换宿主前那条「T3 分发前必须重新评估」的警告不再需要。
2. 窗口从「浏览器的应用窗口」变成自己的 `Form`：标题、图标、置前、托盘、通知都能自己控制。
3. `window.host` 那个空壳终于能真做——`mic` / `notify` / `pickFile` 用 `AddHostObjectToScript` 接。

## 产品化（已完成，2026-10-23）

- `app\host_webview.py`：Python 侧负责「能不能用 + 拉起 + 等窗口」，与 `window_host` 同契约。
- **开关叫 `--window-host`**，不是 `--host`（`--host` 早就是监听地址了，加参时踩过一次 argparse 冲突）：
  `auto`（默认，有宿主就用）/ `webview` / `chrome`。
- 宿主补完了：`DocumentTitleChanged → Form.Text`、`assets\app.ico`、深色标题栏 + Win11 圆角、高 DPI。
- 构建：`tools\webview-host\build.ps1` → 输出到 `runtime\webview\`（已在 `.gitignore` 里）。
- 缺 exe 或 DLL 时 `available()` 为 False，自动退回 Chrome，并写一条 warning 日志。

## 还没做的

1. 单实例置前已经能跨宿主工作（`focus_window` 两种窗口类都试），但**没做端到端回归**——
   两个宿主各开一次再重复双击，需要人工确认置前而不是新开窗。
2. `window.host` 桥（mic / notify / pickFile）还是空的；麦克风能力已验证可用，但页面还没接。
3. 分发要带上 `runtime\webview\` 那 4 个文件；目标机需要 WebView2 Runtime（Win11 自带）。

## 复现

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\webview-spike\stage.ps1
& '.python\python.exe' tools\webview-spike\probe.py 8899
& '.testtmp\webview-spike\dsa-webview.exe' 'http://127.0.0.1:8899/' probe
# 真实页面：
& '.testtmp\webview-spike\dsa-webview.exe' "http://127.0.0.1:8765/?t=$((Get-Content data\config\server.token -Raw).Trim())" app
```
