"""Runtime-checkable contracts for heterogeneous Pipeline V2 stages."""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable

from api.observability import QueryExecutionContext

from .models import StageResult


@runtime_checkable
class PipelineStage(Protocol):
    """Stage boundary; ``Any`` is intentional at heterogeneous boundaries."""

    name: str

    async def run(self, context: QueryExecutionContext, value: Any) -> StageResult[Any]: ...


@runtime_checkable
class LifecycleHook(Protocol):
    """Hook callbacks may return a replacement value/result or ``None``."""

    async def before_stage(
        self, context: QueryExecutionContext, stage_name: str, value: Any,
    ) -> Any: ...

    async def after_stage(
        self, context: QueryExecutionContext, stage_name: str,
        result: StageResult[Any],
    ) -> Optional[StageResult[Any]]: ...


@runtime_checkable
class PipelineEventSink(Protocol):
    """Sink for immutable Pipeline V2 events."""

    async def emit(self, event: Any) -> None: ...


__all__ = ["LifecycleHook", "PipelineEventSink", "PipelineStage"]
