#requires -Version 7.0
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\..\Update-DlbdFiles.ps1"
$base = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$root = Join-Path $base ("deploy-test-" + [guid]::NewGuid())
$target = Join-Path $root 'live'
$stage = Join-Path $root 'stage'
try {
    [void][IO.Directory]::CreateDirectory("$stage\help")
    [void][IO.Directory]::CreateDirectory($target)
    Set-Content "$target\app" 'old'
    Set-Content "$target\private" 'keep'
    Set-Content "$stage\app" 'new'
    Set-Content "$stage\help\topic.md" 'guide'
    $changes = [System.Collections.Stack]::new()
    Update-DlbdFiles $stage $target "$root\backup" $changes
    if ((Get-Content "$target\app") -ne 'new' -or (Get-Content "$target\help\topic.md") -ne 'guide' -or
        (Get-Content "$root\backup\app") -ne 'old' -or (Get-Content "$target\private") -ne 'keep') { throw 'Update failed' }
    # Simulate the deploy script rolling back after an unsuccessful service health check.
    Undo-DlbdFiles $changes
    if ((Get-Content "$target\app") -ne 'old' -or (Test-Path "$target\help")) { throw 'Rollback failed' }

    Set-Content "$target\locked" 'original'
    Set-Content "$stage\locked" 'replacement'
    $lock = [IO.File]::Open("$target\locked", 'Open', 'Read', 'Read')
    try {
        $blocked = $false
        try { Update-DlbdFiles $stage $target "$root\backup2" $changes }
        catch [IO.IOException] { $blocked = $true }
        if (!$blocked -or !$changes.Count) { throw 'Expected blocked copy' }
        Undo-DlbdFiles $changes
    } finally { $lock.Dispose() }
    if ((Get-Content "$target\app") -ne 'old' -or (Get-Content "$target\locked") -ne 'original') { throw 'Partial rollback failed' }
    'In-place update, backup, rollback and locked file checks passed.'
} finally {
    if ((Resolve-Path -LiteralPath $root).Path -eq $root -and (Split-Path $root) -eq $base) {
        Remove-Item -LiteralPath $root -Recurse -Force
    }
}
