# Free public demo link: the local stack plus a Cloudflare quick tunnel
# (https://<random>.trycloudflare.com; no account, no card). Same as run_local.ps1 -Public.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_public_demo.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start_public_demo.ps1 -Stop
param([switch]$Stop)
if ($Stop) { & "$PSScriptRoot\run_local.ps1" -Stop } else { & "$PSScriptRoot\run_local.ps1" -Public }
