# Run with powershell -NoProfile -File windows\test_startup_status.ps1
param([switch]$TimingOnly)
$ErrorActionPreference = 'Stop'

# Mark the first call only, in the in-memory test copy. Fail loudly if a probe drifts.
function Add-StartupProbe($Source, $Anchor, $Mark) {
    if ($Source.IndexOf($Anchor) -lt 0 -or $Source.IndexOf($Anchor) -ne $Source.LastIndexOf($Anchor)) {
        throw "Missing or ambiguous startup probe: $Mark"
    }
    $probe = 'if ($null -eq $case.' + $Mark + ') { $case.' + $Mark + ' = $case.clock.ElapsedMilliseconds }; '
    $Source.Replace($Anchor, $probe + $Anchor)
}

# Load only function definitions. Never run the controller's lock or launch actions.
$controller = Get-Command "$PSScriptRoot\server_ctl.ps1"
foreach ($statement in $controller.ScriptBlock.Ast.EndBlock.Statements) {
    if ($statement -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $statement.Name -in @('New-StartupReservation', 'Get-StartupStatus', 'Wait-StartupStatus', 'Open-VerifiedStartupTab',
            'Wait-StartupTab', 'Start-InteractiveServer')) {
        $source = $statement.Extent.Text
        if ($statement.Name -eq 'Start-InteractiveServer') {
            $source = Add-StartupProbe $source 'Add-Type -AssemblyName System.Net.Http' 'httpStart'
            $source = Add-StartupProbe $source 'if (-not $listener)' 'httpLoaded'
            # Simulate lost scheduling time without sleeping ten seconds.
            $source = $source.Replace('$hardDeadline = [DateTime]::UtcNow.AddSeconds(10)',
                '$hardDeadline = [DateTime]::UtcNow.AddSeconds(10); if ($case.name -eq "expired") { $hardDeadline = $hardDeadline.AddSeconds(-11) }')
        }
        if ($statement.Name -eq 'Get-StartupStatus') {
            $directStatus = $source
            $source = Add-StartupProbe $source '$now = [DateTime]::UtcNow' 'deadline'
            $source = Add-StartupProbe $source '$response = $client.SendAsync(' 'send'
        }
        . ([scriptblock]::Create($source))
    }
}

function Confirm-McpOwner { $true }
function Confirm-Ready { $true }
function Start-Process($FilePath) {
    $case.opens++
    if ($FilePath -cne "http://127.0.0.1:$($case.port)/startup#$('c' * 48)") { throw 'Incorrect activation' }
}
function Get-CheckoutListener {
    $case.lookups++
    if ($case.lookups -eq 2 -and $case.name -eq 'delayed') { Start-Sleep -Milliseconds 3100 }
    if ($case.lookups -eq 2 -and $case.name -eq 'missing') { return }
    if ($case.lookups -eq 2 -and $case.name -eq 'changed') { return @{ ProcessId = 43; CreationDate = 1 } }
    if ($case.lookups -eq 2 -and $case.name -eq 'reused') { return @{ ProcessId = 42; CreationDate = 2 } }
    if ($case.lookups -gt 2) {
        if ($case.name -eq 'reserveChanged' -and $case.reservations) { return }
        if ($case.name -eq 'gone') { return }
        if ($case.name -eq 'replaced') { return @{ ProcessId = 43; CreationDate = 1 } }
        if ($case.name -eq 'recycled') { return @{ ProcessId = 42; CreationDate = 2 } }
    }
    if ($case.lookups -eq 1) { $case.lookup = $case.clock.ElapsedMilliseconds }
    @{ ProcessId = 42; CreationDate = 1 }
}

