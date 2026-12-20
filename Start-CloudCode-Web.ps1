param(
    [Parameter(Position = 0)]
    [ValidateSet('deepseek', 'alice', 'gigachat')]
    [string]$Provider
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$BridgeDir = Join-Path $Root 'workspace\chat-bridge'
$BridgeConfig = Get-Content (Join-Path $BridgeDir 'bridge.json') -Raw | ConvertFrom-Json
$Port = [int]$BridgeConfig.port
$Base = "http://127.0.0.1:$Port"

function Read-Secret([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    if (-not $secure -or $secure.Length -eq 0) { return '' }
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

if (-not $Provider) { $Provider = 'deepseek' }
if ($Provider -eq 'deepseek') {
    $Login = ''
    $Secret = ''
    Write-Host 'DeepSeek возьмёт вход из уже открытого Chrome на этом компьютере.'
    Write-Host 'Если открылась страница Inspect, слева внизу нажмите Remote debugging, не Devices.'
    Write-Host 'Включите Allow remote debugging for this browser instance и затем Allow.'
} elseif ($Provider -eq 'alice') {
    $Login = (Read-Host 'Идентификатор каталога').Trim()
    $Secret = Read-Secret 'API-ключ'
    if (-not $Login -or -not $Secret) {
        Write-Host 'Нужны идентификатор каталога и API-ключ. В файл они не пишутся.'
        exit 1
    }
} else {
    $Login = (Read-Host 'Логин GigaChat, можно пусто').Trim()
    $Secret = Read-Secret 'Ключ авторизации'
    if (-not $Secret) {
        Write-Host 'Нужен ключ авторизации. В файл он не пишется.'
        exit 1
    }
}

$env:PATH = @(
    (Join-Path $Root 'bin'),
    (Join-Path $Root 'runtime\node'),
    (Join-Path $Root 'runtime\python'),
    (Join-Path $Root 'runtime\python\Scripts')
) -join ';' + ';' + $env:PATH
$env:CLAUDE_CONFIG_DIR = Join-Path $Root 'claude-home'
$env:ECC_AGENT_DATA_HOME = $env:CLAUDE_CONFIG_DIR
$env:ANTHROPIC_BASE_URL = $Base
$env:ANTHROPIC_AUTH_TOKEN = 'sk-bridge'
$env:ANTHROPIC_API_KEY = ''
$env:ANTHROPIC_MODEL = $Provider
$env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = '131072'
$env:CLAUDE_CODE_ATTRIBUTION_HEADER = '0'
$env:CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root 'runtime\playwright-browsers'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONUTF8 = '1'

function Test-BridgeReady {
    try {
        $response = Invoke-WebRequest -Uri "$Base/health" -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

if (-not (Test-BridgeReady)) {
    Write-Host "Запускаю конвертер ($Provider), без локальной модели..."
    Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root 'serve-bridge.ps1'),
        '-Provider', $Provider
    ) -WorkingDirectory $Root | Out-Null
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline) {
        if (Test-BridgeReady) { break }
        Start-Sleep -Seconds 1
    }
}
if (-not (Test-BridgeReady)) {
    Write-Host "Конвертер не открыл порт $Port. Смотрите его окно."
    exit 1
}

if ($Provider -eq 'deepseek') {
    Write-Host 'Подключаюсь к уже открытому Chrome. Вход в DeepSeek берётся оттуда.'
}
$payload = @{ provider = $Provider; login = $Login; password = $Secret } | ConvertTo-Json -Compress
$Secret = $null
$Login = $null
try {
    Invoke-RestMethod -Method Post -Uri "$Base/credentials" -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes($payload)) -TimeoutSec 360 | Out-Null
} catch {
    Write-Host 'Вход не выполнен. Логин и пароль в файл не записаны.'
    if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
    exit 1
} finally {
    $payload = $null
}
Write-Host "Claude идёт на $Base, сервис: $Provider. Файл модели не нужен, пароль не сохранён."

$overlayPath = Join-Path $Root 'claude-home\settings.local.json'
$overlay = @{
    bridge = 'chat-bridge'
    env = @{
        ANTHROPIC_BASE_URL = $Base
        ANTHROPIC_AUTH_TOKEN = 'sk-bridge'
        ANTHROPIC_API_KEY = ''
        ANTHROPIC_MODEL = $Provider
        CLAUDE_CODE_MAX_CONTEXT_TOKENS = '131072'
        CLAUDE_CODE_ATTRIBUTION_HEADER = '0'
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
    }
}
[System.IO.File]::WriteAllText(
    $overlayPath,
    ($overlay | ConvertTo-Json -Depth 5),
    [System.Text.UTF8Encoding]::new($false)
)

$packageDir = Join-Path $Root 'runtime\claude\node_modules\@anthropic-ai\claude-code'
$claudeExe = Get-ChildItem $packageDir -Filter 'claude.exe' -Recurse -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\node_modules\\[^\\]+\\node_modules\\' } |
    Select-Object -First 1
try {
    if ($claudeExe) {
        & $claudeExe.FullName --model $Provider --exclude-dynamic-system-prompt-sections @args
        exit $LASTEXITCODE
    }
    $claudeJs = Get-ChildItem $packageDir -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -in @('cli.js', 'claude.js') -and $_.FullName -notmatch '\\node_modules\\[^\\]+\\node_modules\\' } |
        Select-Object -First 1
    if (-not $claudeJs) {
        Write-Host "Claude Code не установлен в runtime\claude."
        exit 1
    }
    & (Join-Path $Root 'runtime\node\node.exe') $claudeJs.FullName --model $Provider --exclude-dynamic-system-prompt-sections @args
    exit $LASTEXITCODE
} finally {
    if (Test-Path $overlayPath) {
        Remove-Item -Path $overlayPath -Force -ErrorAction SilentlyContinue
    }
}
