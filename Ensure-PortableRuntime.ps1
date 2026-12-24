# Доставляет в папку проекта всё, без чего не стартуют шлюз, админка и агенты.
# Повторный запуск ничего не качает, если файлы уже на месте.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Runtime = Join-Path $Root 'runtime'
$Downloads = Join-Path $Root 'downloads\portable'
$PipCache = Join-Path $Root 'downloads\pip-cache'
$PythonDir = Join-Path $Runtime 'python'
$Python = Join-Path $PythonDir 'python.exe'
$NodeDir = Join-Path $Runtime 'node'
$NodeExe = Join-Path $NodeDir 'node.exe'
$PgCtl = Join-Path $Runtime 'postgres\bin\pg_ctl.exe'
$ClaudeExe = Join-Path $Runtime 'claude\node_modules\@anthropic-ai\claude-code\bin\claude.exe'
$PrismaClient = Join-Path $PythonDir 'Lib\site-packages\prisma\client.py'
$PrismaExe = Join-Path $PythonDir 'Scripts\prisma.exe'
$PrismaSchema = Join-Path $PythonDir 'Lib\site-packages\litellm\proxy\schema.prisma'

$NodeVersion = '22.23.5'
$NodeZipName = "node-v$NodeVersion-win-x64.zip"
$NodeUrl = "https://nodejs.org/dist/v$NodeVersion/$NodeZipName"
$NodeSha256 = '4a191082e9706866830379d577d2cc8a50c776fcd9436a8d061b063ed0d9a0e3'

$PythonVersion = '3.12.10'
$PythonZipName = "python-$PythonVersion-embed-amd64.zip"
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/$PythonZipName"

$PgZipName = 'postgresql-16.16-2-windows-x64-binaries.zip'
$PgUrl = "https://get.enterprisedb.com/postgresql/$PgZipName"
$PgShaUrl = "$PgUrl.sha256"

$GetPipUrl = 'https://bootstrap.pypa.io/get-pip.py'
$LiteLlmPin = 'litellm[proxy]==1.114.2'

New-Item -ItemType Directory -Force -Path $Runtime, $Downloads, $PipCache | Out-Null

