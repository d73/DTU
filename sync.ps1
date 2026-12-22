[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('status','sync')][string]$Action,
    [ValidateSet('all','TermGrid','aiChat','ai-system-tray','daemon')][string]$Component = 'all',
    [string]$Branch = 'main'
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-RepoGit {
    $output = & git @args
    if ($LASTEXITCODE -ne 0) { throw "git $args failed ($LASTEXITCODE)." }
    $output
}

function Test-Ancestor {
    param($Older, $Newer)
    & git merge-base --is-ancestor $Older $Newer
    if ($LASTEXITCODE -gt 1) { throw 'Cannot compare component histories.' }
    return ($LASTEXITCODE -eq 0)
}

function Invoke-RepoWorkers($items, [scriptblock]$work, $target) {
    # Windows PowerShell 5.1 supports independent runspaces without extra modules.
    $jobs = @()
    $failures = @()
    try {
        foreach ($item in $items) {
            $ps = [powershell]::Create()
            $job = @{ Shell = $ps; Prefix = $item.Prefix }
            $jobs += $job
            $null = $ps.AddScript("function Invoke-RepoGit { ${function:Invoke-RepoGit} }
                function Test-Ancestor { ${function:Test-Ancestor} }")
            $null = $ps.AddScript($work.ToString()).AddArgument($PSScriptRoot).AddArgument($item).AddArgument($target)
            $job.Pending = $ps.BeginInvoke()
        }
        # Always drain every worker, including pushes that finish after another fails.
        foreach ($job in $jobs) {
            try {
                $job.Shell.EndInvoke($job.Pending)
            } catch {
                $failures += "$($job.Prefix): $($_.Exception.GetBaseException().Message)"
            } finally {
                foreach ($line in $job.Shell.Streams.Error) {
                    [Console]::Error.WriteLine("[$($job.Prefix)] $line")
                }
            }
        }
        if ($failures.Count) { throw ($failures -join [Environment]::NewLine) }
    } finally {
        foreach ($job in $jobs) { $job.Shell.Dispose() }
    }
}

function Get-SyncPlan($head) {
    $items = foreach ($prefix in 'TermGrid','aiChat','ai-system-tray','daemon') {
        if ($Component -ne 'all' -and $Component -ne $prefix) { continue }
        Write-Host "Checking $prefix..."
        [pscustomobject]@{Prefix=$prefix}
    }
    Invoke-RepoWorkers $items {
        param($root, $item, $head)
        Set-Location -LiteralPath $root -ErrorAction Stop
        $prefix = $item.Prefix
        $remote = $prefix.ToLowerInvariant()
        Invoke-RepoGit remote get-url $remote | Out-Null
        # FETCH_HEAD is shared by all remotes in the DTU checkout.
        $ref = "refs/remotes/$remote/main"
        Invoke-RepoGit fetch --quiet --no-tags --no-write-fetch-head --no-auto-maintenance $remote "+refs/heads/main:$ref" | Out-Null
        $tip = Invoke-RepoGit rev-parse --verify $ref
        $split = Invoke-RepoGit subtree split --quiet "--prefix=$prefix" $head
        $state = if ((Invoke-RepoGit rev-parse "$tip^{tree}") -eq (Invoke-RepoGit rev-parse "${head}:$prefix")) {
            'In sync'
        } elseif (Test-Ancestor $tip $split) { 'Outgoing' }
        elseif (Test-Ancestor $split $tip) { 'Incoming' }
        else { 'Diverged' }
        [pscustomobject]@{Prefix=$prefix; Remote=$remote; Tip=$tip; Split=$split; State=$state}
    } $head | ForEach-Object {
        Write-Host ("{0,-16} {1,-10} DTU {2}  child main {3}" -f $_.Prefix,$_.State,$_.Split.Substring(0,8),$_.Tip.Substring(0,8))
        $_
    }
}

function Assert-CleanHead($head) {
    if ((Invoke-RepoGit rev-parse HEAD) -ne $head -or (Invoke-RepoGit status --porcelain)) {
        throw 'DTU changed during checks. Retry.'
    }
}

try {
    if (Invoke-RepoGit rev-parse --show-prefix) { throw 'Run from the DTU repository root.' }
    $dirty = Invoke-RepoGit status --porcelain
    if ($dirty) {
        if ($Action -ne 'status') { throw 'Commit or stash local changes before syncing.' }
        Write-Warning 'Showing committed changes only. DTU has local edits.'
    }
    if ($Action -ne 'sync' -and $PSBoundParameters.ContainsKey('Branch')) { throw 'Only sync.bat accepts a destination branch.' }
    if ($Action -eq 'sync') {
        if ($Branch -ne 'main' -and $Branch -notmatch '^dtu/[A-Za-z0-9._/-]+$') { throw 'Choose main or a dtu/... review branch.' }
        Invoke-RepoGit check-ref-format "refs/heads/$Branch" | Out-Null
    }
    $head = Invoke-RepoGit rev-parse HEAD
    $plan = @(Get-SyncPlan $head)
    if ($Action -eq 'status') { exit 0 }

    Assert-CleanHead $head
    if ($plan | Where-Object State -In 'Incoming','Diverged') {
        foreach ($item in $plan) {
            if ($item.State -notin 'Incoming','Diverged') { continue }
            Write-Host "Merging $($item.Prefix) from $($item.Tip)"
            Invoke-RepoGit subtree merge --squash "--prefix=$($item.Prefix)" $item.Tip
        }
        # Recompute splits after imports so exports include both sides of clean merges.
        $head = Invoke-RepoGit rev-parse HEAD
        $plan = @(Get-SyncPlan $head)
        Assert-CleanHead $head
        if ($plan | Where-Object State -In 'Incoming','Diverged') {
            throw 'Incoming changes remain after merging. Review DTU and retry before publishing.'
        }
    }
    $exports = @($plan | Where-Object State -eq 'Outgoing')
    if (!$exports.Count) { Write-Host 'No outgoing changes.'; exit 0 }
    if ($Branch -eq 'main') {
        foreach ($item in $exports) {
            $url = Invoke-RepoGit remote get-url --push $item.Remote
            if ($url -notmatch '^(https://|ssh://|git@)') {
                throw "Use a review branch for local remote $($item.Remote)."
            }
        }
    }
    foreach ($item in $exports) {
        Write-Host "Publishing $($item.Prefix) to $($item.Remote)/$Branch"
    }
    Invoke-RepoWorkers $exports {
        param($root, $item, $branch)
        Set-Location -LiteralPath $root -ErrorAction Stop
        Invoke-RepoGit push $item.Remote "$($item.Split):refs/heads/$Branch"
    } $Branch
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
