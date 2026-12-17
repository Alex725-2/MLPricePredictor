. "$PSScriptRoot\local-common.ps1"
$lock = Enter-LocalLock
$failed = $false
try {
    for ($i=$components.Count-1; $i -ge 0; $i--) {
        $item = $components[$i]
        try {
            $owner = Get-LocalOwner $item
            if ($owner) { Stop-LocalOwner $item $owner }
            elseif (Test-LocalPort $item.Port) { Write-Warning "$($item.Name) · порт $($item.Port) занят без подтверждения владельца. Процесс оставлен без изменений." }
            else { Write-Host "$($item.Name) не запущен или владелец не подтверждён." }
        } catch { $failed = $true; Write-Warning $_ }
    }
} finally { $lock.Dispose() }
if ($failed) { throw 'Не все компоненты удалось проверить или остановить.' }
