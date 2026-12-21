# Shared by first-time installation and Release updates.
function New-DlbdStage([string]$Source) {
    $sourcePath = (Resolve-Path -LiteralPath $Source).Path
    foreach ($file in 'daemon.exe','daemon.dll','daemon.runtimeconfig.json','daemon.deps.json','e_sqlite3.dll') {
        if (!(Test-Path -LiteralPath (Join-Path $sourcePath $file) -PathType Leaf)) { throw "Missing release file $file" }
    }
    $deps = Get-Content -LiteralPath (Join-Path $sourcePath 'daemon.deps.json') -Raw | ConvertFrom-Json -AsHashtable
    if ($deps.runtimeTarget.name -notlike '*/win-x64') { throw 'Expected a Windows x64 release.' }
    $stage = [IO.DirectoryInfo]::new("C:\Program Files\DLBD-stage-$([guid]::NewGuid())")
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GRGX;;;BU)')
    [IO.FileSystemAclExtensions]::Create($stage, $acl)
    $help = Get-Item -LiteralPath (Join-Path $sourcePath 'help') -ErrorAction Stop
    if (!$help.PSIsContainer -or ($help.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Invalid help directory' }
    $helpStage = $stage.CreateSubdirectory('help')
    $files = @(Get-ChildItem -LiteralPath $sourcePath -File -Force -Exclude *.pdb)
    $files += @(Get-ChildItem -LiteralPath $help.FullName -File -Filter '*.md')
    foreach ($item in $files) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected link $item" }
        $destination = if ($item.DirectoryName -eq $help.FullName) { $helpStage } else { $stage }
        $path = Join-Path $destination.FullName $item.Name
        [IO.File]::Copy($item.FullName, $path)
        if ((Get-FileHash -LiteralPath $path).Hash -ne (Get-FileHash -LiteralPath $item.FullName).Hash) {
            throw "Copy verification failed for $path"
        }
    }
    return $stage.FullName
}
