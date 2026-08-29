"""Safe provider boundary for logs, metrics and in-memory tests."""
# Provider failures are deliberately caught at this boundary.
# pylint: disable=broad-exception-caught

from __future__ import annotations

import logging
from threading import Lock
from typing import Any, Protocol, runtime_checkable

from .context import QueryExecutionContext
from .trace import PipelineTrace, StageTrace, _safe_metadata

logger = logging.getLogger(__name__)


@runtime_checkable
class ObservabilityProvider(Protocol):
    """Minimal provider contract; implementations must not receive secrets."""

    def start_trace(self, context: QueryExecutionContext) -> PipelineTrace:
        """Create or initialize the trace for a request."""

    def record_stage(self, context: QueryExecutionContext, stage: StageTrace) -> None:
        """Publish a completed stage."""

    def record_metric(
        self,
        context: QueryExecutionContext,
        name: str,
        value: float,
        tags: dict[str, Any] | None = None,
    ) -> None:
        """Publish a numeric metric."""

    def record_event(
        self,
        context: QueryExecutionContext,
        name: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Publish a structured event."""


class NoOpObservabilityProvider:  # pylint: disable=unused-argument
    """Provider useful for deployments that do not want telemetry output."""

    def start_trace(self, context: QueryExecutionContext) -> PipelineTrace:
        return context.trace

    def record_stage(self, context: QueryExecutionContext, stage: StageTrace) -> None:
        return None

    def record_metric(self, context: QueryExecutionContext, name: str, value: float, tags=None) -> None:
        return None

    def record_event(self, context: QueryExecutionContext, name: str, metadata=None) -> None:
        return None


class LoggingObservabilityProvider:
    """Log concise, safe timing records through the project logger."""

    def start_trace(self, context: QueryExecutionContext) -> PipelineTrace:
        return context.trace

    def record_stage(self, context: QueryExecutionContext, stage: StageTrace) -> None:
        logger.info(
            "query_trace request_id=%s stage=%s status=%s duration_ms=%s",
            context.request_id, stage.name, stage.status, stage.duration_ms,
        )

    def record_metric(self, context: QueryExecutionContext, name: str, value: float, tags=None) -> None:
        logger.info(
            "query_metric request_id=%s name=%s value=%s tags=%s",
            context.request_id, name, value, _safe_metadata(tags or {}),
        )

    def record_event(self, context: QueryExecutionContext, name: str, metadata=None) -> None:
        logger.info(
            "query_event request_id=%s name=%s metadata=%s",
            context.request_id, name, _safe_metadata(metadata or {}),
        )


class InMemoryObservabilityProvider(LoggingObservabilityProvider):
    """Thread-safe provider for unit tests and local diagnostics."""

    def __init__(self) -> None:
        self.traces: list[dict[str, Any]] = []
        self.stages: list[dict[str, Any]] = []
        self.metrics: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self._lock = Lock()

    def start_trace(self, context: QueryExecutionContext) -> PipelineTrace:
        with self._lock:
            self.traces.append(context.to_dict())
        return context.trace

    def record_stage(self, context: QueryExecutionContext, stage: StageTrace) -> None:
        with self._lock:
            self.stages.append({"request_id": context.request_id, **stage.to_dict()})

    def record_metric(self, context: QueryExecutionContext, name: str, value: float, tags=None) -> None:
        with self._lock:
            self.metrics.append({
                "request_id": context.request_id,
                "name": name,
                "value": value,
                "tags": _safe_metadata(tags or {}),
            })

    def record_event(self, context: QueryExecutionContext, name: str, metadata=None) -> None:
        with self._lock:
            self.events.append({
                "request_id": context.request_id,
                "name": name,
                "metadata": _safe_metadata(metadata or {}),
            })


_provider: ObservabilityProvider = LoggingObservabilityProvider()


def get_observability_provider() -> ObservabilityProvider:
    """Return the process default provider."""

    return _provider


def set_observability_provider(provider: ObservabilityProvider) -> None:
    """Replace the process provider, primarily for dependency injection/tests."""

    global _provider  # pylint: disable=global-statement
    if not isinstance(provider, ObservabilityProvider):
        raise TypeError("provider must implement ObservabilityProvider")
    _provider = provider


def safe_start_trace(context: QueryExecutionContext) -> PipelineTrace:
    """Start a trace while isolating provider failures."""

    try:
        trace = get_observability_provider().start_trace(context)
        return trace if isinstance(trace, PipelineTrace) else context.trace
    except Exception as exc:  # pragma: no cover - defensive telemetry boundary
        context.trace.add_warning(f"observability_start_failed:{type(exc).__name__}")
        return context.trace


def safe_record_stage(context: QueryExecutionContext, stage: StageTrace) -> None:
    """Publish a stage without allowing telemetry to interrupt execution."""

    try:
        get_observability_provider().record_stage(context, stage)
    except Exception as exc:  # pragma: no cover - defensive telemetry boundary
        context.trace.add_warning(f"observability_stage_failed:{type(exc).__name__}")


def safe_record_metric(context: QueryExecutionContext, name: str, value: float, tags=None) -> None:
    """Publish a metric without allowing telemetry to interrupt execution."""

    try:
        context.trace.record_metric(name, value)
        get_observability_provider().record_metric(context, name, value, tags)
    except Exception as exc:  # pragma: no cover - defensive telemetry boundary
        context.trace.add_warning(f"observability_metric_failed:{type(exc).__name__}")


def safe_record_event(context: QueryExecutionContext, name: str, metadata=None) -> None:
    """Publish an event without allowing telemetry to interrupt execution."""

    try:
        get_observability_provider().record_event(context, name, metadata)
    except Exception as exc:  # pragma: no cover - defensive telemetry boundary
        context.trace.add_warning(f"observability_event_failed:{type(exc).__name__}")
