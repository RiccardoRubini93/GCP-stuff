# workflow-fidelity-dev — Documentazione operativa

**Revisione attuale:** `000007-d8d`  
**Regione:** `europe-west1`  
**Progetto GCP:** `c4m-customer-activation`  
**Service Account:** `workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com`

---

## Panoramica

Il workflow orchestra l'esportazione giornaliera dei KPI fedeltà da BigQuery verso SFTP (Salesforce Marketing Cloud). L'esportazione avviene **chunk per chunk**: ogni chunk corrisponde a un sottoinsieme di clienti pre-partizionato nella tabella sorgente tramite la colonna `chunk_id`.

Il workflow invoca la Cloud Function `cf-bq-to-sftp-fidelity-dev` una volta per ogni chunk, passando il `chunk_id` nel payload HTTP. Tra un chunk e il successivo viene inserita un'attesa configurabile (default 30 min) per rispettare i limiti di rate del server SFTP.

---

## Architettura

```
Cloud Scheduler (opz.)
        │
        ▼
workflow-fidelity-dev  (Cloud Workflows)
        │
        ├─ BQ: SELECT DISTINCT chunk_id WHERE last_update_date = export_date
        │
        ├─ [LOOP] per ogni chunk_id:
        │       │
        │       ├─ HTTP POST → cf-bq-to-sftp-fidelity-dev  { chunk_id: N }
        │       │       │
        │       │       ├─ Activation freshness gate (BQ)
        │       │       ├─ Idempotency check (BQ audit table)
        │       │       ├─ Lettura dati chunk da BQ
        │       │       ├─ Backup CSV su GCS  gs://c4m-activation-demand-7685/
        │       │       ├─ Upload CSV su SFTP  ftp.s7.exacttarget.com
        │       │       └─ Log audit su BQ (cf_fidelity_kpi_export_run)
        │       │
        │       └─ sys.sleep(wait_seconds)  ← saltato dopo l'ultimo chunk
        │
        └─ return "Completato N/N chunk per YYYY-MM-DD - IDs [...]"
```

---

## Tabelle BQ coinvolte

| Ruolo | Tabella |
|---|---|
| Sorgente dati | `c4m-customer-activation.demand_7685_public.public___customer_fidelity_subscription_kpi_7685_v2` (dev) |
| Sorgente dati | `c4m-customer-activation.demand_7685_public.public___customer_fidelity_subscription_kpi_7685` (prod) |
| Discovery chunk | stessa tabella sorgente — `SELECT DISTINCT chunk_id` |
| Audit run | `c4m-customer-activation.dev.cf_fidelity_kpi_export_run` |

---

## Parametri di invocazione

| Parametro | Tipo | Default | Descrizione |
|---|---|---|---|
| `export_date` | `string` `YYYY-MM-DD` | oggi | Data di riferimento per filtrare i chunk in BQ (`DATE(last_update_date) = export_date`) |
| `wait_seconds` | `int` | `1800` (30 min) | Secondi di attesa tra un chunk e il successivo |
| `only_chunk_id` | `int` | `null` | Se valorizzato: modalità recovery — viene esportato solo quel chunk, saltando la BQ discovery |

### Esempi di invocazione

```powershell
# Run normale - tutti i chunk di oggi, 30 min di attesa
gcloud workflows run workflow-fidelity-dev \
  --location=europe-west1 \
  --data='{}' \
  --project=c4m-customer-activation

# Run normale con data specifica
gcloud workflows run workflow-fidelity-dev \
  --location=europe-west1 \
  --data='{"export_date":"2026-05-31"}' \
  --project=c4m-customer-activation

# Recovery chunk singolo
gcloud workflows run workflow-fidelity-dev \
  --location=europe-west1 \
  --data='{"export_date":"2026-05-31","only_chunk_id":2}' \
  --project=c4m-customer-activation

# Test veloce (tutti i chunk, 10s di attesa)
gcloud workflows run workflow-fidelity-dev \
  --location=europe-west1 \
  --data='{"export_date":"2026-05-31","wait_seconds":10}' \
  --project=c4m-customer-activation
```

---

## Flusso di esecuzione dettagliato

### Modalità normale (`only_chunk_id` non specificato)

```
init
  └─ legge export_date, wait_seconds, only_chunk_id (null)
log_init
  └─ "Avvio workflow | export_date=... | wait_between_chunks=1800s"
check_recovery_mode
  └─ only_chunk_id == null → continua
query_chunks
  └─ BQ query: SELECT DISTINCT chunk_id ... ORDER BY chunk_id
extract_chunks / build_list
  └─ costruisce lista chunks = [1, 2, 3, ...]
check_chunks
  └─ se len(chunks) == 0 → RAISE 404
log_chunks_found
  └─ "Trovati 3 chunk per 2026-05-31 - [1,2,3]"
init_loop
  └─ chunk_index=0, chunks_done=[]
loop_chunks (per ogni chunk_id):
  ├─ record_start: salva t_start
  ├─ log_chunk_start: "[1/3] Invio chunk_id=1 avviato alle HH:MM:SS"
  ├─ call_cf: HTTP POST { chunk_id: N } timeout=1800s
  │     └─ on error → log_error + raise (interrompe workflow)
  ├─ log_chunk_ok: "[1/3] chunk_id=1 completato. HTTP=200 elapsed=Xs"
  ├─ update_state: chunks_done=[1], chunk_index=1
  └─ wait_if_not_last:
        ├─ se non è l'ultimo → log_wait + sys.sleep(wait_seconds) + log_resume
        └─ se è l'ultimo → skip sleep
done
  └─ return "Completato 3/3 chunk per 2026-05-31 - IDs [1,2,3]"
```

