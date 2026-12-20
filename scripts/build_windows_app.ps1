<#
.SYNOPSIS
  One-command Windows packaging pipeline for JARVIS Desktop.
.DESCRIPTION
  1. Activates .venv
  2. Verifies PyInstaller is installed
  3. Ensures pc_agent\assets\jarvis.ico exists
  4. Runs: python -m PyInstaller --noconfirm jarvis.spec
  5. Audits dist\Jarvis\ to verify no .env, settings.json, *.db, or firmware leaked
  6. Creates portable archive release\Jarvis-Portable-<Version>.zip
  7. Compiles installer\jarvis_setup.iss via ISCC.exe if Inno Setup 6 is installed
#>
param(
    [string]$Version = "1.0.0",
    [switch]$SkipInstaller,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

Write-Host "=== JARVIS Windows Build Pipeline (v$Version) ===" -ForegroundColor Cyan

# 1. Activate .venv
$VenvActivate = Join-Path $ProjectRoot ".venv\Scripts\Activate.ps1"
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvActivate) -or -not (Test-Path $VenvPython)) {
    Write-Host "[ERROR] Virtual environment not found at .venv\" -ForegroundColor Red
    Write-Host "Create it with: python -m venv .venv ; .\.venv\Scripts\Activate.ps1 ; pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}
. $VenvActivate
Write-Host "[OK] Activated .venv ($VenvPython)" -ForegroundColor Green

# 2. Verify PyInstaller is installed
& $VenvPython -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] PyInstaller is not installed in .venv." -ForegroundColor Red
    Write-Host "Install it with: .\.venv\Scripts\pip.exe install pyinstaller" -ForegroundColor Yellow
    exit 1
}
$PyInstallerVer = (& $VenvPython -m PyInstaller --version).Trim()
Write-Host "[OK] PyInstaller $PyInstallerVer detected" -ForegroundColor Green

# 3. Ensure app icon exists
$IconPath = Join-Path $ProjectRoot "pc_agent\assets\jarvis.ico"
if (-not (Test-Path $IconPath)) {
    Write-Host "[ICON] Generating pc_agent\assets\jarvis.ico..." -ForegroundColor Cyan
    & $VenvPython (Join-Path $ProjectRoot "scripts\generate_icon.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Failed to generate jarvis.ico." -ForegroundColor Red
        exit 1
    }
}

# 4. Prepare clean build/dist/release directories
$BuildDir = Join-Path $ProjectRoot "build"
$DistAppDir = Join-Path $ProjectRoot "dist\Jarvis"
$ReleaseDir = Join-Path $ProjectRoot "release"
if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
if (Test-Path $DistAppDir) { Remove-Item -Recurse -Force $DistAppDir }
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

# 5. Build Jarvis.exe (--onedir + --windowed) via jarvis.spec
Write-Host "[BUILD] Running python -m PyInstaller --noconfirm jarvis.spec ..." -ForegroundColor Cyan
& $VenvPython -m PyInstaller --noconfirm (Join-Path $ProjectRoot "jarvis.spec")
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] PyInstaller build failed (exit code $LASTEXITCODE)." -ForegroundColor Red
    exit 1
}

$ExePath = Join-Path $DistAppDir "Jarvis.exe"
if (-not (Test-Path $ExePath)) {
    Write-Host "[ERROR] Expected executable not found at $ExePath" -ForegroundColor Red
    exit 1
}
Write-Host "[OK] Built $ExePath" -ForegroundColor Green

