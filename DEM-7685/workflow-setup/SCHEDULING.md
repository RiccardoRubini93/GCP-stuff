# Scheduling — workflow-fidelity-e2e-dev

Guida operativa per schedulare l'esecuzione giornaliera del workflow E2E tramite **Cloud Scheduler**.

> Per il deploy e il trigger manuale dei workflow vedi [README.md](README.md).
> Per la documentazione operativa completa vedi [WORKFLOW_FIDELITY_DEV.md](WORKFLOW_FIDELITY_DEV.md).

---

## 1. Architettura

```
Cloud Scheduler (cron Europe/Rome)
        │
        │ HTTP POST + OAuth token
        ▼
workflowexecutions.googleapis.com/v1/.../executions
        │
        ▼
workflow-fidelity-e2e-dev  ──►  Dataform  ──►  BQ query  ──►  loop chunk → CF
```

- Lo Scheduler invoca l'**API Workflow Executions** che crea una nuova esecuzione del workflow E2E.
- Il workflow E2E gestisce poi internamente Dataform, BQ discovery e l'invio dei chunk.
- Il workflow di **recovery** NON va schedulato: si invoca solo on-demand quando un chunk fallisce.

---

## 2. Service Account e IAM

Lo Scheduler ha bisogno di un Service Account autorizzato a invocare il workflow.
Per semplicità si usa lo **stesso** `workflow-executor-sa` già usato dal workflow.

| Principal | Risorsa | Ruolo |
|---|---|---|
| `workflow-executor-sa` (caller) | Workflow `workflow-fidelity-e2e-dev` | `roles/workflows.invoker` |
| `workflow-executor-sa` (runner) | Cloud Run CF + BQ + Dataform | già configurato (vedi WORKFLOW_FIDELITY_DEV.md) |

Concedi il ruolo `workflows.invoker`:

```powershell
gcloud workflows add-iam-policy-binding workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --member=serviceAccount:workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --role=roles/workflows.invoker `
  --project=c4m-customer-activation
```

---

## 3. Scelta dell'orario

Variabili da considerare per dimensionare la finestra:

| Componente | Tempo stimato |
|---|---|
| Dataform trigger + polling | ~10–30 min (timeout max 60 min) |
| Singolo chunk (CF: BQ read + GCS + SFTP) | ~2–5 min |
| Wait tra chunk | `wait_seconds` = 1800s (30 min) di default |

**Esempio** con N=10 chunk:
- Dataform: ~20 min
- Loop: 10 × (3 + 30) min ≈ 5,5 h
- **Totale ≈ 6 h**

**Slot consigliati:**
- `0 2 * * *` (02:00 CET) → finisce intorno alle 08:00, prima dell'orario business
- `0 1 * * *` (01:00 CET) → margine extra se Dataform è lento

> ⚠️ Se la finestra di import SFTP di SFMC è ristretta, vincola lo schedule di conseguenza.

---

## 4. Parametri da passare

Il workflow E2E accetta:

| Parametro | Default | Cosa fare in fase di scheduling |
|---|---|---|
| `export_date` | oggi (`time.format(sys.now())`) | **NON passarlo** → usa la data corrente |
| `wait_seconds` | `1800` | **NON passarlo** salvo esigenze particolari |

**Body da inviare allo Scheduler**: stringa JSON-encoded all'interno della chiave `argument`.

```json
{ "argument": "{}" }
```

> Se in futuro vuoi passare parametri specifici (es. wait più corto per backfill notturni):
> ```json
> { "argument": "{\"wait_seconds\":600}" }
> ```

> ⚠️ **Importante — non hard-codare `export_date`** nello scheduler: se passi
> `{"export_date":"2026-05-31"}` tutte le run notturne useranno per sempre quella data.
> Lascia che il workflow calcoli automaticamente la data corrente.

### Nota sul giorno di riferimento

Oggi il workflow usa **la data odierna** (`today`). Se in futuro vuoi processare la
data del **giorno precedente** (caso comune per export EOD), va modificato il
workflow stesso aggiungendo una formula come:

```yaml
- export_date: ${default(map.get(args, "export_date"), text.substring(time.format(sys.now() - 86400), 0, 10))}
```

---

## 5. Creazione dello scheduler job

### Job giornaliero (02:00 Europe/Rome)

```powershell
gcloud scheduler jobs create http fidelity-daily-export `
  --location=europe-west1 `
  --schedule="0 2 * * *" `
  --time-zone="Europe/Rome" `
  --uri="https://workflowexecutions.googleapis.com/v1/projects/c4m-customer-activation/locations/europe-west1/workflows/workflow-fidelity-e2e-dev/executions" `
  --http-method=POST `
  --headers="Content-Type=application/json" `
  --message-body='{\"argument\":\"{}\"}' `
  --oauth-service-account-email=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform `
  --project=c4m-customer-activation
```

### Campi chiave

