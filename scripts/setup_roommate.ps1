# Lightweight one-click teammate setup (NO Ollama, NO heavy AI models, NO API keys)
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectDir

$VenvDir = Join-Path $ProjectDir ".venv_teammate"
if (-not (Test-Path $VenvDir)) {
    Write-Host "Creating lightweight Python environment..." -ForegroundColor Cyan
    python -m venv $VenvDir
}

$PipExe = Join-Path $VenvDir "Scripts\pip.exe"
$PythonExe = Join-Path $VenvDir "Scripts\python.exe"
$PythonWExe = Join-Path $VenvDir "Scripts\pythonw.exe"

Write-Host "Installing lightweight teammate dependencies..." -ForegroundColor Cyan
& $PipExe install --quiet --upgrade pip
& $PipExe install --quiet httpx websockets zeroconf pydantic pydantic-settings python-dotenv pystray Pillow

# Dedicated safe shared folder for project files
$SharedDir = Join-Path $ProjectDir "ProjectFiles"
New-Item -ItemType Directory -Force -Path $SharedDir | Out-Null

# Write minimal teammate .env if not already present
$EnvPath = Join-Path $ProjectDir ".env"
if (-not (Test-Path $EnvPath)) {
    @"
JARVIS_SHARED_DIR=$SharedDir
JARVIS_PC_DEVICE_ID=$env:COMPUTERNAME
"@ | Set-Content -Path $EnvPath -Encoding UTF8
}

Write-Host "Searching for JARVIS Host on your Wi-Fi..." -ForegroundColor Cyan
& $PythonExe -c "from pc_agent.discovery import discover_jarvis_hosts; hosts = discover_jarvis_hosts(timeout_seconds=3.0); print('Found:', hosts if hosts else 'None yet — Host can start JARVIS and you can retry.')"

Write-Host "Launching JARVIS teammate tray icon (ready to click Join Project)..." -ForegroundColor Green
Start-Process -FilePath $PythonWExe -ArgumentList "-m pc_agent.tray_app --teammate" -WorkingDirectory $ProjectDir
