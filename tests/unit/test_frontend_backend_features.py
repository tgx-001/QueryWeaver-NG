"""前端改造所依赖的后端契约回归测试。"""

from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from api.app_factory import create_app
from api.config import Config
from api.core.connection_discovery import DatabaseConnectRequest, build_connection_url
from api.core.result_models import QueryMetadata, QueryResult
from api.history.service import save_query_history
from api.loaders.mysql_loader import MySQLLoader
from api.loaders.snowflake_loader import SnowflakeLoader
from api.routes.database import LegacyDatabaseUrlRequest


pytestmark = pytest.mark.unit


def test_legacy_database_url_payload_remains_parseable():
    assert LegacyDatabaseUrlRequest(url="postgresql://user:pass@host/db").url.endswith("/db")


def test_signup_rejects_mismatched_confirmation_before_database_access():
    client = TestClient(create_app(), raise_server_exceptions=False)
    response = client.post("/api/v1/signup/email", json={
        "firstName": "Test", "lastName": "User", "email": "test@example.com",
        "password": "strong-password", "confirmPassword": "different-password",
    })
    assert response.status_code == 400
    assert response.json()["error"] == "Passwords do not match"


@pytest.mark.parametrize(
    ("database_type", "expected_scheme", "expected_port"),
    [("postgresql", "postgresql", 5432), ("mysql", "mysql", 3306)],
)
def test_connection_builder_encodes_credentials(database_type, expected_scheme, expected_port):
    request = DatabaseConnectRequest(
        database_type=database_type, host="db.internal", username="user@corp",
        password="p@ss:/word", database="sales data",
    )
    url = build_connection_url(request)
    parsed = urlparse(url)
    assert parsed.scheme == expected_scheme
    assert parsed.port == expected_port
    assert "%40" in url and "%2F" in url
    if database_type == "mysql":
        params = MySQLLoader._parse_mysql_url(url)  # pylint: disable=protected-access
        assert params["user"] == "user@corp"
        assert params["password"] == "p@ss:/word"
        assert params["database"] == "sales data"


def test_mysql_sample_query_supports_percent_and_backtick_identifiers():
    class FakeCursor:
        def __init__(self):
            self.query = None
            self.args = "not-called"

        def execute(self, query, args=None):
            self.query = query
            self.args = args

        @staticmethod
        def fetchall():
            return [{"Percent (%) `eligible`": 42}]

    cursor = FakeCursor()
    values = MySQLLoader._execute_sample_query(  # pylint: disable=protected-access
        cursor,
        "school`facts",
        "Percent (%) `eligible`",
        sample_size=3,
    )

    assert "`school``facts`" in cursor.query
    assert "`Percent (%) ``eligible```" in cursor.query
    assert "LIMIT 3" in cursor.query
    assert cursor.args is None
    assert values == [42]


def test_snowflake_connection_builder_supports_schema_warehouse_and_role():
    request = DatabaseConnectRequest(
        database_type="snowflake", account="xy123.ap-southeast-1",
        username="analyst", password="secret@value", database="ANALYTICS",
        schema_name="PUBLIC", warehouse="COMPUTE_WH", role="ANALYST_ROLE",
    )
    url = build_connection_url(request)
    query = parse_qs(urlparse(url).query)
    assert query == {"warehouse": ["COMPUTE_WH"], "role": ["ANALYST_ROLE"]}
    params = SnowflakeLoader._parse_snowflake_url(url)  # pylint: disable=protected-access
    assert params["password"] == "secret@value"
    assert params["role"] == "ANALYST_ROLE"


async def test_successful_query_history_writes_preview_and_safe_csv(monkeypatch, tmp_path):
    class FakeNeo4j:
        def __init__(self):
            self.params = None

        async def run(self, _cypher, **params):
            self.params = params
            return [{"history_id": params["record"]["history_id"]}]

    neo4j = FakeNeo4j()
    monkeypatch.setattr(Config, "QUERY_RESULTS_PATH", str(tmp_path))
    monkeypatch.setattr(Config, "QUERY_HISTORY_PREVIEW_ROWS", 20)
    result = QueryResult(
        sql_query="SELECT value FROM sales",
        results=[{"value": "=2+2"}, {"value": 42}],
        ai_response="完成",
        metadata=QueryMetadata(result_truncated=False),
    )

    saved = await save_query_history(
        "alice@example.com", "alice_sales", "销售额是多少？", result,
        db=SimpleNamespace(neo4j=neo4j),
    )

    assert saved["row_count"] == 2
    assert saved["preview"][0]["value"] == "=2+2"
    csv_path = Path(tmp_path) / neo4j.params["record"]["csv_path"]
    assert csv_path.is_file()
    assert "'=2+2" in csv_path.read_text(encoding="utf-8-sig")
