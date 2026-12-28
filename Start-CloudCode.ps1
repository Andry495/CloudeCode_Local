$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Agent = 'claude'
$PassArgs = @($args)
if ($PassArgs.Count -gt 0 -and ($PassArgs[0] -eq 'claude' -or $PassArgs[0] -eq 'cline')) {
    $Agent = $PassArgs[0].ToLowerInvariant()
    if ($PassArgs.Count -gt 1) {
        $PassArgs = $PassArgs[1..($PassArgs.Count - 1)]
    } else {
        $PassArgs = @()
    }
} elseif ($PassArgs.Count -eq 0 -and [Environment]::UserInteractive) {
    Write-Host ''
    Write-Host 'Агент для этой локальной модели:'
    Write-Host '  1) Claude Code  — терминал в этой папке (по умолчанию)'
    Write-Host '  2) Cline        — портативный Cline CLI в терминале'
    Write-Host 'Оба агента ходят в LiteLLM на :8080, пока модель считает промпт.'
    $choice = Read-Host 'Номер (Enter = 1)'
    if ($choice -eq '2' -or $choice -eq 'cline') { $Agent = 'cline' }
}

function Repair-MovedPaths {
    $markerPath = Join-Path $Root '.install-root'
    $current = $Root.TrimEnd('\')
    if (-not (Test-Path $markerPath)) {
        Set-Content -Path $markerPath -Value $current -Encoding ASCII
        return
    }
    $old = (Get-Content -Path $markerPath -Raw).Trim().TrimEnd('\')
    if (-not $old -or ($old -eq $current)) {
        Set-Content -Path $markerPath -Value $current -Encoding ASCII
        return
    }

    Write-Host "Папка перенесена. Обновляю пути:"
    Write-Host "  $old"
    Write-Host "  $current"
    $oldJson = $old.Replace('\', '\\')
    $newJson = $current.Replace('\', '\\')
    $oldFwd = $old.Replace('\', '/')
    $newFwd = $current.Replace('\', '/')
    $roots = @(
        (Join-Path $Root 'claude-home'),
        (Join-Path $Root '.claude'),
        (Join-Path $Root 'bin'),
        (Join-Path $Root 'templates')
    )
    $files = @()
    foreach ($dir in $roots) {
        if (Test-Path $dir) {
            $files += Get-ChildItem -Path $dir -Recurse -File -ErrorAction SilentlyContinue
        }
    }
    foreach ($name in @('.mcp.json', 'CLAUDE.md', 'model.json', 'Start-CloudCode.ps1', 'serve-model.ps1')) {
        $path = Join-Path $Root $name
        if (Test-Path $path) { $files += Get-Item $path }
    }
    $seen = @{}
    foreach ($file in $files) {
        if ($seen.ContainsKey($file.FullName)) { continue }
        $seen[$file.FullName] = $true
        if ($file.Length -gt 5MB) { continue }
        if ($file.FullName -match '\\node_modules\\|\\.git\\|\\models\\') { continue }
        $text = [System.IO.File]::ReadAllText($file.FullName)
        $updated = $text.Replace($oldJson, $newJson).Replace($oldFwd, $newFwd).Replace($old, $current)
        $updated = [regex]::Replace($updated, '[A-Za-z0-9+/]{16,}={0,2}', {
            param($match)
            try {
                $decoded = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($match.Value))
            } catch {
                return $match.Value
            }
            if ($decoded -notlike "*${old}*") { return $match.Value }
            $replaced = $decoded.Replace($old, $current)
            return [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($replaced))
        })
        if ($updated -ne $text) {
            $utf8 = New-Object System.Text.UTF8Encoding $false
            [System.IO.File]::WriteAllText($file.FullName, $updated, $utf8)
        }
    }
    Set-Content -Path $markerPath -Value $current -Encoding ASCII
}

Repair-MovedPaths

$GatewayHost = '127.0.0.1'
$ClientOnly = $false
$RemoteRoot = ''
$routePath = Join-Path $Root 'route.json'
if (Test-Path -LiteralPath $routePath) {
    try {
        $route = Get-Content -LiteralPath $routePath -Raw | ConvertFrom-Json
        if ($route.gatewayHost) { $GatewayHost = [string]$route.gatewayHost }
        if ($route.remoteRoot) { $RemoteRoot = [string]$route.remoteRoot }
    } catch {}
}
$localHosts = @('127.0.0.1', 'localhost', $env:COMPUTERNAME)
if ($env:COMPUTERNAME) { $localHosts += "$($env:COMPUTERNAME).BYTPLAST.LOCAL" }
$gwLower = $GatewayHost.ToLowerInvariant()
$isLocalGw = $false
foreach ($h in $localHosts) {
    if ($h -and ($gwLower -eq ([string]$h).ToLowerInvariant())) { $isLocalGw = $true }
}
if ($GatewayHost -and -not $isLocalGw) { $ClientOnly = $true }

if (-not $ClientOnly) {
    & (Join-Path $Root 'Ensure-PortableRuntime.ps1')
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Не удалось доставить portable-компоненты в папку проекта.'
        exit 1
    }
    & (Join-Path $Root 'Select-LocalModel.ps1')
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Не удалось выбрать локальную модель под это железо.'
        exit 1
    }
} else {
    Write-Host "Клиентский режим: модель и LiteLLM на $GatewayHost, здесь только агент."
    $localClaudeExe = Join-Path $Root 'runtime\claude\node_modules\@anthropic-ai\claude-code\bin\claude.exe'
    if (-not (Test-Path -LiteralPath $localClaudeExe) -and $RemoteRoot) {
        $remoteClaudeDir = Join-Path $RemoteRoot 'runtime\claude'
        $remoteClaudeExe = Join-Path $remoteClaudeDir 'node_modules\@anthropic-ai\claude-code\bin\claude.exe'
        if (Test-Path -LiteralPath $remoteClaudeExe) {
            Write-Host "Копирую Claude Code с $GatewayHost в runtime\claude..."
            $localClaudeDir = Join-Path $Root 'runtime\claude'
            New-Item -ItemType Directory -Force -Path $localClaudeDir | Out-Null
            & robocopy.exe $remoteClaudeDir $localClaudeDir /E /NFL /NDL /NJH /NJS /nc /ns /np | Out-Null
            if ($LASTEXITCODE -ge 8) {
                Write-Host "Не удалось скопировать Claude Code с $GatewayHost."
                exit 1
            }
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Root 'runtime\node\node.exe'))) {
        Write-Host 'На этом ПК нужен runtime\node для запуска агента.'
        exit 1
    }
}


$overlay = Join-Path $Root 'claude-home\settings.local.json'
if (Test-Path $overlay) {
    $overlayText = Get-Content -Path $overlay -Raw -ErrorAction SilentlyContinue
    if ($overlayText -match 'chat-bridge') {
        Remove-Item -Path $overlay -Force
    }
}

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
if ($ClientOnly -and $RemoteRoot -and (Test-Path -LiteralPath (Join-Path $RemoteRoot 'model.json'))) {
    $Config = Get-Content (Join-Path $RemoteRoot 'model.json') -Raw | ConvertFrom-Json
    Write-Host "Модель с ${GatewayHost} : $($Config.alias)"
}
. (Join-Path $Root 'workspace\model-profile.ps1')
$DetectedVram = Get-DetectedVramMiB
$DetectedFullGpu = ($DetectedVram -ge 20480)
$Plan = Get-ModelLaunchPlan -Config $Config -VramMiB $DetectedVram -FullGpu $DetectedFullGpu -Root $Root
$useLeanHome = $Plan.LeanHome -or $Plan.Hybrid -or $Plan.Tight -or $Plan.SlimEccStart
if ($useLeanHome) {
    & (Join-Path $Root 'workspace\Apply-LeanClaudeHome.ps1') -Mode lean
    & (Join-Path $Root 'workspace\Ensure-LeanConfigDir.ps1') | Out-Null
}
$env:PATH = @(
    (Join-Path $Root 'bin'),
    (Join-Path $Root 'runtime\node'),
    (Join-Path $Root 'runtime\python'),
    (Join-Path $Root 'runtime\python\Scripts')
) -join ';' + ';' + $env:PATH
# Hybrid: separate config dir WITHOUT ECC hooks/skills forest (fixes context limit on first message after /clear).
if ($useLeanHome -and (Test-Path (Join-Path $Root 'claude-home-lean\settings.json'))) {
    $env:CLAUDE_CONFIG_DIR = Join-Path $Root 'claude-home-lean'
    Write-Host "CLAUDE_CONFIG_DIR = claude-home-lean (без каталога ECC skills/hooks)"
} else {
    $env:CLAUDE_CONFIG_DIR = Join-Path $Root 'claude-home'
}
$env:ECC_AGENT_DATA_HOME = $env:CLAUDE_CONFIG_DIR
$env:ANTHROPIC_BASE_URL = "http://${GatewayHost}:$($Config.port)"
$env:ANTHROPIC_AUTH_TOKEN = $Config.apiKey
$env:ANTHROPIC_API_KEY = ''
$env:ANTHROPIC_MODEL = $Config.alias
$declaredNow = 0
if ($Plan.PSObject.Properties.Name -contains 'ClaudeDeclaredContext') { $declaredNow = [int]$Plan.ClaudeDeclaredContext }
if ($declaredNow -le [int]$Plan.Context) { $declaredNow = [int]$Plan.Context + 13000 - 2048 }
$env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$declaredNow"
$env:CLAUDE_CODE_MAX_OUTPUT_TOKENS = '4096'
$env:BASH_MAX_OUTPUT_LENGTH = '6000'
$env:CLOUDCODE_SERVER_CONTEXT = "$($Plan.Context)"
$env:CLOUDCODE_MAX_OUTPUT_TOKENS = '4096'
$env:CLAUDE_CODE_ATTRIBUTION_HEADER = '0'
$env:CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
$env:API_FORCE_IDLE_TIMEOUT = '0'
$env:CLAUDE_STREAM_IDLE_TIMEOUT_MS = '1800000'
$env:CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS = '1800000'
$env:API_TIMEOUT_MS = '1800000'
$env:CLAUDE_CODE_MAX_RETRIES = '2'
$env:BUN_CONFIG_HTTP_IDLE_TIMEOUT = '0'
# Local model: GateGuard/fact-forcing burns turns+context; keep ECC hooks minimal.
$env:ECC_HOOK_PROFILE = 'minimal'
$env:ECC_HOOKS_ENABLED = 'false'
$env:GATEGUARD_DISABLED = '1'
$env:GATEGUARD_BASH_ROUTINE_DISABLED = '1'
$env:ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
$env:ENABLE_TOOL_SEARCH = 'true'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root 'runtime\playwright-browsers'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONUTF8 = '1'

$os = Get-CimInstance Win32_OperatingSystem
$freeGb = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
if ($Plan.Tight) {
    Write-Host "Установлено $($Plan.RamGiB) ГБ памяти, свободно $freeGb ГБ."
    Write-Host "Окно уточнится по видеокарте. Карта от 20 ГБ забирает файл модели целиком."
} else {
    Write-Host "Свободно памяти: $freeGb ГБ. Модели нужно около $($Config.minFreeRamGb) ГБ."
    if ($freeGb -lt $Config.minFreeRamGb) {
        Write-Host "Закройте браузер и лишние программы. Иначе Windows начнёт сбрасывать модель в файл подкачки и ответы станут очень медленными."
    }
}

$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }

function Test-Http([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Start-ServiceWindow([string]$ScriptName) {
    return Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root $ScriptName)
    ) -WorkingDirectory $Root -PassThru
}

if (-not $ClientOnly) {
if (-not (Test-Http "http://127.0.0.1:$ModelPort/health")) {
    $exe = Get-ChildItem (Join-Path $Root 'runtime\llama-vulkan') -Filter 'llama-server.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $exe) {
        Write-Host "Не найден runtime\llama-vulkan\llama-server.exe."
        exit 1
    }
    Write-Host "Запускаю окно модели на порту $ModelPort..."
    $modelProc = Start-ServiceWindow 'serve-model.ps1'
    $deadline = (Get-Date).AddMinutes(12)
    $modelReady = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-Http "http://127.0.0.1:$ModelPort/health") { $modelReady = $true; break }
        if ($modelProc.HasExited) { break }
        Start-Sleep -Seconds 3
    }
    if (-not $modelReady) {
        Write-Host "Модель не ответила на порту $ModelPort. Смотрите её окно."
        exit 1
    }
}
}

