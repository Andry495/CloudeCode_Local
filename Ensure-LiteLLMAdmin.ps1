# После старта LiteLLM: модели и настройки админки в PostgreSQL, ключи Claude и Cline.
# Код 0 — готово. Код 2 — шлюз нужно перезапустить, чтобы файл конфига отдал владение базе.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }
$alias = [string]$Config.alias
$localName = 'local-qwen'
$cloudName = 'gigachat-4-708b'
$sberName = 'gigachat-2-max'
$master = [string]$Config.apiKey
$port = [int]$Config.port
$base = "http://127.0.0.1:$port"
$upstream = "http://127.0.0.1:$ModelPort/v1"
$maxOut = 4096
if ($env:CLOUDCODE_MAX_OUTPUT_TOKENS) { $maxOut = [int]$env:CLOUDCODE_MAX_OUTPUT_TOKENS }
$context = 32768
$planPath = Join-Path $Root 'runtime\model-profile.json'
if (Test-Path $planPath) {
    try {
        $plan = Get-Content $planPath -Raw | ConvertFrom-Json
        if ($plan.Context) { $context = [int]$plan.Context }
    } catch {}
}

$claudeAliases = @(
    'claude-sonnet-4-5',
    'claude-sonnet-4-6',
    'claude-opus-4-5',
    'claude-opus-4-6',
    'claude-haiku-4-5'
)

$keyFile = Join-Path $Root 'runtime\litellm-agent-keys.json'
$headers = @{ Authorization = "Bearer $master" }
$restart = $false

function Invoke-Admin([string]$Method, [string]$Path, $Body) {
    $uri = $base + $Path
    if ($null -eq $Body) {
        return Invoke-RestMethod -Method $Method -Uri $uri -Headers $headers -TimeoutSec 30
    }
    $json = $Body | ConvertTo-Json -Depth 8 -Compress
    return Invoke-RestMethod -Method $Method -Uri $uri -Headers $headers -ContentType 'application/json; charset=utf-8' -Body $json -TimeoutSec 30
}

