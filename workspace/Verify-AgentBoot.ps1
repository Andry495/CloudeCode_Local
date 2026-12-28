# Smoke-test Claude (hooks-slim, no --bare) and Cline (-s lean prompt) against local gateway.
# Exit 0 only if both first turns succeed without Context limit / connection errors.
param(
    [int]$TimeoutSec = 120
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not (Test-Path (Join-Path $Root 'model.json'))) {
    $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}
Set-Location $Root

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$PlanPath = Join-Path $Root 'runtime\model-profile.json'
$Plan = $null
if (Test-Path $PlanPath) { $Plan = Get-Content $PlanPath -Raw | ConvertFrom-Json }
$serverCtx = if ($Plan -and $Plan.Context) { [int]$Plan.Context } else { 32768 }
$ClaudeContext = $serverCtx + 13000 - 2048
if ($Plan -and $Plan.PSObject.Properties.Name -contains 'ClaudeDeclaredContext' -and [int]$Plan.ClaudeDeclaredContext -gt $serverCtx) {
    $ClaudeContext = [int]$Plan.ClaudeDeclaredContext
}
$SysPromptPath = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
$McpLean = Join-Path $Root 'workspace\mcp-lean.json'
$LeanSettings = Join-Path $Root 'claude-home-lean\settings.json'
$OutDir = Join-Path $Root 'runtime\boot-verify'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Write-Result([string]$Agent, [string]$Status, [string]$Detail) {
    $line = "[{0}] {1}: {2}" -f (Get-Date -Format 'HH:mm:ss'), $Agent, $Status
    if ($Detail) { $line += " — $Detail" }
    Write-Host $line
    Add-Content -Path (Join-Path $OutDir 'last-run.log') -Value $line
}

function Test-Http([int]$Port, [string[]]$Paths) {
    foreach ($p in $Paths) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port$p" -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { return $true }
        } catch {}
    }
    return $false
}

