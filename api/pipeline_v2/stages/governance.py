"""Generated-SQL governance and destructive-operation decision stage."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Callable, Mapping, Optional

import sqlglot
from sqlglot import expressions as exp

from api.capabilities.dialect import DialectAdapter, DialectRegistry
from api.core.pipeline import (
    build_destructive_confirmation_message,
    is_general_graph,
)
from api.governance import evaluate_sql_governance
from api.observability import QueryExecutionContext

from ..delivery import DeliveryEventSink
from ..models import SqlCandidate, StageResult, _bounded_text
from ..state import PipelineState, _deep_thaw, _safe_text
from .context import (
    _emit_delivery,
    _error,
    _error_payload,
    _invoke,
    _state_value,
    _with_timeout,
)
from .analysis import _table_name, _table_rows


def _decision_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    for method_name in ("model_dump", "dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            dumped = method()
            if isinstance(dumped, Mapping):
                return dict(dumped)
    result = {}
    for key in (
        "enabled", "mode", "phase", "status", "allowed", "stable_error_code",
        "error_code", "inspection", "violations",
    ):
        if hasattr(value, key):
            result[key] = getattr(value, key)
    if result:
        return result
    raise ValueError("governance evaluator returned an invalid decision")


def _inspection_value(inspection: Any, key: str) -> Any:
    if isinstance(inspection, Mapping):
        return inspection.get(key)
    return getattr(inspection, key, None)


def _normalize_decision(value: Any) -> dict[str, Any]:
    decision = _decision_mapping(value)
    inspection = decision.get("inspection", {})
    violations = decision.get("violations", []) or []
    violation_codes = []
    for violation in violations:
        if isinstance(violation, Mapping):
            code = violation.get("code")
        else:
            code = getattr(violation, "code", None)
        if code:
            violation_codes.append(_bounded_text(code, 128))
    error_code = decision.get("stable_error_code") or decision.get("error_code")
    return {
        "enabled": bool(decision.get("enabled", True)),
        "mode": _bounded_text(decision.get("mode", "observe"), 32),
        "phase": _bounded_text(decision.get("phase", "generated"), 32),
        "status": _bounded_text(decision.get("status", "passed"), 32),
        "allowed": bool(decision.get("allowed", False)),
        "error_code": _bounded_text(error_code, 128) if error_code else None,
        "violation_codes": violation_codes,
        "signature": _bounded_text(_inspection_value(inspection, "signature"), 256),
        "core_signature": _bounded_text(_inspection_value(inspection, "core_signature"), 256),
    }


_EVENT_INSPECTION_FIELDS = (
    "sql_length", "dialect", "statement_count", "root_types", "tables", "columns",
    "join_count", "cte_count", "subquery_count", "max_subquery_depth",
    "aggregate_count", "group_by_count", "order_by_count", "window_count",
    "distinct_count", "has_limit", "signature", "core_signature",
)
_EVENT_VIOLATION_FIELDS = ("code", "severity", "message", "value", "limit")


def _mapping_value(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    for method_name in ("model_dump", "dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            dumped = method()
            if isinstance(dumped, Mapping):
                return dumped
    return {}


def _safe_event_scalar(value: Any) -> Any:
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _bounded_text(value, 512)


def _safe_event_list(value: Any, *, preserve_root_types: bool = False) -> list[Any]:
    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    root_types = {
        "SELECT", "INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE",
        "TRUNCATE", "ALTER", "DROP", "CREATE", "WITH",
    }
    result = []
    for item in list(value)[:128]:
        text = str(item or "")
        if preserve_root_types and text.upper() in root_types:
            result.append(text.upper())
        else:
            result.append(_bounded_text(item, 256))
    return result


def _governance_event_payload(
    original: Any, summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the P0 ``decision.to_event`` shape from a strict allow-list.

    Evaluators are injection points, so their arbitrary mapping keys must not
    be copied into a delivery payload.  The compatibility aliases at the
    bottom are retained for older V2 consumers; they are all derived from the
    same normalized, SQL-free fields.
    """

    raw = _mapping_value(original)
    raw_inspection = _mapping_value(raw.get("inspection", {}))
    inspection: dict[str, Any] = {}
    for field_name in _EVENT_INSPECTION_FIELDS:
        if field_name in raw_inspection:
            value = raw_inspection[field_name]
        elif field_name == "signature":
            value = summary.get("signature", "")
        elif field_name == "core_signature":
            value = summary.get("core_signature", "")
        else:
            continue
        if field_name in {"root_types", "tables", "columns"}:
            inspection[field_name] = _safe_event_list(
                value, preserve_root_types=field_name == "root_types",
            )
        else:
            inspection[field_name] = _safe_event_scalar(value)

    violations: list[dict[str, Any]] = []
    raw_violations = raw.get("violations", [])
    if isinstance(raw_violations, (list, tuple)):
        for item in list(raw_violations)[:128]:
            violation = _mapping_value(item)
            safe_item: dict[str, Any] = {}
            for field_name in _EVENT_VIOLATION_FIELDS:
                if field_name in violation:
                    safe_item[field_name] = _safe_event_scalar(violation[field_name])
            if safe_item:
                violations.append(safe_item)

    stable_error_code = summary.get("error_code")
    payload = {
        "enabled": bool(summary.get("enabled", False)),
        "mode": _bounded_text(summary.get("mode", "observe"), 32),
        "phase": _bounded_text(summary.get("phase", "generated"), 32),
        "status": _bounded_text(summary.get("status", "disabled"), 32),
        "allowed": bool(summary.get("allowed", False)),
        "stable_error_code": _bounded_text(stable_error_code, 128)
        if stable_error_code else None,
        "inspection": inspection,
        "violations": violations,
    }
    # Compatibility aliases used by the first V2 test consumers.  They are
    # not copied from evaluator input and contain only stable signatures/codes.
    payload.update({
        "signature": inspection.get("signature", ""),
        "core_signature": inspection.get("core_signature", ""),
        "violation_codes": [
            _bounded_text(item.get("code"), 128)
            for item in violations if item.get("code")
        ],
        "error_code": payload["stable_error_code"],
    })
    return payload


