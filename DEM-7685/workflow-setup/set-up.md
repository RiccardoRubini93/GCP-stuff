# Workflow Setup — Quick Reference

> Quick-start. Per la guida completa ai due workflow (E2E + Recovery) vedi [README.md](README.md).
> Per la documentazione operativa dettagliata vedi [WORKFLOW_FIDELITY_DEV.md](WORKFLOW_FIDELITY_DEV.md).

## 1. Deploy del workflow E2E
```powershell
gcloud workflows deploy workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --source=workflow-fidelity-e2e-dev.yaml `
  --service-account=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --project=c4m-customer-activation
```

## 2. Deploy del workflow Recovery
```powershell
gcloud workflows deploy workflow-fidelity-recovery-dev `
  --location=europe-west1 `
  --source=workflow-fidelity-recovery-dev.yaml `
  --service-account=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --project=c4m-customer-activation
```

## 3. Trigger manuale E2E
```powershell
gcloud workflows run workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --data='{\"export_date\":\"2026-05-31\"}' `
  --project=c4m-customer-activation
```

## 4. Trigger Recovery (singolo chunk)
```powershell
gcloud workflows run workflow-fidelity-recovery-dev `
  --location=europe-west1 `
  --data='{\"chunk_id\":17}' `
  --project=c4m-customer-activation
```

## 5. Scheduler giornaliero (02:00 CET)
```powershell
gcloud scheduler jobs create http fidelity-daily-export `
  --location=europe-west1 `
  --schedule="0 2 * * *" `
  --time-zone="Europe/Rome" `
  --uri="https://workflowexecutions.googleapis.com/v1/projects/c4m-customer-activation/locations/europe-west1/workflows/workflow-fidelity-e2e-dev/executions" `
  --message-body='{}' `
  --oauth-service-account-email=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com
```