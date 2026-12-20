<#
.SYNOPSIS
  Builds the standalone installable JARVIS Android APK (debug + optional signed release).
.DESCRIPTION
  1. Auto-detects JAVA_HOME (Android Studio JBR fallback) and ANDROID_HOME / ANDROID_SDK_ROOT.
  2. Builds app-debug.apk via .\gradlew.bat assembleDebug.
  3. If android_agent\keystore.properties exists, also builds signed app-release.apk
     via .\gradlew.bat assembleRelease.
  4. Copies the finished APK into release\Jarvis-Android-<Version>.apk.
#>
param(
    [string]$Version = "1.0.0",
    [switch]$DebugOnly
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$AndroidDir = Join-Path $ProjectRoot "android_agent"
$ReleaseDir = Join-Path $ProjectRoot "release"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

Write-Host "=== JARVIS Android APK Build (v$Version) ===" -ForegroundColor Cyan

# 1. Configure JAVA_HOME — prefer JDK 17/21 (Gradle 8.10.2 is incompatible with JDK 25+)
if (-not $env:JAVA_HOME -or -not (Test-Path (Join-Path $env:JAVA_HOME "bin\java.exe"))) {
    $Candidates = @(
        (Join-Path $env:USERPROFILE ".jdks\jbr-17.0.14"),
        "C:\Program Files\Android\Android Studio\jbr"
    )
    $SelectedJava = $null
    foreach ($dir in $Candidates) {
        if ($dir -and (Test-Path (Join-Path $dir "bin\java.exe"))) {
            $SelectedJava = $dir
            break
        }
    }
    if (-not $SelectedJava -and (Test-Path (Join-Path $env:USERPROFILE ".jdks"))) {
        $Jdk17 = Get-ChildItem (Join-Path $env:USERPROFILE ".jdks") -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match "17|21" -and (Test-Path (Join-Path $_.FullName "bin\java.exe")) } |
            Select-Object -First 1
        if ($Jdk17) { $SelectedJava = $Jdk17.FullName }
    }
    if ($SelectedJava) {
        $env:JAVA_HOME = $SelectedJava
        $env:PATH = (Join-Path $SelectedJava "bin") + ";" + $env:PATH
        Write-Host "[OK] Using JAVA_HOME: $env:JAVA_HOME" -ForegroundColor Green
    } else {
        Write-Host "[WARN] JAVA_HOME not set; relying on system java in PATH." -ForegroundColor Yellow
    }
} else {
    Write-Host "[OK] Using JAVA_HOME: $env:JAVA_HOME" -ForegroundColor Green
}

# 2. Configure Android SDK location
$DefaultSdk = Join-Path $env:LOCALAPPDATA "Android\Sdk"
if (-not $env:ANDROID_HOME -and (Test-Path $DefaultSdk)) {
    $env:ANDROID_HOME = $DefaultSdk
}
if (-not $env:ANDROID_SDK_ROOT -and $env:ANDROID_HOME) {
    $env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
}
if (-not $env:ANDROID_HOME -or -not (Test-Path $env:ANDROID_HOME)) {
    Write-Host "[ERROR] Android SDK not found. Install Android Studio or set ANDROID_HOME." -ForegroundColor Red
    exit 1
}
Write-Host "[OK] Using ANDROID_HOME: $env:ANDROID_HOME" -ForegroundColor Green

$Gradlew = Join-Path $AndroidDir "gradlew.bat"
if (-not (Test-Path $Gradlew)) {
    Write-Host "[ERROR] Gradle wrapper not found at $Gradlew" -ForegroundColor Red
    exit 1
}

Push-Location $AndroidDir
try {
    # 3. Always build instant-install debug APK
    Write-Host "[BUILD] Running .\gradlew.bat assembleDebug ..." -ForegroundColor Cyan
    & $Gradlew assembleDebug
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Debug APK build failed (exit code $LASTEXITCODE)." -ForegroundColor Red
        exit 1
    }
    $DebugApk = Join-Path $AndroidDir "app\build\outputs\apk\debug\app-debug.apk"
    if (-not (Test-Path $DebugApk)) {
        Write-Host "[ERROR] Expected debug APK not found at $DebugApk" -ForegroundColor Red
        exit 1
    }
    Write-Host "[OK] Built debug APK: $DebugApk" -ForegroundColor Green

    # 4. Build signed release APK when keystore.properties is present
    $KeystoreProps = Join-Path $AndroidDir "keystore.properties"
    $OutputApk = $DebugApk
    $BuildKind = "debug"

    if (-not $DebugOnly -and (Test-Path $KeystoreProps)) {
        Write-Host "[BUILD] keystore.properties found — running .\gradlew.bat assembleRelease ..." -ForegroundColor Cyan
        & $Gradlew assembleRelease
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] Release APK build failed (exit code $LASTEXITCODE)." -ForegroundColor Red
            exit 1
        }
        $ReleaseApk = Join-Path $AndroidDir "app\build\outputs\apk\release\app-release.apk"
        if (-not (Test-Path $ReleaseApk)) {
            Write-Host "[ERROR] Expected release APK not found at $ReleaseApk" -ForegroundColor Red
            exit 1
        }
        $OutputApk = $ReleaseApk
        $BuildKind = "signed release"
        Write-Host "[OK] Built signed release APK: $ReleaseApk" -ForegroundColor Green
    } else {
        Write-Host "[INFO] android_agent\keystore.properties not found; packaging instant-install debug APK." -ForegroundColor Yellow
        Write-Host "       Copy android_agent\keystore.properties.example to keystore.properties for a signed release build." -ForegroundColor Yellow
    }

    # 5. Copy finished APK to release\Jarvis-Android-<Version>.apk
    $DestApk = Join-Path $ReleaseDir "Jarvis-Android-$Version.apk"
    Copy-Item -Path $OutputApk -Destination $DestApk -Force

    Write-Host "=== Build Complete ===" -ForegroundColor Cyan
    Write-Host "  Artifact ($BuildKind) : $DestApk"
    $SizeMb = [Math]::Round((Get-Item $DestApk).Length / 1MB, 2)
    Write-Host "  Size                   : $SizeMb MB"
} finally {
    Pop-Location
}
