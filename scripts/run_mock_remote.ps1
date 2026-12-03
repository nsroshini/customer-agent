# Starts the MOCK remote services (carrier tracking + helpdesk) on http://127.0.0.1:8100.
# Development and demos only. Stop it (Ctrl+C) to simulate "no network": the app keeps working
# from stored data and queues new tickets until the mock is back.
#
# Fault injection while it runs:
#   Invoke-RestMethod -Method Post http://127.0.0.1:8100/_control -ContentType application/json -Body '{"mode":"down"}'
#   modes: ok | down (503 everywhere) | error (500 on business endpoints) | slow (5 s delay)
param([int]$Port = 8100)

$backend = Join-Path $PSScriptRoot "..\backend"
Push-Location $backend
try {
    & .\.venv\Scripts\python.exe -m uvicorn mock_remote.app:app --host 127.0.0.1 --port $Port
} finally {
    Pop-Location
}
