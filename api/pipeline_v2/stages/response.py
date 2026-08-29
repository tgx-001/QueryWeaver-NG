"""Final response construction and best-effort memory persistence stage."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
from typing import Any, Optional

from api.observability import QueryExecutionContext

from ..delivery import DeliveryEventSink
from ..diagnostics import safe_error_diagnostics
from ..models import PipelineOutput, StageResult
from ..state import PipelineState, _deep_thaw, _safe_text
from .context import _emit_delivery, _error, _invoke, _state_value, _with_timeout


_TERMINAL_ERROR_CODES = {
    "governance_rejected": "sql_governance_violation",
    "demo_write_blocked": "demo_write_blocked",
}


def _state_sql(state: PipelineState) -> str:
    return state.sql_candidate.sql if state.sql_candidate is not None else ""


def _terminal_output(state: PipelineState) -> PipelineOutput:
    terminal = state.business_terminal
    message = state.terminal_message or ""
    is_valid = terminal in {"confirmation", "demo_write_blocked"}
    if terminal == "followup":
        is_valid = False
    error_code = state.execution_error_code or _TERMINAL_ERROR_CODES.get(terminal)
    error_message = message if terminal in {"governance_rejected", "demo_write_blocked"} else None
    candidate = state.sql_candidate
    analysis = _deep_thaw(state.analysis_result)
    if not isinstance(analysis, dict):
        analysis = {}

    def _analysis_text(name: str) -> str:
        value = analysis.get(name, "")
        if isinstance(value, (list, tuple)):
            return "- ".join(str(item) for item in value)
        return str(value or "")

    try:
        analysis_confidence = float(analysis.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        analysis_confidence = 0.0
    analysis_confidence = max(0.0, min(1.0, analysis_confidence))
    return PipelineOutput(
        sql=_state_sql(state),
        results=(),
        ai_response=message,
        confidence=candidate.confidence if candidate else analysis_confidence,
        is_valid=is_valid,
        is_destructive=state.is_destructive,
        requires_confirmation=state.requires_confirmation,
        error_code=error_code,
        error_message=error_message,
        initial_error_code=state.initial_error_code,
        healer_error_code=state.healer_error_code,
        missing_information=(
            candidate.missing_information
            if candidate else _analysis_text("missing_information")
        ) or "",
        ambiguities=(candidate.ambiguities if candidate else _analysis_text("ambiguities")) or "",
        explanation=(candidate.explanation if candidate else _analysis_text("explanation")) or "",
        replanning_rounds=state.replanning_rounds,
        supplementary_tables=state.supplementary_tables,
        governance=_deep_thaw(state.governance_summary),
    )


class ResponseAndPersistenceStage:
    """Build the final immutable output and persist memory without blocking it."""

    name = "response"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        formatter: Any = None,
        *,
        response_formatter: Any = None,
        persistence: Any = None,
        persistence_callback: Any = None,
        schema_modifying_checker: Any = None,
        timeout_seconds: Optional[float] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        self.formatter = formatter or response_formatter
        self.persistence = persistence or persistence_callback
        self.schema_modifying_checker = schema_modifying_checker
        self.timeout_seconds = timeout_seconds
        self.delivery_sink = delivery_sink

    async def _format(self, context: QueryExecutionContext, state: PipelineState) -> str:
        del context
        if self.formatter is None:
            return "Query executed successfully."
        candidate = state.sql_candidate
        query = state.query_input
        database = state.database_context
        results = state.query_results or ()
        return _safe_text(await _with_timeout(
            _invoke(
                self.formatter,
                {
                    "queries_history": list(query.chat_history) + [query.question],
                    "question_history": list(query.chat_history) + [query.question],
                    "question": query.question,
                    "user_question": query.question,
                    "result_history": list(query.result_history),
                    "sql_query": candidate.sql if candidate else "",
                    "sql": candidate.sql if candidate else "",
                    "query_results": results,
                    "results": results,
                    "db_description": database.db_description if database else "",
                    "database_description": database.db_description if database else "",
                    "state": state,
                },
                (query.question, candidate.sql if candidate else "", results),
                methods=("format", "format_response", "run"),
            ),
            self.timeout_seconds,
        ), 4000)

    async def _schema_modifying(self, state: PipelineState) -> bool:
        if self.schema_modifying_checker is None or state.sql_candidate is None:
            return False
        result = await _with_timeout(
            _invoke(
                self.schema_modifying_checker,
                {"sql": state.sql_candidate.sql, "sql_query": state.sql_candidate.sql,
                 "state": state},
                (state.sql_candidate.sql,),
                methods=("check", "is_schema_modifying", "run"),
            ),
            self.timeout_seconds,
        )
        if isinstance(result, (tuple, list)):
            return bool(result[0]) if result else False
        return bool(result)

    async def _persist(self, state: PipelineState, output: PipelineOutput) -> None:
        if self.persistence is None or state.memory_tool is None:
            return
        query = state.query_input
        await _with_timeout(
            _invoke(
                self.persistence,
                {
                    "memory_tool": state.memory_tool,
                    "tool": state.memory_tool,
                    "question": query.question,
                    "sql_query": output.sql,
                    "sql": output.sql,
                    "success": output.error_code is None and output.is_valid,
                    "error": output.error_message or "",
                    "full_response": output.authorized_dict(),
                    "output": output,
                },
                (state.memory_tool, query.question, output.sql),
                methods=("persist", "save", "run"),
            ),
            self.timeout_seconds,
        )

    @staticmethod
    def _error_output(state: PipelineState, code: str, message: str) -> PipelineOutput:
        candidate = state.sql_candidate
        return PipelineOutput(
            sql=_state_sql(state),
            results=(),
            ai_response=message,
            confidence=candidate.confidence if candidate else 0.0,
            # A generated SQL candidate remains syntactically/translationally
            # valid even when execution or response formatting fails.  The
            # error fields carry the runtime failure separately.
            is_valid=candidate is not None,
            is_destructive=state.is_destructive,
            requires_confirmation=state.requires_confirmation,
            error_code=code,
            error_message=message,
            initial_error_code=state.initial_error_code,
            healer_error_code=state.healer_error_code,
            missing_information=(candidate.missing_information if candidate else "") or "",
            ambiguities=(candidate.ambiguities if candidate else "") or "",
            explanation=(candidate.explanation if candidate else "") or "",
            replanning_rounds=state.replanning_rounds,
            supplementary_tables=state.supplementary_tables,
            governance=_deep_thaw(state.governance_summary),
        )

    async def run(
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineOutput]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Response input is invalid"),
                stage=self.name,
            )
        if state.business_terminal != "none":
            output = _terminal_output(state)
            return StageResult.success(output, stage=self.name)
        if state.execution_error_code:
            output = self._error_output(
                state,
                state.execution_error_code,
                state.execution_error_public_message or "Error executing SQL query",
            )
            return StageResult.success(output, stage=self.name)
        try:
            step = "4" if await self._schema_modifying(state) else "3"
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": f"Step {step}: Generating user-friendly response"},
            )
            response = await self._format(context, state)
            candidate = state.sql_candidate
            rows = state.query_results or ()
            output = PipelineOutput(
                sql=candidate.sql if candidate else "",
                results=rows,
                ai_response=response,
                confidence=candidate.confidence if candidate else 0.0,
                is_valid=True,
                is_destructive=state.is_destructive,
                requires_confirmation=state.requires_confirmation,
                initial_error_code=state.initial_error_code,
                healer_error_code=state.healer_error_code,
                missing_information=(candidate.missing_information if candidate else "") or "",
                ambiguities=(candidate.ambiguities if candidate else "") or "",
                explanation=(candidate.explanation if candidate else "") or "",
                replanning_rounds=state.replanning_rounds,
                supplementary_tables=state.supplementary_tables,
                result_truncated=bool(getattr(rows, "truncated", False)),
                result_row_limit=getattr(rows, "row_limit", None),
                governance=_deep_thaw(state.governance_summary),
            )
            await _emit_delivery(
                self.delivery_sink, context, "ai_response", self.name,
                {"message": response}, final_response=True,
            )
            try:
                await self._persist(state, output)
            except Exception:  # pylint: disable=broad-exception-caught
                context.trace.add_warning("memory_persistence_failed")
            return StageResult.success(output, stage=self.name)
        except asyncio.TimeoutError as exc:
            output = self._error_output(state, "response_timeout", "Response formatting timed out")
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                {
                    "error_code": "response_timeout",
                    "message": output.error_message,
                    **safe_error_diagnostics(exc, retryable=True),
                },
                final_response=True,
            )
            return StageResult.success(output, stage=self.name)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            output = self._error_output(state, "response_format_failed", "Unable to format query response")
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                {
                    "error_code": "response_format_failed",
                    "message": output.error_message,
                    **safe_error_diagnostics(exc),
                },
                final_response=True,
            )
            return StageResult.success(output, stage=self.name)


__all__ = ["ResponseAndPersistenceStage"]