| Campo | Valore | Note |
|---|---|---|
| `--schedule` | `0 2 * * *` | Sintassi cron standard (min ora giorno mese day-of-week) |
| `--time-zone` | `Europe/Rome` | Gestisce automaticamente CET/CEST |
| `--uri` | `https://workflowexecutions.googleapis.com/v1/projects/{PROJECT}/locations/{LOCATION}/workflows/{WORKFLOW}/executions` | Endpoint Workflow Executions API |
| `--http-method` | `POST` | Obbligatorio |
| `--message-body` | `{"argument":"{}"}` | `argument` è una **stringa** JSON-encoded |
| `--oauth-service-account-email` | `workflow-executor-sa@...` | SA che firma il token |
| `--oauth-token-scope` | `https://www.googleapis.com/auth/cloud-platform` | Default OK per Workflows |

---

## 6. Gestione del job

```powershell
# Vedi dettagli
gcloud scheduler jobs describe fidelity-daily-export --location=europe-west1

# Forza un'esecuzione immediata (test)
gcloud scheduler jobs run fidelity-daily-export --location=europe-west1

# Pausa / riprendi
gcloud scheduler jobs pause  fidelity-daily-export --location=europe-west1
gcloud scheduler jobs resume fidelity-daily-export --location=europe-west1

# Cambia orario
gcloud scheduler jobs update http fidelity-daily-export `
  --location=europe-west1 `
  --schedule="0 3 * * *"

# Cambia body (es. nuovo wait_seconds)
gcloud scheduler jobs update http fidelity-daily-export `
  --location=europe-west1 `
  --message-body='{\"argument\":\"{\\\"wait_seconds\\\":600}\"}'

# Elimina
gcloud scheduler jobs delete fidelity-daily-export --location=europe-west1
```

### Verifica esecuzioni recenti

```powershell
# Esecuzioni del workflow lanciate dallo scheduler
gcloud workflows executions list workflow-fidelity-e2e-dev `
  --location=europe-west1 `
  --limit=20

# Storico tentativi dello scheduler (success/failure/timestamp)
gcloud logging read 'resource.type="cloud_scheduler_job" AND resource.labels.job_id="fidelity-daily-export"' `
  --limit=20 `
  --format=json
```

---

## 7. Retry e gestione errori dello Scheduler

Per default Cloud Scheduler ritenta in caso di errore HTTP. Conviene **disabilitare i retry**
per evitare doppi avvii: il workflow va già monitorato e il recovery va fatto manualmente
con il workflow dedicato.

```powershell
gcloud scheduler jobs update http fidelity-daily-export `
  --location=europe-west1 `
  --max-retry-attempts=0
```

Motivazione:
- Una run E2E dura ~6h. Un retry automatico potrebbe sovrapporsi alla run originale.
- La CF è idempotente sui chunk, ma il trigger Dataform NO: un retry farebbe partire un altro `workflowInvocation`.
- Meglio: scheduler fa **1 tentativo**, se fallisce si interviene manualmente
  (run completa con `gcloud workflows run` o singoli chunk con il workflow di recovery).

---

## 8. Monitoring e alerting

### Notifica fallimenti workflow → email/Slack

Crea un sink Cloud Logging che intercetta le esecuzioni `FAILED` e invia a Pub/Sub
o a una Cloud Function di notifica:

```powershell
gcloud logging sinks create fidelity-e2e-failures `
  pubsub.googleapis.com/projects/c4m-customer-activation/topics/workflow-alerts `
  --log-filter='resource.type="workflows.googleapis.com/Workflow"
    AND resource.labels.workflow_id="workflow-fidelity-e2e-dev"
    AND severity>=ERROR'
```

### Alert su mancata esecuzione

Crea un **Cloud Monitoring uptime/log-based metric** che conti le execution riuscite
e generi un alert se per 24h non ce n'è nessuna SUCCEEDED.

---

## 9. Promozione in produzione

Quando il workflow viene promosso in PROD:

1. Deploy del workflow con nome `workflow-fidelity-e2e-prod` puntando alla CF prod
2. Crea uno scheduler analogo:
   ```powershell
   gcloud scheduler jobs create http fidelity-daily-export-prod `
     --location=europe-west1 `
     --schedule="0 2 * * *" `
     --time-zone="Europe/Rome" `
     --uri="https://workflowexecutions.googleapis.com/v1/projects/c4m-customer-activation/locations/europe-west1/workflows/workflow-fidelity-e2e-prod/executions" `
     --http-method=POST `
     --headers="Content-Type=application/json" `
     --message-body='{\"argument\":\"{}\"}' `
     --oauth-service-account-email=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
     --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform
   ```
3. Lo scheduler **dev** può restare attivo (DRY_RUN=true → nessun impatto su SFMC).

---

## 10. Checklist pre-attivazione

- [ ] Workflow `workflow-fidelity-e2e-dev` deployato e testato manualmente (`gcloud workflows run ...`)
- [ ] `workflow-executor-sa` ha `roles/workflows.invoker` sul workflow
- [ ] `workflow-executor-sa` ha `roles/dataform.editor` sul repo Dataform
- [ ] La CF è raggiungibile e risponde correttamente in dry-run
- [ ] Verificato che il body `{"argument":"{}"}` produca un'esecuzione valida con i default
- [ ] `--max-retry-attempts=0` impostato sullo scheduler
- [ ] Log sink / alerting configurato per intercettare FAILED
