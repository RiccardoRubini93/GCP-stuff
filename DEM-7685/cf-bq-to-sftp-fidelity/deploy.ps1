# deploy.ps1
# Deploys the cf-bq-to-sftp-fidelity Cloud Function Gen 2 to GCP.
#
# Sensitive variables (SFTP_USER, SFTP_PASSWORD) are read from Secret Manager
# at deploy time and injected as env vars — they never appear in source code or
# in env_vars.yaml.
#
# Usage:
#   .\deploy.ps1                          # deploy with env_vars.yaml (default)
#   .\deploy.ps1 -EnvFile env_vars.prod.yaml
#
# Prerequisites:
#   - gcloud CLI authenticated  (gcloud auth login)
#   - Project set               (gcloud config set project c4m-customer-activation)
#   - Secrets already created in Secret Manager:
#       cf-fidelity-sftp-user
#       cf-fidelity-sftp-password

param(
    [string]$EnvFile = "env_vars.yaml",
    [string]$Project = "c4m-customer-activation",
    [string]$Region  = "europe-west1",
    [string]$FunctionName = "cf-bq-to-sftp-fidelity-dev"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "Deploying '$FunctionName' to $Project ($Region) using '$EnvFile' ..."

gcloud functions deploy $FunctionName `
    --gen2 `
    --project         $Project `
    --region          $Region `
    --runtime         python312 `
    --trigger-http `
    --no-allow-unauthenticated `
    --entry-point     export_fidelity_kpi `
    --source          . `
    --env-vars-file   $EnvFile `
    --set-secrets     "SFTP_USER=cf-fidelity-sftp-user:latest,SFTP_PASSWORD=cf-fidelity-sftp-password:latest" `
    --memory          4096Mi `
    --timeout         3600s

if ($LASTEXITCODE -ne 0) {
    Write-Error "Deploy failed (exit code $LASTEXITCODE)"
    exit 1
}

Write-Host "Deploy complete."
