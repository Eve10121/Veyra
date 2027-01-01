param(
    [string]$PythonVersion = "3.14.0",
    [string]$McpVersion = "0.9.1",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "runtime\windows-mcp\python"
$Python = Join-Path $Runtime "python.exe"
$Probe = Join-Path $PSScriptRoot "check_windows_mcp.py"

function Install-McpConsentWindow {
    # The embeddable distribution omits Tk. Windows-MCP 0.9.1 starts its
    # consent dialog with this exact interpreter in isolated mode.
    $version = & $Python -I -B -c "import platform; print(platform.python_version())"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
        throw "Cannot identify the Windows-MCP Python version"
    }
    $work = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
    try {
        $msi = Join-Path $work.FullName "tcltk.msi"
        $extract = Join-Path $work.FullName "files"
        $url = "https://www.python.org/ftp/python/$version/amd64/tcltk.msi"
        Invoke-WebRequest -Uri $url -OutFile $msi -UseBasicParsing -TimeoutSec 120
        $signature = Get-AuthenticodeSignature -LiteralPath $msi
        if ($signature.Status -ne 'Valid' -or
            $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Python Software Foundation') {
            throw "Invalid Python Software Foundation signature on tcltk.msi"
        }
        # Administrative extraction only. Do not install into system Python.
        $argsLine = '/a "{0}" /qn TARGETDIR="{1}"' -f $msi, $extract
        $proc = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList $argsLine -WindowStyle Hidden -PassThru -Wait
        if ($proc.ExitCode -ne 0) { throw "Tcl/Tk extraction failed ($($proc.ExitCode))" }
        Copy-Item -Path "$extract\DLLs\*" -Destination $Runtime -Force
        Copy-Item -LiteralPath "$extract\Lib\tkinter" -Destination "$Runtime\Lib\site-packages" -Recurse -Force
        Copy-Item -LiteralPath "$extract\tcl" -Destination $Runtime -Recurse -Force
    } finally {
        if ($work.Parent.FullName -eq (Get-Item -LiteralPath $env:TEMP).FullName) {
            Remove-Item -LiteralPath $work.FullName -Recurse -Force
        }
    }
    & $Python -I -B $Probe
    if ($LASTEXITCODE -ne 0) { throw "Windows-MCP consent window unavailable" }
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if (-not $Force -and (Test-Path $Python)) {
    & $Python -c "import windows_mcp" 2>$null
    if ($LASTEXITCODE -eq 0) {
        & $Python -I -B $Probe
        if ($LASTEXITCODE -ne 0) { Install-McpConsentWindow }
        Write-Host "bundled windows-mcp runtime already present"
        exit 0
    }
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "uv not found; install it from https://docs.astral.sh/uv/ first"
}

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
Install-McpConsentWindow
