# WebView2 SDK（随 Veyra 宿主分发）

这里放的是编译 `runtime\webview\Veyra.exe` 需要的三个 WebView2 SDK 组件（.NET Framework 版本）：

| 文件 | 大小 | 作用 |
|---|---|---|
| `Microsoft.Web.WebView2.Core.dll` | 562 KB | WebView2 核心 API |
| `Microsoft.Web.WebView2.WinForms.dll` | 51 KB | WinForms 宿主控件 |
| `WebView2Loader.dll` | 173 KB | 原生装载器 |

- 版本：`1.0.2365.46`
- 来源：Microsoft WebView2 SDK（`Microsoft.Web.WebView2` NuGet 包的 .NET Framework 位）
- 许可：WebView2 SDK 的 **Distributable Code** 条款允许把这几份 DLL 随应用一起分发，不需要额外授权
- 用途：`tools\webview-host\build.ps1` 在 CI / 干净机器上编译宿主时从这里取；本机已装 Office / 游戏时也会优先用这里的副本，保证版本一致

**不包含 `Live2DCubismCore.dll`**：那是 Live2D 自己的许可，只影响「加载 Live2D 模型」这一条路。分件形象（`assets/pet/rig`）和 WebView2 窗口都不需要它；想用 Live2D 模型的话，自行把该 DLL 放进 `runtime\webview\` 即可。
