"""Streaming facade for the opt-in Pipeline V2 pipeline.

This module is the only gray-release adapter between the extracted stages and
the legacy ``run_query`` generator.  Internal ``PipelineEvent``/trace data is
never delivered here.  Stages write authorized client events to one queue;
the facade drains that queue and emits the legacy-shaped dictionaries followed
by the existing ``_Final(QueryResult)`` sentinel.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import replace
from typing import Any, AsyncGenerator, Callable, Mapping, Optional, Union

from api.core.pipeline import validate_and_truncate_chat, validate_custom_model
from api.core.result_models import QueryAnalysis, QueryMetadata, QueryResult
from api.observability import (
    QueryExecutionContext,
    create_execution_context,
    current_execution_context,
)
from api.observability.provider import safe_start_trace

from .defaults import build_default_stages
from .delivery import DeliveryEvent, QueueDeliveryEventSink
from .models import PipelineOutput, QueryInput
from .orchestrator import PipelineOrchestrator, PipelineRunResult
from .state import PipelineState, _deep_thaw, _safe_text


def _query_input(
    user_id: str,
    graph_id: str,
    chat_data: Any,
    context: QueryExecutionContext,
) -> QueryInput:
    """Normalize a request while keeping the current question out of history."""

    queries, results, instructions, use_user_rules = validate_and_truncate_chat(chat_data)
    if not queries:
        raise ValueError("Invalid or missing chat history")
    question = str(queries[-1])
    # ``validate_and_truncate_chat`` has already applied the legacy window.  A
    # current question belongs in ``question`` only; duplicating it in
    # ``chat_history`` changes Agent prompts and follow-up semantics.
    history = tuple(str(item) for item in queries[:-1])
    result_history = tuple(str(item) for item in (results or ()))
    return QueryInput(
        request_id=context.request_id,
        user_id=user_id,
        graph_id=graph_id,
        question=question,
        conversation_id=context.conversation_id,
        database_id=graph_id,
        chat_history=history,
        result_history=result_history,
        instructions=instructions,
        use_user_rules=bool(use_user_rules),
        # Legacy ChatRequest defaults to True, while ad-hoc SDK request
        # objects historically defaulted to False.  Preserve getattr's
        # behavior used by the legacy generator.
        use_memory=bool(getattr(chat_data, "use_memory", False)),
    )


def _final_message(events: list[DeliveryEvent]) -> str:
    """Extract only a bounded client-facing message from delivered events."""

    for event in reversed(events):
        payload = event.payload
        message = payload.get("message") if isinstance(payload, Mapping) else None
        if message:
            return _safe_text(message, 4000)
    return "Pipeline failed to produce a response"


def _fallback_output(
    run_result: Optional[PipelineRunResult],
    events: list[DeliveryEvent],
    producer_error: Optional[BaseException] = None,
) -> PipelineOutput:
    """Build a stable output for terminal technical/relevancy outcomes."""

    if run_result is not None:
        result = run_result.final_result
        if result.status == "success" and isinstance(result.value, PipelineOutput):
            return result.value
        state = run_result.last_successful_value
        if isinstance(state, PipelineState) and state.business_terminal != "none":
            # A custom stage factory may terminate before ResponseStage.  Keep
            # this fallback equivalent to the response stage's terminal shape.
            message = state.terminal_message or _final_message(events)
            terminal = state.business_terminal
            candidate = state.sql_candidate
            return PipelineOutput(
                sql=candidate.sql if candidate else "",
                ai_response=message,
                confidence=candidate.confidence if candidate else 0.0,
                is_valid=terminal in {"confirmation", "demo_write_blocked"},
                is_destructive=state.is_destructive,
                requires_confirmation=state.requires_confirmation,
                error_code=state.execution_error_code,
                initial_error_code=state.initial_error_code,
                healer_error_code=state.healer_error_code,
                error_message=(
                    message if terminal == "governance_rejected" else None
                ),
                missing_information=(candidate.missing_information if candidate else "") or "",
                ambiguities=(candidate.ambiguities if candidate else "") or "",
                explanation=(candidate.explanation if candidate else "") or "",
                replanning_rounds=state.replanning_rounds,
                supplementary_tables=state.supplementary_tables,
                governance=_deep_thaw(state.governance_summary),
            )

        error = result.error if result is not None else None
        if result is not None and result.status == "rejected" and error is None:
            # Off-topic/follow-up rejection is a valid business outcome, not
            # an execution error.  Legacy QueryResult leaves error_message
            # empty for this branch.
            return PipelineOutput(
                ai_response=_final_message(events),
                is_valid=False,
            )
        if error is not None:
            code = error.code
            message = error.public_message
        else:
            code = "pipeline_failed"
            message = _final_message(events)
        # Do not use ``str(producer_error)``: provider/driver exceptions may
        # contain SQL, URLs, or credentials.  The type is intentionally not
        # exposed either; a stable public message is sufficient.
        del producer_error
        return PipelineOutput(
            ai_response=_safe_text(message, 4000),
            is_valid=False,
            error_code=_safe_text(code, 128),
            error_message=_safe_text(message, 512),
        )

    return PipelineOutput(
        ai_response=_final_message(events),
        is_valid=False,
        error_code="pipeline_failed",
        error_message="Pipeline failed to produce a response",
    )


def _to_query_result(
    output: PipelineOutput,
    context: QueryExecutionContext,
    elapsed_seconds: float,
    delivery_events: Optional[list[DeliveryEvent]] = None,
) -> QueryResult:
    """Map V2 output to the existing flat QueryResult contract."""

    # ``authorized_dict`` is the explicit boundary where SQL and rows are
    # allowed to cross into the client-facing QueryResult.
    authorized = output.authorized_dict()
    governance = output.to_dict().get("governance") or {}
    if not isinstance(governance, dict):
        governance = {}
    metadata = QueryMetadata(
        confidence=output.confidence,
        execution_time=max(0.0, elapsed_seconds),
        is_valid=output.is_valid,
        is_destructive=output.is_destructive,
        requires_confirmation=output.requires_confirmation,
        replanning_rounds=output.replanning_rounds,
        supplementary_tables=list(output.supplementary_tables),
        result_truncated=output.result_truncated,
        result_row_limit=output.result_row_limit,
        request_id=context.request_id,
        stage_timings=dict(context.trace.stage_timings),
        warnings=list(context.trace.warnings),
        sql_governance=governance,
        initial_error_code=output.initial_error_code,
        healer_error_code=output.healer_error_code,
        execution_error_code=(
            output.error_code
            if output.initial_error_code or output.healer_error_code
            else None
        ),
    )
    ai_response = output.ai_response
    # Confirmation SQL is an authorized delivery payload.  PipelineState and
    # PipelineOutput intentionally redact it, so recover the exact legacy
    # client message only at this explicit QueryResult boundary.
    for event in reversed(delivery_events or []):
        if event.type == "destructive_confirmation":
            message = event.payload.get("message")
            if message:
                ai_response = str(message)
                break
        if event.type == "followup_questions" and not output.is_valid:
            message = event.payload.get("message")
            if message:
                ai_response = str(message)
                break
    return QueryResult(
        sql_query=str(authorized.get("sql", "")),
        results=list(authorized.get("results", []) or []),
        ai_response=ai_response,
        metadata=metadata,
        analysis=QueryAnalysis(
            missing_information=output.missing_information,
            ambiguities=output.ambiguities,
            explanation=output.explanation,
        ),
        error_message=output.error_message,
    )


def _final_sentinel(result: QueryResult) -> Any:
    """Import the legacy sentinel lazily to avoid a text2sql import cycle."""

    # pylint: disable=import-outside-toplevel
    from api.core.text2sql import _Final

    return _Final(result)


class PipelineV2Facade:
    """Own a request-scoped queue, producer task, and Pipeline V2 run."""

    def __init__(
        self,
        *,
        stage_factory: Optional[Callable[..., Any]] = None,
        dependencies: Optional[Mapping[str, Any]] = None,
        queue_maxsize: int = 0,
        orchestrator_factory: Optional[Callable[..., PipelineOrchestrator]] = None,
    ):
        if queue_maxsize < 0:
            raise ValueError("queue_maxsize must be non-negative")
        self.stage_factory = stage_factory or build_default_stages
        self.dependencies = dependencies
        self.queue_maxsize = queue_maxsize
        self.orchestrator_factory = orchestrator_factory or PipelineOrchestrator

    def _make_stages(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        user_id: str,
        graph_id: str,
        chat_data: Any,
        db: Any,
        sink: QueueDeliveryEventSink,
        query_input: QueryInput,
    ) -> Any:
        """Invoke custom stage factories without imposing private kwargs."""

        values = {
            "user_id": user_id,
            "graph_id": graph_id,
            "db": db,
            "custom_api_key": getattr(chat_data, "custom_api_key", None),
            "custom_model": getattr(chat_data, "custom_model", None),
            "delivery_sink": sink,
            "dependencies": self.dependencies,
            "chat_data": chat_data,
            "queries_history": list(query_input.chat_history) + [query_input.question],
            "result_history": list(query_input.result_history),
            "instructions": query_input.instructions,
            "use_user_rules": query_input.use_user_rules,
        }
        try:
            parameters = tuple(inspect.signature(self.stage_factory).parameters.values())
        except (TypeError, ValueError):
            # Some extension callables intentionally do not expose a Python
            # signature.  Let their own contract receive the complete mapping.
            return self.stage_factory(**values)
        if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters):
            return self.stage_factory(**values)
        accepted = {
            parameter.name for parameter in parameters
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
        }
        return self.stage_factory(**{
            key: value for key, value in values.items() if key in accepted
        })

    async def stream(  # pylint: disable=too-many-locals,too-many-statements,too-many-branches
        self,
        user_id: str,
        graph_id: str,
        chat_data: Any,
        db: Any = None,
        *,
        execution_context: Optional[QueryExecutionContext] = None,
    ) -> AsyncGenerator[Union[dict[str, Any], Any], None]:
        """Yield legacy dictionaries followed by one ``_Final(QueryResult)``."""

        own_context = execution_context is None
        context = execution_context or create_execution_context(user_id, graph_id)
        token = None
        if own_context:
            token = current_execution_context.set(context)
            context.trace = safe_start_trace(context)
        started = time.perf_counter()
        sink = QueueDeliveryEventSink(maxsize=self.queue_maxsize)
        delivery_events: list[DeliveryEvent] = []
        producer: Optional[asyncio.Task] = None
        holder: dict[str, Any] = {}
        final_result: Optional[QueryResult] = None
        try:
            validate_custom_model(getattr(chat_data, "custom_model", None))
            query_input = _query_input(user_id, graph_id, chat_data, context)
            # The factory receives secrets only as closure arguments.  They
            # are never copied into QueryInput/State/trace.
            stages = self._make_stages(
                user_id, graph_id, chat_data, db, sink, query_input,
            )
            if inspect.isawaitable(stages):
                stages = await stages
            orchestrator = self.orchestrator_factory(stages)
            initial_state = PipelineState(query_input)

            async def _produce() -> None:
                try:
                    holder["run_result"] = await orchestrator.run(context, initial_state)
                except asyncio.CancelledError:
                    holder["cancelled"] = True
                    raise
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    # Orchestrator normally converts stage failures to stable
                    # results.  This boundary handles custom factories and
                    # telemetry failures without leaking their exception text.
                    holder["producer_error"] = exc
                finally:
                    await sink.close()

            producer = asyncio.create_task(_produce())
            async for event in sink.consume():
                delivery_events.append(event)
                yield event.to_legacy_dict()
            await producer
            if holder.get("cancelled"):
                raise asyncio.CancelledError
            run_result = holder.get("run_result")
            output = _fallback_output(run_result, delivery_events, holder.get("producer_error"))
            output = replace(output, execution_time=max(0.0, time.perf_counter() - started))
            final_result = _to_query_result(
                output, context, output.execution_time, delivery_events,
            )
            yield _final_sentinel(final_result)
        except asyncio.CancelledError:
            if producer is not None and not producer.done():
                producer.cancel()
            if producer is not None:
                await asyncio.gather(producer, return_exceptions=True)
            await sink.cancel()
            raise
        finally:
            if producer is not None and not producer.done():
                producer.cancel()
            if producer is not None:
                await asyncio.gather(producer, return_exceptions=True)
            await sink.close()
            if own_context:
                status = "cancelled" if holder.get("cancelled") else "success"
                if holder.get("producer_error") or (
                    final_result is not None and final_result.error_message
                ):
                    status = "error"
                context.trace.finish(status=status)
                if token is not None:
                    try:
                        current_execution_context.reset(token)
                    except (ValueError, RuntimeError):
                        current_execution_context.set(None)

    async def run(self, *args: Any, **kwargs: Any) -> AsyncGenerator[Union[dict[str, Any], Any], None]:
        """Alias used by callers that treat a facade as a pipeline runner."""

        async for item in self.stream(*args, **kwargs):
            yield item

    async def run_pipeline(
        self, *args: Any, **kwargs: Any,
    ) -> AsyncGenerator[Union[dict[str, Any], Any], None]:
        """Explicitly named alias for integration/adaptor callers."""

        async for item in self.stream(*args, **kwargs):
            yield item


async def run_pipeline_v2(  # pylint: disable=too-many-arguments
    user_id: str,
    graph_id: str,
    chat_data: Any,
    db: Any = None,
    *,
    execution_context: Optional[QueryExecutionContext] = None,
    stage_factory: Optional[Callable[..., Any]] = None,
    dependencies: Optional[Mapping[str, Any]] = None,
) -> AsyncGenerator[Union[dict[str, Any], Any], None]:
    """Convenience async generator for the text2sql gray-release branch."""

    facade = PipelineV2Facade(
        stage_factory=stage_factory,
        dependencies=dependencies,
    )
    async for item in facade.stream(
        user_id,
        graph_id,
        chat_data,
        db=db,
        execution_context=execution_context,
    ):
        yield item


__all__ = ["PipelineV2Facade", "run_pipeline_v2"]
