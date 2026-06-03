"""
Utility functions for the cf-bq-to-sftp-fidelity Cloud Function.

Responsibilities:
  - is_activation_updated      : freshness gate against normalised.TABLES_LAST_UPDATE
  - was_already_exported_today : idempotency check against cf_fidelity_kpi_export_run
  - fetch_bq_data_by_chunk_id  : yield (chunk_id, DataFrame) tuples from a BigQuery
                                 table, partitioned by the source `chunk_id` column
                                 and ordered by `row_num` within each chunk
  - upload_to_gcs              : write a CSV chunk to GCS under YYYYMMDD/<file_name>
  - upload_to_sftp             : stream a DataFrame as CSV to an SFTP server
  - log_export_run             : write one header row per chunk to cf_fidelity_kpi_export_run
  - log_export_detail          : write one row per record to cf_fidelity_kpi_export_detail

Dedicated audit tables (partitioned on export_date):
  cf_fidelity_kpi_export_run    – one row per invocation, used for idempotency
  cf_fidelity_kpi_export_detail – one row per exported record, used for row history
"""

import decimal
import json
import logging
import time
import uuid
from datetime import date, datetime
from typing import Optional

import pandas as pd
import pysftp
from google.cloud import bigquery, storage

_logger = logging.getLogger("cf-bq-to-sftp-fidelity")


# ── JSON serialisation helper ─────────────────────────────────────────────────

class _JsonEncoder(json.JSONEncoder):
    """
    Extend the default JSON encoder to handle types that BigQuery → pandas
    pipelines commonly produce:
      - datetime / date  → ISO-8601 string
      - decimal.Decimal  → float
      - bytes            → base64 string (fallback)
    """

    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, decimal.Decimal):
            return float(obj)
        if isinstance(obj, bytes):
            import base64
            return base64.b64encode(obj).decode("utf-8")
        return super().default(obj)


# Disable host-key verification to match existing service behaviour.
# In a hardened environment, supply a known_hosts file to cnopts instead.
_cnopts = pysftp.CnOpts()
_cnopts.hostkeys = None


# ── Activation layer freshness ────────────────────────────────────────────────

def is_activation_updated(project_id: str, date_today_str: str) -> bool:
    """
    Return True when the normalised/public activation layer has been refreshed
    on or after *date_today_str* (format: YYYYMMDD).
    """
    query = f"""
        SELECT MIN(LAST_UPDATE_DATE)
        FROM `{project_id}.normalised.TABLES_LAST_UPDATE`
        WHERE DATASET_NAME = 'public'
    """
    df = bigquery.Client().query(query).to_dataframe()
    date_last_update_str = df.iloc[0, 0].strftime("%Y%m%d")
    return date_last_update_str >= date_today_str


# ── Idempotency ───────────────────────────────────────────────────────────────

EXPORT_RUN_TABLE = "cf_fidelity_kpi_export_run"
EXPORT_DETAIL_TABLE = "cf_fidelity_kpi_export_detail"


def was_already_exported_today(
    project_id: str,
    dataset: str,
    source_table: str,
    export_date_str: str,
    chunk_id: Optional[int] = None,
) -> bool:
    """
    Return True if a SUCCESS row already exists in *cf_fidelity_kpi_export_run*
    for today's *export_date* matching *source_table*.

    If *chunk_id* is provided, the check is scoped to that specific chunk only
    (used when the function is invoked in single-chunk mode via payload).
    """
    chunk_filter = f"AND chunk_id = {chunk_id}" if chunk_id is not None else ""
    query = f"""
        SELECT COUNT(1) AS n
        FROM `{project_id}.{dataset}.{EXPORT_RUN_TABLE}`
        WHERE export_date  = '{export_date_str}'
          AND source_table = '{source_table}'
          AND status       = 'SUCCESS'
          {chunk_filter}
    """
    df = bigquery.Client().query(query).to_dataframe()
    return int(df.iloc[0, 0]) > 0


# ── BigQuery reader ───────────────────────────────────────────────────────────

