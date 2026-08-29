"""Generic, storage-agnostic schema synchronization coordinator."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
import inspect
import threading
from typing import Any, Optional, Protocol, runtime_checkable
from uuid import uuid4

from api.capabilities.schema import ExtractedSchema

from .classification import FailureClassifier
from .models import FailureCategory, SchemaSyncJob, _safe_text
from .store import (
    InMemoryPreparedPayloadStore,
    PreparedPayloadStore,
    SchemaJobStoreError,
    SchemaSyncJobStore,
)


class SchemaSyncCoordinatorError(RuntimeError):
    """Stable coordinator error; arbitrary exception details remain private."""

    def __init__(
        self,
        code: str,
        retryable: bool,
        public_message: str,
        *,
        cause: Optional[BaseException] = None,
    ):
        self.code = _safe_text(code, 128)
        self.retryable = retryable
        self.public_message = _safe_text(public_message, 256)
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return (
            f"SchemaSyncCoordinatorError(code={self.code!r}, retryable={self.retryable!r}, "
            f"public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@runtime_checkable
class SchemaExtractorCallable(Protocol):
    async def extract(self, *args: Any, **kwargs: Any) -> ExtractedSchema: ...


@runtime_checkable
class PreparedPayloadStoreProtocol(PreparedPayloadStore, Protocol):
    """Named protocol alias for dependency injection documentation."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stable_error_code(error: BaseException) -> str:
    code = getattr(error, "code", None)
    if isinstance(code, str) and code.strip():
        return _safe_text(code.strip(), 128)
    return "operation_failed"


def _stage_target(target: Any, method_names: tuple[str, ...]) -> Any:
    for name in method_names:
        method = getattr(target, name, None)
        if callable(method):
            return method
    if callable(target):
        return target
    raise SchemaSyncCoordinatorError(
        "invalid_stage_callable", False, "Schema synchronization stage is unavailable",
    )


def _parameter_values(  # pylint: disable=too-many-locals
    target: Callable[..., Any],
    *,
    stage: str,
    job: SchemaSyncJob,
    schema: Optional[ExtractedSchema] = None,
    prepared: Any = None,
) -> tuple[list[Any], dict[str, Any]]:
    """Adapt small injected callables without binding to storage implementations."""

    fallback = {
        "extract": [job],
        "prepare": [schema, job],
        "consistency": [job, schema, prepared],
        "commit": [prepared, job],
    }[stage]
    try:
        signature = inspect.signature(target)
        parameters = [
            parameter for parameter in signature.parameters.values()
            if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
        ]
    except (TypeError, ValueError):
        parameters = []
    if not parameters:
        return [], {}

    # Match only explicit aliases.  Substring matching is intentionally avoided:
    # ``job_id`` must never be mistaken for the full ``job`` object.
    named = {
        "job": job,
        "sync_job": job,
        "job_id": job.job_id,
        "graph_id": job.graph_id,
        "schema": schema,
        "extracted_schema": schema,
        "prepared": prepared,
        "payload": prepared,
        "prepared_payload": prepared,
    }
    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    fallback_index = 0
    for parameter in parameters:
        parameter_name = parameter.name.lower()
        if parameter_name in named:
            value = named[parameter_name]
        else:
            if fallback_index >= len(fallback):
                if parameter.default is not inspect.Parameter.empty:
                    continue
                raise SchemaSyncCoordinatorError(
                    "invalid_stage_callable", False,
                    "Schema synchronization stage signature is unsupported",
                )
            value = fallback[fallback_index]
        # Preserve positional fallback semantics even when an earlier
        # parameter was matched by an explicit alias.
        fallback_index += 1
        if parameter.kind == parameter.KEYWORD_ONLY:
            kwargs[parameter.name] = value
        else:
            args.append(value)
    return args, kwargs


def _is_async_callable(target: Callable[..., Any]) -> bool:
    """Return whether invoking ``target`` is expected to produce a coroutine."""

    return inspect.iscoroutinefunction(target) or inspect.iscoroutinefunction(
        getattr(target, "__call__", None),
    )