# Serve real loopback HTTP in a separate runspace, including replies after client cancellation.
$serve = {
    param($server, $case)
    $ErrorActionPreference = 'Stop'
    $case.ready = $case.clock.ElapsedMilliseconds
    while ($true) {
        $client = $server.AcceptTcpClient()
        if ($null -eq $case.accept) { $case.accept = $case.clock.ElapsedMilliseconds }
        try {
            $stream = $client.GetStream()
            $reader = [IO.StreamReader]::new($stream)
            $reserve = $false
            $key = $null
            while ($line = $reader.ReadLine()) {
                if ($line -eq 'X-AiChat-Startup-Reserve: 1') { $reserve = $true }
                if ($line -match '^X-AiChat-Startup-Reserve-Key: (.+)$') { $key = $Matches[1] }
            }
            $case.requests++
            $n = $case.requests
            if ($reserve) {
                $case.reservations++
                if ($case.name -eq 'keyless') {
                    if ($key) { $case.invalid = $true }
                } else {
                    if (-not $key -or $key -cnotmatch '^[a-f0-9]{48}$') { $case.invalid = $true }
                    if ($case.reservations -eq 1) { $case.firstKey = $key }
                    if ($case.firstKey -cne $key) { $case.invalid = $true }
                }
                # An immediate close can trigger a transparent HttpClient retry.
                # Force the controller itself to observe a timeout and recheck ownership.
                if ($case.name -in @('lost','reserveChanged') -and $case.reservations -eq 1) {
                    Start-Sleep -Milliseconds 750
                    continue
                }
            } elseif ($key) { $case.invalid = $true }
            if (($case.name -eq 'stalled' -and $n -gt 1) -or
                $case.name -eq 'silent' -or ($case.name -eq 'reserve' -and $reserve)) {
                Start-Sleep -Seconds 6
                continue
            }
            if (($n -eq 1 -and $case.name -in @('slow','delayed','gone','replaced','recycled')) -or
                ($n -eq 2 -and $case.name -in @('reconnect','generation'))) {
                Start-Sleep -Milliseconds 700
            }
            $status = @{
                service = 'aichat'; generation = 'a' * 48; pid = 42; state = 'ready'
                tab = $case.opens -gt 0 -or $case.name -notin @('reserve','lost','old','denied','reserveChanged','keyless')
                reconnecting = $case.name -in @('reconnect','generation','stalled') -and $n -eq 1
            }
            if ($reserve -and $case.name -in @('lost','old','keyless')) { $status.reservation = 'c' * 48 }
            if ($case.name -eq 'generation' -and $n -gt 1) { $status.generation = 'b' * 48 }
            if ($case.name -eq 'wrongPid') { $status.pid = 43 }
            if ($case.name -eq 'failed') { $status.state = 'failed' }
            $body = $status | ConvertTo-Json -Compress
            $reply = "HTTP/1.1 200 OK`r`nContent-Length: $($body.Length)`r`nConnection: close`r`n`r`n$body"
            $bytes = [Text.Encoding]::ASCII.GetBytes($reply)
            try { $stream.Write($bytes, 0, $bytes.Length) } catch [IO.IOException] { }
        } finally { $client.Dispose() }
    }
}

function Format-StartupTiming($Case) {
    # Relative to controller entry. A negative ready time means the worker was already waiting.
    $fields = foreach ($mark in 'start','lookup','deadline','httpStart','httpLoaded','send','ready','accept','exit') {
        $value = $Case[$mark]
        if ($null -eq $value) { "$mark=unseen" } else { "$mark=$($value - $Case.start)" }
    }
    "startup_ms " + ($fields -join ' ')
}

