# Start the Ollama server in the background with low-memory settings, if not already running.
# Usage (any directory):  powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1

$ErrorActionPreference = "Stop"
$url = "http://127.0.0.1:11434/api/version"

try {
    $v = Invoke-RestMethod $url -TimeoutSec 2
    Write-Host "Ollama already running (version $($v.version))."
    exit 0
} catch { }

$exe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if (-not (Test-Path $exe)) {
    Write-Error "Ollama not found at $exe. Install it with: winget install --id Ollama.Ollama --exact"
}

# One model and one request at a time: keeps RAM/VRAM predictable on an 8 GB / 4 GB VRAM laptop.
$env:OLLAMA_MAX_LOADED_MODELS = "1"
$env:OLLAMA_NUM_PARALLEL = "1"

Start-Process -FilePath $exe -ArgumentList "serve" -WindowStyle Hidden | Out-Null

foreach ($i in 1..40) {
    try {
        $v = Invoke-RestMethod $url -TimeoutSec 1
        Write-Host "Ollama started (version $($v.version)) on 127.0.0.1:11434."
        exit 0
    } catch { Start-Sleep -Milliseconds 500 }
}
Write-Error "Ollama did not start within 20 seconds. Check %LOCALAPPDATA%\Ollama\server.log."
