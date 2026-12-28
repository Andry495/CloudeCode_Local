# План запуска одного и того же файла модели.
# FullGpu (≥20 ГБ): модель целиком на карте.
# Hybrid (6–16 ГБ, напр. 3060 Ti 8 ГБ): большой кэш экспертов на GPU, урезанный контекст.
# Tight (RAM < 24 ГБ и не FullGpu): ещё короче окно, меньше cache-ram.

function Get-DetectedVramMiB {
    try {
        $smi = & nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>$null
        if ($smi) {
            $vals = @($smi | ForEach-Object { [int]("$_".Trim()) } | Where-Object { $_ -gt 0 })
            if ($vals.Count -gt 0) { return ($vals | Measure-Object -Maximum).Maximum }
        }
    } catch {}
    try {
        $adapters = @(Get-CimInstance Win32_VideoController | Where-Object { $_.AdapterRAM -and $_.Name -notmatch 'Intel|UHD|Basic' })
        $best = 0
        foreach ($a in $adapters) {
            $mib = [int]([math]::Round([double]$a.AdapterRAM / 1MB))
            if ($mib -gt $best) { $best = $mib }
        }
        if ($best -gt 0) { return $best }
    } catch {}
    return 0
}

function Get-LiveLlamaContext {
    param(
        [int]$Port = 8081,
        [string]$LlamaHost = '127.0.0.1',
        [string]$ApiKey = ''
    )
    if (-not $LlamaHost) { $LlamaHost = '127.0.0.1' }
    $headers = @{}
    if ($ApiKey) { $headers['Authorization'] = "Bearer $ApiKey" }
    foreach ($path in @('/props', '/v1/props')) {
        try {
            $req = @{
                Uri = "http://${LlamaHost}:$Port$path"
                TimeoutSec = 3
            }
            if ($headers.Count -gt 0) { $req['Headers'] = $headers }
            $r = Invoke-RestMethod @req
            foreach ($cand in @(
                $r.default_generation_settings.n_ctx,
                $r.n_ctx,
                $r.default_generation_settings.params.n_ctx
            )) {
                if ($cand -and [int]$cand -gt 0) { return [int]$cand }
            }
        } catch {}
    }
    return 0
}