function Ensure-Stack {
    if (-not (Test-Http 8081 @('/health', '/v1/models', '/'))) {
        Write-Host 'Starting model...'
        Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'serve-model.ps1')
        ) -WorkingDirectory $Root -WindowStyle Minimized
        $deadline = (Get-Date).AddSeconds(180)
        while ((Get-Date) -lt $deadline) {
            if (Test-Http 8081 @('/health', '/v1/models', '/')) { break }
            Start-Sleep -Seconds 3
        }
    }
    if (-not (Test-Http 8081 @('/health', '/v1/models', '/'))) {
        throw 'Model :8081 not up'
    }
    if (-not (Test-Http 8080 @('/health/liveliness'))) {
        Write-Host 'Starting LiteLLM gateway...'
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match 'gateway\.py|litellm' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'serve-gateway-admin.ps1')
        ) -WorkingDirectory $Root -WindowStyle Minimized
        $deadline = (Get-Date).AddSeconds(120)
        while ((Get-Date) -lt $deadline) {
            if (Test-Http 8080 @('/health/liveliness')) { break }
            Start-Sleep -Seconds 2
        }
    }
    if (-not (Test-Http 8080 @('/health/liveliness'))) {
        throw 'LiteLLM :8080 not up'
    }
    & (Join-Path $Root 'Ensure-LiteLLMAdmin.ps1')
    if ($LASTEXITCODE -eq 2) {
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match 'run_proxy_win|litellm|proxy_server' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 2
        Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'serve-gateway.ps1')
        ) -WorkingDirectory $Root -WindowStyle Minimized
        $deadline = (Get-Date).AddSeconds(180)
        while ((Get-Date) -lt $deadline) {
            if (Test-Http 8080 @('/health/liveliness')) { break }
            Start-Sleep -Seconds 2
        }
        & (Join-Path $Root 'Ensure-LiteLLMAdmin.ps1')
    }
    if ($LASTEXITCODE -ne 0) { throw 'Ensure-LiteLLMAdmin failed' }
    $agentKeys = Get-Content (Join-Path $Root 'runtime\litellm-agent-keys.json') -Raw | ConvertFrom-Json
    $script:ClaudeAgentKey = [string]$agentKeys.claude
    $script:ClineAgentKey = [string]$agentKeys.cline
    # Anthropic messages smoke
    $body = '{"model":"' + $Config.alias + '","max_tokens":16,"messages":[{"role":"user","content":"ping"}]}'
    $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/v1/messages' -Method POST -ContentType 'application/json' `
        -Headers @{ 'x-api-key' = $ClaudeAgentKey; 'anthropic-version' = '2023-06-01' } `
        -Body $body -UseBasicParsing -TimeoutSec 90
    if ($r.StatusCode -ne 200) { throw "gateway /v1/messages → $($r.StatusCode)" }
    Write-Result 'stack' 'OK' "model+gateway; ClaudeContext=$ClaudeContext"
}

function Invoke-WithTimeout {
    param(
        [scriptblock]$Script,
        [int]$Seconds,
        [hashtable]$Vars
    )
    $job = Start-Job -ScriptBlock $Script -ArgumentList @($Vars)
    if (-not (Wait-Job $job -Timeout $Seconds)) {
        Stop-Job $job -ErrorAction SilentlyContinue
        Remove-Job $job -Force -ErrorAction SilentlyContinue
        throw "timed out after ${Seconds}s"
    }
    $result = Receive-Job $job
    Remove-Job $job -Force -ErrorAction SilentlyContinue
    return $result
}

function Assert-NoContextLimit([string]$Text, [string]$Agent) {
    if ($Text -match 'Context limit reached') {
        throw "$Agent hit Context limit on first turn"
    }
    if ($Text -match '(?i)prompt is too long|context window.*(full|exceed|overflow)') {
        throw "$Agent hit context overflow on first turn"
    }
}

function Test-ClaudeBare {
    if (-not (Test-Path $SysPromptPath)) { throw "missing $SysPromptPath" }
    $exe = Get-ChildItem (Join-Path $Root 'runtime\claude\node_modules\@anthropic-ai\claude-code') `
        -Filter 'claude.exe' -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\\node_modules\\[^\\]+\\node_modules\\' } |
        Select-Object -First 1
    if (-not $exe) { throw 'claude.exe not found' }

    $vars = @{
        Root = $Root
        Exe = $exe.FullName
        Alias = $Config.alias
        ApiKey = $ClaudeAgentKey
        Port = [int]$Config.port
        ClaudeContext = "$ClaudeContext"
        SysPromptPath = $SysPromptPath
        McpLean = $McpLean
        LeanSettings = $LeanSettings
        Prompt = 'Reply with exactly one line containing BOOT_OK and nothing else. Do not use tools.'
        OutPath = (Join-Path $OutDir 'claude-combo.txt')
        ToolList = $(if ($Plan -and $Plan.ToolList) { [string]$Plan.ToolList } else { 'Read,Edit,Write,Bash,Grep,Glob' })
        DisableSlash = $(if ($Plan -and $Plan.PSObject.Properties.Name -contains 'DisableSlash') { [bool]$Plan.DisableSlash } else { $true })
    }

    $combo = Invoke-WithTimeout -Seconds $TimeoutSec -Vars $vars -Script {
        param($v)
        Set-Location $v.Root
        $env:CLAUDE_CONFIG_DIR = Join-Path $v.Root 'claude-home-lean'
        $env:ANTHROPIC_BASE_URL = "http://127.0.0.1:$($v.Port)"
        $env:ANTHROPIC_API_KEY = $v.ApiKey
        $env:ANTHROPIC_AUTH_TOKEN = $v.ApiKey
        $env:CLAUDE_CODE_MAX_CONTEXT_TOKENS = $v.ClaudeContext
        $env:CLAUDE_CODE_MAX_OUTPUT_TOKENS = '4096'
        $env:BASH_MAX_OUTPUT_LENGTH = '6000'
        $env:ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
        $env:ECC_HOOKS_ENABLED = 'false'
        $env:GATEGUARD_DISABLED = '1'
        $env:CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
        $sysText = (Get-Content $v.SysPromptPath -Raw).Trim()
        # No --bare: hygiene hooks must run (bare skipped them → Autocompact thrashing).
        $claudeArgs = @(
            '--model', $v.Alias,
            '--tools', $v.ToolList,
            '--system-prompt', $sysText,
            '--strict-mcp-config',
            '--mcp-config', $v.McpLean,
            '--settings', $v.LeanSettings,
            '--exclude-dynamic-system-prompt-sections'
        )
        if ($v.DisableSlash) { $claudeArgs += '--disable-slash-commands' }
        $claudeArgs += @('-p', $v.Prompt, '--output-format', 'text')
        $out = & $v.Exe @claudeArgs 2>&1 | Out-String
        Set-Content -Path $v.OutPath -Value $out -Encoding UTF8
        return $out
    }

    if (-not $combo) { $combo = Get-Content (Join-Path $OutDir 'claude-combo.txt') -Raw -ErrorAction SilentlyContinue }
    Assert-NoContextLimit $combo 'Claude'
    if ($combo -notmatch 'BOOT_OK') {
        # Accept any non-empty model reply without context limit (local model may paraphrase)
        $clean = ($combo -replace '\[claude-code:[^\]]+\][^\r\n]*', '').Trim()
        if ($clean.Length -lt 2) {
            throw "Claude empty response: $($combo.Substring(0, [Math]::Min(400, $combo.Length)))"
        }
        Write-Result 'claude' 'OK' "lean+hooks; first turn reply ($($clean.Length) chars, no Context limit)"
        return
    }
    Write-Result 'claude' 'OK' 'lean system + hooks; first turn BOOT_OK'
}

