param(
    [Parameter(Mandatory = $true)]
    [string]$OutFile
)

$ErrorActionPreference = "SilentlyContinue"
$os = Get-CimInstance Win32_OperatingSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$role = "server"
if ($os.ProductType -eq 1) { $role = "workstation" }

$disks = @(
    Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" |
        Where-Object { $_.Size -gt 0 } |
        ForEach-Object {
            [pscustomobject]@{
                mount       = [string]$_.DeviceID
                total_bytes = [int64]$_.Size
                free_bytes  = [int64]$_.FreeSpace
            }
        }
)

$processes = @(
    Get-Process |
        Sort-Object WorkingSet64 -Descending |
        Select-Object -First 12 |
        ForEach-Object {
            [pscustomobject]@{
                name      = [string]$_.ProcessName
                pid       = [int]$_.Id
                rss_bytes = [int64]$_.WorkingSet64
            }
        }
)

$services = @(Get-CimInstance Win32_Service)
$running = @($services | Where-Object { $_.State -eq "Running" }).Count
$stopped = @($services | Where-Object { $_.State -eq "Stopped" }).Count
$failed = @(
    $services |
        Where-Object { $_.StartMode -eq "Auto" -and $_.State -eq "Stopped" -and $_.ExitCode -ne 0 -and $_.ExitCode -ne 1077 } |
        Select-Object -First 15 |
        ForEach-Object {
            [pscustomobject]@{
                name   = [string]$_.Name
                detail = "exit $($_.ExitCode)"
            }
        }
)

$errors = @()
try {
    $errors = @(
        Get-WinEvent -FilterHashtable @{ LogName = "System"; Level = 2; StartTime = (Get-Date).AddHours(-24) } -MaxEvents 20 |
            ForEach-Object {
                $text = (($_.Message -replace "\s+", " ").Trim())
                if ($text.Length -gt 220) { $text = $text.Substring(0, 220) }
                [pscustomobject]@{
                    time    = $_.TimeCreated.ToString("o")
                    source  = [string]$_.ProviderName
                    message = $text
                }
            }
    )
}
catch { }

$network = @(
    Get-CimInstance Win32_NetworkAdapterConfiguration -Filter "IPEnabled=True" |
        ForEach-Object {
            $ips = @($_.IPAddress | Where-Object { $_ -match "^\d{1,3}(\.\d{1,3}){3}$" })
            [pscustomobject]@{
                name      = [string]$_.Description
                state     = "up"
                addresses = $ips
            }
        }
)

$uptime = 0
if ($os.LastBootUpTime) {
    $uptime = [int]((Get-Date) - [datetime]$os.LastBootUpTime).TotalSeconds
}

$payload = [pscustomobject]@{
    schema       = "cloudecode.host.v1"
    os_family    = "windows"
    collected_at = (Get-Date).ToString("o")
    host         = [pscustomobject]@{
        name    = $env:COMPUTERNAME
        os      = [string]$os.Caption
        version = [string]$os.Version
        arch    = $env:PROCESSOR_ARCHITECTURE
        role    = $role
    }
    cpu          = [pscustomobject]@{
        model    = [string]$cpu.Name
        logical  = [int]$cpu.NumberOfLogicalProcessors
        physical = [int]$cpu.NumberOfCores
    }
    memory       = [pscustomobject]@{
        total_bytes     = [int64]$os.TotalVisibleMemorySize * 1024
        available_bytes = [int64]$os.FreePhysicalMemory * 1024
    }
    uptime_sec   = $uptime
    load         = @()
    disks        = $disks
    processes    = $processes
    services     = [pscustomobject]@{
        running = $running
        stopped = $stopped
        failed  = $failed
    }
    errors       = $errors
    network      = $network
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutFile) | Out-Null
$payload | ConvertTo-Json -Depth 6 | Set-Content -Path $OutFile -Encoding utf8