def _known_tables(state: PipelineState) -> set[str]:
    result = set()
    for row in _table_rows(_deep_thaw(state.raw_schema_tables)):
        name = _table_name(row)
        if name:
            result.add(name)
    for table in state.retrieved_context.tables:
        if table.table_name:
            result.add(table.table_name)
    return result


def _ratio_metric_requested(state: PipelineState) -> bool:
    """Return whether the semantic intent explicitly asks for a ratio metric."""

    analysis = _deep_thaw(state.analysis_result)
    if not isinstance(analysis, Mapping):
        return False
    intent = analysis.get("semantic_intent")
    if not isinstance(intent, Mapping):
        return False
    metrics = intent.get("metrics") or ()
    if not isinstance(metrics, (list, tuple)):
        return False
    markers = ("ratio", "percentage", "percent", "rate", "proportion")
    for metric in metrics:
        if not isinstance(metric, Mapping):
            continue
        fields = (
            metric.get("aggregation"), metric.get("name"),
            metric.get("formula"), metric.get("caliber"),
        )
        text = " ".join(str(value or "").lower() for value in fields)
        if any(marker in text for marker in markers):
            return True
    return False


def _aggregate_expression(node: exp.Expression) -> bool:
    """Restrict precision normalization to COUNT/SUM/AVG-style aggregates."""

    return isinstance(node, (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max))


def _numeric_literal(node: exp.Expression) -> bool:
    """Return whether a node is a numeric (not string) SQL literal."""

    return isinstance(node, exp.Literal) and node.is_number


