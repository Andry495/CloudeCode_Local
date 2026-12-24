$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$PgBin = Join-Path $Root 'runtime\postgres\bin'
$Data = Join-Path $Root 'runtime\postgres-data'
$Port = 5433
$Log = Join-Path $Data 'postgres.log'

if (-not (Test-Path (Join-Path $PgBin 'pg_ctl.exe'))) {
    & (Join-Path $Root 'Ensure-PortableRuntime.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Ensure-PortableRuntime failed' }
}
if (-not (Test-Path (Join-Path $PgBin 'pg_ctl.exe'))) {
    throw "PostgreSQL не найден в runtime\postgres. Нужны бинарники EDB в этой папке."
}

$env:PATH = $PgBin + ';' + $env:PATH

function Test-PgReady {
    & (Join-Path $PgBin 'pg_isready.exe') -h 127.0.0.1 -p $Port | Out-Null
    return ($LASTEXITCODE -eq 0)
}

if (-not (Test-Path (Join-Path $Data 'PG_VERSION'))) {
    Write-Host "Инициализирую локальную базу PostgreSQL..."
    & (Join-Path $PgBin 'initdb.exe') -D $Data -U postgres -A trust -E UTF8 --locale=C
    if ($LASTEXITCODE -ne 0) { throw "initdb failed: $LASTEXITCODE" }
}

$conf = Join-Path $Data 'postgresql.conf'
$confText = [System.IO.File]::ReadAllText($conf)
if ($confText -notmatch "(?m)^listen_addresses\s*=") {
    Add-Content -Path $conf -Value "`r`nlisten_addresses = '127.0.0.1'`r`n"
}
if ($confText -notmatch "(?m)^port\s*=") {
    Add-Content -Path $conf -Value "port = $Port`r`n"
}

if (-not (Test-PgReady)) {
    Write-Host "Запускаю PostgreSQL на 127.0.0.1:$Port..."
    & (Join-Path $PgBin 'pg_ctl.exe') -D $Data -l $Log start
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline) {
        if (Test-PgReady) { break }
        Start-Sleep -Seconds 1
    }
}

if (-not (Test-PgReady)) {
    throw "PostgreSQL не ответил на 127.0.0.1:$Port. Смотрите $Log"
}

$exists = & (Join-Path $PgBin 'psql.exe') -h 127.0.0.1 -p $Port -U postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='litellm'"
if ("$exists".Trim() -ne '1') {
    & (Join-Path $PgBin 'createdb.exe') -h 127.0.0.1 -p $Port -U postgres litellm
    if ($LASTEXITCODE -ne 0) { throw "createdb litellm failed: $LASTEXITCODE" }
}

Write-Host "PostgreSQL: 127.0.0.1:$Port / litellm"
