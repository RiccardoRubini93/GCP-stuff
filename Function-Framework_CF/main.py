import functions_framework
import json
import logging
import re

from google.cloud import bigquery

logger = logging.getLogger(__name__)

_PROJECT_ID = "jit-training-dma"
_DATASET_ID = "accademy_riccardo"
_VALID_TABLE_NAME = re.compile(r"^[a-zA-Z0-9_]+$")


@functions_framework.http
def count_table_rows(request):
    """
    Cloud Function HTTP entry point.

    Conta le righe di una tabella BigQuery nel progetto jit-training-dma,
    dataset accademy_riccardo.

    POST / → body JSON: {"table": "<nome_tabella>"}
             risposta:  {"project": "...", "dataset": "...", "table": "...", "row_count": N}
    """

    cors_headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }

    if request.method == "OPTIONS":
        return ("", 204, cors_headers)

    if request.method != "POST":
        return (json.dumps({"error": "Method not allowed"}), 405, cors_headers)

    # --- Parsing del body ---
    body = request.get_json(silent=True) or {}
    table_name = body.get("table")

    if not table_name:
        return (
            json.dumps({"error": "Parametro 'table' mancante nel body della richiesta"}),
            400,
            {**cors_headers, "Content-Type": "application/json"},
        )

    # --- Validazione del nome tabella (prevenzione SQL injection) ---
    if not _VALID_TABLE_NAME.match(table_name):
        return (
            json.dumps({"error": "Nome tabella non valido: solo lettere, cifre e underscore sono consentiti"}),
            400,
            {**cors_headers, "Content-Type": "application/json"},
        )

    logger.info("[STEP 1] Richiesta ricevuta — tabella: %s", table_name)

    try:
        logger.info("[STEP 2] Inizializzazione client BigQuery (progetto: %s)...", _PROJECT_ID)
        client = bigquery.Client(project=_PROJECT_ID)

        full_table_ref = f"`{_PROJECT_ID}.{_DATASET_ID}.{table_name}`"
        query = f"SELECT COUNT(*) AS row_count FROM {full_table_ref}"

        logger.info("[STEP 3] Esecuzione query: %s", query)
        query_job = client.query(query)

        logger.info("[STEP 4] Attesa risultati da BigQuery...")
        results = query_job.result()

        row_count = next(iter(results))[0]

        logger.info("[STEP 5] Conteggio completato — righe trovate: %d", row_count)

        payload = {
            "project": _PROJECT_ID,
            "dataset": _DATASET_ID,
            "table": table_name,
            "row_count": row_count,
        }
        return (json.dumps(payload), 200, {**cors_headers, "Content-Type": "application/json"})

    except Exception as exc:
        logger.error("[ERROR] Errore durante il conteggio della tabella '%s': %s", table_name, exc)
        return (
            json.dumps({"error": str(exc)}),
            500,
            {**cors_headers, "Content-Type": "application/json"},
        )
