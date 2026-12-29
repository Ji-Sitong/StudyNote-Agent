$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (!(Test-Path .venv\Scripts\python.exe)) {
    python -m venv .venv
    if ($LASTEXITCODE) {throw "Python 3.11 is required"}
}
& .\.venv\Scripts\python.exe -m pip install -r requirements-windows.lock
if ($LASTEXITCODE) {throw "Package installation failed"}
& .\.venv\Scripts\python.exe -m pip check
if ($LASTEXITCODE) {throw "Package validation failed"}
