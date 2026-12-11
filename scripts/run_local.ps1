# One command to run the whole stack locally with Docker, for free.
#
#   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1            # http://localhost:8000
#   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1 -Public    # plus a public link
#   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1 -Stop
#
# First run: creates .env from .env.example and fills in random secrets (JWT_SECRET_KEY,
# SEED_DEMO_PASSWORD) if they are blank. Existing values are never changed.
# If Ollama already runs on this machine, the app uses it (and its GPU); otherwise the
# CPU-only Ollama container is started and pulls the model on first run.
# -Public adds a Cloudflare quick tunnel: a https://<random>.trycloudflare.com link, no account,
# no card. Anyone with the link and the demo password can use the assistant, so share both
# only with the people you invite. Data is synthetic (docs/DEMO.md).
param([switch]$Public, [switch]$Stop)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if ($Stop) {
    docker compose --profile tunnel down
    Write-Host "Stopped."
    exit 0
}

function New-Secret([int]$bytes) {
    $b = New-Object byte[] $bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return ([Convert]::ToBase64String($b)).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

# 1. .env with the two required secrets (blank ones are filled, set ones are kept).
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example." }
$lines = [System.Collections.Generic.List[string]](Get-Content .env)
$newPassword = $null
foreach ($key in "JWT_SECRET_KEY", "SEED_DEMO_PASSWORD") {
    $idx = -1
    for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^$key=") { $idx = $i } }
    $current = if ($idx -ge 0) { $lines[$idx].Substring($key.Length + 1).Trim() } else { "" }
    if ($current.Length -ge 12) { continue }
    $value = if ($key -eq "JWT_SECRET_KEY") { New-Secret 48 } else { New-Secret 12 }
    if ($key -eq "SEED_DEMO_PASSWORD") { $newPassword = $value }
    if ($idx -ge 0) { $lines[$idx] = "$key=$value" } else { $lines.Add("$key=$value") }
    Write-Host "Generated $key in .env."
}
[System.IO.File]::WriteAllLines((Join-Path (Get-Location) ".env"), $lines)

# 2. Use the host's Ollama (GPU) when it is running; otherwise the CPU container.
$services = @("app")
try {
    Invoke-RestMethod -TimeoutSec 3 http://127.0.0.1:11434/api/version | Out-Null
    $env:COMPOSE_OLLAMA_URL = "http://host.docker.internal:11434"
    Write-Host "Using the Ollama on this machine (GPU if available)."
} catch {
    Remove-Item Env:COMPOSE_OLLAMA_URL -ErrorAction SilentlyContinue
    Write-Host "No Ollama on this machine: starting the CPU-only Ollama container (slower; the model downloads on first run)."
    $services += @("ollama", "ollama-pull")
}
if ($Public) { $services += "tunnel" }

# 3. Build and start.
$since = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")   # only read tunnel logs from this start
docker compose --profile tunnel up -d --build @services
if ($LASTEXITCODE -ne 0) {
    # A rebuild needs Docker Hub for the base images. If that is unreachable (offline, or
    # Docker has only just started) but an image was built before, start with that one.
    docker image inspect support-agent:latest *> $null
    if ($LASTEXITCODE -ne 0) { throw "docker compose failed. Is Docker Desktop running, and is the internet reachable for the first build?" }
    Write-Host "Rebuild failed (registry unreachable?); starting with the image built earlier."
    docker compose --profile tunnel up -d --no-build @services
    if ($LASTEXITCODE -ne 0) { throw "docker compose failed. Is Docker Desktop running?" }
}

Write-Host "Waiting for the app (the first start migrates, seeds and indexes the documents)..."
$ready = $false
for ($i = 0; $i -lt 150 -and -not $ready; $i++) {
    try { $ready = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://127.0.0.1:8000/api/health).StatusCode -eq 200 } catch { Start-Sleep -Seconds 2 }
}
if (-not $ready) { throw "The app did not become healthy. Check: docker compose logs app" }

$url = $null
if ($Public) {
    for ($i = 0; $i -lt 60 -and -not $url; $i++) {
        # New link printed since this start; after ~20 s with none, the tunnel was already
        # running (not restarted), so its last printed link is still the live one.
        $logArgs = if ($i -lt 10) { @("--since", $since) } else { @() }
        $logs = docker compose --profile tunnel logs @logArgs tunnel 2>&1 | Out-String
        $m = [regex]::Matches($logs, "https://[a-z0-9-]+\.trycloudflare\.com") | Select-Object -Last 1
        if ($m) { $url = $m.Value } else { Start-Sleep -Seconds 2 }
    }
    if (-not $url) { throw "No tunnel link yet. Check: docker compose --profile tunnel logs tunnel" }
}

Write-Host ""
Write-Host "Local:  http://localhost:8000"
if ($url) { Write-Host "Public: $url   (works while this machine and the stack are running)" }
Write-Host "Sign in as alice@example.com (customer), agent@example.com (support agent) or admin@example.com (admin)."
if ($newPassword) { Write-Host "Demo password (also in .env as SEED_DEMO_PASSWORD): $newPassword" }
else { Write-Host "Demo password: SEED_DEMO_PASSWORD in .env" }
Write-Host "Stop:   powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1 -Stop"
Start-Process "http://localhost:8000"
