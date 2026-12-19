[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$NoPull,
    [switch]$NoInstall
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

if (-not $NoPull) {
    Write-Host "[update] git pull --ff-only"
    & git -C $root pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw "git pull failed (exit $LASTEXITCODE)" }
}

if (-not $NoInstall) {
    Write-Host "[update] editable install of $root"
    & $Python -m pip install -e $root --no-deps --quiet
    if ($LASTEXITCODE -ne 0) { throw "pip install -e failed (exit $LASTEXITCODE)" }
}

$version = (& $Python -m latexpdfrebuild --version) -join ""
if ($LASTEXITCODE -ne 0) { throw "latexpdfrebuild --version failed" }
Write-Host "[update] latexpdfrebuild version: $version"

# Make the global DSH skill a link to this checkout's skill/ directory, so
# editing skill/SKILL.md in the repository is immediately the installed skill.
$skillSource = Join-Path $root "skill"
$skillLink = Join-Path $env:USERPROFILE ".dsh\skills\latexpdfrebuild"
$skillsParent = Split-Path $skillLink -Parent
New-Item -ItemType Directory -Force -Path $skillsParent | Out-Null

$needJunction = $true
if (Test-Path -LiteralPath $skillLink) {
    $item = Get-Item -LiteralPath $skillLink -Force
    $isLink = $item.LinkType -in @("Junction", "SymbolicLink")
    if ($isLink) {
        $target = $item.Target
        if ($target -is [array]) { $target = $target[0] }
        if ($target -and ([IO.Path]::GetFullPath($target) -ieq [IO.Path]::GetFullPath($skillSource))) {
            $needJunction = $false
            Write-Host "[update] skill already linked: $skillLink -> $skillSource"
        }
        else {
            throw "skill link exists but points elsewhere: $target"
        }
    }
    else {
        # The first install was a copy. Keep it outside the skills directory
        # (so DSH doesn't see a duplicate skill) and replace it with a junction.
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $backupDir = Join-Path $env:USERPROFILE ".dsh\skill-backups"
        New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
        $backup = Join-Path $backupDir ("latexpdfrebuild-" + $stamp)
        Move-Item -LiteralPath $skillLink -Destination $backup
        Write-Host "[update] old skill copy moved to: $backup"
    }
}

if ($needJunction) {
    try {
        New-Item -ItemType Junction -Path $skillLink -Target $skillSource | Out-Null
    }
    catch {
        # Fallback for hosts where the PowerShell provider cannot create a junction.
        & cmd /c mklink /J "$skillLink" "$skillSource" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not create skill junction at $skillLink" }
    }
    Write-Host "[update] skill junction created: $skillLink -> $skillSource"
}

$linked = Get-Item -LiteralPath $skillLink -Force
if (-not ($linked.LinkType -in @("Junction", "SymbolicLink"))) {
    throw "skill path is not a link after update: $skillLink"
}
if (-not (Test-Path -LiteralPath (Join-Path $skillLink "SKILL.md"))) {
    throw "SKILL.md is not reachable through the junction: $skillLink"
}
Write-Host "[update] OK"
Write-Host "[update] If the DSH Host plugin is installed, reload it by calling plugin_manager set_plugin on the latexpdfrebuild row with enabled:true (or restart DSH)."
