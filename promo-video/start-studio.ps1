param(
    [int]$Port = 8788
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PortablePython = Join-Path $RepoRoot ".python\python.exe"

if (Test-Path $PortablePython) {
    $PythonBin = $PortablePython
} else {
    $PythonBin = "python"
}

$Url = "http://127.0.0.1:$Port/promo-video/"
Write-Host "Starting Veyra Promo Studio at $Url"
Write-Host "Press Ctrl+C in this window to stop the local server."

Start-Process $Url
Set-Location $RepoRoot
& $PythonBin -m http.server $Port --bind 127.0.0.1