### Modalità recovery (`only_chunk_id` specificato)

```
init / log_init
  └─ "Avvio workflow | ... | RECOVERY chunk_id=2"
check_recovery_mode
  └─ only_chunk_id != null → JUMP a init_single_chunk
init_single_chunk
  └─ chunks = [2]  (lista con un solo elemento)
log_chunks_found
  └─ "Trovati 1 chunk per 2026-05-31 - [2]"
loop_chunks (una sola iterazione):
  ├─ call_cf: HTTP POST { chunk_id: 2 }
  │     └─ la CF verifica idempotency: se già SUCCESS → skip (200)
  │     └─ se non esportato → esporta normalmente
  └─ wait_if_not_last: chunk_index=1 == len(chunks)=1 → NO sleep
done
  └─ return "Completato 1/1 chunk per 2026-05-31 - IDs [2]"
```

---

## Comportamento della Cloud Function (`cf-bq-to-sftp-fidelity-dev`)

Per ogni invocazione ricevuta dal workflow la CF esegue in sequenza:

1. **Validation SFTP credentials** — verifica che `SFTP_USER` e `SFTP_PASSWORD` siano impostati (saltato in `DRY_RUN=true`)
2. **Activation freshness gate** — verifica che le tabelle di attivazione siano state aggiornate almeno al giorno `today - DAYS_CHECK_UPDATES`. Se non aggiornate → return 200 con `success=false`
3. **Idempotency check** — interroga `cf_fidelity_kpi_export_run`: se esiste già un record `SUCCESS` per `(source_table, export_date, chunk_id)` → return 200 con `success=true, already done`. Saltato in `DRY_RUN=true`
4. **Lettura BQ** — `SELECT * WHERE chunk_id = N` con Arrow download
5. **Backup GCS** — upload CSV su `gs://c4m-activation-demand-7685/{YYYYMMDD}/{filename}_chunk{NNN}.csv`
6. **Upload SFTP** — invio del file al server SFTP (saltato in `DRY_RUN=true`)
7. **Log audit BQ** — scrittura record in `cf_fidelity_kpi_export_run` (status=`SUCCESS` o `DRY_RUN`; la tabella `cf_fidelity_kpi_export_detail` non è al momento popolata)

---

## Variabili d'ambiente della Cloud Function

| Variabile | Dev | Prod | Descrizione |
|---|---|---|---|
| `ENV` | `dev` | `prod` | Tag ambiente |
| `DRY_RUN` | `true` | `false` | Se `true`: salta SFTP, idempotency, log status=`DRY_RUN` |
| `DRY_RUN_LOG` | `true` | `false` | Se `true`: scrive comunque il log BQ anche in dry-run |
| `MAX_CHUNKS` | `0` | `0` | Limita il numero di chunk letti (0 = nessun limite) |
| `DAYS_CHECK_UPDATES` | `365` | TBD | Tolleranza giorni per freshness gate |
| `BQ_SOURCE_TABLE` | `..._v2` (test) | `...` (prod) | Tabella sorgente |
| `BQ_LOG_DATASET` | `dev` | `prod` | Dataset BQ per le tabelle di audit |
| `GCS_BACKUP_BUCKET` | `c4m-activation-demand-7685` | idem | Bucket GCS per il backup CSV |
| `SFTP_HOST` | `ftp.s7.exacttarget.com` | idem | Host SFTP |
| `SFTP_PORT` | `22` | `22` | Porta SFTP |
| `SFTP_REMOTE_DIR` | `GruppoCalzedonia/Import/HK_QA/...` | `GruppoCalzedonia/Import/...` | Directory remota SFTP |

Secrets (via Secret Manager, non in env_vars.yaml):
- `cf-fidelity-sftp-user` → montato come `SFTP_USER`
- `cf-fidelity-sftp-password` → montato come `SFTP_PASSWORD`

---

## Edge case e comportamenti notevoli

### 1. Nessun chunk trovato per la data richiesta
- **Condizione:** la BQ query `SELECT DISTINCT chunk_id` non restituisce righe
- **Comportamento:** step `check_chunks` lancia un'eccezione `{code: 404, message: "Nessun chunk trovato per export_date=..."}`
- **Workflow status:** FAILED
- **Causa probabile:** la tabella sorgente non è ancora stata aggiornata per quella data, o la data è errata
- **Azione:** verificare che `last_update_date` nella tabella sorgente contenga righe per la data richiesta