function Test-StatusCase($Name, $Expected, $Requests, $Reservations = 0, $Opens = 0) {
    $case = [hashtable]::Synchronized(@{ name = $Name; requests = 0; reservations = 0; lookups = 0; opens = 0 })
    $server = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $worker = [PowerShell]::Create()
    try {
        $server.Start()
        $port = $server.LocalEndpoint.Port
        $case.port = $port
        $null = $worker.AddScript($serve.ToString()).AddArgument($server).AddArgument($case)
        $case.clock = [Diagnostics.Stopwatch]::StartNew()
        $task = $worker.BeginInvoke()
        $case.start = $case.clock.ElapsedMilliseconds
        $timer = [Diagnostics.Stopwatch]::StartNew()
        try {
            if ($Name -eq 'standalone') {
                $reader = [PowerShell]::Create()
                try {
                    $null = $reader.AddScript($directStatus).AddStatement().AddCommand('Get-StartupStatus').AddParameter('Port', $port)
                    $result = $reader.Invoke().state
                    if ($reader.HadErrors) { throw 'Standalone status failed' }
                } finally { $reader.Dispose() }
            } elseif ($Name -eq 'keyless') {
                $result = (Get-StartupStatus $port -Reserve).reservation
            } else {
                $result = Start-InteractiveServer @{ host = '127.0.0.1'; port = $port; mcp_port = 1 } 6>&1
            }
        } catch { $result = $_.Exception.Message }
        $timer.Stop()
        $case.exit = $case.clock.ElapsedMilliseconds
        if ($task.IsCompleted) { $worker.EndInvoke($task) }
        # More than one read may time out on a busy runner. Each retry must verify the owner.
        $validCount = if ($Name -in @('slow','delayed')) {
            $case.requests -ge $Requests -and $case.lookups -eq ($case.requests + 1) -and
                $null -ne $case.send -and $case.httpLoaded -le $case.deadline -and
                $case.exit - $case.send -lt 3500 -and $timer.Elapsed.TotalSeconds -lt 10.5
        } else { $case.requests -eq $Requests }
        if ("$result" -ne ($Expected -f $port) -or -not $validCount -or
            $case.reservations -ne $Reservations -or $case.opens -ne $Opens -or $case.invalid -or
            ($Requests -eq 0 -and $null -ne $case.send)) {
            if ($Name -in @('slow','delayed')) { Write-Host (Format-StartupTiming $case) }
            throw "$Name failed after $($case.requests) requests, $($case.lookups) lookups, $($case.reservations) reservations in $($timer.ElapsedMilliseconds) ms"
        }
        if ($Name -eq 'delayed' -and $case.send - $case.start -lt 3000) {
            throw 'The delayed case did not exceed the old pre-send budget.'
        }
        $limit = if ($Name -eq 'silent') { 3 } else { 4 }
        $elapsed = ($case.exit - $case.send) / 1000
        if ($Name -in @('silent','stalled') -and [Math]::Abs($elapsed - $limit) -gt 0.5) {
            throw "Timeout outside budget: $($timer.Elapsed)"
        }
        if ($Name -in @('gone','replaced','recycled') -and $case.lookups -ne 3) {
            throw "$Name did not stop on the first ownership change"
        }
        if ($Name -in @('lost','reserveChanged') -and $case.lookups -ne 4) {
            throw "$Name did not recheck the owner for the reserve retry"
        }
        if ($Name -in @('slow','delayed')) { Write-Host (Format-StartupTiming $case) }
        Write-Host "PASS $Name ($($timer.ElapsedMilliseconds) ms, $($case.requests) requests, $($case.lookups) lookups)"
    } finally {
        $server.Stop()
        $worker.Dispose()
    }
}

$reuse = 'Reusing aiChat on port {0}.'
$notReady = 'The existing aiChat listener is not ready for interactive startup.'
# Run before the interactive preload because runspaces share loaded assemblies.
if (-not $TimingOnly) { Test-StatusCase standalone 'ready' 1 }
Test-StatusCase slow $reuse 2
if ($TimingOnly) { Test-StatusCase slow $reuse 2; return }
Test-StatusCase delayed $reuse 2
foreach ($name in 'expired','missing','changed','reused') { Test-StatusCase $name $notReady 0 }
Test-StatusCase silent $notReady 1
foreach ($name in 'gone','replaced','recycled','wrongPid','failed') {
    Test-StatusCase $name $notReady 1
}
Test-StatusCase reconnect $reuse 3
Test-StatusCase stalled 'The browser tab did not finish reconnecting.' 2
Test-StatusCase generation 'The aiChat listener changed during browser reconnect.' 3
Test-StatusCase reserve 'The aiChat listener changed before launch.' 2 1

$noLease = 'The aiChat listener changed before launch.'
Test-StatusCase lost $reuse 4 2 1
Test-StatusCase old $reuse 3 1 1
Test-StatusCase denied $noLease 2 1
Test-StatusCase reserveChanged $noLease 2 1
Test-StatusCase keyless ('c' * 48) 1 1
