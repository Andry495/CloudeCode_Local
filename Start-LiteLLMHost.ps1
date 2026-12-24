# Ярлык LiteLLM на ПК с моделью. Если есть runtime\listen-lan, шлюз слушает сеть.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
try { $Host.UI.RawUI.WindowTitle = 'CloudCode LiteLLM host' } catch {}

function Test-Http([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

& (Join-Path $Root 'Ensure-PortableRuntime.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Ensure-PortableRuntime failed' }

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }
$port = [int]$Config.port

if (-not (Test-Http "http://127.0.0.1:$ModelPort/health")) {
    Write-Host "Сначала запустите модель: Start-ModelHost.bat"
    exit 1
}

$ui = "http://127.0.0.1:$port/ui/"
if (-not ((Test-Http "http://127.0.0.1:$port/health/liveliness") -and (Test-Http $ui))) {
    Write-Host "Запускаю окно LiteLLM на порту $port..."
    Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root 'serve-gateway.ps1')
    ) -WorkingDirectory $Root | Out-Null
    $deadline = (Get-Date).AddMinutes(8)
    $ready = $false
    while ((Get-Date) -lt $deadline) {
        if ((Test-Http "http://127.0.0.1:$port/health/liveliness") -and (Test-Http $ui)) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) {
        Write-Host "LiteLLM не встал на порту $port. Смотрите его окно."
        exit 1
    }
}

& (Join-Path $Root 'Ensure-LiteLLMAdmin.ps1')
$ensureCode = $LASTEXITCODE
if ($ensureCode -eq 2) {
    Write-Host 'Перезапускаю LiteLLM, чтобы настройки читались из админки...'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'litellm|run_proxy_win|proxy_server' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root 'serve-gateway.ps1')
    ) -WorkingDirectory $Root | Out-Null
    $deadline = (Get-Date).AddMinutes(8)
    $ready = $false
    while ((Get-Date) -lt $deadline) {
        if ((Test-Http "http://127.0.0.1:$port/health/liveliness") -and (Test-Http $ui)) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) {
        Write-Host "LiteLLM не поднялся после перезапуска на порту $port."
        exit 1
    }
    & (Join-Path $Root 'Ensure-LiteLLMAdmin.ps1')
    $ensureCode = $LASTEXITCODE
}
if ($ensureCode -ne 0) {
    Write-Host 'Не удалось выдать ключи LiteLLM.'
    exit 1
}

Write-Host "LiteLLM готов: http://127.0.0.1:$port/"
if (Test-Path (Join-Path $Root 'runtime\listen-lan')) {
    Write-Host "Сеть: шлюз слушает порт $port на всех интерфейсах."
}
exit 0