$gatewayUi = "http://${GatewayHost}:$($Config.port)/ui/"
$gatewayLive = "http://${GatewayHost}:$($Config.port)/health/liveliness"
if ($ClientOnly) {
    Write-Host "Жду LiteLLM на http://${GatewayHost}:$($Config.port)/ ..."
    $deadline = (Get-Date).AddMinutes(3)
    $gatewayReady = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-Http $gatewayLive) { $gatewayReady = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $gatewayReady) {
        Write-Host "LiteLLM на $GatewayHost не отвечает. На хосте должны быть Start-ModelHost.bat и Start-LiteLLMHost.bat."
        exit 1
    }
} elseif (Test-Http $gatewayLive) {
    Write-Host "Шлюз LiteLLM уже на порту $($Config.port) — не запускаю второй."
} else {
    Write-Host "Запускаю portable PostgreSQL и окно шлюза LiteLLM на порту $($Config.port)..."
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'gateway\.py|litellm|run_proxy_win|proxy_server' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-NetTCPConnection -LocalPort ([int]$Config.port) -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    $gatewayProc = Start-ServiceWindow 'serve-gateway.ps1'
    $deadline = (Get-Date).AddMinutes(6)
    $gatewayReady = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-Http $gatewayLive) { $gatewayReady = $true; break }
        if ($gatewayProc.HasExited) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $gatewayReady) {
        Write-Host "Шлюз LiteLLM не встал на порту $($Config.port). Если порт занят старым окном, закройте его и запустите снова."
        exit 1
    }
}

