"""Concurrent Context Fan-out stage with explicit cancellation/degradation."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Optional

from api.config import Config
from api.observability import QueryExecutionContext
from api.observability.provider import safe_record_event

from ..models import StageResult
from ..state import PipelineState


class ContextFanoutStage:
    """Run existing independent context stages behind one feature flag.

    Schema is required; metric behavior remains owned by the injected schema
    stage. Relevancy failure/timeout fails open, while an explicit business
    rejection cancels outstanding work. Memory failures already degrade in
    the existing MemoryContextStage. When the fan-out deadline itself fires,
    an explicitly enabled schema stage may recover from real database metadata.
    """

    name = "context_fanout"

    def __init__(
        self,
        relevancy_stage: Any,
        schema_stage: Any,
        memory_stage: Any,
        *,
        timeout_seconds: Optional[float] = None,
    ):
        self.relevancy_stage = relevancy_stage
        self.schema_stage = schema_stage
        self.memory_stage = memory_stage
        self.timeout_seconds = timeout_seconds

    @staticmethod
    async def _run(stage: Any, context: QueryExecutionContext, state: PipelineState):
        return await stage.run(context, state)

    @staticmethod
    def _completed_outcome(task: asyncio.Task[Any]) -> Any:
        """Read a completed child without turning cancellation into an error."""

        if not task.done() or task.cancelled():
            return None
        try:
            return task.result()
        except BaseException:  # child failures remain an unavailable outcome
            return None

    async def _recover_schema(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
    ) -> Optional[StageResult[PipelineState]]:
        """Ask the schema stage for its bounded real-metadata fallback."""

        enabled = getattr(
            self.schema_stage,
            "fallback_enabled",
            getattr(Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False),
        )
        if not enabled:
            return None
        recovery = None
        for name in ("recover", "recover_from_timeout", "fallback"):
            candidate = getattr(self.schema_stage, name, None)
            if callable(candidate):
                recovery = candidate
                break
        if recovery is None:
            return None
        try:
            try:
                result = recovery(context, state, reason="context_fanout_timeout")
            except TypeError:
                # Keep compatibility with small injected stages that expose a
                # two-argument public recovery method.
                result = recovery(context, state)
            if inspect.isawaitable(result):
                result = await result
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except Exception:  # pragma: no cover - optional recovery boundary
            context.trace.add_warning("context_fanout_schema_fallback_failed")
            self._record_recovery_event(context, status="fallback_failed")
            return None
        if isinstance(result, StageResult) and result.status == "success":
            return result
        self._record_recovery_event(context, status="fallback_failed")
        return None

    @staticmethod
    def _record_recovery_event(
        context: QueryExecutionContext,
        *,
        status: str,
    ) -> None:
        """Record only bounded fan-out recovery status on a failed fallback."""

        payload = {
            "status": status[:32],
            "schema_fallback": True,
            "schema_reused": False,
            "relevancy_degraded": True,
            "memory_degraded": True,
        }
        context.trace.metadata["context_fanout"] = dict(payload)
        context.trace.record_metric("context_fanout_recovery_failed", 1.0)
        safe_record_event(context, "context_fanout", payload)

    @staticmethod
    def _merge(
        context: QueryExecutionContext,
        schema: Any,
        relevancy: Any,
        memory: Any,
        *,
        outer_timeout_recovered: bool = False,
    ) -> StageResult[PipelineState]:
        """Merge child stage values while applying the existing degradation rules."""

        if isinstance(schema, BaseException):
            return StageResult.failed(reason="schema_retrieval_failed", stage="context_fanout")
        if not isinstance(schema, StageResult) or schema.status != "success":
            return schema if isinstance(schema, StageResult) else StageResult.failed(
                reason="schema_retrieval_failed", stage="context_fanout",
            )
        if isinstance(relevancy, StageResult) and relevancy.status == "rejected":
            return relevancy

        state = schema.value
        relevancy_ok = isinstance(relevancy, StageResult) and relevancy.status == "success"
        if relevancy_ok:
            state = state.evolve(relevancy_result=relevancy.value.relevancy_result)
        else:
            state = state.evolve(relevancy_result={
                "answer": "On-topic",
                "reason": "context_fanout_fail_open",
            })
        memory_ok = isinstance(memory, StageResult) and memory.status == "success"
        if memory_ok:
            state = state.evolve(
                memory_context=memory.value.memory_context,
                memory_tool=memory.value.memory_tool,
                retrieved_context=state.retrieved_context.__class__(
                    tables=state.retrieved_context.tables,
                    retrieval_source=state.retrieved_context.retrieval_source,
                    token_count=state.retrieved_context.token_count,
                    metric_context=state.retrieved_context.metric_context,
                    memory_context=memory.value.memory_context,
                ),
            )

        schema_metadata = schema.metadata if isinstance(schema.metadata, dict) else dict(schema.metadata)
        schema_fallback = bool(schema_metadata.get("schema_fallback", False))
        metadata = {
            "relevancy_degraded": not relevancy_ok,
            "memory_degraded": not memory_ok,
            "schema_degraded": bool(outer_timeout_recovered or schema_fallback),
            "schema_fallback": schema_fallback,
            "schema_reused": bool(outer_timeout_recovered and not schema_fallback),
        }
        if outer_timeout_recovered:
            payload = {
                "status": "recovered",
                "schema_fallback": schema_fallback,
                "schema_reused": metadata["schema_reused"],
                "relevancy_degraded": metadata["relevancy_degraded"],
                "memory_degraded": metadata["memory_degraded"],
            }
            fallback_method = schema_metadata.get("fallback_method")
            if isinstance(fallback_method, str) and fallback_method:
                payload["fallback_method"] = fallback_method[:64]
            context.trace.metadata["context_fanout"] = dict(payload)
            context.trace.record_metric("context_fanout_recovered", 1.0)
            safe_record_event(context, "context_fanout", payload)
        return StageResult.success(state, stage="context_fanout", metadata=metadata)

    async def run(self, context: QueryExecutionContext, value: Any) -> StageResult[PipelineState]:
        if not isinstance(value, PipelineState):
            return StageResult.failed(reason="invalid_stage_input", stage=self.name)
        tasks = {
            "relevancy": asyncio.create_task(self._run(self.relevancy_stage, context, value)),
            "schema": asyncio.create_task(self._run(self.schema_stage, context, value)),
            "memory": asyncio.create_task(self._run(self.memory_stage, context, value)),
        }
        try:
            pending = asyncio.gather(*tasks.values(), return_exceptions=True)
            outcomes = (
                await asyncio.wait_for(pending, self.timeout_seconds)
                if self.timeout_seconds else await pending
            )
        except asyncio.CancelledError:
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)
            raise
        except asyncio.TimeoutError:
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)
            # ``wait_for`` can time out because relevancy/memory is still
            # running even though schema already completed.  Reuse that
            # completed schema first; it avoids a second database introspection
            # call.  If schema was cancelled or failed, the schema stage's
            # public recovery hook obtains a bounded real metadata snapshot.
            schema_outcome = self._completed_outcome(tasks["schema"])
            if isinstance(schema_outcome, StageResult) and schema_outcome.status == "success":
                recovered = self._merge(
                    context,
                    schema_outcome,
                    self._completed_outcome(tasks["relevancy"]),
                    self._completed_outcome(tasks["memory"]),
                    outer_timeout_recovered=True,
                )
                if recovered.status == "success":
                    return recovered
            recovered_schema = await self._recover_schema(context, value)
            if recovered_schema is not None:
                return self._merge(
                    context,
                    recovered_schema,
                    None,
                    None,
                    outer_timeout_recovered=True,
                )
            return StageResult.timed_out(stage=self.name)

        relevancy, schema, memory = outcomes
        return self._merge(context, schema, relevancy, memory)


__all__ = ["ContextFanoutStage"]
