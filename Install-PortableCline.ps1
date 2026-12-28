param(
    [switch]$ConfigOnly
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$ClineHome = Join-Path $Root 'runtime\cline-home'
$ClinePkg = Join-Path $Root 'runtime\cline'
$NodeDir = Join-Path $Root 'runtime\node'
$NodeExe = Join-Path $NodeDir 'node.exe'
$NpmCmd = Join-Path $NodeDir 'npm.cmd'
$NpmCache = Join-Path $Root 'downloads\npm-cache'

function Get-RouteInfo {
    $info = @{ GatewayHost = '127.0.0.1'; RemoteRoot = '' }
    $routePath = Join-Path $Root 'route.json'
    if (Test-Path -LiteralPath $routePath) {
        try {
            $route = Get-Content -LiteralPath $routePath -Raw | ConvertFrom-Json
            if ($route.gatewayHost) { $info.GatewayHost = [string]$route.gatewayHost }
            if ($route.remoteRoot) { $info.RemoteRoot = [string]$route.remoteRoot }
        } catch {}
    }
    return $info
}

function Get-ModelConfig {
    $route = Get-RouteInfo
    $cfgPath = Join-Path $Root 'model.json'
    if ($route.RemoteRoot -and (Test-Path -LiteralPath (Join-Path $route.RemoteRoot 'model.json'))) {
        $cfgPath = Join-Path $route.RemoteRoot 'model.json'
    }
    return Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json
}

function Write-ClineProviderConfig {
    $Config = Get-ModelConfig
    $route = Get-RouteInfo
    $agentKey = [string]$Config.apiKey
    $keyFile = Join-Path $Root 'runtime\litellm-agent-keys.json'
    if ($route.RemoteRoot) {
        $remoteKeys = Join-Path $route.RemoteRoot 'runtime\litellm-agent-keys.json'
        if (Test-Path -LiteralPath $remoteKeys) { $keyFile = $remoteKeys }
    }
    if (Test-Path $keyFile) {
        try {
            $saved = Get-Content $keyFile -Raw | ConvertFrom-Json
            if ($saved.cline) { $agentKey = [string]$saved.cline }
        } catch {}
    }
    $ClaudeContext = 57344
    if ($Config.PSObject.Properties.Name -contains 'claudeContext') {
        $ClaudeContext = [int]$Config.claudeContext
    }
    $planPath = Join-Path $Root 'runtime\model-profile.json'
    if ($route.RemoteRoot) {
        $remotePlan = Join-Path $route.RemoteRoot 'runtime\model-profile.json'
        if (Test-Path -LiteralPath $remotePlan) { $planPath = $remotePlan }
    }
    if (Test-Path $planPath) {
        try {
            $plan = Get-Content $planPath -Raw | ConvertFrom-Json
            if ($plan.Context) { $ClaudeContext = [int]$plan.Context }
            elseif ($plan.ClaudeContext) { $ClaudeContext = [int]$plan.ClaudeContext }
        } catch {}
    }
    $gatewayHost = [string]$route.GatewayHost
    if (-not $gatewayHost) { $gatewayHost = '127.0.0.1' }
    $settingsDir = Join-Path $ClineHome 'data\settings'
    New-Item -ItemType Directory -Force -Path $settingsDir | Out-Null
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    $rootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
    $providers = @{
        version = 1
        lastUsedProvider = 'openai-compatible'
        providers = @{
            'openai-compatible' = @{
                settings = @{
                    provider = 'openai-compatible'
                    client = 'openai-compatible'
                    protocol = 'openai-chat'
                    baseUrl = "http://${gatewayHost}:$($Config.port)/v1"
                    apiKey = $agentKey
                    model = $Config.alias
                    contextWindow = $ClaudeContext
                }
                updatedAt = $stamp
                tokenSource = 'manual'
            }
        }
    }
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText(
        (Join-Path $settingsDir 'providers.json'),
        ($providers | ConvertTo-Json -Depth 8),
        $utf8
    )
    $leanPromptPath = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
    $customInstructions = ''
    if (Test-Path $leanPromptPath) {
        $customInstructions = (Get-Content $leanPromptPath -Raw).Trim()
    }
    $global = @{
        useCompactPrompt = $true
        preferredLanguage = 'ru'
        customInstructions = $customInstructions
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $settingsDir 'global-settings.json'),
        ($global | ConvertTo-Json -Depth 5),
        $utf8
    )
    # Exact path match: Cline may edit this CloudCode folder without a trust prompt.
    $trusted = @{
        trustedWorkspaces = @($rootPath)
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $settingsDir 'trusted-workspaces.json'),
        ($trusted | ConvertTo-Json -Depth 4),
        $utf8
    )
    # Локальный агент: выключить апселл ClinePass (флаг тянется с хаба, кэш перезаписываем).
    $cacheDir = Join-Path $ClineHome 'data\cache'
    New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
    $flags = @{
        version = 2
        updatedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        userId = $null
        flagsPayload = @{
            featureFlags = @{
                'ext-cline-pass' = $false
                'code-cloud-agents' = $false
                'code-onboarding-github' = $false
                'CLINE_COMPOSIO_BETA' = $false
                'cloud-computer-use' = $false
            }
            featureFlagPayloads = @{}
        }
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $cacheDir 'feature-flags.json'),
        ($flags | ConvertTo-Json -Depth 6),
        $utf8
    )
}

