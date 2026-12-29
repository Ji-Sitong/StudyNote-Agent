$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (!$env:AGENT_TOKENS) {
    $buf=New-Object byte[] 12
    $rng=[Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf)
    $rng.Dispose()
    $env:AGENT_TOKENS=[Convert]::ToBase64String($buf)
    Write-Host "Offline demo ready at http://127.0.0.1:8765/demo/ after startup. Set AGENT_TOKENS explicitly for personal access."
}
& .\.venv\Scripts\python.exe -m uvicorn services.agent.api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log
