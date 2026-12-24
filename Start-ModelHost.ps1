# Ярлык модели на ПК с видеокартой. LiteLLM этим скриптом не стартует.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
try { $Host.UI.RawUI.WindowTitle = 'CloudCode model host' } catch {}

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

& (Join-Path $Root 'Select-LocalModel.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Select-LocalModel failed' }

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }

if (Test-Http "http://127.0.0.1:$ModelPort/health") {
    Write-Host "Модель уже отвечает на порту $ModelPort."
    exit 0
}

Write-Host "Запускаю окно модели на порту $ModelPort..."
Start-Process -FilePath 'powershell.exe' -ArgumentList @(
    '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
    '-File', (Join-Path $Root 'serve-model.ps1')
) -WorkingDirectory $Root | Out-Null

$deadline = (Get-Date).AddMinutes(12)
while ((Get-Date) -lt $deadline) {
    if (Test-Http "http://127.0.0.1:$ModelPort/health") {
        Write-Host "Модель готова: $($Config.alias)"
        exit 0
    }
    Start-Sleep -Seconds 3
}
Write-Host "Модель не ответила на порту $ModelPort. Смотрите её окно."
exit 1
