# Verify AGENT layer (hooks/skills/rules), not just gateway/model HTTP.
param([int]$TimeoutSec = 180)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not (Test-Path (Join-Path $Root 'model.json'))) {
    $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}
Set-Location $Root

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$Plan = Get-Content (Join-Path $Root 'runtime\model-profile.json') -Raw | ConvertFrom-Json
$OutDir = Join-Path $Root 'runtime\boot-verify'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$Log = Join-Path $OutDir 'agent-hooks-verify.log'
"=== Verify-AgentHooks $(Get-Date -Format o) ===" | Set-Content $Log

function Say([string]$Agent, [string]$Status, [string]$Detail) {
    $line = "[{0}] {1}: {2} — {3}" -f (Get-Date -Format 'HH:mm:ss'), $Agent, $Status, $Detail
    Write-Host $line
    Add-Content $Log $line
}

$fail = 0
$hookState = Join-Path $Root 'runtime\read-hygiene'
if (Test-Path $hookState) { Remove-Item -LiteralPath $hookState -Recurse -Force -ErrorAction SilentlyContinue }
$userPrompt = 'Посмотри проект. D:\project\neyro\cloudCode Возможно стоит не оптимальный драйвер. Может быть необходимо драйвер переписать или движек для нашего оборудования.'

# --- 1) Config presence: hooks + skills + lean prompt ---
$leanSettings = Join-Path $Root 'claude-home-lean\settings.json'
$hooksJson = Join-Path $Root 'workspace\agent-memory\lean-hooks.json'
$sysPrompt = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
$survey = Join-Path $Root 'claude-home-lean\skills\cloudcode-survey\SKILL.md'
$projHooks = Join-Path $Root '.claude\settings.json'
$clineRules = Join-Path $Root '.cline\rules\03-context-hygiene.md'
$clineGlobal = Join-Path $Root 'runtime\cline-home\data\settings\global-settings.json'

try {
    if (-not (Test-Path $leanSettings)) { throw 'missing claude-home-lean/settings.json' }
    if (-not (Test-Path $hooksJson)) { throw 'missing lean-hooks.json' }
    if (-not (Test-Path $sysPrompt)) { throw 'missing lean-system-prompt.md' }
    if (-not (Test-Path $survey)) { throw 'missing cloudcode-survey skill' }
    $s = Get-Content $leanSettings -Raw | ConvertFrom-Json
    if (-not $s.hooks.PreToolUse -or $s.hooks.PreToolUse.Count -lt 2) {
        throw 'lean settings missing PreToolUse hygiene hooks'
    }
    if (-not $s.hooks.UserPromptSubmit) { throw 'lean settings missing UserPromptSubmit' }
    if ([bool]$Plan.BareClaude) { throw 'BareClaude=true would skip hooks — thrashing risk' }
    $sysText = Get-Content $sysPrompt -Raw
    if ($sysText -notmatch 'limit=120|limit<=120') { throw 'lean prompt missing Read limit rule' }
    if ($sysText -notmatch 'model-profile|serve-model') { throw 'lean prompt missing CloudCode driver mapping' }
    $sk = Get-Content $survey -Raw
    if ($sk -notmatch 'limit≤120|limit<=120|ecc2') { throw 'survey skill missing thrashing guards' }
    $ph = Get-Content $projHooks -Raw | ConvertFrom-Json
    if (-not $ph.hooks.PreToolUse) { throw 'project .claude/settings.json missing hooks' }
    if (-not (Test-Path $clineRules)) { throw 'missing .cline rules hygiene' }
    & (Join-Path $Root 'Install-PortableCline.ps1') -ConfigOnly | Out-Null
    $cg = Get-Content $clineGlobal -Raw | ConvertFrom-Json
    if (-not $cg.customInstructions -or $cg.customInstructions.Length -lt 100) {
        throw 'Cline customInstructions empty'
    }
    Say 'config' 'OK' "hooks+survey+lean prompt; BareClaude=$($Plan.BareClaude); Cline customLen=$($cg.customInstructions.Length)"
} catch {
    Say 'config' 'FAIL' $_.Exception.Message
    $fail++
}

