# Run with powershell -NoProfile -File windows\test_startup_status.ps1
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
        $statement.Name -in @('Get-StartupStatus', 'Wait-StartupStatus', 'Open-VerifiedStartupTab',
            'Wait-StartupTab', 'Start-InteractiveServer')) {
        $source = $statement.Extent.Text
        if ($statement.Name -eq 'Get-StartupStatus') {
            $source = Add-StartupProbe $source 'Add-Type -AssemblyName System.Net.Http' 'httpStart'
            $source = Add-StartupProbe $source '$handler = [System.Net.Http.HttpClientHandler]::new()' 'httpLoaded'
            $source = Add-StartupProbe $source '$response = $client.SendAsync(' 'send'
        }
        if ($statement.Name -eq 'Wait-StartupStatus') {
            # The caller computes the deadline inline just before entering this function.
            $source = Add-StartupProbe $source '$remaining = $DeadlineUtc' 'deadline'
        }
        . ([scriptblock]::Create($source))
    }
}

function Confirm-McpOwner { $true }
function Confirm-Ready { $true }
function Start-Process { throw 'Unexpected browser launch' }
function Get-CheckoutListener {
    $case.lookups++
    if ($case.lookups -gt 1) {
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
            while ($line = $reader.ReadLine()) {
                if ($line -like 'X-AiChat-Startup-Reserve:*') { $reserve = $true }
            }
            $case.requests++
            $n = $case.requests
            if ($reserve) { $case.reservations++ }
            if (($case.name -eq 'stalled' -and $n -gt 1) -or
                $case.name -eq 'silent' -or ($case.name -eq 'reserve' -and $reserve)) {
                Start-Sleep -Seconds 6
                continue
            }
            if (($n -eq 1 -and $case.name -in @('slow','gone','replaced','recycled')) -or
                ($n -eq 2 -and $case.name -in @('reconnect','generation'))) {
                Start-Sleep -Milliseconds 700
            }
            $status = @{
                service = 'aichat'; generation = 'a' * 48; pid = 42; state = 'ready'
                tab = $case.name -ne 'reserve'
                reconnecting = $case.name -in @('reconnect','generation','stalled') -and $n -eq 1
            }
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

function Test-StatusCase($Name, $Expected, $Requests, $Reservations = 0) {
    $case = [hashtable]::Synchronized(@{ name = $Name; requests = 0; reservations = 0; lookups = 0 })
    $server = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $worker = [PowerShell]::Create()
    try {
        $server.Start()
        $port = $server.LocalEndpoint.Port
        $null = $worker.AddScript($serve.ToString()).AddArgument($server).AddArgument($case)
        $case.clock = [Diagnostics.Stopwatch]::StartNew()
        $task = $worker.BeginInvoke()
        $case.start = $case.clock.ElapsedMilliseconds
        $timer = [Diagnostics.Stopwatch]::StartNew()
        try {
            $result = Start-InteractiveServer @{ host = '127.0.0.1'; port = $port; mcp_port = 1 } 6>&1
        } catch { $result = $_.Exception.Message }
        $timer.Stop()
        $case.exit = $case.clock.ElapsedMilliseconds
        if ($task.IsCompleted) { $worker.EndInvoke($task) }
        # More than one read may time out on a busy runner. Each retry must verify the owner.
        $validCount = if ($Name -eq 'slow') {
            $case.requests -ge $Requests -and $case.lookups -eq $case.requests -and $timer.Elapsed.TotalSeconds -lt 3.5
        } else { $case.requests -eq $Requests }
        if ("$result" -ne ($Expected -f $port) -or -not $validCount -or
            $case.reservations -ne $Reservations) {
            if ($Name -eq 'slow') { Write-Host (Format-StartupTiming $case) }
            throw "$Name returned '$result' after $($case.requests) requests, $($case.lookups) lookups, $($case.reservations) reservations in $($timer.ElapsedMilliseconds) ms"
        }
        $limit = if ($Name -eq 'silent') { 3 } else { 4 }
        if ($Name -in @('silent','stalled') -and [Math]::Abs($timer.Elapsed.TotalSeconds - $limit) -gt 0.5) {
            throw "Timeout outside budget: $($timer.Elapsed)"
        }
        if ($Name -in @('gone','replaced','recycled') -and $case.lookups -ne 2) {
            throw "$Name did not stop on the first ownership change"
        }
        Write-Host "PASS $Name ($($timer.ElapsedMilliseconds) ms, $($case.requests) requests, $($case.lookups) lookups)"
    } finally {
        $server.Stop()
        $worker.Dispose()
    }
}

$reuse = 'Reusing aiChat on port {0}.'
$notReady = 'The existing aiChat listener is not ready for interactive startup.'
Test-StatusCase slow $reuse 2
Test-StatusCase silent $notReady 1
foreach ($name in 'gone','replaced','recycled','wrongPid','failed') {
    Test-StatusCase $name $notReady 1
}
Test-StatusCase reconnect $reuse 3
Test-StatusCase stalled 'The browser tab did not finish reconnecting.' 2
Test-StatusCase generation 'The aiChat listener changed during browser reconnect.' 3
Test-StatusCase reserve 'The aiChat listener changed before launch.' 2 1
