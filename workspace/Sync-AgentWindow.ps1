# Sync agent-declared context window to the live LiteLLM route.
# SoT: runtime/agent-window.json. Also updates lean settings, Cline, model-profile, cloud-route.
param(
    [switch]$RecycleIfChanged,
    [switch]$RecycleAgents,
    [int]$ServerContext = 0
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

# Prefer LiteLLM protocol (/v1/models max_input_tokens) via shared Node reader.
$node = Join-Path $Root 'runtime\node\node.exe'
$proto = Join-Path $Root 'workspace\agent-memory\litellm-window.js'
if ((Test-Path $node) -and (Test-Path $proto)) {
    $protoArgs = @($proto)
    if ($RecycleIfChanged -or $RecycleAgents) { $protoArgs += '--recycle' }
    & $node @protoArgs
    if ($LASTEXITCODE -eq 0) {
        if (Test-Path (Join-Path $Root 'runtime\agent-window.json')) {
            $aw = Get-Content (Join-Path $Root 'runtime\agent-window.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            Write-Host "Agent window (protocol): route=$($aw.routeTarget) declared=$($aw.agentContext) fit=$($aw.fitWindow)"
        }
        exit 0
    }
    Write-Host 'Protocol /v1/models sync failed; falling back to model/info.'
}


function Get-MasterKey {
    $yaml = Join-Path $Root 'workspace\litellm\config.generated.yaml'
    if (-not (Test-Path $yaml)) { throw "missing $yaml" }
    $line = Select-String -Path $yaml -Pattern 'master_key:\s*(\S+)' | Select-Object -First 1
    if (-not $line) { throw 'master_key not found' }
    return [string]$line.Matches.Groups[1].Value
}

function Get-ServerContext([int]$Fallback) {
    if ($Fallback -gt 0) { return $Fallback }
    $planPath = Join-Path $Root 'runtime\model-profile.json'
    if (Test-Path $planPath) {
        try {
            $p = Get-Content $planPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($p.Context) { return [int]$p.Context }
        } catch {}
    }
    return 32768
}

function Get-DeclaredContext([string]$Route, [int]$ServerCtx) {
    if ($Route -match 'gigachat-4') { return 131072 }
    if ($Route -match 'gigachat-2') { return [Math]::Min(128000, 131072) }
    # Local: Claude Code 2.1.x compact math — declared - 4096 - 13000, keep headroom under server.
    $declared = $ServerCtx + 13000 - 2048
    if ($declared -lt 4096) { $declared = 4096 }
    return [int]$declared
}

function Get-FitWindow([string]$Route, [int]$MaxInput, [int]$ServerCtx) {
    if ($Route -match 'gigachat-4') {
        if ($MaxInput -gt 0) { return [Math]::Min(131072, $MaxInput) }
        return 131072
    }
    if ($Route -match 'gigachat-2') { return [Math]::Min(128000, 131072) }
    if ($MaxInput -ge 4096) { return [int]$MaxInput }
    return [int]$ServerCtx
}

$serverCtx = Get-ServerContext $ServerContext
$master = Get-MasterKey
$headers = @{ Authorization = "Bearer $master" }
try {
    $gwHost = '127.0.0.1'
    $gwPort = 8080
    $routeFile = Join-Path $Root 'route.json'
    if (Test-Path -LiteralPath $routeFile) {
        try {
            $rj = Get-Content -LiteralPath $routeFile -Raw | ConvertFrom-Json
            if ($rj.gatewayHost) { $gwHost = [string]$rj.gatewayHost }
            if ($rj.port) { $gwPort = [int]$rj.port }
        } catch {}
    }
    $info = Invoke-RestMethod -Uri ("http://${gwHost}:$gwPort/model/info") -Headers $headers -TimeoutSec 10
} catch {
    Write-Host "Sync-AgentWindow: gateway model/info unavailable: $($_.Exception.Message)"
    exit 0
}

$localName = 'local-qwen'
$cloudName = 'gigachat-4-708b'
$sberName = 'gigachat-2-max'
$cloudReady = $false
$sberReady = $false
$localReady = $false
$localMax = $serverCtx
$cloudMax = 1000000
$sberMax = 128000

foreach ($row in @($info.data)) {
    $name = [string]$row.model_name
    $blocked = $false
    if ($row.model_info -and $null -ne $row.model_info.blocked) { $blocked = [bool]$row.model_info.blocked }
    $maxIn = 0
    if ($row.model_info -and $row.model_info.max_input_tokens) { $maxIn = [int]$row.model_info.max_input_tokens }
    if ($name -eq $localName -and -not $blocked) { $localReady = $true; if ($maxIn -gt 0) { $localMax = $maxIn } }
    if ($name -eq $cloudName -and -not $blocked) { $cloudReady = $true; if ($maxIn -gt 0) { $cloudMax = $maxIn } }
    if ($name -eq $sberName -and -not $blocked) { $sberReady = $true; if ($maxIn -gt 0) { $sberMax = $maxIn } }
}

$routeTarget = $localName
if ($cloudReady) { $routeTarget = $cloudName; $fit = Get-FitWindow $cloudName $cloudMax $serverCtx }
elseif ($sberReady) { $routeTarget = $sberName; $fit = Get-FitWindow $sberName $sberMax $serverCtx }
else { $fit = Get-FitWindow $localName $localMax $serverCtx }

$agentContext = Get-DeclaredContext $routeTarget $serverCtx
$windowPath = Join-Path $Root 'runtime\agent-window.json'
$appliedPath = Join-Path $Root 'runtime\agent-window-applied.json'
$prevContext = 0
if (Test-Path $appliedPath) {
    try { $prevContext = [int]((Get-Content $appliedPath -Raw -Encoding UTF8 | ConvertFrom-Json).agentContext) } catch {}
}

$payload = [ordered]@{
    routeTarget   = $routeTarget
    agentContext  = $agentContext
    fitWindow     = [int]$fit
    serverContext = [int]$serverCtx
    cloudReady    = [bool]$cloudReady
    sberReady     = [bool]$sberReady
    localReady    = [bool]$localReady
    updatedAt     = (Get-Date).ToUniversalTime().ToString('o')
}
$utf8 = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($windowPath, ($payload | ConvertTo-Json -Depth 4), $utf8)

# cloud-route only when Cloud is primary (Start-CloudCode bumps declared window from it).
$cloudRoutePath = Join-Path $Root 'runtime\cloud-route.json'
if ($routeTarget -eq $cloudName) {
    $cr = @{ routeTarget = $routeTarget; agentContext = $agentContext; cloudMaxInput = $cloudMax }
    [System.IO.File]::WriteAllText($cloudRoutePath, ($cr | ConvertTo-Json), $utf8)
} elseif (Test-Path $cloudRoutePath) {
    Remove-Item $cloudRoutePath -Force -ErrorAction SilentlyContinue
}

# Lean Claude settings
$leanSettings = Join-Path $Root 'claude-home-lean\settings.json'
if (Test-Path $leanSettings) {
    $j = Get-Content $leanSettings -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $j.env) { $j | Add-Member -NotePropertyName env -NotePropertyValue (@{}) -Force }
    $j.env | Add-Member -NotePropertyName CLAUDE_CODE_MAX_CONTEXT_TOKENS -NotePropertyValue "$agentContext" -Force
    [System.IO.File]::WriteAllText($leanSettings, ($j | ConvertTo-Json -Depth 10), $utf8)
}

# model-profile
$planPath = Join-Path $Root 'runtime\model-profile.json'
if (Test-Path $planPath) {
    $mp = Get-Content $planPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $mp | Add-Member -NotePropertyName ClaudeContext -NotePropertyValue $agentContext -Force
    $mp | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue $agentContext -Force
    [System.IO.File]::WriteAllText($planPath, ($mp | ConvertTo-Json -Compress), $utf8)
}

# Cline portable config
$clinePath = Join-Path $Root 'workspace\cline-openai.json'
if (Test-Path $clinePath) {
    $c = Get-Content $clinePath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $c.openAiModelInfo) { $c | Add-Member -NotePropertyName openAiModelInfo -NotePropertyValue (@{}) -Force }
    $c.openAiModelInfo | Add-Member -NotePropertyName contextWindow -NotePropertyValue $agentContext -Force
    [System.IO.File]::WriteAllText($clinePath, ($c | ConvertTo-Json -Depth 8), $utf8)
}

