# Istruzioni — Functions Framework su GCP
### Cheat sheet per data engineer junior

---

## Cos'è il Functions Framework?

Il **Functions Framework** è una libreria open source di Google che ti permette di scrivere una Cloud Function una sola volta e testarla in locale esattamente come girerebbe su GCP.

> **Principio chiave:** il codice non cambia mai tra locale e produzione — cambia solo il runner.

---

## 1. Struttura di `main.py`

La struttura minima assoluta:

```python
import functions_framework

@functions_framework.http
def nome_funzione(request):
    return "Hello!", 200
```

Tre regole da ricordare:

- Il file **deve chiamarsi `main.py`** (convenzione GCP)
- Il decoratore `@functions_framework.http` è **obbligatorio** per le HTTP function
- Il nome della funzione deve coincidere con `--target` in locale e `--entry-point` nel deploy

### Tipi di return accettati

```python
return "testo"                          # solo body, status 200 implicito
return "testo", 200                     # body + status code
return "testo", 200, {"Header": "val"}  # body + status + headers
```

### `request` è un oggetto Flask

```python
request.method          # "GET", "POST", ...
request.args.get("key") # query string: ?key=value
request.get_json()      # body JSON del POST
request.headers         # dizionario degli header HTTP
```

---

## 2. Setup in locale

Questo progetto usa **[uv](https://docs.astral.sh/uv/)** con gestione nativa del progetto tramite `pyproject.toml`. Niente `pip`, niente `venv` manuali.

```bash
# Installa uv (una volta sola, se non ce l'hai)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Inizializza il progetto — crea .venv, pyproject.toml e uv.lock
uv init

# Aggiungi le dipendenze di produzione
uv add functions-framework flask

# Aggiungi le dipendenze di sviluppo (solo in locale, non nel deploy)
uv add --dev pytest

# Aggiungi google-cloud-bigquery
uv add google-cloud-bigquery

# Avvia il server locale (su Windows usa il modulo Python direttamente)
uv run python -m functions_framework --target count_table_rows --port 8080
```

> **Stai clonando un progetto già inizializzato?** Ti basta `uv sync` — installa tutto dal `uv.lock` in un colpo solo.

> Con `uv run` non devi mai fare `source .venv/bin/activate` — uv gestisce il venv da solo.

---

## 3. Test con curl

```bash
# POST — conta le righe di una tabella
curl -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "nome_tabella"}'
```

---

## 4. Unit test (senza avviare il server)

```bash
uv run pytest test_main.py -v
```

Come funziona: si usa `MagicMock` per simulare l'oggetto `request` di Flask, poi si chiama la funzione direttamente. Zero infrastruttura necessaria.

```python
from unittest.mock import MagicMock, patch
from main import count_table_rows

def test_esempio():
    mock_row = MagicMock()
    mock_row.__getitem__ = MagicMock(return_value=42)
    mock_job = MagicMock()
    mock_job.result.return_value = iter([mock_row])
    mock_client = MagicMock()
    mock_client.query.return_value = mock_job

    with patch("main.bigquery.Client", return_value=mock_client):
        req = MagicMock()
        req.method = "POST"
        req.get_json = MagicMock(return_value={"table": "my_table"})

        body, status, _ = count_table_rows(req)
        assert status == 200
```

---

## 5. Variabili d'ambiente e segreti

### Variabili non sensibili

**In locale** — crea un file `.env`:

```env
ENV=development
PROJECT_ID=my-gcp-project
BQ_DATASET=analytics
```

Caricale prima di avviare:

```bash
# 1. Abilita l'export automatico di tutte le variabili definite da qui in poi
set -a

# 2. Legge il file .env e carica ogni variabile nell'ambiente della shell
source .env

# 3. Disabilita l'export automatico
set +a

# 4. Avvia il server — le variabili sono già visibili al processo (su Windows usa il modulo Python)
uv run python -m functions_framework --target count_table_rows --port 8080
```

> Perché `set -a` invece di `export $(cat .env | xargs)`?
> - gestisce valori con spazi (es. `DESCRIPTION=hello world`)
> - ignora automaticamente le righe di commento nel `.env`
> - è più leggibile e meno error-prone

**Nel deploy GCP:**

```bash
# Inline
--set-env-vars ENV=production,BQ_DATASET=analytics

# Oppure da file .env.yaml
--env-vars-file .env.yaml
```

**In `main.py`** — si legge sempre così:

```python
import os
valore = os.environ.get("NOME_VARIABILE", "valore_default")
```

### Segreti (API key, password, token)

```bash
# 1. Crea il segreto su GCP (una volta sola)
echo -n "mia_api_key_segreta" | gcloud secrets create MY_API_KEY --data-file=-

# 2. Nel deploy, aggancialo così:
--set-secrets MY_API_KEY=MY_API_KEY:latest
```

**In `main.py`** — identico alle variabili normali:

```python
api_key = os.environ.get("MY_API_KEY")
```

> ⚠️ Non mettere mai segreti nel codice o in `.env` file tracciati da git.

---

## 6. Deploy su GCP

### Prima del primo deploy

```bash
gcloud auth login
gcloud config set project IL_TUO_PROJECT_ID ()
```

### Comando di deploy

**bash / WSL:**
```bash
gcloud functions deploy count_table_rows \
  --gen2 \
  --runtime python311 \
  --trigger-http \
  --entry-point count_table_rows \
  --region europe-west8 \
  --allow-unauthenticated
```

**PowerShell:**
```powershell
gcloud functions deploy count_table_rows `
  --gen2 `
  --runtime python311 `
  --trigger-http `
  --entry-point count_table_rows `
  --region europe-west8 `
  --allow-unauthenticated
```

Dopo il deploy, GCP ti dà un URL tipo:

```
https://europe-west8-PROJECT_ID.cloudfunctions.net/count_table_rows
```

Testa con lo stesso `curl` che usavi in locale — funziona identico.

---

## Riepilogo flusso

```
1. Scrivi main.py con @functions_framework.http
2. Setup (prima volta): uv init
                        uv add functions-framework flask
                        uv add --dev pytest
   Setup (clone):       uv sync
3. Testa in locale:     uv run python -m functions_framework --target count_table_rows --port 8080
4. Unit test:           uv run pytest test_main.py -v
5. Aggiungi variabili d'ambiente con os.environ.get()
6. Usa Secret Manager per valori sensibili
7. Pre-deploy:          uv export --no-dev --no-hashes -o requirements.txt
8. Deploy:              gcloud functions deploy ...
9. Verifica con curl sull'URL di produzione
```

---

## File da NON tracciare su git

Crea un file `.gitignore` con:

```
.venv/
__pycache__/
*.pyc
.env
.env.yaml
```

E un `.gcloudignore` con lo stesso contenuto, per evitare di caricare file inutili o sensibili nel deploy.
