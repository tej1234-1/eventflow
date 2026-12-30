# Local-only launcher. Does not modify Knowledge AI or cloud databases.
param([int]$Port = 8012)
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$env:NEXT_PUBLIC_API_URL = "http://127.0.0.1:$Port"
$env:NEXT_TELEMETRY_DISABLED = "1"
$env:APP_ENV = "local"
$env:DATABASE_URL = "sqlite:///./eventflow.db"
$env:ALLOWED_ORIGINS = "http://127.0.0.1:$Port"
$env:COOKIE_SECURE = "false"
$env:WORKER_ENABLED = "true"
$env:STATIC_DIR = "../frontend/out"
Push-Location "$Root\frontend"
try {
    npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
} finally { Pop-Location }
Push-Location "$Root\backend"
try {
    uv sync --locked
    if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed." }
    Write-Host "Open http://127.0.0.1:$Port after Uvicorn starts." -ForegroundColor Cyan
    uv run --locked uvicorn eventflow.main:app --host 127.0.0.1 --port $Port --workers 1
} finally { Pop-Location }
