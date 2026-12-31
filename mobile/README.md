# Veyra 手机端（Capacitor 壳）

把电脑上那份页面装进一个真正的 Android app。**不复制 UI**：app 里就是 WebView
加载 `http(s)://<电脑>/` 的同一个 `chat.html` + `app.js`，所以电脑那边改完，
手机端下次打开就是新的，不存在两份前端。

## 它比 PWA 多什么

- 前后台切换由原生兜一层：`MainActivity.onResume` 直接调页面里的
  `window.veyraResync()`（`app.js` 里挂的），WebView 不给 `visibilitychange` 也不会掉线。
- **后台通知**：`VeyraNotifyService` 是前台服务（`dataSync`），用 `HttpURLConnection`
  自己挂着 `GET /api/events`（头 `X-Auth-Token`），收到 `type=reply` 就发通知。
  app 在前台时不发（页面自己会显示）。常驻通知上点「断开」可以停掉，省电。
- 令牌和地址存在原生 SharedPreferences 里（`CapacitorStorage` / `server_url`），
  不用每次从 URL 带。

## 打包与自我更新

```powershell
.\build-apk.ps1 -Notes "这次改了什么"     # versionCode 自动 +1，产物进 dist\
.\build-apk.ps1 -NoBump                  # 不升版本号，只重打（调试用）
```

`dist\version.json` 是发版信息，服务端 `GET /api/app/version` 就读它；
手机上的壳启动 / 回前台时比一次 `versionCode`，比本地大就弹窗提示，
点「更新」→ 带令牌下 `/api/app/apk` → 调系统安装器（第一次会问「允许 Veyra 安装应用」）。

> 只改电脑端在线页面（`chat.html` / `app.js`）时不用打包。连接页、内置离线剧场和原生代码随 APK 分发，
> 修改后需重新打包才能在手机上生效。构建脚本会将 `app/web/static/theater/` 同步到 `mobile/www/theater/`，勿直接改同步副本。

在「剧场设置 → 外观」中切换配色和明暗。连接页与离线剧场共用本机的 `veyra_offline_theme`（默认 `studio`）
和 `veyra_offline_mode`（默认 `system`）。旧版保存在主题键中的明暗偏好会自动迁移。

## 已知取舍

1. 常驻通知一直在（Android 前台服务的硬要求）；停了就没有后台通知。
2. 换服务器地址要重启 app —— 服务只在断开重连时才重读地址。
3. 通知对「电脑上正在聊的那一轮」也会响：当前会话是全局的，分不出是哪端发的。
4. `dataSync` 类型的前台服务在 Android 15+ 有每天 6 小时的累计上限。


## 目录

```
mobile/
  www/index.html          首启的连接页：填「习惯 → 手机访问」里那条 HTTPS 地址
  capacitor.config.json   appId / webDir / 允许导航的域
  android/                cap add android 生成的原生工程（要提交）
  .toolchain/             本地 JDK21 + Android SDK（不进版本库，见 .gitignore）
  tools/fetch.mjs         下载器（这台机器上 curl/PS 的 schannel 拿不到凭证，只有 Node 能连外网）
```

## 构建（全部在项目目录里，不动系统）

```powershell
$env:JAVA_HOME = 'D:\Veyra\mobile\.toolchain\jdk-21*'      # 实际目录名见 .toolchain
$env:ANDROID_HOME = 'D:\Veyra\mobile\.toolchain\android-sdk'
$env:GRADLE_USER_HOME = 'D:\Veyra\mobile\.toolchain\gradle-home'
cd D:\Veyra\mobile\android
.\gradlew.bat assembleDebug
# 产物：app\build\outputs\apk\debug\app-debug.apk
```

装到手机（无线调试，手机和电脑在同一个 Wi-Fi / Tailscale 下）。手机开「无线调试」后
电脑这边能自动发现，不用手输 IP：

```powershell
adb mdns services                      # 找到 _adb-tls-pairing / _adb-tls-connect 两个服务
adb pair 192.168.10.43:42917 123456    # 端口和 6 位码来自手机「使用配对码配对设备」
adb connect 192.168.10.43:41135        # connect 端口跟 pair 端口不一样
adb install -r dist\veyra-debug.apk
```

> vivo / 部分国产机装包时会弹「是否允许安装」，不点会报
> `INSTALL_FAILED_ABORTED: User rejected permissions`，重试一次即可。

装好第一次打开是连接页：去电脑的 Veyra「习惯 → 手机访问」复制 **HTTPS（可安装）** 那条整链接
（带 `?t=`），粘进去点「保存并连接」。之后每次打开都直接进对话。

## SSE 解析的桌面测试

通知链路最容易「装上去不响还查不出来」，所以地址解析和分帧逻辑抽成了纯 Java 的
`Sse.java`，可以在桌面 JVM 上直接验（不需要手机、不需要 Android SDK）：

```powershell
node tools\sse-smoke\server.mjs 18099
# 另开一个窗口
$jdk = '.toolchain\jdk-21.0.13+9\bin'
& "$jdk\javac.exe" -encoding UTF-8 -d tools\sse-smoke\out `
    android\app\src\main\java\com\veyra\app\Sse.java `
    tools\sse-smoke\SseSmoke.java tools\sse-smoke\SseLive.java

# 1) 地址解析 + 分帧（对假服务端）
& "$jdk\java.exe" -cp tools\sse-smoke\out com.veyra.app.SseSmoke http://127.0.0.1:18099/api/events

# 2) 真服务端握手（把 ?t= 换成电脑上的令牌）
& "$jdk\java.exe" -cp tools\sse-smoke\out com.veyra.app.SseLive "http://127.0.0.1:8765/?t=<token>"
```

`SseSmoke` 期望 `parse OK` + `frames=3` + `OK`（冒号保活帧不算、多行 data 用 `\n` 拼、中文原样）；
`SseLive` 期望 `HTTP 200` 加「8 秒内连接一直挂着」。
