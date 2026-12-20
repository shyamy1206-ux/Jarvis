<#
.SYNOPSIS
  Creates and pushes a platform-specific release tag to trigger GitHub Actions.
.EXAMPLE
  .\scripts\publish_release.ps1 -Platform windows -Version 1.0.0
  .\scripts\publish_release.ps1 -Platform android -Version 1.0.0
  .\scripts\publish_release.ps1 -Platform windows -Version 1.0.1 -DryRun
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("windows", "android")]
    [string]$Platform,

    [Parameter(Mandatory = $true)]
    [string]$Version,

    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$CleanVersion = $Version.Trim().TrimStart("v", "V")
if ($CleanVersion -notmatch "^\d+\.\d+\.\d+(-[A-Za-z0-9.\-]+)?$") {
    Write-Host "[ERROR] Invalid version '$Version'. Use semantic format like 1.0.0 or 1.2.3." -ForegroundColor Red
    exit 1
}

$Tag = "$Platform-v$CleanVersion"
Write-Host "=== Preparing release tag: $Tag ===" -ForegroundColor Cyan

# 1. Safety check: ensure no private/secret files are staged
$Staged = git diff --cached --name-only
if ($Staged) {
    $Bad = $Staged | Where-Object {
        $_ -match '(\.env$|^\.env\.(?!example$|nokey\.example$)|settings\.json$|keystore\.properties$|\.jks$|\.keystore$|\.pem$|\.key$|config\.h$|\.db$|\.sqlite)'
    }
    if ($Bad) {
        Write-Host "[ERROR] Private/secret files are staged! Unstage them first:" -ForegroundColor Red
        $Bad | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
        exit 1
    }
}

# 2. Warn if there are uncommitted changes (does not touch or push them)
$Dirty = git status --porcelain
if ($Dirty) {
    Write-Host "[WARN] Working tree has uncommitted changes. Tag '$Tag' will point to HEAD ($(git rev-parse --short HEAD))." -ForegroundColor Yellow
}

# 3. Verify tag does not already exist locally
$ExistingLocal = git tag -l $Tag
if ($ExistingLocal) {
    Write-Host "[ERROR] Tag '$Tag' already exists locally. Pick a newer version number." -ForegroundColor Red
    exit 1
}

if ($DryRun) {
    Write-Host "[DRY RUN] Would create annotated tag '$Tag' and push to origin." -ForegroundColor Cyan
    exit 0
}

# 4. Create annotated tag and push to origin
git tag -a $Tag -m "Release $Tag"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Failed to create git tag '$Tag'." -ForegroundColor Red
    exit 1
}

git push origin $Tag
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Failed to push tag '$Tag' to origin." -ForegroundColor Red
    exit 1
}

Write-Host "[OK] Pushed tag '$Tag' to origin!" -ForegroundColor Green
Write-Host "     Watch the build here: https://github.com/shyamy1206-ux/Jarvis/actions" -ForegroundColor Cyan
