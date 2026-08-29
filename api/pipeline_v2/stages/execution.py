"""SQL execution, guarded healing, and bounded result delivery stage."""
# pylint: disable=duplicate-code,too-many-instance-attributes,too-many-locals
# pylint: disable=try-except-raise,raise-missing-from

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Mapping, Optional

from api.capabilities import QueryRows, SqlExecutionError
from api.capabilities.dialect import DialectRegistry
from api.governance import evaluate_sql_governance
from api.observability import QueryExecutionContext

from ..delivery import DeliveryEventSink
from ..models import SqlCandidate, StageResult
from ..state import PipelineState, _deep_thaw, _safe_text, _sql_signature
from .governance import (
    _decision_mapping,
    _governance_event_payload,
    _normalize_decision,
)
from .context import _emit_delivery, _error, _invoke, _state_value, _with_timeout


class _GuardError(RuntimeError):
    """Private guard failure carrying only stable fields to the stage."""

    def __init__(
        self,
        code: str,
        public_message: str,
        *,
        phase: Optional[str] = None,
        summary: Optional[Mapping[str, Any]] = None,
    ):
        self.code = code
        self.public_message = public_message
        self.phase = phase
        self.summary = dict(summary or {})
        super().__init__(public_message)


def _error_fields(error: BaseException) -> tuple[str, str, bool]:
    if isinstance(error, asyncio.TimeoutError):
        return "query_timeout", "SQL execution timed out", True
    code = getattr(error, "code", None) or "query_execution_failed"
    public_message = getattr(error, "public_message", None) or "SQL execution failed"
    retryable = bool(getattr(error, "retryable", True))
    return _safe_text(code, 128), _safe_text(public_message, 512), retryable


def _final_execution_error_code(
    initial_code: Optional[str],
    healer_code: Optional[str],
) -> str:
    """Choose a stable final code without hiding a database syntax failure.

    A healer request can itself time out after the database already returned a
    useful error (notably MySQL 1064).  Preserve the initial code for timeout
    masking only; policy/guard failures and explicit healer-unavailable codes
    remain the final business outcome.
    """

    initial = _safe_text(initial_code, 128) if initial_code else ""
    healer = _safe_text(healer_code, 128) if healer_code else ""
    if initial and healer in {"query_timeout", "model_timeout", "healer_timeout"}:
        return initial
    return healer or initial or "query_execution_failed"


def _rows(value: Any) -> QueryRows:
    if isinstance(value, QueryRows):
        return value
    if value is None:
        return QueryRows()
    if isinstance(value, list):
        return QueryRows(value)
    try:
        return QueryRows(list(value))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise SqlExecutionError(
            "invalid_query_result", False,
            "SQL runner returned an invalid result", cause=exc,
        ) from None


