$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
# Admin UI is the same LiteLLM process as the agent gateway.
& (Join-Path $Root 'serve-gateway.ps1')
exit $LASTEXITCODE
