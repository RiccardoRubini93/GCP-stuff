# Workflow Setup — Fidelity Export

Questa cartella contiene i **due Cloud Workflows** che orchestrano l'export giornaliero
dei KPI fedeltà da BigQuery verso SFTP (Salesforce Marketing Cloud).

| File | Workflow GCP | Scopo |
|---|---|---|
| [workflow-fidelity-e2e-dev.yaml](workflow-fidelity-e2e-dev.yaml) | `workflow-fidelity-e2e-dev` | Flusso end-to-end giornaliero: Dataform → query chunk BQ → invio sequenziale di tutti i chunk |
| [workflow-fidelity-recovery-dev.yaml](workflow-fidelity-recovery-dev.yaml) | `workflow-fidelity-recovery-dev` | Re-invio di un singolo chunk fallito (no Dataform, no BQ query) |

Altra documentazione:
- [WORKFLOW_FIDELITY_DEV.md](WORKFLOW_FIDELITY_DEV.md) — documentazione operativa dettagliata (architettura, parametri, edge case, IAM)
- [SCHEDULING.md](SCHEDULING.md) — guida completa alla schedulazione del workflow E2E con Cloud Scheduler
- [set-up.md](set-up.md) — quick reference comandi

---

## 1. Workflow E2E — `workflow-fidelity-e2e-dev`

### Flusso

```
init → log_init
  ↓
Dataform: trigger workflowInvocation → poll fino a SUCCEEDED
  ↓
BQ: SELECT DISTINCT chunk_id WHERE last_update_date = export_date
  ↓
loop su tutti i chunk:
   ├─ HTTP POST → cf-bq-to-sftp-fidelity-dev { chunk_id }
   └─ sleep(wait_seconds) tra un chunk e il successivo (skip ultimo)
  ↓
done
```

### Parametri di invocazione

| Parametro | Tipo | Default | Descrizione |
|---|---|---|---|
| `export_date` | `string` `YYYY-MM-DD` | oggi | Data di riferimento per il filtro BQ |
| `wait_seconds` | `int` | `1800` | Attesa fra un chunk e il successivo |

### Deploy

```powershell
cd workflow-setup
gcloud workflows deploy workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --source=workflow-fidelity-e2e-dev.yaml `
  --service-account=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --project=c4m-customer-activation
```

### Trigger manuale

```powershell
# Run giornaliero (data odierna, 30 min di attesa)
gcloud workflows run workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --data='{}' `
  --project=c4m-customer-activation

# Run per una data specifica
gcloud workflows run workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --data='{\"export_date\":\"2026-05-31\"}' `
  --project=c4m-customer-activation

# Test rapido con attesa breve
gcloud workflows run workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --data='{\"export_date\":\"2026-05-31\",\"wait_seconds\":10}' `
  --project=c4m-customer-activation
```

### Trigger schedulato (Cloud Scheduler)

```powershell
gcloud scheduler jobs create http fidelity-daily-export `
  --location=europe-west1 `
  --schedule="0 2 * * *" `
  --time-zone="Europe/Rome" `
  --uri="https://workflowexecutions.googleapis.com/v1/projects/c4m-customer-activation/locations/europe-west1/workflows/workflow-fidelity-e2e-dev/executions" `
  --message-body='{}' `
  --oauth-service-account-email=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com
```

---

## 2. Workflow Recovery — `workflow-fidelity-recovery-dev`

Pensato per **re-inviare un singolo chunk** quando una run E2E si è interrotta a metà.

- **NON** esegue Dataform (i dati sono già in BQ dalla run originale)
- **NON** interroga BigQuery per scoprire i chunk
- Assume che il `chunk_id` da rieseguire sia già noto (dai log dell'E2E o dalla
  tabella di audit `cf_fidelity_kpi_export_run`)
- La Cloud Function applica l'idempotency check: se il chunk è già stato
  esportato con successo, viene saltato e restituito HTTP 200

### Parametri di invocazione

| Parametro | Tipo | Obbligatorio | Descrizione |
|---|---|---|---|
| `chunk_id` | `int` | ✅ | ID del chunk da rieseguire |

> Se `chunk_id` non è fornito, il workflow fallisce immediatamente con `400`.

### Deploy

```powershell
cd workflow-setup
gcloud workflows deploy workflow-fidelity-recovery-dev `
  --location=europe-west1 `
  --source=workflow-fidelity-recovery-dev.yaml `
  --service-account=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --project=c4m-customer-activation
```

### Trigger manuale

```powershell
# Recovery di un singolo chunk (es. chunk_id=17)
gcloud workflows run workflow-fidelity-recovery-dev `
  --location=europe-west1 `
  --data='{\"chunk_id\":17}' `
  --project=c4m-customer-activation
```

---

## 3. Quando usare quale workflow

| Situazione | Workflow da usare |
|---|---|
| Run giornaliera automatica (scheduler) | E2E |
| Re-run completo per una data passata | E2E con `export_date` |
| Un singolo chunk è fallito a metà run | Recovery con `chunk_id` |
| Più chunk falliti (es. 3 su 10) | Più invocazioni separate del Recovery, una per `chunk_id` |
| Il Dataform è già stato eseguito e voglio solo rifare l'export | Recovery in loop per ciascun chunk (più sicuro che ri-triggerare il Dataform) |

---

## 4. Configurazione Dataform (E2E)

Il blocco `DATAFORM TRIGGER` del workflow E2E richiede questi valori in `init_dataform_vars`:

```yaml
- dataform_location: "europe-west1"
- dataform_repo: "NOME_TUO_REPOSITORY_DATAFORM"   # ← da personalizzare
- dataform_poll_interval: 30
- dataform_timeout: 3600
```

E il blocco `invocationConfig` filtra per tag:

```yaml
invocationConfig:
  includedTags:
    - "fidelity_export"    # ← assicurarsi che le action Dataform abbiano questo tag
```

Per eseguire **tutto il repo** rimuovere `invocationConfig`.

### IAM aggiuntivo richiesto per Dataform

Il service account del workflow deve avere il ruolo
**`roles/dataform.editor`** sul repository Dataform.

```powershell
gcloud projects add-iam-policy-binding c4m-customer-activation `
  --member=serviceAccount:workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --role=roles/dataform.editor
```

---

## 5. Cloud Function correlata

Entrambi i workflow invocano la stessa Cloud Function:

- **Nome:** `cf-bq-to-sftp-fidelity-dev`
- **URL:** `https://europe-west1-c4m-customer-activation.cloudfunctions.net/cf-bq-to-sftp-fidelity-dev`
- **Codice:** [../cf-bq-to-sftp-fidelity/](../cf-bq-to-sftp-fidelity/)
- **Deploy:** `cd ../cf-bq-to-sftp-fidelity ; .\deploy.ps1`

---

## 6. Monitoraggio

```powershell
# Lista esecuzioni recenti E2E
gcloud workflows executions list workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --limit=10

# Lista esecuzioni recenti Recovery
gcloud workflows executions list workflow-fidelity-recovery-dev `
  --location=europe-west1 `
  --limit=10

# Dettaglio di una specifica esecuzione
gcloud workflows executions describe EXECUTION_ID `
  --workflow=workflow-fidelity-e2e-dev `
  --location=europe-west1
```

I log strutturati delle singole step sono visibili in **Cloud Logging** filtrando per
`resource.type="workflows.googleapis.com/Workflow"`.
