"""P0 deterministic SQL governance tests."""

from types import SimpleNamespace

import pytest

from api.config import resolve_sql_governance_configuration
from api.governance import SqlGovernancePolicy, evaluate_sql_governance, inspect_sql


pytestmark = pytest.mark.unit


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
def test_inspector_extracts_common_shape_across_dialects(dialect):
    inspection = inspect_sql(
        "SELECT DISTINCT u.id, COUNT(*) AS total "
        "FROM users u JOIN orders o ON o.user_id = u.id "
        "GROUP BY u.id ORDER BY total DESC LIMIT 10",
        dialect,
    )
    assert inspection.parsed
    assert inspection.statement_count == 1
    assert inspection.join_count == 1
    assert inspection.aggregate_count == 1
    assert inspection.group_by_count == 1
    assert inspection.order_by_count == 1
    assert inspection.distinct_count == 1
    assert inspection.has_limit is True
    assert {"users AS u", "orders AS o"}.issubset(set(inspection.tables))
    assert inspection.signature
    assert inspection.core_signature


def test_inspector_counts_cte_subquery_window_and_columns():
    inspection = inspect_sql(
        "WITH ranked AS (SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS rn "
        "FROM users) SELECT id FROM ranked WHERE id IN (SELECT id FROM users)",
        "postgresql",
    )
    assert inspection.cte_count == 1
    assert inspection.subquery_count >= 2
    assert inspection.window_count == 1
    assert inspection.max_subquery_depth >= 1
    assert inspection.columns


def test_signatures_stable_for_same_shape_and_different_for_literal_sql():
    one = inspect_sql("SELECT * FROM users WHERE id = 1", "postgresql")
    two = inspect_sql("SELECT * FROM users WHERE id = 2", "postgresql")
    assert one.core_signature == two.core_signature
    assert one.signature != two.signature


def test_policy_observe_records_but_does_not_block():
    policy = SqlGovernancePolicy(enabled=True, mode="observe", max_joins=0 + 1)
    decision = evaluate_sql_governance(
        "SELECT * FROM a JOIN b ON a.id = b.id JOIN c ON b.id = c.id",
        "postgresql",
        policy=policy,
    )
    assert decision.status == "observed"
    assert decision.allowed is True
    assert decision.violations[0].code == "sql_too_many_joins"


def test_policy_enforce_rejects_before_execution():
    policy = SqlGovernancePolicy(enabled=True, mode="enforce", max_joins=1)
    decision = evaluate_sql_governance(
        "SELECT * FROM a JOIN b ON a.id = b.id JOIN c ON b.id = c.id",
        "postgresql",
        policy=policy,
    )
    assert decision.status == "rejected"
    assert decision.allowed is False
    assert decision.stable_error_code == "sql_governance_violation"


def test_parse_failure_is_critical_only_when_enabled():
    disabled = evaluate_sql_governance("SELECT (")
    assert disabled.allowed is True
    assert disabled.status == "disabled"

    enforced = evaluate_sql_governance(
        "SELECT (",
        "postgresql",
        policy=SqlGovernancePolicy(enabled=True, mode="enforce"),
    )
    assert enforced.allowed is False
    assert enforced.stable_error_code == "sql_parse_failed"


def test_config_governance_defaults_and_validation():
    defaults = resolve_sql_governance_configuration({})
    assert defaults.enabled is False
    assert defaults.mode == "observe"
    with pytest.raises(ValueError, match="SQL_GOVERNANCE_MODE"):
        resolve_sql_governance_configuration({"SQL_GOVERNANCE_MODE": "block"})
    with pytest.raises(ValueError, match="positive integer"):
        resolve_sql_governance_configuration({"SQL_GOVERNANCE_MAX_JOINS": "0"})


def test_healed_sql_is_evaluated_again():
    """The healing callback contract must govern every candidate, not only the first SQL."""
    calls = []

    class RecordingInspector:
        def inspect(self, sql, database_type=None):
            calls.append(sql)
            return inspect_sql(sql, database_type)

    from api.governance.policy import evaluate_sql_governance as evaluate

    policy = SqlGovernancePolicy(enabled=True, mode="enforce", max_query_length=30)
    evaluate("SELECT * FROM users", "postgresql", policy=policy, phase="generated", inspector=RecordingInspector())
    healed = evaluate(
        "SELECT * FROM users WHERE this_is_a_very_long_column_name = 1",
        "postgresql",
        policy=policy,
        phase="healed",
        inspector=RecordingInspector(),
    )
    assert calls == ["SELECT * FROM users", "SELECT * FROM users WHERE this_is_a_very_long_column_name = 1"]
    assert healed.allowed is False
    assert healed.violations[0].code == "sql_too_long"
