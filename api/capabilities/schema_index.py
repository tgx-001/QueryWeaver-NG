"""Graph-scoped Chroma schema index capability.

This adapter owns collection names and metadata scope, while embeddings remain
an explicit caller input.  It therefore does not initialize an embedding model
or reproduce the storage layer's vectorization logic.
"""
# pylint: disable=duplicate-code

from __future__ import annotations

import inspect
import math
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from api.config import Config

from .schema import _safe_text, _safe_value


_MAX_RESULTS = 1_000
_COLLECTIONS = {
    "tables": Config.CHROMA_TABLES_COLLECTION,
    "table": Config.CHROMA_TABLES_COLLECTION,
    Config.CHROMA_TABLES_COLLECTION: Config.CHROMA_TABLES_COLLECTION,
    "columns": Config.CHROMA_COLUMNS_COLLECTION,
    "column": Config.CHROMA_COLUMNS_COLLECTION,
    Config.CHROMA_COLUMNS_COLLECTION: Config.CHROMA_COLUMNS_COLLECTION,
}


class SchemaIndexError(RuntimeError):
    """Stable index error; the private cause is excluded from public output."""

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
            f"SchemaIndexError(code={self.code!r}, retryable={self.retryable!r}, "
            f"public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@runtime_checkable
class SchemaIndex(Protocol):
    """Async graph-scoped table/column vector index boundary."""

    async def query_tables(
        self,
        graph_id: str,
        query_embeddings: list[list[float]],
        n_results: int = 3,
    ) -> Mapping[str, Any]: ...

    async def query_columns(
        self,
        graph_id: str,
        query_embeddings: list[list[float]],
        n_results: int = 3,
        *,
        table_name: Optional[str] = None,
    ) -> Mapping[str, Any]: ...

    async def delete(self, graph_id: str, *, kind: Optional[str] = None) -> None: ...


def _validate_graph_id(graph_id: str) -> str:
    if not isinstance(graph_id, str) or not graph_id.strip():
        raise SchemaIndexError("invalid_graph_id", False, "graph_id must not be empty")
    if len(graph_id) > 512:
        raise SchemaIndexError("invalid_graph_id", False, "graph_id is too long")
    return graph_id.strip()


def _collection(kind: str) -> str:
    if not isinstance(kind, str):
        raise SchemaIndexError("invalid_collection", False, "Schema collection is invalid")
    try:
        return _COLLECTIONS[kind.strip().lower()]
    except KeyError as exc:
        raise SchemaIndexError("invalid_collection", False, "Schema collection is invalid") from exc


def _validate_n_results(n_results: int) -> int:
    if isinstance(n_results, bool) or not isinstance(n_results, int) or not 0 < n_results <= _MAX_RESULTS:
        raise SchemaIndexError("invalid_n_results", False, "n_results must be between 1 and 1000")
    return n_results


def _validate_embeddings(query_embeddings: Any) -> list[list[float]]:
    if not isinstance(query_embeddings, (list, tuple)) or not query_embeddings:
        raise SchemaIndexError("invalid_embeddings", False, "query_embeddings must not be empty")
    normalized: list[list[float]] = []
    for vector in query_embeddings:
        if not isinstance(vector, (list, tuple)) or not vector:
            raise SchemaIndexError("invalid_embeddings", False, "query_embeddings must be numeric vectors")
        row: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise SchemaIndexError("invalid_embeddings", False, "query_embeddings must be numeric vectors")
            row.append(float(value))
        normalized.append(row)
    return normalized


