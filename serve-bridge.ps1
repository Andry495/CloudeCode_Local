param(
    [Parameter(Position = 0)]
    [ValidateSet('deepseek', 'alice', 'gigachat')]
    [string]$Provider
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$BridgeDir = Join-Path $Root 'workspace\chat-bridge'
if ($Provider) {
    $env:BRIDGE_PROVIDER = $Provider
}

$Python = Join-Path $Root 'runtime\python\python.exe'
if (-not (Test-Path $Python)) {
    Write-Host "Нет runtime\python\python.exe."
    exit 1
}

& $Python (Join-Path $BridgeDir 'bridge.py')
exit $LASTEXITCODE