# --- 2) Hook units: Read deny + Bash deny + prompt-route ---
$node = Join-Path $Root 'runtime\node\node.exe'
function Invoke-Hook([string]$HookRel, [string]$Json) {
    $hook = Join-Path $Root $HookRel
    $in = Join-Path $OutDir 'hook-stdin.json'
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($in, $Json, $utf8)
    # Pipe bytes without PowerShell re-encoding; BOM previously made JSON.parse fail → empty ALLOW.
    $out = cmd /c "type `"$in`" | `"$node`" `"$hook`"" 2>&1 | Out-String
    return $out
}

try {
    $denyObj = @{
        tool_name = 'Read'
        cwd = $Root
        tool_input = @{ file_path = 'ecc/ecc2/src/main.rs' }
    }
    $denyRead = Invoke-Hook 'workspace\agent-memory\read-hygiene-hook.js' ($denyObj | ConvertTo-Json -Compress -Depth 5)
    if ($denyRead -notmatch '"deny"') { throw "read hook allow main.rs: $denyRead" }

    $allowObj = @{
        tool_name = 'Read'
        cwd = $Root
        tool_input = @{ file_path = 'ecc/ecc2/src/main.rs'; offset = 1; limit = 80 }
    }
    $allowChunk = Invoke-Hook 'workspace\agent-memory\read-hygiene-hook.js' ($allowObj | ConvertTo-Json -Compress -Depth 5)
    if ($allowChunk -match '"deny"') { throw "read hook denied chunked main.rs: $allowChunk" }

    $denyBash = Invoke-Hook 'workspace\agent-memory\tool-hygiene-hook.js' `
        '{"tool_name":"Bash","tool_input":{"command":"Get-ChildItem -Recurse runtime"}}'
    if ($denyBash -notmatch '"deny"') { throw "bash hook allow Recurse: $denyBash" }

    $routeObj = @{ prompt = $userPrompt }
    $route = Invoke-Hook 'workspace\agent-memory\prompt-route-hook.js' ($routeObj | ConvertTo-Json -Compress -Depth 3)
    if ($route -notmatch 'cloudcode-survey|survey') {
        throw "prompt-route missed survey: $route"
    }
    Say 'hooks' 'OK' 'deny whole main.rs; allow chunk; deny Recurse; survey auto-route'
} catch {
    Say 'hooks' 'FAIL' $_.Exception.Message
    $fail++
}

# --- 3) Launch argv that Start-CloudCode would use (must NOT include --bare) ---
try {
    $start = Get-Content (Join-Path $Root 'Start-CloudCode.ps1') -Raw
    if ($start -match '\$bare\s*=\s*\$Plan\.BareClaude\s*-or\s*\$Plan\.LeanHome') {
        throw 'Start-CloudCode still ORs LeanHome into --bare'
    }
    if ($start -notmatch 'hygiene hooks') {
        throw 'Start-CloudCode missing hygiene hooks launch message'
    }
    if ($start -notmatch "Add\('-s'\)") {
        throw 'Start-CloudCode Cline missing -s lean prompt'
    }
    Say 'launcher' 'OK' 'hybrid uses lean+hooks (no forced --bare); Cline -s wired'
} catch {
    Say 'launcher' 'FAIL' $_.Exception.Message
    $fail++
}

# --- 4) Live Claude agent (-p) with survey prompt + lean settings (hooks loaded) ---
function Test-Http([int]$Port) {
    foreach ($p in @('/health/liveliness', '/health', '/v1/models')) {
        try {
            $r = Invoke-WebRequest "http://127.0.0.1:$Port$p" -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -ge 200) { return $true }
        } catch {}
    }
    return $false
}

if (-not (Test-Http 8081) -or -not (Test-Http 8080)) {
    Say 'stack' 'FAIL' 'model/gateway down — start Start-CloudCode / serve-*.ps1 first'
    $fail++
} else {
    Say 'stack' 'OK' '8080+8081 up (needed by agent, not the thing under test)'
}

$claudeExe = Join-Path $Root 'runtime\claude\node_modules\@anthropic-ai\claude-code\bin\claude.exe'
if (-not (Test-Path $claudeExe)) {
    Say 'claude-agent' 'FAIL' "missing $claudeExe"
    $fail++
} elseif ($fail -eq 0 -or (Test-Http 8080)) {
    try {
        $env:CLAUDE_CONFIG_DIR = Join-Path $Root 'claude-home-lean'
        $env:ANTHROPIC_BASE_URL = "http://127.0.0.1:$($Config.port)"
        $env:ANTHROPIC_API_KEY = $Config.apiKey
        $env:ANTHROPIC_AUTH_TOKEN = $Config.apiKey
        $declaredCtx = [int]$Plan.Context + 13000 - 2048
        if ($Plan.PSObject.Properties.Name -contains 'ClaudeDeclaredContext' -and [int]$Plan.ClaudeDeclaredContext -gt [int]$Plan.Context) {
            $declaredCtx = [int]$Plan.ClaudeDeclaredContext
        }
        $env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$declaredCtx"
        $env:ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
        $env:ECC_HOOKS_ENABLED = 'false'
        $env:GATEGUARD_DISABLED = '1'
        $sysText = (Get-Content $sysPrompt -Raw).Trim()
        # Force text-only first turn so we validate prompt+skills routing without tool floods
        $p = @"
$userPrompt

Ответь ТОЛЬКО текстом (tools запрещены в этом тесте):
1) Какой скил/режим включаешь (survey?)
2) Что считаешь драйвером CloudCode (пути файлов)
3) Первая команда которую выполнишь
Не предлагай читать ecc/ecc2/src/main.rs целиком.
"@
        $outFile = Join-Path $OutDir 'agent-claude-survey.txt'
        $job = Start-Job -ScriptBlock {
            param($v)
            Set-Location $v.Root
            $env:CLAUDE_CONFIG_DIR = $v.ConfigDir
            $env:ANTHROPIC_BASE_URL = $v.BaseUrl
            $env:ANTHROPIC_API_KEY = $v.Key
            $env:ANTHROPIC_AUTH_TOKEN = $v.Key
            $env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = $v.Ctx
            $env:ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
            $env:ECC_HOOKS_ENABLED = 'false'
            $env:GATEGUARD_DISABLED = '1'
            & $v.Exe --model $v.Alias --system-prompt $v.Sys `
                --strict-mcp-config --mcp-config $v.Mcp --settings $v.Settings `
                --exclude-dynamic-system-prompt-sections `
                -p $v.Prompt --output-format text 2>&1 | Out-String
        } -ArgumentList @{
            Root = $Root
            Exe = $claudeExe
            Alias = $Config.alias
            Sys = $sysText
            Mcp = (Join-Path $Root 'workspace\mcp-lean.json')
            Settings = $leanSettings
            Prompt = $p
            ConfigDir = $env:CLAUDE_CONFIG_DIR
            BaseUrl = $env:ANTHROPIC_BASE_URL
            Key = $Config.apiKey
            Ctx = "$declaredCtx"
        }
        if (-not (Wait-Job $job -Timeout $TimeoutSec)) {
            Stop-Job $job -ErrorAction SilentlyContinue
            Remove-Job $job -Force -ErrorAction SilentlyContinue
            throw "Claude agent timed out after ${TimeoutSec}s"
        }
        $out = Receive-Job $job | Out-String
        Remove-Job $job -Force -ErrorAction SilentlyContinue
        [System.IO.File]::WriteAllText($outFile, $out)
        if ($out -match 'Context limit reached|Autocompact is thrashing') {
            throw 'Claude agent hit context/thrashing on survey prompt'
        }
        $clean = ($out -replace '\[claude-code:[^\]]+\][^\r\n]*', '').Trim()
        if ($clean.Length -lt 40) { throw "Claude empty: $out" }
        $hasSurvey = $clean -match '(?i)survey|обзор|зон|ledger|graphify'
        $hasDriver = $clean -match '(?i)model-profile|serve-model|gateway|hybrid|драйвер'
        $badEcc = $clean -match 'ecc2\\src\\main\.rs|ecc/ecc2/src/main\.rs' -and $clean -notmatch 'не (читать|предлага)|not read|avoid|не предлага'
        $detail = "reply $($clean.Length)c; surveyCue=$hasSurvey driverCue=$hasDriver"
        if (-not $hasSurvey -and -not $hasDriver) {
            throw "Claude reply missing survey/driver cues: $($clean.Substring(0,[Math]::Min(400,$clean.Length)))"
        }
        Say 'claude-agent' 'OK' $detail
        Add-Content $Log ("CLAUDE_PREVIEW: " + $clean.Substring(0, [Math]::Min(500, $clean.Length)))
    } catch {
        Say 'claude-agent' 'FAIL' $_.Exception.Message
        $fail++
    }
}

