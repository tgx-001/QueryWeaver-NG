"""sqlglot-based SQL shape inspection."""
# SQL parsing is an untrusted input boundary; diagnostics are intentionally
# broad and normalized before they leave this module.
# pylint: disable=broad-exception-caught,too-many-locals

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Iterable, Optional

import sqlglot
from sqlglot import exp

from .models import SqlInspection

logger = logging.getLogger(__name__)

_DIALECTS = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "mysql": "mysql",
    "snowflake": "snowflake",
}


def _dialect_name(database_type: Optional[str]) -> Optional[str]:
    if not database_type:
        return None
    return _DIALECTS.get(database_type.strip().lower(), database_type.strip().lower())


def _safe_error(exc: BaseException) -> str:
    """Do not expose SQL/connection data in parse errors."""

    message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    message = re.sub(r"(?i)(password|api[_-]?key|token|secret)\s*[=:]\s*[^\s]+", r"\1=[redacted]", message)
    return message[:240]


def _node_count(nodes: Iterable[Any], node_type: Any) -> int:
    return sum(1 for node in nodes if isinstance(node, node_type))


def _subquery_depth(node: Any, depth: int = 0) -> int:
    """Calculate maximum nested ``Subquery`` depth for an expression tree."""

    if not isinstance(node, exp.Expression):
        return depth
    current = depth + 1 if isinstance(node, exp.Subquery) else depth
    child_depths = [_subquery_depth(child, current) for child in node.args.values()]
    for child in node.args.values():
        if isinstance(child, list):
            child_depths.extend(_subquery_depth(item, current) for item in child)
    return max([current, *child_depths], default=current)


def _normalized_sql(statement: Any, dialect: Optional[str], *, mask_literals: bool) -> str:
    """Produce stable SQL text for hashing, never returned to clients."""

    expression = statement
    if mask_literals:
        def mask(node):
            if isinstance(node, exp.Literal):
                return exp.Placeholder() if node.is_string else exp.Literal.number("0")
            return node
        expression = statement.transform(mask)
    try:
        return re.sub(r"\s+", " ", expression.sql(dialect=dialect, normalize=True)).strip().lower()
    except Exception:  # pragma: no cover - sqlglot expression fallback
        return re.sub(r"\s+", " ", str(expression)).strip().lower()


class SqlInspector:
    """Extract deterministic shape features from one or more SQL statements."""

    def inspect(self, sql: str, database_type: Optional[str] = None) -> SqlInspection:
        text = sql or ""
        dialect = _dialect_name(database_type)
        base = {
            "sql_length": len(text),
            "dialect": dialect,
        }
        if not text.strip():
            return SqlInspection(**base, parse_error="empty_sql")

        try:
            statements = [stmt for stmt in sqlglot.parse(text, read=dialect) if stmt is not None]
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # Hashing the raw query is still safe: only a short digest leaves
            # this module, and it lets operators correlate repeated failures.
            signature = hashlib.sha256(text.strip().encode()).hexdigest()[:16]
            return SqlInspection(
                **base,
                signature=signature,
                core_signature=signature,
                parse_error=_safe_error(exc),
            )

        roots = [type(statement).__name__.upper() for statement in statements]
        all_nodes = [node for statement in statements for node in statement.walk()]
        tables = sorted({node.sql(dialect=dialect) for node in all_nodes if isinstance(node, exp.Table)})
        columns = sorted({node.sql(dialect=dialect) for node in all_nodes if isinstance(node, exp.Column)})
        normalized = "\\n".join(_normalized_sql(statement, dialect, mask_literals=False) for statement in statements)
        core_sql = "\\n".join(_normalized_sql(statement, dialect, mask_literals=True) for statement in statements)
        signature = hashlib.sha256(normalized.encode()).hexdigest()[:16]
        core_signature = hashlib.sha256(core_sql.encode()).hexdigest()[:16]
        return SqlInspection(
            **base,
            statement_count=len(statements),
            root_types=roots,
            tables=tables,
            columns=columns,
            join_count=_node_count(all_nodes, exp.Join),
            cte_count=_node_count(all_nodes, exp.CTE),
            # sqlglot represents a scalar/IN subquery as ``Subquery`` but a
            # CTE body as a nested ``Select``. Counting nested Select nodes
            # gives one consistent semantic measure across dialects.
            subquery_count=max(
                _node_count(all_nodes, exp.Select) - len(statements),
                _node_count(all_nodes, exp.Subquery),
            ),
            max_subquery_depth=max((_subquery_depth(statement) for statement in statements), default=0),
            aggregate_count=_node_count(all_nodes, exp.AggFunc),
            group_by_count=_node_count(all_nodes, exp.Group),
            order_by_count=_node_count(all_nodes, exp.Order),
            window_count=_node_count(all_nodes, exp.Window),
            distinct_count=_node_count(all_nodes, exp.Distinct),
            has_limit=any(isinstance(node, exp.Limit) for node in all_nodes),
            signature=signature,
            core_signature=core_signature,
        )


def inspect_sql(sql: str, database_type: Optional[str] = None) -> SqlInspection:
    """Functional shorthand for :class:`SqlInspector`."""

    return SqlInspector().inspect(sql, database_type)
