# 编译桌面启动器：launcher.cs -> Veyra.exe（无控制台 + 应用图标）
#
#   powershell -ExecutionPolicy Bypass -File tools\build-launcher.ps1
#
# 只用 Windows 自带的 csc，不联网、不装依赖。
#
# 注意：编译出来的 exe 会继承目录的 Low 完整性标签，那样进程会以 Low 运行，
# 托盘图标会加不进任务栏（Shell_NotifyIcon 返回 ACCESS_DENIED）。编译后要补：
#   icacls "<Root>\MineAgent.exe" /setintegritylevel Medium      （需要管理员）

param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = 'Stop'
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "找不到 csc.exe：$csc" }

$icon = Join-Path $Root 'assets\app.ico'
if (-not (Test-Path $icon)) { throw "找不到 $icon（先跑 tools\build-icon.ps1）" }

$out = Join-Path $Root 'Veyra.exe'
Push-Location $Root
try {
    & $csc /nologo /target:winexe /codepage:65001 "/win32icon:$icon" "/out:$out" 'launcher.cs'
    if ($LASTEXITCODE -ne 0) { throw 'csc 编译失败' }
} finally {
    Pop-Location
}
Write-Host "好了：$out"
Write-Host ''
Write-Host '别忘了（管理员）：'
Write-Host "  icacls `"$out`" /setintegritylevel Medium"
