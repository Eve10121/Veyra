<#
.SYNOPSIS
    修复 / 回滚 DSH 沙箱下 memsearch（Milvus Lite）语义检索被拒的问题。

.DESCRIPTION
    症状：沙箱内执行 memsearch search 报
        PermissionError: [Errno 13] Permission denied: '...\.memsearch\milvus.db\LOCK'

    根因：DSH 沙箱跑在「受限令牌 + Low 完整性级别」下。~/.memsearch 只给了
        CodexSandboxUsers 只读 ACE；milvus.db 目录既没有沙箱 SID 的写 ACE，
        也没有低完整性标签，所以 milvus-lite 启动时写 LOCK 必失败
        （EACCES，不是锁冲突，也不是索引损坏）。

    修法：与 D:\Veyra 工作区同样处理 —— 给 milvus.db 目录加
        S-1-4-712629210-86039295 (Modify + 继承) 和低完整性标签 (OI)(CI)L。
        两条都会自动继承到 LOCK 与 collections / databases / .database-staging。

.PARAMETER Apply
    应用修复（不带参数时的默认动作）。可重复执行。

.PARAMETER Revert
    还原：/reset 恢复继承的 DACL，再把完整性级别改回 Medium。

.PARAMETER Check
    只检查当前状态，不改任何东西。

.PARAMETER DbPath
    Milvus Lite 数据目录，默认 ~\.memsearch\milvus.db。

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\fix-memsearch-acl.ps1 -Check

.NOTES
    必须以「非沙箱」身份运行：在 DSH 里请用 windows-mcp 的 PowerShell，
    或在自己的终端里跑。沙箱内改不了（Modify 不含 WRITE_DAC）。

    某些宿主 PowerShell 禁止直接执行 .ps1，会报
    「AuthorizationManager check failed」；这时用 -File + -ExecutionPolicy Bypass：
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File <本脚本> -Check

    .ps1 必须存成 UTF-8 带 BOM，否则 Windows PowerShell 5.1 按 GBK 读会语法错。
#>
[CmdletBinding(DefaultParameterSetName = 'Apply')]
param(
    [Parameter(ParameterSetName = 'Apply')][switch]$Apply,
    [Parameter(ParameterSetName = 'Revert')][switch]$Revert,
    [Parameter(ParameterSetName = 'Check')][switch]$Check,
    [string]$DbPath = (Join-Path $env:USERPROFILE '.memsearch\milvus.db')
)

$ErrorActionPreference = 'Stop'

# D:\Veyra 上同款的稳定沙箱受限 SID（另一个 S-1-4-* 每次会话会变，授权它没用）
$SandboxSid = 'S-1-4-712629210-86039295'
# 某些沙箱实现按组授权；与工作区保持一致
$GroupName = 'CodexSandboxUsers'

function Show-State {
    param([string]$Path)

    "== $Path =="
    (icacls $Path | Out-String).TrimEnd()

    $text = (icacls $Path | Out-String)
    if ($text -match 'Mandatory Label\\Low Mandatory Level') {
        "完整性级别：Low（沙箱可写）"
    }
    elseif ($text -match 'Mandatory Label\\Medium Mandatory Level') {
        "完整性级别：Medium（沙箱不可写）"
    }
    else {
        "完整性级别：未显式设置（默认 Medium，沙箱不可写）"
    }

    $acl = Get-Acl -LiteralPath $Path
    $hit = $acl.Access | Where-Object { $_.IdentityReference.Value -eq $SandboxSid }
    if ($hit) {
        "沙箱 SID：已授权（$($hit.FileSystemRights)）"
    }
    else {
        "沙箱 SID：未授权（这是沙箱内 search 失败的直接原因）"
    }
    ""
}

if (-not (Test-Path -LiteralPath $DbPath)) {
    throw "找不到 Milvus 数据目录：$DbPath"
}

if ($Check) {
    Show-State -Path $DbPath
    return
}

if ($Revert) {
    icacls $DbPath /reset /T | Out-Null
    icacls $DbPath /setintegritylevel "(OI)(CI)M" | Out-Null
    "已还原：DACL 恢复继承、完整性级别回到 Medium。"
    Show-State -Path $DbPath
    return
}

# --- 应用 ---
$acl = Get-Acl -LiteralPath $DbPath
$sid = New-Object System.Security.Principal.SecurityIdentifier -ArgumentList $SandboxSid

# 先清同名旧规则（可能是只读），再加一条 Modify，保证是写权限
$sidRule = New-Object System.Security.AccessControl.FileSystemAccessRule -ArgumentList `
    $sid, 'Modify', 'ContainerInherit, ObjectInherit', 'None', 'Allow'
$acl.RemoveAccessRuleAll($sidRule) | Out-Null
$acl.AddAccessRule($sidRule) | Out-Null

try {
    $grp = New-Object System.Security.Principal.NTAccount -ArgumentList $GroupName
    $grpRule = New-Object System.Security.AccessControl.FileSystemAccessRule -ArgumentList `
        $grp, 'Modify', 'ContainerInherit, ObjectInherit', 'None', 'Allow'
    $acl.RemoveAccessRuleAll($grpRule) | Out-Null
    $acl.AddAccessRule($grpRule) | Out-Null
}
catch {
    "（跳过组授权：找不到 $GroupName）"
}

Set-Acl -LiteralPath $DbPath -AclObject $acl
icacls $DbPath /setintegritylevel "(OI)(CI)L" | Out-Null

"已应用修复。"
Show-State -Path $DbPath

$lock = Join-Path $DbPath 'LOCK'
if (Test-Path -LiteralPath $lock) {
    "-- LOCK 继承结果 --"
    (icacls $lock | Out-String).TrimEnd()
    ""
}
"验证：在沙箱里跑 memsearch search，不再报 PermissionError 13 即可。"
