# Build the WebView2 host (runtime\webview\Veyra.exe).
#
# Offline by design: the WebView2 SDK DLLs are borrowed from software already
# installed on this machine. The Office / Power Query copy is the .NET Framework
# flavour that classic csc.exe can consume; game-bundled copies are .NET Core and
# fail with CS0012. The WebView2 *Runtime* itself ships with Windows 11.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\webview-host\build.ps1
#
# Output: runtime\webview\  (gitignored: exe + 3 DLLs + userdata + log)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$out = Join-Path $root 'runtime\webview'
$lib = Join-Path $out 'lib'
New-Item -ItemType Directory -Force -Path $lib | Out-Null

$sources = @(
    'C:\Program Files\Microsoft Office\root\Office16\ADDINS\Microsoft Power Query for Excel Integrated\bin',
    'C:\Program Files\Java\latest\jdk-26\Wuthering Waves\3.0.1.0'
)
$needed = @(
    'Microsoft.Web.WebView2.Core.dll',
    'Microsoft.Web.WebView2.WinForms.dll',
    'WebView2Loader.dll'
)

$src = $null
foreach ($candidate in $sources) {
    if (-not (Test-Path $candidate)) { continue }
    $complete = $true
    foreach ($name in $needed) {
        if (-not (Test-Path (Join-Path $candidate $name))) { $complete = $false }
    }
    if ($complete) { $src = $candidate; break }
}
if (-not $src) {
    # SDK 源找不到也没关系：只要目标目录里已经有这三个 DLL，就不影响编译
    $missing = @()
    foreach ($name in $needed) {
        if (-not (Test-Path (Join-Path $lib $name))) { $missing += $name }
    }
    if ($missing.Count -eq 0) {
        Write-Host 'SDK source not found, but runtime\webview\lib already has all DLLs — skipping copy.' -ForegroundColor Yellow
    } else {
        Write-Host ('ERROR: no complete WebView2 SDK found, and lib is missing: ' + ($missing -join ', ')) -ForegroundColor Red
        Write-Host 'Checked:'
        $sources | ForEach-Object { Write-Host "  $_" }
        Write-Host 'Install the WebView2 SDK or point $sources at a copy.'
        exit 1
    }
} else {
    Write-Host "SDK source : $src"
}

# 只在目标缺失时拷：这些 DLL 版本稳定，每次重拷会踩"文件被占用"
# （桌宠或 msedgewebview2 子进程正拿着它），把整个编译一起拖死。
if ($src) {
    foreach ($name in $needed) {
        foreach ($dst in @((Join-Path $out $name), (Join-Path $lib $name))) {
            if (Test-Path $dst) { continue }
            try { Copy-Item (Join-Path $src $name) $dst -Force }
            catch { Write-Host "WARN: 拷 $name 失败：$($_.Exception.Message)" -ForegroundColor Yellow }
        }
    }
}

$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {
    Write-Host "ERROR: csc.exe not found: $csc" -ForegroundColor Red
    exit 1
}

# WPF 的 WIC 解码器（读 WebP 的 alpha）需要这三个；它们不在 GAC 的默认搜索路径里，
# 必须给完整路径，否则 csc 报 CS0006。
$fxRef = 'C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8'
foreach ($name in @('PresentationCore.dll', 'WindowsBase.dll', 'System.Xaml.dll')) {
    if (-not (Test-Path (Join-Path $fxRef $name))) {
        Write-Host "ERROR: missing reference assembly: $fxRef\$name" -ForegroundColor Red
        exit 1
    }
}

Push-Location $out
try {
    & $csc /nologo /target:winexe /platform:x64 /codepage:65001 /out:Veyra-next.exe `
        /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
        "/r:$fxRef\PresentationCore.dll" "/r:$fxRef\WindowsBase.dll" "/r:$fxRef\System.Xaml.dll" `
        "/r:$lib\Microsoft.Web.WebView2.Core.dll" `
        "/r:$lib\Microsoft.Web.WebView2.WinForms.dll" `
        (Join-Path $PSScriptRoot 'host.cs') `
        (Join-Path $PSScriptRoot 'petwindow.cs') `
        (Join-Path $PSScriptRoot 'petrig.cs') `
        (Join-Path $PSScriptRoot 'rigrender.cs') `
        (Join-Path $PSScriptRoot 'live2d.cs') `
        (Join-Path $PSScriptRoot 'physics.cs')
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: csc failed with exit code $LASTEXITCODE" -ForegroundColor Red
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}

$exe = Join-Path $out 'Veyra-next.exe'
Write-Host "built      : $exe"
Write-Host ''
Write-Host '换文件（新 exe 会继承目录的 Low 标签，必须打 Medium，否则托盘图标消失）：' -ForegroundColor Yellow
Write-Host "  Copy-Item '$exe' '$(Join-Path $out 'Veyra.exe')' -Force"
Write-Host "  icacls '$(Join-Path $out 'Veyra.exe')' /setintegritylevel Medium"
Write-Host "  (Get-FileHash '$(Join-Path $out 'Veyra.exe')').Hash -eq (Get-FileHash '$exe').Hash"
Write-Host ''
Write-Host 'try it:'
Write-Host "  & '$root\.python\python.exe' 'app\chat_web.py' --window-host webview"
Write-Host '  (or --window-host auto;  --window-host chrome forces the old browser window)'