# Columns added to the source table to drive chunk-based export.  They are
# stripped from the DataFrame before the CSV is written to SFTP.
CHUNK_ID_COL = "chunk_id"
ROW_NUM_COL = "row_num"


def fetch_bq_data_by_chunk_id(
    full_table_id: str,
    max_chunks: int = 0,
    only_chunk_id: Optional[int] = None,
):
    """
    Yield ``(chunk_id, DataFrame)`` tuples from *full_table_id``.

    Optimised two-query approach to minimise BigQuery slot usage:

    1. A lightweight ``SELECT DISTINCT chunk_id`` query determines which
       chunks to fetch (respecting *max_chunks* via ``LIMIT``).
    2. A single main query fetches **all** target rows in one table scan
       using ``WHERE chunk_id IN (...)``, downloaded via the Arrow binary
       protocol for fast deserialisation.
    3. Rows are sorted and split by chunk_id in Python.

    This replaces the previous N+1 full-table-scan approach (one scan per
    chunk) with just two queries, regardless of chunk count.

    *max_chunks* limits to the first N chunk_ids (0 = no limit).
    *only_chunk_id* fetches exactly that one chunk, skipping Query 1.
    *full_table_id* must be fully qualified (``project.dataset.table``).
    """
    client = bigquery.Client()

    # ── 1. Identify which chunk_ids to fetch ──────────────────────────────
    if only_chunk_id is not None:
        # Single-chunk mode: skip the discovery query
        _logger.info("BQ Query 1/2 skipped: single-chunk mode (chunk_id=%d)", only_chunk_id)
        chunk_ids = [only_chunk_id]
    else:
        limit_clause = f"LIMIT {max_chunks}" if max_chunks else ""
        chunks_query = f"""
            SELECT DISTINCT {CHUNK_ID_COL} AS chunk_id
            FROM `{full_table_id}`
            WHERE {CHUNK_ID_COL} IS NOT NULL
            ORDER BY chunk_id
            {limit_clause}
        """
        _logger.info("BQ Query 1/2 (chunk_ids): starting%s ...",
                     f" [LIMIT {max_chunks}]" if max_chunks else "")
        t0 = time.monotonic()
        chunk_ids = [
            int(row["chunk_id"])
            for row in client.query(chunks_query).result()
        ]
        _logger.info("BQ Query 1/2 done in %.1fs: found %d chunk_id(s): %s",
                     time.monotonic() - t0, len(chunk_ids), chunk_ids)
    if not chunk_ids:
        return

    # ── 2. Single query for all selected chunks ───────────────────────────
    ids_csv = ", ".join(str(c) for c in chunk_ids)
    main_query = f"""
        SELECT *
        FROM `{full_table_id}`
        WHERE {CHUNK_ID_COL} IN ({ids_csv})
    """
    _logger.info("BQ Query 2/2 (main data, %d chunk(s)): starting Arrow download ...",
                 len(chunk_ids))
    t0 = time.monotonic()
    # Arrow binary protocol is significantly faster than row-based deserialisation
    arrow_table = client.query(main_query).to_arrow()
    df_all = arrow_table.to_pandas()
    del arrow_table  # release Arrow buffer immediately
    elapsed = time.monotonic() - t0
    size_mb = df_all.memory_usage(deep=True).sum() / 1024 / 1024
    _logger.info("BQ Query 2/2 done in %.1fs: %d rows, %d cols, ~%.1f MB in memory",
                 elapsed, len(df_all), len(df_all.columns), size_mb)

    # Sort in pandas — cheaper than ORDER BY in BQ for this data size
    _logger.info("Sorting %d rows by [%s, %s] ...", len(df_all), CHUNK_ID_COL, ROW_NUM_COL)
    t0 = time.monotonic()
    df_all = df_all.sort_values([CHUNK_ID_COL, ROW_NUM_COL], ignore_index=True)
    _logger.info("Sort done in %.1fs", time.monotonic() - t0)

    # ── 3. Yield one chunk at a time ──────────────────────────────────────
    for chunk_id in chunk_ids:
        chunk_df = df_all.loc[df_all[CHUNK_ID_COL] == chunk_id].reset_index(drop=True)
        if not chunk_df.empty:
            yield chunk_id, chunk_df


