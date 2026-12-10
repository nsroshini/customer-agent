# Deploys a public demo to Azure Container Apps (one container: API + web app + embedded
# Chroma + SQLite). Needs the Azure CLI, signed in (`az login`), and a subscription.
#
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_azure.ps1 `
#       -ResourceGroup support-demo-rg -Location centralindia -Name supportdemo `
#       -AnthropicApiKey (Read-Host -AsSecureString "Anthropic API key")
#
# What it creates (all in -ResourceGroup, deleted with `az group delete -n <rg>`):
#   - an Azure Container Registry (Basic), where the image is built (`az acr build`)
#   - a Container Apps environment (with its Log Analytics workspace)
#   - the container app: external HTTPS ingress, 0-1 replicas (scales to zero when idle)
#
# Demo data is synthetic and lives on the container's own disk: every new replica re-seeds
# it, so the demo resets after it scales to zero. Re-running the script updates the app.
# See docs/DEPLOYMENT.md ("Azure Container Apps") for the reasoning and the costs.
param(
    [Parameter(Mandatory)] [string]$ResourceGroup,
    [Parameter(Mandatory)] [string]$Name,               # 5-40 lowercase letters/digits
    [string]$Location = "centralindia",
    [ValidateSet("anthropic", "openai", "ollama")] [string]$Provider = "anthropic",
    [string]$Model = "",                                # default: the provider's default
    [securestring]$AnthropicApiKey,
    [securestring]$OpenAIApiKey,
    [securestring]$DemoPassword,                        # default: generated and printed once
    [string]$Tag = (Get-Date -Format "yyyyMMddHHmmss")
)
$ErrorActionPreference = "Stop"

function Plain([securestring]$s) {
    if ($null -eq $s) { return "" }
    [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}
function NewSecret { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 48 | ForEach-Object { [char]$_ }) }
function Az { & az @args; if ($LASTEXITCODE -ne 0) { throw "az $($args[0]) $($args[1]) failed" } }

if ($Name -notmatch '^[a-z][a-z0-9]{4,39}$') { throw "-Name: 5-40 lowercase letters and digits, starting with a letter." }
if ($Provider -eq "anthropic" -and -not $AnthropicApiKey) { throw "-AnthropicApiKey is required for -Provider anthropic." }
if ($Provider -eq "openai" -and (-not $OpenAIApiKey -or -not $Model)) { throw "-OpenAIApiKey and -Model are required for -Provider openai." }
if ($Provider -eq "ollama") {
    Write-Warning "No Ollama server runs in this deployment: answers will use rules and quoted documents only."
}

$repo = Split-Path $PSScriptRoot -Parent
$acr = "${Name}acr"
$envName = "$Name-env"
$image = "$acr.azurecr.io/support-agent:$Tag"

Write-Host "1/4 Resource group and registry"
Az group create -n $ResourceGroup -l $Location -o none
if (-not (az acr show -n $acr -g $ResourceGroup -o tsv --query name 2>$null)) {
    Az acr create -n $acr -g $ResourceGroup --sku Basic --admin-enabled false -o none
}

Write-Host "2/4 Building the image in Azure ($image)"
Az acr build -r $acr -t "support-agent:$Tag" $repo -o none

Write-Host "3/4 Container Apps environment"
if (-not (az containerapp env show -n $envName -g $ResourceGroup -o tsv --query name 2>$null)) {
    Az containerapp env create -n $envName -g $ResourceGroup -l $Location -o none
}

# Secrets: generated here unless given, stored only as Container Apps secrets.
$demoPw = Plain $DemoPassword
$printPw = $false
if (-not $demoPw) { $demoPw = NewSecret; $demoPw = $demoPw.Substring(0, 16); $printPw = $true }
$secrets = @(
    "jwt-secret=$(NewSecret)",
    "audit-hmac-key=$(NewSecret)",
    "seed-demo-password=$demoPw"
)
$envVars = @(
    "ENVIRONMENT=production",
    "JWT_SECRET_KEY=secretref:jwt-secret",
    "AUDIT_HMAC_KEY=secretref:audit-hmac-key",
    "SEED_DEMO_DATA=true",
    "SEED_DEMO_PASSWORD=secretref:seed-demo-password",
    "SERVE_FRONTEND=true",
    "CORS_ORIGINS=[]",
    "SYNC_WORKER_ENABLED=false",            # no remote helpdesk in the demo: tickets stay local
    # Container Apps' ingress is the only way into the container, so the forwarded client IP
    # it sets can be trusted (rate limits and login lockout use it). Never set * elsewhere.
    "FORWARDED_ALLOW_IPS=*",
    "LLM_PROVIDER=$Provider"
)
if ($Provider -eq "anthropic") {
    $secrets += "anthropic-api-key=$(Plain $AnthropicApiKey)"
    $envVars += "ANTHROPIC_API_KEY=secretref:anthropic-api-key"
    if ($Model) { $envVars += "ANTHROPIC_MODEL=$Model" }
}
if ($Provider -eq "openai") {
    $secrets += "openai-api-key=$(Plain $OpenAIApiKey)"
    $envVars += @("OPENAI_API_KEY=secretref:openai-api-key", "OPENAI_MODEL=$Model")
}

Write-Host "4/4 Container app"
if (az containerapp show -n $Name -g $ResourceGroup -o tsv --query name 2>$null) {
    # Existing app: new secret values first (generated ones are rotated, which signs users out).
    Az containerapp secret set -n $Name -g $ResourceGroup --secrets @secrets -o none
    Az containerapp update -n $Name -g $ResourceGroup --image $image --set-env-vars @envVars -o none
} else {
    Az containerapp create -n $Name -g $ResourceGroup --environment $envName `
        --image $image --registry-server "$acr.azurecr.io" --registry-identity system `
        --ingress external --target-port 8000 --transport auto `
        --min-replicas 0 --max-replicas 1 --cpu 1.0 --memory 2.0Gi `
        --secrets @secrets --env-vars @envVars -o none
}

$fqdn = az containerapp show -n $Name -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
Write-Host ""
Write-Host "Deployed: https://$fqdn  (first request after idle takes ~30-60 s: cold start + seeding)"
Write-Host "Demo accounts: alice@example.com, agent@example.com, admin@example.com (see docs/DEMO.md)"
if ($printPw) { Write-Host "Demo password (shown once; also stored as a Container Apps secret): $demoPw" }
Write-Host "Delete everything: az group delete -n $ResourceGroup"
