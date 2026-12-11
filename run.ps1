# One-command setup and run for Windows: .\run.ps1   (add -Reset for a fresh demo store)
param([switch]$Reset, [int]$Port = 8000)
# Exit codes are checked explicitly: in PowerShell 5.1 "Stop" turns any native stderr into a fatal error.
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "Creating Python 3.12 virtualenv..."
    if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv --seed --python 3.12 .venv }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
    else { throw "Python 3.12 not found. Install it from python.org or install uv (https://docs.astral.sh/uv/)." }
    if ($LASTEXITCODE) { throw "Could not create a Python 3.12 virtualenv." }
}
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $py -r requirements.txt
} else {
    & $py -m ensurepip --upgrade
    if ($LASTEXITCODE) { throw "Could not install pip into the virtualenv." }
    & $py -m pip install -q -r requirements.txt
}
if ($LASTEXITCODE) { throw "pip install failed." }

if (-not (Test-Path "frontend\dist\index.html")) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Node.js 20+ is needed to build the frontend." }
    Write-Host "Building the frontend..."
    npm --prefix frontend ci
    if ($LASTEXITCODE) { throw "npm ci failed." }
    npm --prefix frontend run build
    if ($LASTEXITCODE) { throw "Frontend build failed." }
}

if ($Reset) { & $py -m backend.seed.seed --reset; if ($LASTEXITCODE) { throw "Reseed failed (stop any running backend first)." } }

Write-Host "`nDecisionTrace is starting at http://localhost:$Port  (Ctrl+C to stop)`n"
& $py -m uvicorn backend.api.app:app --host 127.0.0.1 --port $Port
