$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
& (Join-Path $Root 'Ensure-PortableRuntime.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Ensure-PortableRuntime failed' }
& (Join-Path $Root 'serve-postgres.ps1')

$env:PATH = @(
    (Join-Path $Root 'runtime\node'),
    (Join-Path $Root 'runtime\python'),
    (Join-Path $Root 'runtime\python\Scripts')
) -join ';' + ';' + $env:PATH
$env:DATABASE_URL = 'postgresql://postgres@127.0.0.1:5433/litellm'
$env:LITELLM_UI_PATH = Join-Path $Root 'workspace\litellm\ui'
$env:UI_USERNAME = 'admin'
$env:UI_PASSWORD = [string]$Config.apiKey
$env:DISABLE_ADMIN_UI = 'False'

$port = [int]$Config.port
$uiUp = $false
try {
    $ui = Invoke-WebRequest -Uri "http://127.0.0.1:$port/ui/" -UseBasicParsing -TimeoutSec 3
    $uiUp = ($ui.StatusCode -eq 200)
} catch {}
if (-not $uiUp) {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'gateway\.py|litellm' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root 'serve-gateway-admin.ps1')
    ) -WorkingDirectory $Root | Out-Null
    $deadline = (Get-Date).AddMinutes(6)
    $ready = $false
    while ((Get-Date) -lt $deadline) {
        try {
            $live = Invoke-WebRequest -Uri "http://127.0.0.1:$port/health/liveliness" -UseBasicParsing -TimeoutSec 2
            $page = Invoke-WebRequest -Uri "http://127.0.0.1:$port/ui/" -UseBasicParsing -TimeoutSec 3
            if ($live.StatusCode -eq 200 -and $page.StatusCode -eq 200) { $ready = $true; break }
        } catch {}
        Start-Sleep -Seconds 2
    }
    if (-not $ready) { throw "Админка LiteLLM не поднялась на порту $port" }
}

& (Join-Path $Root 'Start-CloudCode.ps1') @args
exit $LASTEXITCODE
