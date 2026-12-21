[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('status','sync')][string]$Action,
    [ValidateSet('all','TermGrid','aiChat','ai-system-tray','daemon')][string]$Component = 'all',
    [string]$Branch = 'dtu/sync'
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-RepoGit {
    $output = & git @args
    if ($LASTEXITCODE -ne 0) { throw "git $args failed ($LASTEXITCODE)." }
    $output
}

function Test-Ancestor($Older, $Newer) {
    & git merge-base --is-ancestor $Older $Newer
    if ($LASTEXITCODE -gt 1) { throw 'Cannot compare component histories.' }
    return ($LASTEXITCODE -eq 0)
}

function Get-SyncPlan($head) {
    foreach ($prefix in 'TermGrid','aiChat','ai-system-tray','daemon') {
        if ($Component -ne 'all' -and $Component -ne $prefix) { continue }
        $remote = $prefix.ToLowerInvariant()
        Write-Host "Checking $prefix..."
        Invoke-RepoGit remote get-url $remote | Out-Null
        Invoke-RepoGit fetch --quiet --no-tags $remote refs/heads/main
        $tip = Invoke-RepoGit rev-parse FETCH_HEAD
        $split = Invoke-RepoGit subtree split --quiet "--prefix=$prefix" $head
        $state = if ((Invoke-RepoGit rev-parse "$tip^{tree}") -eq (Invoke-RepoGit rev-parse "${head}:$prefix")) {
            'In sync'
        } elseif (Test-Ancestor $tip $split) { 'Outgoing' }
        elseif (Test-Ancestor $split $tip) { 'Incoming' }
        else { 'Diverged' }
        Write-Host ("{0,-16} {1,-10} DTU {2}  child main {3}" -f $prefix,$state,$split.Substring(0,8),$tip.Substring(0,8))
        [pscustomobject]@{Prefix=$prefix; Remote=$remote; Tip=$tip; Split=$split; State=$state}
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
        Invoke-RepoGit push $item.Remote "$($item.Split):refs/heads/$Branch"
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
