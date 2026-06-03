-- create_tables.sql
-- Run in BigQuery Console or via:
--   bq query --project_id=c4m-customer-activation --use_legacy_sql=false < schema/create_tables.sql

-- ── 1. cf_fidelity_kpi_export_run ────────────────────────────────────────────
DROP TABLE IF EXISTS `c4m-customer-activation.dev.cf_fidelity_kpi_export_run`;

CREATE TABLE `c4m-customer-activation.dev.cf_fidelity_kpi_export_run`
(
  run_id          STRING    NOT NULL OPTIONS(description="UUID generated for each export invocation. Primary key."),
  export_date     DATE      NOT NULL OPTIONS(description="Date of the export (UTC+1). Partition key and idempotency key."),
  export_datetime DATETIME  NOT NULL OPTIONS(description="Exact timestamp of the export (UTC+1)."),
  source_table    STRING    NOT NULL OPTIONS(description="Fully-qualified BigQuery source table (project.dataset.table)."),
  env             STRING    NOT NULL OPTIONS(description="Runtime environment: dev or prod."),
  sftp_host       STRING    NOT NULL OPTIONS(description="SFTP hostname used for the upload."),
  sftp_remote_dir STRING    NOT NULL OPTIONS(description="Remote directory on the SFTP server where the file was written."),
  file_name       STRING    NOT NULL OPTIONS(description="CSV filename written on the SFTP server."),
  row_count       INT64     NOT NULL OPTIONS(description="Number of rows exported. 0 when status = FAILED."),
  status          STRING    NOT NULL OPTIONS(description="Outcome of the run: SUCCESS or FAILED."),
  chunk_id        INT64              OPTIONS(description="Source chunk_id processed in this log entry. One row per chunk on SUCCESS. NULL if failure occurred before any chunk was read."),
  error_message   STRING            OPTIONS(description="Error description when status = FAILED. NULL on SUCCESS.")
)
PARTITION BY export_date
CLUSTER BY status
OPTIONS(description="One row per chunk uploaded (SUCCESS) or per failed invocation (FAILED). Used for idempotency checks and run-level observability.");

-- ── 2. cf_fidelity_kpi_export_detail ─────────────────────────────────────────
DROP TABLE IF EXISTS `c4m-customer-activation.dev.cf_fidelity_kpi_export_detail`;

CREATE TABLE `c4m-customer-activation.dev.cf_fidelity_kpi_export_detail`
(
  run_id        STRING  NOT NULL OPTIONS(description="FK → cf_fidelity_kpi_export_run.run_id."),
  export_date   DATE    NOT NULL OPTIONS(description="Date of the export (UTC+1). Partition key."),
  chunk_id      INT64            OPTIONS(description="Source chunk_id this record belonged to."),
  row_num       INT64            OPTIONS(description="Source row_num within the chunk."),
  customer_code STRING           OPTIONS(description="Customer identifier extracted from the source row. NULL when not found."),
  row_data      STRING  NOT NULL OPTIONS(description="Full source row serialised as a JSON object.")
)
PARTITION BY export_date
CLUSTER BY run_id
OPTIONS(description="One row per exported record. Linked to cf_fidelity_kpi_export_run via run_id.");
