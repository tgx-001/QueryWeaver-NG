"""Immutable, safe state models for schema synchronization jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional
import re


JobMode = Literal["initial", "refresh", "ddl_refresh"]
JobStatus = Literal[
    "pending", "extracting", "preparing", "committing", "completed", "failed",
]
FailureCategory = Literal[
    "transient", "source_auth", "source_schema", "invalid_config",
    "permanent_data", "partial_commit",
]

_MODES = frozenset({"initial", "refresh", "ddl_refresh"})
_STATUSES = frozenset({"pending", "extracting", "preparing", "committing", "completed", "failed"})
_CATEGORIES = frozenset({
    "transient", "source_auth", "source_schema", "invalid_config",
    "permanent_data", "partial_commit",
})
_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization|credential|dsn|url)"
    r"\s*[=:]\s*[^\s,;]+"
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_text(value: Any, limit: int = 256) -> str:
    text = str(value or "")
    text = _SECRET_RE.sub(r"\1=[redacted]", text)
    return _URL_RE.sub("[redacted-url]", text)[:limit]


def _safe_identifier(value: Any, field_name: str, limit: int = 256) -> str:
    text = _safe_text(value, limit)
    if not text.strip():
        raise ValueError(f"{field_name} is required")
    return text


def _normalize_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("job timestamps must be datetime values")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class SchemaSyncJob:  # pylint: disable=too-many-instance-attributes
    """Safe immutable snapshot of one schema synchronization operation.

    Prepared schema payloads are deliberately not fields of this model.  They
    remain in a separately injected, request/process-scoped payload store.
    """

    job_id: str
    graph_id: str
    mode: JobMode
    status: JobStatus = "pending"
    started_at: datetime = field(default_factory=_utc_now)
    updated_at: datetime = field(default_factory=_utc_now)
    total_tables: Optional[int] = None
    processed_tables: int = 0
    retry_count: int = 0
    error_code: Optional[str] = None
    failure_category: Optional[FailureCategory] = None
    resumable: bool = False
    source_hash: Optional[str] = None
    commit_phase: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "job_id", _safe_identifier(self.job_id, "job_id"))
        object.__setattr__(self, "graph_id", _safe_identifier(self.graph_id, "graph_id"))
        if self.mode not in _MODES:
            raise ValueError("unsupported schema job mode")
        if self.status not in _STATUSES:
            raise ValueError("unsupported schema job status")
        if self.failure_category is not None and self.failure_category not in _CATEGORIES:
            raise ValueError("unsupported schema job failure category")
        if self.total_tables is not None and (
            isinstance(self.total_tables, bool)
            or not isinstance(self.total_tables, int)
            or self.total_tables < 0
        ):
            raise ValueError("total_tables must be a non-negative integer")
        if (
            isinstance(self.processed_tables, bool)
            or not isinstance(self.processed_tables, int)
            or self.processed_tables < 0
        ):
            raise ValueError("processed_tables must be a non-negative integer")
        if self.total_tables is not None and self.processed_tables > self.total_tables:
            raise ValueError("processed_tables cannot exceed total_tables")
        if isinstance(self.retry_count, bool) or not isinstance(self.retry_count, int) or self.retry_count < 0:
            raise ValueError("retry_count must be a non-negative integer")
        object.__setattr__(self, "started_at", _normalize_datetime(self.started_at))
        object.__setattr__(self, "updated_at", _normalize_datetime(self.updated_at))
        if self.error_code is not None:
            object.__setattr__(self, "error_code", _safe_text(self.error_code, 128))
        if self.source_hash is not None:
            object.__setattr__(self, "source_hash", _safe_text(self.source_hash, 128))
        if self.commit_phase is not None:
            object.__setattr__(self, "commit_phase", _safe_text(self.commit_phase, 128))

    def to_dict(self) -> dict[str, Any]:
        """Return only safe job metadata; no prepared payload or connection data."""

        return {
            "job_id": self.job_id,
            "graph_id": self.graph_id,
            "mode": self.mode,
            "status": self.status,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "total_tables": self.total_tables,
            "processed_tables": self.processed_tables,
            "retry_count": self.retry_count,
            "error_code": self.error_code,
            "failure_category": self.failure_category,
            "resumable": self.resumable,
            "source_hash": self.source_hash,
            "commit_phase": self.commit_phase,
        }

    def __repr__(self) -> str:
        return (
            "SchemaSyncJob("
            f"job_id={self.job_id!r}, graph_id={self.graph_id!r}, mode={self.mode!r}, "
            f"status={self.status!r}, retry_count={self.retry_count!r}, "
            f"error_code={self.error_code!r}, failure_category={self.failure_category!r}, "
            f"resumable={self.resumable!r}, source_hash={self.source_hash!r}, "
            f"commit_phase={self.commit_phase!r})"
        )


__all__ = [
    "FailureCategory",
    "JobMode",
    "JobStatus",
    "SchemaSyncJob",
]
