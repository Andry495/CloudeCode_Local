# Auto-pick Claude/Cline agent window + launch mode so system+tools fit under llama -c.
# Agents do not guess: launcher measures/estimates overhead and selects bare/slim/full.

function Get-ApproxTokensFromText([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return 0 }
    # Local heuristic: ~4 chars/token for mixed RU/EN; floor at words*1.3
    $chars = $Text.Length
    $byChars = [Math]::Ceiling($chars / 4.0)
    $words = ([regex]::Matches($Text, '\S+')).Count
    $byWords = [Math]::Ceiling($words * 1.3)
    return [int]([Math]::Max($byChars, $byWords))
}

function Get-AgentOverheadEstimate {
    param(
        [string]$Root,
        [bool]$Bare,
        [string]$ToolList, # empty = default full built-ins
        [bool]$LeanHome
    )

    $sysPath = Join-Path $Root 'workspace\agent-memory\lean-system-prompt.md'
    $sysTokens = 0
    if (Test-Path $sysPath) {
        $sysTokens = Get-ApproxTokensFromText (Get-Content $sysPath -Raw)
    } else {
        $sysTokens = 500
    }

    # Measured on this kit: bare-slim first request ≈ 1.6k tokens; hooks+slim tools also boot on 32k.
    # Old 22–28k estimates forced --bare and skipped hygiene hooks → find/dir dumps filled the window.
    $toolTokens = 18000
    if ($ToolList) {
        $n = @($ToolList.Split(',') | Where-Object { $_.Trim() }).Count
        if ($n -le 0) { $toolTokens = 500 }
        elseif ($n -le 6) { $toolTokens = 3500 }
        elseif ($n -le 12) { $toolTokens = 8000 }
        else { $toolTokens = 14000 }
    }

    $skillTokens = 0
    if (-not $Bare -and $LeanHome) {
        foreach ($sk in @('cloudcode-survey', 'cloudcode-continue')) {
            $p = Join-Path $Root "claude-home-lean\skills\$sk\SKILL.md"
            if (Test-Path $p) { $skillTokens += Get-ApproxTokensFromText (Get-Content $p -Raw) }
        }
        $skillTokens = [int]($skillTokens * 0.5) + 1200
    } elseif (-not $Bare) {
        $skillTokens = 12000
    }

    $hookTokens = 0
    if (-not $Bare) {
        $hookTokens = 400 # lean PreToolUse only
    }

    $claudeMd = 0
    foreach ($f in @('CLAUDE.md', 'AGENTS.md')) {
        $p = Join-Path $Root $f
        if (Test-Path $p) { $claudeMd += Get-ApproxTokensFromText (Get-Content $p -Raw) }
    }
    if ($Bare) { $claudeMd = [Math]::Min($claudeMd, 200) }

    $mcpTokens = 200
    $runtime = if ($Bare) { 800 } else { 1200 }

    return [int]($sysTokens + $toolTokens + $skillTokens + $hookTokens + $claudeMd + $mcpTokens + $runtime)
}

# Claude Code 2.1.x autocompact: threshold = declaredWindow - min(maxOutput, 20000) - 13000.
# Declaring the real llama window on 32k makes compact fire near 16k and thrash.
# Declare server + 13000 - safety so compact lands just under the real server window.
function Get-ClaudeDeclaredContext {
    param(
        [int]$ServerContext,
        [int]$SafetyMargin = 2048
    )
    if ($ServerContext -lt 8192) { $ServerContext = 8192 }
    if ($SafetyMargin -lt 2048) { $SafetyMargin = 2048 }
    return [int]($ServerContext + 13000 - $SafetyMargin)
}

function Get-ClaudeCompactThreshold {
    param(
        [int]$ServerContext,
        [int]$MaxOutputTokens = 4096,
        [int]$SafetyMargin = 2048
    )
    $declared = Get-ClaudeDeclaredContext -ServerContext $ServerContext -SafetyMargin $SafetyMargin
    $outputReserve = [Math]::Min($MaxOutputTokens, 20000)
    return [int]($declared - $outputReserve - 13000)
}

