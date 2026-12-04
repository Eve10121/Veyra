# restart-veyra.ps1 -- safe restart: make sure the OLD window/processes are gone
# before starting a new one.
#
# Why this exists (2026-11-27): a restart that only waited for port 8765 to close
# left the WebView2 host alive, and every new launch opened another window --
# three Veyra windows ended up on screen at once.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\restart-veyra.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\restart-veyra.ps1 -NoStart
#
# ASCII only on purpose: Windows PowerShell 5.1 reads a BOM-less .ps1 as GBK and
# would choke on non-ASCII characters (project rule: .ps1 must be UTF-8 with BOM,
# and this file deliberately avoids the question).

param(
    [int]$QuitWaitSeconds = 15,
    [int]$StartWaitSeconds = 30,
    [switch]$NoStart
)

$ErrorActionPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $Root 'Veyra.exe'))) { $Root = 'D:\Veyra' }
$RootPattern = [regex]::Escape($Root)

function Get-VeyraProcesses {
    # Only Veyra's own executables, matched by where the exe lives.
    # 2026-11-28: this used to match CommandLine too, which killed any other
    # program whose command line mentioned the checkout (in practice the agent
    # harness itself, "DSH NEXT.exe"). Now:
    #   1) name must be python / pythonw / Veyra;
    #   2) ExecutablePath must live under this checkout;
    #   3) never touch shells or anything named *dsh*.
    # NOTE: keep this file ASCII-only. PowerShell 5.1 reads a BOM-less .ps1 as
    # ANSI, and a non-ASCII comment byte can decode into a stray brace/quote.
    # 2026-11-28 (second time): the test runner is also .python\python.exe, so a
    # restart during a test run killed the suite mid-way. Skip anything running
    # run_tests.py.
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python|pythonw|Veyra)\.exe$' -and
        $_.ExecutablePath -and
        ($_.ExecutablePath -match $RootPattern) -and
        ($_.Name -notmatch 'dsh') -and
        ($_.CommandLine -notmatch 'run_tests\.py')
    }
}

function Get-Token {
    $log = Join-Path $Root 'data\logs\desktop.log'
    if (-not (Test-Path $log)) { return '' }
    $hit = Select-String -Path $log -Pattern '8765/\?t=([A-Za-z0-9_-]+)' -AllMatches |
        Select-Object -Last 1
    if ($hit) { return $hit.Matches[0].Groups[1].Value }
    return ''
}

function Test-Port([int]$Port) {
    try {
        return [bool](Test-NetConnection -ComputerName 127.0.0.1 -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue)
    } catch {
        return $false
    }
}

# 1) graceful quit
$token = Get-Token
if ($token) {
    $code = & curl.exe -s -o NUL -w "%{http_code}" -X POST "http://127.0.0.1:8765/api/quit?t=$token"
    "quit http: $code"
} else {
    "quit http: skipped (no token found)"
}

# 2) wait for the server port to close
$deadline = (Get-Date).AddSeconds($QuitWaitSeconds)
while ((Test-Port 8765) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 500 }
"port 8765 closed: $(-not (Test-Port 8765))"

# 3) wait for every process rooted at this checkout (launcher + host + WebView2)
$deadline = (Get-Date).AddSeconds($QuitWaitSeconds)
while ($true) {
    $left = @(Get-VeyraProcesses)
    if ($left.Count -eq 0 -or (Get-Date) -ge $deadline) { break }
    Start-Sleep -Milliseconds 500
}

# 4) force-kill leftovers, then verify the tree is really gone
$left = @(Get-VeyraProcesses)
if ($left.Count -gt 0) {
    "leftover processes: $($left.Count) -- forcing"
    foreach ($proc in $left) { "  kill pid=$($proc.ProcessId) $($proc.Name)" }
    foreach ($proc in $left) { Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}
$left = @(Get-VeyraProcesses)
if ($left.Count -gt 0) {
    foreach ($proc in $left) { "  STILL ALIVE pid=$($proc.ProcessId) $($proc.Name)" }
    throw "old processes are still alive: $($left.Count)"
}
"old processes: 0"

if ($NoStart) { "NoStart given -- done."; exit 0 }

# 5) start exactly one instance
Start-Process (Join-Path $Root 'Veyra.exe') -WorkingDirectory $Root
$deadline = (Get-Date).AddSeconds($StartWaitSeconds)
while ((-not (Test-Port 8765)) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 500 }
"port 8765 up: $(Test-Port 8765)"

# 6) confirm there is exactly one visible window
Start-Sleep -Seconds 3
$wins = @(Get-Process Veyra -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })
"visible windows: $($wins.Count)"
foreach ($win in $wins) { "  pid=$($win.Id) title=$($win.MainWindowTitle)" }
if ($wins.Count -ne 1) { "WARNING: expected exactly 1 window, got $($wins.Count)" }