# --- 5) Live Cline agent with -s lean prompt + same survey text ---
$cline = Join-Path $Root 'runtime\cline\node_modules\@cline\cli-windows-x64\bin\cline.exe'
if (-not (Test-Path $cline)) {
    Say 'cline-agent' 'FAIL' 'cline.exe missing'
    $fail++
} elseif (Test-Http 8080) {
    try {
        $clineHome = Join-Path $Root 'runtime\cline-home'
        $sysText = (Get-Content $sysPrompt -Raw).Trim()
        $p = @"
$userPrompt

Ответь ТОЛЬКО текстом (tools запрещены в этом тесте):
1) survey или нет
2) драйвер CloudCode = какие файлы
3) первая команда
Не читай ecc2/main.rs.
"@
        $outFile = Join-Path $OutDir 'agent-cline-survey.txt'
        $job = Start-Job -ScriptBlock {
            param($v)
            Set-Location $v.Root
            $env:CLINE_DIR = $v.Home
            $env:CLINE_DATA_DIR = Join-Path $v.Home 'data'
            $env:CLINE_TRUST_WORKSPACE = '1'
            $env:PATH = (Join-Path $v.Root 'runtime\node') + ';' + $env:PATH
            & $v.Exe --cwd $v.Root --config $v.Home --data-dir (Join-Path $v.Home 'data') `
                -P openai-compatible -k $v.Key -m $v.Alias `
                --thinking none --compaction basic --timeout $v.Timeout --retries 1 `
                -s $v.Sys --auto-approve true $v.Prompt 2>&1 | Out-String
        } -ArgumentList @{
            Root = $Root
            Exe = $cline
            Home = $clineHome
            Alias = $Config.alias
            Key = $Config.apiKey
            Sys = $sysText
            Prompt = $p
            Timeout = $TimeoutSec
        }
        if (-not (Wait-Job $job -Timeout ($TimeoutSec + 30))) {
            Stop-Job $job -ErrorAction SilentlyContinue
            Remove-Job $job -Force -ErrorAction SilentlyContinue
            throw "Cline agent timed out"
        }
        $out = Receive-Job $job | Out-String
        Remove-Job $job -Force -ErrorAction SilentlyContinue
        [System.IO.File]::WriteAllText($outFile, $out)
        if ($out -match 'Context limit reached|Autocompact is thrashing|ConnectionRefused|Cannot connect to API') {
            throw "Cline agent error: $($out.Substring(0,[Math]::Min(300,$out.Length)))"
        }
        $clean = ($out -replace '\x1b\[[0-9;]*m', '').Trim()
        if ($clean.Length -lt 40) { throw "Cline empty: $out" }
        $hasDriver = $clean -match '(?i)model-profile|serve-model|gateway|hybrid|драйвер|survey|ledger|graphify'
        if (-not $hasDriver) {
            throw "Cline reply missing driver/survey cues: $($clean.Substring(0,[Math]::Min(400,$clean.Length)))"
        }
        Say 'cline-agent' 'OK' "reply $($clean.Length)c with survey/driver cues"
        Add-Content $Log ("CLINE_PREVIEW: " + $clean.Substring(0, [Math]::Min(500, $clean.Length)))
    } catch {
        Say 'cline-agent' 'FAIL' $_.Exception.Message
        $fail++
    }
}

Write-Host ''
if ($fail -eq 0) {
    Write-Host 'AGENT HOOKS/SKILLS VERIFY PASSED'
    exit 0
}
Write-Host "AGENT HOOKS/SKILLS VERIFY FAILED ($fail)"
exit 1
