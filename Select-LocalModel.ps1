# Выбирает GGUF из models/ под RAM, VRAM и CPU этой машины и пишет model.json.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

. (Join-Path $Root 'workspace\model-profile.ps1')

$CatalogPath = Join-Path $Root 'models.catalog.json'
$ModelJsonPath = Join-Path $Root 'model.json'
$ChoicePath = Join-Path $Root 'runtime\model-choice.json'
$ModelsDir = Join-Path $Root 'models'

if (-not (Test-Path -LiteralPath $CatalogPath)) { throw "Нет $CatalogPath" }
if (-not (Test-Path -LiteralPath $ModelJsonPath)) { throw "Нет $ModelJsonPath" }

$catalog = Get-Content -LiteralPath $CatalogPath -Raw | ConvertFrom-Json
$current = Get-Content -LiteralPath $ModelJsonPath -Raw | ConvertFrom-Json

$ramBytes = [int64](Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
$ramGb = [math]::Round($ramBytes / 1GB, 1)
$logical = Get-LogicalCpuCount
$vramMiB = Get-DetectedVramMiB
$cpuOnly = ($vramMiB -le 0)
$reserve = 10
if ($catalog.reserveRamGb) { $reserve = [double]$catalog.reserveRamGb }
$cpuMaxParams = 7
if ($catalog.cpuOnlyMaxParamsB) { $cpuMaxParams = [int]$catalog.cpuOnlyMaxParamsB }
$cpuMoeMinRam = 48
if ($catalog.cpuOnlyMoeMinRamGb) { $cpuMoeMinRam = [double]$catalog.cpuOnlyMoeMinRamGb }

function Get-QuantRank([string]$Name) {
    if ($Name -match 'Q8') { return 8 }
    if ($Name -match 'Q6') { return 6 }
    if ($Name -match 'Q5') { return 5 }
    if ($Name -match 'Q4|IQ4') { return 4 }
    if ($Name -match 'Q3') { return 3 }
    return 1
}

function Get-ParamsB([string]$Name) {
    $m = [regex]::Match($Name, '(?i)(\d+(?:\.\d+)?)B')
    if ($m.Success) { return [double]$m.Groups[1].Value }
    return 0
}

function Test-CatalogMatch([string]$FileName, [string]$Pattern) {
    return [bool]($FileName -like $Pattern)
}

$files = @()
if (Test-Path -LiteralPath $ModelsDir) {
    $files = @(Get-ChildItem -LiteralPath $ModelsDir -Filter '*.gguf' -File -Recurse -ErrorAction SilentlyContinue)
}
if ($files.Count -eq 0) { throw "В models\ нет файлов GGUF." }

$candidates = @()
foreach ($file in $files) {
    $sizeGb = [math]::Round($file.Length / 1GB, 2)
    $entry = $null
    foreach ($row in @($catalog.models)) {
        if (Test-CatalogMatch $file.Name ([string]$row.match)) { $entry = $row; break }
    }
    $paramsB = if ($entry) { [double]$entry.paramsB } else { Get-ParamsB $file.Name }
    $moe = if ($entry) { [bool]$entry.moe } else { [bool]($file.Name -match 'A3B|MoE') }
    $rank = if ($entry) { [int]$entry.rank } else { [int](10 * $paramsB + (Get-QuantRank $file.Name)) }
    $alias = if ($entry) { [string]$entry.alias } else { ($file.BaseName.ToLowerInvariant() -replace '[^a-z0-9]+', '-').Trim('-') }
    $minRam = if ($entry) { [double]$entry.minRamGb } else { [math]::Max(8, $sizeGb + $reserve) }
    $minVram = if ($entry) { [int]$entry.minVramGb } else { 0 }
    $allowCpu = if ($entry -and ($entry.PSObject.Properties.Name -contains 'allowCpu')) { [bool]$entry.allowCpu } else { $true }
    $cpuMinRam = if ($entry -and ($entry.PSObject.Properties.Name -contains 'cpuMinRamGb')) { [double]$entry.cpuMinRamGb } else { $minRam }
    $cpuMinLogical = if ($entry -and ($entry.PSObject.Properties.Name -contains 'cpuMinLogical')) { [int]$entry.cpuMinLogical } else { 4 }
    $needGb = $sizeGb + 3.0
    $fitsRam = ($needGb -le ($ramGb - $reserve + 3.0)) -and ($ramGb -ge $minRam)
    $fitsGpu = (-not $cpuOnly) -and ($vramMiB -ge $minVram * 1024) -and ($vramMiB -ge 6144 -or $sizeGb -le (($vramMiB / 1024.0) - 1.5))
    $fits = $false
    $why = ''
    if ($moe -and $paramsB -ge 30) {
        if ($vramMiB -ge 20480) { $fits = $true; $why = 'файл помещается на видеокарту' }
        elseif ((-not $cpuOnly) -and $vramMiB -ge 6144 -and $ramGb -ge 15) { $fits = $true; $why = 'есть дискретная карта от 6 ГБ, веса идут через RAM и файл подкачки' }
        elseif ($cpuOnly -and $ramGb -ge $cpuMoeMinRam) { $fits = $true; $why = 'CPU и RAM от 48 ГБ' }
        else { $why = 'для этой MoE нужны дискретная карта и запас RAM' }
    } elseif ($cpuOnly) {
        if (-not $allowCpu) { $why = 'на процессоре эта модель не используется' }
        elseif ($paramsB -gt $cpuMaxParams -and ($ramGb -lt $cpuMinRam -or $logical -lt $cpuMinLogical)) {
            $why = "на CPU этого ПК потолок ${cpuMaxParams}B"
        }
        elseif (-not $fitsRam) { $why = "не хватает RAM: файл $sizeGb ГБ, всего $ramGb ГБ" }
        else { $fits = $true; $why = 'помещается в RAM на процессоре' }
    } else {
        if ($fitsGpu -or $fitsRam) { $fits = $true; $why = 'помещается по VRAM или RAM' }
        else { $why = "не хватает VRAM/RAM для файла $sizeGb ГБ" }
    }
    $candidates += [pscustomobject]@{
        File       = $file
        Name       = $file.Name
        SizeGb     = $sizeGb
        ParamsB    = $paramsB
        Moe        = $moe
        Rank       = $rank
        Alias      = $alias
        Fits       = $fits
        Why        = $why
        Entry      = $entry
        QuantRank  = Get-QuantRank $file.Name
    }
}

$fit = @($candidates | Where-Object { $_.Fits } | Sort-Object Rank, QuantRank, SizeGb -Descending)
if ($fit.Count -eq 0) {
    $fit = @($candidates | Sort-Object SizeGb, ParamsB)
    Write-Host 'Ни одна модель не проходит порог железа. Беру самый маленький файл из models\.'
}
$chosen = $fit[0]
$rel = 'models/' + $chosen.File.FullName.Substring($ModelsDir.Length).TrimStart('\', '/').Replace('\', '/')

$next = [ordered]@{
    alias         = [string]$chosen.Alias
    file          = $rel
    port          = [int]$current.port
    modelPort     = 8081
    context       = 16384
    claudeContext = 16384
    threads       = 4
    temperature   = 0.2
    topP          = 0.9
    topK          = 40
    minFreeRamGb  = 8
    apiKey        = [string]$current.apiKey
    moe           = [bool]$chosen.Moe
    chatTemplate  = ''
}
if ($current.PSObject.Properties.Name -contains 'modelPort') { $next.modelPort = [int]$current.modelPort }
if ($current.PSObject.Properties.Name -contains 'port') { $next.port = [int]$current.port }
if ($current.threads) { $next.threads = [int]$current.threads }
if ($chosen.Entry) {
    $e = $chosen.Entry
    if ($e.context) { $next.context = [int]$e.context }
    if ($e.claudeContext) { $next.claudeContext = [int]$e.claudeContext }
    # Keep a larger window already proven on this machine.
    if ($current.context -and [int]$current.context -gt [int]$next.context) { $next.context = [int]$current.context }
    if ($current.claudeContext -and [int]$current.claudeContext -gt [int]$next.claudeContext) { $next.claudeContext = [int]$current.claudeContext }
    if ($e.minFreeRamGb) { $next.minFreeRamGb = [int]$e.minFreeRamGb }
    if ($e.PSObject.Properties.Name -contains 'temperature') { $next.temperature = [double]$e.temperature }
    if ($e.PSObject.Properties.Name -contains 'topP') { $next.topP = [double]$e.topP }
    if ($e.PSObject.Properties.Name -contains 'topK') { $next.topK = [int]$e.topK }
    if ($e.PSObject.Properties.Name -contains 'chatTemplate') { $next.chatTemplate = [string]$e.chatTemplate }
}

$utf8 = New-Object System.Text.UTF8Encoding $false
$json = ($next | ConvertTo-Json -Depth 4)
[System.IO.File]::WriteAllText($ModelJsonPath, $json + "`n", $utf8)

$skipped = @($candidates | Where-Object { -not $_.Fits } | ForEach-Object {
    [ordered]@{ file = $_.Name; sizeGb = $_.SizeGb; reason = $_.Why }
})
$choice = [ordered]@{
    chosen     = $chosen.Name
    alias      = $next.alias
    file       = $next.file
    sizeGb     = $chosen.SizeGb
    reason     = $chosen.Why
    ramGb      = $ramGb
    vramMiB    = $vramMiB
    cpuOnly    = $cpuOnly
    logicalCpu = $logical
    skipped    = $skipped
}
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'runtime') | Out-Null
[System.IO.File]::WriteAllText($ChoicePath, (($choice | ConvertTo-Json -Depth 5) + "`n"), $utf8)

Write-Host ("Железо: RAM {0} ГБ, VRAM {1} МиБ, CPU потоков {2}, только CPU={3}" -f $ramGb, $vramMiB, $logical, $cpuOnly)
Write-Host ("Выбрана модель: {0} ({1} ГБ) — {2}" -f $chosen.Name, $chosen.SizeGb, $chosen.Why)
foreach ($row in $skipped) {
    Write-Host ("Пропуск: {0} — {1}" -f $row.file, $row.reason)
}
