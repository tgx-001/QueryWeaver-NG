"""Deterministic AST semantic checker tests."""

import pytest

from api.semantic import SemanticChecker
from api.semantic.models import (
    SemanticIntent,
    SemanticMetric,
    SemanticPredicate,
    SemanticProjection,
    SemanticSource,
)

pytestmark = pytest.mark.unit


SOURCE = SemanticSource(kind="question", source_id="test")


def projection(name, expression=None):
    return SemanticProjection(
        expression_kind="column",
        requested_name=name,
        resolved_expression=expression or name,
        source=SOURCE,
    )


def test_projection_grain_aggregate_filter_order_and_join_pass():
    intent = SemanticIntent(
        projections=(projection("month"), projection("total")),
        group_by=("month",),
        metrics=(SemanticMetric(name="total", aggregation="sum", source=SOURCE),),
        predicates=(SemanticPredicate(subject="status", operator="=", value="paid", source=SOURCE),),
        ordering=("total DESC",),
        limit=1,
        required_entities=("orders",),
        confidence=0.9,
    )
    result = SemanticChecker().check(
        "SELECT month, SUM(amount) AS total FROM orders "
        "WHERE status = 'paid' GROUP BY month ORDER BY total DESC LIMIT 1",
        intent,
        dialect="mysql",
    )
    assert result.status == "pass"
    assert result.parsed is True
    assert not result.violations


def test_checker_reports_projection_grain_and_filter_errors():
    intent = SemanticIntent(
        projections=(projection("customer_id"), projection("name")),
        group_by=("customer_id",),
        predicates=(SemanticPredicate(subject="status", operator="=", value="paid", source=SOURCE),),
        confidence=0.9,
    )
    result = SemanticChecker().check(
        "SELECT customer_id FROM orders GROUP BY order_id",
        intent,
    )
    rules = {violation.rule_id for violation in result}
    assert "semantic.projection.coverage" in rules
    assert "semantic.grain.match" in rules
    assert "semantic.filter.coverage" in rules
    assert result.status == "error"


def test_checker_reports_distinct_and_time_scope():
    intent = SemanticIntent(
        metrics=(SemanticMetric(
            name="customers", formula="COUNT(DISTINCT customer_id)", aggregation="count", source=SOURCE,
        ),),
        predicates=(SemanticPredicate(
            subject="created_at", operator="BETWEEN", value_type="date", scope="subquery", source=SOURCE,
        ),),
        confidence=0.9,
    )
    result = SemanticChecker().check(
        "SELECT COUNT(customer_id) FROM (SELECT customer_id FROM orders) q",
        intent,
    )
    rules = {violation.rule_id for violation in result}
    assert "semantic.aggregate.match" in rules
    assert "semantic.filter.coverage" in rules or "semantic.time.scope" in rules


def test_checker_is_observe_first_for_parse_failure_and_boolean_scope():
    intent = SemanticIntent(
        predicates=(
            SemanticPredicate(subject="a", operator="=", source=SOURCE),
            SemanticPredicate(subject="b", operator="=", source=SOURCE),
        ),
        confidence=0.9,
    )
    malformed = SemanticChecker().check("SELECT FROM", intent)
    assert malformed.parsed is False
    assert malformed.status == "warning"
    mixed = SemanticChecker().check("SELECT id FROM t WHERE a = 1 OR b = 2 AND c = 3", intent)
    assert any(item.rule_id == "semantic.boolean.precedence" for item in mixed)
    assert mixed.status == "warning"


def test_checker_join_multiplicity_is_warning_not_rejection():
    intent = SemanticIntent(
        metrics=(SemanticMetric(name="orders", aggregation="count", source=SOURCE),),
        required_entities=("customers", "orders"),
        confidence=0.9,
    )
    result = SemanticChecker().check(
        "SELECT COUNT(*) FROM customers c JOIN orders o ON o.customer_id = c.id",
        intent,
    )
    assert result.status == "warning"
    assert any(item.rule_id == "semantic.join.multiplicity" for item in result)
