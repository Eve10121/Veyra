# 从一张源图生成全套应用图标：
#   assets\app.ico                        16/32/48/64/128/256（启动器 Veyra.exe + 窗口图标）
#   app\web\static\icons\icon-512.png     PWA / 浏览器
#   app\web\static\icons\icon-192.png     同上（小尺寸）+ apple-touch-icon
#   app\web\static\icons\icon-maskable-512.png  安卓自适应图标
#
#   powershell -ExecutionPolicy Bypass -File tools\build-icon.ps1
#
# 源图优先 assets\icon-source.png；没有就退回 figure.webp/png/jpg。
# 非 PNG（webp）要先用无头 Chrome 渲成 512 PNG —— System.Drawing 读不了 webp；
# 无头 Chrome 在这台机器的沙箱里起不来（HANDOFF §5.3），要不受限的命令才能跑。

param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$assets = Join-Path $Root 'assets'
$icons = Join-Path $Root 'app\web\static\icons'
$source = @('icon-source.png', 'figure.webp', 'figure.png', 'figure.jpg') |
    ForEach-Object { Join-Path $assets $_ } |
    Where-Object { Test-Path $_ } |
    Select-Object -First 1
if (-not $source) { throw "assets\ 里找不到 icon-source.png / figure.webp / figure.png / figure.jpg" }

function Save-Square([string]$srcPath, [int]$size, [string]$outPath, [bool]$opaque, [double]$fill) {
    # 等比缩放 + 居中；$opaque = 铺一层 app 背景色（maskable 用），否则透明底
    $img = [System.Drawing.Image]::FromFile($srcPath)
    try {
        $bmp = New-Object System.Drawing.Bitmap $size, $size
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
            if ($opaque) {
                $g.Clear([System.Drawing.Color]::FromArgb(255, 246, 247, 249))
            } else {
                $g.Clear([System.Drawing.Color]::Transparent)
            }
            $scale = [Math]::Min($size / $img.Width, $size / $img.Height) * $fill
            $w = [Math]::Max(1, [int][Math]::Round($img.Width * $scale))
            $h = [Math]::Max(1, [int][Math]::Round($img.Height * $scale))
            $g.DrawImage($img, [int](($size - $w) / 2), [int](($size - $h) / 2), $w, $h)
        } finally { $g.Dispose() }
        $bmp.Save($outPath, [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
    } finally { $img.Dispose() }
}

$work = Join-Path ([System.IO.Path]::GetTempPath()) 'deepseekagent-icon'
New-Item -ItemType Directory -Path $work -Force | Out-Null

if ($source -match '\.png$') {
    $png = $source
    Write-Host "源图：$source（PNG，直接用）"
} else {
    $chrome = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $chrome) { throw '找不到 Chrome，无法把 webp 渲染成 PNG' }

    $png = Join-Path $work 'icon.png'
    $html = Join-Path $work 'icon.html'
    $uri = ([System.Uri]$source).AbsoluteUri
    # 不用 here-string：这个文件是 LF 换行，PowerShell 5.1 解析 @"..."@ 会炸
    $htmlText = '<!doctype html><html><head><meta charset="utf-8"><style>' +
        'html,body{margin:0;padding:0;background:transparent;width:512px;height:512px;overflow:hidden}' +
        'img{width:100%;height:100%;object-fit:contain;display:block}' +
        '</style></head><body><img src="' + $uri + '" alt=""></body></html>'
    Set-Content -Path $html -Value $htmlText -Encoding UTF8

    Write-Host "渲染 $source -> $png"
    # Chrome 会把 "bytes written" 写到 stderr；PowerShell 会把它当错误，这里显式放过
    $chromeLog = Join-Path $work 'chrome.log'
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $chrome --headless=new --disable-gpu --hide-scrollbars --default-background-color=00000000 `
        --screenshot="$png" --window-size=512,512 --user-data-dir="$work\profile" `
        --no-first-run ([System.Uri]$html).AbsoluteUri 2>&1 | Out-File -FilePath $chromeLog -Encoding UTF8
    $ErrorActionPreference = $previous
    if (-not (Test-Path $png)) {
        Get-Content $chromeLog -ErrorAction SilentlyContinue | Select-Object -Last 5 | Write-Host
        throw '无头 Chrome 没生成 PNG'
    }
}

$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$tool = Join-Path $work 'makeicon.exe'
& $csc /nologo /target:exe /out:"$tool" /r:System.Drawing.dll (Join-Path $PSScriptRoot 'makeicon.cs')
if ($LASTEXITCODE -ne 0) { throw 'csc 编译 makeicon.cs 失败' }

& $tool $png (Join-Path $assets 'app.ico')
if ($LASTEXITCODE -ne 0) { throw '生成 ico 失败' }

Save-Square $png 512 (Join-Path $icons 'icon-512.png') $false 1.0
Save-Square $png 192 (Join-Path $icons 'icon-192.png') $false 1.0
Save-Square $png 512 (Join-Path $icons 'icon-maskable-512.png') $true 0.78

Write-Host "好了："
Write-Host "  $(Join-Path $assets 'app.ico')"
Write-Host "  $(Join-Path $icons 'icon-512.png')"
Write-Host "  $(Join-Path $icons 'icon-192.png')"
Write-Host "  $(Join-Path $icons 'icon-maskable-512.png')"
Write-Host ''
Write-Host '别忘了重新编译启动器（图标是在编译时嵌进去的）：'
Write-Host '  powershell -ExecutionPolicy Bypass -File tools\build-launcher.ps1'
