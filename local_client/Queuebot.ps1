$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '_runtime\python.exe'
$script = Join-Path $PSScriptRoot 'app\local_client\console.py'
$config = Join-Path $PSScriptRoot 'aplicativo.json'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'Extraia o ZIP inteiro antes de iniciar o Queuebot.' -ForegroundColor Red
    exit 1
}
& $python -X utf8 -I -u $script --app-config $config
exit $LASTEXITCODE
