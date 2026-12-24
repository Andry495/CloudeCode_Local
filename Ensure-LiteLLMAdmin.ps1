# После старта LiteLLM: модели и настройки админки в PostgreSQL, ключи Claude и Cline.
# Код 0 — готово. Код 2 — шлюз нужно перезапустить, чтобы файл конфига отдал владение базе.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }
$alias = [string]$Config.alias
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
    return [bool](@($rows | ForEach-Object { "$_" } | Where-Object { $_ -and $_.Trim() -and ($_ -notmatch 'ERROR:') }).Count)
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

try {
    $null = Invoke-WebRequest -Uri ($base + '/health/liveliness') -UseBasicParsing -TimeoutSec 5
} catch {
    Write-Host "LiteLLM на порту $port ещё не отвечает."
    exit 1
}

$info = Invoke-Admin GET '/model/info' $null
$localDb = $false
$localConfigOnly = $false
foreach ($row in @($info.data)) {
    if ([string]$row.model_name -ne $alias) { continue }
    if ($row.model_info -and $row.model_info.db_model) { $localDb = $true }
    else { $localConfigOnly = $true }
}
if ($localConfigOnly -and -not $localDb) { $restart = $true }
if (-not $localDb) {
    $null = Invoke-Admin POST '/model/new' @{
        model_name = $alias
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
    Write-Host "Модель в админке: $alias"
    $restart = $true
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
foreach ($picker in $claudeAliases) {
    $aliasMap[$picker] = @{ model = $alias; hidden = $true }
}
if ($configNames -notcontains 'router_settings') {
    $update.router_settings = @{
        routing_strategy = 'simple-shuffle'
        num_retries = 2
        timeout = 6000
        allowed_fails = 3
        cooldown_time = 5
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
    $stale = $false
    foreach ($picker in $claudeAliases) {
        if (-not $current.ContainsKey($picker)) { $stale = $true; continue }
        $entry = $current[$picker]
        $target = $entry
        if ($entry -isnot [string] -and $entry.model) { $target = [string]$entry.model }
        if ([string]$target -ne $alias) { $stale = $true }
    }
    if ($stale) {
        foreach ($picker in $claudeAliases) {
            $current[$picker] = $aliasMap[$picker]
        }
        $update.router_settings = @{ model_group_alias = $current }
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
    $entry = $liveAliases[$picker]
    $target = $entry
    if ($entry -isnot [string] -and $entry.model) { $target = [string]$entry.model }
    if ([string]$target -ne $alias) { $aliasReady = $false; break }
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
    $restart = $true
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

if ($restart) {
    Write-Host 'Нужен перезапуск шлюза: модели и настройки должны читаться из админки.'
    exit 2
}
exit 0