# 6. Security audit: verify zero secrets, DB files, or excluded trees leaked into dist\Jarvis\
Write-Host "[AUDIT] Checking dist\Jarvis\ for leaked secrets or dev files..." -ForegroundColor Cyan
$Leaks = @()
$DistItems = Get-ChildItem -Path $DistAppDir -Recurse -File -Force
foreach ($item in $DistItems) {
    $rel = $item.FullName.Substring($DistAppDir.Length).TrimStart('\', '/')
    $nameLower = $item.Name.ToLowerInvariant()
    $relLower = $rel.Replace('\', '/').ToLowerInvariant()

    if ($nameLower -eq ".env" -or ($nameLower.StartsWith(".env.") -and $nameLower -ne ".env.example")) {
        $Leaks += $rel
    } elseif ($nameLower -eq "settings.json" -or $nameLower -eq "eval_cases.json") {
        $Leaks += $rel
    } elseif ($nameLower.EndsWith(".db") -or $nameLower.EndsWith(".db-shm") -or $nameLower.EndsWith(".db-wal") -or $nameLower.EndsWith(".sqlite")) {
        $Leaks += $rel
    } elseif ($nameLower.EndsWith(".keystore") -or $nameLower.EndsWith(".jks")) {
        $Leaks += $rel
    } elseif ($relLower -match "(^|/)(android_agent|wristband_firmware|radar_node_firmware|tests)(/|$)") {
        $Leaks += $rel
    }
}

if ($Leaks.Count -gt 0) {
    Write-Host "[ERROR] Security audit FAILED! Forbidden files found in dist\Jarvis\:" -ForegroundColor Red
    foreach ($leak in $Leaks) {
        Write-Host "  - $leak" -ForegroundColor Red
    }
    exit 1
}
Write-Host "[OK] Leak audit passed ($($DistItems.Count) files checked; 0 forbidden files)." -ForegroundColor Green

# 7. Create portable ZIP archive
if (-not $SkipZip) {
    $ZipPath = Join-Path $ReleaseDir "Jarvis-Portable-$Version.zip"
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
    Write-Host "[ZIP] Creating portable package: $ZipPath ..." -ForegroundColor Cyan
    Compress-Archive -Path $DistAppDir -DestinationPath $ZipPath -Force
    Write-Host "[OK] Created $ZipPath" -ForegroundColor Green
}

# 8. Compile Inno Setup installer (if Inno Setup 6 is installed)
if (-not $SkipInstaller) {
    $IsccPath = $null
    $Cmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($Cmd) {
        $IsccPath = $Cmd.Source
    } else {
        $Candidates = @(
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe",
            (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
        )
        foreach ($candidate in $Candidates) {
            if ($candidate -and (Test-Path $candidate)) {
                $IsccPath = $candidate
                break
            }
        }
    }

    if ($IsccPath) {
        $IssPath = Join-Path $ProjectRoot "installer\jarvis_setup.iss"
        Write-Host "[INSTALLER] Compiling $IssPath with $IsccPath ..." -ForegroundColor Cyan
        & $IsccPath "/DMyAppVersion=$Version" $IssPath
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] Inno Setup compilation failed (exit code $LASTEXITCODE)." -ForegroundColor Red
            exit 1
        }
        $SetupExe = Join-Path $ReleaseDir "Jarvis-Setup-$Version.exe"
        Write-Host "[OK] Created installer: $SetupExe" -ForegroundColor Green
    } else {
        Write-Host "[WARN] Inno Setup 6 (ISCC.exe) not found; skipping installer compilation." -ForegroundColor Yellow
        Write-Host "       Install it with: winget install JRSoftware.InnoSetup" -ForegroundColor Yellow
        Write-Host "       Then re-run: .\scripts\build_windows_app.ps1" -ForegroundColor Yellow
    }
}

Write-Host "=== Build Complete ===" -ForegroundColor Cyan
Write-Host "  App folder : $DistAppDir"
if (-not $SkipZip) {
    Write-Host "  Portable   : $(Join-Path $ReleaseDir "Jarvis-Portable-$Version.zip")"
}
$FinalSetup = Join-Path $ReleaseDir "Jarvis-Setup-$Version.exe"
if (Test-Path $FinalSetup) {
    Write-Host "  Installer  : $FinalSetup"
}
