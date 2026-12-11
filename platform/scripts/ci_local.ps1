param(
    [switch]$SkipE2E
)

$ErrorActionPreference = "Stop"
$platform = Split-Path -Parent $PSScriptRoot
Set-Location $platform

Write-Host "== pytest =="
python -m pytest -q

Write-Host "== JavaScript syntax =="
if (Get-Command node -ErrorAction SilentlyContinue) {
    node --check static/v2/app.js
} else {
    Write-Host "node not found; skipped JavaScript syntax check"
}

Write-Host "== CI workflow YAML =="
python -c "import yaml; yaml.safe_load(open('../.github/workflows/ci.yml', encoding='utf-8')); print('ci yaml ok')"

if (-not $SkipE2E) {
    Write-Host "== browser E2E =="
    python scripts/e2e_ui_smoke.py
} else {
    Write-Host "E2E skipped"
}

if ($env:PLATFORM_POSTGRES_URL) {
    Write-Host "== PostgreSQL rehearsal =="
    python scripts/postgres_rehearsal.py
} else {
    Write-Host "PLATFORM_POSTGRES_URL not set; PostgreSQL rehearsal skipped"
}

Write-Host "Local CI finished"
