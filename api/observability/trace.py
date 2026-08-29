"""In-process trace models used by the Text2SQL pipeline."""
# pylint: disable=too-many-instance-attributes,broad-exception-caught

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_text(value: Any, *, max_length: int = 200) -> str:
    """Return a bounded representation for provider-facing metadata."""

    text = str(value or "")
    lowered = text.lower()
    secret_markers = ("api_key", "apikey", "password", "secret", "token", "authorization")
    if any(marker in lowered for marker in secret_markers):
        return "[redacted]"
    if "@" in text and "://" in text:
        return "[redacted-url]"
    return text[:max_length]


def _safe_metadata(value: Any, *, depth: int = 0) -> Any:
    """Recursively sanitize provider-facing metadata."""

    if depth > 3:
        return "[truncated]"
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key)
            if any(marker in key_text.lower() for marker in (
                "key", "password", "secret", "token", "credential", "url",
            )):
                result[key_text] = "[redacted]"
            else:
                result[key_text] = _safe_metadata(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [_safe_metadata(item, depth=depth + 1) for item in list(value)[:50]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return _safe_text(value) if isinstance(value, str) else value
    return _safe_text(value)


@dataclass
class StageTrace:
    """Timing and status information for one pipeline stage."""

    name: str
    started_at: datetime = field(default_factory=_utc_now)
    ended_at: Optional[datetime] = None
    duration_ms: Optional[float] = None
    status: str = "running"
    error_type: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    _perf_start: float = field(default_factory=time.perf_counter, repr=False)

    def finish(
        self,
        *,
        status: str = "success",
        error: Optional[BaseException] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> "StageTrace":
        """Close the stage and calculate a monotonic duration."""

        self.ended_at = _utc_now()
        self.duration_ms = round(max(0.0, (time.perf_counter() - self._perf_start) * 1000), 3)
        self.status = status
        self.error_type = type(error).__name__ if error else None
        if metadata:
            self.metadata.update(_safe_metadata(metadata))
        return self

    def to_dict(self) -> dict[str, Any]:
        """Serialize without SQL text or connection details."""

        result = asdict(self)
        result.pop("_perf_start", None)
        result["started_at"] = self.started_at.isoformat()
        result["ended_at"] = self.ended_at.isoformat() if self.ended_at else None
        result["metadata"] = _safe_metadata(self.metadata)
        return result


@dataclass
class PipelineTrace:
    """A request-scoped trace assembled independently of any backend."""

    request_id: str
    started_at: datetime = field(default_factory=_utc_now)
    ended_at: Optional[datetime] = None
    status: str = "running"
    stages: list[StageTrace] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def start_stage(self, name: str, metadata: Optional[dict[str, Any]] = None) -> StageTrace:
        """Start a stage and return its mutable trace object."""

        return_stage = StageTrace(name=name, metadata=_safe_metadata(metadata or {}))
        self.stages.append(return_stage)
        return return_stage

    def finish_stage(
        self,
        stage: Optional[StageTrace],
        *,
        status: str = "success",
        error: Optional[BaseException] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        """Finish a stage; duplicate/failed telemetry calls are harmless."""

        if stage is None:
            return
        try:
            stage.finish(status=status, error=error, metadata=metadata)
        except Exception:  # pragma: no cover - defensive telemetry boundary
            self.add_warning("stage_trace_failed")

    def add_warning(self, warning: Any) -> None:
        """Append a bounded warning once."""

        text = _safe_text(warning)
        if text and text not in self.warnings:
            self.warnings.append(text)

    def record_metric(self, name: str, value: float) -> None:
        """Record a numeric metric in the trace."""

        try:
            self.metrics[str(name)[:100]] = float(value)
        except (TypeError, ValueError):
            self.add_warning("metric_value_invalid")

    def finish(self, *, status: str = "success") -> None:
        """Close the request trace."""

        if self.ended_at is not None:
            return
        self.ended_at = _utc_now()
        self.status = status

    @property
    def stage_timings(self) -> dict[str, float]:
        """Return stage durations in milliseconds, preserving duplicate stages."""

        result: dict[str, float] = {}
        for stage in self.stages:
            if stage.duration_ms is None:
                continue
            key = stage.name
            if key in result:
                suffix = 2
                while f"{key}#{suffix}" in result:
                    suffix += 1
                key = f"{key}#{suffix}"
            result[key] = stage.duration_ms
        return result

    def to_dict(self) -> dict[str, Any]:
        """Serialize the trace as safe JSON-compatible metadata."""

        return {
            "request_id": self.request_id,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "status": self.status,
            "stages": [stage.to_dict() for stage in self.stages],
            "stage_timings": self.stage_timings,
            "warnings": list(self.warnings),
            "metrics": dict(self.metrics),
            "metadata": _safe_metadata(self.metadata),
        }

    @property
    def core_signature(self) -> str:
        """Stable short identifier useful for correlating trace payloads."""

        payload = f"{self.request_id}:{self.started_at.isoformat()}".encode()
        return hashlib.sha256(payload).hexdigest()[:16]