def _aggregate_with_numeric_factor(
    node: exp.Expression,
) -> Optional[tuple[exp.Expression, exp.Expression]]:
    """Extract ``aggregate * numeric_literal`` in either operand order."""

    if not isinstance(node, exp.Mul):
        return None
    left = node.args.get("this")
    right = node.args.get("expression")
    if left is not None and right is not None:
        if _aggregate_expression(left) and _numeric_literal(right):
            return left, right
        if _numeric_literal(left) and _aggregate_expression(right):
            return right, left
    return None


def _already_fractional(expression: exp.Expression) -> bool:
    """Whether an expression already contains an explicit fractional cast."""

    for node in expression.walk():
        if not isinstance(node, exp.Cast):
            continue
        target = node.args.get("to")
        target_name = str(target.sql() if target is not None else "").upper()
        if any(name in target_name for name in ("DOUBLE", "FLOAT", "REAL", "DECIMAL", "NUMERIC")):
            return True
    return False


def _is_nullif(expression: exp.Expression) -> bool:
    return isinstance(expression, exp.Nullif)


def _mysql_ratio_precision_sql(
    sql: str,
    *,
    dialect: Optional[str],
    ratio_requested: bool,
) -> Optional[str]:
    """Apply a narrow COUNT/SUM ratio precision rule for MySQL.

    Only top-level SELECT projections are considered.  Both sides of the
    division must be direct aggregates (or a direct aggregate multiplied by a
    numeric literal on the numerator).  This leaves ordinary integer
    arithmetic, filters, joins, and nested/subquery expressions untouched.
    """

    if not ratio_requested or str(dialect or "").strip().lower() not in {"mysql", "mariadb"}:
        return None
    try:
        statements = [
            statement for statement in sqlglot.parse(sql, read="mysql") if statement is not None
        ]
    except (sqlglot.errors.ParseError, ValueError, TypeError):
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return None
    select = statements[0]
    changed = False
    updated = select.copy()
    for projection in list(updated.expressions or ()):
        # Only an Alias/Paren wrapper around the projection itself is allowed.
        # Looking for every descendant would also rewrite divisions inside
        # COALESCE/other functions or nested SELECTs, which may have their own
        # business semantics.
        projection_root = projection
        while isinstance(projection_root, (exp.Alias, exp.Paren)):
            projection_root = projection_root.args.get("this")
        if not isinstance(projection_root, exp.Div):
            continue
        division = projection_root
        numerator = division.args.get("this")
        denominator = division.args.get("expression")
        if numerator is None or denominator is None:
            continue
        factor = _aggregate_with_numeric_factor(numerator)
        aggregate_numerator = factor[0] if factor else numerator
        if not (
            _aggregate_expression(aggregate_numerator)
            and (factor is not None or numerator is aggregate_numerator)
        ):
            continue
        # A denominator with an arbitrary expression may carry business
        # semantics; only guard direct aggregates or an existing NULLIF.
        if not (_aggregate_expression(denominator) or _is_nullif(denominator)):
            continue
        if not _already_fractional(aggregate_numerator):
            cast = exp.Cast(
                this=aggregate_numerator.copy(),
                to=exp.DataType.build("DOUBLE"),
            )
            if factor is None:
                division.set("this", cast)
            else:
                left = numerator.args.get("this")
                # Preserve the original factor order and value.
                if left is aggregate_numerator:
                    numerator.set("this", cast)
                else:
                    numerator.set("expression", cast)
            changed = True
        if _aggregate_expression(denominator):
            division.set(
                "expression",
                exp.Nullif(
                    this=denominator.copy(),
                    expression=exp.Literal.number(0),
                ),
            )
            changed = True
    if not changed:
        return None
    try:
        rendered = updated.sql(dialect="mysql")
    except (ValueError, TypeError):
        return None
    return rendered.strip() if rendered and rendered.strip() != sql.strip() else None


