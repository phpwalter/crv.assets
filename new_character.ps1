<#
  new_character.ps1 - import new character portraits from each show's characters\_inbox

  Runs:  uv run tools/character_portraits.py
  Files go in shows\<genre>\<show>\characters\_inbox\, named after the character
  ("David Harding.png"); the character must already exist in the database for that show.

  Right-click > Run with PowerShell, or from a prompt:
      .\new_character.ps1                      import, commit, rebuild
      .\new_character.ps1 --dry-run            preview only: nothing imported, committed or rebuilt
      .\new_character.ps1 --show counterspy    one show only (works with --dry-run too)

  After a real import it
    1. commits the new portrait files on a new branch (portraits-characters-<date>) made from
       origin/main, pushes it, and merges it into the branch you are on. Nothing else in your
       working folder is staged or committed;
    2. rebuilds the pages of each show that got a portrait (its character pages and Characters
       page, where the show has them).
  The crv.api server must be running (http://localhost:8081): the portraits go in through it.
#>

$ErrorActionPreference = 'Stop'

# --- settings ------------------------------------------------------------------------------
$Assets = $PSScriptRoot
$Gen    = Join-Path (Split-Path $Assets -Parent) 'crv.gen'
$Node   = 'L:\etc\node.js'
$Api    = 'http://localhost:8081'
$Scope  = 'shows'
# --------------------------------------------------------------------------------------------

$DryRun = $args -contains '--dry-run'

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }

function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $local = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (Test-Path $local) { return $local }
    throw 'uv was not found (looked on PATH and in %USERPROFILE%\.local\bin).'
}

function Test-Api {
    try { (Invoke-RestMethod "$Api/v1/health" -TimeoutSec 5).data.status -eq 'ok' } catch { $false }
}

function Get-Changed([string]$scope) {
    # Paths under $scope that are new, changed or deleted in the working folder (ignored files excluded).
    $lines = git -C $Assets status --porcelain=v1 -uall -- $scope
    foreach ($l in $lines) { if ($l.Length -gt 3) { $l.Substring(3).Trim('"') } }
}

function Commit-Branch([string[]]$paths, [string]$branch, [string]$message) {
    # Build the commit in a temporary index on top of origin/main, so the working folder and your
    # own index are never touched, then push it and merge it into the current branch.
    git -C $Assets fetch -q origin main
    if ($LASTEXITCODE) { throw 'git fetch failed.' }
    $tmp = Join-Path $env:TEMP "crv-index-$PID"
    $env:GIT_INDEX_FILE = $tmp
    try {
        git -C $Assets read-tree origin/main
        git -C $Assets add -- .gitattributes          # keep the LFS rules these files need
        foreach ($p in $paths) {
            if (Test-Path (Join-Path $Assets $p)) { git -C $Assets add -- $p }
            else { git -C $Assets update-index --force-remove -- $p }
        }
        $tree = git -C $Assets write-tree
    } finally {
        Remove-Item Env:\GIT_INDEX_FILE
        Remove-Item $tmp -ErrorAction SilentlyContinue
    }
    $commit = git -C $Assets commit-tree $tree -p origin/main -m $message
    git -C $Assets branch $branch $commit
    git -C $Assets push -q -u origin $branch
    if ($LASTEXITCODE) { Say "  push failed; the branch $branch exists locally" 'Yellow' }

    # Merge it into the current branch. Git will not write over files on disk that differ from the
    # current branch, so each file is moved aside and the branch's committed copy put back (or a
    # removed file brought back) for the merge; afterwards every file is checked against the copy
    # set aside, and anything that does not match goes back exactly as it was.
    $aside = Join-Path $env:TEMP "crv-aside-$PID"
    $moved = @(); $gone = @()
    foreach ($p in $paths) {
        $src = Join-Path $Assets $p
        if (Test-Path $src) {
            $dst = Join-Path $aside $p
            New-Item -ItemType Directory -Force -Path (Split-Path $dst -Parent) | Out-Null
            Move-Item $src $dst
            $moved += $p
        } else { $gone += $p }
        if (git -C $Assets ls-files -- $p) { git -C $Assets checkout -q HEAD -- $p }
    }
    # -X theirs: where both sides added or changed the same file (a card already on this branch),
    # take the branch's copy, which is exactly what is on disk. A merge that still fails is undone,
    # so the folder is never left half-merged.
    git -C $Assets merge -q --no-edit -X theirs $branch
    $ok = ($LASTEXITCODE -eq 0)
    if (-not $ok) { git -C $Assets merge --abort 2>$null }
    foreach ($p in $moved) {
        $here = Join-Path $Assets $p; $kept = Join-Path $aside $p
        if (-not $ok -or -not (Test-Path $here) -or (Get-FileHash $here).Hash -ne (Get-FileHash $kept).Hash) {
            New-Item -ItemType Directory -Force -Path (Split-Path $here -Parent) | Out-Null
            Move-Item -Force $kept $here
            $ok = $false
        }
    }
    foreach ($p in $gone) {   # removed files stay removed, merged or not
        $here = Join-Path $Assets $p
        if (Test-Path $here) { Remove-Item -Force $here }
    }
    if ($ok) { Remove-Item -Recurse -Force $aside -ErrorAction SilentlyContinue }
    else { Say "  The merge into your branch did not complete; your files are back where they were. Merge $branch yourself." 'Yellow' }
    return $ok
}

function Rebuild([string[]]$cliArgs) {
    $old = $env:Path
    $env:Path = "$Node;$env:Path"
    Push-Location $Gen
    try { & node src\cli.js @cliArgs } finally { Pop-Location; $env:Path = $old }
    if ($LASTEXITCODE) { throw "crv.gen $($cliArgs[0]) failed." }
}

try {
    Set-Location $Assets
    Say "Character portraits  ($(if ($DryRun) { 'dry run' } else { 'import' }))" 'Cyan'
    $uv = Find-Uv
    if (-not (Test-Api)) {
        throw "The crv.api server is not answering at $Api. Start it, then run this again."
    }

    $before = @(Get-Changed $Scope)
    & $uv run tools/character_portraits.py @args
    if ($LASTEXITCODE) { throw 'character_portraits.py reported an error (see above).' }
    if ($DryRun) { return }

    # Only the portrait files themselves (shows/<genre>/<show>/characters/<file>).
    $changed = @(Get-Changed $Scope | Where-Object { $_ -notin $before -and $_ -match '^shows/[^/]+/[^/]+/characters/[^/]+$' })
    if (-not $changed.Count) { Say "`nNothing new was imported." 'Yellow'; return }

    # Commit
    $branch = 'portraits-characters-' + (Get-Date -Format 'yyyyMMdd-HHmm')
    Say "`nCommitting $($changed.Count) file(s) on $branch" 'Cyan'
    $merged = Commit-Branch $changed $branch "Character portraits from each show's characters/_inbox"
    Say "  Pull request: https://github.com/phpwalter/crv.assets/pull/new/$branch"

    # Rebuild each show that got a portrait (the folder name is the show's slug).
    $shows = @($changed | ForEach-Object { ($_ -split '/')[2] } | Sort-Object -Unique)
    Say "`nRebuilding: $($shows -join ', ')" 'Cyan'
    Rebuild (@('shows') + $shows)
    Say "`nDone." 'Green'
}
catch {
    Say "`n$($_.Exception.Message)" 'Red'
}
finally {
    Write-Host ''
    Read-Host 'Press Enter to close'
}
