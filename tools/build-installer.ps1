<#
.SYNOPSIS
    构建 Veyra Windows 便携包（zip）与 Inno Setup 单文件安装包（exe）。

.DESCRIPTION
    1. 在 dist\veyra-win64 组装干净的分发目录（剔除个人数据 data\memory、data\config、
       data\logs、app\.env、测试目录与缓存）；
    2. 生成 dist\Veyra-<Version>-win64-portable.zip；
    3. 若本机或 CI 安装了 Inno Setup (ISCC.exe)，编译 installer\veyra.iss 生成
       dist\Veyra-<Version>-win64-setup.exe。
#>

param(
    [string]$Version = "",
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

if (-not $Version) {
    $pyproject = Get-Content (Join-Path $Root "pyproject.toml") -Raw -Encoding UTF8
    if ($pyproject -match '(?m)^version\s*=\s*"([^"]+)"') {
        $Version = $Matches[1]
    } else {
        $Version = "0.1.0"
    }
}

$distDir = Join-Path $Root "dist"
$stageDir = Join-Path $distDir "veyra-win64"

if (Test-Path $stageDir) {
    Remove-Item -Recurse -Force $stageDir
}
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null

# 1. 启动器与入口
$launcher = Join-Path $Root "Veyra.exe"
if (-not (Test-Path $launcher)) {
    Write-Host "未找到 Veyra.exe，先编译启动器..."
    & powershell -ExecutionPolicy Bypass -File (Join-Path $Root "tools\build-launcher.ps1") -Root $Root
}
Copy-Item $launcher (Join-Path $stageDir "Veyra.exe") -Force
Copy-Item (Join-Path $Root "desktop.pyw") (Join-Path $stageDir "desktop.pyw") -Force
Copy-Item (Join-Path $Root "README.md") (Join-Path $stageDir "README.md") -Force

# 2. app/（严格排除 .env、tests 与 __pycache__）
$appDst = Join-Path $stageDir "app"
New-Item -ItemType Directory -Force -Path $appDst | Out-Null
Get-ChildItem -Path (Join-Path $Root "app") -Force | ForEach-Object {
    if ($_.Name -in @(".env", "tests", "__pycache__")) { return }
    Copy-Item $_.FullName (Join-Path $appDst $_.Name) -Recurse -Force
}
Get-ChildItem -Path $appDst -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force

# 3. assets/ 与干净的内置 data/extensions/
Copy-Item (Join-Path $Root "assets") (Join-Path $stageDir "assets") -Recurse -Force
$extDst = Join-Path $stageDir "data\extensions"
New-Item -ItemType Directory -Force -Path $extDst | Out-Null
Get-ChildItem -Path (Join-Path $Root "data\extensions") -Directory | ForEach-Object {
    $target = Join-Path $extDst $_.Name
    Copy-Item $_.FullName $target -Recurse -Force
    $extData = Join-Path $target "data"
    if (Test-Path $extData) { Remove-Item -Recurse -Force $extData }
}
Get-ChildItem -Path $extDst -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force

# 4. 嵌入式 .python/ 运行时（排除 __pycache__）
$pySrc = Join-Path $Root ".python"
if (-not (Test-Path (Join-Path $pySrc "python.exe"))) {
    throw "未找到嵌入式 Python 运行时：$pySrc"
}
$pyDst = Join-Path $stageDir ".python"
Copy-Item $pySrc $pyDst -Recurse -Force
Get-ChildItem -Path $pyDst -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force

# 4b. 独立的 Windows-MCP 运行时（Python 3.14 + windows-mcp）必须存在
$wmPy = Join-Path $Root "runtime\windows-mcp\python\python.exe"
if (-not (Test-Path $wmPy)) {
    throw "缺少内置 Windows-MCP 运行时：先运行 tools\\vendor-windows-mcp.ps1（需要 uv 和网络）"
}
& $wmPy -I -B (Join-Path $PSScriptRoot "check_windows_mcp.py")
if ($LASTEXITCODE -ne 0) {
    throw "内置 Windows-MCP 或授权窗口不可用，请重跑 tools\vendor-windows-mcp.ps1"
}

# 5. 可选：WebView2 宿主二进制（排除 userdata*、*.log、*.bak*）
$wvSrc = Join-Path $Root "runtime\webview"
if (Test-Path (Join-Path $wvSrc "Veyra.exe")) {
    $wvDst = Join-Path $stageDir "runtime\webview"
    New-Item -ItemType Directory -Force -Path $wvDst | Out-Null
    $wvKeep = @(
        "Veyra.exe",
        "WebView2Loader.dll",
        "Microsoft.Web.WebView2.Core.dll",
        "Microsoft.Web.WebView2.WinForms.dll",
        "Live2DCubismCore.dll"
    )
    foreach ($file in $wvKeep) {
        $srcFile = Join-Path $wvSrc $file
        if (Test-Path $srcFile) {
            Copy-Item $srcFile (Join-Path $wvDst $file) -Force
        }
    }
}

# 5b. 可选：独立的 windows-mcp.exe（以后有单文件二进制时原地带上）
$wmSrc = Join-Path $Root "runtime\windows-mcp"
if (Test-Path $wmSrc) {
    $wmDst = Join-Path $stageDir "runtime\windows-mcp"
    New-Item -ItemType Directory -Force -Path $wmDst | Out-Null
    Copy-Item (Join-Path $wmSrc "*") $wmDst -Recurse -Force
}

# 6. 生成便携版 zip
$zipPath = Join-Path $distDir "Veyra-$Version-win64-portable.zip"
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
Compress-Archive -Path (Join-Path $stageDir "*") -DestinationPath $zipPath -CompressionLevel Optimal
Write-Host "便携包已生成：$zipPath"

# 7. 若存在 Inno Setup 编译器，生成单文件安装程序
if (-not $SkipInstaller) {
    $iscc = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        foreach ($cand in $candidates) {
            if (Test-Path $cand) { $iscc = $cand; break }
        }
    } else {
        $iscc = $iscc.Source
    }

    if ($iscc) {
        $iss = Join-Path $Root "installer\veyra.iss"
        & $iscc "/DAppVersion=$Version" "/DStageDir=$stageDir" "/DOutputDir=$distDir" $iss
        if ($LASTEXITCODE -ne 0) { throw "ISCC 编译安装包失败" }
        Write-Host "安装包已生成：$(Join-Path $distDir "Veyra-$Version-win64-setup.exe")"
    } else {
        Write-Host "未检测到 Inno Setup (ISCC.exe)，已跳过 .exe 安装包编译，仅输出便携 zip。"
    }
}
