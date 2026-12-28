# 打一个手机端安装包，并把发版信息写到 dist\version.json
# （服务端 GET /api/app/version 就读这一份，手机上的壳拿它跟自己的 versionCode 比）
#
# 用法：
#   .\build-apk.ps1                          # versionCode 自动 +1，重打包
#   .\build-apk.ps1 -Notes "修了切后台掉线"   # 顺便写一句更新说明（手机弹窗里显示）
#   .\build-apk.ps1 -NoBump                  # 不升版本号，只重打（调试用）
param(
    [string]$Notes = "",
    [switch]$NoBump
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$versionFile = Join-Path $here 'version.json'
$dist = Join-Path $here 'dist'
$apkSrc = Join-Path $here 'android\app\build\outputs\apk\debug\app-debug.apk'
$apkOut = Join-Path $dist 'veyra-debug.apk'

# —— 版本号 ——
$meta = Get-Content $versionFile -Raw -Encoding utf8 | ConvertFrom-Json
$code = [int]$meta.versionCode
if (-not $NoBump) { $code = $code + 1 }
$name = [string]$meta.versionName
if (-not $name) { $name = '1.0' }
$noteText = if ($Notes) { $Notes } else { [string]$meta.notes }

# —— 构建链（都指到项目目录里的那一套）——
$jdk = Get-ChildItem (Join-Path $here '.toolchain') -Directory -Filter 'jdk-*' |
    Select-Object -First 1
if (-not $jdk) { throw "找不到 .toolchain\jdk-*，先跑一遍安装步骤" }
$env:JAVA_HOME = $jdk.FullName
$env:ANDROID_HOME = Join-Path $here '.toolchain\android-sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:ANDROID_USER_HOME = Join-Path $here '.toolchain\android-home'
$env:GRADLE_USER_HOME = Join-Path $here '.toolchain\gradle-home'
# AGP 的 compressDebugAssets 会在 java.io.tmpdir 里建临时文件；本机 %TEMP% 带沙箱 ACL
# 时那一步会抛 java.nio.file.AccessDeniedException（2026-12-13 实测），指到项目内目录即可
$gradleTmp = Join-Path $here '.toolchain\tmp'
New-Item -ItemType Directory -Force -Path $gradleTmp | Out-Null
$env:GRADLE_OPTS = "-Djava.io.tmpdir=$gradleTmp"

Write-Host "打包 v$name（versionCode=$code）…" -ForegroundColor Cyan
# 同步共享剧场前端（app\web\static\theater\）到 mobile\www\theater\，保证 PC 与手机离线端共用同一份代码
$sharedTheater = Join-Path (Split-Path $here -Parent) 'app\web\static\theater'
$wwwTheater = Join-Path $here 'www\theater'
if (Test-Path $sharedTheater) {
    New-Item -ItemType Directory -Force -Path $wwwTheater | Out-Null
    Copy-Item (Join-Path $sharedTheater '*') $wwwTheater -Recurse -Force
}
# 同步连接页与离线剧场目录到 Android assets，避免打进旧页面
$publicDir = Join-Path $here 'android\app\src\main\assets\public'
# 本地打包不运行 cap sync。同步 Android 日志配置，避免调试包记录含凭据的桥接参数。
Copy-Item -LiteralPath (Join-Path $here 'capacitor.config.json') -Destination (Join-Path $here 'android\app\src\main\assets\capacitor.config.json') -Force
$wwwIndex = Join-Path $here 'www\index.html'
$publicIndex = Join-Path $publicDir 'index.html'
if (Test-Path $wwwIndex) {
    Copy-Item $wwwIndex $publicIndex -Force
}
$publicTheater = Join-Path $publicDir 'theater'
if (Test-Path $wwwTheater) {
    New-Item -ItemType Directory -Force -Path $publicTheater | Out-Null
    Copy-Item (Join-Path $wwwTheater '*') $publicTheater -Recurse -Force
}
Push-Location (Join-Path $here 'android')
$prevEap = $ErrorActionPreference
try {
    # Gradle 在这个环境里会往 stderr 吐一句文件监视器起不来的告警
    # （Couldn't open current thread, error = 5，不影响构建）。
    # EAP=Stop 时那行会把脚本直接打断，所以这一段只看退出码。
    $ErrorActionPreference = 'Continue'
    & .\gradlew.bat assembleDebug "--no-daemon" "-PveyraVersionCode=$code" "-PveyraVersionName=$name" --console=plain
    $gradleExit = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $prevEap
    Pop-Location
}
if ($gradleExit -ne 0) { throw "gradle 失败（exit $gradleExit）" }

# —— 产物 + 发版信息 ——
New-Item -ItemType Directory -Force -Path $dist | Out-Null
Copy-Item $apkSrc $apkOut -Force
$size = (Get-Item $apkOut).Length
$hash = (Get-FileHash $apkOut -Algorithm SHA256).Hash.ToLower()
$builtAt = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')

$release = [ordered]@{
    versionCode = $code
    versionName = $name
    notes       = $noteText
    size        = $size
    sha256      = $hash
    builtAt     = $builtAt
}
# 不带 BOM：Python 那边用 utf-8-sig 读，带不带都能吃，但写干净点更好
$noBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $dist 'version.json'), ($release | ConvertTo-Json), $noBom)

# 源码里的版本号跟着走，下次再 +1
[System.IO.File]::WriteAllText($versionFile, ([ordered]@{ versionCode = $code; versionName = $name; notes = $noteText } | ConvertTo-Json), $noBom)

Write-Host ""
Write-Host "OK  $apkOut" -ForegroundColor Green
Write-Host ("    {0:N2} MB  sha256 {1}…" -f ($size / 1MB), $hash.Substring(0, 12))
Write-Host "    手机上下次打开 app 会提示更新（如果它还是旧版本）"
