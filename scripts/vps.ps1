[CmdletBinding()]
param(
    [ValidateSet('Check','Diagnose','Deploy','Rollback','Logs','Stop','Status')]
    [string]$Action = 'Check',
    [string]$Target = '',
    [ValidateRange(1,65535)][int]$Port = 22,
    [string]$IdentityFile,
    [ValidateRange(1024,65535)][int]$FrontendPort = 18081,
    [ValidateSet('fornex','fornex-compact')][string]$Profile = 'fornex',
    [string]$Revision = '586081f0ffb5029b46c281b90fb9bd4c61a97093',
    [string]$Digests = 'deploy/586081f.digests.txt'
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot)
try {
    $options = @($Action.ToLowerInvariant(), '--port', $Port, '--frontend', $FrontendPort,
        '--profile', $Profile.ToLowerInvariant(), '--revision', $Revision, '--digests', $Digests)
    if ($Target) { $options += @('--target', $Target) }
    if ($IdentityFile) { $options += @('--identity', (Resolve-Path -LiteralPath $IdentityFile).Path) }
    & .\.venv\Scripts\python.exe -X utf8 scripts/vps.py @options
    if ($LASTEXITCODE -ne 0) { throw "Ошибка VPS ($LASTEXITCODE). См. журнал .tmp/vps." }
} finally {
    Pop-Location
}
