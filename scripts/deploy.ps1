# Manual deploy fallback for PayLink.
# Run from anywhere in PowerShell:  powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1
# Steps: keep the old image, rebuild and start, wait for /health, roll back if unhealthy.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

Write-Host "1/4 Saving the current image as paylink-app:previous"
$current = docker images -q paylink-app:latest
if ($current) {
    docker tag paylink-app:latest paylink-app:previous
} else {
    Write-Host "No paylink-app:latest image found - first deploy, nothing to roll back to."
}

Write-Host "2/4 Building and starting the stack"
docker compose up -d --build
if ($LASTEXITCODE -ne 0) {
    Write-Host "docker compose up failed - stopping. Nothing was rolled back."
    exit 1
}

Write-Host "3/4 Waiting for http://localhost:8000/health"
$healthy = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $r = Invoke-RestMethod http://localhost:8000/health -TimeoutSec 2
        if ($r.status -eq "ok") { $healthy = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}

if ($healthy) {
    Write-Host "Deploy OK - the app is healthy."
    exit 0
}

Write-Host "4/4 Health check failed - rolling back to paylink-app:previous"
$ErrorActionPreference = "Continue"
docker tag paylink-app:previous paylink-app:latest
docker compose up -d --no-build
Write-Host "Rolled back. Check 'docker compose logs app' for the cause."
exit 1