# ── SFTP uploader ─────────────────────────────────────────────────────────────


# ── GCS backup uploader ───────────────────────────────────────────────────────

def upload_to_gcs(
    df: pd.DataFrame,
    bucket_name: str,
    date_folder: str,
    file_name: str,
    _max_attempts: int = 3,
) -> str:
    """
    Write *df* as a CSV to ``gs://<bucket_name>/<date_folder>/<file_name>``.

    The technical columns ``chunk_id`` and ``row_num`` are stripped before
    writing, matching the same cleanup applied for SFTP.

    Large files (>8 MB) use GCS resumable upload with 8 MB chunks instead of
    the 100 MB default, reducing SSL write-buffer pressure on slow connections.
    Up to *_max_attempts* upload attempts are made with exponential back-off.

    Returns the full GCS URI of the uploaded object.
    """
    import io
    import time

    cols_to_drop = [c for c in (CHUNK_ID_COL, ROW_NUM_COL) if c in df.columns]
    export_df = df.drop(columns=cols_to_drop) if cols_to_drop else df

    gcs_path = f"{date_folder}/{file_name}"
    csv_bytes = export_df.to_csv(index=False).encode("utf-8")

    client = storage.Client()
    bucket = client.bucket(bucket_name)

    size_mb = len(csv_bytes) / 1024 / 1024
    _logger.info("GCS upload: gs://%s/%s (%.1f MB)", bucket_name, gcs_path, size_mb)

    last_exc: Exception | None = None
    for attempt in range(_max_attempts):
        if attempt > 0:
            _logger.warning("GCS upload retry %d/%d for %s", attempt + 1, _max_attempts, gcs_path)
        try:
            # chunk_size must be a multiple of 256 KiB; 8 MiB = 32 × 256 KiB
            blob = bucket.blob(gcs_path, chunk_size=8 * 1024 * 1024)
            buffer = io.BytesIO(csv_bytes)
            t0 = time.monotonic()
            blob.upload_from_file(
                buffer,
                content_type="text/csv",
                rewind=True,
                timeout=300,
            )
            _logger.info("GCS upload OK in %.1fs", time.monotonic() - t0)
            return f"gs://{bucket_name}/{gcs_path}"
        except Exception as exc:
            last_exc = exc
            _logger.warning("GCS upload attempt %d failed: %s", attempt + 1, exc)
            if attempt < _max_attempts - 1:
                time.sleep(2 ** attempt)  # 1 s, 2 s before retry

    raise last_exc  # type: ignore[misc]


# ── SFTP uploader ─────────────────────────────────────────────────────────────

def upload_to_sftp(
    df: pd.DataFrame,
    host: str,
    port: int,
    username: str,
    password: str,
    remote_dir: str,
    file_name: str,
    chunk_size: int = 100_000,
) -> None:
    """
    Write *df* as a CSV file to ``remote_dir/file_name`` on the SFTP server.

    Large DataFrames are streamed in chunks of *chunk_size* rows to keep peak
    memory usage bounded.  Only the first chunk carries the header row.
    """
    # Strip the technical chunking columns: they exist only to drive the export
    # loop and must not be delivered to the downstream Marketing Cloud system.
    cols_to_drop = [c for c in (CHUNK_ID_COL, ROW_NUM_COL) if c in df.columns]
    if cols_to_drop:
        df = df.drop(columns=cols_to_drop)

    with pysftp.Connection(
        host=host,
        username=username,
        password=password,
        port=port,
        cnopts=_cnopts,
    ) as sftp:
        with sftp.cd(remote_dir):
            with sftp.open(file_name, "w") as remote_file:
                header = True
                for start in range(0, len(df), chunk_size):
                    chunk = df.iloc[start : start + chunk_size]
                    remote_file.write(chunk.to_csv(index=False, header=header))
                    header = False


# ── BigQuery export log ──────────────────────────────────────────────────────

