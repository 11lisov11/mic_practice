param(
    [string]$TestPython = ".venv-research-gpu\Scripts\python.exe",
    [string]$BenchPython = ".venv\Scripts\python.exe"
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$previous = $env:PYTHONDONTWRITEBYTECODE
try {
    $env:PYTHONDONTWRITEBYTECODE = '1'
    & $TestPython -B -m pytest -q -p no:cacheprovider --tb=short
    if ($LASTEXITCODE -ne 0) { throw 'Regression tests failed' }
    if (-not (Test-Path -LiteralPath 'artifacts/air56_start_guard_pc')) {
        & $BenchPython -B tools/prepare_air56_start_guard.py
        if ($LASTEXITCODE -ne 0) { throw 'Offline firmware build failed' }
    }
    & $BenchPython -B tools/verify_air56_start_guard.py
    if ($LASTEXITCODE -ne 0) { throw 'AIR56 startup and protection regression failed' }
    & $BenchPython -B tools/audit_air56_zero_sensitivity.py
    if ($LASTEXITCODE -ne 0) { throw 'Archived current sensitivity audit failed' }
    & $BenchPython -B tools/verify_air56_live_faults.py --recheck
    if ($LASTEXITCODE -ne 0) { throw 'Original release verification failed' }
    & $BenchPython -B tools/verify_air56_operator_hmi.py
    if ($LASTEXITCODE -ne 0) { throw 'Operator HMI verification failed' }
    & $BenchPython -B tools/verify_air56_probe_freeze.py
    if ($LASTEXITCODE -ne 0) { throw 'First-trip freeze regression failed' }
} finally {
    $env:PYTHONDONTWRITEBYTECODE = $previous
    Pop-Location
}
