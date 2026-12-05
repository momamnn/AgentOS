# Create or update the named conda environment for this project.
#
# Usage (from any directory):
#   powershell -ExecutionPolicy Bypass -File scripts/dev/setup-conda-env.ps1
#
# Defaults:
# - environment name: purchase-os
# - Python: 3.11
# - dependencies: code/backend/requirements.lock, then code/backend[dev]

param(
    [string]$EnvName = "purchase-os"
)

$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$backend = Join-Path $root "code\backend"
$requirements = Join-Path $backend "requirements.lock"

$conda = $env:CONDA_EXE
if (-not $conda -or -not (Test-Path -LiteralPath $conda)) {
    $candidates = @(
        "C:\ProgramData\Anaconda3\Scripts\conda.exe",
        (Join-Path $env:USERPROFILE "anaconda3\Scripts\conda.exe"),
        (Join-Path $env:USERPROFILE "miniconda3\Scripts\conda.exe")
    )
    $conda = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $conda) {
    $command = Get-Command conda -ErrorAction SilentlyContinue
    if ($command) { $conda = $command.Source }
}
if (-not $conda) {
    throw "conda not found. Install Anaconda/Miniconda or point CONDA_EXE to conda.exe."
}

Write-Host "conda: $conda"
Write-Host "env:   $EnvName"

$envList = (& $conda env list) -join "`n"
if ($envList -notmatch "(?m)^\s*$([regex]::Escape($EnvName))\s") {
    Write-Host "Creating conda environment $EnvName (Python 3.11) ..."
    & $conda create -n $EnvName python=3.11 pip -y
} else {
    Write-Host "Environment already exists; skipping create."
}

Write-Host "Installing requirements.lock ..."
& $conda run --no-capture-output -n $EnvName python -m pip install -r $requirements

Write-Host "Installing code/backend[dev] ..."
& $conda run --no-capture-output -n $EnvName python -m pip install -e "${backend}[dev]"

Write-Host ""
Write-Host "Done. Activate the environment with:"
Write-Host "  conda activate $EnvName"
Write-Host "Verify with:"
Write-Host '  python -c "import purchase_os; print(purchase_os.__version__)"'
