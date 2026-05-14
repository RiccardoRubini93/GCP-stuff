import json
import pytest
from unittest.mock import MagicMock, patch
from main import count_table_rows


# ---------------------------------------------------------------------------
# Helper: crea un mock di flask.Request
# ---------------------------------------------------------------------------
def make_request(method="GET", args=None, json_body=None):
    req = MagicMock()
    req.method = method
    req.args = args or {}
    req.get_json = MagicMock(return_value=json_body)
    return req



# ---------------------------------------------------------------------------
# Test count_table_rows
# ---------------------------------------------------------------------------
def _make_bq_mock(row_count: int):
    """Costruisce un mock della catena bigquery.Client → query → result."""
    mock_row = MagicMock()
    mock_row.__getitem__ = MagicMock(return_value=row_count)  # row[0]

    mock_job = MagicMock()
    mock_job.result.return_value = iter([mock_row])

    mock_client = MagicMock()
    mock_client.query.return_value = mock_job

    return mock_client


class TestCountTableRows:
    def test_options_returns_204(self):
        """OPTIONS → 204 No Content (CORS preflight)"""
        req = make_request("OPTIONS")
        body, status, _ = count_table_rows(req)
        assert status == 204

    def test_get_returns_405(self):
        """GET → 405 Method Not Allowed"""
        req = make_request("GET")
        body, status, _ = count_table_rows(req)
        assert status == 405

    def test_missing_table_param(self):
        """POST senza 'table' → 400"""
        req = make_request("POST", json_body={})
        body, status, _ = count_table_rows(req)
        assert status == 400
        data = json.loads(body)
        assert "error" in data

    def test_empty_body(self):
        """POST con body vuoto → 400"""
        req = make_request("POST", json_body=None)
        body, status, _ = count_table_rows(req)
        assert status == 400

    def test_invalid_table_name_sql_injection(self):
        """Nome tabella con caratteri speciali → 400"""
        req = make_request("POST", json_body={"table": "users; DROP TABLE users;--"})
        body, status, _ = count_table_rows(req)
        assert status == 400
        data = json.loads(body)
        assert "error" in data

    def test_invalid_table_name_dot(self):
        """Nome tabella con punto → 400"""
        req = make_request("POST", json_body={"table": "dataset.table"})
        body, status, _ = count_table_rows(req)
        assert status == 400

    def test_success_returns_row_count(self):
        """POST valido → 200 con row_count corretto"""
        mock_client = _make_bq_mock(row_count=1234)
        with patch("main.bigquery.Client", return_value=mock_client):
            req = make_request("POST", json_body={"table": "my_table"})
            body, status, _ = count_table_rows(req)

        assert status == 200
        data = json.loads(body)
        assert data["row_count"] == 1234
        assert data["table"] == "my_table"
        assert data["project"] == "jit-training-dma"
        assert data["dataset"] == "accademy_riccardo"

    def test_success_query_uses_full_ref(self):
        """La query inviata a BigQuery usa il riferimento completo progetto.dataset.tabella"""
        mock_client = _make_bq_mock(row_count=0)
        with patch("main.bigquery.Client", return_value=mock_client):
            req = make_request("POST", json_body={"table": "orders"})
            count_table_rows(req)

        called_query = mock_client.query.call_args[0][0]
        assert "jit-training-dma" in called_query
        assert "accademy_riccardo" in called_query
        assert "orders" in called_query

    def test_bigquery_error_returns_500(self):
        """Errore BigQuery → 500 con messaggio di errore"""
        mock_client = MagicMock()
        mock_client.query.side_effect = Exception("BQ connection failed")
        with patch("main.bigquery.Client", return_value=mock_client):
            req = make_request("POST", json_body={"table": "my_table"})
            body, status, _ = count_table_rows(req)

        assert status == 500
        data = json.loads(body)
        assert "error" in data
