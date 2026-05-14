# Test case — `count_table_rows`

**Progetto:** `jit-training-dma` | **Dataset:** `accademy_riccardo`

---

## Locale

> Avvia prima il server: `uv run python -m functions_framework --target count_table_rows --port 8080`

### TC-L-01 — `anagrafica_docenti` (caso nominale)
Atteso: `200` con `row_count >= 0`
```bash
curl -s -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "anagrafica_docenti"}' | python3 -m json.tool
```

### TC-L-02 — `bronze_anagrafica` (caso nominale)
Atteso: `200` con `row_count >= 0`
```bash
curl -s -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "bronze_anagrafica"}' | python3 -m json.tool
```

### TC-L-03 — Tabella inesistente
Atteso: `500` con messaggio di errore BigQuery
```bash
curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "tabella_che_non_esiste"}'
```

### TC-L-04 — Parametro `table` mancante
Atteso: `400`
```bash
curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{}'
```

### TC-L-05 — Body vuoto
Atteso: `400`
```bash
curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d ''
```

### TC-L-06 — SQL injection nel nome tabella
Atteso: `400`
```bash
curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "anagrafica_docenti; DROP TABLE anagrafica_docenti;--"}'
```

### TC-L-07 — Nome tabella con punto (riferimento qualificato)
Atteso: `400`
```bash
curl -s -w "\nHTTP %{http_code}\n" -X POST http://localhost:8080 \
  -H "Content-Type: application/json" \
  -d '{"table": "accademy_riccardo.anagrafica_docenti"}'
```

### TC-L-08 — CORS preflight OPTIONS
Atteso: `204` + header `Access-Control-Allow-Origin: *`
```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X OPTIONS http://localhost:8080 \
  -H "Origin: http://example.com" \
  -H "Access-Control-Request-Method: POST"
```

### TC-L-09 — Metodo GET non supportato
Atteso: `405`
```bash
curl -s -w "\nHTTP %{http_code}\n" -X GET http://localhost:8080
```

---

## Remoto

> Esegui dopo il deploy. Assicurati di avere un token valido se la funzione richiede autenticazione:
> ```bash
> TOKEN=$(gcloud auth print-identity-token)
> ```
> e aggiungi `-H "Authorization: Bearer $TOKEN"` ai comandi sotto se necessario.

### TC-R-01 — `anagrafica_docenti` (caso nominale)
Atteso: `200` con `row_count >= 0`
```bash
curl -s -X POST https://europe-west8-jit-training-dma.cloudfunctions.net/count_table_rows \
  -H "Content-Type: application/json" \
  -d '{"table": "anagrafica_docenti"}' | python3 -m json.tool
```

### TC-R-02 — `bronze_anagrafica` (caso nominale)
Atteso: `200` con `row_count >= 0`
```bash
curl -s -X POST https://europe-west8-jit-training-dma.cloudfunctions.net/count_table_rows \
  -H "Content-Type: application/json" \
  -d '{"table": "bronze_anagrafica"}' | python3 -m json.tool
```

## Locale — PowerShell

> Avvia prima il server: `uv run python -m functions_framework --target count_table_rows --port 8080`
>
> `Invoke-RestMethod` formatta automaticamente il JSON in output.
> Per i casi di errore (4xx/5xx) viene usato try/catch per catturare il codice HTTP.

### TC-L-01 — `anagrafica_docenti` (caso nominale)
Atteso: `200` con `row_count >= 0`
```powershell
Invoke-RestMethod -Method POST -Uri "http://localhost:8080" `
  -ContentType "application/json" `
  -Body '{"table": "anagrafica_docenti"}'
```

### TC-L-02 — `bronze_anagrafica` (caso nominale)
Atteso: `200` con `row_count >= 0`
```powershell
Invoke-RestMethod -Method POST -Uri "http://localhost:8080" `
  -ContentType "application/json" `
  -Body '{"table": "bronze_anagrafica"}'
```


---

## Remoto — PowerShell

> Esegui dopo il deploy. Se la funzione richiede autenticazione, ottieni prima il token:
> ```powershell
> $TOKEN = gcloud auth print-identity-token
> ```
> e aggiungi `-Headers @{ "Authorization" = "Bearer $TOKEN" }` ai comandi sotto.

### TC-R-01 — `anagrafica_docenti` (caso nominale)
Atteso: `200` con `row_count >= 0`
```powershell
Invoke-RestMethod -Method POST `
  -Uri "https://europe-west8-jit-training-dma.cloudfunctions.net/count_table_rows" `
  -ContentType "application/json" `
  -Body '{"table": "anagrafica_docenti"}'
```

### TC-R-02 — `bronze_anagrafica` (caso nominale)
Atteso: `200` con `row_count >= 0`
```powershell
Invoke-RestMethod -Method POST `
  -Uri "https://europe-west8-jit-training-dma.cloudfunctions.net/count_table_rows" `
  -ContentType "application/json" `
  -Body '{"table": "bronze_anagrafica"}'
```