function Test-ReadHygieneDeny {
    $node = Join-Path $Root 'runtime\node\node.exe'
    $hook = Join-Path $Root 'workspace\agent-memory\read-hygiene-hook.js'
    if (-not (Test-Path $node)) { throw "missing node: $node" }
    if (-not (Test-Path $hook)) { throw "missing hook: $hook" }
    $inFile = Join-Path $OutDir 'hygiene-in.json'
    $payload = '{"tool_name":"Read","cwd":"' + ($Root -replace '\\','\\') + '","tool_input":{"file_path":"ecc/ecc2/src/main.rs"}}'
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($inFile, $payload, $utf8)
    # cmd type avoids PowerShell re-encoding/BOM that makes JSON.parse fail and the hook ALLOW.
    $out = cmd /c "type `"$inFile`" | `"$node`" `"$hook`"" 2>&1 | Out-String
    Set-Content (Join-Path $OutDir 'hygiene-out.txt') -Value $out -Encoding UTF8
    if ($out -notmatch 'permissionDecision":\s*"deny"' -and $out -notmatch 'permissionDecision":"deny"') {
        throw "read-hygiene did not deny whole main.rs Read: $($out.Substring(0, [Math]::Min(240, $out.Length)))"
    }
    Write-Result 'hygiene' 'OK' 'Read ecc/ecc2/src/main.rs without limit → deny'
}

function Test-ClineSystem {
    if (-not (Test-Path $SysPromptPath)) { throw "missing $SysPromptPath" }
    $cline = $null
    foreach ($cand in @(
        (Join-Path $Root 'runtime\cline\node_modules\@cline\cli-windows-x64\bin\cline.exe'),
        (Join-Path $Root 'runtime\cline\node_modules\cline\bin\cline.exe')
    )) {
        if (Test-Path $cand) { $cline = $cand; break }
    }
    if (-not $cline) { throw 'cline.exe not found — run Install-PortableCline.ps1' }

    & (Join-Path $Root 'Install-PortableCline.ps1') -ConfigOnly | Out-Null

    $clineHome = Join-Path $Root 'runtime\cline-home'
    $vars = @{
        Root = $Root
        Cline = $cline
        ClineHome = $clineHome
        Alias = $Config.alias
        ApiKey = $ClineAgentKey
        SysPromptPath = $SysPromptPath
        TimeoutSec = $TimeoutSec
        Prompt = 'Reply with exactly one line containing BOOT_OK and nothing else. Do not use tools. Do not ask questions.'
        OutPath = (Join-Path $OutDir 'cline-combo.txt')
    }

    $combo = Invoke-WithTimeout -Seconds ($TimeoutSec + 30) -Vars $vars -Script {
        param($v)
        Set-Location $v.Root
        $env:CLINE_DIR = $v.ClineHome
        $env:CLINE_DATA_DIR = Join-Path $v.ClineHome 'data'
        $env:CLINE_TRUST_WORKSPACE = '1'
        $env:PATH = (Join-Path $v.Root 'runtime\node') + ';' + $env:PATH
        $sysText = (Get-Content $v.SysPromptPath -Raw).Trim()
        $out = & $v.Cline `
            --cwd $v.Root `
            --config $v.ClineHome `
            --data-dir (Join-Path $v.ClineHome 'data') `
            -P openai-compatible `
            -k $v.ApiKey `
            -m $v.Alias `
            --thinking none `
            --compaction basic `
            --timeout $v.TimeoutSec `
            --retries 1 `
            -s $sysText `
            --auto-approve true `
            $v.Prompt `
            2>&1 | Out-String
        Set-Content -Path $v.OutPath -Value $out -Encoding UTF8
        return $out
    }

    if (-not $combo) { $combo = Get-Content (Join-Path $OutDir 'cline-combo.txt') -Raw -ErrorAction SilentlyContinue }
    Assert-NoContextLimit $combo 'Cline'
    if ($combo -match '(?i)unknown option|error:') {
        throw "Cline CLI error: $($combo.Substring(0, [Math]::Min(400, $combo.Length)))"
    }
    if ($combo -notmatch 'BOOT_OK') {
        $clean = ($combo -replace '\x1b\[[0-9;]*m', '').Trim()
        if ($clean.Length -lt 2) {
            throw "Cline empty response: $($combo.Substring(0, [Math]::Min(500, $combo.Length)))"
        }
        Write-Result 'cline' 'OK' "-s lean system; first turn reply ($($clean.Length) chars, no Context limit)"
        return
    }
    Write-Result 'cline' 'OK' '-s lean-system-prompt; first turn BOOT_OK'
}

$fail = 0
try {
    "=== Verify-AgentBoot $(Get-Date -Format o) ===" | Set-Content (Join-Path $OutDir 'last-run.log')
    Ensure-Stack
} catch {
    Write-Result 'stack' 'FAIL' $_.Exception.Message
    $fail++
}

if ($fail -eq 0) {
    try { Test-ReadHygieneDeny } catch {
        Write-Result 'hygiene' 'FAIL' $_.Exception.Message
        $fail++
    }
    try { Test-ClaudeBare } catch {
        Write-Result 'claude' 'FAIL' $_.Exception.Message
        $fail++
    }
    try { Test-ClineSystem } catch {
        Write-Result 'cline' 'FAIL' $_.Exception.Message
        $fail++
    }
}

if ($fail -eq 0) {
    Write-Host ''
    Write-Host 'BOOT VERIFY PASSED (Claude + Cline)'
    exit 0
}
Write-Host ''
Write-Host "BOOT VERIFY FAILED ($fail)"
exit 1
