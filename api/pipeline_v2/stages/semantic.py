"""Semantic context and deterministic conformance stages for Pipeline V2."""
# The repair stage is intentionally explicit rather than split into multiple
# callback stages; these disables keep its routing contract readable.
# pylint: disable=try-except-raise,not-an-iterable

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any, Mapping, Optional

import sqlglot
from sqlglot import expressions as exp

from api.observability import QueryExecutionContext
from api.semantic import (
    SemanticChecker,
    SemanticContextBuilder,
    SemanticIntent,
    SemanticRepairError,
    SemanticRepairRequest,
    SemanticRepairResponse,
)

from ..delivery import DeliveryEventSink
from ..models import StageResult
from ..state import PipelineState, _deep_thaw, _safe_text, _sql_signature
from .context import _emit_delivery, _error, _invoke, _state_value


def _dialect_for_state(state: PipelineState) -> Optional[str]:
    database = state.database_context
    if database is not None:
        return database.dialect or database.database_type
    return state.sql_candidate.dialect if state.sql_candidate is not None else None


def _check_summary(result: Any) -> dict[str, Any]:
    """Keep only non-sensitive, stable checker fields in state/events."""

    violations = tuple(getattr(result, "violations", ()) or ())
    return {
        "status": _safe_text(getattr(result, "status", "unknown"), 32),
        "parsed": bool(getattr(result, "parsed", False)),
        "mode": _safe_text(getattr(result, "mode", "observe"), 16),
        "violation_codes": [
            _safe_text(getattr(item, "rule_id", "semantic.unknown"), 96)
            for item in violations
        ],
        "repairable_violation_codes": [
            _safe_text(getattr(item, "rule_id", "semantic.unknown"), 96)
            for item in violations
            if getattr(item, "repairable", False)
            and getattr(item, "severity", None) == "error"
        ],
    }


def _intent_from_analysis(value: Any) -> Optional[SemanticIntent]:
    """Validate model intent before it is allowed to trigger a repair call."""

    if not isinstance(value, Mapping):
        return None
    raw_intent = value.get("semantic_intent")
    if not raw_intent:
        return None
    try:
        return (
            raw_intent
            if isinstance(raw_intent, SemanticIntent)
            else SemanticIntent.model_validate(raw_intent)
        )
    except (TypeError, ValueError):
        return None


def _intent_is_clear(intent: Optional[SemanticIntent]) -> bool:
    """Require enough intent evidence to make a local SQL edit safe."""

    if intent is None or intent.confidence < 0.7:
        return False
    if intent.ambiguity_codes or intent.missing_semantics:
        return False
    return bool(
        intent.projections
        or intent.metrics
        or intent.entity_grain
        or intent.group_by
        or intent.predicates
        or intent.ordering
        or intent.required_entities
        or intent.limit is not None
    )


