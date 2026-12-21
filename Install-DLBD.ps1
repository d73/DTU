#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'bin\Release\net8.0-windows\win-x64'
$target = 'C:\Program Files\DLBD'
if (Get-Service -Name DLBD -ErrorAction SilentlyContinue) { throw 'DLBD already exists.' }
if (Test-Path -LiteralPath $target) { throw "Destination already exists: $target" }
if (!$PSCmdlet.ShouldProcess($target, 'Copy release and register DLBD disabled')) { return }
. "$PSScriptRoot\Stage-DLBD.ps1"
[IO.Directory]::Move((New-DlbdStage $source), $target)
$image = '"' + (Join-Path $target 'daemon.exe') + '" service'
# Use a low-privilege placeholder. The operator sets the real account through Services.
$info = [Diagnostics.ProcessStartInfo]::new((Join-Path ([Environment]::SystemDirectory) 'sc.exe'))
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
foreach ($arg in 'create','DLBD','binPath=',$image,'start=','disabled','obj=','NT AUTHORITY\LocalService') {
    $info.ArgumentList.Add($arg)
}
$registration = [Diagnostics.Process]::Start($info)
$registration.WaitForExit()
if ($registration.ExitCode -ne 0) { throw 'DLBD registration failed. Check the copied files before retrying.' }
Write-Output 'DLBD is disabled. Configure Log On in Services before selecting Automatic.'
