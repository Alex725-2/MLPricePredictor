param([int]$Port, [string]$JobName)
. "$PSScriptRoot\local-common.ps1"
$item = $components | Where-Object Port -eq $Port
$env:TEMP = $env:TMP = $tempRoot
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
$env:PIP_CACHE_DIR = Join-Path $tempRoot 'pip-cache'
$env:DOTNET_CLI_HOME = Join-Path $tempRoot 'dotnet'
$env:NUGET_PACKAGES = Join-Path $tempRoot 'packages'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $tempRoot 'http'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_CLI_USE_MSBUILD_SERVER = '0'
$env:ASPNETCORE_ENVIRONMENT = 'Development'
$env:FastApi__BaseUrl = 'http://127.0.0.1:8000/'
$env:BACKEND_URL = 'http://127.0.0.1:5000'
$env:npm_config_cache = Join-Path $tempRoot 'npm-cache'
$env:LOCAL_SERVICE_LOG = $item.Log
try {
    Initialize-LocalJob
    [LocalPredictorJob]::Attach($JobName,[Diagnostics.Process]::GetCurrentProcess().Handle)
    Set-Location -LiteralPath $root
    # Команды постоянны, пути с пробелами передаются через окружение.
    $command = switch ($Port) {
        8000 { '.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir ml-api --host 127.0.0.1 --port 8000' }
        5000 { 'dotnet run --no-launch-profile --no-restore --project backend/MLPricePredictor.Api -p:UseSharedCompilation=false -- --urls http://127.0.0.1:5000' }
        5173 { Set-Location -LiteralPath (Join-Path $root 'frontend'); 'npm.cmd run dev' }
    }
    & $env:ComSpec /d /c ($command + ' > "%LOCAL_SERVICE_LOG%" 2>&1')
    exit $LASTEXITCODE
} catch {
    $_ | Out-File -LiteralPath $item.Log -Encoding utf8
    exit 1
}