def _schema_text(state: PipelineState, limit: int = 12_000) -> str:
    """Render only bounded relevant schema data for the repair prompt."""

    raw_schema = _deep_thaw(state.raw_schema_tables)
    try:
        rendered = json.dumps(raw_schema, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        rendered = str(raw_schema)
    if rendered and rendered != "null":
        return rendered[:limit]
    semantic_context = _deep_thaw(state.semantic_context)
    if isinstance(semantic_context, Mapping):
        return _safe_text(semantic_context.get("rendered"), limit)
    return ""


def _sqlglot_dialect(value: Optional[str]) -> Optional[str]:
    """Map application dialect names to sqlglot read dialects."""

    normalized = str(value or "").strip().lower()
    return {
        "postgresql": "postgres",
        "mariadb": "mysql",
    }.get(normalized, normalized or None)


def _projection_name(value: Any) -> str:
    """Normalize one simple projection name for conservative matching."""

    text = str(value or "").strip().lower()
    text = text.replace("`", "").replace('"', "").replace("[", "").replace("]", "")
    text = "".join(text.split())
    return text.rsplit(".", 1)[-1]


def _projection_candidates(expression: exp.Expression) -> set[str]:
    """Return names that can be proved to represent a projection expression."""

    candidates = {_projection_name(expression.sql())}
    if isinstance(expression, exp.Alias):
        candidates.add(_projection_name(expression.alias))
        candidates.add(_projection_name(expression.this.sql()))
    elif isinstance(expression, exp.Column):
        candidates.add(_projection_name(expression.name))
        candidates.add(_projection_name(expression.sql()))
    return {item for item in candidates if item}


def _simple_column_projection(expression: exp.Expression) -> bool:
    """Whether removing this projection is provably output-only."""

    if isinstance(expression, exp.Column):
        return True
    return isinstance(expression, exp.Alias) and isinstance(expression.this, exp.Column)


def _deterministic_projection_repair(
    sql: str,
    intent: SemanticIntent,
    *,
    dialect: Optional[str],
) -> Optional[str]:
    """Drop only trailing, unrequested simple columns from a top-level SELECT.

    The helper deliberately accepts a narrow shape: a single top-level
    ``SELECT`` with no DISTINCT, wildcard, CTE/set operation, or nested
    subquery.  Every requested projection must already be an exact ordered
    prefix, and every removed expression must be a plain column (optionally
    aliased).  Any uncertain case returns ``None`` and remains an LLM repair
    concern.
    """

    projections = tuple(intent.projections or ())
    if not projections or not isinstance(sql, str) or not sql.strip():
        return None
    try:
        statements = [
            statement for statement in sqlglot.parse(
                sql, read=_sqlglot_dialect(dialect),
            ) if statement is not None
        ]
    except (sqlglot.errors.ParseError, ValueError, TypeError):
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return None
    select = statements[0]
    # CTEs and nested queries make projection removal harder to prove.  Set
    # operations are not represented by a bare Select root, so are rejected by
    # the root check above as well.
    if select.args.get("with") or select.args.get("with_"):
        return None
    if select.args.get("distinct") or select.find(exp.Subquery) is not None:
        return None
    actual = list(select.expressions or ())
    if len(actual) <= len(projections) or any(
        isinstance(expression, exp.Star) for expression in actual
    ):
        return None

    for index, projection in enumerate(projections):
        expected = {
            _projection_name(projection.requested_name),
            _projection_name(projection.resolved_expression),
        }
        expected.discard("")
        if not expected or not expected.intersection(
            _projection_candidates(actual[index])
        ):
            return None
    if not all(_simple_column_projection(item) for item in actual[len(projections):]):
        return None
    updated = select.copy()
    updated.set("expressions", [item.copy() for item in actual[:len(projections)]])
    try:
        repaired = updated.sql(dialect=_sqlglot_dialect(dialect))
    except (ValueError, TypeError):
        return None
    return repaired.strip() if repaired and repaired.strip() != sql.strip() else None


async def _record_repair_event(
    sink: Optional[DeliveryEventSink],
    context: QueryExecutionContext,
    payload: Mapping[str, Any],
) -> None:
    """Emit a bounded repair summary; never emit prompt or SQL text."""

    await _emit_delivery(sink, context, "semantic_repair", "semantic_repair", payload)


class SemanticContextStage:
    """Build a source-labelled, budgeted semantic context without an LLM call."""

    name = "semantic_context"

    def __init__(
        self,
        builder: Optional[SemanticContextBuilder] = None,
        *,
        enabled: bool = False,
        catalog_reader: Any = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        self.builder = builder or SemanticContextBuilder(
            catalog_reader=catalog_reader,
            catalog_enabled=bool(catalog_reader),
        )
        self.enabled = enabled
        self.catalog_reader = catalog_reader
        self.delivery_sink = delivery_sink

    async def run(self, context: QueryExecutionContext, value: Any) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Semantic context input is invalid"),
                stage=self.name,
            )
        if not self.enabled:
            return StageResult.skipped("semantic_layer_disabled", stage=self.name)
        query = state.query_input
        database = state.database_context
        retrieval_summary = state.retrieval_summary
        schema_fingerprint = (
            retrieval_summary.get("schema_fingerprint")
            if isinstance(retrieval_summary, Mapping) else None
        )
        semantic_context = self.builder.build(
            question=query.question,
            instructions=query.instructions,
            schema=_deep_thaw(state.raw_schema_tables),
            metric_context=state.metric_context,
            user_rules=database.user_rules if database else None,
            history=list(query.chat_history),
            memory_context=state.memory_context,
            graph_id=state.namespaced_graph_id or query.graph_id,
            schema_fingerprint=schema_fingerprint,
            catalog_query=query.question,
        )
        snapshot = semantic_context.model_dump(mode="json")
        next_state = state.evolve(semantic_context=snapshot)
        await _emit_delivery(
            self.delivery_sink,
            context,
            "semantic_context",
            self.name,
            {
                "version": "semantic-context-v1",
                "source_count": len(semantic_context.fragments),
                "used_chars": semantic_context.used_chars,
                "omitted_source_count": len(semantic_context.omitted_sources),
            },
        )
        return StageResult.success(
            next_state,
            stage=self.name,
            metadata={
                "version": "semantic-context-v1",
                "source_count": len(semantic_context.fragments),
                "used_chars": semantic_context.used_chars,
            },
        )


class SemanticRepairStage:  # pylint: disable=too-many-arguments,too-many-locals,too-many-return-statements,too-many-branches,too-many-statements
    """Apply at most one constrained semantic repair before Governance.

    The stage is deliberately separate from ``SemanticValidationStage`` so
    the latter remains the final semantic observation/enforcement point.  If
    repair succeeds, the following validation stage checks the new candidate;
    Governance then receives exactly that candidate through the normal path.
    Every unsuccessful branch keeps the original ``SqlCandidate``.
    """

    name = "semantic_repair"

    def __init__(
        self,
        checker: Optional[SemanticChecker] = None,
        repairer: Any = None,
        *,
        enabled: bool = False,
        mode: str = "observe",
        max_attempts: int = 1,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        if mode not in {"observe", "enforce"}:
            raise ValueError("semantic mode must be observe or enforce")
        if max_attempts < 0 or max_attempts > 1:
            raise ValueError("semantic repair permits at most one attempt")
        self.checker = checker or SemanticChecker(mode=mode)
        self.repairer = repairer
        self.enabled = enabled
        self.mode = mode
        self.max_attempts = max_attempts
        self.delivery_sink = delivery_sink

    @staticmethod
    def _base_summary(state: PipelineState, *, reason: str) -> dict[str, Any]:
        candidate = state.sql_candidate
        signature = _sql_signature(candidate.sql) if candidate is not None else ""
        return {
            "version": "semantic-repair-v1",
            "status": "not_attempted",
            "reason": reason,
            "mode": "observe",
            "intent_clear": False,
            "repair_attempts": 0,
            "accepted": False,
            "original_sql_signature": signature,
            "final_sql_signature": signature,
        }

    async def _finish(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        summary: Mapping[str, Any],
    ) -> StageResult[PipelineState]:
        payload = {
            "version": summary.get("version", "semantic-repair-v1"),
            "status": summary.get("status"),
            "reason": summary.get("reason"),
            "mode": summary.get("mode", self.mode),
            "intent_clear": bool(summary.get("intent_clear", False)),
            "repair_attempts": int(summary.get("repair_attempts", 0)),
            "accepted": bool(summary.get("accepted", False)),
            "original_sql_signature": summary.get("original_sql_signature", ""),
            "final_sql_signature": summary.get("final_sql_signature", ""),
            "violation_codes": list(summary.get("violation_codes", ())),
            "repairable_violation_codes": list(
                summary.get("repairable_violation_codes", ())
            ),
        }
        if summary.get("initial_check"):
            payload["initial_check"] = summary["initial_check"]
        if summary.get("final_check"):
            payload["final_check"] = summary["final_check"]
        if summary.get("error_code"):
            payload["error_code"] = summary["error_code"]
        # Repair diagnostics are intentionally a small allow-list.  They are
        # safe for delivery/evaluation and never include raw provider output.
        for key in (
            "cause_type", "provider_code", "status_code", "retryable",
            "attempts", "reason_detail",
        ):
            if key not in summary or summary[key] is None:
                continue
            if key in {"cause_type", "provider_code", "reason_detail"}:
                payload[key] = _safe_text(summary[key], 256)
            elif key == "status_code" and isinstance(summary[key], int):
                payload[key] = summary[key]
            elif key == "retryable" and isinstance(summary[key], bool):
                payload[key] = summary[key]
            elif key == "attempts":
                try:
                    payload[key] = max(0, int(summary[key]))
                except (TypeError, ValueError):
                    continue
        next_state = state.evolve(semantic_repair=dict(summary))
        await _record_repair_event(self.delivery_sink, context, payload)
        return StageResult.success(
            next_state,
            stage=self.name,
            metadata={
                "status": payload["status"],
                "reason": payload["reason"],
                "repair_attempts": payload["repair_attempts"],
                "accepted": payload["accepted"],
            },
        )

    @staticmethod
    def _response_sql(value: Any) -> str:
        if isinstance(value, SemanticRepairResponse):
            return value.sql_query
        if isinstance(value, Mapping):
            return SemanticRepairResponse.model_validate(value).sql_query
        if isinstance(value, str):
            return SemanticRepairResponse(sql_query=value).sql_query
        return SemanticRepairResponse.model_validate(
            {"sql_query": getattr(value, "sql_query", "")}
        ).sql_query

    async def run(
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Semantic repair input is invalid"),
                stage=self.name,
            )
        if not self.enabled:
            return StageResult.skipped("semantic_repair_disabled", stage=self.name)
        if state.business_terminal != "none" or state.sql_candidate is None:
            return StageResult.skipped("no_sql_candidate", stage=self.name)

        summary = self._base_summary(state, reason="not_attempted")
        summary["mode"] = self.mode
        candidate = state.sql_candidate
        intent = _intent_from_analysis(_deep_thaw(state.analysis_result))
        summary["intent_clear"] = _intent_is_clear(intent)
        if intent is None:
            summary["reason"] = "intent_missing_or_invalid"
            return await self._finish(context, state, summary)
        if not summary["intent_clear"]:
            summary["reason"] = "intent_unclear"
            return await self._finish(context, state, summary)

        dialect = _dialect_for_state(state)
        try:
            initial_check = self.checker.check(
                candidate.sql,
                intent,
                dialect=dialect,
                schema=_deep_thaw(state.raw_schema_tables),
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            summary["reason"] = "checker_failed"
            summary["status"] = "failed"
            summary["error_code"] = "semantic_checker_failed"
            return await self._finish(context, state, summary)

        initial_summary = _check_summary(initial_check)
        summary["initial_check"] = initial_summary
        summary["violation_codes"] = initial_summary["violation_codes"]
        summary["repairable_violation_codes"] = initial_summary[
            "repairable_violation_codes"
        ]
        repairable = tuple(
            item for item in getattr(initial_check, "violations", ())
            if getattr(item, "repairable", False)
            and getattr(item, "severity", None) == "error"
        )
        if getattr(initial_check, "status", None) != "error" or not repairable:
            summary["status"] = "not_needed"
            summary["reason"] = "no_repairable_error"
            return await self._finish(context, state, summary)

        # A narrow deterministic repair handles the frequent case where the
        # model returned the requested columns plus harmless extra output
        # columns.  It is attempted even when the LLM repair budget is zero;
        # the resulting SQL is always re-checked by the same SemanticChecker.
        local_sql = _deterministic_projection_repair(
            candidate.sql, intent, dialect=dialect,
        )
        if local_sql:
            try:
                local_check = self.checker.check(
                    local_sql,
                    intent,
                    dialect=dialect,
                    schema=_deep_thaw(state.raw_schema_tables),
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # pylint: disable=broad-exception-caught
                local_check = None
            if local_check is not None and getattr(local_check, "parsed", False) and getattr(
                local_check, "status", "error"
            ) != "error":
                repaired_candidate = replace(
                    candidate,
                    sql=local_sql,
                    source="semantic_repair",
                    signature=_sql_signature(local_sql),
                )
                summary["status"] = "accepted"
                summary["reason"] = "deterministic_projection_repair"
                summary["repair_method"] = "deterministic_projection"
                summary["accepted"] = True
                summary["final_check"] = _check_summary(local_check)
                summary["final_sql_signature"] = _sql_signature(local_sql)
                summary["violation_codes"] = summary["final_check"]["violation_codes"]
                summary["repairable_violation_codes"] = summary["final_check"][
                    "repairable_violation_codes"
                ]
                next_state = state.evolve(
                    sql_candidate=repaired_candidate,
                    semantic_repair=dict(summary),
                )
                return await self._finish(context, next_state, summary)
        if self.max_attempts == 0 or self.repairer is None:
            summary["status"] = "not_attempted"
            summary["reason"] = "repair_unavailable_or_budget_zero"
            return await self._finish(context, state, summary)

        request = SemanticRepairRequest(
            question=_safe_text(state.query_input.question, 2_048),
            current_sql=candidate.sql[:16_000],
            intent=intent,
            schema_text=_schema_text(state),
            violations=repairable,
        )
        summary["repair_attempts"] = 1
        try:
            repaired = await _invoke(
                self.repairer,
                {
                    "request": request,
                    "repair_request": request,
                    "question": request.question,
                    "current_sql": request.current_sql,
                    "intent": request.intent,
                    "schema_text": request.schema_text,
                    "violations": request.violations,
                    "state": state,
                },
                (request,),
                methods=("repair", "run"),
            )
            repaired_sql = self._response_sql(repaired).strip()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # Provider/format failures are advisory here.  Keep the original
            # SQL and let normal Governance/response handling continue.
            summary["status"] = "failed"
            summary["reason"] = "repair_call_or_format_failed"
            summary["error_code"] = "semantic_repair_failed"
            diagnostics = getattr(self.repairer, "last_diagnostics", None)
            if isinstance(exc, SemanticRepairError):
                diagnostics = {
                    "cause_type": exc.cause_type,
                    "provider_code": exc.provider_code,
                    "status_code": exc.status_code,
                    "retryable": exc.retryable,
                    "attempts": exc.attempts,
                    "reason_detail": exc.reason,
                }
            if isinstance(diagnostics, Mapping):
                for key in (
                    "cause_type", "provider_code", "status_code", "retryable",
                    "attempts", "reason_detail", "reason",
                ):
                    if key in diagnostics:
                        summary["reason_detail" if key == "reason" else key] = diagnostics[key]
            return await self._finish(context, state, summary)

        if _sql_signature(repaired_sql) == _sql_signature(candidate.sql):
            summary["status"] = "unchanged"
            summary["reason"] = "repair_returned_same_sql"
            return await self._finish(context, state, summary)

        try:
            final_check = self.checker.check(
                repaired_sql,
                intent,
                dialect=dialect,
                schema=_deep_thaw(state.raw_schema_tables),
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            summary["status"] = "failed"
            summary["reason"] = "post_repair_checker_failed"
            summary["error_code"] = "semantic_checker_failed"
            return await self._finish(context, state, summary)

        final_summary = _check_summary(final_check)
        summary["final_check"] = final_summary
        summary["final_sql_signature"] = _sql_signature(repaired_sql)
        summary["violation_codes"] = final_summary["violation_codes"]
        summary["repairable_violation_codes"] = final_summary[
            "repairable_violation_codes"
        ]
        if not getattr(final_check, "parsed", False) or getattr(
            final_check, "status", "error"
        ) == "error":
            summary["status"] = "rejected"
            summary["reason"] = "post_repair_semantic_check_failed"
            return await self._finish(context, state, summary)

        repaired_candidate = replace(
            candidate,
            sql=repaired_sql,
            source="semantic_repair",
            signature=_sql_signature(repaired_sql),
        )
        summary["status"] = "accepted"
        summary["reason"] = "repair_applied"
        summary["accepted"] = True
        next_state = state.evolve(
            sql_candidate=repaired_candidate,
            semantic_repair=dict(summary),
        )
        # Keep the accepted SQL in state while using the same safe event
        # contract as all other branches.  No SQL text crosses this event.
        return await self._finish(context, next_state, summary)


class SemanticValidationStage:
    """Compare generated SQL with SemanticIntent; observe before enforce."""

    name = "semantic_validation"

    def __init__(
        self,
        checker: Optional[SemanticChecker] = None,
        *,
        enabled: bool = False,
        mode: str = "observe",
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        if mode not in {"observe", "enforce"}:
            raise ValueError("semantic mode must be observe or enforce")
        self.checker = checker or SemanticChecker(mode=mode)
        self.enabled = enabled
        self.mode = mode
        self.delivery_sink = delivery_sink

    async def run(self, context: QueryExecutionContext, value: Any) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Semantic validation input is invalid"),
                stage=self.name,
            )
        if not self.enabled:
            return StageResult.skipped("semantic_layer_disabled", stage=self.name)
        if state.business_terminal != "none" or state.sql_candidate is None:
            return StageResult.skipped("no_sql_candidate", stage=self.name)
        analysis = _deep_thaw(state.analysis_result)
        intent = analysis.get("semantic_intent") if isinstance(analysis, Mapping) else None
        if not intent:
            summary = {
                "version": "semantic-intent-v1",
                "status": "warning",
                "mode": self.mode,
                "violation_codes": ["semantic.intent.missing"],
                "intent_fallback": True,
            }
        else:
            database = state.database_context
            try:
                result = self.checker.check(
                    state.sql_candidate.sql,
                    intent,
                    dialect=(database.dialect or database.database_type)
                    if database else None,
                    schema=_deep_thaw(state.raw_schema_tables),
                )
            except asyncio.CancelledError:
                raise
            summary = result.to_dict()
            summary.update({
                "version": "semantic-intent-v1",
                "violation_codes": [item.rule_id for item in result.violations],
                "intent_fallback": False,
            })
        next_state = state.evolve(semantic_validation=summary)
        await _emit_delivery(
            self.delivery_sink,
            context,
            "semantic_validation",
            self.name,
            {
                "version": summary["version"],
                "status": summary["status"],
                "mode": self.mode,
                "violation_codes": summary["violation_codes"],
                "intent_fallback": summary["intent_fallback"],
            },
        )
        if self.mode == "enforce" and summary["status"] == "error":
            return StageResult.rejected(
                "semantic_conformance_failed",
                stage=self.name,
                error=_error(
                    "semantic_conformance_failed",
                    self.name,
                    "Generated SQL does not conform to the requested semantics",
                ),
            )
        return StageResult.success(
            next_state,
            stage=self.name,
            metadata={
                "status": summary["status"],
                "mode": self.mode,
                "violation_codes": summary["violation_codes"],
            },
        )


__all__ = ["SemanticContextStage", "SemanticRepairStage", "SemanticValidationStage"]
