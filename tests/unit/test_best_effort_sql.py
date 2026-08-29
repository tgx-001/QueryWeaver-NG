"""Bounded read-only SQL fallback contract tests."""

import pytest

from api.agents import best_effort_sql as fallback
from api.agents.best_effort_sql import (
    BestEffortSqlGenerator,
    BestEffortSqlRequest,
    BestEffortSqlResult,
    deterministic_schema_probe,
    validate_read_only_sql,
)
from api.config import Config


ROWS = [
    [
        "orders", "Orders", "Foreign keys: []",
        [
            {"columnName": "id", "keyType": "PRIMARY KEY", "dataType": "int"},
            {"columnName": "amount", "dataType": "decimal"},
        ],
    ],
]


def request() -> BestEffortSqlRequest:
    return BestEffortSqlRequest(
        question="show order ids",
        instructions="",
        schema_text=fallback.schema_text_from_rows(ROWS),
        dialect="mysql",
        failure_summary="analysis_error",
        known_tables=("orders",),
    )


def test_read_only_validator_rejects_constant_write_and_unknown_table():
    with pytest.raises(ValueError):
        validate_read_only_sql("SELECT 1", "mysql", ("orders",))
    with pytest.raises(ValueError):
        validate_read_only_sql("DELETE FROM orders", "mysql", ("orders",))
    with pytest.raises(ValueError):
        validate_read_only_sql("SELECT id FROM customers", "mysql", ("orders",))
    with pytest.raises(ValueError):
        validate_read_only_sql(
            "SELECT private_note FROM orders", "mysql", ("orders",), ("id",),
        )


def test_deterministic_probe_uses_real_primary_column_and_mysql_quotes():
    assert deterministic_schema_probe(ROWS, "mysql") == (
        "SELECT `id` FROM `orders` LIMIT 100"
    )


@pytest.mark.asyncio
async def test_generator_uses_one_shot_structured_calls_and_format_retry(monkeypatch):
    responses = iter([
        "not-json",
        '{"sql_query":"SELECT id FROM orders"}',
    ])
    calls = []
    sleeps = []

    async def fake_completion(messages, model, api_key, **kwargs):
        calls.append((messages, model, api_key, kwargs))
        return next(responses)

    async def fake_sleep(policy, retry_number):
        sleeps.append((policy.total_attempts, retry_number))

    monkeypatch.setattr(fallback, "run_completion", fake_completion)
    monkeypatch.setattr(fallback, "sleep_for_retry", fake_sleep)
    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True)

    result = await BestEffortSqlGenerator(
        custom_model="test-model", custom_api_key="test-key",
    ).generate(request())

    assert result == BestEffortSqlResult(
        "SELECT id FROM orders", "model", 2,
    )
    assert len(calls) == 2
    assert all(call[3]["application_retries"] is False for call in calls)
    assert all(call[3]["response_format"] is fallback.BestEffortSqlResponse for call in calls)
    assert sleeps == [(2, 1)]


@pytest.mark.asyncio
async def test_generator_recovers_exact_fenced_sql_after_two_format_failures(monkeypatch):
    async def fake_completion(*_args, **_kwargs):
        return "```sql\nSELECT id FROM orders\n```"

    async def fake_sleep(*_args):
        return None

    monkeypatch.setattr(fallback, "run_completion", fake_completion)
    monkeypatch.setattr(fallback, "sleep_for_retry", fake_sleep)
    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True)

    result = await BestEffortSqlGenerator().generate(request())

    assert result.method == "recovered"
    assert result.sql_query == "SELECT id FROM orders"
    assert result.attempts == 2