function Get-AgentContextFit {
    param(
        [string]$Root,
        [int]$ServerContext,
        [bool]$LeanHome = $true,
        [int]$MinWorkingRoom = 6144,
        [int]$SafetyMargin = 1024
    )

    if ($ServerContext -lt 8192) { $ServerContext = 8192 }
    if ($SafetyMargin -lt 2048) { $SafetyMargin = 2048 }
    # On ≤32k local windows need more headroom — autocompact thrash buffer.
    if ($ServerContext -le 32768 -and $MinWorkingRoom -lt 8192) { $MinWorkingRoom = 8192 }
    $budget = $ServerContext - $SafetyMargin
    $slimTools = 'Read,Edit,Write,Bash,Grep,Glob'

    # Richest → leanest. Pick first that leaves MinWorkingRoom.
    $candidates = @(
        [pscustomobject]@{ Name = 'full'; BareClaude = $false; SlimTools = $false; ToolList = ''; DisableSlash = $false },
        [pscustomobject]@{ Name = 'hooks-slim'; BareClaude = $false; SlimTools = $true; ToolList = $slimTools; DisableSlash = $true },
        [pscustomobject]@{ Name = 'bare-slim'; BareClaude = $true; SlimTools = $true; ToolList = $slimTools; DisableSlash = $true }
    )

    $picked = $null
    $rows = @()
    foreach ($c in $candidates) {
        $oh = Get-AgentOverheadEstimate -Root $Root -Bare $c.BareClaude -ToolList $c.ToolList -LeanHome $LeanHome
        $room = $budget - $oh
        $rows += [pscustomobject]@{
            Name = $c.Name
            Overhead = $oh
            WorkingRoom = $room
            Fits = ($room -ge $MinWorkingRoom)
            BareClaude = $c.BareClaude
            SlimTools = $c.SlimTools
            ToolList = $c.ToolList
            DisableSlash = $c.DisableSlash
        }
        if (-not $picked -and $room -ge $MinWorkingRoom) {
            $picked = $rows[-1]
        }
    }

    if (-not $picked) {
        # Nothing fits MinWorkingRoom — take leanest and shrink Claude window? No: window must be >= overhead.
        # Raise effective need: use leanest and set ClaudeContext = ServerContext; caller may raise server.
        $picked = $rows[-1]
        $picked | Add-Member -NotePropertyName Forced -NotePropertyValue $true -Force
    }

    # Cline sees the real llama window. Claude Code 2.1.x compact uses
    # declaredWindow - min(maxOutput, 20000) - 13000, so the declared value
    # must be inflated or compact fires near 16k and thrashes on a 32k server.
    $claudeCtx = $ServerContext
    $declaredCtx = Get-ClaudeDeclaredContext -ServerContext $ServerContext
    $compactAt = Get-ClaudeCompactThreshold -ServerContext $ServerContext
    $needsBump = $picked.Overhead -ge ($ServerContext - 2048)

    return [pscustomobject]@{
        AgentMode             = $picked.Name
        BareClaude            = [bool]$picked.BareClaude
        SlimTools             = [bool]$picked.SlimTools
        ToolList              = [string]$picked.ToolList
        DisableSlash          = [bool]$picked.DisableSlash
        OverheadTokens        = [int]$picked.Overhead
        WorkingRoomTokens     = [int]$picked.WorkingRoom
        ClaudeContext         = [int]$claudeCtx
        ClaudeDeclaredContext = [int]$declaredCtx
        CompactAtTokens       = [int]$compactAt
        ServerContext         = [int]$ServerContext
        MinWorkingRoom        = [int]$MinWorkingRoom
        Fits                  = [bool]$picked.Fits
        NeedsContextBump      = [bool]$needsBump
        Candidates            = $rows
    }
}

function Write-AgentContextFitReport {
    param($Fit, [string]$Path)
    $lines = @(
        "AgentContextFit AgentMode=$($Fit.AgentMode) Bare=$($Fit.BareClaude) SlimTools=$($Fit.SlimTools)",
        "Server=$($Fit.ServerContext) Claude=$($Fit.ClaudeContext) Declared=$($Fit.ClaudeDeclaredContext) Compact~$($Fit.CompactAtTokens) Overhead~$($Fit.OverheadTokens) Room~$($Fit.WorkingRoomTokens) Fits=$($Fit.Fits)",
        "Tools=$($Fit.ToolList)"
    )
    foreach ($r in $Fit.Candidates) {
        $lines += ("  candidate {0}: overhead={1} room={2} fits={3}" -f $r.Name, $r.Overhead, $r.WorkingRoom, $r.Fits)
    }
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllLines($Path, $lines, $utf8)
}