def _validate_payload(
    graph_id: str,
    ids: Any,
    embeddings: Any,
    documents: Any,
    metadatas: Any,
) -> tuple[list[str], list[list[float]], list[str], list[dict[str, Any]]]:
    if not isinstance(ids, (list, tuple)) or not ids or any(
        not isinstance(item, str) or not item.strip() for item in ids
    ):
        raise SchemaIndexError("invalid_upsert_payload", False, "Schema upsert ids are invalid")
    if not isinstance(embeddings, (list, tuple)) or len(embeddings) != len(ids):
        raise SchemaIndexError("invalid_upsert_payload", False, "Schema upsert payload lengths must match")
    if not isinstance(documents, (list, tuple)) or len(documents) != len(ids):
        raise SchemaIndexError("invalid_upsert_payload", False, "Schema upsert payload lengths must match")
    if not isinstance(metadatas, (list, tuple)) or len(metadatas) != len(ids):
        raise SchemaIndexError("invalid_upsert_payload", False, "Schema upsert payload lengths must match")

    normalized_embeddings = _validate_embeddings(list(embeddings))
    normalized_documents: list[str] = []
    normalized_metadatas: list[dict[str, Any]] = []
    for document, metadata in zip(documents, metadatas):
        if not isinstance(document, str):
            raise SchemaIndexError("invalid_upsert_payload", False, "Schema documents must be text")
        if not isinstance(metadata, Mapping):
            raise SchemaIndexError("invalid_upsert_payload", False, "Schema metadata must be mappings")
        safe_metadata = _safe_value(dict(metadata))
        if not isinstance(safe_metadata, dict):
            raise SchemaIndexError("invalid_upsert_payload", False, "Schema metadata is invalid")
        scoped_graph = safe_metadata.get("graph_id")
        if scoped_graph is not None and scoped_graph != graph_id:
            raise SchemaIndexError("graph_scope_violation", False, "Schema metadata graph scope is invalid")
        safe_metadata["graph_id"] = graph_id
        normalized_documents.append(_safe_value(document))
        normalized_metadatas.append(safe_metadata)
    return list(ids), normalized_embeddings, normalized_documents, normalized_metadatas


def _result_shape(value: Any) -> tuple[int, tuple[int, ...]]:
    if not isinstance(value, list):
        raise SchemaIndexError("invalid_query_result", False, "Schema index returned an invalid result")
    if value and all(isinstance(item, list) for item in value):
        return len(value), tuple(len(item) for item in value)
    return 1, (len(value),)