$changed = ($prevContext -ne $agentContext)
Write-Host "Agent window: route=$routeTarget declared=$agentContext fit=$fit (was $prevContext) changed=$changed"

$doRecycle = $false
if ($RecycleAgents) { $doRecycle = $true }
elseif ($RecycleIfChanged -and $changed -and $prevContext -gt 0) { $doRecycle = $true }

[System.IO.File]::WriteAllText($appliedPath, ($payload | ConvertTo-Json -Depth 4), $utf8)

if (-not $doRecycle) { exit 0 }

# Recycle running agents so they pick up the new declared window.
$claudeWas = [bool](Get-Process -Name claude -ErrorAction SilentlyContinue)
$clineWas = $false
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    ($_.Name -eq 'cline.exe') -or (
        $_.CommandLine -and
        $_.CommandLine -match 'cline' -and
        $_.CommandLine -match [regex]::Escape($Root) -and
        $_.Name -match 'node|cline'
    )
} | ForEach-Object { $clineWas = $true }

Get-Process -Name claude -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    ($_.Name -eq 'cline.exe') -or (
        $_.CommandLine -and
        $_.CommandLine -match 'cline' -and
        $_.CommandLine -match [regex]::Escape($Root) -and
        $_.Name -match 'node|cline'
    )
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Start-Sleep -Seconds 1

if ($claudeWas) {
    Write-Host 'Recycling Claude with new window...'
    Start-Process -FilePath (Join-Path $Root 'Start-CloudCode.bat') -ArgumentList 'claude' -WorkingDirectory $Root
}
if ($clineWas) {
    Write-Host 'Recycling Cline with new window...'
    $clineBat = Join-Path $Root 'Start-Cline.bat'
    if (Test-Path $clineBat) {
        Start-Process -FilePath $clineBat -WorkingDirectory $Root
    }
}
