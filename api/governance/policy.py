"""Configurable observe/enforce policy around SQL shape inspection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .inspector import SqlInspector
from .models import SqlGovernanceDecision, SqlInspection, SqlViolation


@dataclass(frozen=True)
class SqlGovernancePolicy:
    """P0 limits. Values are deliberately independent of DB credentials."""

    enabled: bool = False
    mode: str = "observe"
    max_query_length: int = 10000
    max_joins: int = 15
    max_ctes: int = 8
    max_subquery_depth: int = 5

    def __post_init__(self) -> None:
        if self.mode not in ("observe", "enforce"):
            raise ValueError("SQL_GOVERNANCE_MODE must be observe or enforce")
        for name in ("max_query_length", "max_joins", "max_ctes", "max_subquery_depth"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be a positive integer")


def governance_config_from_config(config: Any) -> SqlGovernancePolicy:
    """Build policy values from ``api.config.Config`` or a test namespace."""

    return SqlGovernancePolicy(
        enabled=bool(getattr(config, "SQL_GOVERNANCE_ENABLED", False)),
        mode=str(getattr(config, "SQL_GOVERNANCE_MODE", "observe")).lower(),
        max_query_length=int(getattr(config, "SQL_GOVERNANCE_MAX_QUERY_LENGTH", 10000)),
        max_joins=int(getattr(config, "SQL_GOVERNANCE_MAX_JOINS", 15)),
        max_ctes=int(getattr(config, "SQL_GOVERNANCE_MAX_CTES", 8)),
        max_subquery_depth=int(getattr(config, "SQL_GOVERNANCE_MAX_SUBQUERY_DEPTH", 5)),
    )


def _violations(inspection: SqlInspection, policy: SqlGovernancePolicy) -> list[SqlViolation]:
    result: list[SqlViolation] = []
    if inspection.parse_error:
        result.append(SqlViolation(
            code="sql_parse_failed",
            severity="critical",
            message="SQL could not be parsed by the governance inspector",
        ))
    if inspection.sql_length > policy.max_query_length:
        result.append(SqlViolation(
            code="sql_too_long", severity="error",
            message="SQL length exceeds configured governance limit",
            value=inspection.sql_length, limit=policy.max_query_length,
        ))
    if inspection.join_count > policy.max_joins:
        result.append(SqlViolation(
            code="sql_too_many_joins", severity="error",
            message="SQL join count exceeds configured governance limit",
            value=inspection.join_count, limit=policy.max_joins,
        ))
    if inspection.cte_count > policy.max_ctes:
        result.append(SqlViolation(
            code="sql_too_many_ctes", severity="error",
            message="SQL CTE count exceeds configured governance limit",
            value=inspection.cte_count, limit=policy.max_ctes,
        ))
    if inspection.max_subquery_depth > policy.max_subquery_depth:
        result.append(SqlViolation(
            code="sql_subquery_depth_exceeded", severity="error",
            message="SQL subquery depth exceeds configured governance limit",
            value=inspection.max_subquery_depth, limit=policy.max_subquery_depth,
        ))
    return result


def evaluate_sql_governance(
    sql: str,
    database_type: Optional[str] = None,
    *,
    policy: Optional[SqlGovernancePolicy] = None,
    phase: str = "generated",
    inspector: Optional[SqlInspector] = None,
) -> SqlGovernanceDecision:
    """Inspect one SQL candidate and apply observe/enforce semantics.

    ``observe`` always returns ``allowed=True``. ``enforce`` rejects only
    error/critical violations. Destructive SQL classification remains owned by
    the existing fail-closed confirmation path and is deliberately not
    duplicated here.
    """

    active = policy or SqlGovernancePolicy()
    if not active.enabled:
        inspection = SqlInspection(sql_length=len(sql or ""), dialect=database_type)
        return SqlGovernanceDecision(
            enabled=False, mode=active.mode, phase=phase, status="disabled", allowed=True,
            inspection=inspection,
        )
    inspection = (inspector or SqlInspector()).inspect(sql, database_type)
    violations = _violations(inspection, active)
    blocking = any(v.severity in ("error", "critical") for v in violations)
    rejected = active.mode == "enforce" and blocking
    return SqlGovernanceDecision(
        enabled=True,
        mode=active.mode,
        phase=phase,
        status="rejected" if rejected else ("observed" if violations else "passed"),
        allowed=not rejected,
        stable_error_code=(
            "sql_parse_failed" if inspection.parse_error else "sql_governance_violation"
        ) if rejected else None,
        inspection=inspection,
        violations=violations,
    )
