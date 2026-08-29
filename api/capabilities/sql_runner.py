"""Read-only SQL execution capability over injected loader classes."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
import inspect
import math
import re
from typing import Any, Optional, Protocol, runtime_checkable

from api.loaders.base_loader import QueryRows

from .connections import ConnectionResolver
from .dialect import DialectAdapter, DialectError, DialectRegistry


_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization)\s*[=:]\s*[^\s,;]+"
)


def _safe_public_message(value: Any) -> str:
    """Bound public text while keeping URLs and credential assignments private."""

    text = str(value or "")
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1=[redacted]", text)
    return _URL_RE.sub("[redacted-url]", text)[:256]


class SqlExecutionError(RuntimeError):
    """Stable SQL capability error; cause is private and never serialized."""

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
        self.public_message = _safe_public_message(public_message)
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return (
            f"SqlExecutionError(code={self.code!r}, retryable={self.retryable!r}, "
            f"public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@runtime_checkable
class SqlRunner(Protocol):
    """Async SQL runner boundary for injected capability consumers."""

    async def execute(
        self,
        sql: str,
        *,
        timeout_seconds: Optional[float] = None,
        max_rows: Optional[int] = None,
    ) -> QueryRows: ...


def _normalize_query_rows(raw: Any, max_rows: Optional[int]) -> QueryRows:
    if raw is None:
        source = []
        source_truncated = False
        source_limit = None
    elif isinstance(raw, QueryRows):
        source = list(raw)
        source_truncated = bool(getattr(raw, "truncated", False))
        source_limit = getattr(raw, "row_limit", None)
    elif isinstance(raw, list):
        source = raw
        source_truncated = False
        source_limit = None
    else:
        try:
            source = list(raw)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SqlExecutionError(
                "invalid_query_result", False,
                "SQL runner returned an invalid result", cause=exc,
            ) from None
        source_truncated = False
        source_limit = None

    truncated = source_truncated
    row_limit = source_limit
    if max_rows is not None and len(source) > max_rows:
        source = source[:max_rows]
        truncated = True
        row_limit = max_rows
    return QueryRows(source, truncated=truncated, row_limit=row_limit)


class LoaderSqlRunner:
    """Execute SQL through a loader while keeping connection URLs ephemeral."""

    cooperative_cancellation = False

    def __init__(
        self,
        loader_class: Any,
        connection_ref: str,
        resolver: ConnectionResolver,
        dialect: DialectAdapter | str,
        *,
        read_only: bool = True,
    ):
        if loader_class is None or not hasattr(loader_class, "execute_sql_query"):
            raise ValueError("loader_class must provide execute_sql_query")
        if not connection_ref:
            raise ValueError("connection_ref is required")
        self.loader_class = loader_class
        self.connection_ref = connection_ref
        self.resolver = resolver
        self.dialect = dialect if isinstance(dialect, DialectAdapter) else DialectRegistry().get(dialect)
        self.read_only = read_only

    @property
    def capability_metadata(self) -> dict[str, Any]:
        return {
            "dialect": self.dialect.database_type,
            "read_only": self.read_only,
            "cooperative_cancellation": self.cooperative_cancellation,
        }

    def __repr__(self) -> str:
        loader_name = getattr(self.loader_class, "__name__", type(self.loader_class).__name__)
        return (
            f"LoaderSqlRunner(loader={loader_name!r}, connection_ref={self.connection_ref!r}, "
            f"dialect={self.dialect.database_type!r}, read_only={self.read_only!r})"
        )

    @staticmethod
    def _validate_parameters(sql: str, timeout_seconds: Optional[float], max_rows: Optional[int]) -> None:
        if not isinstance(sql, str) or not sql.strip():
            raise SqlExecutionError("invalid_sql", False, "SQL must not be empty")
        if (
            timeout_seconds is not None
            and (
                isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds)
                or timeout_seconds <= 0
            )
        ):
            raise SqlExecutionError("invalid_timeout", False, "timeout_seconds must be positive")
        if (
            max_rows is not None
            and (isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0)
        ):
            raise SqlExecutionError("invalid_max_rows", False, "max_rows must be positive")

    async def execute(
        self,
        sql: str,
        *,
        timeout_seconds: Optional[float] = None,
        max_rows: Optional[int] = None,
    ) -> QueryRows:
        """Validate first, then resolve and execute only at the DB boundary."""

        self._validate_parameters(sql, timeout_seconds, max_rows)
        try:
            self.dialect.parse_single(sql)
        except DialectError as exc:
            raise SqlExecutionError(exc.code, False, "SQL validation failed", cause=exc) from None
        _sql_type, destructive = self.dialect.classify_destructive(sql)
        if self.read_only and destructive:
            raise SqlExecutionError("write_sql_blocked", False, "Read-only SQL capability rejected the statement")

        try:
            connection_url = self.resolver.resolve(self.connection_ref)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SqlExecutionError(
                "connection_resolve_failed", True,
                "Database connection capability could not be resolved", cause=exc,
            ) from None
        if not isinstance(connection_url, str) or not connection_url:
            raise SqlExecutionError(
                "connection_resolve_failed", True,
                "Database connection capability could not be resolved",
            )

        operation = asyncio.to_thread(self.loader_class.execute_sql_query, sql, connection_url)
        try:
            if timeout_seconds is None:
                raw_result = await operation
            else:
                raw_result = await asyncio.wait_for(operation, timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise SqlExecutionError(
                "query_timeout", True,
                "SQL execution timed out; underlying driver cancellation is not guaranteed",
                cause=exc,
            ) from None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SqlExecutionError(
                "query_execution_failed", True,
                "SQL execution failed", cause=exc,
            ) from None
        if inspect.isawaitable(raw_result):
            raise SqlExecutionError("invalid_query_result", False, "SQL runner returned an invalid result")
        return _normalize_query_rows(raw_result, max_rows)


__all__ = ["LoaderSqlRunner", "QueryRows", "SqlExecutionError", "SqlRunner"]