async def _invoke_stage(
    target: Any,
    *,
    stage: str,
    job: SchemaSyncJob,
    schema: Optional[ExtractedSchema] = None,
    prepared: Any = None,
) -> Any:
    args, kwargs = _parameter_values(
        target, stage=stage, job=job, schema=schema, prepared=prepared,
    )
    # Extractors and stage adapters are injected extension points.  A regular
    # function may perform blocking driver/storage work, so run it outside the
    # event loop.  Async callables remain on the loop and a sync callable that
    # returns an awaitable is also supported.
    if _is_async_callable(target):
        result = target(*args, **kwargs)
    else:
        result = await asyncio.to_thread(target, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


class SchemaSyncCoordinator:  # pylint: disable=too-many-instance-attributes
    """Run extraction, preparation and commit with safe resumable state."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        extractor: Any,
        prepare: Callable[..., Any],
        commit: Callable[..., Any],
        *,
        store: SchemaSyncJobStore,
        consistency_checker: Optional[Callable[..., Any]] = None,
        prepared_payload_store: Optional[PreparedPayloadStore] = None,
        classifier: Optional[FailureClassifier] = None,
        max_retries: int = 0,
        base_delay_seconds: float = 0.0,
        max_delay_seconds: float = 60.0,
        jitter_fn: Optional[Callable[[int], float]] = None,
        sleep_fn: Optional[Callable[[float], Any]] = None,
    ):
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if base_delay_seconds < 0 or max_delay_seconds < 0:
            raise ValueError("retry delays must be non-negative")
        if not hasattr(store, "get") or not hasattr(store, "update"):
            raise ValueError("store must provide async job operations")
        self.extractor = extractor
        self.prepare = prepare
        self.commit = commit
        self.store = store
        self.consistency_checker = consistency_checker
        self.prepared_payload_store = (
            prepared_payload_store
            if prepared_payload_store is not None
            else InMemoryPreparedPayloadStore()
        )
        self.classifier = classifier or FailureClassifier()
        self.max_retries = max_retries
        self.base_delay_seconds = base_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.jitter_fn = jitter_fn or (lambda _attempt: 0.0)
        self.sleep_fn = sleep_fn or asyncio.sleep
        self._locks: dict[str, asyncio.Lock] = {}
        self._locks_guard = threading.Lock()
        self._job_graphs: dict[str, str] = {}

    async def create_job(
        self,
        graph_id: str,
        *,
        mode: str = "initial",
        job_id: Optional[str] = None,
    ) -> SchemaSyncJob:
        job = SchemaSyncJob(job_id=job_id or str(uuid4()), graph_id=graph_id, mode=mode)
        created = await self.store.create(job)
        self._job_graphs[created.job_id] = created.graph_id
        return created

    def _lock_for(self, job_id: str) -> asyncio.Lock:
        with self._locks_guard:
            lock = self._locks.get(job_id)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[job_id] = lock
            return lock

    async def _get_job(self, job_or_id: Any, graph_id: Optional[str]) -> SchemaSyncJob:
        if isinstance(job_or_id, SchemaSyncJob):
            job = job_or_id
            self._job_graphs[job.job_id] = job.graph_id
            if graph_id is not None and graph_id != job.graph_id:
                raise SchemaSyncCoordinatorError("job_not_found", False, "Schema sync job was not found")
            try:
                return await self.store.get(job.job_id, job.graph_id)
            except SchemaJobStoreError as exc:
                if exc.code != "job_not_found":
                    raise
                return await self.store.create(job)
        if not isinstance(job_or_id, str):
            raise SchemaSyncCoordinatorError("invalid_job_reference", False, "Schema sync job reference is invalid")
        graph_id = graph_id or self._job_graphs.get(job_or_id)
        if not graph_id:
            raise SchemaSyncCoordinatorError("invalid_job_reference", False, "Schema sync job reference is invalid")
        try:
            job = await self.store.get(job_or_id, graph_id)
            self._job_graphs[job.job_id] = job.graph_id
            return job
        except SchemaJobStoreError as exc:
            raise SchemaSyncCoordinatorError(exc.code, False, exc.public_message, cause=exc) from None

    async def run(
        self,
        job_or_id: str | SchemaSyncJob,
        graph_id: Optional[str] = None,
    ) -> SchemaSyncJob:
        """Execute one pending job; completed jobs are idempotently returned."""

        job = await self._get_job(job_or_id, graph_id)
        async with self._lock_for(job.job_id):
            job = await self.store.get(job.job_id, job.graph_id)
            if job.status == "completed":
                return job
            if job.status != "pending":
                raise SchemaSyncCoordinatorError(
                    "job_not_runnable", False,
                    "Schema sync job is not pending; use resume for a resumable failure",
                )
            return await self._run_pending(job)

    async def _run_pending(self, job: SchemaSyncJob) -> SchemaSyncJob:
        current = await self.store.update(
            job.job_id, job.graph_id,
            status="extracting", error_code=None, failure_category=None,
            resumable=False, commit_phase=None,
        )
        while True:
            try:
                schema = await self._extract(current)
                current = await self.store.update(
                    current.job_id, current.graph_id,
                    status="preparing", source_hash=schema.source_hash,
                    total_tables=len(schema.entities), processed_tables=0,
                    error_code=None, failure_category=None,
                )
                prepared = await self._prepare(current, schema)
                await self.prepared_payload_store.save(current.job_id, prepared)
                current = await self.store.update(
                    current.job_id, current.graph_id,
                    status="committing", commit_phase="started",
                )
                await self._commit(current, schema, prepared)
                # Consistency is a post-commit check.  A failed check therefore
                # describes an uncertain/partial commit and must be resumable;
                # checking before commit would incorrectly report a prepared
                # payload as an already persisted snapshot.
                if self.consistency_checker is not None:
                    consistent = await self._check_consistency(current, schema, prepared)
                    if consistent is False:
                        raise SchemaSyncCoordinatorError(
                            "commit_inconsistent", False,
                            "Committed schema consistency check failed",
                        )
                return await self.store.update(
                    current.job_id, current.graph_id,
                    status="completed", processed_tables=current.total_tables or 0,
                    error_code=None, failure_category=None, resumable=False,
                    commit_phase="completed",
                )
            except asyncio.CancelledError:
                await self._mark_cancelled(current)
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                category = "partial_commit" if current.status == "committing" else self.classifier.classify(exc)
                code = _stable_error_code(exc)
                if (
                    current.status != "committing"
                    and category == "transient"
                    and current.retry_count < self.max_retries
                ):
                    current = await self.store.update(
                        current.job_id, current.graph_id,
                        status="extracting", retry_count=current.retry_count + 1,
                        error_code=code, failure_category="transient",
                    )
                    try:
                        await self._backoff(current.retry_count)
                    except asyncio.CancelledError:
                        await self._mark_cancelled(current)
                        raise
                    continue
                return await self._mark_failed(
                    current, code=code, category=category,
                    resumable=current.status == "committing",
                    commit_phase="failed" if current.status == "committing" else current.commit_phase,
                )

    async def _extract(self, job: SchemaSyncJob) -> ExtractedSchema:
        target = _stage_target(self.extractor, ("extract", "extract_all", "extract_schema"))
        result = await _invoke_stage(target, stage="extract", job=job)
        if not isinstance(result, ExtractedSchema):
            raise SchemaSyncCoordinatorError(
                "schema_invalid_result", False, "Schema extractor returned an invalid result",
            )
        return result

    async def _prepare(self, job: SchemaSyncJob, schema: ExtractedSchema) -> Any:
        target = _stage_target(self.prepare, ())
        return await _invoke_stage(target, stage="prepare", job=job, schema=schema)

    async def _check_consistency(self, job: SchemaSyncJob, schema: ExtractedSchema, prepared: Any) -> Any:
        target = _stage_target(self.consistency_checker, ())
        return await _invoke_stage(target, stage="consistency", job=job, schema=schema, prepared=prepared)

    async def _commit(self, job: SchemaSyncJob, schema: ExtractedSchema, prepared: Any) -> Any:
        target = _stage_target(self.commit, ())
        result = await _invoke_stage(target, stage="commit", job=job, schema=schema, prepared=prepared)
        if result is False or (
            isinstance(result, (tuple, list)) and result and result[0] is False
        ):
            raise SchemaSyncCoordinatorError(
                "commit_failed", False, "Schema commit failed",
            )
        return result

    async def _backoff(self, retry_count: int) -> None:
        delay = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** max(0, retry_count - 1)),
        )
        jitter = max(0.0, float(self.jitter_fn(retry_count)))
        result = self.sleep_fn(delay + jitter)
        if inspect.isawaitable(result):
            await result

    async def _mark_failed(
        self,
        job: SchemaSyncJob,
        *,
        code: str,
        category: FailureCategory,
        resumable: bool,
        commit_phase: Optional[str],
    ) -> SchemaSyncJob:
        return await self.store.update(
            job.job_id, job.graph_id,
            status="failed", error_code=code, failure_category=category,
            resumable=resumable, commit_phase=commit_phase,
        )

    async def _mark_cancelled(
        self,
        job: SchemaSyncJob,
        *,
        resumable_override: Optional[bool] = None,
    ) -> None:
        category: FailureCategory = "partial_commit" if job.status == "committing" else "permanent_data"
        resumable = job.status == "committing" if resumable_override is None else resumable_override
        try:
            await self.store.update(
                job.job_id, job.graph_id,
                status="failed", error_code="operation_cancelled",
                failure_category=category, resumable=resumable,
                commit_phase="cancelled" if job.status == "committing" else job.commit_phase,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    async def resume(self, job_id: str, graph_id: Optional[str] = None) -> SchemaSyncJob:
        """Resume only a partial commit after re-extracting the same source hash."""

        graph_id = graph_id or self._job_graphs.get(job_id)
        if not graph_id:
            raise SchemaSyncCoordinatorError("invalid_job_reference", False, "Schema sync job reference is invalid")
        async with self._lock_for(job_id):
            try:
                job = await self.store.get(job_id, graph_id)
            except SchemaJobStoreError as exc:
                raise SchemaSyncCoordinatorError(exc.code, False, exc.public_message, cause=exc) from None
            if job.status != "failed" or not job.resumable:
                raise SchemaSyncCoordinatorError(
                    "job_not_resumable", False,
                    "Schema sync job is not resumable",
                )
            current = await self.store.update(
                job.job_id, job.graph_id,
                status="extracting", error_code=None, failure_category=None,
            )
            try:
                schema = await self._extract(current)
                if not current.source_hash or schema.source_hash != current.source_hash:
                    mismatch = await self._mark_failed(
                        current, code="source_hash_changed", category="source_schema",
                        resumable=False, commit_phase=current.commit_phase,
                    )
                    del mismatch
                    raise SchemaSyncCoordinatorError(
                        "source_hash_changed", False,
                        "Source schema changed; resume was rejected",
                    )
                prepared = await self.prepared_payload_store.get(job.job_id)
                if prepared is None:
                    await self._mark_failed(
                        current, code="prepared_payload_missing", category="permanent_data",
                        resumable=False, commit_phase=current.commit_phase,
                    )
                    raise SchemaSyncCoordinatorError(
                        "prepared_payload_missing", False,
                        "Prepared schema payload is unavailable for resume",
                    )
                current = await self.store.update(
                    current.job_id, current.graph_id,
                    status="preparing", commit_phase="resume_preparing",
                )
                current = await self.store.update(
                    current.job_id, current.graph_id,
                    status="committing", commit_phase="resume_started",
                )
                await self._commit(current, schema, prepared)
                if self.consistency_checker is not None:
                    consistent = await self._check_consistency(current, schema, prepared)
                    if consistent is False:
                        raise SchemaSyncCoordinatorError(
                            "commit_inconsistent", False,
                            "Committed schema consistency check failed",
                        )
                return await self.store.update(
                    current.job_id, current.graph_id,
                    status="completed", processed_tables=current.total_tables or 0,
                    error_code=None, failure_category=None, resumable=False,
                    commit_phase="completed",
                )
            except asyncio.CancelledError:
                await self._mark_cancelled(current, resumable_override=job.resumable)
                raise
            except SchemaSyncCoordinatorError as exc:
                if current.status != "failed":
                    category = "partial_commit" if current.status == "committing" else self.classifier.classify(exc)
                    resumable = (
                        current.status == "committing"
                        or (job.resumable and category == "transient")
                    )
                    await self._mark_failed(
                        current, code=_stable_error_code(exc), category=category,
                        resumable=resumable,
                        commit_phase="failed" if current.status == "committing" else current.commit_phase,
                    )
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                category = "partial_commit" if current.status == "committing" else self.classifier.classify(exc)
                resumable = (
                    current.status == "committing"
                    or (job.resumable and category == "transient")
                )
                await self._mark_failed(
                    current, code=_stable_error_code(exc), category=category,
                    resumable=resumable,
                    commit_phase="failed" if current.status == "committing" else current.commit_phase,
                )
                raise SchemaSyncCoordinatorError(
                    _stable_error_code(exc), category == "transient",
                    "Schema resume operation failed", cause=exc,
                ) from None


__all__ = [
    "PreparedPayloadStoreProtocol",
    "SchemaExtractorCallable",
    "SchemaSyncCoordinator",
    "SchemaSyncCoordinatorError",
]
