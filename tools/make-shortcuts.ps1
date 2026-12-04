# 建桌面 + 开始菜单快捷方式（T1 验收第 6 条）。
#
#   powershell -ExecutionPolicy Bypass -File tools\make-shortcuts.ps1
#   powershell -ExecutionPolicy Bypass -File tools\make-shortcuts.ps1 -Root 'E:\别的路径\deepseekagent'
#
# 文件夹整体拷走后重新跑一次即可，快捷方式会指向新位置。

param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [string]$Name = 'Veyra'
)

$ErrorActionPreference = 'Stop'
$exe = Join-Path $Root 'Veyra.exe'
if (-not (Test-Path $exe)) { throw "找不到 $exe（先编译 launcher.cs，见 README「桌面版」）" }

# 图标指向 exe（不要指 assets\app.ico：2026-11-09 实测那样 Shell 读不出来，
# 快捷方式会变成一张空白纸）。换图标后如果桌面还是旧的，清图标缓存 + 重启 Explorer。
$iconLocation = "$exe,0"
Write-Host "图标：$iconLocation"

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs')
)) {
    $lnk = Join-Path $dir "$Name.lnk"
    $sc = $shell.CreateShortcut($lnk)
    $sc.TargetPath = $exe
    $sc.WorkingDirectory = $Root
    $sc.Description = 'Veyra · 本地对话'
    # 图标单独兜底：2026-11-19 改名当口这一步抛 ArgumentException，脚本在 Save
    # 之前就中止，桌面那条留下旧图标、开始菜单那条整个没更新。图标失败不该连累
    # 目标与工作目录，故先设其余属性，图标失败只告警，仍保存。
    try {
        $sc.IconLocation = $iconLocation
    } catch {
        Write-Warning "图标设置失败（$iconLocation），仍保存其余属性：$($_.Exception.Message)"
        try { $sc.IconLocation = '' } catch { }
    }
    $sc.Save()
    Write-Host "已建：$lnk"
}