def _validate_result_scope(raw: Mapping[str, Any], graph_id: str) -> None:
    """Reject cross-graph rows and malformed parallel result arrays."""

    shapes = []
    for key in ("ids", "distances", "metadatas", "documents"):
        if key in raw and raw[key] is not None:
            shapes.append(_result_shape(raw[key]))
    if shapes and any(shape != shapes[0] for shape in shapes[1:]):
        raise SchemaIndexError(
            "invalid_query_result", False,
            "Schema index returned unaligned result arrays",
        )

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            if "graph_id" in value and value["graph_id"] != graph_id:
                raise SchemaIndexError(
                    "graph_scope_violation", False,
                    "Schema index returned data outside graph scope",
                )
            for nested in value.values():
                walk(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                walk(nested)

    walk(raw.get("metadatas", []))


def _normalize_query_result(raw: Any, graph_id: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SchemaIndexError("invalid_query_result", False, "Schema index returned an invalid result")
    _validate_result_scope(raw, graph_id)
    normalized: dict[str, Any] = {}
    for key in ("ids", "distances", "metadatas", "documents"):
        normalized[key] = _safe_value(raw.get(key, []))
    return normalized


async def _maybe_await(callable_obj: Any, *args: Any, **kwargs: Any) -> Any:
    result = callable_obj(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


class ChromaSchemaIndexAdapter:
    """Safe table/column adapter over an injected ``ChromaStore`` instance."""

    def __init__(self, chroma_store: Any):
        required = ("query", "upsert", "delete")
        if chroma_store is None or any(not hasattr(chroma_store, name) for name in required):
            raise ValueError("chroma_store must provide query, upsert and delete")
        self.chroma = chroma_store

    def __repr__(self) -> str:
        return "ChromaSchemaIndexAdapter(collections=('qw_schema_tables', 'qw_schema_columns'))"

    async def _query(
        self,
        kind: str,
        graph_id: str,
        query_embeddings: Any,
        n_results: int,
        *,
        table_name: Optional[str] = None,
    ) -> dict[str, Any]:
        scoped_graph = _validate_graph_id(graph_id)
        collection = _collection(kind)
        vectors = _validate_embeddings(query_embeddings)
        limit = _validate_n_results(n_results)
        where: dict[str, str] = {"graph_id": scoped_graph}
        if table_name is not None:
            if not isinstance(table_name, str) or not table_name.strip():
                raise SchemaIndexError("invalid_table_name", False, "table_name must not be empty")
            where["table_name"] = table_name.strip()
        try:
            result = await _maybe_await(
                self.chroma.query,
                collection,
                query_embeddings=vectors,
                n_results=limit,
                where=where,
            )
            return _normalize_query_result(result, scoped_graph)
        except SchemaIndexError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaIndexError(
                "query_failed", True, "Schema index query failed", cause=exc,
            ) from None

    async def query_tables(
        self,
        graph_id: str,
        query_embeddings: list[list[float]],
        n_results: int = 3,
    ) -> dict[str, Any]:
        return await self._query("tables", graph_id, query_embeddings, n_results)

    async def query_columns(
        self,
        graph_id: str,
        query_embeddings: list[list[float]],
        n_results: int = 3,
        *,
        table_name: Optional[str] = None,
    ) -> dict[str, Any]:
        return await self._query(
            "columns", graph_id, query_embeddings, n_results, table_name=table_name,
        )

    async def query(
        self,
        graph_id: str,
        kind: str,
        query_embeddings: list[list[float]],
        n_results: int = 3,
        *,
        table_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Generic query alias constrained to the two schema collections."""

        return await self._query(
            kind, graph_id, query_embeddings, n_results, table_name=table_name,
        )

    async def _upsert(
        # The payload is intentionally explicit at this storage boundary.
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        kind: str,
        graph_id: str,
        ids: Any,
        embeddings: Any,
        documents: Any,
        metadatas: Any,
        *,
        replace: bool = False,
    ) -> None:
        scoped_graph = _validate_graph_id(graph_id)
        collection = _collection(kind)
        normalized = _validate_payload(
            scoped_graph, ids, embeddings, documents, metadatas,
        )
        if replace:
            await self._delete_collection(collection, scoped_graph)
        try:
            await _maybe_await(
                self.chroma.upsert,
                collection,
                ids=normalized[0],
                embeddings=normalized[1],
                documents=normalized[2],
                metadatas=normalized[3],
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaIndexError(
                "upsert_failed", True, "Schema index upsert failed", cause=exc,
            ) from None

    async def upsert_tables(
        # pylint: disable=too-many-arguments
        self,
        graph_id: str,
        ids: Any,
        embeddings: Any,
        documents: Any,
        metadatas: Any,
        *,
        replace: bool = False,
    ) -> None:
        await self._upsert(
            "tables", graph_id, ids, embeddings, documents, metadatas, replace=replace,
        )

    async def upsert_columns(
        # pylint: disable=too-many-arguments
        self,
        graph_id: str,
        ids: Any,
        embeddings: Any,
        documents: Any,
        metadatas: Any,
        *,
        replace: bool = False,
    ) -> None:
        await self._upsert(
            "columns", graph_id, ids, embeddings, documents, metadatas, replace=replace,
        )

    async def upsert(
        # The generic alias mirrors ChromaStore's five payload arguments.
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        graph_id: str,
        kind: str,
        ids: Any,
        embeddings: Any,
        documents: Any,
        metadatas: Any,
        *,
        replace: bool = False,
    ) -> None:
        await self._upsert(
            kind, graph_id, ids, embeddings, documents, metadatas, replace=replace,
        )

    async def _delete_collection(self, collection: str, graph_id: str) -> None:
        try:
            await _maybe_await(self.chroma.delete, collection, {"graph_id": graph_id})
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaIndexError(
                "delete_failed", True, "Schema index delete failed", cause=exc,
            ) from None

    async def delete(self, graph_id: str, *, kind: Optional[str] = None) -> None:
        scoped_graph = _validate_graph_id(graph_id)
        if kind is not None:
            await self._delete_collection(_collection(kind), scoped_graph)
            return
        await self._delete_collection(Config.CHROMA_TABLES_COLLECTION, scoped_graph)
        await self._delete_collection(Config.CHROMA_COLUMNS_COLLECTION, scoped_graph)

    async def delete_tables(self, graph_id: str) -> None:
        await self.delete(graph_id, kind="tables")

    async def delete_columns(self, graph_id: str) -> None:
        await self.delete(graph_id, kind="columns")

    async def replace_schema(
        self,
        graph_id: str,
        *,
        tables: Optional[Mapping[str, Any]] = None,
        columns: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Delete then upsert both collections; this is non-atomic and may partially commit."""

        await self.delete(graph_id)
        if tables:
            await self.upsert_tables(graph_id, **dict(tables))
        if columns:
            await self.upsert_columns(graph_id, **dict(columns))


__all__ = ["ChromaSchemaIndexAdapter", "SchemaIndex", "SchemaIndexError"]
