param(
    [switch]$SkipE2E
)

$ErrorActionPreference = "Stop"
$platform = Split-Path -Parent $PSScriptRoot
Set-Location $platform

Write-Host "== pytest =="
python -m pytest -q
if ($LASTEXITCODE) { exit $LASTEXITCODE }

Write-Host "== JavaScript syntax =="
if (Get-Command node -ErrorAction SilentlyContinue) {
    node --check static/v2/app.js
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
} else {
    Write-Host "node not found; skipped JavaScript syntax check"
}

Write-Host "== CI workflow YAML =="
python -c "import yaml; yaml.safe_load(open('../.github/workflows/ci.yml', encoding='utf-8')); print('ci yaml ok')"
if ($LASTEXITCODE) { exit $LASTEXITCODE }

if (-not $SkipE2E) {
    Write-Host "== browser E2E =="
    foreach ($scriptFile in @('e2e_ui_smoke.py', 'e2e_spectroscopy.py', 'e2e_design.py', 'e2e_field.py',
                              'e2e_field_review.py', 'e2e_studies.py', 'e2e_rabi_archive.py', 'e2e_retirement.py')) {
        python -X utf8 "scripts/$scriptFile"
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    }
} else {
    Write-Host "E2E skipped"
}

if ($env:PLATFORM_POSTGRES_URL) {
    Write-Host "== PostgreSQL rehearsal =="
    python scripts/postgres_rehearsal.py
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
} else {
    Write-Host "PLATFORM_POSTGRES_URL not set; PostgreSQL rehearsal skipped"
}

Write-Host "Local CI finished"
