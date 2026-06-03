# 1. Deploy del workflow
gcloud workflows deploy workflow-fidelity \
  --location=europe-west1 \
  --source=workflow-fidelity.yaml \
  --service-account=YOUR_SA@c4m-customer-activation.iam.gserviceaccount.com \
  --project=c4m-customer-activation

# 2. Test manuale per una data specifica
gcloud workflows run workflow-fidelity \
  --location=europe-west1 \
  --data='{"export_date": "2024-01-15"}' \
  --project=c4m-customer-activation

# 3. Scheduler giornaliero (es. ogni giorno alle 02:00 CET)
gcloud scheduler jobs create http fidelity-daily-export \
  --location=europe-west1 \
  --schedule="0 2 * * *" \
  --time-zone="Europe/Rome" \
  --uri="https://workflowexecutions.googleapis.com/v1/projects/c4m-customer-activation/locations/europe-west1/workflows/workflow-fidelity/executions" \
  --message-body='{}' \
  --oauth-service-account-email=YOUR_SA@c4m-customer-activation.iam.gserviceaccount.com