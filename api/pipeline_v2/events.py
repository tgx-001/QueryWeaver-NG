"""Immutable, bounded internal events for the Pipeline V2 foundation."""
# The models module keeps the same tiny freeze/thaw helpers so each contract
# remains independently importable; this is intentional duplication.
# pylint: disable=duplicate-code

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping, Optional


_TEXT_LIMIT = 512
_MAX_DEPTH = 4
_MAX_FIELDS = 64
_MAX_ITEMS = 50
_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization)\s*[=:]\s*[^\s,;]+"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|password|secret|token|credential|authorization|dsn|db[_-]?url|connection[_-]?string)"
)
_SQL_KEY_RE = re.compile(r"(?i)^(?:sql|sql_query|query|statement|query_string)$")
_RESULT_KEY_RE = re.compile(r"(?i)^(?:data|rows|results|result|query_result|full_result)$")


def _safe_text(value: Any, limit: int = _TEXT_LIMIT) -> str:
    text = str(value or "")
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1=[redacted]", text)
    text = _URL_RE.sub("[redacted-url]", text)
    return text[:limit]


def _safe_value(value: Any, *, key: Optional[str] = None, depth: int = 0) -> Any:  # pylint: disable=too-many-return-statements
    key_text = str(key or "")
    if _SENSITIVE_KEY_RE.search(key_text) or _SQL_KEY_RE.match(key_text):
        return "[redacted]"
    if _RESULT_KEY_RE.match(key_text):
        if isinstance(value, (list, tuple, set, frozenset, Mapping)):
            return {"count": len(value)}
        return "[redacted]"
    if depth >= _MAX_DEPTH:
        return "[redacted-depth]"
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for index, (item_key, item_value) in enumerate(value.items()):
            if index >= _MAX_FIELDS:
                sanitized["[redacted-map-tail]"] = "[redacted]"
                break
            safe_key = _safe_text(item_key, 128)
            sanitized[safe_key] = _safe_value(item_value, key=safe_key, depth=depth + 1)
        return sanitized
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        sanitized_list = [_safe_value(item, depth=depth + 1) for item in items[:_MAX_ITEMS]]
        if len(items) > _MAX_ITEMS:
            sanitized_list.append("[redacted-list-tail]")
        return sanitized_list
    if isinstance(value, (str, int, float, bool)) or value is None:
        return _safe_text(value) if isinstance(value, str) else value
    return _safe_text(value)


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _deep_thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _deep_thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_deep_thaw(item) for item in value]
    return value


def sanitize_event_payload(payload: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Return a bounded payload without SQL, URLs, secrets or full results."""

    return _safe_value(dict(payload or {}))


class PipelineEventSequence:
    """Thread-safe monotonic sequence allocator shared by event producers."""

    def __init__(self, start: int = 0):
        self._next_value = start
        self._lock = threading.Lock()

    def next(self) -> int:
        with self._lock:
            self._next_value += 1
            return self._next_value


SequenceAllocator = PipelineEventSequence
_GLOBAL_SEQUENCE = PipelineEventSequence()


@dataclass(frozen=True, slots=True)
class PipelineEvent:
    """Immutable event with a safe, bounded payload."""

    type: str
    stage: str
    request_id: str
    sequence: int
    occurred_at: datetime
    final_response: bool = False
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.type or not self.stage or not self.request_id:
            raise ValueError("event type, stage and request_id are required")
        if self.sequence < 0:
            raise ValueError("event sequence must be non-negative")
        occurred_at = self.occurred_at
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        object.__setattr__(self, "occurred_at", occurred_at)
        object.__setattr__(self, "payload", _deep_freeze(sanitize_event_payload(self.payload)))

    @property
    def event_type(self) -> str:
        """Alias useful to callers that avoid the built-in ``type`` name."""

        return self.type

    @classmethod
    def create(  # pylint: disable=too-many-arguments
        cls,
        event_type: str,
        stage: str,
        request_id: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        final_response: bool = False,
        allocator: Optional[PipelineEventSequence] = None,
        occurred_at: Optional[datetime] = None,
    ) -> "PipelineEvent":
        sequence_source = allocator or _GLOBAL_SEQUENCE
        return cls(
            type=event_type,
            stage=stage,
            request_id=request_id,
            sequence=sequence_source.next(),
            occurred_at=occurred_at or datetime.now(timezone.utc),
            final_response=final_response,
            payload=payload or {},
        )

    def with_sequence(self, sequence: int) -> "PipelineEvent":
        return replace(self, sequence=sequence)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "stage": self.stage,
            "request_id": self.request_id,
            "sequence": self.sequence,
            "occurred_at": self.occurred_at.isoformat(),
            "final_response": self.final_response,
            "payload": _deep_thaw(self.payload),
        }


class NoOpPipelineEventSink:
    """Sink that deliberately discards events."""

    async def emit(self, event: PipelineEvent) -> None:
        del event


class BufferedPipelineEventSink:
    """Bounded in-memory sink useful for tests and local adapters."""

    def __init__(
        self,
        *,
        allocator: Optional[PipelineEventSequence] = None,
        max_events: int = 1000,
    ):
        if max_events < 1:
            raise ValueError("max_events must be positive")
        self.allocator = allocator or PipelineEventSequence()
        self.max_events = max_events
        self._events: list[PipelineEvent] = []
        self._lock = threading.Lock()

    async def emit(self, event: PipelineEvent) -> None:
        if not isinstance(event, PipelineEvent):
            raise TypeError("BufferedPipelineEventSink accepts PipelineEvent only")
        with self._lock:
            # Producers that own a run allocator pass an explicit sequence;
            # only sequence=0 is assigned by this sink.  This keeps the
            # buffered copy identical to the orchestrator's returned events.
            if event.sequence == 0:
                event = event.with_sequence(self.allocator.next())
            self._events.append(event)
            if len(self._events) > self.max_events:
                del self._events[: len(self._events) - self.max_events]

    @property
    def events(self) -> tuple[PipelineEvent, ...]:
        with self._lock:
            return tuple(self._events)


class LegacyStreamEventAdapter:
    """Map internal events to conservative legacy event dictionaries."""

    _KNOWN_TYPES = frozenset({
        "reasoning_step", "query_result", "error", "ai_response",
        "followup_questions", "sql_governance", "result_truncated",
        "schema_reexploration", "sql_query", "destructive_confirmation",
        "healing_success", "healing_failed", "semantic_repair",
        "analysis_fallback", "schema_fallback", "operation_cancelled",
    })

    def adapt(self, event: PipelineEvent) -> dict[str, Any]:
        if not isinstance(event, PipelineEvent):
            raise TypeError("LegacyStreamEventAdapter accepts PipelineEvent only")
        common = {
            "stage": event.stage,
            "sequence": event.sequence,
            "request_id": event.request_id,
            "final_response": event.final_response,
        }
        if event.type in self._KNOWN_TYPES:
            result = {"type": event.type, **common}
            result.update(_deep_thaw(event.payload))
            return result
        message = event.payload.get("message") or f"Pipeline stage {event.stage} completed"
        return {
            "type": "reasoning_step",
            "message": _safe_text(message),
            "event_type": event.type,
            **common,
        }

    def __call__(self, event: PipelineEvent) -> dict[str, Any]:
        return self.adapt(event)


__all__ = [
    "BufferedPipelineEventSink",
    "LegacyStreamEventAdapter",
    "NoOpPipelineEventSink",
    "PipelineEvent",
    "PipelineEventSequence",
    "SequenceAllocator",
    "sanitize_event_payload",
]
