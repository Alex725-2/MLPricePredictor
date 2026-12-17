$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tempRoot = Join-Path $root '.tmp'
$localDir = Join-Path $tempRoot 'local'
[void][IO.Directory]::CreateDirectory($localDir)
$components = @(
    @{ Name='FastAPI'; Port=8000; Url='http://127.0.0.1:8000'; Paths=@('/ready') }
    @{ Name='ASP.NET Core'; Port=5000; Url='http://127.0.0.1:5000'; Paths=@('/health','/ready') }
    @{ Name='React (Vite)'; Port=5173; Url='http://localhost:5173'; Paths=@('/','/ready') }
)
foreach ($item in $components) {
    $item.State = Join-Path $localDir "$($item.Port).json"
    $item.Log = Join-Path $localDir "$($item.Port).log"
}

function Enter-LocalLock {
    try {
        return [IO.File]::Open((Join-Path $localDir 'operation.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch { throw 'Другая операция запуска или остановки уже выполняется либо каталог .tmp недоступен.' }
}

function Test-LocalPort($port) {
    return $port -in [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
}

function Get-LocalHealth($item) {
    $ready = $true
    $codes = foreach ($path in $item.Paths) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri ($item.Url + $path) -TimeoutSec 2 -MaximumRedirection 0
            $valid = switch ($path) {
                '/' { $r.Content -match 'id="root"' }
                '/health' { ($r.Content | ConvertFrom-Json).status -eq 'ok' }
                '/ready' { ($r.Content | ConvertFrom-Json).status -eq 'ready' }
            }
            if ($r.StatusCode -ne 200 -or !$valid) { $ready = $false }
            "$path $($r.StatusCode)"
        } catch {
            $ready = $false
            if ($_.Exception.Response) { "$path $([int]$_.Exception.Response.StatusCode)" }
            else { "$path нет ответа" }
        }
    }
    return @{ Ready=$ready; Http=($codes -join ', ') }
}

# Дескриптор объекта Job остаётся у процесса-наблюдателя. При его закрытии
# Windows завершает только эту группу, в том числе потомков npm и Python.
function Initialize-LocalJob {
    if ('LocalPredictorJob' -as [type]) { return }
    $oldTemp = $env:TEMP
    $oldTmp = $env:TMP
    try {
        $env:TEMP = $env:TMP = $tempRoot
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.ComponentModel;
public static class LocalPredictorJob {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr OpenJobObject(uint access, bool inherit, string name);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool SetInformationJobObject(IntPtr job, int info, IntPtr data, uint length);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool member);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    public static void Attach(string name, IntPtr process) {
        IntPtr job = CreateJobObject(IntPtr.Zero,name);
        if (job == IntPtr.Zero || Marshal.GetLastWin32Error()==183)
            throw new Win32Exception(Marshal.GetLastWin32Error());
        // JOBOBJECT_EXTENDED_LIMIT_INFORMATION, поле BasicLimitInformation.LimitFlags.
        byte[] limits = new byte[IntPtr.Size==8 ? 144 : 112];
        IntPtr data = Marshal.AllocHGlobal(limits.Length);
        try {
            Marshal.Copy(limits,0,data,limits.Length);
            Marshal.WriteInt32(data,16,0x2000); // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(job,9,data,(uint)limits.Length) ||
                !AssignProcessToJobObject(job,process))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        } finally { Marshal.FreeHGlobal(data); }
        // Намеренно оставляем единственный дескриптор открытым до выхода наблюдателя.
    }
    public static bool Contains(string name, IntPtr process) {
        IntPtr job = OpenJobObject(4,false,name);
        if(job==IntPtr.Zero) return false;
        try { bool member; return IsProcessInJob(process,job,out member) && member; }
        finally { CloseHandle(job); }
    }
}
'@
    } finally { $env:TEMP = $oldTemp; $env:TMP = $oldTmp }
}

function Get-LocalOwner($item) {
    if (!(Test-Path -LiteralPath $item.State)) { return }
    $record = Get-Content -LiteralPath $item.State -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($record.Root -ne $root -or $record.Port -ne $item.Port -or $record.Job -notmatch '^Local\\MLPricePredictor-[a-f0-9]{32}$') {
        throw "Некорректная запись $($item.State). Остановка по одному PID запрещена."
    }
    $process = Get-Process -Id $record.Owner -ErrorAction SilentlyContinue
    if (!$process) { return }
    Initialize-LocalJob
    # Закрепляем дескриптор до проверки времени и сохраняем тот же объект для остановки.
    $handle = $process.Handle
    if ($process.ProcessName -eq 'powershell' -and
        [string]$process.StartTime.ToUniversalTime().Ticks -eq $record.Created -and
        [LocalPredictorJob]::Contains($record.Job,$handle)) { return $process }
}

function Stop-LocalOwner($item, $process) {
    if ($process -and !$process.HasExited) {
        $process.Kill()
        if (!$process.WaitForExit(5000)) { throw "Не удалось остановить $($item.Name)." }
        for ($i=0; $i -lt 50 -and (Test-LocalPort $item.Port); $i++) { Start-Sleep -Milliseconds 100 }
        if (Test-LocalPort $item.Port) { Write-Warning "Порт $($item.Port) остался занят. Чужие процессы не трогаем." }
        Write-Host "$($item.Name) остановлен."
    }
    if (Test-Path -LiteralPath $item.State) { Remove-Item -LiteralPath $item.State }
}
