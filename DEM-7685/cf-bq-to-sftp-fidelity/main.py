"""
Cloud Function Gen 2 – BigQuery → SFTP export for customer fidelity KPI data.

Entry point : export_fidelity_kpi(request)
Local test  : functions-framework --target=export_fidelity_kpi --debug --port=8080
              curl -X POST http://localhost:8080
"""

import logging
import os
import time
import uuid
from datetime import datetime, timedelta

import functions_framework
import google.auth
import google.auth.exceptions
from flask import jsonify
from google.cloud import logging as cloud_logging

from utils import (
    fetch_bq_data_by_chunk_id,
    is_activation_updated,
    log_export_run,
    upload_to_gcs,
    upload_to_sftp,
    was_already_exported_today,
)

# ── Cloud Logging ─────────────────────────────────────────────────────────────
_logging_client = cloud_logging.Client()
_cloud_logger = _logging_client.logger("cf-bq-to-sftp-fidelity")

# ── Local stdout logging (active only outside GCP) ───────────────────────────
_IS_LOCAL = os.environ.get("K_SERVICE") is None  # K_SERVICE is set by Cloud Run/Functions
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
_local_logger = logging.getLogger("cf-bq-to-sftp-fidelity")


class _Logger:
    """Thin wrapper: writes to Cloud Logging always + stdout when running locally."""

    _SEVERITY_MAP = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
    }

    def log_text(self, text: str, severity: str = "INFO") -> None:
        _cloud_logger.log_text(text, severity=severity)
        level = self._SEVERITY_MAP.get(severity.upper(), logging.INFO)
        _local_logger.log(level, text)


logger = _Logger()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_project_id() -> str:
    """Return the GCP project ID via Application Default Credentials."""
    try:
        _, project_id = google.auth.default()
    except google.auth.exceptions.DefaultCredentialsError:
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "development")
    return project_id


def _require_env(name: str) -> str:
    """
    Return the value of a required environment variable.
    Raises RuntimeError (caught by the main handler) when it is missing.
    """
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"Required environment variable '{name}' is not set.")
    return value


# ── Cloud Function entry point ────────────────────────────────────────────────