function Get-LogicalCpuCount {
    try {
        $n = [int](Get-CimInstance Win32_Processor | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
        if ($n -gt 0) { return $n }
    } catch {}
    return [Math]::Max(4, [Environment]::ProcessorCount)
}

function Get-MoeCacheMiB([int]$VramMiB, [bool]$Hybrid = $false) {
    if ($VramMiB -le 0) { return 1536 }
    if ($VramMiB -lt 5120) { return 1024 }
    # База: 1536 + половина VRAM сверх 6 ГБ, потолок VRAM−4.5 ГБ (слои + KV + compute + Vulkan).
    $cache = 1536
    if ($VramMiB -gt 6144) {
        $cache = 1536 + [int](($VramMiB - 6144) / 2)
    }
    # Hybrid: +25% к базе, но не меньше ~4.8 ГБ резерва — иначе fit/Vulkan OOM (6190 на 8 ГБ падал).
    if ($Hybrid -and $VramMiB -lt 20480) {
        $cache = [int]($cache * 1.25)
        $reserve = 4800
        if ($VramMiB -ge 12288) { $reserve = 4096 }
        $capHybrid = $VramMiB - $reserve
        if ($capHybrid -lt 2048) { $capHybrid = 2048 }
        if ($cache -gt $capHybrid) { $cache = $capHybrid }
        return $cache
    }
    $cap = $VramMiB - 4608
    if ($cap -lt 1024) { $cap = 1024 }
    if ($cache -gt $cap) { $cache = $cap }
    return $cache
}

function Get-ModelLaunchPlan {
    param(
        $Config,
        [int]$VramMiB = 0,
        [bool]$FullGpu = $false,
        [long]$TotalRamBytes = 0,
        [string]$Root = ''
    )

    if ($TotalRamBytes -le 0) {
        $TotalRamBytes = [int64](Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
    }
    if (-not $Root) {
        $Root = Split-Path -Parent $PSScriptRoot
        if (-not (Test-Path (Join-Path $Root 'model.json'))) { $Root = $PSScriptRoot }
    }

    $fitScript = Join-Path $Root 'workspace\Fit-AgentContext.ps1'
    if (Test-Path $fitScript) { . $fitScript }

    $ramGiB = [math]::Round($TotalRamBytes / 1GB, 1)
    $cpus = Get-LogicalCpuCount
    # Оставляем 1–2 логических ядра системе/шлюзу.
    $threads = [Math]::Max(4, [Math]::Min([int]$Config.threads, $cpus))
    if ($Config.threads -le 4 -and $cpus -gt 4) {
        $threads = [Math]::Max(4, $cpus - 1)
    }

    # Hybrid: карта не тянет весь GGUF, но VRAM ≥6 ГБ — не «full», не «только 1060-минимум».
    $hybrid = (-not $FullGpu) -and ($VramMiB -ge 6144) -and ($VramMiB -lt 20480)
    $tight = (-not $FullGpu) -and ($TotalRamBytes -lt 24GB)

    function Complete-PlanWithAgentFit {
        param($PlanBase)
        $serverCtx = [int]$PlanBase.Context
        $lean = [bool]$PlanBase.LeanHome
        $fit = $null
        if (Get-Command Get-AgentContextFit -ErrorAction SilentlyContinue) {
            $fit = Get-AgentContextFit -Root $Root -ServerContext $serverCtx -LeanHome $lean
            if ($fit.NeedsContextBump -and $PlanBase.FullGpu -and $serverCtx -lt 65536) {
                # Full GPU can afford a larger KV; bump server+claude together.
                $serverCtx = [Math]::Min(65536, [Math]::Max($serverCtx, $fit.OverheadTokens + $fit.MinWorkingRoom + 2048))
                $PlanBase.Context = $serverCtx
                $fit = Get-AgentContextFit -Root $Root -ServerContext $serverCtx -LeanHome $lean
            }
            $PlanBase.ClaudeContext = [int]$fit.ClaudeContext
            $declared = 0
            $compactAt = 0
            if ($fit.PSObject.Properties.Name -contains 'ClaudeDeclaredContext') { $declared = [int]$fit.ClaudeDeclaredContext }
            if ($fit.PSObject.Properties.Name -contains 'CompactAtTokens') { $compactAt = [int]$fit.CompactAtTokens }
            if ($declared -le [int]$PlanBase.Context) {
                $declared = [int]$PlanBase.Context + 13000 - 2048
            }
            if ($compactAt -le 0) { $compactAt = $declared - 4096 - 13000 }
            $PlanBase | Add-Member -NotePropertyName ClaudeDeclaredContext -NotePropertyValue $declared -Force
            $PlanBase | Add-Member -NotePropertyName CompactAtTokens -NotePropertyValue $compactAt -Force
            $PlanBase.BareClaude = [bool]$fit.BareClaude
            $PlanBase.SlimTools = [bool]$fit.SlimTools
            $PlanBase.ToolList = [string]$fit.ToolList
            $PlanBase.DisableSlash = [bool]$fit.DisableSlash
            $PlanBase.AgentMode = [string]$fit.AgentMode
            $PlanBase.OverheadTokens = [int]$fit.OverheadTokens
            $PlanBase.WorkingRoomTokens = [int]$fit.WorkingRoomTokens
            $report = Join-Path $Root 'runtime\agent-context-fit.txt'
            Write-AgentContextFitReport -Fit $fit -Path $report
        } else {
            $PlanBase.SlimTools = $false
            $PlanBase.ToolList = ''
            $PlanBase.DisableSlash = $false
            $PlanBase.AgentMode = 'legacy'
            $PlanBase.OverheadTokens = 0
            $PlanBase.WorkingRoomTokens = 0
        }
        return $PlanBase
    }

    if ($FullGpu) {
        $plan = [pscustomobject]@{
            Tight          = $false
            Hybrid         = $false
            FullGpu        = $true
            RamGiB         = $ramGiB
            VramMiB        = $VramMiB
            Context        = [int]$Config.context
            ClaudeContext  = [int]$Config.claudeContext
            MoeCacheMiB    = 0
            CpuShare       = '0'
            CacheRamMiB    = 2048
            Threads        = $threads
            BatchSize      = 2048
            UbatchSize     = 512
            FitTargetMiB   = 1024
            SlimEccStart   = $false
            LeanHome       = $false
            BareClaude     = $false
            SlimTools      = $false
            ToolList       = ''
            DisableSlash   = $false
            AgentMode      = ''
            OverheadTokens = 0
            WorkingRoomTokens = 0
        }
        return (Complete-PlanWithAgentFit $plan)
    }

    if ($tight) {
        $moe = Get-MoeCacheMiB $VramMiB $hybrid
        $plan = [pscustomobject]@{
            Tight          = $true
            Hybrid         = $hybrid
            FullGpu        = $false
            RamGiB         = $ramGiB
            VramMiB        = $VramMiB
            Context        = 32768
            ClaudeContext  = 32768
            MoeCacheMiB    = $moe
            CpuShare       = '0'
            CacheRamMiB    = 512
            Threads        = $threads
            BatchSize      = 1024
            UbatchSize     = 256
            FitTargetMiB   = 1024
            SlimEccStart   = $true
            LeanHome       = $true
            BareClaude     = $false
            SlimTools      = $false
            ToolList       = ''
            DisableSlash   = $false
            AgentMode      = ''
            OverheadTokens = 0
            WorkingRoomTokens = 0
        }
        return (Complete-PlanWithAgentFit $plan)
    }

    if ($hybrid) {
        # 3060 Ti: server 32k; agent mode auto-fitted (bare/slim/full) to leave working room.
        $moe = Get-MoeCacheMiB $VramMiB $true
        $plan = [pscustomobject]@{
            Tight          = $false
            Hybrid         = $true
            FullGpu        = $false
            RamGiB         = $ramGiB
            VramMiB        = $VramMiB
            Context        = 32768
            ClaudeContext  = 32768
            MoeCacheMiB    = $moe
            CpuShare       = '0.25'
            CacheRamMiB    = 1024
            Threads        = $threads
            BatchSize      = 1024
            UbatchSize     = 256
            FitTargetMiB   = 1536
            SlimEccStart   = $true
            LeanHome       = $true
            BareClaude     = $false
            SlimTools      = $false
            ToolList       = ''
            DisableSlash   = $false
            AgentMode      = ''
            OverheadTokens = 0
            WorkingRoomTokens = 0
        }
        return (Complete-PlanWithAgentFit $plan)
    }

    # Большая RAM, слабая/малая карта (&lt;6 ГБ): старое поведение с умеренным кэшем.
    $moe = Get-MoeCacheMiB $VramMiB $false
    $plan = [pscustomobject]@{
        Tight          = $false
        Hybrid         = $false
        FullGpu        = $false
        RamGiB         = $ramGiB
        VramMiB        = $VramMiB
        Context        = [int]$Config.context
        ClaudeContext  = [int]$Config.claudeContext
        MoeCacheMiB    = $moe
        CpuShare       = '0.5'
        CacheRamMiB    = 1024
        Threads        = $threads
        BatchSize      = 2048
        UbatchSize     = 512
        FitTargetMiB   = 1024
        SlimEccStart   = $false
        LeanHome       = $false
        BareClaude     = $false
        SlimTools      = $false
        ToolList       = ''
        DisableSlash   = $false
        AgentMode      = ''
        OverheadTokens = 0
        WorkingRoomTokens = 0
    }
    return (Complete-PlanWithAgentFit $plan)
}

function Save-ModelLaunchPlan {
    param($Plan, [string]$Path)
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($Path, ($Plan | ConvertTo-Json -Compress), $utf8)
}

function Read-ModelLaunchPlan {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $obj = [System.IO.File]::ReadAllText($Path) | ConvertFrom-Json
    return [pscustomobject]@{
        Tight         = [bool]$obj.Tight
        Hybrid        = [bool]($(if ($obj.PSObject.Properties.Name -contains 'Hybrid') { $obj.Hybrid } else { $false }))
        FullGpu       = [bool]$obj.FullGpu
        RamGiB        = $obj.RamGiB
        VramMiB       = [int]$obj.VramMiB
        Context       = [int]$obj.Context
        ClaudeContext = [int]$obj.ClaudeContext
        ClaudeDeclaredContext = [int]($(if ($obj.PSObject.Properties.Name -contains 'ClaudeDeclaredContext') { $obj.ClaudeDeclaredContext } else { 0 }))
        CompactAtTokens = [int]($(if ($obj.PSObject.Properties.Name -contains 'CompactAtTokens') { $obj.CompactAtTokens } else { 0 }))
        MoeCacheMiB   = [int]$obj.MoeCacheMiB
        CpuShare      = [string]$obj.CpuShare
        CacheRamMiB   = [int]$obj.CacheRamMiB
        Threads       = [int]($(if ($obj.PSObject.Properties.Name -contains 'Threads') { $obj.Threads } else { 4 }))
        BatchSize     = [int]($(if ($obj.PSObject.Properties.Name -contains 'BatchSize') { $obj.BatchSize } else { 2048 }))
        UbatchSize    = [int]($(if ($obj.PSObject.Properties.Name -contains 'UbatchSize') { $obj.UbatchSize } else { 512 }))
        FitTargetMiB  = [int]($(if ($obj.PSObject.Properties.Name -contains 'FitTargetMiB') { $obj.FitTargetMiB } else { 1024 }))
        SlimEccStart  = [bool]($(if ($obj.PSObject.Properties.Name -contains 'SlimEccStart') { $obj.SlimEccStart } else { $false }))
        LeanHome      = [bool]($(if ($obj.PSObject.Properties.Name -contains 'LeanHome') { $obj.LeanHome } else { $false }))
        BareClaude    = [bool]($(if ($obj.PSObject.Properties.Name -contains 'BareClaude') { $obj.BareClaude } else { $false }))
        SlimTools     = [bool]($(if ($obj.PSObject.Properties.Name -contains 'SlimTools') { $obj.SlimTools } else { $false }))
        ToolList      = [string]($(if ($obj.PSObject.Properties.Name -contains 'ToolList') { $obj.ToolList } else { '' }))
        DisableSlash  = [bool]($(if ($obj.PSObject.Properties.Name -contains 'DisableSlash') { $obj.DisableSlash } else { $false }))
        AgentMode     = [string]($(if ($obj.PSObject.Properties.Name -contains 'AgentMode') { $obj.AgentMode } else { '' }))
        OverheadTokens = [int]($(if ($obj.PSObject.Properties.Name -contains 'OverheadTokens') { $obj.OverheadTokens } else { 0 }))
        WorkingRoomTokens = [int]($(if ($obj.PSObject.Properties.Name -contains 'WorkingRoomTokens') { $obj.WorkingRoomTokens } else { 0 }))
    }
}
