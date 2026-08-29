"""Adapters from the generic schema-job kernel to ``storage_sync``.

The adapter deliberately keeps the existing dual-store implementation as the
authority.  It only resolves an opaque connection reference at preparation
time, selects the existing initial/replace commit boundary, and supplies a
post-commit consistency check for the coordinator.
"""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable, Optional

from api.capabilities.connections import ConnectionResolver
from api.capabilities.schema import ExtractedSchema
from api.storage import storage_sync
from api.storage.storage_sync import PreparedSchema

from .coordinator import SchemaSyncCoordinator
from .models import SchemaSyncJob, _safe_text
from .store import (
    InMemoryPreparedPayloadStore,
    InMemorySchemaSyncJobStore,
    PreparedPayloadStore,
    SchemaSyncJobStore,
)


_PREPARE_MESSAGE = "Schema storage preparation failed"
_COMMIT_MESSAGE = "Schema storage commit failed; partial state may require resume"
_CONSISTENCY_MESSAGE = "Committed schema consistency check failed"


class StorageSyncJobError(RuntimeError):
    """Stable adapter error; URL and driver details remain private."""

    def __init__(
        self,
        code: str,
        phase: str,
        public_message: str,
        *,
        retryable: bool = False,
        cause: Optional[BaseException] = None,
    ):
        self.code = _safe_text(code, 128)
        self.phase = _safe_text(phase, 128)
        self.retryable = retryable
        self.public_message = _safe_text(public_message, 256)
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return (
            f"StorageSyncJobError(code={self.code!r}, phase={self.phase!r}, "
            f"retryable={self.retryable!r}, public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "phase": self.phase,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


async def _invoke(callable_: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke sync storage fakes off-loop and preserve async callables."""

    is_async = inspect.iscoroutinefunction(callable_) or inspect.iscoroutinefunction(
        getattr(callable_, "__call__", None),
    )
    if is_async:
        result = callable_(*args, **kwargs)
    else:
        result = await asyncio.to_thread(callable_, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def _supports_keyword(callable_: Callable[..., Any], name: str) -> bool:
    try:
        parameters = inspect.signature(callable_).parameters.values()
    except (TypeError, ValueError):
        return True
    return any(
        parameter.name == name or parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def _count_from_result(  # pylint: disable=too-many-return-statements
    result: Any,
) -> Optional[int]:
    """Extract a count from common Neo4j test/driver result shapes."""

    if isinstance(result, bool):
        return None
    if isinstance(result, int):
        return result if result >= 0 else None
    if isinstance(result, dict):
        for key in ("count", "table_count", "value", "n"):
            if key in result:
                return _count_from_result(result[key])
        return None
    if isinstance(result, (list, tuple)):
        if len(result) != 1:
            return None
        return _count_from_result(result[0])
    return None


class ExistingStorageSyncJobAdapter:  # pylint: disable=too-many-instance-attributes
    """Bridge schema jobs to the existing prepare/commit storage functions.

    ``prepare`` resolves ``connection_ref`` only for the duration of the
    boundary call.  ``commit`` records storage phases and maps all commit
    failures to ``partial_commit`` so the coordinator can expose a resumable
    job rather than pretending the dual-store operation was atomic.
    """

    cooperative_cancellation = False

    def __init__(  # pylint: disable=too-many-arguments
        self,
        connection_ref: str,
        resolver: ConnectionResolver,
        stores: Any,
        *,
        prepare_fn: Optional[Callable[..., Any]] = None,
        commit_fn: Optional[Callable[..., Any]] = None,
        replace_fn: Optional[Callable[..., Any]] = None,
        consistency_checker: Optional[Callable[..., Any]] = None,
        phase_callback: Optional[Callable[[str], Any]] = None,
    ):
        if not isinstance(connection_ref, str) or not connection_ref:
            raise ValueError("connection_ref is required")
        if resolver is None or not callable(getattr(resolver, "resolve", None)):
            raise ValueError("resolver must provide resolve")
        if stores is None:
            raise ValueError("stores is required")
        self.connection_ref = connection_ref
        self.resolver = resolver
        self.stores = stores
        self.prepare_fn = prepare_fn or storage_sync.prepare_schema
        self.commit_fn = commit_fn or storage_sync.commit_prepared_schema
        self.replace_fn = replace_fn or storage_sync.replace_prepared_schema
        self.consistency_fn = consistency_checker
        self.phase_callback = phase_callback
        self.phase_history: list[str] = []

    def __repr__(self) -> str:
        return (
            "ExistingStorageSyncJobAdapter("
            f"connection_ref={self.connection_ref!r}, "
            f"cooperative_cancellation={self.cooperative_cancellation!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "connection_ref": self.connection_ref,
            "cooperative_cancellation": self.cooperative_cancellation,
        }

    def _resolve_url(self) -> str:
        try:
            url = self.resolver.resolve(self.connection_ref)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise StorageSyncJobError(
                "connection_resolve_failed", "prepare",
                "Database connection capability could not be resolved",
                retryable=True, cause=exc,
            ) from None
        if not isinstance(url, str) or not url.strip():
            raise StorageSyncJobError(
                "connection_resolve_failed", "prepare",
                "Database connection capability could not be resolved",
            )
        return url

    async def prepare(self, job: SchemaSyncJob, schema: ExtractedSchema) -> PreparedSchema:
        """Prepare descriptions/embeddings without touching existing stores."""

        if not isinstance(job, SchemaSyncJob) or not isinstance(schema, ExtractedSchema):
            raise StorageSyncJobError(
                "invalid_prepare_input", "prepare", _PREPARE_MESSAGE,
            )
        connection_url = self._resolve_url()
        parts = schema.to_dict()
        kwargs: dict[str, Any] = {}
        if _supports_keyword(self.prepare_fn, "db"):
            kwargs["db"] = self.stores
        try:
            prepared = await _invoke(
                self.prepare_fn,
                job.graph_id,
                parts["entities"],
                parts["relationships"],
                schema.db_name,
                connection_url,
                **kwargs,
            )
        except asyncio.CancelledError:
            raise
        except StorageSyncJobError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise StorageSyncJobError(
                "prepare_failed", "prepare", _PREPARE_MESSAGE, cause=exc,
            ) from None
        if not isinstance(prepared, PreparedSchema):
            raise StorageSyncJobError(
                "prepare_invalid_result", "prepare", _PREPARE_MESSAGE,
            )
        return prepared

    async def _phase(self, phase: str) -> None:
        self.phase_history.append(phase)
        if self.phase_callback is not None:
            result = self.phase_callback(phase)
            if inspect.isawaitable(result):
                await result

    async def commit(self, prepared: PreparedSchema, job: SchemaSyncJob) -> Any:
        """Commit or replace by job mode and map failures to partial_commit."""

        if not isinstance(job, SchemaSyncJob) or not isinstance(prepared, PreparedSchema):
            raise StorageSyncJobError("invalid_commit_input", "commit", _COMMIT_MESSAGE)
        current_phase = "commit"

        async def phase_callback(phase: str) -> None:
            nonlocal current_phase
            current_phase = phase
            await self._phase(phase)

        writer = self.commit_fn if job.mode == "initial" else self.replace_fn
        kwargs: dict[str, Any] = {}
        if _supports_keyword(writer, "phase_callback"):
            kwargs["phase_callback"] = phase_callback
        try:
            result = await _invoke(writer, self.stores, prepared, **kwargs)
            if result is False or (
                isinstance(result, (tuple, list)) and result and result[0] is False
            ):
                raise StorageSyncJobError(
                    "partial_commit", current_phase, _COMMIT_MESSAGE,
                )
            return result
        except StorageSyncJobError as exc:
            if exc.code == "partial_commit":
                raise
            raise StorageSyncJobError(
                "partial_commit", current_phase, _COMMIT_MESSAGE, cause=exc,
            ) from None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise StorageSyncJobError(
                "partial_commit", current_phase, _COMMIT_MESSAGE, cause=exc,
            ) from None

    async def _storage_consistency(
        self,
        job: SchemaSyncJob,
        prepared: PreparedSchema,
    ) -> bool:
        neo4j = getattr(self.stores, "neo4j", None)
        chroma = getattr(self.stores, "chroma", None)
        if neo4j is None or not callable(getattr(neo4j, "run", None)):
            raise StorageSyncJobError(
                "consistency_backend_unavailable", "post_commit", _CONSISTENCY_MESSAGE,
            )
        if chroma is None or not callable(getattr(chroma, "count", None)):
            raise StorageSyncJobError(
                "consistency_backend_unavailable", "post_commit", _CONSISTENCY_MESSAGE,
            )
        records = await _invoke(
            neo4j.run,
            "MATCH (t:Table {graph_id: $graph_id}) RETURN count(t) AS count",
            graph_id=job.graph_id,
        )
        neo4j_count = _count_from_result(records)
        if neo4j_count is None:
            raise StorageSyncJobError(
                "consistency_result_invalid", "post_commit", _CONSISTENCY_MESSAGE,
            )
        expected_tables = len(prepared.entities)
        if neo4j_count != expected_tables:
            return False

        table_count = await _invoke(
            chroma.count,
            storage_sync.Config.CHROMA_TABLES_COLLECTION,
            {"graph_id": job.graph_id},
        )
        column_count = await _invoke(
            chroma.count,
            storage_sync.Config.CHROMA_COLUMNS_COLLECTION,
            {"graph_id": job.graph_id},
        )
        expected_table_vectors = len(prepared.table_payload.get("ids", []))
        expected_column_vectors = len(prepared.column_payload.get("ids", []))
        if not isinstance(table_count, int) or not isinstance(column_count, int):
            raise StorageSyncJobError(
                "consistency_result_invalid", "post_commit", _CONSISTENCY_MESSAGE,
            )
        return (
            table_count == expected_table_vectors
            and column_count == expected_column_vectors
        )

    async def check_consistency(
        self,
        job: SchemaSyncJob,
        schema: ExtractedSchema,
        prepared: PreparedSchema,
    ) -> bool:
        """Check persisted graph/vector counts after commit.

        Injected checkers are useful for storage implementations with a
        different result shape.  Exceptions are surfaced as stable failures;
        they are never interpreted as a successful check.
        """

        if not isinstance(job, SchemaSyncJob) or not isinstance(schema, ExtractedSchema):
            raise StorageSyncJobError(
                "invalid_consistency_input", "post_commit", _CONSISTENCY_MESSAGE,
            )
        if not isinstance(prepared, PreparedSchema):
            raise StorageSyncJobError(
                "invalid_consistency_input", "post_commit", _CONSISTENCY_MESSAGE,
            )
        try:
            if self.consistency_fn is not None:
                result = await _invoke(self.consistency_fn, job, schema, prepared)
                if result is None:
                    raise StorageSyncJobError(
                        "consistency_result_invalid", "post_commit", _CONSISTENCY_MESSAGE,
                    )
                return bool(result)
            return await self._storage_consistency(job, prepared)
        except asyncio.CancelledError:
            raise
        except StorageSyncJobError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise StorageSyncJobError(
                "commit_inconsistent", "post_commit", _CONSISTENCY_MESSAGE, cause=exc,
            ) from None


def build_storage_sync_coordinator(  # pylint: disable=too-many-arguments
    extractor: Any,
    connection_ref: str,
    resolver: ConnectionResolver,
    stores: Any,
    *,
    job_store: Optional[SchemaSyncJobStore] = None,
    prepared_payload_store: Optional[PreparedPayloadStore] = None,
    prepare_fn: Optional[Callable[..., Any]] = None,
    commit_fn: Optional[Callable[..., Any]] = None,
    replace_fn: Optional[Callable[..., Any]] = None,
    consistency_checker: Optional[Callable[..., Any]] = None,
    phase_callback: Optional[Callable[[str], Any]] = None,
    **coordinator_kwargs: Any,
) -> tuple[SchemaSyncCoordinator, ExistingStorageSyncJobAdapter]:
    """Build a coordinator/adapter pair without changing online traffic."""

    adapter = ExistingStorageSyncJobAdapter(
        connection_ref,
        resolver,
        stores,
        prepare_fn=prepare_fn,
        commit_fn=commit_fn,
        replace_fn=replace_fn,
        consistency_checker=consistency_checker,
        phase_callback=phase_callback,
    )
    coordinator = SchemaSyncCoordinator(
        extractor,
        adapter.prepare,
        adapter.commit,
        store=job_store or InMemorySchemaSyncJobStore(),
        prepared_payload_store=prepared_payload_store or InMemoryPreparedPayloadStore(),
        consistency_checker=adapter.check_consistency,
        **coordinator_kwargs,
    )
    return coordinator, adapter


def make_storage_sync_coordinator(
    *args: Any, **kwargs: Any,
) -> tuple[SchemaSyncCoordinator, ExistingStorageSyncJobAdapter]:
    """Compatibility alias for :func:`build_storage_sync_coordinator`."""

    return build_storage_sync_coordinator(*args, **kwargs)


__all__ = [
    "ExistingStorageSyncJobAdapter",
    "StorageSyncJobError",
    "build_storage_sync_coordinator",
    "make_storage_sync_coordinator",
]
