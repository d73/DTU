# Run once per checkout and after changing launcher sources.
param(
    [string[]]$ShortcutFolders = @(
        [Environment]::GetFolderPath('DesktopDirectory')
        [Environment]::GetFolderPath('Programs')
        "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch"
    )
)
$ErrorActionPreference = 'Stop'
$project = Join-Path $PSScriptRoot 'launcher\DTU.csproj'
$exe = Join-Path $PSScriptRoot 'launcher\bin\Release\net8.0-windows\DTU.exe'
$build = Start-Process dotnet -ArgumentList ('build "{0}" -c Release --nologo' -f $project) -WindowStyle Hidden -PassThru -Wait
if ($build.ExitCode -ne 0 -or !(Test-Path -LiteralPath $exe)) {
    throw "Launcher build failed. Close DTU and run dotnet build launcher\DTU.csproj -c Release for details."
}

$shell = New-Object -ComObject WScript.Shell
$legacy = @((Join-Path $PSScriptRoot 'DTU.vbs'), (Join-Path $PSScriptRoot 'DTU.pyw'))
function Set-DtuShortcut($link) {
    $link.TargetPath = $exe
    $link.WorkingDirectory = Join-Path $PSScriptRoot 'TermGrid\config'
    $link.Arguments = ''
    $link.IconLocation = "$exe,0"
    $link.Save()
}

$desktop = Join-Path $ShortcutFolders[0] 'DTU.lnk'
foreach ($folder in $ShortcutFolders) {
    if (!(Test-Path -LiteralPath $folder)) { continue }
    foreach ($item in Get-ChildItem -LiteralPath $folder -Filter '*.lnk' -File -Recurse) {
        $link = $shell.CreateShortcut($item.FullName)
        if ($link.TargetPath -in $legacy) {
            Set-DtuShortcut $link
            if ($item.DirectoryName -eq $ShortcutFolders[0] -and $item.Name -in 'DTU.vbs.lnk','DTU.pyw.lnk' -and !(Test-Path -LiteralPath $desktop)) {
                Rename-Item -LiteralPath $item.FullName -NewName 'DTU.lnk'
            }
        }
    }
}
if (!(Test-Path -LiteralPath $desktop)) {
    Set-DtuShortcut ($shell.CreateShortcut($desktop))
}
Write-Output "Ready: $exe"
