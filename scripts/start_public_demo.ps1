# Free public demo: runs the Docker stack on this machine and opens a Cloudflare quick tunnel,
# which gives a public https://<random>.trycloudflare.com link. No account, no card, no cost.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_public_demo.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start_public_demo.ps1 -Stop
#
# The link works while this machine is on and the stack runs; it changes on every start.
# Anyone with the link and a demo password can use the assistant, so share the password only
# with the people you want to try it. Data is synthetic (docs/DEMO.md).
# If Ollama runs on this machine, the demo uses it (and its GPU); otherwise the CPU-only
# Ollama container is used.
param([switch]$Stop)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if ($Stop) {
    docker compose --profile tunnel down
    Write-Host "Stopped. The public link no longer works."
    exit 0
}

# .env must hold the two secrets the app needs (values are never printed).
if (-not (Test-Path .env)) { throw "Create .env first: copy .env.example .env, then set JWT_SECRET_KEY and SEED_DEMO_PASSWORD." }
$envText = Get-Content .env -Raw
foreach ($key in "JWT_SECRET_KEY", "SEED_DEMO_PASSWORD") {
    if ($envText -notmatch "(?m)^$key=\S{12,}") { throw "$key is missing or too short in .env." }
}

# Use the host's Ollama (GPU) when it is running; the compose default is the CPU container.
try {
    Invoke-RestMethod -TimeoutSec 3 http://127.0.0.1:11434/api/version | Out-Null
    $env:COMPOSE_OLLAMA_URL = "http://host.docker.internal:11434"
    Write-Host "Using the Ollama on this machine (GPU if available)."
    $services = @("app", "tunnel")
} catch {
    Remove-Item Env:COMPOSE_OLLAMA_URL -ErrorAction SilentlyContinue
    Write-Host "No Ollama on this machine: using the CPU-only Ollama container (slower)."
    $services = @("app", "ollama", "ollama-pull", "tunnel")
}

docker compose --profile tunnel up -d --build @services
if ($LASTEXITCODE -ne 0) { throw "docker compose failed." }

Write-Host "Waiting for the public link (the app migrates, seeds and indexes on first start)..."
$url = $null
for ($i = 0; $i -lt 90 -and -not $url; $i++) {
    Start-Sleep -Seconds 2
    $logs = docker compose --profile tunnel logs tunnel 2>&1 | Out-String
    $m = [regex]::Match($logs, "https://[a-z0-9-]+\.trycloudflare\.com")
    if ($m.Success) { $url = $m.Value }
}
if (-not $url) { throw "No tunnel link yet. Check: docker compose --profile tunnel logs tunnel" }

Write-Host ""
Write-Host "Public demo: $url"
Write-Host "Sign in with a demo account (docs/DEMO.md) and the SEED_DEMO_PASSWORD from .env."
Write-Host "Stop:        powershell -ExecutionPolicy Bypass -File scripts\start_public_demo.ps1 -Stop"
