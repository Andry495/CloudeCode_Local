$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
try { $Host.UI.RawUI.WindowTitle = 'CloudCode LiteLLM :8080' } catch {}

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }
$planPath = Join-Path $Root 'runtime\model-profile.json'
$context = 32768
if (Test-Path $planPath) {
    try {
        $plan = Get-Content $planPath -Raw | ConvertFrom-Json
        if ($plan.Context) { $context = [int]$plan.Context }
    } catch {}
}
$env:CLOUDCODE_SERVER_CONTEXT = [string]$context
if (-not $env:CLOUDCODE_MAX_OUTPUT_TOKENS) { $env:CLOUDCODE_MAX_OUTPUT_TOKENS = '4096' }
$env:CLOUDCODE_MAX_TOOL_RESULT_CHARS = '6000'
$env:CLOUDCODE_MAX_TOOL_RESULT_LINES = '120'
$env:LITELLM_TELEMETRY = 'False'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:PATH = @(
    (Join-Path $Root 'runtime\node'),
    (Join-Path $Root 'runtime\python'),
    (Join-Path $Root 'runtime\python\Scripts')
) -join ';' + ';' + $env:PATH

# Prisma engines and Node cache stay inside this folder.
$env:PRISMA_HOME_DIR = Join-Path $Root 'runtime\prisma-home'
$env:PRISMA_BINARY_CACHE_DIR = Join-Path $Root 'runtime\prisma-cache\binaries'
$env:PRISMA_NODEENV_CACHE_DIR = Join-Path $Root 'runtime\prisma-nodeenv'
$env:PRISMA_USE_GLOBAL_NODE = 'true'
$QueryEngine = Join-Path $Root 'runtime\prisma-cache\binaries\5.17.0\393aa359c9ad4a4bb28630fb5613f9c281cde053\node_modules\prisma\query-engine-windows.exe'
$SchemaEngine = Join-Path $Root 'runtime\prisma-cache\binaries\5.17.0\393aa359c9ad4a4bb28630fb5613f9c281cde053\node_modules\@prisma\engines\schema-engine-windows.exe'
if (-not (Test-Path $QueryEngine)) {
    $foundQuery = Get-ChildItem (Join-Path $Root 'runtime\prisma-cache') -Filter 'query-engine-windows.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($foundQuery) { $QueryEngine = $foundQuery.FullName }
}
if (-not (Test-Path $SchemaEngine)) {
    $foundSchema = Get-ChildItem (Join-Path $Root 'runtime\prisma-cache') -Filter 'schema-engine-windows.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($foundSchema) { $SchemaEngine = $foundSchema.FullName }
}
if (Test-Path $QueryEngine) { $env:PRISMA_QUERY_ENGINE_BINARY = $QueryEngine }
if (Test-Path $SchemaEngine) { $env:PRISMA_SCHEMA_ENGINE_BINARY = $SchemaEngine }

& (Join-Path $Root 'Ensure-PortableRuntime.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Ensure-PortableRuntime failed' }

$env:PATH = @(
    (Join-Path $Root 'runtime\node'),
    (Join-Path $Root 'runtime\python'),
    (Join-Path $Root 'runtime\python\Scripts')
) -join ';' + ';' + $env:PATH
if (-not (Test-Path $QueryEngine)) {
    $foundQuery = Get-ChildItem (Join-Path $Root 'runtime\prisma-cache') -Filter 'query-engine-windows.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($foundQuery) { $QueryEngine = $foundQuery.FullName }
}
if (-not (Test-Path $SchemaEngine)) {
    $foundSchema = Get-ChildItem (Join-Path $Root 'runtime\prisma-cache') -Filter 'schema-engine-windows.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($foundSchema) { $SchemaEngine = $foundSchema.FullName }
}
if (Test-Path $QueryEngine) { $env:PRISMA_QUERY_ENGINE_BINARY = $QueryEngine }
if (Test-Path $SchemaEngine) { $env:PRISMA_SCHEMA_ENGINE_BINARY = $SchemaEngine }