def log_export_run(
    run_id: str,
    project_id: str,
    dataset: str,
    source_table: str,
    env: str,
    sftp_host: str,
    sftp_remote_dir: str,
    file_name: str,
    row_count: int,
    status: str,
    export_datetime: datetime,
    export_date: date,
    chunk_id: Optional[int] = None,
    error_message: Optional[str] = None,
) -> None:
    """
    Append one header row to *cf_fidelity_kpi_export_run*.

    Called once per chunk on SUCCESS (with the chunk's *chunk_id*, *file_name*
    and *row_count*) and once on FAILED (with *chunk_id* set to the chunk
    being processed when the failure occurred, or NULL if the failure happened
    before any chunk was read).
    """
    run = pd.DataFrame([{
        "run_id":          run_id,
        "export_date":     export_date,
        "export_datetime": export_datetime,
        "source_table":    source_table,
        "env":             env,
        "sftp_host":       sftp_host,
        "sftp_remote_dir": sftp_remote_dir,
        "file_name":       file_name,
        "row_count":       row_count,
        "status":          status,
        "chunk_id":        chunk_id,
        "error_message":   error_message,
    }])

    table_ref = f"{project_id}.{dataset}.{EXPORT_RUN_TABLE}"
    job_config = bigquery.LoadJobConfig(
        create_disposition="CREATE_NEVER",
        write_disposition="WRITE_APPEND",
    )
    job = bigquery.Client().load_table_from_dataframe(run, table_ref, job_config=job_config)
    job.result()


def log_export_detail(
    run_id: str,
    df: pd.DataFrame,
    project_id: str,
    dataset: str,
    export_date: date,
    chunk_id: Optional[int] = None,
) -> None:
    """
    Append one row per source record to *cf_fidelity_kpi_export_detail*.

    Only called on SUCCESS runs, after the SFTP upload completes.
    The *customer_code* column is populated from a well-known source column
    when available; otherwise the row index is used as a fallback identifier.
    Each full source row is preserved verbatim as a JSON string in *row_data*.
    The *chunk_id* and per-row *row_num* are persisted alongside so that each
    detail row can be traced back to the exact chunk it belonged to.
    """
    customer_col = _find_customer_column(df)

    # Build the detail DataFrame in one shot using a dict constructor so that
    # scalar values (run_id, export_date, chunk_id) are broadcast correctly to
    # match the length of the source DataFrame – avoids shape-mismatch errors
    # that occur when assigning scalars column-by-column to an empty DataFrame.
    rows_json = [
        json.dumps(row, cls=_JsonEncoder)
        for row in df.where(pd.notnull(df), None).to_dict(orient="records")
    ]
    detail = pd.DataFrame({
        "run_id":        run_id,
        "export_date":   export_date,
        "chunk_id":      chunk_id,
        "row_num":       df[ROW_NUM_COL].values if ROW_NUM_COL in df.columns else None,
        "customer_code": df[customer_col].astype(str).values if customer_col else df.index.astype(str).values,
        "row_data":      rows_json,
    })

    # Write in sub-batches of 50 000 rows to stay well within PyArrow /
    # BigQuery Parquet row-group limits and avoid memory pressure.
    _DETAIL_BATCH = 50_000
    table_ref = f"{project_id}.{dataset}.{EXPORT_DETAIL_TABLE}"
    job_config = bigquery.LoadJobConfig(
        create_disposition="CREATE_NEVER",
        write_disposition="WRITE_APPEND",
    )
    client = bigquery.Client()
    for start in range(0, len(detail), _DETAIL_BATCH):
        batch = detail.iloc[start : start + _DETAIL_BATCH].reset_index(drop=True)
        job = client.load_table_from_dataframe(batch, table_ref, job_config=job_config)
        job.result()


# ── Private helpers ───────────────────────────────────────────────────────────

def _find_customer_column(df: pd.DataFrame) -> Optional[str]:
    """
    Return the first column in *df* whose name matches one of the well-known
    customer-code column names, or ``None`` when none is found.
    """
    candidates = [
        "CUSTOMER_CODE",
        "customer_code",
        "Customer Code",
        "SubscriberKey",
        "SUBSCRIBER_KEY",
    ]
    for col in candidates:
        if col in df.columns:
            return col
    return None
