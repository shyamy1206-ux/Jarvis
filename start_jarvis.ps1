<#
.SYNOPSIS
  Unified launcher for JARVIS (Brain server + Dashboard + PC voice client).
.DESCRIPTION
  1. Activates .venv
  2. Verifies .env exists (and checks Ollama when in Zero-Key mode)
  3. Starts the FastAPI Brain server and waits for /health
  4. Opens http://127.0.0.1:<port>/dashboard in your default browser
  5. Launches the PC voice client cleanly (stops Brain server on exit if started here)
#>
param(
    [switch]$NoBrowser,
    [switch]$ServerOnly,
    [switch]$TextMode
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

Write-Host "=== JARVIS Launcher ===" -ForegroundColor Cyan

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

# 2. Verify .env exists
$EnvPath = Join-Path $ProjectRoot ".env"
if (-not (Test-Path $EnvPath)) {
    Write-Host "[ERROR] Missing .env file in $ProjectRoot" -ForegroundColor Red
    Write-Host "Copy .env.example to .env and configure Zero-Key (OLLAMA_MODEL) or Cloud (GEMINI_API_KEY + SARVAM_API_KEY)." -ForegroundColor Yellow
    exit 1
}

# Parse .env without printing secrets
$EnvMap = @{}
foreach ($line in Get-Content $EnvPath) {
    if ($line -match '^\s*([A-Za-z0-9_]+)\s*=(.*)$') {
        $key = $matches[1].Trim()
        $val = $matches[2].Trim().Trim('"').Trim("'")
        $EnvMap[$key] = $val
    }
}

$ServerHost = if ($EnvMap["SERVER_HOST"]) { $EnvMap["SERVER_HOST"] } else { "0.0.0.0" }
$ServerPort = if ($EnvMap["SERVER_PORT"]) { $EnvMap["SERVER_PORT"] } elseif ($EnvMap["JARVIS_PORT"]) { $EnvMap["JARVIS_PORT"] } else { "8000" }
$GeminiKey = $EnvMap["GEMINI_API_KEY"]
$SarvamKey = $EnvMap["SARVAM_API_KEY"]
$OllamaUrl = if ($EnvMap["OLLAMA_BASE_URL"]) { $EnvMap["OLLAMA_BASE_URL"].TrimEnd("/") } else { "http://127.0.0.1:11434" }
$OllamaModel = if ($EnvMap["OLLAMA_MODEL"]) { $EnvMap["OLLAMA_MODEL"] } else { "qwen2.5:7b" }
$SharedDir = if ($EnvMap["JARVIS_SHARED_DIR"]) { $EnvMap["JARVIS_SHARED_DIR"] } else { "data/shared" }

# Ensure shared & log directories exist
New-Item -ItemType Directory -Force -Path $SharedDir | Out-Null
$LogDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Check Zero-Key mode -> verify Ollama reachability
if (-not $GeminiKey) {
    Write-Host "[MODE] Zero-Key Local Mode detected (GEMINI_API_KEY is empty)." -ForegroundColor Cyan
    try {
        $TagsResp = Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -Method Get -TimeoutSec 3
        $Models = @($TagsResp.models | ForEach-Object { $_.name })
        $HasModel = ($Models | Where-Object { $_ -eq $OllamaModel -or $_ -like "$OllamaModel*" }).Count -gt 0
        if ($HasModel) {
            Write-Host "[OK] Ollama reachable at $OllamaUrl with model '$OllamaModel'." -ForegroundColor Green
        } else {
            Write-Host "[WARN] Ollama is reachable at $OllamaUrl, but model '$OllamaModel' is not pulled yet." -ForegroundColor Yellow
            Write-Host "       Run: ollama pull $OllamaModel" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "[WARN] Ollama is NOT reachable at $OllamaUrl." -ForegroundColor Yellow
        Write-Host "       Start Ollama and pull '$OllamaModel' (ollama pull $OllamaModel), or set GEMINI_API_KEY in .env." -ForegroundColor Yellow
    }
} else {
    Write-Host "[MODE] Cloud Mode detected (GEMINI_API_KEY is set)." -ForegroundColor Cyan
    if (-not $SarvamKey) {
        Write-Host "[WARN] SARVAM_API_KEY is empty; voice STT/TTS will use local Zero-Key fallback (faster-whisper + edge-tts)." -ForegroundColor Yellow
    }
}

# 3. Start FastAPI Brain server (reuse if already healthy on the target port)
$HealthUrl = "http://127.0.0.1:$ServerPort/health"
$DashboardUrl = "http://127.0.0.1:$ServerPort/dashboard"
$BrainProc = $null
$PcAgentProc = $null
$AlreadyRunning = $false

try {
    $null = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
    $AlreadyRunning = $true
    Write-Host "[OK] JARVIS Brain is already running at $HealthUrl" -ForegroundColor Green
} catch {
    $OutLog = Join-Path $LogDir "brain_server.log"
    $ErrLog = Join-Path $LogDir "brain_server.err.log"
    Write-Host "[START] Launching FastAPI Brain server on http://127.0.0.1:$ServerPort ..." -ForegroundColor Cyan
    $BrainProc = Start-Process -FilePath $VenvPython `
        -ArgumentList @("-m", "uvicorn", "brain.server:app", "--host", $ServerHost, "--port", $ServerPort) `
        -WorkingDirectory $ProjectRoot `
        -RedirectStandardOutput $OutLog `
        -RedirectStandardError $ErrLog `
        -PassThru `
        -WindowStyle Hidden

    $Ready = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if ($BrainProc.HasExited) {
            Write-Host "[ERROR] Brain server exited early (code $($BrainProc.ExitCode)). Check $ErrLog" -ForegroundColor Red
            exit 1
        }
        try {
            $null = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
            $Ready = $true
            break
        } catch {
            # keep waiting
        }
    }

    if (-not $Ready) {
        Write-Host "[ERROR] Brain server did not become healthy within 20 seconds. Check $ErrLog" -ForegroundColor Red
        if ($BrainProc -and -not $BrainProc.HasExited) {
            Stop-Process -Id $BrainProc.Id -Force -ErrorAction SilentlyContinue
        }
        exit 1
    }
    Write-Host "[OK] Brain server is healthy (PID $($BrainProc.Id)). Logs: logs\brain_server.log" -ForegroundColor Green
}

try {
    # 3b. Auto-start local PC Agent worker against the healthy Brain server
    if (-not $ServerOnly) {
        $AgentOutLog = Join-Path $LogDir "pc_agent.log"
        $AgentErrLog = Join-Path $LogDir "pc_agent.err.log"
        $env:JARVIS_BRAIN_WS_URL = "ws://127.0.0.1:$ServerPort/ws/agent"
        $env:JARVIS_BRAIN_HTTP_URL = "http://127.0.0.1:$ServerPort"
        $env:JARVIS_PC_DEVICE_ID = "pc"
        Write-Host "[START] Launching local PC Agent worker..." -ForegroundColor Cyan
        $PcAgentProc = Start-Process -FilePath $VenvPython `
            -ArgumentList @("-m", "pc_agent.client") `
            -WorkingDirectory $ProjectRoot `
            -RedirectStandardOutput $AgentOutLog `
            -RedirectStandardError $AgentErrLog `
            -PassThru `
            -WindowStyle Hidden
        Write-Host "[OK] Local PC Agent started (PID $($PcAgentProc.Id)). Logs: logs\pc_agent.log" -ForegroundColor Green
    }

    # 4. Open Dashboard in browser
    if (-not $NoBrowser) {
        Write-Host "[OPEN] Opening dashboard: $DashboardUrl" -ForegroundColor Cyan
        Start-Process $DashboardUrl | Out-Null
    }

    if ($ServerOnly) {
        Write-Host "[RUNNING] Server-only mode. Press Enter to stop Brain server..." -ForegroundColor Green
        [void][System.Console]::ReadLine()
        exit 0
    }

    # 5. Launch PC voice client cleanly
    Write-Host "[START] Launching PC voice client..." -ForegroundColor Cyan
    $HasAudio = $false
    & $VenvPython -c "import sounddevice, numpy" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $HasAudio = $true
    }

    if ($TextMode) {
        $CmdText = Read-Host "Enter command for JARVIS"
        if ($CmdText) {
            & $VenvPython -m pc_agent.mic_client --text $CmdText --no-audio
        }
    } elseif ($HasAudio) {
        Write-Host "Tip: Press Enter/Space to talk, or Ctrl+C to exit." -ForegroundColor Gray
        & $VenvPython -m pc_agent.mic_client
    } else {
        Write-Host "[WARN] Optional mic packages 'sounddevice' and 'numpy' are not installed in .venv." -ForegroundColor Yellow
        Write-Host "       Install them with: pip install sounddevice numpy" -ForegroundColor Yellow
        Write-Host "       Launching interactive text prompt instead (type 'exit' to quit)." -ForegroundColor Cyan
        while ($true) {
            $CmdText = Read-Host "JARVIS>"
            if (-not $CmdText -or $CmdText.Trim().ToLower() -in @("exit", "quit", "q")) {
                break
            }
            & $VenvPython -m pc_agent.mic_client --text $CmdText --no-audio
        }
    }
} finally {
    if ($PcAgentProc -and -not $PcAgentProc.HasExited) {
        Write-Host "[STOP] Stopping local PC Agent (PID $($PcAgentProc.Id))..." -ForegroundColor Cyan
        Stop-Process -Id $PcAgentProc.Id -Force -ErrorAction SilentlyContinue
    }
    if (-not $AlreadyRunning -and $BrainProc -and -not $BrainProc.HasExited) {
        Write-Host "[STOP] Stopping JARVIS Brain server (PID $($BrainProc.Id))..." -ForegroundColor Cyan
        Stop-Process -Id $BrainProc.Id -Force -ErrorAction SilentlyContinue
    }
}