function Wait-LiteGateway {
    $deadline = (Get-Date).AddMinutes(6)
    while ((Get-Date) -lt $deadline) {
        if (Test-Http $gatewayLive) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Restart-LiteGateway {
    Write-Host 'Перезапускаю шлюз, чтобы модели и настройки читались из админки LiteLLM...'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'gateway\.py|litellm|run_proxy_win|proxy_server' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-NetTCPConnection -LocalPort ([int]$Config.port) -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    $null = Start-ServiceWindow 'serve-gateway.ps1'
    if (-not (Wait-LiteGateway)) {
        Write-Host "Шлюз LiteLLM не поднялся после перезапуска на порту $($Config.port)."
        exit 1
    }
}

if (-not $ClientOnly) {
$ensureAdmin = Join-Path $Root 'Ensure-LiteLLMAdmin.ps1'
& $ensureAdmin
$ensureCode = $LASTEXITCODE
if ($ensureCode -eq 2) {
    # exit 2 = admin wrote settings; keys already issued. Bounce only if gateway is down.
    if (Test-Http $gatewayLive) {
        Write-Host 'Админка обновила настройки; шлюз уже работает — перезапуск пропускаю.'
        $ensureCode = 0
    } else {
        Restart-LiteGateway
        & $ensureAdmin
        $ensureCode = $LASTEXITCODE
        if ($ensureCode -eq 2) { $ensureCode = 0 }
    }
}
if ($ensureCode -ne 0) {
    Write-Host 'Не удалось выдать ключи LiteLLM для Claude и Cline. Смотрите окно шлюза.'
    exit 1
}
$keyFile = Join-Path $Root 'runtime\litellm-agent-keys.json'
$agentKeys = Get-Content $keyFile -Raw | ConvertFrom-Json
if (-not $agentKeys.claude -or -not $agentKeys.cline) {
    Write-Host "В $keyFile нет ключей Claude и Cline."
    exit 1
}
$ClaudeAgentKey = [string]$agentKeys.claude
$ClineAgentKey = [string]$agentKeys.cline
} else {
    $ClaudeAgentKey = [string]$Config.apiKey
    $ClineAgentKey = [string]$Config.apiKey
    if ($RemoteRoot) {
        $remoteKeys = Join-Path $RemoteRoot 'runtime\litellm-agent-keys.json'
        if (Test-Path -LiteralPath $remoteKeys) {
            try {
                $agentKeys = Get-Content -LiteralPath $remoteKeys -Raw | ConvertFrom-Json
                if ($agentKeys.claude) { $ClaudeAgentKey = [string]$agentKeys.claude }
                if ($agentKeys.cline) { $ClineAgentKey = [string]$agentKeys.cline }
            } catch {}
        }
    }
}
$env:ANTHROPIC_AUTH_TOKEN = $ClaudeAgentKey
$gatewayUrl = "http://${GatewayHost}:$($Config.port)"
foreach ($settingsPath in @(
    (Join-Path $Root 'claude-home\settings.json'),
    (Join-Path $Root 'claude-home\settings.local.json'),
    (Join-Path $Root 'claude-home-lean\settings.json'),
    (Join-Path $Root 'claude-home-lean\settings.local.json')
)) {
    if (-not (Test-Path $settingsPath)) { continue }
    $settingsText = [System.IO.File]::ReadAllText($settingsPath)
    $updatedSettings = [regex]::Replace($settingsText, '"ANTHROPIC_AUTH_TOKEN"\s*:\s*"[^"]*"', ('"ANTHROPIC_AUTH_TOKEN": "' + $ClaudeAgentKey + '"'))
    $updatedSettings = [regex]::Replace($updatedSettings, '"ANTHROPIC_BASE_URL"\s*:\s*"[^"]*"', ('"ANTHROPIC_BASE_URL": "' + $gatewayUrl + '"'))
    $updatedSettings = [regex]::Replace($updatedSettings, '"ANTHROPIC_MODEL"\s*:\s*"[^"]*"', ('"ANTHROPIC_MODEL": "' + $Config.alias + '"'))
    $updatedSettings = [regex]::Replace($updatedSettings, '"CLAUDE_CODE_MAX_CONTEXT_TOKENS"\s*:\s*"?[0-9]+"?', ('"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "' + $declaredNow + '"'))
    if ($updatedSettings -ne $settingsText) {
        [System.IO.File]::WriteAllText($settingsPath, $updatedSettings, [System.Text.UTF8Encoding]::new($false))
    }
}
Write-Host 'Claude: ключ LiteLLM cloudcode-claude'
if (-not $ClientOnly) {
    $watchWindow = Join-Path $Root 'workspace\Watch-AgentWindow.ps1'
    if (Test-Path $watchWindow) {
        $syncOnce = Join-Path $Root 'workspace\Sync-AgentWindow.ps1'
        if (Test-Path $syncOnce) { try { & $syncOnce } catch {} }
        Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile','-ExecutionPolicy','Bypass','-File', $watchWindow
        ) -WorkingDirectory $Root -WindowStyle Hidden
        Write-Host 'Agent window watcher: sync + recycle on route change'
    }
}

$nodeWin = Join-Path $Root 'runtime\node\node.exe'
$protoWin = Join-Path $Root 'workspace\agent-memory\litellm-window.js'
if ((Test-Path $nodeWin) -and (Test-Path $protoWin)) { & $nodeWin $protoWin | Out-Host }
$awFile = Join-Path $Root 'runtime\agent-window.json'
if (Test-Path $awFile) {
    try {
        $aw = Get-Content $awFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($aw.agentContext) {
            $Plan.ClaudeContext = [int]$aw.agentContext
            $env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$($aw.agentContext)"
            $env:CLOUDCODE_AGENT_CONTEXT = "$($aw.agentContext)"
            Write-Host "Declared window from protocol: $($aw.agentContext) (fit $($aw.fitWindow) route $($aw.routeTarget))"
        }
    } catch {}
}


Write-Host 'Cline:  ключ LiteLLM cloudcode-cline'
Write-Host "Админка: ключи видны на http://${GatewayHost}:$($Config.port)/ui"

Write-Host "Модель: http://127.0.0.1:$ModelPort/"
Write-Host "Шлюз LiteLLM: http://${GatewayHost}:$($Config.port)/health/liveliness"
Write-Host "Модель готова: $($Config.alias)"
Write-Host "Пока модель считает промпт, шлюз и сервер шлют SSE-ping — оба агента не должны отваливаться от тишины."
if ($useLeanHome) {
    Write-Host ""
    Write-Host "ВАЖНО: закройте СТАРОЕ окно Claude полностью (не только /clear)."
    Write-Host "Иначе в памяти останется каталог из 300+ ECC skills и снова будет Context limit на первом сообщении."
    Write-Host ""
}
$ledgerCmd = Join-Path $Root 'bin\ledger.cmd'
if (Test-Path $ledgerCmd) {
    Write-Host "Журнал (SQLite): workspace\agent-memory\ledger.sqlite  —  bin\ledger.cmd status|search"
    try {
        $ledgerStatus = & $ledgerCmd status --compact 2>$null
        if ($ledgerStatus) {
            Write-Host "--- ledger status ---"
            $ledgerStatus -split "`r?`n" | Select-Object -First 18 | ForEach-Object { Write-Host $_ }
            Write-Host "---------------------"
        }
    } catch {}
} else {
    $progressFile = Join-Path $Root 'workspace\agent-memory\PROGRESS.md'
    if (Test-Path $progressFile) {
        Write-Host "Журнал между сессиями: $progressFile"
    }
}

$savedPlan = Read-ModelLaunchPlan -Path (Join-Path $Root 'runtime\model-profile.json')
if ($savedPlan) {
    $Plan = $savedPlan
}
$llamaHost = if ($ClientOnly) { $GatewayHost } else { '127.0.0.1' }
$liveCtx = Get-LiveLlamaContext -Port $ModelPort -LlamaHost $llamaHost -ApiKey ([string]$Config.apiKey)
if ($liveCtx -gt 0) {
    $Plan.Context = $liveCtx
}
# Re-fit agent mode against the real llama -c. Cline keeps the server window;
# Claude Code gets the inflated declared window so autocompact fires under llama -c.
. (Join-Path $Root 'workspace\Fit-AgentContext.ps1')
$fitNow = Get-AgentContextFit -Root $Root -ServerContext ([int]$Plan.Context) -LeanHome ([bool]($Plan.LeanHome -or $Plan.Hybrid -or $Plan.Tight))
$Plan.ClaudeContext = [int]$fitNow.ClaudeContext
$Plan | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue ([int]$fitNow.ClaudeDeclaredContext) -Force
$Plan | Add-Member -NotePropertyName CompactAtTokens -NotePropertyValue ([int]$fitNow.CompactAtTokens) -Force
# Cloud.ru primary (1M): keep agents off llama 32k or they autocompact-thrash every turn.
$cloudRouteFile = Join-Path $Root 'runtime\cloud-route.json'
if (Test-Path $cloudRouteFile) {
    try {
        $cr = Get-Content $cloudRouteFile -Raw | ConvertFrom-Json
        $want = 0
        if ($cr.agentContext) { $want = [int]$cr.agentContext }
        if ($want -gt [int]$Plan.ClaudeDeclaredContext -and [string]$cr.routeTarget -match 'gigachat-4|cloud') {
            $Plan.ClaudeContext = $want
            $Plan | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue $want -Force
            Write-Host "Cloud primary ($($cr.routeTarget)): agent context $want (llama server stays $($Plan.Context))."
        }
    } catch {}
}
# Protocol window after Fit: local declared stays 43720 on llama 32k;
# Cloud.ru / Sber keep the larger agent window from GET /v1/models.
if (Test-Path $awFile) {
    try {
        $aw = Get-Content $awFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($aw.agentContext -and [int]$aw.agentContext -gt [int]$Plan.ClaudeDeclaredContext) {
            $Plan.ClaudeContext = [int]$aw.agentContext
            $Plan | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue ([int]$aw.agentContext) -Force
            Write-Host "Declared window from protocol after Fit: $($aw.agentContext) (fit $($aw.fitWindow) route $($aw.routeTarget))"
        }
    } catch {}
}
$Plan.BareClaude = [bool]$fitNow.BareClaude
$Plan.SlimTools = [bool]$fitNow.SlimTools
$Plan.ToolList = [string]$fitNow.ToolList
$Plan.DisableSlash = [bool]$fitNow.DisableSlash
$Plan.AgentMode = [string]$fitNow.AgentMode
$Plan.OverheadTokens = [int]$fitNow.OverheadTokens
$Plan.WorkingRoomTokens = [int]$fitNow.WorkingRoomTokens
Write-AgentContextFitReport -Fit $fitNow -Path (Join-Path $Root 'runtime\agent-context-fit.txt')
Save-ModelLaunchPlan -Plan $Plan -Path (Join-Path $Root 'runtime\model-profile.json')
$useLeanHome = $Plan.LeanHome -or $Plan.Hybrid -or $Plan.Tight -or $Plan.SlimEccStart
if ($useLeanHome -and (Test-Path (Join-Path $Root 'claude-home-lean\settings.json'))) {
    $env:CLAUDE_CONFIG_DIR = Join-Path $Root 'claude-home-lean'
} 
$declaredNow = [int]$Plan.ClaudeDeclaredContext
if ($declaredNow -le [int]$Plan.Context) { $declaredNow = [int]$Plan.Context + 13000 - 2048 }
$env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$declaredNow"
if ($Plan.SlimEccStart) {
    # ECC SessionStart иначе заливает десятки правил и раздувает контекст сразу после compact.
    $env:ECC_SESSION_START_CONTEXT = 'off'
    $env:ECC_SESSION_START_MAX_CHARS = '1500'
    $env:ECC_MAX_INJECTED_INSTINCTS = '0'
}
# Claude declared window is inflated so compact lands under llama -c.
$env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$declaredNow"
$env:CLAUDE_CODE_MAX_OUTPUT_TOKENS = '4096'
$env:BASH_MAX_OUTPUT_LENGTH = '6000'
$env:CLOUDCODE_SERVER_CONTEXT = "$($Plan.Context)"
$env:CLOUDCODE_MAX_OUTPUT_TOKENS = '4096'
foreach ($settingsPath in @(
    (Join-Path $Root 'claude-home\settings.json'),
    (Join-Path $Root 'claude-home\settings.local.json'),
    (Join-Path $Root 'claude-home-lean\settings.json'),
    (Join-Path $Root 'claude-home-lean\settings.local.json')
)) {
    if (-not (Test-Path $settingsPath)) { continue }
    $settingsText = [System.IO.File]::ReadAllText($settingsPath)
    $updatedSettings = [regex]::Replace($settingsText, '"CLAUDE_CODE_MAX_CONTEXT_TOKENS"\s*:\s*"?[0-9]+"?', ('"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "' + $declaredNow + '"'))
    if ($updatedSettings -ne $settingsText) {
        [System.IO.File]::WriteAllText($settingsPath, $updatedSettings, [System.Text.UTF8Encoding]::new($false))
    }
}
if ($Plan.VramMiB -gt 0) {
    if ($Plan.FullGpu) {
        Write-Host "Карта $($Plan.VramMiB) МиБ держит модель целиком. Сервер $($Plan.Context), Claude declared $declaredNow, compact ~$($Plan.CompactAtTokens)."
    } elseif ($Plan.Hybrid) {
        Write-Host "Hybrid: карта $($Plan.VramMiB) МиБ, кэш экспертов $($Plan.MoeCacheMiB) МиБ, сервер $($Plan.Context), Claude declared $declaredNow, compact ~$($Plan.CompactAtTokens)."
    } else {
        Write-Host "Карта $($Plan.VramMiB) МиБ. Кэш экспертов $($Plan.MoeCacheMiB) МиБ. Сервер $($Plan.Context), Claude declared $declaredNow, compact ~$($Plan.CompactAtTokens)."
    }
}
if ($Plan.PSObject.Properties.Name -contains 'AgentMode' -and $Plan.AgentMode) {
    Write-Host ("AgentFit: mode={0} overhead~{1} room~{2} bare={3} slimTools={4}" -f `
        $Plan.AgentMode, $Plan.OverheadTokens, $Plan.WorkingRoomTokens, $Plan.BareClaude, $Plan.SlimTools)
}

$overlayPath = Join-Path $Root 'claude-home\settings.local.json'
$profileName = if ($Plan.Tight) { 'tight' } elseif ($Plan.Hybrid) { 'hybrid' } elseif ($Plan.FullGpu) { 'full' } else { 'default' }
$overlayEnv = @{
    ANTHROPIC_BASE_URL = "http://${GatewayHost}:$($Config.port)"
    ANTHROPIC_AUTH_TOKEN = $ClaudeAgentKey
    ANTHROPIC_API_KEY = ''
    ANTHROPIC_MODEL = $Config.alias
    CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$declaredNow"
    CLAUDE_CODE_ATTRIBUTION_HEADER = '0'
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
    API_FORCE_IDLE_TIMEOUT = '0'
    CLAUDE_STREAM_IDLE_TIMEOUT_MS = '1800000'
    CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS = '1800000'
    API_TIMEOUT_MS = '1800000'
    CLAUDE_CODE_MAX_RETRIES = '2'
    BUN_CONFIG_HTTP_IDLE_TIMEOUT = '0'
    ECC_HOOK_PROFILE = 'minimal'
    ECC_HOOKS_ENABLED = 'false'
    GATEGUARD_DISABLED = '1'
    GATEGUARD_BASH_ROUTINE_DISABLED = '1'
    ECC_SESSION_START_CONTEXT = 'off'
    ECC_SESSION_START_MAX_CHARS = '800'
    ECC_MAX_INJECTED_INSTINCTS = '0'
}
$env:ECC_HOOKS_ENABLED = 'false'
$overlay = @{
    memoryProfile = $profileName
    env = $overlayEnv
}
[System.IO.File]::WriteAllText(
    $overlayPath,
    ($overlay | ConvertTo-Json -Depth 5),
    [System.Text.UTF8Encoding]::new($false)
)
$needOverlay = $true

$exitCode = 0
try {
    if ($Agent -eq 'cline') {
        $clinePkg = Join-Path $Root 'runtime\cline'
        $clineLaunch = $null
        foreach ($cand in @(
            (Join-Path $clinePkg 'node_modules\@cline\cli-windows-x64\bin\cline.exe'),
            (Join-Path $clinePkg 'node_modules\cline\bin\cline.exe')
        )) {
            if (Test-Path $cand) { $clineLaunch = $cand; break }
        }
        if (-not $clineLaunch) {
            Write-Host 'Портативный Cline CLI ещё не установлен...'
            & (Join-Path $Root 'Install-PortableCline.ps1')
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            foreach ($cand in @(
                (Join-Path $clinePkg 'node_modules\@cline\cli-windows-x64\bin\cline.exe'),
                (Join-Path $clinePkg 'node_modules\cline\bin\cline.exe')
            )) {
                if (Test-Path $cand) { $clineLaunch = $cand; break }
            }
        } else {
            & (Join-Path $Root 'Install-PortableCline.ps1') -ConfigOnly
        }
        if (-not $clineLaunch -or -not (Test-Path $clineLaunch)) {
            Write-Host 'Не найден Cline CLI в runtime\cline после установки.'
            exit 1
        }
        $clineHome = Join-Path $Root 'runtime\cline-home'
        $env:CLINE_DIR = $clineHome
        $env:CLINE_DATA_DIR = Join-Path $clineHome 'data'
        $env:CLINE_TRUST_WORKSPACE = '1'
        $env:PATH = (Join-Path $Root 'runtime\node') + ';' + $env:PATH
        $clineCfg = @{
            apiProvider = 'openai'
            openAiBaseUrl = "http://${GatewayHost}:$($Config.port)/v1"
            openAiApiKey = $ClineAgentKey
            openAiModelId = $Config.alias
            openAiModelInfo = @{
                contextWindow = $(if ([int]$Plan.ClaudeDeclaredContext -gt ([int]$Plan.Context + 13000)) { [int]$Plan.ClaudeDeclaredContext } else { [int]$Plan.Context })
                supportsImages = $false
                supportsPromptCache = $false
            }
            portableCli = $clineLaunch
            clineHome = $clineHome
            note = 'Портативный Cline CLI. Ходит в шлюз 8080/v1 с keepalive. IDE не входит в поставку.'
        }
        $clinePath = Join-Path $Root 'workspace\cline-openai.json'
        [System.IO.File]::WriteAllText(
            $clinePath,
            ($clineCfg | ConvertTo-Json -Depth 6),
            [System.Text.UTF8Encoding]::new($false)
        )
        $sysPromptPath = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
        $sysPromptText = ''
        if (Test-Path $sysPromptPath) {
            $sysPromptText = (Get-Content $sysPromptPath -Raw).Trim()
        }
        Write-Host ''
        Write-Host 'Запускаю Cline CLI (локальный провайдер, без ClinePass)...'
        Write-Host "OpenAI Base URL: http://${GatewayHost}:$($Config.port)/v1"
        Write-Host "Model ID:         $($Config.alias)"
        Write-Host "CLINE_DIR:        $clineHome"
        $clineCtxNow = if ([int]$Plan.ClaudeDeclaredContext -gt ([int]$Plan.Context + 13000)) { [int]$Plan.ClaudeDeclaredContext } else { [int]$Plan.Context }
        Write-Host "Context window:   $clineCtxNow"
        if ($sysPromptText) {
            Write-Host 'Cline: -s lean-system-prompt (общий стартовый промпт с Claude)'
        }
        Write-Host 'Окна модели и шлюза не закрывайте.'
        Write-Host 'Контекст между сессиями: bin\ledger.cmd / workspace\agent-memory\PROGRESS.md'
        Write-Host 'Если всплывёт ClinePass — любая клавиша кроме Enter закрывает; подписка не нужна.'
        $clineArgs = New-Object System.Collections.Generic.List[string]
        foreach ($part in @(
            '--cwd', $Root,
            '--config', $clineHome,
            '--data-dir', (Join-Path $clineHome 'data'),
            '-P', 'openai-compatible',
            '-k', $ClineAgentKey,
            '-m', $Config.alias,
            '--thinking', 'none',
            '--compaction', 'basic'
        )) {
            [void]$clineArgs.Add([string]$part)
        }
        if ($sysPromptText) {
            [void]$clineArgs.Add('-s')
            [void]$clineArgs.Add($sysPromptText)
        }
        # Interactive TUI unless caller already passed a prompt / -i / --json / etc.
        $passHasPrompt = $false
        foreach ($part in $PassArgs) {
            if ($part -and $part -notmatch '^-') { $passHasPrompt = $true; break }
        }
        if (-not $passHasPrompt -and ($PassArgs -notcontains '-i') -and ($PassArgs -notcontains '--tui')) {
            [void]$clineArgs.Add('-i')
        }
        foreach ($part in $PassArgs) {
            [void]$clineArgs.Add([string]$part)
        }
        & $clineLaunch $clineArgs.ToArray()
        $exitCode = $LASTEXITCODE
    } else {
        $packageDir = Join-Path $Root 'runtime\claude\node_modules\@anthropic-ai\claude-code'
        $claudeExePath = Join-Path $packageDir 'bin\claude.exe'
        if (-not (Test-Path $claudeExePath)) {
            $claudeExePath = Join-Path $packageDir 'claude.exe'
        }
        $claudeArgs = New-Object System.Collections.Generic.List[string]
        [void]$claudeArgs.Add('--model')
        [void]$claudeArgs.Add([string]$Config.alias)
        $leanLaunch = $Plan.LeanHome -or $Plan.Hybrid -or $Plan.Tight
        if ($leanLaunch) {
            $sysPromptPath = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
            $leanSettings = Join-Path $Root 'claude-home-lean\settings.json'
            $mcpLean = Join-Path $Root 'workspace\mcp-lean.json'
            # AgentFit picks BareClaude/SlimTools so system+tools fit under server -c.
            if ($Plan.BareClaude) {
                [void]$claudeArgs.Add('--bare')
            }
            if ($Plan.DisableSlash) {
                [void]$claudeArgs.Add('--disable-slash-commands')
            }
            if ($Plan.SlimTools -and $Plan.ToolList) {
                [void]$claudeArgs.Add('--tools')
                [void]$claudeArgs.Add([string]$Plan.ToolList)
            }
            Write-Host ("Claude launch: mode={0} bare={1} tools={2} hygiene hooks={3}" -f `
                $Plan.AgentMode, $Plan.BareClaude, $(if ($Plan.ToolList) { $Plan.ToolList } else { 'default' }), (-not [bool]$Plan.BareClaude))
            [void]$claudeArgs.Add('--strict-mcp-config')
            [void]$claudeArgs.Add('--mcp-config')
            [void]$claudeArgs.Add($mcpLean)
            if (Test-Path $leanSettings) {
                [void]$claudeArgs.Add('--settings')
                [void]$claudeArgs.Add($leanSettings)
            }
            if (Test-Path $sysPromptPath) {
                [void]$claudeArgs.Add('--system-prompt')
                [void]$claudeArgs.Add(((Get-Content $sysPromptPath -Raw).Trim()))
            }
            [void]$claudeArgs.Add('--exclude-dynamic-system-prompt-sections')
        } else {
            [void]$claudeArgs.Add('--exclude-dynamic-system-prompt-sections')
        }
        foreach ($part in $PassArgs) { [void]$claudeArgs.Add([string]$part) }
        if (Test-Path $claudeExePath) {
            & $claudeExePath @($claudeArgs.ToArray())
            $exitCode = $LASTEXITCODE
        } else {
            $claudeJs = Join-Path $packageDir 'cli.js'
            if (-not (Test-Path $claudeJs)) { $claudeJs = Join-Path $packageDir 'claude.js' }
            if (-not (Test-Path $claudeJs)) {
                Write-Host "Claude Code не установлен в runtime\claude."
                $exitCode = 1
            } else {
                & (Join-Path $Root 'runtime\node\node.exe') $claudeJs @($claudeArgs.ToArray())
                $exitCode = $LASTEXITCODE
            }
        }
    }
} finally {
    # settings.local.json (hybrid/tight) оставляем — Claude подхватывает окно и ECC_SESSION_START_* при следующем старте.
}
exit $exitCode
