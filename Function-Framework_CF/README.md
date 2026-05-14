# GCP Functions Framework — Demo Python

Demo completa per sviluppare e testare una **HTTP Cloud Function** in locale con il [Functions Framework](https://github.com/GoogleCloudPlatform/functions-framework-python), prima di deployarla su Google Cloud Platform.

---

## Struttura del progetto

```
Function-Framework_CF/
├── main.py            # Entry point della Cloud Function
├── pyproject.toml     # Dipendenze e metadati del progetto (fonte di verità)
├── uv.lock            # Lockfile generato da uv (non modificare manualmente)
├── requirements.txt   # Generato da uv prima del deploy — non editare
├── test_main.py       # 9 unit test (pytest + mock)
├── README.md          # Questa guida
└── ISTRUZIONI.md      # Cheat sheet per i data engineer junior
```

---

## Setup iniziale

> Questo progetto usa **[uv](https://docs.astral.sh/uv/)** come package manager. Se non lo hai installato:
> ```bash
> curl -LsSf https://astral.sh/uv/install.sh | sh
> ```

```bash
# 1. Inizializza il progetto uv (crea pyproject.toml, .venv e uv.lock)
uv init

# 2. Aggiungi le dipendenze di produzione
uv add functions-framework flask

# 3. Aggiungi le dipendenze di sviluppo (non incluse nel deploy)
uv add --dev pytest
```

`uv` crea e gestisce il `.venv` in automatico — non serve mai eseguire `uv venv` o attivare l'ambiente manualmente. Le versioni esatte vengono bloccate in `uv.lock` per garantire la riproducibilità tra macchine diverse.

> Se stai clonando il progetto da zero (il `pyproject.toml` esiste già), basta:
> ```bash
> uv sync
> ```

---

## Avvio in locale

```bash
uv run functions-framework --target hello_jakala --port 8080
```

### Test con curl

```bash
# GET — saluto di default
curl "http://localhost:8080"

# GET — saluto personalizzato
curl "http://localhost:8080?name=Jakala"

# POST — invio lista di items
curl -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"items": ["a", "b", "c"]}'
```

---

## Unit test (senza server)

```bash
uv run pytest test_main.py -v
```

I test usano `MagicMock` per simulare `flask.Request`: nessun server necessario.

| Test | Cosa verifica |
|------|--------------|
| GET senza parametri | risponde "World" |
| GET con `?name=Jakala` | risponde "Jakala" |
| GET include env e timestamp | campi sempre presenti |
| POST con items | count e lista corretti |
| POST senza body | count 0, lista vuota |
| POST con items vuota | count 0 |
| OPTIONS | 204 + header CORS |
| PUT | 405 Method Not Allowed |
| DELETE | 405 Method Not Allowed |

---

## Variabili d'ambiente

### In locale

Crea un file `.env` nella root:

```env
ENV=development
PROJECT_ID=my-gcp-project
BQ_DATASET=analytics
```

Caricalo prima di avviare il framework:

```bash
# 1. Abilita l'export automatico di tutte le variabili definite da qui in poi
set -a

# 2. Carica le variabili dal file .env nell'ambiente corrente della shell
source .env

# 3. Disabilita l'export automatico (buona pratica: limitare l'effetto di set -a)
set +a

# 4. Avvia il server locale — le variabili d'ambiente sono già disponibili
uv run functions-framework --target hello_jakala --port 8080
```

> `set -a` / `set +a` è preferibile al classico `export $(cat .env | xargs)` perché gestisce correttamente valori con spazi e ignora le righe di commento (`#`) nel `.env`.

### Nel deploy GCP — inline

```bash
gcloud functions deploy hello_jakala \
  --set-env-vars ENV=production,BQ_DATASET=analytics,PROJECT_ID=my-gcp-project \
  ...
```

### Nel deploy GCP — da file `.env.yaml`

```yaml
# .env.yaml
ENV: production
BQ_DATASET: analytics
PROJECT_ID: my-gcp-project
```

```bash
gcloud functions deploy hello_jakala \
  --env-vars-file .env.yaml \
  ...
```

> ⚠️ Aggiungi `.env` e `.env.yaml` a `.gcloudignore` e `.gitignore`.

---

## Secret Manager — valori sensibili

### 1. Crea il segreto (una volta sola)

```bash
echo -n "supersecretvalue" | gcloud secrets create MY_API_KEY --data-file=-
```

### 2. Dai i permessi al service account della funzione

```bash
# Recupera il service account
gcloud functions describe hello_jakala --region europe-west8 \
  --format="value(serviceConfig.serviceAccountEmail)"

# Assegna il ruolo di lettura
gcloud secrets add-iam-policy-binding MY_API_KEY \
  --member="serviceAccount:<SA_EMAIL>" \
  --role="roles/secretmanager.secretAccessor"
```

### 3. Aggancia il segreto nel deploy

```bash
gcloud functions deploy hello_jakala \
  --set-secrets MY_API_KEY=MY_API_KEY:latest \
  ...
```

In `main.py` il segreto si legge esattamente come una variabile d'ambiente:

```python
import os
api_key = os.environ.get("MY_API_KEY")
```

| Caso | Strumento | Come si legge in codice |
|------|-----------|------------------------|
| Config non sensibile | `--set-env-vars` / `.env.yaml` | `os.environ.get("VAR")` |
| Segreti | Secret Manager + `--set-secrets` | `os.environ.get("VAR")` |
| Locale (entrambi) | file `.env` + `export` | `os.environ.get("VAR")` |

---

## Deploy in produzione

### Prerequisiti

```bash
# Autenticati con Google Cloud
gcloud auth login

# Imposta il progetto
gcloud config set project IL_TUO_PROJECT_ID
```

### Genera requirements.txt prima del deploy

GCP si aspetta un `requirements.txt` standard. Poiché la fonte di verità è `pyproject.toml`, lo si genera al volo con:

```bash
uv export --no-dev --no-hashes -o requirements.txt
```

| Flag | Significato |
|------|-------------|
| `--no-dev` | Esclude pytest e le altre dipendenze di sviluppo |
| `--no-hashes` | Rimuove gli hash di verifica (non necessari su GCP) |
| `-o requirements.txt` | Scrive l'output su file |

### Comando di deploy

```bash
gcloud functions deploy hello_jakala \
  --gen2 \
  --runtime python311 \
  --trigger-http \
  --entry-point hello_jakala \
  --region europe-west8 \
  --allow-unauthenticated
```

| Flag | Significato |
|------|-------------|
| `--gen2` | Cloud Functions v2 (basato su Cloud Run) |
| `--runtime` | Versione Python: `python311`, `python312` |
| `--trigger-http` | Espone un endpoint HTTPS pubblico |
| `--entry-point` | Nome della funzione in `main.py` |
| `--region` | `europe-west8` = Milano |
| `--allow-unauthenticated` | Accesso pubblico (rimuovi per funzioni private) |

### Dopo il deploy

GCP restituisce l'URL della funzione:

```
https://europe-west8-PROJECT_ID.cloudfunctions.net/hello_jakala
```

Puoi testarlo con lo stesso `curl` usato in locale — il comportamento è identico.

---

## Flusso completo

```
setup (prima volta)  →  uv init && uv add functions-framework flask && uv add --dev pytest
setup (clone)        →  uv sync
sviluppo locale      →  uv run functions-framework --target hello_jakala --port 8080
unit test            →  uv run pytest test_main.py -v
pre-deploy           →  uv export --no-dev --no-hashes -o requirements.txt
deploy su GCP        →  gcloud functions deploy ...
verifica             →  curl https://...cloudfunctions.net/hello_jakala
```

**Il codice non cambia mai tra locale e produzione — cambia solo il runner.**
