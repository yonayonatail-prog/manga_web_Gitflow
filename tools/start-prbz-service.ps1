param(
    [string]$Config = '.manga/prbz-integration.json',
    [string]$Python = '',
    [switch]$Stop
)
$ErrorActionPreference = 'Stop'
$prbzRepo = Split-Path -Parent $PSScriptRoot
$prbzScript = Join-Path $PSScriptRoot 'prbz_service.py'
$prbzConfig = if ([IO.Path]::IsPathRooted($Config)) { [IO.Path]::GetFullPath($Config) } else { [IO.Path]::GetFullPath((Join-Path $prbzRepo $Config)) }
$prbzStateDir = Join-Path $prbzRepo '.manga'
$prbzRecordPath = Join-Path $prbzStateDir 'prbz-service-process.json'
$prbzExisting = $null
if (Test-Path -LiteralPath $prbzRecordPath) {
    $prbzRecord = Get-Content -LiteralPath $prbzRecordPath -Raw | ConvertFrom-Json
    $prbzCandidate = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + [int]$prbzRecord.pid) -ErrorAction SilentlyContinue
    if ($prbzCandidate -and $prbzCandidate.CommandLine.Contains($prbzScript) -and $prbzCandidate.CommandLine.Contains($prbzConfig)) {
        $prbzExisting = $prbzCandidate
    }
}
if ($Stop) {
    if ($prbzExisting) {
        Stop-Process -Id $prbzExisting.ProcessId
        Write-Output ('Stopped previs service PID ' + $prbzExisting.ProcessId + '; saved jobs are retained.')
    } else {
        Write-Output 'No matching previs service is running. No process was stopped.'
    }
    exit 0
}
if ($prbzExisting) {
    Write-Output ('Previs service already running: PID ' + $prbzExisting.ProcessId)
    exit 0
}
if (-not (Test-Path -LiteralPath $prbzConfig -PathType Leaf)) { throw 'Integration config not found.' }
if (-not $Python) {
    $prbzCandidates = @(
        (Join-Path $prbzRepo '.venv-sam/Scripts/python.exe'),
        (Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe')
    )
    $Python = $prbzCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Specify -Python with a Python interpreter containing Pillow.' }
& $Python -c 'import PIL'
if ($LASTEXITCODE -ne 0) { throw 'Pillow is required.' }
[IO.Directory]::CreateDirectory($prbzStateDir) | Out-Null
$prbzStdout = Join-Path $prbzStateDir 'prbz-service.stdout.log'
$prbzStderr = Join-Path $prbzStateDir 'prbz-service.stderr.log'
$prbzArgs = @('-u', ('"' + $prbzScript + '"'), '--config', ('"' + $prbzConfig + '"'))
$prbzProcess = Start-Process -FilePath $Python -ArgumentList $prbzArgs -WorkingDirectory $prbzRepo -WindowStyle Hidden -PassThru -RedirectStandardOutput $prbzStdout -RedirectStandardError $prbzStderr
$prbzInfo = @{ pid = $prbzProcess.Id; config = $prbzConfig; script = $prbzScript; started_at = [DateTime]::UtcNow.ToString('o'); stdout = $prbzStdout; stderr = $prbzStderr }
[IO.File]::WriteAllText($prbzRecordPath, ($prbzInfo | ConvertTo-Json))
Write-Output ($prbzInfo | ConvertTo-Json)
