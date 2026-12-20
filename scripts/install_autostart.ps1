# Adds a silent Windows Startup shortcut for JARVIS Tray App (uses pythonw.exe — no console window)
param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

$pythonw = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    throw "pythonw.exe not found at '$pythonw'. Create the .venv first."
}

$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "JARVIS.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m pc_agent.tray_app"
$shortcut.WorkingDirectory = $ProjectDir
$shortcut.WindowStyle = 7
$shortcut.Description = "JARVIS Multilingual Cross-Device AI Assistant"
$shortcut.Save()

Write-Host "Installed JARVIS auto-start shortcut at: $shortcutPath" -ForegroundColor Green
