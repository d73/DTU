# Run after a Debug build. No running host is required.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$exe = Join-Path $root 'bin/Debug/net8.0-windows/win-x64/daemon.exe'
$commands = 'help','inspect','serve','service','status','reload','start','renew','release','stop','set-ai-usage'
$index = & $exe help
if ($LASTEXITCODE) { throw 'Help index failed' }
foreach ($name in $commands) {
    if (!($index -cmatch "^  $name\s")) { throw "Missing command $name" }
    $actual = & $exe help $name
    foreach ($heading in '## Input format','## Output format') {
        if ($actual -cnotcontains $heading) { throw "Missing $heading for $name" }
    }
    $expected = Get-Content -LiteralPath (Join-Path $root "help/$name.md")
    if ($LASTEXITCODE -or ($actual -join "`n") -cne ($expected -join "`n")) { throw "Incorrect guide for $name" }
}
foreach ($topic in 'unknown','../README') {
    & $exe help $topic 2>$null
    if ($LASTEXITCODE -ne 2) { throw "Unexpected result for $topic" }
}
"Verified $($commands.Count) commands and rejected invalid topics."