function Test-AgentKey([string]$Key) {
    if (-not $Key) { return $false }
    try {
        $r = Invoke-WebRequest -Uri ($base + '/v1/models') -Headers @{ Authorization = "Bearer $Key" } -UseBasicParsing -TimeoutSec 15
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Get-KeyAliasPresent([string]$AliasName) {
    $listed = Invoke-Admin GET ("/key/list?key_alias=" + [uri]::EscapeDataString($AliasName) + "&return_full_object=true&size=10") $null
    foreach ($item in @($listed.keys)) {
        if ($item -is [string]) { continue }
        if ([string]$item.key_alias -eq $AliasName) { return $true }
    }
    $psql = Join-Path $Root 'runtime\postgres\bin\psql.exe'
    $tmp = Join-Path $env:TEMP 'cloudcode-key-alias.sql'
    $sql = 'SELECT 1 FROM "LiteLLM_VerificationToken" WHERE key_alias = ''' + $AliasName.Replace("'", "''") + ''' LIMIT 1;'
    [System.IO.File]::WriteAllText($tmp, $sql, [System.Text.UTF8Encoding]::new($false))
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $rows = & $psql -h 127.0.0.1 -p 5433 -U postgres -d litellm -t -A -f $tmp 2>&1
    $ErrorActionPreference = $prev
    return [bool](@($rows | Where-Object { $_ -and $_.Trim() }).Count)
}

function Get-ConfigNames {
    $psql = Join-Path $Root 'runtime\postgres\bin\psql.exe'
    $tmp = Join-Path $env:TEMP 'cloudcode-config-names.sql'
    [System.IO.File]::WriteAllText($tmp, 'SELECT param_name FROM "LiteLLM_Config";', [System.Text.UTF8Encoding]::new($false))
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $rows = & $psql -h 127.0.0.1 -p 5433 -U postgres -d litellm -t -A -f $tmp 2>&1
    $ErrorActionPreference = $prev
    return @($rows | ForEach-Object { "$_" } | Where-Object { $_ -and $_.Trim() -and ($_ -notmatch 'ERROR:') })
}

function Get-AliasTarget($Entry) {
    if (-not $Entry) { return '' }
    if ($Entry -is [string]) { return [string]$Entry }
    if ($Entry.model) { return [string]$Entry.model }
    return ''
}

function Get-AliasHidden($Entry) {
    if (-not $Entry) { return $true }
    if ($Entry -is [string]) { return $false }
    if ($null -ne $Entry.hidden) { return [bool]$Entry.hidden }
    return $false
}

try {
    $null = Invoke-WebRequest -Uri ($base + '/health/liveliness') -UseBasicParsing -TimeoutSec 5
} catch {
    Write-Host "LiteLLM на порту $port ещё не отвечает."
    exit 1
}

$info = Invoke-Admin GET '/model/info' $null
$localDb = $false
$localPresent = $false
$cloudReady = $false
foreach ($row in @($info.data)) {
    $name = [string]$row.model_name
    $apiBase = [string]$row.litellm_params.api_base
    $isBlocked = $false
    if ($row.model_info -and $null -ne $row.model_info.blocked) { $isBlocked = [bool]$row.model_info.blocked }
    if ($name -eq $cloudName -and -not $isBlocked) { $cloudReady = $true }
    # One-time migrate: DB row still named as the agent alias but pointing at local llama.
    if ($name -eq $alias -and $apiBase -match ':8081/' -and $row.model_info -and $row.model_info.db_model) {
        $oldId = [string]$row.model_info.id
        if ($oldId) {
            $null = Invoke-Admin POST '/model/delete' @{ id = $oldId }
            Write-Host "Локальная модель перенесена с имени $alias на $localName"
            $restart = $true
        }
        continue
    }
    if ($name -ne $localName) { continue }
    $localPresent = $true
    if ($row.model_info -and $row.model_info.db_model) { $localDb = $true }
}
# Config-only local-qwen is fine — do not force restart forever.
if (-not $localPresent) {
    $null = Invoke-Admin POST '/model/new' @{
        model_name = $localName
        litellm_params = @{
            model = "openai/$alias"
            api_base = $upstream
            api_key = $master
            max_tokens = $maxOut
            timeout = 6000
        }
        model_info = @{
            mode = 'chat'
            max_input_tokens = $context
            max_output_tokens = $maxOut
            max_tokens = $maxOut
            health_check_max_tokens = 8
            health_check_timeout = 120
        }
    }
    Write-Host "Модель в админке: $localName"
    $restart = $true
}

$routeTarget = $localName
$sberReady = $false
foreach ($row in @($info.data)) {
    $isBlocked = $false
    if ($row.model_info -and $null -ne $row.model_info.blocked) { $isBlocked = [bool]$row.model_info.blocked }
    if ([string]$row.model_name -eq $sberName -and -not $isBlocked) { $sberReady = $true }
}
# Prefer Cloud.ru, then Sber, then local — skip models blocked in the admin UI.
if ($cloudReady) { $routeTarget = $cloudName }
elseif ($sberReady) { $routeTarget = $sberName }
Write-Host "Маршрут агентов: $routeTarget (cloud=$cloudReady sber=$sberReady)"
  # Agents must see cloud window (1M), not llama 32k — otherwise Claude/Cline autocompact-thrash.
  $cloudRoutePath = Join-Path $Root 'runtime\cloud-route.json'
if ($routeTarget -eq $cloudName) {
      @{ routeTarget = $routeTarget; agentContext = 131072; cloudMaxInput = 1000000 } | ConvertTo-Json | Set-Content $cloudRoutePath -Encoding UTF8
  } elseif (Test-Path $cloudRoutePath) {
      Remove-Item $cloudRoutePath -Force -ErrorAction SilentlyContinue
  }
if ($cloudReady) {
    foreach ($row in @($info.data)) {
        if ([string]$row.model_name -ne $cloudName) { continue }
        $cloudId = [string]$row.model_info.id
        $cloudTimeout = $row.litellm_params.timeout
        $cloudBase = [string]$row.litellm_params.api_base
        if ($cloudBase -notmatch 'foundation-models\.api\.cloud\.ru') {
            Write-Host "Облачная модель смотрит не на Cloud.ru: $cloudBase"
        }
        if ($cloudId -and (-not $cloudTimeout -or [double]$cloudTimeout -ge 6000)) {
            $null = Invoke-Admin PATCH ("/model/$cloudId/update") @{ litellm_params = @{ timeout = 180 } }
        }
    }
}

$configNames = @(Get-ConfigNames)
$update = @{}
if ($configNames -notcontains 'general_settings') {
    $update.general_settings = @{
        store_prompts_in_spend_logs = $true
        store_model_in_db = $true
    }
}
$aliasMap = @{}
$aliasMap[$alias] = @{ model = $routeTarget; hidden = $false }  # listed on /v1/models with live max_input_tokens
foreach ($picker in $claudeAliases) {
    $aliasMap[$picker] = @{ model = $routeTarget; hidden = $true }
}
$fallbackMap = @()
if ($cloudReady -and $sberReady) {
    $fallbackMap = @(@{ $cloudName = @($sberName, $localName) }, @{ $sberName = @($localName) })
} elseif ($cloudReady) {
    $fallbackMap = @(@{ $cloudName = @($localName) })
} elseif ($sberReady) {
    $fallbackMap = @(@{ $sberName = @($localName) })
}
if ($configNames -notcontains 'router_settings') {
    $update.router_settings = @{
        routing_strategy = 'simple-shuffle'
        num_retries = 1
        timeout = 6000
        allowed_fails = 3
        cooldown_time = 5
        max_fallbacks = 5
        fallbacks = $fallbackMap
        model_group_alias = $aliasMap
    }
} else {
    $router = Invoke-Admin GET '/router/settings' $null
    $current = @{}
    if ($router.current_values -and $router.current_values.model_group_alias) {
        foreach ($prop in $router.current_values.model_group_alias.PSObject.Properties) {
            $current[$prop.Name] = $prop.Value
        }
    }
    $routeDirty = $false
    foreach ($name in @($alias) + $claudeAliases) {
        if ((Get-AliasTarget $current[$name]) -ne $routeTarget) { $routeDirty = $true }
        $wantHidden = [bool]$aliasMap[$name].hidden
        if ((Get-AliasHidden $current[$name]) -ne $wantHidden) { $routeDirty = $true }
        $current[$name] = $aliasMap[$name]
    }
    if ($cloudReady) {
        $fallbackOk = $false
        foreach ($item in @($router.current_values.fallbacks)) {
            if (-not $item) { continue }
            $names = @($item.PSObject.Properties.Name)
            if ($cloudReady -and ($names -contains $cloudName)) {
                $chain = @($item.$cloudName)
                if ($sberReady) {
                    if ($chain.Count -ge 2 -and [string]$chain[0] -eq $sberName -and [string]$chain[-1] -eq $localName) { $fallbackOk = $true }
                } elseif ($chain.Count -ge 1 -and [string]$chain[-1] -eq $localName) { $fallbackOk = $true }
            } elseif ($sberReady -and ($names -contains $sberName)) {
                $chain = @($item.$sberName)
                if ($chain.Count -ge 1 -and [string]$chain[-1] -eq $localName) { $fallbackOk = $true }
            }
        }
        if (-not $fallbackOk) { $routeDirty = $true }
    }
    $liveRetries = $router.current_values.num_retries
    if ($cloudReady -and $null -ne $liveRetries -and [int]$liveRetries -gt 1) { $routeDirty = $true }
    if ($routeDirty) {
        $update.router_settings = @{
            model_group_alias = $current
            fallbacks = $fallbackMap
            num_retries = 1
        }
    }
}
if ($update.Count -gt 0) {
    $null = Invoke-Admin POST '/config/update' $update
    Write-Host 'Настройки админки записаны в PostgreSQL.'
    $restart = $true
}

# Дубли убираем только когда alias уже читается из router settings.
$routerNow = Invoke-Admin GET '/router/settings' $null
$aliasReady = $true
$liveAliases = @{}
if ($routerNow.current_values -and $routerNow.current_values.model_group_alias) {
    foreach ($prop in $routerNow.current_values.model_group_alias.PSObject.Properties) {
        $liveAliases[$prop.Name] = $prop.Value
    }
}
foreach ($picker in $claudeAliases) {
    if (-not $liveAliases.ContainsKey($picker)) { $aliasReady = $false; break }
    if ((Get-AliasTarget $liveAliases[$picker]) -ne $routeTarget) { $aliasReady = $false; break }
}
if ($aliasReady) {
    $info = Invoke-Admin GET '/model/info' $null
    foreach ($row in @($info.data)) {
        $name = [string]$row.model_name
        if ($claudeAliases -notcontains $name) { continue }
        if (-not ($row.model_info -and $row.model_info.db_model)) { continue }
        $upstreamModel = [string]$row.litellm_params.model
        $apiBase = [string]$row.litellm_params.api_base
        if ($upstreamModel -ne "openai/$alias") { continue }
        if ($apiBase -notmatch ':8081/') { continue }
        $id = [string]$row.model_info.id
        if (-not $id) { continue }
        $null = Invoke-Admin POST '/model/delete' @{ id = $id }
        Write-Host "Убран дубль модели: $name"
        $restart = $true
    }
} else {
    Write-Host 'Alias Claude ещё не в router settings, дубли моделей пока оставлены.'
}

$saved = @{ claude = ''; cline = '' }
if (Test-Path $keyFile) {
    try {
        $prev = Get-Content $keyFile -Raw | ConvertFrom-Json
        if ($prev.claude) { $saved.claude = [string]$prev.claude }
        if ($prev.cline) { $saved.cline = [string]$prev.cline }
    } catch {}
}

$agents = @(
    @{ field = 'claude'; alias = 'cloudcode-claude' },
    @{ field = 'cline'; alias = 'cloudcode-cline' }
)
foreach ($agent in $agents) {
    $aliasName = [string]$agent.alias
    $field = [string]$agent.field
    $present = Get-KeyAliasPresent $aliasName
    $works = Test-AgentKey $saved[$field]
    if ($present -and $works) {
        Write-Host "Ключ $aliasName уже выдан."
        continue
    }
    if ($present) {
        $null = Invoke-Admin POST '/key/delete' @{ key_aliases = @($aliasName) }
    }
    $created = Invoke-Admin POST '/key/generate' @{
        key_alias = $aliasName
        models = @()
        metadata = @{ cloudcode_agent = $field }
    }
    if (-not $created.key) { throw "LiteLLM не вернул ключ $aliasName" }
    $saved[$field] = [string]$created.key
    Write-Host "Выдан ключ $aliasName"
}

$runtimeDir = Join-Path $Root 'runtime'
New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
$payload = @{
    claude = $saved.claude
    cline = $saved.cline
    claudeAlias = 'cloudcode-claude'
    clineAlias = 'cloudcode-cline'
}
[System.IO.File]::WriteAllText($keyFile, ($payload | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

if (-not (Test-AgentKey $saved.claude) -or -not (Test-AgentKey $saved.cline)) {
    Write-Host 'Ключи Claude или Cline не проходят проверку /v1/models.'
    exit 1
}

$syncWindow = Join-Path $Root 'workspace\Sync-AgentWindow.ps1'
if (Test-Path $syncWindow) {
    try { & $syncWindow } catch { Write-Host "Sync-AgentWindow: $($_.Exception.Message)" }
}

if ($restart) {
    Write-Host 'Нужен перезапуск шлюза: модели и настройки должны читаться из админки.'
    exit 2
}
exit 0
