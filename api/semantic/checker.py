"""Deterministic, observe-first SQL checks against :mod:`semantic.models`."""
# The checker keeps one explicit violation constructor so rule metadata stays
# visible at call sites; its argument count is intentional.
# pylint: disable=too-many-arguments

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Literal

import sqlglot
from sqlglot import expressions as exp
from pydantic import BaseModel, ConfigDict, Field

from .models import SemanticIntent, SemanticPredicate, SemanticViolation


def _norm(value: Any) -> str:
    """Normalize identifiers/expressions for conservative textual matching."""

    text = str(value or "").strip().lower()
    text = text.replace("`", "").replace('"', "").replace("[", "").replace("]", "")
    return re.sub(r"\s+", "", text)


def _last_identifier(value: Any) -> str:
    return _norm(value).split(".")[-1]


def _safe_sql(value: Any, limit: int = 768) -> str:
    text = str(value or "")
    text = re.sub(
        r"(?i)(\b(?:password|passwd|api[_-]?key|secret|token|authorization)\b\s*[=:]\s*)[^\s,;]+",
        r"\1[redacted]",
        text,
    )
    return text[:limit]


def _dialect_name(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().lower()
    return {"postgresql": "postgres", "mariadb": "mysql"}.get(value, value)


def _select_node(tree: exp.Expression) -> exp.Select | None:
    if isinstance(tree, exp.Select):
        return tree
    return tree.find(exp.Select)


def _select_expressions(select: exp.Select | None) -> list[exp.Expression]:
    if select is None:
        return []
    return list(select.expressions or [])


def _expression_names(expression: exp.Expression) -> set[str]:
    names = {_norm(expression.sql())}
    alias = getattr(expression, "alias", None)
    if alias:
        names.add(_norm(alias))
    if isinstance(expression, exp.Column):
        names.add(_last_identifier(expression.name))
    return {item for item in names if item}


def _table_names(tree: exp.Expression) -> set[str]:
    result: set[str] = set()
    for table in tree.find_all(exp.Table):
        if table.name:
            result.add(_last_identifier(table.name))
    return result


def _where_expression(select: exp.Select | None) -> exp.Expression | None:
    where = select.args.get("where") if select is not None else None
    return where.this if where is not None else None


def _having_expression(select: exp.Select | None) -> exp.Expression | None:
    having = select.args.get("having") if select is not None else None
    return having.this if having is not None else None


def _contains_text(expression: exp.Expression | None, text: str) -> bool:
    if expression is None:
        return False
    target = _last_identifier(text)
    return any(target == _last_identifier(column.name) for column in expression.find_all(exp.Column))


def _operator_tokens(operator: str) -> tuple[str, ...]:
    normalized = _norm(operator)
    aliases = {
        "eq": ("=", "=="),
        "equals": ("=", "=="),
        "neq": ("!=", "<>", "not="),
        "gt": (">",),
        "gte": (">=",),
        "lt": ("<",),
        "lte": ("<=",),
        "contains": ("like",),
    }
    return aliases.get(normalized, (str(operator).strip().lower(),))


def _predicate_scope_expression(
    predicate: SemanticPredicate,
    select: exp.Select | None,
) -> exp.Expression | None:
    if predicate.scope == "group":
        return _having_expression(select)
    if predicate.scope == "subquery":
        if select is None:
            return None
        for node in select.find_all(exp.Subquery):
            nested = node.this
            nested_select = _select_node(nested)
            candidate = _where_expression(nested_select)
            if candidate is not None and _contains_text(candidate, predicate.subject):
                return candidate
        return None
    return _where_expression(select)


def _contains_aggregate(tree: exp.Expression) -> set[str]:
    names: set[str] = set()
    aggregate_types = (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)
    for node in tree.find_all(aggregate_types):
        names.add(node.key.lower())
    return names


class SemanticCheckResult(BaseModel):
    """Result returned by :class:`SemanticChecker`.

    It is iterable for callers that only need a list of violations, while the
    named properties retain status and parse metadata for pipeline adapters.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["pass", "warning", "error"]
    violations: tuple[SemanticViolation, ...] = Field(default=(), max_length=128)
    parsed: bool = False
    dialect: str | None = None
    mode: Literal["observe", "enforce"] = "observe"

    @property
    def is_valid(self) -> bool:
        """Whether no clear semantic error was observed."""

        return self.status != "error"

    @property
    def errors(self) -> tuple[SemanticViolation, ...]:
        return tuple(v for v in self.violations if v.severity == "error")

    @property
    def warnings(self) -> tuple[SemanticViolation, ...]:
        return tuple(v for v in self.violations if v.severity == "warning")

    def __iter__(self) -> Iterator[SemanticViolation]:
        return iter(self.violations)

    def __len__(self) -> int:
        return len(self.violations)

    def __getitem__(self, item: int) -> SemanticViolation:
        return self.violations[item]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "parsed": self.parsed,
            "dialect": self.dialect,
            "mode": self.mode,
            "violations": [item.model_dump() for item in self.violations],
        }


class SemanticChecker:
    """Run deterministic checks without making an LLM call or rejecting SQL.

    ``mode`` is retained in the result for future routing.  The checker itself
    always returns observations; callers decide whether an ``error`` should be
    enforced.  Unprovable conditions are emitted as warnings by design.
    """

    def __init__(self, *, mode: Literal["observe", "enforce"] = "observe"):
        if mode not in {"observe", "enforce"}:
            raise ValueError("mode must be 'observe' or 'enforce'")
        self.mode = mode

    def check(
        self,
        sql: str,
        intent: SemanticIntent | Mapping[str, Any],
        *,
        dialect: str | None = None,
        schema: Any = None,
    ) -> SemanticCheckResult:
        """Check SQL against intent; return warnings when proof is unavailable."""

        del schema  # Schema consistency remains SQL Governance's responsibility.
        violations: list[SemanticViolation] = []
        try:
            semantic_intent = (
                intent if isinstance(intent, SemanticIntent)
                else SemanticIntent.model_validate(intent)
            )
        except (TypeError, ValueError) as exc:
            return self._result([
                self._violation(
                    "semantic.intent.invalid", "warning", "$",
                    str(exc), "Intent could not be validated; semantic checks were skipped.",
                )
            ], parsed=False, dialect=_dialect_name(dialect))

        if not str(sql or "").strip():
            return self._result([
                self._violation(
                    "semantic.sql.missing", "warning", "sql_query", None,
                    "SQL is empty, so semantic conformance cannot be determined.",
                )
            ], parsed=False, dialect=_dialect_name(dialect))

        read_dialect = _dialect_name(dialect)
        try:
            tree = sqlglot.parse_one(sql, read=read_dialect)
        except (sqlglot.errors.ParseError, ValueError, TypeError) as exc:
            return self._result([
                self._violation(
                    "semantic.sql.parse", "warning", "sql_query", _safe_sql(exc),
                    "SQL could not be parsed by sqlglot; defer syntax enforcement to SQL Governance.",
                )
            ], parsed=False, dialect=read_dialect)

        select = _select_node(tree)
        violations.extend(self._check_projection(select, semantic_intent))
        violations.extend(self._check_grain(select, semantic_intent))
        violations.extend(self._check_aggregate(tree, semantic_intent))
        violations.extend(self._check_filters(select, semantic_intent))
        violations.extend(self._check_order_limit(select, semantic_intent))
        violations.extend(self._check_join(tree, semantic_intent))
        violations.extend(self._check_boolean_precedence(select, semantic_intent))
        violations.extend(self._check_time_scope(tree, select, semantic_intent))
        return self._result(violations, parsed=True, dialect=read_dialect)

    # Friendly aliases for stage adapters and tests.
    check_sql = check
    validate = check

    def _result(
        self,
        violations: Sequence[SemanticViolation],
        *,
        parsed: bool,
        dialect: str | None,
    ) -> SemanticCheckResult:
        items = tuple(violations)
        status: Literal["pass", "warning", "error"] = "pass"
        if any(item.severity == "error" for item in items):
            status = "error"
        elif items:
            status = "warning"
        return SemanticCheckResult(
            status=status,
            violations=items,
            parsed=parsed,
            dialect=dialect,
            mode=self.mode,
        )

    @staticmethod
    def _violation(
        rule_id: str,
        severity: Literal["info", "warning", "error"],
        intent_path: str,
        sql_evidence: Any,
        message: str,
        *,
        repairable: bool = False,
    ) -> SemanticViolation:
        return SemanticViolation(
            rule_id=rule_id,
            severity=severity,
            intent_path=intent_path,
            sql_evidence=_safe_sql(sql_evidence) if sql_evidence else None,
            message_for_model=message,
            repairable=repairable,
        )

    def _check_projection(
        self, select: exp.Select | None, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        expected = intent.projections
        if not expected:
            return []
        actual = _select_expressions(select)
        if not actual:
            return [self._violation(
                "semantic.projection.coverage", "error", "projections",
                None, "The SQL has no SELECT projection for a requested output.", repairable=True,
            )]
        result: list[SemanticViolation] = []
        if any(isinstance(item, exp.Star) for item in actual):
            result.append(self._violation(
                "semantic.projection.coverage", "warning", "projections",
                "*", "SELECT * prevents proving that requested output columns are exact.", repairable=True,
            ))
        if len(actual) < len(expected):
            result.append(self._violation(
                "semantic.projection.coverage", "error", "projections",
                select.sql() if select else None,
                f"SQL returns {len(actual)} projection(s), but the intent requests {len(expected)}.",
                repairable=True,
            ))
        if len(actual) > len(expected):
            result.append(self._violation(
                "semantic.projection.coverage", "error", "projections",
                select.sql() if select else None,
                f"SQL returns unrelated extra projection(s); expected {len(expected)} output(s).",
                repairable=True,
            ))
        for index, projection in enumerate(expected):
            if index >= len(actual) or isinstance(actual[index], exp.Star):
                continue
            names = _expression_names(actual[index])
            requested = _norm(projection.requested_name)
            resolved = _norm(projection.resolved_expression)
            if requested not in names and (not resolved or resolved not in names):
                result.append(self._violation(
                    "semantic.projection.coverage", "error",
                    f"projections[{index}]", actual[index].sql(),
                    f"Requested projection '{projection.requested_name}' is not covered by the SQL expression.",
                    repairable=True,
                ))
        return result

    def _check_grain(
        self, select: exp.Select | None, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        expected = tuple(intent.group_by or intent.entity_grain)
        actual_group = list((select.args.get("group").expressions if select and select.args.get("group") else []) or [])
        if not expected and not actual_group:
            return []
        result: list[SemanticViolation] = []
        actual_text = {_last_identifier(item.sql()) for item in actual_group}
        if expected and not actual_group:
            result.append(self._violation(
                "semantic.grain.match", "error", "group_by",
                select.sql() if select else None,
                "The requested result grain is not represented by GROUP BY.", repairable=True,
            ))
        for item in expected:
            if _last_identifier(item) not in actual_text:
                result.append(self._violation(
                    "semantic.grain.match", "error", "group_by", select.sql() if select else None,
                    f"Requested grain field '{item}' is absent from GROUP BY.", repairable=True,
                ))
        if not expected and actual_group:
            result.append(self._violation(
                "semantic.grain.match", "warning", "group_by", select.sql() if select else None,
                "SQL groups rows although the intent does not specify a grouping grain.", repairable=True,
            ))
        return result

    def _check_aggregate(
        self, tree: exp.Expression, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        expected = [str(metric.aggregation or "").lower() for metric in intent.metrics if metric.aggregation]
        if not expected:
            return []
        actual = _contains_aggregate(tree)
        result: list[SemanticViolation] = []
        for aggregation in expected:
            normalized = aggregation.replace("distinct", "").strip()
            aliases = {
                "percentage": {"sum", "count", "avg"},
                "ratio": {"sum", "count", "avg"},
                "rate": {"sum", "count", "avg"},
            }
            accepted = aliases.get(normalized, {normalized})
            if not actual.intersection(accepted):
                result.append(self._violation(
                    "semantic.aggregate.match", "error", "metrics",
                    ", ".join(sorted(actual)) or None,
                    f"Expected {aggregation} aggregation is not present in SQL.", repairable=True,
                ))
        for metric in intent.metrics:
            formula = _norm(metric.formula)
            if "distinct" in formula and not any(
                isinstance(node, exp.Count) and node.args.get("distinct")
                for node in tree.find_all(exp.Count)
            ):
                result.append(self._violation(
                    "semantic.aggregate.match", "error", "metrics", tree.sql(),
                    f"Metric '{metric.name}' requires DISTINCT counting according to its formula.",
                    repairable=True,
                ))
        return result

    def _check_filters(
        self, select: exp.Select | None, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        result: list[SemanticViolation] = []
        for index, predicate in enumerate(intent.predicates):
            expression = _predicate_scope_expression(predicate, select)
            if expression is None:
                result.append(self._violation(
                    "semantic.filter.coverage", "error", f"predicates[{index}]", None,
                    f"Predicate on '{predicate.subject}' is missing from its required {predicate.scope} scope.",
                    repairable=True,
                ))
                continue
            text = _norm(expression.sql())
            subject = _last_identifier(predicate.subject)
            if subject not in text:
                result.append(self._violation(
                    "semantic.filter.coverage", "error", f"predicates[{index}]", expression.sql(),
                    f"Predicate subject '{predicate.subject}' is not present in SQL.", repairable=True,
                ))
                continue
            operators = _operator_tokens(predicate.operator)
            if not any(_norm(operator) in text for operator in operators):
                result.append(self._violation(
                    "semantic.filter.coverage", "warning", f"predicates[{index}]", expression.sql(),
                    f"Could not prove operator '{predicate.operator}' for '{predicate.subject}'.",
                    repairable=True,
                ))
            if predicate.value is not None and isinstance(predicate.value, str):
                value = _norm(predicate.value)
                if value and value not in text:
                    result.append(self._violation(
                        "semantic.filter.coverage", "warning", f"predicates[{index}]", expression.sql(),
                        f"Could not prove requested filter value for '{predicate.subject}'.",
                        repairable=True,
                    ))
        return result

    def _check_order_limit(
        self, select: exp.Select | None, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        result: list[SemanticViolation] = []
        order = select.args.get("order") if select else None
        order_text = _norm(order.sql()) if order else ""
        if intent.ordering and not order:
            result.append(self._violation(
                "semantic.order_limit.match", "error", "ordering", None,
                "The intent requires ordering but SQL has no ORDER BY.", repairable=True,
            ))
        elif intent.ordering:
            for item in intent.ordering:
                if not any(_last_identifier(token) in order_text for token in re.split(r"\s+", item) if token):
                    result.append(self._violation(
                        "semantic.order_limit.match", "warning", "ordering", order.sql(),
                        f"Could not prove requested ordering '{item}'.", repairable=True,
                    ))
        limit = select.args.get("limit") if select else None
        if intent.limit is not None and limit is None:
            result.append(self._violation(
                "semantic.order_limit.match", "error", "limit", None,
                f"The intent requires LIMIT {intent.limit}, but SQL has no LIMIT.", repairable=True,
            ))
        elif intent.limit is not None and limit is not None:
            expression = limit.args.get("expression")
            actual_limit = getattr(expression, "name", None) or getattr(expression, "this", None)
            try:
                actual_number = int(actual_limit)
            except (TypeError, ValueError):
                actual_number = None
            if actual_number is not None and actual_number != intent.limit:
                result.append(self._violation(
                    "semantic.order_limit.match", "error", "limit", limit.sql(),
                    f"SQL LIMIT {actual_number} does not match requested LIMIT {intent.limit}.", repairable=True,
                ))
        return result

    def _check_join(
        self, tree: exp.Expression, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        tables = _table_names(tree)
        joins = list(tree.find_all(exp.Join))
        result: list[SemanticViolation] = []
        for entity in intent.required_entities:
            if _last_identifier(entity) not in tables:
                result.append(self._violation(
                    "semantic.join.path", "warning", "required_entities", ", ".join(sorted(tables)) or None,
                    f"Required entity '{entity}' was not found in parsed SQL; semantic mapping may be indirect.",
                ))
        if len(intent.required_entities) > 1 and len(joins) == 0:
            result.append(self._violation(
                "semantic.join.path", "warning", "preferred_join_path", tree.sql(),
                "Multiple required entities are declared but no explicit JOIN was found.", repairable=True,
            ))
        if intent.preferred_join_path:
            path_text = " ".join(intent.preferred_join_path)
            path_tokens = {
                _last_identifier(token) for token in re.split(r"\s*(?:->|→|/|,)\s*", path_text)
                if token.strip()
            }
            missing = sorted(token for token in path_tokens if token and token not in tables)
            if missing:
                result.append(self._violation(
                    "semantic.join.path", "warning", "preferred_join_path", ", ".join(sorted(tables)) or None,
                    f"The SQL does not expose join-path table(s): {', '.join(missing)}.", repairable=True,
                ))
        if joins and any(
            str(metric.aggregation or "").lower().startswith("count")
            for metric in intent.metrics
        ) and not any("distinct" in _norm(metric.formula) for metric in intent.metrics):
            result.append(self._violation(
                "semantic.join.multiplicity", "warning", "metrics", tree.sql(),
                "COUNT over a joined relation may multiply entities; verify join cardinality and counting grain.",
                repairable=True,
            ))
        return result

    def _check_boolean_precedence(
        self, select: exp.Select | None, intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        if len(intent.predicates) < 2:
            return []
        where = _where_expression(select)
        if where is None:
            return []
        has_and = any(isinstance(node, exp.And) for node in where.walk())
        has_or = any(isinstance(node, exp.Or) for node in where.walk())
        has_paren = any(isinstance(node, exp.Paren) for node in where.walk())
        if has_and and has_or and not has_paren:
            return [self._violation(
                "semantic.boolean.precedence", "warning", "predicates", where.sql(),
                "Mixed AND/OR predicates lack explicit parentheses; the intended scope cannot be proved.",
                repairable=True,
            )]
        return []

    def _check_time_scope(
        self,
        tree: exp.Expression,
        select: exp.Select | None,
        intent: SemanticIntent,
    ) -> list[SemanticViolation]:
        time_predicates = [
            predicate for predicate in intent.predicates
            if predicate.scope == "subquery"
            or (predicate.value_type or "").lower() in {"date", "datetime", "time", "timestamp"}
            or any(token in _last_identifier(predicate.subject) for token in ("date", "time", "year", "month", "at"))
        ]
        if not time_predicates:
            return []
        nested = list(tree.find_all(exp.Subquery))
        if not nested:
            return []
        result: list[SemanticViolation] = []
        for predicate in time_predicates:
            if predicate.scope != "subquery":
                continue
            covered = False
            for node in nested:
                nested_select = _select_node(node.this)
                if _contains_text(_where_expression(nested_select), predicate.subject):
                    covered = True
                    break
            if not covered:
                result.append(self._violation(
                    "semantic.time.scope", "error", f"predicates[{intent.predicates.index(predicate)}]",
                    select.sql() if select else None,
                    f"Time predicate '{predicate.subject}' is not applied in the required subquery scope.",
                    repairable=True,
                ))
        return result


__all__ = ["SemanticCheckResult", "SemanticChecker"]