class SqlExecutionAndHealingStage:
    """Execute one generated candidate and optionally heal execution errors."""

    name = "execution"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        sql_runner: Any = None,
        *,
        runner: Any = None,
        healer: Any = None,
        healer_agent: Any = None,
        governance_guard: Any = None,
        governance_policy: Any = None,
        destructive_classifier: Any = None,
        dialect_registry: Optional[DialectRegistry] = None,
        timeout_seconds: Optional[float] = None,
        max_rows: Optional[int] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
        max_healing_attempts: int = 3,
        semantic_checker: Any = None,
        semantic_mode: str = "observe",
    ):
        if max_healing_attempts < 0:
            raise ValueError("max_healing_attempts must be non-negative")
        self.sql_runner = sql_runner or runner
        self.healer = healer or healer_agent
        self.governance_guard = governance_guard
        self.governance_policy = governance_policy
        self.destructive_classifier = destructive_classifier
        self.dialect_registry = dialect_registry or DialectRegistry()
        self.timeout_seconds = timeout_seconds
        self.max_rows = max_rows
        self.delivery_sink = delivery_sink
        self.max_healing_attempts = max_healing_attempts
        self.semantic_checker = semantic_checker
        self.semantic_mode = semantic_mode

    async def _semantic_guard(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        sql: str,
        phase: str,
    ) -> None:
        """Re-check every healed SQL against the original semantic intent."""

        if self.semantic_checker is None or not phase.startswith("healed"):
            return
        analysis = _deep_thaw(state.analysis_result)
        intent = analysis.get("semantic_intent") if isinstance(analysis, Mapping) else None
        if not intent:
            return
        database = state.database_context
        result = self.semantic_checker.check(
            sql,
            intent,
            dialect=(database.dialect or database.database_type) if database else None,
            schema=_deep_thaw(state.raw_schema_tables),
        )
        await _emit_delivery(
            self.delivery_sink,
            context,
            "semantic_validation",
            self.name,
            {
                "phase": phase,
                "status": result.status,
                "mode": self.semantic_mode,
                "violation_codes": [item.rule_id for item in result.violations],
            },
        )
        if self.semantic_mode == "enforce" and result.status == "error":
            raise _GuardError(
                "semantic_conformance_failed",
                "Healed SQL does not conform to the requested semantics",
                phase=phase,
            )

    @staticmethod
    def _runner_from_state(state: PipelineState, injected: Any) -> Any:
        if injected is not None:
            return injected
        bundle = state.capability_bundle
        return getattr(bundle, "runner", getattr(bundle, "sql_runner", None))

    async def _execute(self, runner: Any, sql: str) -> QueryRows:
        if runner is None:
            raise SqlExecutionError(
                "sql_runner_unavailable", False,
                "SQL execution capability is unavailable",
            )
        callback = getattr(runner, "execute", runner)
        result = await _with_timeout(
            _invoke(
                callback,
                {"sql": sql, "sql_query": sql,
                 "timeout_seconds": self.timeout_seconds, "max_rows": self.max_rows},
                (sql,),
            ),
            self.timeout_seconds,
        )
        return _rows(result)

    @staticmethod
    def _guard_summary(value: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        if isinstance(value, Mapping):
            summary = _normalize_decision(value)
        else:
            summary = _normalize_decision(_decision_mapping(value))
        return summary, _governance_event_payload(value, summary)

    async def _classify_healed(
        self, state: PipelineState, candidate: SqlCandidate, sql: str,
    ) -> tuple[str, bool]:
        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        if self.destructive_classifier is not None:
            result = await _with_timeout(
                _invoke(
                    self.destructive_classifier,
                    {"sql": sql, "sql_query": sql,
                     "database_type": database_type, "db_type": database_type},
                    (sql, database_type),
                    methods=("classify_destructive", "classify"),
                ),
                self.timeout_seconds,
            )
        else:
            adapter = getattr(state.capability_bundle, "dialect", None)
            if adapter is None:
                adapter = self.dialect_registry.get(database_type)
            result = adapter.classify_destructive(sql)
        if not isinstance(result, (tuple, list)) or len(result) < 2:
            raise _GuardError("healed_safety_failed", "Healed SQL safety validation failed")
        return _safe_text(result[0], 64), bool(result[1])

    async def _guard(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        candidate: SqlCandidate,
        sql: str,
        phase: str,
    ) -> dict[str, Any]:
        await self._semantic_guard(context, state, sql, phase)
        database = state.database_context
        database_type = database.database_type if database else candidate.dialect
        guard = self.governance_guard or evaluate_sql_governance
        result = await _with_timeout(
            _invoke(
                guard,
                {"sql": sql, "sql_query": sql, "database_type": database_type,
                 "db_type": database_type, "phase": phase,
                 "policy": self.governance_policy},
                (sql, database_type),
                methods=("evaluate", "guard", "inspect", "run"),
            ),
            self.timeout_seconds,
        )
        summary, event_payload = self._guard_summary(result)
        if summary["enabled"]:
            await _emit_delivery(
                self.delivery_sink, context, "sql_governance", self.name, event_payload,
            )
        if not summary["allowed"]:
            raise _GuardError(
                summary["error_code"] or "sql_governance_violation",
                "SQL governance policy rejected the query",
                phase=phase,
                summary=summary,
            )
        if phase == "healed":
            _operation, destructive = await self._classify_healed(state, candidate, sql)
            if destructive:
                raise _GuardError(
                    "healed_destructive_blocked",
                    "Healed SQL was rejected by the safety policy",
                    phase=phase,
                )
        return summary

    async def _healing(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        candidate: SqlCandidate,
        runner: Any,
        initial_error: str,
    ) -> tuple[Optional[str], Optional[QueryRows], int, Optional[str]]:
        # The healing model is an explicit dependency.  Instantiating the
        # production agent here would make a supposedly pure Pipeline V2 stage
        # reach an external model when a caller forgot to configure healing.
        # A missing healer is therefore a stable, fail-closed outcome.
        healer = self.healer
        if healer is None:
            raise _GuardError("healer_unavailable", "SQL healing capability is unavailable")
        attempts = 0
        last_code: Optional[str] = None
        executed_rows: dict[str, QueryRows] = {}

        async def execute_healed(sql: str) -> QueryRows:
            nonlocal last_code
            try:
                await self._guard(context, state, candidate, sql, "healed")
                rows = await self._execute(runner, sql)
                executed_rows[sql] = rows
                return rows
            except _GuardError as exc:
                last_code = exc.code
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                last_code, _message, _retryable = _error_fields(exc)
                raise

        database = state.database_context
        query = state.query_input
        result = await _with_timeout(
            _invoke(
                healer,
                {
                    "initial_sql": candidate.sql,
                    "initial_error": initial_error,
                    "execute_sql_func": execute_healed,
                    "db_description": database.db_description if database else "",
                    "question": query.question,
                    "database_type": database.database_type if database else candidate.dialect,
                },
                (candidate.sql, initial_error, execute_healed),
                methods=("heal_and_execute",),
            ),
            self.timeout_seconds,
        )
        if not isinstance(result, Mapping):
            raise _GuardError("healing_failed", "SQL healing failed")
        attempts = int(result.get("attempts", 0) or 0)
        healed_sql = str(result.get("sql_query") or "").strip() or None
        query_results = None
        if result.get("success") and healed_sql:
            # A custom healer may return a candidate without using the
            # execute callback.  Enforce the callback contract here as a
            # defensive fallback so no healed SQL bypasses guard+runner.
            if healed_sql not in executed_rows:
                await self._guard(context, state, candidate, healed_sql, "healed")
                query_results = await self._execute(runner, healed_sql)
            elif result.get("query_results") is not None:
                query_results = _rows(result.get("query_results"))
            else:
                query_results = executed_rows[healed_sql]
        return (
            healed_sql,
            query_results,
            attempts,
            last_code or ("healing_failed" if not result.get("success") else None),
        )

    async def run(
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Execution input is invalid"),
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
        runner = self._runner_from_state(state, self.sql_runner)
        await _emit_delivery(
            self.delivery_sink, context, "reasoning_step", self.name,
            {"message": "Step 2: Executing SQL query"},
        )
        try:
            rows = await self._execute(runner, candidate.sql)
            next_state = state.evolve(
                query_results=rows,
                execution_error_code=None,
                initial_error_code=None,
                healer_error_code=None,
                execution_error_public_message=None,
                healing_attempts=0,
            )
            await self._emit_result_events(context, rows)
            return StageResult.success(next_state, stage=self.name)
        except asyncio.CancelledError:
            raise
        except Exception as initial_exc:  # pylint: disable=broad-exception-caught
            code, public_message, _retryable = _error_fields(initial_exc)
            healing_state = state.evolve(
                initial_error_code=code,
                healer_error_code=None,
            )
            attempts = 0
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": "Step 2a: SQL execution failed, attempting to heal query..."},
            )
            try:
                healed_sql, healed_rows, attempts, heal_code = await self._healing(
                    context, healing_state, candidate, runner, public_message,
                )
                if healed_sql is None or healed_rows is None:
                    raise _GuardError(heal_code or code, "SQL healing failed")
                healed_candidate = replace(
                    candidate,
                    sql=healed_sql,
                    source="healed",
                    signature=_sql_signature(healed_sql),
                )
                final_guard = await self._guard(
                    context, state, healed_candidate, healed_sql, "healed_final",
                )
                if not final_guard["allowed"]:
                    raise _GuardError(
                        final_guard["error_code"] or "sql_governance_violation",
                        "SQL governance policy rejected the healed query",
                        phase="healed_final",
                        summary=final_guard,
                    )
                healed_candidate = replace(
                    healed_candidate,
                    signature=final_guard.get("signature") or _sql_signature(healed_sql),
                )
                next_state = state.evolve(
                    sql_candidate=healed_candidate,
                    query_results=healed_rows,
                    healing_attempts=attempts,
                    execution_error_code=None,
                    initial_error_code=code,
                    healer_error_code=heal_code,
                    execution_error_public_message=None,
                    terminal_message=None,
                    governance_summary=final_guard,
                )
                await _emit_delivery(
                    self.delivery_sink, context, "healing_success", self.name,
                    {
                        "message": (
                            "✅ Query healed and executed successfully after "
                            f"{attempts} attempt(s)"
                        ),
                        "healed_sql": healed_sql,
                        "attempts": attempts,
                    },
                )
                await self._emit_result_events(context, healed_rows)
                return StageResult.success(next_state, stage=self.name)
            except asyncio.CancelledError:
                raise
            except Exception as healing_exc:  # pylint: disable=broad-exception-caught
                heal_code = (
                    "query_timeout"
                    if isinstance(healing_exc, asyncio.TimeoutError)
                    else getattr(healing_exc, "code", None) or code
                )
                heal_code = _safe_text(heal_code, 128)
                final_code = _final_execution_error_code(code, heal_code)
                attempts = int(attempts or 0)
                message = "Error executing SQL query"
                terminal = state.business_terminal
                terminal_message = message
                guard_error = (
                    healing_exc if isinstance(healing_exc, _GuardError) else None
                )
                # A final policy decision is a business terminal, while a
                # pre-execution healed candidate rejection remains an
                # execution/healing error (and therefore cannot be retried by
                # the response stage as if it had produced rows).
                if (
                    guard_error is not None and guard_error.phase == "healed_final"
                ):
                    terminal = "governance_rejected"
                    terminal_message = "SQL governance policy rejected the healed query"
                next_state = state.evolve(
                    query_results=None,
                    execution_error_code=final_code,
                    initial_error_code=code,
                    healer_error_code=heal_code,
                    execution_error_public_message=message,
                    healing_attempts=attempts,
                    business_terminal=terminal,
                    terminal_message=terminal_message,
                    governance_summary=(
                        guard_error.summary
                        if guard_error is not None and guard_error.summary
                        else state.governance_summary
                    ),
                )
                await _emit_delivery(
                    self.delivery_sink, context, "healing_failed", self.name,
                    {
                        "message": f"❌ Failed to heal query after {attempts} attempt(s)",
                        "attempts": attempts,
                        "error_code": final_code,
                        "execution_error_code": final_code,
                        "initial_error_code": code,
                        "healer_error_code": heal_code,
                    },
                )
                await _emit_delivery(
                    self.delivery_sink, context, "error", self.name,
                    {
                        "error_code": final_code,
                        "execution_error_code": final_code,
                        "initial_error_code": code,
                        "healer_error_code": heal_code,
                        "message": message,
                    },
                    final_response=True,
                )
                return StageResult.success(next_state, stage=self.name)

    async def _emit_result_events(
        self, context: QueryExecutionContext, rows: QueryRows,
    ) -> None:
        if rows:
            await _emit_delivery(
                self.delivery_sink, context, "query_result", self.name,
                {"data": list(rows)},
            )
        if getattr(rows, "truncated", False):
            row_limit = getattr(rows, "row_limit", None)
            await _emit_delivery(
                self.delivery_sink, context, "result_truncated", self.name,
                {
                    "message": (
                        "Query returned more rows than the configured limit; "
                        f"showing the first {row_limit} rows."
                    ),
                    "row_limit": row_limit,
                },
            )


__all__ = ["SqlExecutionAndHealingStage"]
