"""Thread-safe in-memory store for graph-scoped schema sync job snapshots."""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Optional, Protocol, runtime_checkable

from .models import SchemaSyncJob, _safe_text


class SchemaJobStoreError(RuntimeError):
    """Stable store error without exposing arbitrary internal details."""

    def __init__(self, code: str, public_message: str):
        self.code = _safe_text(code, 128)
        self.public_message = _safe_text(public_message, 256)
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return f"SchemaJobStoreError(code={self.code!r}, public_message={self.public_message!r})"

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "public_message": self.public_message}


@runtime_checkable
class SchemaSyncJobStore(Protocol):
    """Async, graph-scoped storage boundary for immutable job snapshots."""

    async def create(self, job: SchemaSyncJob) -> SchemaSyncJob: ...

    async def get(self, job_id: str, graph_id: str) -> SchemaSyncJob: ...

    async def update(self, job_id: str, graph_id: str, **changes: Any) -> SchemaSyncJob: ...

    async def list(self, graph_id: str) -> list[SchemaSyncJob]: ...


@runtime_checkable
class PreparedPayloadStore(Protocol):
    """Optional process-scoped storage for prepared, not-public payloads."""

    async def save(self, job_id: str, payload: Any) -> None: ...

    async def get(self, job_id: str) -> Optional[Any]: ...


class InMemoryPreparedPayloadStore:
    """Keep prepared payloads in process memory; never claim restart recovery."""

    def __init__(self) -> None:
        self._payloads: dict[str, Any] = {}
        self._lock = RLock()

    async def save(self, job_id: str, payload: Any) -> None:
        with self._lock:
            self._payloads[job_id] = payload

    async def get(self, job_id: str) -> Optional[Any]:
        with self._lock:
            return self._payloads.get(job_id)

    async def delete(self, job_id: str) -> bool:
        with self._lock:
            return self._payloads.pop(job_id, None) is not None

    async def clear(self) -> None:
        with self._lock:
            self._payloads.clear()

    def __repr__(self) -> str:
        with self._lock:
            return f"InMemoryPreparedPayloadStore(count={len(self._payloads)})"


_ALLOWED_TRANSITIONS = {
    "pending": frozenset({"pending", "extracting", "failed"}),
    "extracting": frozenset({"extracting", "preparing", "failed"}),
    # A transient preparation failure restarts extraction before preparing again.
    "preparing": frozenset({"preparing", "extracting", "committing", "failed"}),
    "committing": frozenset({"committing", "completed", "failed"}),
    "failed": frozenset({"failed", "extracting"}),
    "completed": frozenset({"completed"}),
}
_JOB_FIELDS = frozenset(field.name for field in fields(SchemaSyncJob))


def _now() -> datetime:
    return datetime.now(timezone.utc)


class InMemorySchemaSyncJobStore:
    """Process-local store; immutable snapshots make reads safe across tasks."""

    def __init__(self) -> None:
        self._jobs: dict[str, SchemaSyncJob] = {}
        self._lock = RLock()

    async def create(self, job: SchemaSyncJob) -> SchemaSyncJob:
        if not isinstance(job, SchemaSyncJob):
            raise SchemaJobStoreError("invalid_job", "Schema sync job is invalid")
        with self._lock:
            if job.job_id in self._jobs:
                raise SchemaJobStoreError("job_exists", "Schema sync job already exists")
            self._jobs[job.job_id] = job
            return job

    async def create_job(
        self,
        job_id: str,
        graph_id: str,
        mode: str,
    ) -> SchemaSyncJob:
        """Convenience constructor for callers that do not build the model."""

        return await self.create(SchemaSyncJob(job_id=job_id, graph_id=graph_id, mode=mode))

    async def get(self, job_id: str, graph_id: str) -> SchemaSyncJob:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.graph_id != graph_id:
                raise SchemaJobStoreError("job_not_found", "Schema sync job was not found")
            return job

    async def update(self, job_id: str, graph_id: str, **changes: Any) -> SchemaSyncJob:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None or current.graph_id != graph_id:
                raise SchemaJobStoreError("job_not_found", "Schema sync job was not found")
            unknown = set(changes) - _JOB_FIELDS - {"updated_at"}
            if unknown:
                raise SchemaJobStoreError("invalid_job_update", "Schema sync job update is invalid")
            next_status = changes.get("status", current.status)
            if next_status not in _ALLOWED_TRANSITIONS[current.status]:
                raise SchemaJobStoreError("invalid_status_transition", "Schema sync job status transition is invalid")
            changes["updated_at"] = _now()
            changes.pop("job_id", None)
            changes.pop("graph_id", None)
            try:
                updated = replace(current, **changes)
            except (TypeError, ValueError) as exc:
                del exc
                raise SchemaJobStoreError("invalid_job_update", "Schema sync job update is invalid") from None
            self._jobs[job_id] = updated
            return updated

    async def list(self, graph_id: str) -> list[SchemaSyncJob]:
        with self._lock:
            jobs = [job for job in self._jobs.values() if job.graph_id == graph_id]
            return sorted(jobs, key=lambda job: (job.started_at, job.job_id))

    async def clear(self) -> None:
        with self._lock:
            self._jobs.clear()


__all__ = [
    "InMemoryPreparedPayloadStore",
    "InMemorySchemaSyncJobStore",
    "PreparedPayloadStore",
    "SchemaJobStoreError",
    "SchemaSyncJobStore",
]
