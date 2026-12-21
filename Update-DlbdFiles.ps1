# The caller stops DLBD before copying and again before undoing a failed start.
function Update-DlbdFiles([string]$Stage, [string]$Target, [string]$Backup, [System.Collections.Stack]$Changes) {
    if (Test-Path -LiteralPath $Backup) { throw "Backup already exists: $Backup" }
    $root = Get-Item -LiteralPath $Target -Force
    if (!$root.PSIsContainer -or ($root.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Invalid installation directory: $Target"
    }
    $existing = @(Get-ChildItem -LiteralPath $Target -Force -Recurse)
    foreach ($item in $existing) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected link $item" }
    }
    # Finish the entire backup before modifying the installation.
    [void][IO.Directory]::CreateDirectory($Backup)
    foreach ($item in $existing) {
        $saved = Join-Path $Backup ([IO.Path]::GetRelativePath($Target, $item.FullName))
        if ($item.PSIsContainer) {
            [void][IO.Directory]::CreateDirectory($saved)
        } else {
            [IO.File]::Copy($item.FullName, $saved)
            if ((Get-FileHash -LiteralPath $saved).Hash -ne (Get-FileHash -LiteralPath $item.FullName).Hash) {
                throw "Backup verification failed for $saved"
            }
        }
    }

    foreach ($file in Get-ChildItem -LiteralPath $Stage -File -Force -Recurse) {
        $relative = [IO.Path]::GetRelativePath($Stage, $file.FullName)
        $path = Join-Path $Target $relative
        $saved = Join-Path $Backup $relative
        $hash = (Get-FileHash -LiteralPath $file.FullName).Hash
        if ([IO.File]::Exists($saved) -and (Get-FileHash -LiteralPath $saved).Hash -eq $hash) { continue }
        $parent = Split-Path -LiteralPath $path
        if (![IO.Directory]::Exists($parent)) {
            [void][IO.Directory]::CreateDirectory($parent)
            $Changes.Push(@{ Directory = $parent })
        }
        # Record before copying so even a partial write can be undone.
        $Changes.Push(@{ Path = $path; Saved = $saved })
        [IO.File]::Copy($file.FullName, $path, $true)
        if ((Get-FileHash -LiteralPath $path).Hash -ne $hash) { throw "Copy verification failed for $path" }
    }
}

function Undo-DlbdFiles([System.Collections.Stack]$Changes) {
    $failures = @()
    while ($Changes.Count) {
        $change = $Changes.Pop()
        try {
            if ($change.Directory) {
                [IO.Directory]::Delete($change.Directory)
            } elseif ([IO.File]::Exists($change.Saved)) {
                $hash = (Get-FileHash -LiteralPath $change.Saved).Hash
                if ([IO.File]::Exists($change.Path) -and (Get-FileHash -LiteralPath $change.Path).Hash -eq $hash) { continue }
                [IO.File]::Copy($change.Saved, $change.Path, $true)
                if ((Get-FileHash -LiteralPath $change.Path).Hash -ne $hash) { throw "Restore failed for $($change.Path)" }
            } else {
                [IO.File]::Delete($change.Path)
            }
        } catch { $failures += $_.Exception.Message }
    }
    if ($failures.Count) { throw ($failures -join [Environment]::NewLine) }
}
