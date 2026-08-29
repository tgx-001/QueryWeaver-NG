"""Contract tests for the injected SQL runner capability."""

import time

import pytest

from api.capabilities import (
    DialectRegistry,
    LoaderSqlRunner,
    OpaqueConnectionRegistry,
    QueryRows,
    SqlExecutionError,
)


class FakeLoader:
    """Synchronous loader fixture used without a real database."""

    result = QueryRows([{"id": 1}, {"id": 2}, {"id": 3}])
    delay_seconds = 0.0
    failure = None
    calls = []

    @classmethod
    def execute_sql_query(cls, sql_query, db_url):
        cls.calls.append((sql_query, db_url))
        if cls.delay_seconds:
            time.sleep(cls.delay_seconds)
        if cls.failure is not None:
            raise cls.failure
        return cls.result


def _runner(database_type="postgresql", *, read_only=True):
    registry = OpaqueConnectionRegistry()
    url = f"{database_type}://user:password@db.example/sales"
    reference = registry.register(url)
    runner = LoaderSqlRunner(
        FakeLoader,
        reference,
        registry,
        DialectRegistry().get(database_type),
        read_only=read_only,
    )
    FakeLoader.calls = []
    FakeLoader.delay_seconds = 0.0
    FakeLoader.failure = None
    return runner, registry, url


@pytest.mark.parametrize("database_type", ["postgresql", "mysql", "snowflake"])
async def test_select_uses_opaque_connection_and_supports_all_dialects(database_type):
    runner, registry, url = _runner(database_type)

    rows = await runner.execute("SELECT 1")

    assert isinstance(rows, QueryRows)
    assert rows == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert FakeLoader.calls == [("SELECT 1", url)]
    assert runner.capability_metadata == {
        "dialect": database_type,
        "read_only": True,
        "cooperative_cancellation": False,
    }
    assert url not in repr(runner)
    assert registry.to_dict()["count"] == 1


async def test_result_is_truncated_with_query_rows_metadata():
    runner, _registry, _url = _runner()

    rows = await runner.execute("SELECT id FROM users", max_rows=2)

    assert rows == [{"id": 1}, {"id": 2}]
    assert rows.truncated is True
    assert rows.row_limit == 2


async def test_existing_query_rows_metadata_is_preserved():
    runner, _registry, _url = _runner()
    FakeLoader.result = QueryRows([{"id": 1}], truncated=True, row_limit=1)

    rows = await runner.execute("SELECT id FROM users")

    assert rows.truncated is True
    assert rows.row_limit == 1
    FakeLoader.result = QueryRows([{"id": 1}, {"id": 2}, {"id": 3}])


async def test_read_only_runner_rejects_write_without_resolving_or_calling_loader():
    runner, registry, _url = _runner()

    with pytest.raises(SqlExecutionError) as exc_info:
        await runner.execute("DELETE FROM users")

    assert exc_info.value.code == "write_sql_blocked"
    assert FakeLoader.calls == []
    assert registry.to_dict()["count"] == 1


async def test_explicit_write_capability_allows_write_statement():
    runner, _registry, _url = _runner(read_only=False)

    rows = await runner.execute("DELETE FROM users")

    assert rows == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert FakeLoader.calls[0][0] == "DELETE FROM users"


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("", "invalid_sql"),
        ("SELECT 1; SELECT 2", "multiple_sql_statements"),
        ("not valid sql !!!", "sql_parse_failed"),
    ],
)
async def test_validation_is_fail_closed_before_connection_resolution(sql, code):
    runner, registry, _url = _runner()

    with pytest.raises(SqlExecutionError) as exc_info:
        await runner.execute(sql)

    assert exc_info.value.code == code
    assert FakeLoader.calls == []
    assert registry.to_dict()["count"] == 1


@pytest.mark.parametrize(
    ("timeout_seconds", "max_rows", "code"),
    [(0, None, "invalid_timeout"), (None, 0, "invalid_max_rows"), ("fast", None, "invalid_timeout")],
)
async def test_parameter_validation_returns_stable_errors(timeout_seconds, max_rows, code):
    runner, _registry, _url = _runner()

    with pytest.raises(SqlExecutionError) as exc_info:
        await runner.execute("SELECT 1", timeout_seconds=timeout_seconds, max_rows=max_rows)

    assert exc_info.value.code == code
    assert FakeLoader.calls == []


async def test_timeout_reports_non_cooperative_cancellation_without_private_details():
    runner, _registry, url = _runner()
    FakeLoader.delay_seconds = 0.05
    secret_sql = "SELECT password FROM users"

    with pytest.raises(SqlExecutionError) as exc_info:
        await runner.execute(secret_sql, timeout_seconds=0.001)

    error = exc_info.value
    assert error.code == "query_timeout"
    assert error.retryable is True
    assert runner.cooperative_cancellation is False
    assert "underlying driver cancellation" in error.public_message
    assert url not in repr(error)
    assert secret_sql not in repr(error)
    assert error.to_dict() == {
        "code": "query_timeout",
        "retryable": True,
        "public_message": error.public_message,
    }


async def test_connection_and_query_errors_are_stable_and_do_not_leak_details():
    runner, registry, url = _runner()
    registry.remove(runner.connection_ref)
    with pytest.raises(SqlExecutionError) as missing:
        await runner.execute("SELECT 1")
    assert missing.value.code == "connection_resolve_failed"
    assert url not in repr(missing.value)

    runner, _registry, url = _runner()
    FakeLoader.failure = RuntimeError(f"driver exploded for {url} SELECT secret")
    with pytest.raises(SqlExecutionError) as failed:
        await runner.execute("SELECT secret")
    assert failed.value.code == "query_execution_failed"
    assert "driver exploded" not in repr(failed.value)
    assert url not in repr(failed.value)
    assert "SELECT secret" not in repr(failed.value)


async def test_invalid_loader_result_is_rejected_without_raw_result_details():
    runner, _registry, _url = _runner()
    FakeLoader.result = object()

    with pytest.raises(SqlExecutionError) as exc_info:
        await runner.execute("SELECT 1")

    assert exc_info.value.code == "invalid_query_result"
    FakeLoader.result = QueryRows([{"id": 1}, {"id": 2}, {"id": 3}])
