"""Query execution context, trace and observability primitives.

The observability package deliberately has no dependency on a specific metrics
backend. Query execution treats provider callbacks as best-effort side effects,
so a broken telemetry implementation cannot break a query.
"""

from .context import QueryExecutionContext, current_execution_context, create_execution_context
from .provider import (
    InMemoryObservabilityProvider,
    LoggingObservabilityProvider,
    NoOpObservabilityProvider,
    ObservabilityProvider,
    get_observability_provider,
    set_observability_provider,
)
from .trace import PipelineTrace, StageTrace

__all__ = [
    "InMemoryObservabilityProvider",
    "LoggingObservabilityProvider",
    "NoOpObservabilityProvider",
    "ObservabilityProvider",
    "PipelineTrace",
    "QueryExecutionContext",
    "StageTrace",
    "create_execution_context",
    "current_execution_context",
    "get_observability_provider",
    "set_observability_provider",
]
