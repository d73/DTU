param([Parameter(Mandatory)][string]$Scratch)
$ErrorActionPreference='Stop'
$root=Join-Path (Resolve-Path $Scratch) ([guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $root
$exe=Join-Path $PSScriptRoot 'bin\Debug\net8.0-windows\win-x64\daemon.exe'

function Assert-That($condition,$message) { if(!$condition){throw $message} }
function Start-FixtureHost {
    $p=Start-Process -FilePath $exe -ArgumentList "--root ""$root"" serve" -PassThru -WindowStyle Hidden -RedirectStandardError "$root\host.err"
    $script:fixtureHost=$p
    $status=& $exe --root $root status
    Assert-That ($status -like 'loaded*') "Host failed $status"
}
function Stop-FixtureHost {
    if($fixtureHost -and !$fixtureHost.HasExited){$fixtureHost.Kill(); $fixtureHost.WaitForExit()}
}
try {
    $job=@{Exe=(Get-Command powershell.exe).Source; Args=@('-NoProfile','-Command','Start-Sleep 120 # private-marker'); Reusable=$true; LeaseSeconds=15; GraceSeconds=4; IdleSeconds=1; AllowForce=$true; StopSeconds=1; Output='receipt'}
    @{sample=$job} | ConvertTo-Json -Depth 4 | Set-Content "$root\jobs.json" -Encoding utf8NoBOM
    Start-FixtureHost
    $first=& $exe --root $root start sample a
    Assert-That ($first -match '^ok \w+ \d+$') "Launch failed $first"
    $child=Get-Process -Id ($first.Split(' ')[2])
    $null=$child.Handle
    $second=& $exe --root $root start sample b
    Assert-That ($second -eq $first) 'Second client did not share'
    Stop-FixtureHost
    $offline=& (Join-Path (Split-Path $exe) 'daemon-inspect.cmd') --root $root
    $offline
    Assert-That ("$offline" -match 'leases 2' -and "$offline" -notmatch 'private-marker') 'Offline snapshot'
    Start-FixtureHost
    $renewed=& $exe --root $root renew sample c a
    Assert-That ($first -eq $renewed) "Reattach failed $renewed"
    Start-Sleep -Seconds 5
    $status=& $exe --root $root status
    $status
    Assert-That (!$child.HasExited -and $status -match 'leases 1') 'Renewed client lost or abandoned lease retained'
    $released=& $exe --root $root release sample d a
    Assert-That ($released -eq $first) 'Release failed'
    Assert-That ($child.WaitForExit(7000)) 'No idle shutdown'
    Start-Sleep -Milliseconds 600
    $history=& $exe --root $root inspect --history sample
    Assert-That ("$history" -match 'exited' -and "$history" -notmatch 'private-marker') "History $history"
    Assert-That ((Get-Content "$root\shared\receipt.json" -Raw | ConvertFrom-Json).generation -eq 1) 'Receipt missing'
    Assert-That ((& $exe --root $root start sample a) -eq $first) 'Replay failed'
    Assert-That ((& $exe --root $root start other a) -match 'conflict') 'Conflict missed'
    Assert-That ((& $exe --root $root status) -notmatch 'PID') 'Duplicate launch'
    $third=& $exe --root $root start sample e
    Assert-That ($third -match '^ok \w+ \d+$') 'Fresh start failed'
    $child.Dispose()
    $child=Get-Process -Id ($third.Split(' ')[2])
    $null=$child.Handle
    Stop-FixtureHost
    $child.Kill()
    $child.WaitForExit()
    Start-FixtureHost
    $blocked=& $exe --root $root start sample f
    Assert-That ($blocked -match 'error busy.*uncertain.*reconcile') "Unsafe retry $blocked"
    Stop-FixtureHost
    $before=(Get-FileHash "$root\journal.db").Hash
    $snapshot=& $exe --root $root inspect
    Assert-That ("$snapshot" -match 'last verified.*Cannot verify saved process.*reconcile') 'Missing diagnostic'
    Assert-That ($before -eq (Get-FileHash "$root\journal.db").Hash) 'Inspector changed journal'
    'PASS missing child blocks retry, read-only diagnostic'
    'PASS shared run, offline inspection, host crash, reconnect, idle shutdown, history, receipt, replay'
} finally {
    Stop-FixtureHost
    Get-Content "$root\host.err"
    if($child -and !$child.HasExited){$child.Kill();$child.WaitForExit()}
    if((Split-Path $root -Parent) -eq (Resolve-Path $Scratch).Path -and (Split-Path $root -Leaf) -match '^[0-9a-f]{32}$'){
        Remove-Item -LiteralPath $root -Force -Recurse
    }
}