### 2. Activation tables non aggiornate (freshness gate)
- **Condizione:** la CF rileva che le tabelle di attivazione non sono state refreshate
- **Comportamento:** la CF restituisce HTTP 200 `{"success": false}` — il workflow interpreta questo come successo (HTTP 200) e prosegue al chunk successivo
- **Nota:** il workflow non distingue `success=true` da `success=false` nel body — si fida solo dell'HTTP status code
- **Azione:** aspettare che le tabelle vengano aggiornate prima di rieseguire

### 3. Chunk già esportato oggi (idempotency)
- **Condizione:** esiste già un record `SUCCESS` in `cf_fidelity_kpi_export_run` per `(source_table, export_date, chunk_id)` della stessa giornata
- **Comportamento:** la CF restituisce HTTP 200 `{"success": true, "message": "Already exported today (chunk_id=N) – skipping"}` — il workflow prosegue normalmente
- **Utilità:** permette di rieseguire il workflow in sicurezza senza duplicare i file SFTP
- **Attivazione:** solo in modalità non dry-run (`DRY_RUN=false`)

### 4. Errore HTTP dalla Cloud Function (timeout, 5xx, rete)
- **Condizione:** la chiamata HTTP POST alla CF fallisce (timeout dopo 1800s, 5xx, connessione rifiutata)
- **Comportamento:** step `call_cf` cattura l'eccezione, logga `ERRORE chunk_id=N dopo Xs`, poi ri-lancia l'eccezione — il workflow si interrompe con status FAILED
- **I chunk successivi non vengono eseguiti**
- **Azione:** verificare i log della CF, poi usare `only_chunk_id` per riprendere dal chunk fallito

### 5. Recovery di un chunk fallito
- **Condizione:** il workflow si è interrotto a metà (es. errore sul chunk 2 di 3)
- **Azione:** invocare il workflow con `only_chunk_id=2` e `export_date=YYYY-MM-DD`
- **Comportamento:** salta la BQ discovery, crea direttamente `chunks=[2]`, la CF esegue l'idempotency check (se già esportato → skip, altrimenti → esporta)
- **Nota:** il chunk 1 già esportato non viene toccato; il chunk 3 deve essere eseguito separatamente se necessario

### 6. Invocazioni concorrenti della Cloud Function
- **Condizione:** una run precedente del workflow è ancora in esecuzione quando ne parte una nuova
- **Comportamento:** Cloud Run può istanziare più container paralleli — due file per lo stesso chunk possono essere caricati su GCS; la seconda invocazione sarà bloccata dall'idempotency check solo se la prima ha già scritto `SUCCESS` in BQ
- **Azione:** evitare di avviare il workflow mentre è già in corso; monitorare le execution attive prima di lanciare

### 7. DRY_RUN=true (ambiente dev)
- **Condizione:** la variabile `DRY_RUN` è impostata a `true`
- **Comportamento:**
  - SFTP upload: saltato
  - Idempotency check: saltato (la stessa run può essere eseguita più volte nello stesso giorno)
  - GCS backup: eseguito comunque
  - Log BQ: scritto con status `DRY_RUN` (non interferisce con l'idempotency reale)
- **Utilità:** permette di testare l'intera pipeline senza inviare dati reali all'SFTP

### 8. Sleep saltato dopo l'ultimo chunk
- **Comportamento:** il `wait_if_not_last` controlla `chunk_index < len(chunks)` — dopo l'ultimo chunk il sleep non viene eseguito, evitando attese inutili a fine workflow

### 9. Timeout Cloud Workflows → Cloud Function
- **Limite:** Cloud Workflows impone un timeout massimo di 1800s per le chiamate HTTP
- **Configurazione attuale:** `timeout: 1800` nella chiamata `call_cf`
- **Se la CF impiega più di 30 min:** il workflow timeouterà sulla chiamata e fallirà con eccezione HTTP; la CF potrebbe comunque completare sul server (Cloud Run timeout = 3600s)

---

## Deploy

### Workflow
```powershell
cd workflow-setup
gcloud workflows deploy workflow-fidelity-dev `
  --location=europe-west1 `
  --source=workflows-dev.yaml `
  --service-account=workflow-executor-sa@c4m-customer-activation.iam.gserviceaccount.com `
  --project=c4m-customer-activation
```

### Cloud Function
```powershell
cd cf-bq-to-sftp-fidelity
.\deploy.ps1
```
> **Nota:** il deploy fallisce con 403 su `setIamPolicy` (manca `roles/run.admin` sul SA di deploy), ma il codice viene comunque deployato correttamente. L'errore è non bloccante.

---

## IAM richiesto

| Principal | Risorsa | Ruolo |
|---|---|---|
| `workflow-executor-sa` | Cloud Run service `cf-bq-to-sftp-fidelity-dev` | `roles/run.invoker` |
| `workflow-executor-sa` | Progetto | `roles/bigquery.dataViewer` + `roles/bigquery.jobUser` |
| SA della CF | Progetto | `roles/bigquery.dataEditor`, `roles/storage.objectCreator`, `roles/secretmanager.secretAccessor` |
