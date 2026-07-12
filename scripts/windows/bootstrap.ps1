$ErrorActionPreference = "Stop"

$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$backend = Join-Path $repoRoot "backend"
$venv = Join-Path $backend ".venv"

$created = $false
if ($env:GROUNDSEEK_PYTHON) {
    & $env:GROUNDSEEK_PYTHON -c "import sys; assert sys.version_info[:2] == (3, 12)"
    if ($LASTEXITCODE -ne 0) { throw "GROUNDSEEK_PYTHON must point to Python 3.12." }
    & $env:GROUNDSEEK_PYTHON -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create the Python 3.12 virtual environment." }
    $created = $true
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $py = (Get-Command py -ErrorAction Stop).Source
    $probe = Start-Process -FilePath $py -ArgumentList @(
        "-3.12",
        "-c",
        "import sys; assert sys.version_info[:2] == (3, 12)"
    ) -NoNewWindow -PassThru -Wait
    if ($probe.ExitCode -eq 0) {
        & $py -3.12 -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "Failed to create the Python 3.12 virtual environment." }
        $created = $true
    }
}

if (-not $created -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $version = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ($LASTEXITCODE -eq 0 -and $version -eq "3.12") {
        & python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "Failed to create the Python 3.12 virtual environment." }
        $created = $true
    }
}

if (-not $created) {
    throw "Python 3.12 was not found. Install it and rerun this script."
}

$python = Join-Path $venv "Scripts\python.exe"
Push-Location $backend
try {
    & $python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }
    & $python -m pip install -e ".[test]" --constraint requirements.lock
    if ($LASTEXITCODE -ne 0) { throw "Failed to install GroundedSeek dependencies." }
    & $python -m ruff check .
    if ($LASTEXITCODE -ne 0) { throw "Ruff checks failed." }
    & $python -m pytest
    if ($LASTEXITCODE -ne 0) { throw "Tests failed." }
} finally {
    Pop-Location
}
