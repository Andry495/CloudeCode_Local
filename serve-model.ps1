param(
    [ValidateSet('auto', 'cuda', 'vulkan')]
    [string]$Backend = 'auto'
)

$ErrorActionPreference = 'Stop'
try { $Host.UI.RawUI.WindowTitle = 'CloudCode model :8081' } catch {}
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

& (Join-Path $Root 'Select-LocalModel.ps1')
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Не удалось выбрать локальную модель под это железо.'
    exit 1
}

$Config = Get-Content (Join-Path $Root 'model.json') -Raw | ConvertFrom-Json
$ModelPath = Join-Path $Root ($Config.file -replace '/', '\')
if (-not (Test-Path -LiteralPath $ModelPath)) {
    Write-Host "Файл модели ещё не на месте: $($Config.file)"
    Write-Host "Дождитесь окончания загрузки и запустите Start-CloudCode.bat снова."
    exit 1
}

function Find-Server([string]$FolderName) {
    $dir = Join-Path $Root "runtime\$FolderName"
    if (-not (Test-Path $dir)) { return $null }
    return Get-ChildItem -Path $dir -Filter 'llama-server.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
}

$CudaServer = Find-Server 'llama-cuda'
$VulkanServer = Find-Server 'llama-vulkan'

function Get-OffloadDevices([string]$ServerExe) {
    if (-not $ServerExe) { return @() }
    $text = & $ServerExe --list-devices 2>&1 | Out-String
    $found = @()
    foreach ($match in [regex]::Matches($text, '(?m)^\s*((?:CUDA|Vulkan|ROCm|HIP)\d+):\s*(.+)$')) {
        $raw = $match.Groups[2].Value.Trim()
        $total = 0
        $mem = [regex]::Match($raw, '\((\d+)\s*MiB')
        if ($mem.Success) { $total = [int]$mem.Groups[1].Value }
        $name = ($raw -replace '\s*\(.*$', '').Trim()
        $found += [pscustomobject]@{
            Id = $match.Groups[1].Value
            Name = $name
            TotalMiB = $total
            Server = $ServerExe
        }
    }
    return $found
}

$TryCuda = ($Backend -eq 'cuda') -or ($Backend -eq 'auto')
$TryVulkan = ($Backend -eq 'vulkan') -or ($Backend -eq 'auto')
$Candidates = @()
if ($TryCuda -and $CudaServer) { $Candidates += @(Get-OffloadDevices $CudaServer) }
if ($TryVulkan -and $VulkanServer) { $Candidates += @(Get-OffloadDevices $VulkanServer) }
$Candidates = @($Candidates | Where-Object { $_.Name -notmatch 'Intel|UHD' })
$CpuOnly = $false
if ($Candidates.Count -eq 0) {
    $CpuServer = Find-Server 'llama'
    if (-not $CpuServer) {
        Write-Host "Не найден llama-server: нет видеокарты и нет runtime\llama."
        exit 1
    }
    Write-Host "Видеокарты нет, запускаю модель на процессоре: $CpuServer"
    $CpuOnly = $true
    $Preferred = [pscustomobject]@{ Id = ''; Name = 'CPU'; TotalMiB = 0; Server = $CpuServer }
    $FullGpu = $false
    $Chosen = $CpuServer
}

# 20 ГБ хватает на файл 17,4 ГБ и окно 64 тысячи. MI50 32 ГБ и V100 32 ГБ сюда попадают, 1060 нет.
if (-not $CpuOnly) {
    $Full = @($Candidates | Where-Object { $_.TotalMiB -ge 20480 -or ($_.TotalMiB -eq 0 -and $_.Name -match 'MI50|MI60|Instinct|V100') })
    if ($Full.Count -gt 0) {
        $Preferred = $Full | Sort-Object TotalMiB -Descending | Select-Object -First 1
        $FullGpu = $true
    } else {
        $Preferred = $Candidates | Where-Object { $_.Name -match 'NVIDIA|GeForce|Radeon|AMD' } | Select-Object -First 1
        if (-not $Preferred) { $Preferred = $Candidates | Select-Object -First 1 }
        $FullGpu = $false
    }
    $Chosen = $Preferred.Server
}

. (Join-Path $Root 'workspace\model-profile.ps1')
$Plan = Get-ModelLaunchPlan -Config $Config -VramMiB $Preferred.TotalMiB -FullGpu $FullGpu
if ($Config.context -and [int]$Config.context -gt 0 -and [int]$Config.context -lt [int]$Plan.Context) {
    $Plan.Context = [int]$Config.context
}
if ($Config.claudeContext -and [int]$Config.claudeContext -gt 0 -and [int]$Config.claudeContext -lt [int]$Plan.ClaudeContext) {
    $Plan.ClaudeContext = [int]$Config.claudeContext
}
if (-not $Plan.ClaudeDeclaredContext -or [int]$Plan.ClaudeDeclaredContext -le [int]$Plan.Context) {
    $Plan | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue ([int]$Plan.Context + 13000 - 2048) -Force
    $Plan | Add-Member -NotePropertyName CompactAtTokens -NotePropertyValue ([int]$Plan.ClaudeDeclaredContext - 4096 - 13000) -Force
}

$Template = ''
if ($Config.PSObject.Properties.Name -contains 'chatTemplate' -and [string]$Config.chatTemplate) {
    $Template = Join-Path $Root (([string]$Config.chatTemplate) -replace '/', '\')
} elseif (-not ($Config.PSObject.Properties.Name -contains 'chatTemplate')) {
    $Template = Join-Path $Root 'templates\qwen3.6-35b-a3b-claude-compatible.jinja'
}
$LogDir = Join-Path $Root 'runtime'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
Save-ModelLaunchPlan -Plan $Plan -Path (Join-Path $LogDir 'model-profile.json')
Set-Content -Path (Join-Path $LogDir 'model.pid') -Value $PID -Encoding ASCII

$PageDir = Join-Path $LogDir 'model-page'
New-Item -ItemType Directory -Force -Path $PageDir | Out-Null
$KeyJson = $Config.apiKey | ConvertTo-Json -Compress
$PageHtml = [System.IO.File]::ReadAllText((Join-Path $Root 'workspace\model-status\index.html'))
if ($PageHtml -notlike '*__API_KEY_JSON__*') {
    Write-Host "В странице метрик нет места для ключа."
    exit 1
}
$ModelPort = 8081
if ($Config.PSObject.Properties.Name -contains 'modelPort') { $ModelPort = [int]$Config.modelPort }
$ListenLan = Test-Path (Join-Path $Root 'runtime\listen-lan')
$ModelHost = '127.0.0.1'
if ($ListenLan) { $ModelHost = '0.0.0.0' }
$PageHost = '127.0.0.1'
if ($ListenLan) { $PageHost = $env:COMPUTERNAME }
$GatewayUrl = "http://${PageHost}:$($Config.port)/ui/"
$PageHtml = $PageHtml.Replace('__API_KEY_JSON__', $KeyJson)
$PageHtml = $PageHtml.Replace('__GATEWAY_URL__', $GatewayUrl)
$Utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText((Join-Path $PageDir 'index.html'), $PageHtml, $Utf8)
Remove-Item -LiteralPath (Join-Path $PageDir 'config.js') -ErrorAction SilentlyContinue
$LogFile = Join-Path $PageDir 'server.log'
if (-not (Test-Path -LiteralPath $LogFile)) {
    [System.IO.File]::WriteAllText($LogFile, '', $Utf8)
}
$HistoryFile = Join-Path $PageDir 'history.jsonl'
if (-not (Test-Path -LiteralPath $HistoryFile)) {
    [System.IO.File]::WriteAllText($HistoryFile, '', $Utf8)
}
$LoadScript = Join-Path $Root 'workspace\model-status\Write-HostLoad.ps1'
$LoadPidFile = Join-Path $LogDir 'host-load.pid'
$LoadProc = $null
if (Test-Path -LiteralPath $LoadPidFile) {
    $oldLoadPid = 0
    [void][int]::TryParse(((Get-Content -LiteralPath $LoadPidFile -Raw).Trim()), [ref]$oldLoadPid)
    if ($oldLoadPid -gt 0) {
        Stop-Process -Id $oldLoadPid -Force -ErrorAction SilentlyContinue
    }
}
if (Test-Path -LiteralPath $LoadScript) {
    $LoadProc = Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $LoadScript
    )
}

$Threads = 4
if ($Plan.PSObject.Properties.Name -contains 'Threads' -and [int]$Plan.Threads -gt 0) {
    $Threads = [int]$Plan.Threads
} elseif ($Config.threads) {
    $Threads = [int]$Config.threads
}
$Batch = 2048
$Ubatch = 512
$FitTarget = 1024
if ($Plan.PSObject.Properties.Name -contains 'BatchSize') { $Batch = [int]$Plan.BatchSize }
if ($Plan.PSObject.Properties.Name -contains 'UbatchSize') { $Ubatch = [int]$Plan.UbatchSize }
if ($Plan.PSObject.Properties.Name -contains 'FitTargetMiB') { $FitTarget = [int]$Plan.FitTargetMiB }

Write-Host "Backend: $Chosen"
Write-Host "Device:  $($Preferred.Id) $($Preferred.Name)"
Write-Host "Model:   $ModelPath"
Write-Host "Context: $($Plan.Context)   порт модели $ModelPort"
Write-Host "Threads: $Threads   batch $Batch / ubatch $Ubatch"
Write-Host "Страница модели: http://127.0.0.1:$ModelPort/"
if ($ListenLan) {
    Write-Host "Сеть: страница модели http://${PageHost}:$ModelPort/"
}
Write-Host "Шлюз LiteLLM:    http://127.0.0.1:$($Config.port)/  (отдельное окно)"
if ($FullGpu) {
    Write-Host "Модель целиком на $($Preferred.Name). Эксперты считаются этой картой."
} elseif ($Plan.Hybrid) {
    Write-Host "Hybrid-профиль: $($Preferred.Name) $($Preferred.TotalMiB) МиБ, кэш экспертов $($Plan.MoeCacheMiB) МиБ, CpuShare $($Plan.CpuShare)."
    Write-Host "Окно Claude $($Plan.ClaudeContext), контекст сервера $($Plan.Context) — меньше thrashing, больше GPU."
} elseif ($Plan.Tight) {
    Write-Host "Памяти $($Plan.RamGiB) ГБ, на карте $($Preferred.TotalMiB) МиБ. Файл модели тот же."
    Write-Host "Окно Claude $($Plan.ClaudeContext), контекст сервера $($Plan.Context). Кэш экспертов на карте $($Plan.MoeCacheMiB) МиБ."
    Write-Host "Файл больше оперативной памяти: холодные эксперты читаются с диска. Файл подкачки Windows не отключайте."
} else {
    Write-Host "На $($Preferred.Name) кэш экспертов $($Plan.MoeCacheMiB) МиБ; часть misses на CPU (CpuShare $($Plan.CpuShare))."
}

$ServerArgs = @(
    '-m', $ModelPath,
    '--alias', $Config.alias,
    '--host', $ModelHost,
    '--port', "$ModelPort",
    '--path', $PageDir,
    '--log-file', $LogFile,
    '--jinja',
    '--reasoning', 'off'
)
if ($Template -and (Test-Path -LiteralPath $Template)) {
    $ServerArgs += @('--chat-template-file', $Template)
}
if ($Preferred.Id) {
    $ServerArgs += @('--device', $Preferred.Id)
}
$UseMoe = $false
if ($Config.PSObject.Properties.Name -contains 'moe') { $UseMoe = [bool]$Config.moe }
if (-not $FullGpu -and $UseMoe) {
    $ServerArgs += @('--cpu-moe', '--moe-cache-mib', "$($Plan.MoeCacheMiB)", '--moe-cache-cpu-share', $Plan.CpuShare)
}
$ServerArgs += @(
    '--fit', 'on',
    '--fit-target', "$FitTarget"
)
if ($Plan.Tight -or $Plan.Hybrid -or (-not $FullGpu -and $Plan.MoeCacheMiB -ne 1536)) {
    $ServerArgs += @('--fit-ctx', "$($Plan.Context)")
}
$ServerArgs += @(
    '-c', "$($Plan.Context)",
    '-t', "$Threads",
    '-tb', "$Threads",
    '-b', "$Batch",
    '-ub', "$Ubatch",
    '-fa', 'on',
    '-ctk', 'q4_0',
    '-ctv', 'q4_0',
    '--parallel', '1',
    '--cache-ram', "$($Plan.CacheRamMiB)",
    '--temp', "$($Config.temperature)",
    '--top-p', "$($Config.topP)",
    '--top-k', "$($Config.topK)",
    '--api-key', $Config.apiKey,
    '--metrics',
    '--sse-ping-interval', '5'
)

Write-Host "Окно модели. Шлюз запускается отдельно и слушает порт $($Config.port)."
try {
    & $Chosen @ServerArgs
    $serverCode = $LASTEXITCODE
} finally {
    if ($LoadProc -and -not $LoadProc.HasExited) {
        Stop-Process -Id $LoadProc.Id -Force -ErrorAction SilentlyContinue
    }
}
exit $serverCode
