# Lean Claude home for local hybrid/tight windows: hide ECC skill/command catalogs
# that otherwise blow the system prompt past ~24k before the user speaks.
param(
    [ValidateSet('lean', 'full')]
    [string]$Mode = 'lean'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not (Test-Path (Join-Path $Root 'claude-home'))) {
    $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$HomeDir = Join-Path $Root 'claude-home'
$Skills = Join-Path $HomeDir 'skills'
$SkillsFull = Join-Path $HomeDir 'skills-ecc-full'
$Cmds = Join-Path $HomeDir 'commands'
$CmdsFull = Join-Path $HomeDir 'commands-ecc-full'
$Keep = @('cloudcode-continue', 'cloudcode-survey')

function Ensure-Dir([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
    }
}

if ($Mode -eq 'full') {
    if ((Test-Path $SkillsFull) -and -not (Test-Path $Skills)) {
        Rename-Item -LiteralPath $SkillsFull -NewName 'skills'
    }
    if ((Test-Path $CmdsFull) -and -not (Test-Path $Cmds)) {
        Rename-Item -LiteralPath $CmdsFull -NewName 'commands'
    }
    Write-Host "Claude home: FULL ECC skills/commands"
    return
}

# Archive bulky catalogs once
if ((Test-Path $Skills) -and -not (Test-Path $SkillsFull)) {
    $count = @(Get-ChildItem -LiteralPath $Skills -Directory -ErrorAction SilentlyContinue).Count
    if ($count -gt 20) {
        Rename-Item -LiteralPath $Skills -NewName 'skills-ecc-full'
    }
}
if ((Test-Path $Cmds) -and -not (Test-Path $CmdsFull)) {
    $count = @(Get-ChildItem -LiteralPath $Cmds -ErrorAction SilentlyContinue).Count
    if ($count -gt 10) {
        Rename-Item -LiteralPath $Cmds -NewName 'commands-ecc-full'
    }
}

Ensure-Dir $Skills
Ensure-Dir $Cmds

foreach ($name in $Keep) {
    $src = Join-Path $SkillsFull $name
    $dst = Join-Path $Skills $name
    if ((Test-Path $src) -and -not (Test-Path $dst)) {
        Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
    }
}

# Marker so agents know lean mode is intentional
$marker = Join-Path $HomeDir 'LEAN_MODE.txt'
@(
    'CloudCode LEAN profile for local hybrid GPU.',
    'ECC skills archived in skills-ecc-full/; commands in commands-ecc-full/.',
    'Active skills: cloudcode-continue, cloudcode-survey (+ project .claude/skills).',
    'Restore: powershell -File workspace\Apply-LeanClaudeHome.ps1 -Mode full'
) | Set-Content -Path $marker -Encoding UTF8

Write-Host "Claude home: LEAN (kept $($Keep -join ', '); ECC catalogs archived)"
