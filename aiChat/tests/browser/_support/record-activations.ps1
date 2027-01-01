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
function Add-FixtureCause($Exception, $Path, $Depth, $Chains) {
    $causes = if ($Exception -is [AggregateException]) {
        $Exception.InnerExceptions
    } else {
        $Exception.InnerException
    }
    if ($Depth -eq 5 -or -not $causes) {
        if ($Path) { $Chains.Add($Path) }
        return
    }
    foreach ($cause in $causes) {
        if ($Chains.Count -ge 5) { break }
        $name = $cause.GetType().Name
        if ($name -cnotmatch '^[A-Za-z][A-Za-z0-9_]{0,63}$') { $name = 'unknown' }
        if ($cause -is [Net.Sockets.SocketException]) {
            $code = [Enum]::GetName([Net.Sockets.SocketError], $cause.SocketErrorCode)
            if ($code) { $name += "($code)" }
        }
        $next = if ($Path) { "$Path>$name" } else { $name }
        Add-FixtureCause $cause $next ($Depth + 1) $Chains
    }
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
            $chains = [Collections.Generic.List[string]]::new()
            Add-FixtureCause $record.Exception '' 0 $chains
            $inner = if ($chains.Count) { " inner=" + ($chains -join ',') } else { '' }
            [Console]::Error.WriteLine("fixture line=$line function=$functionName type=$type$inner")
        }
    }
}
exit $controllerExit