$Python = Join-Path $Root 'runtime\python\python.exe'
$LiteDir = Join-Path $Root 'workspace\litellm'
$Hook = Join-Path $LiteDir 'cloudcode_hooks.py'
$Runner = Join-Path $LiteDir 'run_proxy_win.py'
if (-not (Test-Path $Hook)) { throw "missing $Hook" }
if (-not (Test-Path $Runner)) { throw "missing $Runner" }

$prevImport = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& $Python -c "import litellm" 2>$null
$importCode = $LASTEXITCODE
$ErrorActionPreference = $prevImport
if ($importCode -ne 0) { throw 'LiteLLM не найден в runtime\python после доставки.' }

$alias = [string]$Config.alias
$apiKey = [string]$Config.apiKey
$port = [int]$Config.port
$maxOut = [int]$env:CLOUDCODE_MAX_OUTPUT_TOKENS
$upstream = "http://127.0.0.1:$ModelPort/v1"

# One local deployment. Claude picker ids are router aliases, not extra models.
$names = @($alias)
$claudeAliases = @(
    'claude-sonnet-4-5',
    'claude-sonnet-4-6',
    'claude-opus-4-5',
    'claude-opus-4-6',
    'claude-haiku-4-5'
)

function Invoke-LiteSql([string]$Sql) {
    $psql = Join-Path $Root 'runtime\postgres\bin\psql.exe'
    if (-not (Test-Path $psql)) { return $null }
    $tmp = Join-Path $env:TEMP 'cloudcode-gateway-query.sql'
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($tmp, $Sql, $utf8)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $out = & $psql -h 127.0.0.1 -p 5433 -U postgres -d litellm -t -A -f $tmp 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { return $null }
    return @($out | ForEach-Object { "$_" } | Where-Object { $_ -and $_.Trim() -and ($_ -notmatch 'ERROR:') })
}

Write-Host "Шлюз LiteLLM: http://127.0.0.1:$port/"
Write-Host "Админка:      http://127.0.0.1:$port/ui"
Write-Host "Вход:         admin / ключ из model.json"
Write-Host "Модель:       http://127.0.0.1:$ModelPort/"
Write-Host "Claude:       POST /v1/messages"
Write-Host "Cline:        POST /v1/chat/completions"
Write-Host "Готовность:   GET /health/liveliness"
Write-Host "Окно:         $context  max_tokens $maxOut"
Write-Host "PostgreSQL:   127.0.0.1:5433 из runtime\postgres"
Write-Host "Пока модель считает, LiteLLM шлёт SSE ping каждые 10 с."

& (Join-Path $Root 'serve-postgres.ps1')
$env:DATABASE_URL = 'postgresql://postgres@127.0.0.1:5433/litellm'

$dbModels = @(Invoke-LiteSql 'SELECT model_name FROM "LiteLLM_ProxyModelTable";')
$dbConfig = @(Invoke-LiteSql 'SELECT param_name FROM "LiteLLM_Config";')
$localInDb = $false
foreach ($name in $names) {
    if ($dbModels -contains $name) { $localInDb = $true; break }
}
$hasGeneral = $dbConfig -contains 'general_settings'
$hasRouter = $dbConfig -contains 'router_settings'