$mutex = New-Object System.Threading.Mutex($false, 'Local\CloudCodePortableRuntime')
if (-not $mutex.WaitOne(0)) {
    Write-Host 'Дождитесь окончания доставки portable-компонентов в другом окне...'
    [void]$mutex.WaitOne()
}
try {
    function Get-Sha256([string]$Path) {
        return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    }

    function Save-Url([string]$Url, [string]$Dest) {
        $part = "$Dest.part"
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
        Write-Host "Скачиваю $Url"
        & curl.exe -L --fail --retry 3 --retry-delay 2 --ssl-no-revoke --output $part $Url
        if ($LASTEXITCODE -ne 0) {
            Write-Host 'curl не скачал файл, пробую через PowerShell...'
            try {
                Invoke-WebRequest -Uri $Url -OutFile $part -UseBasicParsing -TimeoutSec 600
            } catch {
                throw "Не удалось скачать $Url"
            }
        }
        if (-not (Test-Path -LiteralPath $part)) { throw "Не удалось скачать $Url" }
        if (Test-Path -LiteralPath $Dest) { Remove-Item -LiteralPath $Dest -Force }
        Move-Item -LiteralPath $part -Destination $Dest
    }

    function Assert-Sha256([string]$Path, [string]$Expected) {
        $actual = Get-Sha256 $Path
        $want = $Expected.Trim().ToLowerInvariant()
        if ($want.Length -ge 64) { $want = $want.Substring(0, 64) }
        if ($actual -ne $want) {
            throw "Контрольная сумма не совпала: $Path"
        }
    }

    function Expand-Zip([string]$Zip, [string]$Dest) {
        if (Test-Path -LiteralPath $Dest) { Remove-Item -LiteralPath $Dest -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $Dest | Out-Null
        & tar.exe -xf $Zip -C $Dest
        if ($LASTEXITCODE -ne 0) {
            Expand-Archive -LiteralPath $Zip -DestinationPath $Dest -Force
        }
    }

    function Move-ExtractedRoot([string]$Extracted, [string]$Target, [string]$Marker) {
        $rootDir = $Extracted
        if (-not (Test-Path -LiteralPath (Join-Path $rootDir $Marker))) {
            $child = Get-ChildItem -LiteralPath $Extracted -Directory | Select-Object -First 1
            if ($child -and (Test-Path -LiteralPath (Join-Path $child.FullName $Marker))) {
                $rootDir = $child.FullName
            }
        }
        if (-not (Test-Path -LiteralPath (Join-Path $rootDir $Marker))) {
            throw "В архиве нет $Marker"
        }
        if (Test-Path -LiteralPath $Target) { Remove-Item -LiteralPath $Target -Recurse -Force }
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
        Move-Item -LiteralPath $rootDir -Destination $Target
    }

    function Test-PyModule([string]$Name) {
        if (-not (Test-Path -LiteralPath $Python)) { return $false }
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $Python -c "import $Name" 1>$null 2>$null
        $code = $LASTEXITCODE
        $ErrorActionPreference = $prev
        return ($code -eq 0)
    }

    function Invoke-Native([scriptblock]$Command) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $Command
        $code = $LASTEXITCODE
        $ErrorActionPreference = $prev
        return $code
    }

    Write-Host 'Проверяю portable-набор в папке проекта...'

    if (-not (Test-Path -LiteralPath $Python)) {
        $zip = Join-Path $Downloads $PythonZipName
        if (-not (Test-Path -LiteralPath $zip)) { Save-Url $PythonUrl $zip }
        $extract = Join-Path $Downloads 'python-extract'
        Expand-Zip $zip $extract
        if (Test-Path -LiteralPath $PythonDir) { Remove-Item -LiteralPath $PythonDir -Recurse -Force }
        Move-Item -LiteralPath $extract -Destination $PythonDir
        $pth = Join-Path $PythonDir 'python312._pth'
        if (Test-Path -LiteralPath $pth) {
            $text = [System.IO.File]::ReadAllText($pth)
            if ($text -notmatch '(?m)^import site\s*$') {
                Add-Content -LiteralPath $pth -Value "`r`nimport site`r`n"
            }
        }
        Write-Host "Python: $PythonDir"
    }

    if (-not (Test-Path -LiteralPath $NodeExe)) {
        $zip = Join-Path $Downloads $NodeZipName
        if (-not (Test-Path -LiteralPath $zip)) { Save-Url $NodeUrl $zip }
        Assert-Sha256 $zip $NodeSha256
        $extract = Join-Path $Downloads 'node-extract'
        Expand-Zip $zip $extract
        Move-ExtractedRoot $extract $NodeDir 'node.exe'
        Remove-Item -LiteralPath $extract -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "Node: $NodeDir"
    }

    if (-not (Test-Path -LiteralPath $PgCtl)) {
        $zip = Join-Path $Downloads $PgZipName
        if (-not (Test-Path -LiteralPath $zip)) { Save-Url $PgUrl $zip }
        $shaFile = Join-Path $Downloads "$PgZipName.sha256"
        if (-not (Test-Path -LiteralPath $shaFile)) { Save-Url $PgShaUrl $shaFile }
        $shaText = [System.IO.File]::ReadAllText($shaFile)
        Assert-Sha256 $zip $shaText
        $extract = Join-Path $Downloads 'postgres-extract'
        Expand-Zip $zip $extract
        Move-ExtractedRoot $extract (Join-Path $Runtime 'postgres') 'bin\pg_ctl.exe'
        Remove-Item -LiteralPath $extract -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "PostgreSQL: runtime\postgres"
    }

    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONUTF8 = '1'
    $env:PIP_CACHE_DIR = $PipCache
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
    $env:PATH = @(
        $NodeDir,
        $PythonDir,
        (Join-Path $PythonDir 'Scripts')
    ) -join ';' + ';' + $env:PATH

    if (-not (Test-PyModule 'pip')) {
        $getPip = Join-Path $Downloads 'get-pip.py'
        if (-not (Test-Path -LiteralPath $getPip)) { Save-Url $GetPipUrl $getPip }
        Write-Host 'Ставлю pip в portable Python...'
        $code = Invoke-Native { & $Python $getPip --no-warn-script-location }
        if ($code -ne 0) { throw 'get-pip failed' }
    }

    if (-not (Test-PyModule 'litellm')) {
        Write-Host "Ставлю $LiteLlmPin в runtime\python..."
        $code = Invoke-Native { & $Python -m pip install --no-warn-script-location $LiteLlmPin }
        if ($code -ne 0) {
            Write-Host 'Пакет 1.114.2 недоступен, ставлю текущий litellm[proxy]...'
            $code = Invoke-Native { & $Python -m pip install --no-warn-script-location 'litellm[proxy]' }
        }
        if ($code -ne 0) { throw 'pip install litellm[proxy] failed' }
    }

    if (-not (Test-PyModule 'graphify')) {
        Write-Host 'Ставлю graphifyy в runtime\python...'
        $code = Invoke-Native { & $Python -m pip install --no-warn-script-location 'graphifyy' }
        if ($code -ne 0) { throw 'pip install graphifyy failed' }
    }

    if (-not (Test-Path -LiteralPath $ClaudeExe)) {
        $claudeRoot = Join-Path $Runtime 'claude'
        New-Item -ItemType Directory -Force -Path $claudeRoot | Out-Null
        $npm = Join-Path $NodeDir 'npm.cmd'
        if (-not (Test-Path -LiteralPath $npm)) { throw "Нет $npm" }
        Write-Host 'Ставлю Claude Code в runtime\claude...'
        $env:npm_config_cache = Join-Path $Root 'downloads\npm-cache'
        Push-Location $claudeRoot
        try {
            if (-not (Test-Path -LiteralPath (Join-Path $claudeRoot 'package.json'))) {
                & $npm init -y | Out-Null
            }
            & $npm install --omit=dev '@anthropic-ai/claude-code'
            if ($LASTEXITCODE -ne 0) { throw 'npm install @anthropic-ai/claude-code failed' }
        } finally {
            Pop-Location
        }
    }

    $env:PRISMA_HOME_DIR = Join-Path $Runtime 'prisma-home'
    $env:PRISMA_BINARY_CACHE_DIR = Join-Path $Runtime 'prisma-cache\binaries'
    $env:PRISMA_NODEENV_CACHE_DIR = Join-Path $Runtime 'prisma-nodeenv'
    $env:PRISMA_USE_GLOBAL_NODE = 'true'
    if ((Test-Path -LiteralPath $PrismaSchema) -and -not (Test-Path -LiteralPath $PrismaExe)) {
        Write-Host 'Ставлю prisma для админки LiteLLM...'
        $code = Invoke-Native { & $Python -m pip install --no-warn-script-location 'prisma>=0.11.0,<1.0' }
        if ($code -ne 0) { throw 'pip install prisma failed' }
    }
    if ((Test-Path -LiteralPath $PrismaSchema) -and (Test-Path -LiteralPath $PrismaExe) -and -not (Test-Path -LiteralPath $PrismaClient)) {
        Write-Host 'Генерирую Prisma client для админки LiteLLM...'
        $env:PATH = (Join-Path $PythonDir 'Scripts') + ';' + $PythonDir + ';' + $NodeDir + ';' + $env:PATH
        $code = Invoke-Native { & $PrismaExe generate --schema $PrismaSchema }
        if ($code -ne 0) { throw "prisma generate failed: $code" }
    }

    $missing = @()
    if (-not (Test-Path -LiteralPath $Python)) { $missing += 'runtime\python\python.exe' }
    if (-not (Test-Path -LiteralPath $NodeExe)) { $missing += 'runtime\node\node.exe' }
    if (-not (Test-Path -LiteralPath $PgCtl)) { $missing += 'runtime\postgres\bin\pg_ctl.exe' }
    if (-not (Test-PyModule 'litellm')) { $missing += 'litellm' }
    if (-not (Test-PyModule 'pip')) { $missing += 'pip' }
    if ($missing.Count -gt 0) {
        throw ("После доставки всё ещё нет: " + ($missing -join ', '))
    }

    Write-Host 'Portable-набор готов: Python, Node, PostgreSQL, LiteLLM.'
} finally {
    $mutex.ReleaseMutex() | Out-Null
    $mutex.Dispose()
}
