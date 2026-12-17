. "$PSScriptRoot\local-common.ps1"
$rows = foreach ($item in $components) {
    $owner = Get-LocalOwner $item
    $busy = Test-LocalPort $item.Port
    $health = if ($busy) { Get-LocalHealth $item } else { @{Ready=$false;Http='нет соединения'} }
    [pscustomobject]@{
        'Компонент'=$item.Name
        'PID наблюдателя'=if ($owner) { $owner.Id } else { '—' }
        'Порт'=$item.Port
        'Процесс'=if ($owner) { 'Работает' } elseif ($busy) { 'Внешний' } else { 'Не запущен' }
        'HTTP'=$health.Http
        'Готов'=if ($health.Ready) { 'Да' } else { 'Нет' }
        'Журнал'=$item.Log
    }
}
$rows | Format-List
