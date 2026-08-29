"""Pydantic models for SQL governance metadata."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class SqlInspection(BaseModel):
    """Deterministic, secret-free features extracted from SQL AST."""

    sql_length: int = 0
    dialect: Optional[str] = None
    statement_count: int = 0
    root_types: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    join_count: int = 0
    cte_count: int = 0
    subquery_count: int = 0
    max_subquery_depth: int = 0
    aggregate_count: int = 0
    group_by_count: int = 0
    order_by_count: int = 0
    window_count: int = 0
    distinct_count: int = 0
    has_limit: bool = False
    signature: str = ""
    core_signature: str = ""
    parse_error: Optional[str] = None

    @property
    def parsed(self) -> bool:
        """Whether sqlglot parsed every statement."""

        return self.parse_error is None


class SqlViolation(BaseModel):
    """One policy violation, without embedding the original SQL text."""

    code: str
    severity: Literal["warning", "error", "critical"]
    message: str
    value: Any = None
    limit: Any = None


class SqlGovernanceDecision(BaseModel):
    """Policy result returned before a SQL statement reaches a loader."""

    enabled: bool
    mode: Literal["observe", "enforce"]
    phase: str = "generated"
    status: Literal["disabled", "passed", "observed", "rejected"]
    allowed: bool
    stable_error_code: Optional[str] = None
    inspection: SqlInspection
    violations: list[SqlViolation] = Field(default_factory=list)

    @property
    def has_blocking_violation(self) -> bool:
        """Whether error/critical violations are present."""

        return any(v.severity in ("error", "critical") for v in self.violations)

    def to_event(self) -> dict[str, Any]:
        """Return a compact SSE-safe event payload."""

        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "phase": self.phase,
            "status": self.status,
            "allowed": self.allowed,
            "stable_error_code": self.stable_error_code,
            "inspection": self.inspection.model_dump(exclude={"parse_error"}),
            "violations": [violation.model_dump() for violation in self.violations],
        }
