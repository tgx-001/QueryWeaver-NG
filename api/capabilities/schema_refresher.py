"""Schema write/refresh boundary over the existing storage callables."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
import inspect
import math
from typing import Any, Callable, Literal, Optional, Protocol, runtime_checkable

from .connections import ConnectionResolver
from .schema import ExtractedSchema, _safe_text


RefreshMode = Literal["initial", "refresh"]
SchemaWriter = Callable[..., Any]


class SchemaRefresherError(RuntimeError):
    """Stable error for schema write/refresh operations."""

    def __init__(
        self,
        code: str,
        retryable: bool,
        public_message: str,
        *,
        cause: Optional[BaseException] = None,
    ):
        self.code = code
        self.retryable = retryable
        self.public_message = _safe_text(public_message, 256)
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return (
            f"SchemaRefresherError(code={self.code!r}, retryable={self.retryable!r}, "
            f"public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@runtime_checkable
class SchemaRefresher(Protocol):
    """Async boundary for initial schema writes and explicit refreshes."""

    async def apply(
        self,
        graph_id: str,
        schema: ExtractedSchema,
        *,
        mode: RefreshMode,
        timeout_seconds: Optional[float] = None,
    ) -> None: ...


def _validate_graph_id(graph_id: str) -> str:
    if not isinstance(graph_id, str) or not graph_id.strip():
        raise SchemaRefresherError("invalid_graph_id", False, "graph_id must not be empty")
    if len(graph_id) > 512:
        raise SchemaRefresherError("invalid_graph_id", False, "graph_id is too long")
    return graph_id.strip()


def _validate_timeout(timeout_seconds: Optional[float]) -> None:
    if timeout_seconds is not None and (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise SchemaRefresherError("invalid_timeout", False, "timeout_seconds must be positive")


class ExistingSchemaRefresherAdapter:
    """Adapt injected ``write_schema``/``refresh_schema`` callables.

    The adapter resolves the opaque URL immediately before invoking the
    selected writer.  It intentionally does not claim a cross-store atomic
    transaction; that property belongs to the existing storage layer.
    """

    cooperative_cancellation = False

    def __init__(
        self,
        connection_ref: str,
        resolver: ConnectionResolver,
        write_schema: SchemaWriter,
        refresh_schema: SchemaWriter,
        *,
        stores: Any = None,
    ):
        if not isinstance(connection_ref, str) or not connection_ref:
            raise ValueError("connection_ref is required")
        if not callable(write_schema) or not callable(refresh_schema):
            raise ValueError("write_schema and refresh_schema must be callable")
        self.connection_ref = connection_ref
        self.resolver = resolver
        self.write_schema = write_schema
        self.refresh_schema = refresh_schema
        self.stores = stores

    def __repr__(self) -> str:
        return (
            "ExistingSchemaRefresherAdapter(" 
            f"connection_ref={self.connection_ref!r}, "
            f"cooperative_cancellation={self.cooperative_cancellation!r})"
        )

    async def _invoke(
        self,
        writer: SchemaWriter,
        graph_id: str,
        schema: ExtractedSchema,
        connection_url: str,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "db_name": schema.db_name,
            "db_url": connection_url,
        }
        if self.stores is not None:
            kwargs["db"] = self.stores

        def call_writer() -> Any:
            return writer(
                graph_id,
                schema.to_dict()["entities"],
                schema.to_dict()["relationships"],
                **kwargs,
            )

        if inspect.iscoroutinefunction(writer):
            return await writer(
                graph_id,
                schema.to_dict()["entities"],
                schema.to_dict()["relationships"],
                **kwargs,
            )
        result = await asyncio.to_thread(call_writer)
        if inspect.isawaitable(result):
            return await result
        return result

    async def apply(
        self,
        graph_id: str,
        schema: ExtractedSchema,
        *,
        mode: RefreshMode,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        """Run one explicitly selected initial or refresh operation."""

        scoped_graph = _validate_graph_id(graph_id)
        _validate_timeout(timeout_seconds)
        if mode not in ("initial", "refresh"):
            raise SchemaRefresherError(
                "invalid_mode", False, "Schema operation mode must be initial or refresh",
            )
        if not isinstance(schema, ExtractedSchema):
            raise SchemaRefresherError("invalid_schema", False, "A valid extracted schema is required")
        try:
            connection_url = self.resolver.resolve(self.connection_ref)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaRefresherError(
                "schema_connection_resolve_failed", True,
                "Database connection capability could not be resolved", cause=exc,
            ) from None
        if not isinstance(connection_url, str) or not connection_url:
            raise SchemaRefresherError(
                "schema_connection_resolve_failed", True,
                "Database connection capability could not be resolved",
            )

        writer = self.write_schema if mode == "initial" else self.refresh_schema
        operation = self._invoke(writer, scoped_graph, schema, connection_url)
        try:
            if timeout_seconds is None:
                result = await operation
            else:
                result = await asyncio.wait_for(operation, timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise SchemaRefresherError(
                "schema_refresh_timeout", True,
                "Schema write or refresh timed out; atomicity is not guaranteed", cause=exc,
            ) from None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaRefresherError(
                "schema_refresh_failed", True,
                "Schema write or refresh failed", cause=exc,
            ) from None
        if isinstance(result, tuple) and result and result[0] is False:
            raise SchemaRefresherError(
                "schema_refresh_failed", False,
                "Schema write or refresh failed",
            )
        if result is False:
            raise SchemaRefresherError(
                "schema_refresh_failed", False,
                "Schema write or refresh failed",
            )

    async def initial(
        self,
        graph_id: str,
        schema: ExtractedSchema,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        """Convenience method for an initial write."""

        await self.apply(graph_id, schema, mode="initial", timeout_seconds=timeout_seconds)

    async def refresh(
        self,
        graph_id: str,
        schema: ExtractedSchema,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        """Convenience method for replacing an existing schema snapshot."""

        await self.apply(graph_id, schema, mode="refresh", timeout_seconds=timeout_seconds)


__all__ = [
    "ExistingSchemaRefresherAdapter",
    "RefreshMode",
    "SchemaRefresher",
    "SchemaRefresherError",
]
