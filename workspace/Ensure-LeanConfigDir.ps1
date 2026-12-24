# Build a separate CLAUDE_CONFIG_DIR for hybrid local runs.
# Full ECC claude-home stays intact; lean dir has no 300+ skills and no ECC hook forest.
param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Full = Join-Path $Root 'claude-home'
$Lean = Join-Path $Root 'claude-home-lean'

New-Item -ItemType Directory -Force -Path $Lean | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Lean 'skills') | Out-Null
# Plugins in lean home inflate the window if Claude starts without --bare.
$leanPlugins = Join-Path $Lean 'plugins'
if (Test-Path $leanPlugins) {
    Remove-Item -LiteralPath $leanPlugins -Recurse -Force -ErrorAction SilentlyContinue
}

foreach ($name in @('cloudcode-continue', 'cloudcode-survey')) {
    $src = Join-Path $Full "skills\$name"
    if (-not (Test-Path $src)) {
        $src = Join-Path $Full "skills-ecc-full\$name"
    }
    $dst = Join-Path $Lean "skills\$name"
    if ((Test-Path $src) -and ($Force -or -not (Test-Path $dst))) {
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        Copy-Item $src $dst -Recurse -Force
    }
}

# Minimal settings: env + lean hygiene hooks only (NO ECC PreToolUse forest).
$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$claudeAuth = [string]$Config.apiKey
$keyFile = Join-Path $Root 'runtime\litellm-agent-keys.json'
if (Test-Path $keyFile) {
    try {
        $saved = Get-Content $keyFile -Raw | ConvertFrom-Json
        if ($saved.claude) { $claudeAuth = [string]$saved.claude }
    } catch {}
}
$planPath = Join-Path $Root 'runtime\model-profile.json'
$serverCtx = 32768
$claudeCtx = 0
if (Test-Path $planPath) {
    try {
        $p = Get-Content $planPath -Raw | ConvertFrom-Json
        if ($p.Context) { $serverCtx = [int]$p.Context }
        if ($p.ClaudeDeclaredContext) { $claudeCtx = [int]$p.ClaudeDeclaredContext }
    } catch {}
}
if ($claudeCtx -le $serverCtx) {
    # Match Claude Code 2.1.x: compact at declared - 4096 - 13000. Keep 2048 under the server cap.
    $claudeCtx = $serverCtx + 13000 - 2048
}

# Prefer live route window (Sync-AgentWindow / admin block-unblock).
$agentWindowPath = Join-Path $Root 'runtime\agent-window.json'
if (Test-Path $agentWindowPath) {
    try {
        $aw = Get-Content $agentWindowPath -Raw | ConvertFrom-Json
        if ($aw.agentContext) { $claudeCtx = [int]$aw.agentContext }
    } catch {}
}
# Prefer Cloud.ru agent window when primary route is cloud (written by Ensure-LiteLLMAdmin).
$cloudRoutePath = Join-Path $Root 'runtime\cloud-route.json'
if (Test-Path $cloudRoutePath) {
    try {
        $cr = Get-Content $cloudRoutePath -Raw | ConvertFrom-Json
        if ($cr.agentContext -and [int]$cr.agentContext -gt $claudeCtx) { $claudeCtx = [int]$cr.agentContext }
    } catch {}
}

$leanHooks = @{}
$leanHooksPath = Join-Path $Root 'workspace\agent-memory\lean-hooks.json'
if (Test-Path $leanHooksPath) {
    $leanHooks = (Get-Content $leanHooksPath -Raw | ConvertFrom-Json)
}

$settings = @{
    env = @{
        ANTHROPIC_BASE_URL = $(
            $gw = '127.0.0.1'
            $rp = Join-Path $Root 'route.json'
            if (Test-Path -LiteralPath $rp) {
                try {
                    $rj = Get-Content -LiteralPath $rp -Raw | ConvertFrom-Json
                    if ($rj.gatewayHost) { $gw = [string]$rj.gatewayHost }
                } catch {}
            }
            "http://${gw}:$($Config.port)"
        )
        ANTHROPIC_AUTH_TOKEN = $claudeAuth
        ANTHROPIC_API_KEY = ''
        ANTHROPIC_MODEL = $Config.alias
        CLAUDE_CODE_MAX_CONTEXT_TOKENS = "$claudeCtx"
        CLAUDE_CODE_MAX_OUTPUT_TOKENS = '4096'
        BASH_MAX_OUTPUT_LENGTH = '6000'
        CLAUDE_CODE_ATTRIBUTION_HEADER = '0'
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
        API_FORCE_IDLE_TIMEOUT = '0'
        CLAUDE_STREAM_IDLE_TIMEOUT_MS = '1800000'
        CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS = '1800000'
        API_TIMEOUT_MS = '1800000'
        CLAUDE_CODE_MAX_RETRIES = '2'
        BUN_CONFIG_HTTP_IDLE_TIMEOUT = '0'
        ECC_HOOKS_ENABLED = 'false'
        GATEGUARD_DISABLED = '1'
        ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
    }
    includeCoAuthoredBy = $false
    hooks = $leanHooks
}
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText(
    (Join-Path $Lean 'settings.json'),
    ($settings | ConvertTo-Json -Depth 6),
    $utf8
)
[System.IO.File]::WriteAllText(
    (Join-Path $Lean 'settings.local.json'),
    ($settings | ConvertTo-Json -Depth 6),
    $utf8
)

# Tiny identity / onboarding stub so Claude Code does not re-run heavy ECC onboarding
$claudeJson = @{
    hasCompletedOnboarding = $true
    lastOnboardingVersion = '2.1.322'
    numStartups = 1
}
[System.IO.File]::WriteAllText(
    (Join-Path $Lean '.claude.json'),
    ($claudeJson | ConvertTo-Json -Depth 4),
    $utf8
)

@(
    'LEAN CLAUDE_CONFIG_DIR for hybrid CloudCode.',
    'No ECC skill catalog, no ECC hook forest.',
    'Skills: cloudcode-continue, cloudcode-survey only.',
    'Full ECC remains in claude-home\ (not used while lean).'
) | Set-Content (Join-Path $Lean 'README.txt') -Encoding UTF8

Write-Host "OK lean config: $Lean"
return $Lean
