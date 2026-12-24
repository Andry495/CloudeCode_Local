# Пишет runtime\model-page\host.json и историю графиков до суток.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $Root 'model.json'))) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$PageDir = Join-Path $Root 'runtime\model-page'
$OutFile = Join-Path $PageDir 'host.json'
$HistoryFile = Join-Path $PageDir 'history.jsonl'
$PidFile = Join-Path $Root 'runtime\host-load.pid'
New-Item -ItemType Directory -Force -Path $PageDir | Out-Null
Set-Content -LiteralPath $PidFile -Value $PID -Encoding ASCII

$utf8 = New-Object System.Text.UTF8Encoding $false
$prevProcCpu = $null
$prevStamp = $null
$logical = [Environment]::ProcessorCount
if ($logical -lt 1) { $logical = 1 }
$KeepMs = [int64](24 * 60 * 60 * 1000)
$TrimEvery = 150
$tick = 0

$apiKey = $null
$modelPort = 8081
try {
    $cfg = Get-Content -LiteralPath (Join-Path $Root 'model.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.apiKey) { $apiKey = [string]$cfg.apiKey }
    if ($cfg.modelPort) { $modelPort = [int]$cfg.modelPort }
} catch {}

$prevTask = $null
$prevDecoded = 0
$prevProcessed = 0
$prevSlotStamp = $null

function To-Num($Value) {
    $n = 0.0
    if ([double]::TryParse(([string]$Value).Trim(), [ref]$n)) { return $n }
    return $null
}

function Now-Ms {
    return [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
}

function Read-HistoryLines {
    $kept = New-Object System.Collections.Generic.List[string]
    if (-not (Test-Path -LiteralPath $HistoryFile)) { return $kept }
    $cut = (Now-Ms) - $KeepMs
    foreach ($line in [System.IO.File]::ReadAllLines($HistoryFile)) {
        if (-not $line) { continue }
        try {
            $obj = $line | ConvertFrom-Json
            if ($null -ne $obj.t -and [int64]$obj.t -ge $cut) {
                [void]$kept.Add($line)
            }
        } catch {}
    }
    return $kept
}

function Write-HistoryLines($Lines) {
    $tmp = $HistoryFile + '.tmp'
    if ($Lines.Count -eq 0) {
        [System.IO.File]::WriteAllText($tmp, '', $utf8)
    } else {
        [System.IO.File]::WriteAllLines($tmp, $Lines.ToArray(), $utf8)
    }
    Move-Item -LiteralPath $tmp -Destination $HistoryFile -Force
}

function Get-SlotSpeeds {
    $genSpeed = 0.0
    $promptSpeed = 0.0
    if (-not $apiKey) {
        return @{ gen = $genSpeed; prompt = $promptSpeed }
    }
    try {
        $headers = @{ Authorization = "Bearer $apiKey" }
        $slots = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/slots" -f $modelPort) -Headers $headers -TimeoutSec 2
        $slot = $null
        if ($slots -is [System.Array]) {
            $slot = @($slots | Where-Object { $_.is_processing }) | Select-Object -First 1
            if (-not $slot -and $slots.Count -gt 0) { $slot = $slots[0] }
        } elseif ($slots) {
            $slot = $slots
        }
        $processing = $false
        $task = $null
        $decoded = 0
        $processed = 0
        if ($slot) {
            $processing = [bool]$slot.is_processing
            $task = $slot.id_task
            if ($null -ne $slot.n_prompt_tokens_processed) { $processed = [int]$slot.n_prompt_tokens_processed }
            $next = $slot.next_token
            if ($next -is [System.Array] -and $next.Count -gt 0) { $next = $next[0] }
            if ($next -and $null -ne $next.n_decoded) { $decoded = [int]$next.n_decoded }
        }
        $stamp = Get-Date
        if ($processing -and $null -ne $prevSlotStamp -and $prevTask -eq $task) {
            $dt = ($stamp - $prevSlotStamp).TotalSeconds
            if ($dt -gt 0.2) {
                $genDelta = $decoded - $prevDecoded
                $promptDelta = $processed - $prevProcessed
                if ($genDelta -ge 0) { $genSpeed = [math]::Round($genDelta / $dt, 2) }
                if ($promptDelta -ge 0) { $promptSpeed = [math]::Round($promptDelta / $dt, 2) }
            }
        }
        $script:prevTask = $task
        $script:prevDecoded = $decoded
        $script:prevProcessed = $processed
        $script:prevSlotStamp = $stamp
    } catch {}
    return @{ gen = $genSpeed; prompt = $promptSpeed }
}

$history = Read-HistoryLines
Write-HistoryLines $history

while ($true) {
    $gpuName = $null
    $gpuUtil = $null
    $gpuMemUtil = $null
    $gpuMemUsed = $null
    $gpuMemTotal = $null
    $gpuTemp = $null
    $gpuPower = $null
    try {
        $smi = & nvidia-smi --query-gpu=name,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits 2>$null
        if ($smi) {
            $parts = @(([string]$smi).Split(',') | ForEach-Object { $_.Trim() })
            if ($parts.Count -ge 5) {
                $gpuName = $parts[0]
                $gpuUtil = To-Num $parts[1]
                $gpuMemUtil = To-Num $parts[2]
                $gpuMemUsed = To-Num $parts[3]
                $gpuMemTotal = To-Num $parts[4]
                if ($parts.Count -ge 6) { $gpuTemp = To-Num $parts[5] }
                if ($parts.Count -ge 7) { $gpuPower = To-Num $parts[6] }
            }
        }
    } catch {}

    $os = Get-CimInstance Win32_OperatingSystem
    $ramTotalGb = [math]::Round(([double]$os.TotalVisibleMemorySize) / 1MB, 1)
    $ramFreeGb = [math]::Round(([double]$os.FreePhysicalMemory) / 1MB, 1)
    $ramUsedGb = [math]::Round($ramTotalGb - $ramFreeGb, 1)
    $cpu = $null
    try {
        $cpu = [math]::Round((Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average, 0)
    } catch {}

    $llamaRamGb = $null
    $llamaCpu = $null
    $llamaPid = $null
    $proc = Get-Process -Name 'llama-server' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($proc) {
        $llamaPid = $proc.Id
        $llamaRamGb = [math]::Round($proc.WorkingSet64 / 1GB, 1)
        $now = Get-Date
        $cpuNow = $proc.TotalProcessorTime.TotalMilliseconds
        if ($null -ne $prevProcCpu -and $null -ne $prevStamp) {
            $dt = ($now - $prevStamp).TotalMilliseconds
            if ($dt -gt 200) {
                $llamaCpu = [math]::Round((($cpuNow - $prevProcCpu) / $dt) * 100.0 / $logical, 0)
                if ($llamaCpu -lt 0) { $llamaCpu = 0 }
            }
        }
        $prevProcCpu = $cpuNow
        $prevStamp = $now
    }

    $speeds = Get-SlotSpeeds
    $vramGb = $null
    if ($null -ne $gpuMemUsed) { $vramGb = [math]::Round(([double]$gpuMemUsed) / 1024.0, 2) }

    $payload = [ordered]@{
        updated      = (Get-Date).ToString('s')
        cpuPercent   = $cpu
        ramUsedGb    = $ramUsedGb
        ramTotalGb   = $ramTotalGb
        ramFreeGb    = $ramFreeGb
        gpuName      = $gpuName
        gpuPercent   = $gpuUtil
        gpuMemPercent = $gpuMemUtil
        gpuMemUsedMiB = $gpuMemUsed
        gpuMemTotalMiB = $gpuMemTotal
        gpuTempC     = $gpuTemp
        gpuPowerW    = $gpuPower
        llamaPid     = $llamaPid
        llamaRamGb   = $llamaRamGb
        llamaCpuPercent = $llamaCpu
    }
    $json = ($payload | ConvertTo-Json -Compress)
    $tmp = $OutFile + '.tmp'
    [System.IO.File]::WriteAllText($tmp, $json, $utf8)
    Move-Item -LiteralPath $tmp -Destination $OutFile -Force

    $sample = [ordered]@{
        t        = Now-Ms
        gen      = $speeds.gen
        prompt   = $speeds.prompt
        gpu      = $gpuUtil
        vram     = $vramGb
        cpu      = $cpu
        ram      = $ramUsedGb
        llamaRam = $llamaRamGb
        llamaCpu = $llamaCpu
    }
    $line = ($sample | ConvertTo-Json -Compress)
    [System.IO.File]::AppendAllText($HistoryFile, $line + "`n", $utf8)
    [void]$history.Add($line)

    $tick++
    if ($tick -ge $TrimEvery) {
        $tick = 0
        $history = Read-HistoryLines
        Write-HistoryLines $history
    }

    Start-Sleep -Seconds 2
}
