"""同步数据库加载器的有界 SQL 结果测试。"""

import pytest

from api.config import Config
from api.loaders.postgres_loader import PostgresLoader

pytestmark = pytest.mark.unit


def test_postgres_fetches_only_limit_plus_sentinel(monkeypatch):
    class Cursor:
        description = [("id",)]
        rowcount = 3
        requested = None

        def execute(self, _sql):
            return None

        def fetchmany(self, size):
            self.requested = size
            return [(1,), (2,), (3,)]

        def close(self):
            return None

    class Connection:
        def __init__(self):
            self.cursor_value = Cursor()

        def cursor(self):
            return self.cursor_value

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    connection = Connection()
    monkeypatch.setattr(Config, "QUERY_MAX_ROWS", 2)
    monkeypatch.setattr("api.loaders.postgres_loader.psycopg2.connect", lambda _url: connection)

    rows = PostgresLoader.execute_sql_query("SELECT id FROM items", "postgresql://test")

    assert rows == [{"id": 1}, {"id": 2}]
    assert rows.truncated is True
    assert rows.row_limit == 2
    assert connection.cursor_value.requested == 3
