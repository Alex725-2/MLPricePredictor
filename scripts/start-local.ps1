param([switch]$NoBrowser, [ValidateRange(1,600)][int]$TimeoutSeconds=120)
. "$PSScriptRoot\local-common.ps1"
$lock = Enter-LocalLock
$started = [Collections.Stack]::new()
$success = $false
try {
    foreach ($path in @('.venv\Scripts\python.exe','frontend\node_modules\.bin\vite.cmd',
        'backend\MLPricePredictor.Api\obj\project.assets.json','models\catboost_metadata.json',
        'models\dummy_regressor.joblib','models\linear_regression.joblib','models\random_forest.joblib','models\car_price_model.cbm')) {
        if (!(Test-Path -LiteralPath (Join-Path $root $path))) { throw "Отсутствует $path. Проверьте подготовку окружения по README." }
    }
    foreach ($tool in 'dotnet.exe','npm.cmd','node.exe') {
        if (!(Get-Command $tool -ErrorAction SilentlyContinue)) { throw "Не найден $tool в PATH." }
    }
    $owners = @{}
    foreach ($item in $components) {
        $owners[$item.Port] = Get-LocalOwner $item
        if (!$owners[$item.Port] -and (Test-LocalPort $item.Port)) {
            throw "Порт $($item.Port) занят посторонним процессом. Освободите порт перед запуском $($item.Name)."
        }
    }
    foreach ($item in $components) {
        $owner = $owners[$item.Port]
        if (!$owner) {
            if (Test-LocalPort $item.Port) { throw "Конфликт порта $($item.Port)." }
            Write-Host "Запуск $($item.Name) на порту $($item.Port)…"
            $jobName = 'Local\MLPricePredictor-' + [guid]::NewGuid().ToString('N')
            $worker = Join-Path $PSScriptRoot 'local-worker.ps1'
            $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Port {1} -JobName {2}' -f $worker,$item.Port,$jobName
            $owner = Start-Process -FilePath "$PSHOME\powershell.exe" -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru
            $started.Push(@{Item=$item; Owner=$owner})
            @{Owner=$owner.Id; Created=[string]$owner.StartTime.ToUniversalTime().Ticks; Root=$root; Port=$item.Port; Job=$jobName} |
                ConvertTo-Json | Set-Content -LiteralPath $item.State -Encoding UTF8
        } else { Write-Host "$($item.Name) уже запущен, проверяю готовность." }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        do {
            if ($owner.HasExited) { throw "$($item.Name) завершился при запуске. Журнал $($item.Log)" }
            if (Test-LocalPort $item.Port) {
                $health = Get-LocalHealth $item
                if ($health.Ready -and !$owner.HasExited) { break }
            }
            if ($clock.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
                throw "$($item.Name) не готов за $TimeoutSeconds с. Журнал $($item.Log)"
            }
            Start-Sleep -Milliseconds 400
        } while ($true)
        Write-Host "$($item.Name) готов · $($health.Http) · PID наблюдателя $($owner.Id)"
    }
    $success = $true
} finally {
    try {
        if (!$success) {
            foreach ($entry in $started) {
                try { Stop-LocalOwner $entry.Item $entry.Owner } catch { Write-Warning $_ }
            }
        }
    } finally { $lock.Dispose() }
}
Write-Host 'Приложение доступно по адресу http://localhost:5173'
if (!$NoBrowser) { Start-Process 'http://localhost:5173' }
