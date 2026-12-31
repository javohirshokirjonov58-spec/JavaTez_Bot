# One-command launcher for JavaTez_Bot in standalone local mode (no Docker required)
Set-Location $PSScriptRoot
if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Error "Virtual environment (.venv) not found. Run: python -m venv .venv && .\.venv\Scripts\pip install -r requirements-dev.txt"
    exit 1
}
Write-Host "Starting JavaTez_Bot (@javatezbot) in standalone mode..." -ForegroundColor Green
& ".\.venv\Scripts\python.exe" -m app.standalone
