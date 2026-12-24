# Poll LiteLLM blocked/primary route and keep agent-declared windows in sync.
param(
    [int]$IntervalSec = 10
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

$lock = Join-Path $Root 'runtime\agent-window-watch.lock'
if (Test-Path $lock) {
    try {
        $old = Get-Content $lock -Raw | ConvertFrom-Json
        $pidOld = [int]$old.pid
        if ($pidOld -gt 0 -and (Get-Process -Id $pidOld -ErrorAction SilentlyContinue)) {
            Write-Host "Watch-AgentWindow already running pid=$pidOld"
            exit 0
        }
    } catch {}
}
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'runtime') | Out-Null
@{ pid = $PID; startedAt = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json | Set-Content $lock -Encoding UTF8

$sync = Join-Path $Root 'workspace\Sync-AgentWindow.ps1'
try {
    while ($true) {
        try {
            & $sync -RecycleIfChanged | Out-Host
        } catch {
            Write-Host "Watch-AgentWindow sync error: $($_.Exception.Message)"
        }
        Start-Sleep -Seconds ([Math]::Max(5, $IntervalSec))
    }
} finally {
    if (Test-Path $lock) {
        try {
            $cur = Get-Content $lock -Raw | ConvertFrom-Json
            if ([int]$cur.pid -eq $PID) { Remove-Item $lock -Force -ErrorAction SilentlyContinue }
        } catch {}
    }
}