class SqlGovernanceStage:  # pylint: disable=too-many-instance-attributes
    """Govern the generated candidate before later execution stages."""

    name = "sql_governance"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        evaluator: Any = None,
        *,
        governance_evaluator: Any = None,
        governance_policy: Any = None,
        dialect_adapter: Optional[DialectAdapter] = None,
        dialect_registry: Optional[DialectRegistry] = None,
        auto_quoter: Any = None,
        destructive_classifier: Any = None,
        demo_detector: Optional[Callable[..., Any]] = is_general_graph,
        delivery_sink: Optional[DeliveryEventSink] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self.evaluator = evaluator or governance_evaluator or evaluate_sql_governance
        self.governance_policy = governance_policy
        self.dialect_adapter = dialect_adapter
        self.dialect_registry = dialect_registry or DialectRegistry()
        self.auto_quoter = auto_quoter
        self.destructive_classifier = destructive_classifier
        self.demo_detector = demo_detector
        self.delivery_sink = delivery_sink
        self.timeout_seconds = timeout_seconds

    def _adapter(self, state: PipelineState, candidate: SqlCandidate) -> DialectAdapter:
        if self.dialect_adapter is not None:
            return self.dialect_adapter
        database = state.database_context
        dialect = (database.database_type if database else None) or candidate.dialect
        return self.dialect_registry.get(dialect)

    async def _auto_quote(
        self,
        state: PipelineState,
        candidate: SqlCandidate,
        known_tables: set[str],
    ) -> SqlCandidate:
        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        if self.auto_quoter is not None:
            result = await _with_timeout(
                _invoke(
                    self.auto_quoter,
                    {
                        "sql": candidate.sql,
                        "sql_query": candidate.sql,
                        "known_tables": known_tables,
                        "database_type": database_type,
                        "db_type": database_type,
                    },
                    (candidate.sql, known_tables, database_type),
                    methods=("auto_quote", "quote"),
                ),
                self.timeout_seconds,
            )
        else:
            adapter = self._adapter(state, candidate)
            result = adapter.auto_quote(candidate.sql, known_tables)
        if isinstance(result, tuple) and len(result) == 2:
            quoted, modified = result
        else:
            quoted, modified = result, str(result) != candidate.sql
        if not isinstance(quoted, str) or not quoted.strip():
            raise ValueError("identifier quoting returned invalid SQL")
        if not modified:
            return candidate
        return replace(candidate, sql=quoted)

    def _normalize_mysql_precision(
        self, state: PipelineState, candidate: SqlCandidate,
    ) -> SqlCandidate:
        """Normalize only explicitly requested aggregate ratios."""

        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        normalized = _mysql_ratio_precision_sql(
            candidate.sql,
            dialect=database_type,
            ratio_requested=_ratio_metric_requested(state),
        )
        if not normalized:
            return candidate
        return replace(candidate, sql=normalized)

    async def _evaluate(
        self, state: PipelineState, candidate: SqlCandidate,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        values = {
            "sql": candidate.sql,
            "sql_query": candidate.sql,
            "database_type": database_type,
            "db_type": database_type,
            "phase": "generated",
            "policy": self.governance_policy,
        }
        fallback = (candidate.sql, database_type)
        result = await _with_timeout(
            _invoke(self.evaluator, values, fallback, methods=("evaluate", "inspect", "run")),
            self.timeout_seconds,
        )
        decision = _normalize_decision(result)
        return decision, _governance_event_payload(result, decision)

    async def _classify(
        self, state: PipelineState, candidate: SqlCandidate,
    ) -> tuple[str, bool]:
        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        if self.destructive_classifier is not None:
            result = await _with_timeout(
                _invoke(
                    self.destructive_classifier,
                    {
                        "sql": candidate.sql,
                        "sql_query": candidate.sql,
                        "database_type": database_type,
                        "db_type": database_type,
                    },
                    (candidate.sql, database_type),
                    methods=("classify_destructive", "classify"),
                ),
                self.timeout_seconds,
            )
        else:
            result = self._adapter(state, candidate).classify_destructive(candidate.sql)
        if not isinstance(result, (tuple, list)) or len(result) < 2:
            raise ValueError("destructive classifier returned an invalid result")
        return _safe_text(result[0], 64), bool(result[1])

    async def run(  # pylint: disable=too-many-locals,too-many-return-statements
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Governance input is invalid"),
                stage=self.name,
            )
        if state.business_terminal != "none":
            return StageResult.skipped("business_terminal", stage=self.name)
        candidate = state.sql_candidate
        if candidate is None:
            return StageResult.failed(
                _error("sql_candidate_missing", self.name, "Generated SQL candidate is unavailable"),
                stage=self.name,
            )
        try:
            candidate = await self._auto_quote(state, candidate, _known_tables(state))
            candidate = self._normalize_mysql_precision(state, candidate)
            decision, event_payload = await self._evaluate(state, candidate)
            summary = {
                "enabled": decision["enabled"],
                "mode": decision["mode"],
                "phase": decision["phase"],
                "status": decision["status"],
                "allowed": decision["allowed"],
                "error_code": decision["error_code"],
                "violation_codes": decision["violation_codes"],
                "signature": decision["signature"],
                "core_signature": decision["core_signature"],
            }
            next_state = state.evolve(
                sql_candidate=candidate,
                governance_summary=summary,
            )
            if decision["enabled"]:
                await _emit_delivery(
                    self.delivery_sink, context, "sql_governance", self.name,
                    event_payload,
                )
            if not decision["allowed"]:
                code = decision["error_code"] or "sql_governance_violation"
                message = "SQL governance policy rejected the query"
                next_state = next_state.evolve(
                    business_terminal="governance_rejected",
                    terminal_message=message,
                )
                await _emit_delivery(
                    self.delivery_sink, context, "error", self.name,
                    {
                        "error_code": code,
                        "message": message,
                    },
                    final_response=True,
                )
                return StageResult.success(
                    next_state, stage=self.name,
                    metadata={"business_terminal": "governance_rejected", "error_code": code},
                )

            operation_type, destructive = await self._classify(state, candidate)
            next_state = next_state.evolve(
                operation_type=operation_type,
                is_destructive=destructive,
            )
            if destructive:
                namespaced = next_state.namespaced_graph_id or next_state.query_input.graph_id
                demo = False
                if self.demo_detector is not None:
                    demo = bool(await _with_timeout(
                        _invoke(
                            self.demo_detector,
                            {"graph_id": namespaced, "namespaced_graph_id": namespaced},
                            (namespaced,),
                        ),
                        self.timeout_seconds,
                    ))
                if demo:
                    message = "Destructive operation not allowed on demo graphs"
                    next_state = next_state.evolve(
                        business_terminal="demo_write_blocked",
                        terminal_message=message,
                    )
                    await _emit_delivery(
                        self.delivery_sink, context, "error", self.name,
                        {
                            "error_code": "demo_write_blocked",
                            "message": message,
                        },
                        final_response=True,
                    )
                    return StageResult.success(
                        next_state, stage=self.name,
                        metadata={"business_terminal": "demo_write_blocked"},
                    )
                confirmation = build_destructive_confirmation_message(operation_type, candidate.sql)
                next_state = next_state.evolve(
                    business_terminal="confirmation",
                    requires_confirmation=True,
                    terminal_message=confirmation,
                )
                await _emit_delivery(
                    self.delivery_sink, context, "destructive_confirmation", self.name,
                    {
                        "message": confirmation,
                        "sql_query": candidate.sql,
                        "operation_type": operation_type,
                    },
                )
                return StageResult.success(
                    next_state, stage=self.name,
                    metadata={"business_terminal": "confirmation"},
                )
            return StageResult.success(next_state, stage=self.name)
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except asyncio.TimeoutError as exc:
            error = _error(
                "governance_timeout", self.name,
                "SQL governance timed out", retryable=True, cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.timed_out(stage=self.name, error=error)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            error = _error(
                "governance_failed", self.name,
                "SQL governance failed", cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)


__all__ = ["SqlGovernanceStage"]
