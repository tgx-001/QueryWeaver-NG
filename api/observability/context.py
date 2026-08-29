"""Request-scoped context shared by pipeline stages."""
# The context intentionally carries the complete correlation tuple and trace.
# pylint: disable=too-many-instance-attributes,too-many-arguments

from __future__ import annotations

import contextvars
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4

from .trace import PipelineTrace, _safe_metadata, _safe_text


_SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|password|secret|token|credential|authorization|url)", re.I
)


def _safe_context_metadata(metadata: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Remove fields that must never be kept in request traces."""

    if not metadata:
        return {}
    sanitized = {}
    for key, value in metadata.items():
        key_text = str(key)
        sanitized[key_text] = (
            "[redacted]" if _SECRET_KEY_RE.search(key_text) else _safe_metadata(value)
        )
    return sanitized


@dataclass
class QueryExecutionContext:
    """Safe request context; it intentionally does not store connection URLs.

    ``database_type`` and ``model`` are non-secret labels. API keys, complete
    database URLs and arbitrary request payloads are never fields of this
    model. ``metadata`` is recursively sanitized at construction time.
    """

    request_id: str
    user_id: str
    graph_id: str
    namespaced_graph_id: Optional[str] = None
    conversation_id: Optional[str] = None
    database_type: Optional[str] = None
    model: Optional[str] = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = field(default_factory=dict)
    trace: PipelineTrace = field(init=False)

    def __post_init__(self) -> None:
        self.request_id = _safe_text(self.request_id, max_length=128)
        self.user_id = _safe_text(self.user_id, max_length=200)
        self.graph_id = _safe_text(self.graph_id, max_length=200)
        self.namespaced_graph_id = (
            _safe_text(self.namespaced_graph_id, max_length=300)
            if self.namespaced_graph_id else None
        )
        self.conversation_id = (
            _safe_text(self.conversation_id, max_length=200)
            if self.conversation_id else None
        )
        self.database_type = (
            _safe_text(self.database_type, max_length=64) if self.database_type else None
        )
        self.model = _safe_text(self.model, max_length=128) if self.model else None
        self.metadata = _safe_context_metadata(self.metadata)
        self.trace = PipelineTrace(request_id=self.request_id, started_at=self.started_at)

    def to_dict(self) -> dict[str, Any]:
        """Serialize safe context metadata and its trace."""

        return {
            "request_id": self.request_id,
            "conversation_id": self.conversation_id,
            "user_id": self.user_id,
            "graph_id": self.graph_id,
            "namespaced_graph_id": self.namespaced_graph_id,
            "database_type": self.database_type,
            "model": self.model,
            "started_at": self.started_at.isoformat(),
            "metadata": _safe_context_metadata(self.metadata),
            "trace": self.trace.to_dict(),
        }


current_execution_context: contextvars.ContextVar[Optional[QueryExecutionContext]] = (
    contextvars.ContextVar("queryweaver_execution_context", default=None)
)


def create_execution_context(
    user_id: str,
    graph_id: str,
    *,
    namespaced_graph_id: Optional[str] = None,
    request_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
    database_type: Optional[str] = None,
    model: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> QueryExecutionContext:
    """Create a context with a generated correlation ID when absent."""

    return QueryExecutionContext(
        request_id=request_id or str(uuid4()),
        user_id=user_id,
        graph_id=graph_id,
        namespaced_graph_id=namespaced_graph_id,
        conversation_id=conversation_id,
        database_type=database_type,
        model=model,
        metadata=metadata or {},
    )
