# create_bq_tables.ps1
# Creates the two export-log tables in c4m-customer-activation:dev
#
# Prerequisites:
#   - gcloud / bq CLI installed and authenticated
#   - Run from the cf-bq-to-sftp-fidelity directory
#
# Usage:
#   .\create_bq_tables.ps1

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Project = "c4m-customer-activation"
$Dataset = "dev"
$SchemaDir = "$PSScriptRoot\schema"

# ── 1. cf_fidelity_kpi_export_run ────────────────────────────────────────────
Write-Host "Creating table: $Project`:$Dataset.cf_fidelity_kpi_export_run ..."

bq mk `
    --table `
    --time_partitioning_field export_date `
    --time_partitioning_type  DAY `
    --clustering_fields       brand,status `
    --description             "One row per export invocation. Used for idempotency checks and run-level observability." `
    "${Project}:${Dataset}.cf_fidelity_kpi_export_run" `
    "$SchemaDir\cf_fidelity_kpi_export_run.json"

if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to create cf_fidelity_kpi_export_run (exit code $LASTEXITCODE)"
    exit 1
}

Write-Host "OK: cf_fidelity_kpi_export_run created."

# ── 2. cf_fidelity_kpi_export_detail ─────────────────────────────────────────
Write-Host "Creating table: $Project`:$Dataset.cf_fidelity_kpi_export_detail ..."

bq mk `
    --table `
    --time_partitioning_field export_date `
    --time_partitioning_type  DAY `
    --clustering_fields       run_id `
    --description             "One row per exported record. Linked to cf_fidelity_kpi_export_run via run_id." `
    "${Project}:${Dataset}.cf_fidelity_kpi_export_detail" `
    "$SchemaDir\cf_fidelity_kpi_export_detail.json"

if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to create cf_fidelity_kpi_export_detail (exit code $LASTEXITCODE)"
    exit 1
}

Write-Host "OK: cf_fidelity_kpi_export_detail created."
Write-Host ""
Write-Host "Done. Both tables are ready in $Project`:$Dataset."
