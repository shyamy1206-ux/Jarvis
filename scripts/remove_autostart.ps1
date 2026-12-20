# Removes the JARVIS Windows Startup shortcut cleanly
$ErrorActionPreference = "Stop"

$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "JARVIS.lnk"

if (Test-Path $shortcutPath) {
    Remove-Item -Path $shortcutPath -Force
    Write-Host "Removed JARVIS auto-start shortcut: $shortcutPath" -ForegroundColor Green
} else {
    Write-Host "No JARVIS auto-start shortcut found at: $shortcutPath" -ForegroundColor Yellow
}