function Find-ClineLaunch {
    $candidates = @(
        (Join-Path $ClinePkg 'node_modules\@cline\cli-windows-x64\bin\cline.exe'),
        (Join-Path $ClinePkg 'node_modules\cline\bin\cline.exe'),
        (Join-Path $ClinePkg 'node_modules\.bin\cline.cmd')
    )
    foreach ($path in $candidates) {
        if (Test-Path $path) { return $path }
    }
    $found = Get-ChildItem $ClinePkg -Recurse -Filter 'cline.exe' -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($found) { return $found.FullName }
    $shim = Join-Path $ClinePkg 'node_modules\cline\bin\cline'
    if ((Test-Path $shim) -and (Test-Path $NodeExe)) {
        return $shim
    }
    return $null
}

function Ensure-ClineCli {
    $existing = Find-ClineLaunch
    if ($existing -and $existing.EndsWith('.exe')) { return $existing }
    if (-not (Test-Path $NodeExe)) {
        throw "Нет runtime\node\node.exe — без него Cline CLI не поставить в эту папку."
    }
    if (-not (Test-Path $NpmCmd)) {
        throw "Нет runtime\node\npm.cmd"
    }
    New-Item -ItemType Directory -Force -Path $ClinePkg, $NpmCache | Out-Null
    $env:PATH = $NodeDir + ';' + $env:PATH
    $env:npm_config_cache = $NpmCache
    $env:npm_config_update_notifier = 'false'
    Write-Host "Ставлю Cline CLI в runtime\cline (npm, без глобальной установки)..."
    Push-Location $ClinePkg
    try {
        if (-not (Test-Path (Join-Path $ClinePkg 'package.json'))) {
            Set-Content -Path (Join-Path $ClinePkg 'package.json') -Value '{"name":"cloudcode-cline","private":true}' -Encoding ASCII
        }
        & $NpmCmd install cline@latest @cline/cli-windows-x64@latest --no-fund --no-audit --omit=dev --ignore-scripts
        if ($LASTEXITCODE -ne 0) {
            throw "npm install cline завершился с кодом $LASTEXITCODE"
        }
        $post = Join-Path $ClinePkg 'node_modules\cline\postinstall.mjs'
        if (Test-Path $post) {
            & $NodeExe $post
        }
    } finally {
        Pop-Location
    }
    $launch = Find-ClineLaunch
    if (-not $launch) {
        throw "После npm install не найден cline.exe в runtime\cline"
    }
    return $launch
}

# Старый portable VS Code из ранней попытки — снести, если вдруг остался.
foreach ($path in @(
    (Join-Path $Root 'runtime\vscode'),
    (Join-Path $Root 'downloads\vscode-win32-x64-archive.zip'),
    (Join-Path $Root 'downloads\saoudrizwan.claude-dev.vsix'),
    (Join-Path $Root 'downloads\vscode-extract')
)) {
    if (Test-Path $path) {
        Write-Host "Удаляю остаток VS Code: $path"
        Remove-Item $path -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($ConfigOnly) {
    New-Item -ItemType Directory -Force -Path $ClineHome | Out-Null
    Write-ClineProviderConfig
    exit 0
}

Write-Host "Портативный Cline CLI в этой папке (редактор не нужен)."
New-Item -ItemType Directory -Force -Path $ClineHome | Out-Null
$launch = Ensure-ClineCli
Write-ClineProviderConfig
Write-Host "Готово."
Write-Host "Запуск:  $launch"
Write-Host "Конфиг:  $ClineHome"
Write-Host "Провайдер: OpenAI Compatible → шлюз из model.json"
exit 0
