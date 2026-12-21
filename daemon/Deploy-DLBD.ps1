#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param([Parameter(Mandatory)][string]$Source)
$ErrorActionPreference = 'Stop'
$target = 'C:\Program Files\DLBD'
$image = '"C:\Program Files\DLBD\daemon.exe" service'
$service = Get-CimInstance Win32_Service -Filter "Name='DLBD'"
if (!$service) { throw 'For first installation build with -p:DeployDLBD=false and run Install-DLBD.ps1.' }
if ($service.PathName -ne $image) { throw 'Unexpected DLBD service path' }
if ($service.StartMode -eq 'Disabled') { throw 'Configure the service account and enable DLBD first.' }
if (!$PSCmdlet.ShouldProcess($target, 'Deploy Release and restart DLBD')) { return }
if (![Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')) {
    $process = Start-Process -FilePath "$PSHOME\pwsh.exe" -Verb RunAs -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoProfile','-File',('"{0}"' -f $PSCommandPath),'-Source',('"{0}"' -f $Source))
    $process.WaitForExit()
    if ($process.ExitCode) { throw 'Deployment failed. Run the Release build from elevated PowerShell for details.' }
    return
}
. "$PSScriptRoot\Stage-DLBD.ps1"
. "$PSScriptRoot\Update-DlbdFiles.ps1"
function Stop-DlbdService {
    Stop-Service DLBD
    (Get-Service DLBD).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30))
}

if (Test-Path -LiteralPath $target) {
    if (((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing to replace an unrelated directory or link.'
    }
}
$stage = New-DlbdStage $Source
$backup = "$stage-previous"
$changes = [System.Collections.Stack]::new()

Stop-DlbdService
try {
    Update-DlbdFiles $stage $target $backup $changes
    Start-Service DLBD
    (Get-Service DLBD).WaitForStatus('Running',[TimeSpan]::FromSeconds(30))
    $live = Get-CimInstance Win32_Service -Filter "Name='DLBD'"
    $runningPath = (Get-Process -Id $live.ProcessId).Path
    if ($live.PathName -ne $image -or $runningPath -ne "$target\daemon.exe") {
        throw 'Unexpected running executable'
    }
    $null = & "$target\daemon.exe" status
    if ($LASTEXITCODE -ne 0) { throw 'DLBD status failed' }
    Write-Output "Running $image"
} catch {
    Stop-DlbdService
    Undo-DlbdFiles $changes

    if ($service.State -eq 'Running') { Start-Service DLBD }
    throw
} finally {
    if ($stage -match '^C:\\Program Files\\DLBD-stage-[0-9a-f-]{36}$' -and
        (Resolve-Path -LiteralPath $stage).Path -eq $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction Continue
    }
}
