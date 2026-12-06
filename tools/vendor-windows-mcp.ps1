param(
    [string]$PythonVersion = "3.14.0",
    [string]$McpVersion = "0.9.1",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "runtime\windows-mcp\python"
$Python = Join-Path $Runtime "python.exe"

if (-not $Force -and (Test-Path $Python)) {
    & $Python -c "import windows_mcp" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "bundled windows-mcp runtime already present"
        exit 0
    }
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "uv not found; install it from https://docs.astral.sh/uv/ first"
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$zip = Join-Path $env:TEMP "python-$PythonVersion-embed-amd64.zip"
$urls = @(
    "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip",
    "https://registry.npmmirror.com/-/binary/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
)
$downloaded = $false
foreach ($url in $urls) {
    try {
        Write-Host "downloading $url"
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 120
        if ((Get-Item $zip).Length -gt 5MB) {
            $downloaded = $true
            break
        }
    } catch {
        Write-Host "  failed: $($_.Exception.Message)"
    }
}
if (-not $downloaded) {
    throw "could not download Python $PythonVersion embeddable zip"
}

if (Test-Path $Runtime) {
    Remove-Item -Recurse -Force $Runtime
}
New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
Expand-Archive -Path $zip -DestinationPath $Runtime -Force
Remove-Item -Force $zip

$pth = Get-ChildItem -Path $Runtime -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) {
    throw "python ._pth not found in $Runtime"
}
(Get-Content $pth.FullName) -replace '^#import site', 'import site' | Set-Content $pth.FullName -Encoding ascii

$Target = Join-Path $Runtime "Lib\site-packages"
Write-Host "installing windows-mcp==$McpVersion into $Target"
& $uv.Source pip install --python $Python --target $Target "windows-mcp==$McpVersion"
if ($LASTEXITCODE -ne 0) {
    throw "uv pip install failed"
}

& $Python -c "import sys, windows_mcp; print('windows-mcp ready on Python', sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) {
    throw "windows_mcp import failed after install"
}