@functions_framework.http
def export_fidelity_kpi(request):  # noqa: ANN001
    """
    HTTP-triggered Cloud Function.

    Reads the customer fidelity KPI table from BigQuery and uploads it as a
    dated CSV file to the Marketing Cloud SFTP server.  Includes:
      - activation-layer freshness gate
      - idempotency check on cf_fidelity_kpi_export_run (skips if already SUCCESS today)
      - run header logged to cf_fidelity_kpi_export_run (SUCCESS or FAILED)
      - per-record detail (cf_fidelity_kpi_export_detail) – disabled
    """
    # ── Timestamps ────────────────────────────────────────────────────────────
    time_now = (datetime.now() + timedelta(hours=1)).replace(microsecond=0)
    date_now = time_now.date()
    date_now_str = date_now.strftime("%Y%m%d")
    time_now_str = time_now.strftime("%Y%m%d_%H%M%S")

    timedelta_days = int(os.environ.get("DAYS_CHECK_UPDATES", "0"))
    date_today_str = (date_now - timedelta(days=timedelta_days)).strftime("%Y%m%d")

    # ── Config ────────────────────────────────────────────────────────────────
    run_id     = str(uuid.uuid4())
    project_id = _get_project_id()
    env     = os.environ.get("ENV", "dev")
    dataset = os.environ.get("BQ_LOG_DATASET", "dev")   # dataset for audit log tables
    current_chunk_id: int | None = None

    source_table = os.environ.get(
        "BQ_SOURCE_TABLE",
        "c4m-customer-activation.dataform.public___customer_fidelity_subscription_kpi_7685",
    )
    dry_run     = os.environ.get("DRY_RUN", "false").lower() == "true"
    dry_run_log = os.environ.get("DRY_RUN_LOG", "false").lower() == "true"
    max_chunks  = int(os.environ.get("MAX_CHUNKS", "0"))  # 0 = no limit

    gcs_backup_bucket = os.environ.get("GCS_BACKUP_BUCKET", "c4m-activation-demand-7685")

    sftp_host      = os.environ.get("SFTP_HOST", "ftp.s7.exacttarget.com")
    sftp_port      = int(os.environ.get("SFTP_PORT", "22"))
    sftp_user      = os.environ.get("SFTP_USER", "")
    sftp_password  = os.environ.get("SFTP_PASSWORD", "")
    sftp_remote_dir = os.environ.get(
        "SFTP_REMOTE_DIR",
        "GruppoCalzedonia/Import/HK_QA/Customer_fidelity_subscription_kpi",
    )
    # Base name shared across all part files: {base}_part001.csv, {base}_part002.csv, ...
    file_name_base = f"Customer_fidelity_subscription_kpi_{time_now_str}"

    # ── Payload ───────────────────────────────────────────────────────────────
    payload = request.get_json(silent=True) or {}
    only_chunk_id: int | None = (
        int(payload["chunk_id"]) if payload.get("chunk_id") is not None else None
    )

    t_fn_start = time.monotonic()
    logger.log_text(
        f"Function started | run_id={run_id} env={env} project={project_id} "
        f"table={source_table} dry_run={dry_run} dry_run_log={dry_run_log}"
        + (f" only_chunk_id={only_chunk_id}" if only_chunk_id is not None else ""),
        severity="INFO",
    )

    try:
        # ── 1. Validate required SFTP credentials (skipped in dry-run) ────────
        sftp_port = int(os.environ.get("SFTP_PORT", "22"))
        if not dry_run:
            if not sftp_user:
                raise RuntimeError("Required environment variable 'SFTP_USER' is not set.")
            if not sftp_password:
                raise RuntimeError("Required environment variable 'SFTP_PASSWORD' is not set.")

        # ── 2. Gate: activation tables must be refreshed today ────────────────
        if not is_activation_updated(project_id, date_today_str):
            msg = (
                f"Activation tables not updated yet "
                f"(min required date: {date_today_str}). Aborting."
            )
            logger.log_text(msg, severity="WARNING")
            return jsonify({"success": False, "message": msg}), 200

        logger.log_text(
            f"Activation tables are up-to-date. (elapsed: {time.monotonic()-t_fn_start:.1f}s)",
            severity="INFO",
        )

        # ── 3. Idempotency: skip if a SUCCESS run already exists today ──────────
        # Bypassed in dry-run so the test can run multiple times on the same day.
        # In single-chunk mode (only_chunk_id set), the check is scoped to that
        # specific chunk_id so other chunks are not affected.
        if not dry_run and was_already_exported_today(
            project_id, dataset, source_table, date_now_str,
            chunk_id=only_chunk_id,
        ):
            scope = f"chunk_id={only_chunk_id}" if only_chunk_id is not None else "all chunks"
            msg = f"Already exported today ({scope}) – skipping."
            logger.log_text(msg, severity="INFO")
            return jsonify({"success": True, "message": msg}), 200

        # ── 4-5. Read BQ by chunk_id → upload one SFTP file per chunk ────────
        if only_chunk_id is not None:
            read_desc = f"single chunk_id={only_chunk_id}"
        elif max_chunks:
            read_desc = f"first {max_chunks} chunks"
        else:
            read_desc = "all chunks"
        logger.log_text(
            f"Reading '{source_table}' grouped by source chunk_id column ({read_desc})",
            severity="INFO",
        )
        chunk_number   = 0
        total_rows     = 0

        for source_chunk_id, chunk_df in fetch_bq_data_by_chunk_id(
            source_table,
            max_chunks=max_chunks,
            only_chunk_id=only_chunk_id,
        ):
            current_chunk_id = source_chunk_id
            chunk_number += 1
            chunk_file_name = f"{file_name_base}_chunk{source_chunk_id:03d}.csv"
            t_chunk_start = time.monotonic()

            logger.log_text(
                f"Chunk chunk_id={source_chunk_id} (#{chunk_number}): "
                f"{len(chunk_df):,} rows → '{chunk_file_name}' "
                f"(elapsed: {time.monotonic()-t_fn_start:.1f}s)",
                severity="INFO",
            )
            # ── 4a. Backup chunk to GCS (always, including dry-run) ─────────
            try:
                gcs_uri = upload_to_gcs(
                    df=chunk_df,
                    bucket_name=gcs_backup_bucket,
                    date_folder=date_now_str,
                    file_name=chunk_file_name,
                )
                logger.log_text(
                    f"Chunk chunk_id={source_chunk_id} backed up to GCS: {gcs_uri}",
                    severity="INFO",
                )
            except Exception as gcs_exc:
                logger.log_text(
                    f"GCS backup failed for chunk_id={source_chunk_id} (non-fatal): {gcs_exc}",
                    severity="WARNING",
                )

            # ── 4b. Upload to SFTP (skipped in dry-run) ──────────────────────
            if dry_run:
                logger.log_text(
                    f"DRY RUN – SFTP upload skipped for chunk_id={source_chunk_id}.",
                    severity="INFO",
                )
            else:
                logger.log_text(
                    f"Chunk chunk_id={source_chunk_id}: starting SFTP upload ...",
                    severity="INFO",
                )
                t_sftp = time.monotonic()
                upload_to_sftp(
                    chunk_df, sftp_host, sftp_port, sftp_user, sftp_password,
                    sftp_remote_dir, chunk_file_name,
                )
                logger.log_text(
                    f"Chunk chunk_id={source_chunk_id} uploaded to SFTP in "
                    f"{time.monotonic()-t_sftp:.1f}s.",
                    severity="INFO",
                )

            # Per-chunk audit rows.
            # Written when: real run (not dry_run) OR dry run with log enabled (dry_run_log).
            # Status is DRY_RUN instead of SUCCESS so real idempotency checks are unaffected.
            write_logs = (not dry_run) or dry_run_log
            chunk_status = "SUCCESS" if not dry_run else "DRY_RUN"
            if write_logs:
                try:
                    log_export_run(
                        run_id=run_id,
                        project_id=project_id,
                        dataset=dataset,
                        source_table=source_table,
                        env=env,
                        sftp_host=sftp_host,
                        sftp_remote_dir=sftp_remote_dir,
                        file_name=chunk_file_name,
                        row_count=len(chunk_df),
                        status=chunk_status,
                        export_datetime=time_now,
                        export_date=date_now,
                        chunk_id=source_chunk_id,
                    )
                except Exception as run_exc:
                    logger.log_text(
                        f"Run log failed for chunk_id={source_chunk_id} (non-fatal): {run_exc}",
                        severity="WARNING",
                    )

            total_rows += len(chunk_df)
            logger.log_text(
                f"Chunk chunk_id={source_chunk_id} done in {time.monotonic()-t_chunk_start:.1f}s "
                f"(total elapsed: {time.monotonic()-t_fn_start:.1f}s)",
                severity="INFO",
            )

            if max_chunks and chunk_number >= max_chunks:
                logger.log_text(
                    f"MAX_CHUNKS={max_chunks} reached – stopping early.",
                    severity="INFO",
                )
                break

        if chunk_number == 0:
            msg = "BigQuery table returned no rows. Aborting."
            logger.log_text(msg, severity="WARNING")
            return jsonify({"success": False, "message": msg}), 200

        elapsed_total = time.monotonic() - t_fn_start
        log_suffix = f" ({elapsed_total:.0f}s total)"
        logger.log_text(
            f"{'DRY RUN complete' if dry_run else 'Upload complete'} "
            + (f"({'logs written' if dry_run_log else 'logs skipped'} in dry run): "
               if dry_run else "")
            + f"{chunk_number} file(s), {total_rows:,} total rows{log_suffix}.",
            severity="INFO",
        )

        return jsonify({
            "success":      True,
            "dry_run":      dry_run,
            "dry_run_log":  dry_run_log,
            "chunks":       chunk_number,
            "total_rows":   total_rows,
        }), 200

    except Exception as exc:
        msg = str(exc)
        logger.log_text(f"run_id={run_id} | {msg}", severity="ERROR")
        # Best-effort: record the failed run for observability.
        try:
            log_export_run(
                run_id=run_id,
                project_id=project_id,
                dataset=dataset,
                source_table=source_table,
                env=env,
                sftp_host=sftp_host,
                sftp_remote_dir=sftp_remote_dir,
                file_name=f"{file_name_base}_chunk*.csv",
                row_count=0,
                status="FAILED",
                export_datetime=time_now,
                export_date=date_now,
                chunk_id=current_chunk_id,
                error_message=msg,
            )
        except Exception:
            pass
        return jsonify({"success": False, "message": msg}), 500
