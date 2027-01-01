param($Root, $Action, $Activations, [switch]$Quiet)
function global:Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle, [switch]$PassThru)
    if ($FilePath -like 'http://127.0.0.1:*') {
        [IO.File]::AppendAllLines($Activations, [string[]]@($FilePath))
        return
    }
    $global:fixtureChild = Microsoft.PowerShell.Management\Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $WorkingDirectory -WindowStyle $WindowStyle -PassThru:$PassThru
    $global:fixtureChild
}
$interactive = $Action -eq 'start' -and -not $Quiet
$controller = Join-Path $Root 'windows\server_ctl.ps1'
try {
    if ($interactive) {
        & $controller $Action -Interactive
    } else {
        & $controller $Action
    }
    $controllerExit = $LASTEXITCODE
} finally {
    if ($interactive -and $controllerExit -ne 0) {
        # Keep only structured fields. Messages, stack frames and paths can contain private data.
        $records = @($Error)
        $child = 'not-spawned'
        if ($global:fixtureChild) {
            $child = if ($global:fixtureChild.HasExited) { $global:fixtureChild.ExitCode } else { 'running' }
        }
        [Console]::Error.WriteLine("fixture child=$child")
        foreach ($record in ($records | Select-Object -First 5)) {
            $line = [int]$record.InvocationInfo.ScriptLineNumber
            $functionName = 'script'
            if ($record.ScriptStackTrace -cmatch '^at ([A-Za-z][A-Za-z0-9_-]{0,63}),') {
                $functionName = $Matches[1]
            }
            $type = $record.Exception.GetType().Name
            if ($type -cnotmatch '^[A-Za-z][A-Za-z0-9_]{0,63}$') { $type = 'unknown' }
            [Console]::Error.WriteLine("fixture line=$line function=$functionName type=$type")
        }
    }
}
exit $controllerExit
