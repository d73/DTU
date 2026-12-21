#Requires -Version 7.0
# Build first so a failed publish leaves the running widget alone.
$ErrorActionPreference = 'Stop'
$portable = Join-Path $PSScriptRoot 'portable'
$source = Join-Path $portable 'AITray.exe'
$install = 'C:\Apps\AI-System-Tray'
$target = Join-Path $install 'AITray.exe'

dotnet publish (Join-Path $PSScriptRoot 'AITray.csproj') -c Release -o $portable
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $source -PathType Leaf)) {
    throw 'AITray publish failed. Deployment skipped.'
}

New-Item -ItemType Directory -Path $install -Force | Out-Null
$staged = Join-Path $install "AITray.$PID.tmp"
try {
    Copy-Item -LiteralPath $source -Destination $staged
    $session = (Get-Process -Id $PID).SessionId
    $running = Get-Process -Name AITray -ErrorAction SilentlyContinue |
        Where-Object { $_.SessionId -eq $session }
    foreach ($app in $running) {
        Stop-Process -InputObject $app -Force
        if (!$app.WaitForExit(10000)) { throw 'AITray did not exit within 10 seconds.' }
    }

    [System.IO.File]::Move($staged, $target, $true)
    $started = Start-Process -FilePath $target -WorkingDirectory $install -WindowStyle Hidden -PassThru
    if ($started.WaitForExit(2000)) { throw 'AITray exited during startup.' }
    Write-Output "Started $target (PID $($started.Id))"
} finally {
    if (Test-Path -LiteralPath $staged) { Remove-Item -LiteralPath $staged }
}
