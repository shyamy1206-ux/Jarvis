$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$env:PROMPTFOO_PYTHON = "$PSScriptRoot\..\.venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $env:PROMPTFOO_PYTHON)) {
    throw "Jarvis .venv Python was not found at $env:PROMPTFOO_PYTHON"
}

npx promptfoo@latest eval -c promptfooconfig.yaml --no-cache
$PromptfooExitCode = $LASTEXITCODE

Write-Host ""
if ($PromptfooExitCode -ne 0) {
    Write-Host "Promptfoo failed with exit code $PromptfooExitCode." -ForegroundColor Red
    Write-Host "Tip: run 'npx promptfoo@latest view' to open the visual scorecard." -ForegroundColor Cyan
    exit $PromptfooExitCode
}

Write-Host "Promptfoo finished. Run 'npx promptfoo@latest view' to open the visual scorecard." -ForegroundColor Cyan

