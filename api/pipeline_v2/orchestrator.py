"""Pure sequential Pipeline V2 orchestrator for injected stages."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional

from api.observability import QueryExecutionContext
from api.observability.provider import safe_record_stage

from .contracts import PipelineEventSink
from .diagnostics import safe_error_diagnostics
from .events import (
    LegacyStreamEventAdapter,
    NoOpPipelineEventSink,
    PipelineEvent,
    PipelineEventSequence,
)
from .hooks import CompositeLifecycleHook
from .models import PipelineError, StageResult


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _release_runtime_values(
    values: Iterable[Any],
    context: QueryExecutionContext,
) -> None:
    """Release all request-owned runtime handles once, at run termination.

    State snapshots are immutable values, so successive successful stages may
    carry the same capability bundle in different ``PipelineState`` objects.
    The bundle/callback identity prevents those snapshots from releasing the
    same capability more than once.  Keeping this cleanup in the outer
    ``finally`` also covers terminal results, empty pipelines, event-sink
    cancellation, and exceptions raised outside a stage callback.
    """

    released: set[tuple[str, int, int]] = set()
    for value in values:
        release = getattr(value, "release_runtime", None)
        if not callable(release):
            continue
        bundle = getattr(value, "capability_bundle", None)
        callback = getattr(value, "capability_release", None)
        if bundle is not None and callback is not None:
            key = ("runtime", id(bundle), id(callback))
        else:
            key = ("value", id(value), 0)
        if key in released:
            continue
        released.add(key)
        try:
            await _maybe_await(release())
        except asyncio.CancelledError:
            # The task cancellation must remain observable to the caller.
            context.trace.add_warning("pipeline_state_release_cancelled")
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            # Cleanup is best effort and must not turn a query result into a
            # second, less useful error.
            context.trace.add_warning("pipeline_state_release_failed")


@dataclass(frozen=True, slots=True)
class PipelineRunResult:
    """Completed run summary; ``events`` are the exact sink input sequence."""

    final_result: StageResult[Any]
    events: tuple[PipelineEvent, ...]
    last_successful_value: Any

    @property
    def legacy_events(self) -> list[dict[str, Any]]:
        """Return a conservative legacy event view on demand."""

        adapter = LegacyStreamEventAdapter()
        return [adapter.adapt(event) for event in self.events]


class PipelineOrchestrator:
    """Execute explicitly injected stages without owning business logic."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        stages: Mapping[str, Any] | Iterable[Any],
        *,
        hooks: Optional[CompositeLifecycleHook] = None,
        event_sink: Optional[PipelineEventSink] = None,
        default_timeout: Optional[float] = None,
        stage_timeouts: Optional[Mapping[str, float]] = None,
    ):
        self.stages = self._normalize_stages(stages)
        self.hooks = hooks or CompositeLifecycleHook()
        self.event_sink = event_sink or NoOpPipelineEventSink()
        if default_timeout is not None and default_timeout <= 0:
            raise ValueError("default_timeout must be positive")
        self.default_timeout = default_timeout
        self.stage_timeouts = dict(stage_timeouts or {})
        if any(value <= 0 for value in self.stage_timeouts.values()):
            raise ValueError("stage timeouts must be positive")

    @staticmethod
    def _normalize_stages(stages: Mapping[str, Any] | Iterable[Any]) -> tuple[tuple[str, Any], ...]:
        items = list(stages.items()) if isinstance(stages, Mapping) else list(stages)
        normalized: list[tuple[str, Any]] = []
        names: set[str] = set()
        for item in items:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
                name, stage = item
            else:
                stage = item
                name = getattr(stage, "name", type(stage).__name__)
            if not name or name in names:
                raise ValueError("pipeline stage names must be non-empty and unique")
            names.add(name)
            normalized.append((name, stage))
        return tuple(normalized)

    async def _emit(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        event_type: str,
        stage_name: str,
        context: QueryExecutionContext,
        payload: Optional[Mapping[str, Any]],
        events: list[PipelineEvent],
        allocator: PipelineEventSequence,
        *,
        final_response: bool = False,
    ) -> None:
        event = PipelineEvent.create(
            event_type,
            stage_name,
            context.request_id,
            payload,
            final_response=final_response,
            allocator=allocator,
        )
        events.append(event)
        try:
            await _maybe_await(self.event_sink.emit(event))
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            context.trace.add_warning("event_sink_failed")

    async def _run_stage(
        self,
        name: str,
        stage: Any,
        context: QueryExecutionContext,
        value: Any,
        timeout: Optional[float],
    ) -> StageResult[Any]:
        callback = getattr(stage, "run", None)
        if callback is None:
            callback = stage if callable(stage) else None
        if callback is None:
            raise PipelineError(
                code="invalid_stage",
                stage=name,
                retryable=False,
                public_message="Pipeline stage is not callable",
            )
        pending = callback(context, value)
        raw_result = await asyncio.wait_for(_maybe_await(pending), timeout) if timeout else await _maybe_await(pending)
        if not isinstance(raw_result, StageResult):
            raise PipelineError(
                code="invalid_stage_result",
                stage=name,
                retryable=False,
                public_message="Pipeline stage returned an invalid result",
            )
        return replace(raw_result, stage=name)

    async def run(self, context: QueryExecutionContext, value: Any) -> PipelineRunResult:  # pylint: disable=too-many-locals
        """Run all stages in order; terminal outcomes short-circuit the run."""

        allocator = PipelineEventSequence()
        events: list[PipelineEvent] = []
        current_value = value
        last_successful_value = value
        runtime_values: list[Any] = [value]
        try:
            if not self.stages:
                return PipelineRunResult(
                    StageResult.success(value), tuple(events), last_successful_value,
                )

            for index, (name, stage) in enumerate(self.stages):
                stage_trace = context.trace.start_stage(name)
                stage_input = current_value
                runtime_values.append(stage_input)
                result: StageResult[Any]
                try:
                    await self._emit(
                        "stage_started", name, context, {}, events, allocator,
                        final_response=False,
                    )
                    stage_input = await self.hooks.before_stage(context, name, current_value)
                    runtime_values.append(stage_input)
                    timeout = self.stage_timeouts.get(name, self.default_timeout)
                    result = await self._run_stage(name, stage, context, stage_input, timeout)
                    if result.status == "success":
                        runtime_values.append(result.value)
                    result = replace(
                        await self.hooks.after_stage(context, name, result), stage=name,
                    )
                    if result.status == "success":
                        runtime_values.append(result.value)
                except asyncio.CancelledError:
                    context.trace.finish_stage(stage_trace, status="cancelled")
                    safe_record_stage(context, stage_trace)
                    await self._emit(
                        "stage_completed", name, context,
                        {"status": "cancelled", "duration_ms": stage_trace.duration_ms},
                        events, allocator, final_response=True,
                    )
                    raise
                except asyncio.TimeoutError:
                    error = PipelineError(
                        code="stage_timed_out", stage=name, retryable=True,
                        public_message="Pipeline stage timed out",
                    )
                    result = StageResult.timed_out(stage=name, error=error)
                except PipelineError as exc:
                    result = StageResult.failed(error=exc, stage=name)
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    error = PipelineError(
                        code="stage_failed", stage=name, retryable=False,
                        public_message="Pipeline stage failed", cause=exc,
                    )
                    result = StageResult.failed(error=error, stage=name)

                context.trace.finish_stage(
                    stage_trace,
                    status=result.status,
                    error=result.error,
                    metadata={
                        "stage_status": result.status,
                        **safe_error_diagnostics(result.error),
                    },
                )
                safe_record_stage(context, stage_trace)
                terminal = result.status not in ("success", "skipped")
                if result.status == "success":
                    # Publish the new current value before emitting the
                    # completion event so cancellation from that sink still
                    # reaches the newly-produced state's cleanup in finally.
                    current_value = result.value
                    last_successful_value = result.value
                    runtime_values.append(current_value)
                await self._emit(
                    "stage_completed",
                    name,
                    context,
                    {
                        "status": result.status,
                        "reason": result.reason,
                        "error_code": result.error.code if result.error else None,
                        **safe_error_diagnostics(result.error),
                        "duration_ms": stage_trace.duration_ms,
                    },
                    events,
                    allocator,
                    final_response=terminal or index == len(self.stages) - 1,
                )
                if terminal:
                    return PipelineRunResult(result, tuple(events), last_successful_value)
                # skipped explicitly carries no value and therefore preserves
                # the current input for the next stage.

            final = StageResult.success(current_value, stage=self.stages[-1][0])
            return PipelineRunResult(final, tuple(events), last_successful_value)
        finally:
            await _release_runtime_values(runtime_values, context)


__all__ = ["PipelineOrchestrator", "PipelineRunResult"]
