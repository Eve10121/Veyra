param(
    [string]$Version = "0.8.5",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".python\python.exe"
if (-not (Test-Path $Python)) {
    throw "missing bundled python: $Python"
}

if (-not $Force) {
    & $Python -c "import windows_mcp" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "windows-mcp already present"
        exit 0
    }
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "uv not found; install it from https://docs.astral.sh/uv/ first"
}

$Target = Join-Path $Root ".python\Lib\site-packages"
Write-Host "installing windows-mcp==$Version into $Target"
& $uv.Source pip install --python $Python --target $Target "windows-mcp==$Version"
if ($LASTEXITCODE -ne 0) {
    throw "uv pip install failed"
}

& $Python -c "import windows_mcp; print('windows-mcp ready')"
if ($LASTEXITCODE -ne 0) {
    throw "windows_mcp import failed after install"
}