$yaml = New-Object System.Collections.Generic.List[string]
if (-not $localInDb) {
    [void]$yaml.Add('model_list:')
    foreach ($name in $names) {
        [void]$yaml.Add("  - model_name: $name")
        [void]$yaml.Add('    litellm_params:')
        [void]$yaml.Add("      model: openai/$alias")
        [void]$yaml.Add("      api_base: $upstream")
        [void]$yaml.Add("      api_key: $apiKey")
        [void]$yaml.Add("      max_tokens: $maxOut")
        [void]$yaml.Add('      timeout: 6000')
        [void]$yaml.Add('    model_info:')
        [void]$yaml.Add('      mode: chat')
        [void]$yaml.Add("      max_input_tokens: $context")
        [void]$yaml.Add("      max_output_tokens: $maxOut")
        [void]$yaml.Add("      max_tokens: $maxOut")
        [void]$yaml.Add('      health_check_max_tokens: 8')
        [void]$yaml.Add('      health_check_timeout: 120')
    }
}
[void]$yaml.Add('litellm_settings:')
[void]$yaml.Add('  drop_params: true')
[void]$yaml.Add('  telemetry: false')
[void]$yaml.Add('  request_timeout: 6000')
[void]$yaml.Add('  sse_keepalive_ping_interval_seconds: 10')
[void]$yaml.Add('  callbacks: cloudcode_hooks.proxy_handler_instance')
if (-not $hasRouter) {
    [void]$yaml.Add('router_settings:')
    [void]$yaml.Add('  routing_strategy: simple-shuffle')
    [void]$yaml.Add('  num_retries: 2')
    [void]$yaml.Add('  timeout: 6000')
    [void]$yaml.Add('  allowed_fails: 3')
    [void]$yaml.Add('  cooldown_time: 5')
    [void]$yaml.Add('  model_group_alias:')
    foreach ($picker in $claudeAliases) {
        [void]$yaml.Add("    ${picker}:")
        [void]$yaml.Add("      model: $alias")
        [void]$yaml.Add('      hidden: true')
    }
}
[void]$yaml.Add('general_settings:')
[void]$yaml.Add("  master_key: $apiKey")
[void]$yaml.Add('  database_url: os.environ/DATABASE_URL')
[void]$yaml.Add('  store_model_in_db: true')
# LiteLLM читает фоновую проверку до подключения к базе, поэтому эти ключи остаются в файле.
[void]$yaml.Add('  background_health_checks: true')
[void]$yaml.Add('  health_check_interval: 300')
[void]$yaml.Add('  health_check_skip_disabled_background_models: true')
if (-not $hasGeneral) {
    [void]$yaml.Add('  store_prompts_in_spend_logs: true')
}
[void]$yaml.Add('guardrails:')
[void]$yaml.Add('  - guardrail_name: cloudcode-local-checks')
[void]$yaml.Add('    litellm_params:')
[void]$yaml.Add('      guardrail: cloudcode_guardrail.CloudCodeLocalGuardrail')
[void]$yaml.Add('      mode: [pre_call, post_call]')
[void]$yaml.Add('      default_on: true')

$ConfigPath = Join-Path $LiteDir 'config.generated.yaml'
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllLines($ConfigPath, $yaml, $utf8)
if ($localInDb) {
    Write-Host 'Модели: из PostgreSQL, правятся в админке'
} else {
    Write-Host 'Модели: стартовый список, после запуска уйдут в PostgreSQL'
}
if ($hasGeneral -or $hasRouter) {
    Write-Host 'Настройки админки: PostgreSQL'
}

$UiPath = Join-Path $LiteDir 'ui'
if (-not (Test-Path (Join-Path $UiPath 'index.html'))) { throw "missing LiteLLM UI at $UiPath" }
$env:LITELLM_UI_PATH = $UiPath
$env:UI_USERNAME = 'admin'
$env:UI_PASSWORD = $apiKey
$env:DISABLE_ADMIN_UI = 'False'

$Prisma = Join-Path $Root 'runtime\python\Scripts\prisma.exe'
$Schema = Join-Path $Root 'runtime\python\Lib\site-packages\litellm\proxy\schema.prisma'
if (-not (Test-Path (Join-Path $Root 'runtime\python\Lib\site-packages\prisma\client.py'))) {
    Write-Host 'Генерирую Prisma client для админки...'
    $env:PATH = (Join-Path $Root 'runtime\python\Scripts') + ';' + (Join-Path $Root 'runtime\python') + ';' + (Join-Path $Root 'runtime\node') + ';' + $env:PATH
    $prevPrisma = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $Prisma generate --schema $Schema
    $prismaCode = $LASTEXITCODE
    $ErrorActionPreference = $prevPrisma
    if ($prismaCode -ne 0) { throw "prisma generate failed: $prismaCode" }
}

Set-Location $LiteDir
$env:PYTHONPATH = $LiteDir
$listenHost = '127.0.0.1'
if (Test-Path (Join-Path $Root 'runtime\listen-lan')) { $listenHost = '0.0.0.0' }
Write-Host "LiteLLM слушает ${listenHost}:$port"
& $Python $Runner --config $ConfigPath --port "$port" --host $listenHost
exit $LASTEXITCODE
