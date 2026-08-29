"""Safe schema extraction capability over the existing loader adapters.

The capability deliberately keeps connection URLs outside the returned schema
and resolves an opaque connection reference only for the short extraction
call.  It is a boundary adapter; it does not duplicate loader SQL logic.
"""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, time
import hashlib
import json
import math
import re
from types import MappingProxyType
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from .connections import ConnectionResolver
from .dialect import DialectAdapter, DialectRegistry


_TEXT_LIMIT = 2_000
_MAX_DEPTH = 6
_MAX_FIELDS = 512
_MAX_ITEMS = 512
_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization)\s*[=:]\s*[^\s,;]+"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:password|api[_-]?key|token|secret|authorization|credential|dsn|db[_-]?url|connection[_-]?string)"
)


def _safe_text(value: Any, limit: int = _TEXT_LIMIT) -> str:
    text = str(value or "")
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1=[redacted]", text)
    return _URL_RE.sub("[redacted-url]", text)[:limit]


def _safe_value(  # pylint: disable=too-many-return-statements
    value: Any, *, key: Optional[str] = None, depth: int = 0,
) -> Any:
    """Return a bounded JSON-compatible value without credentials or URLs."""

    key_text = str(key or "")
    if _SENSITIVE_KEY_RE.search(key_text):
        return "[redacted]"
    if depth >= _MAX_DEPTH:
        return "[redacted-depth]"
    if isinstance(value, Mapping):
        safe_map: dict[str, Any] = {}
        for index, (item_key, item_value) in enumerate(value.items()):
            if index >= _MAX_FIELDS:
                safe_map["[redacted-map-tail]"] = "[redacted]"
                break
            safe_key = _safe_text(item_key, 128)
            safe_map[safe_key] = _safe_value(item_value, key=safe_key, depth=depth + 1)
        return safe_map
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [_safe_value(item, depth=depth + 1) for item in items[:_MAX_ITEMS]]
        if len(items) > _MAX_ITEMS:
            result.append("[redacted-list-tail]")
        return result
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()[:_TEXT_LIMIT]
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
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


_COLUMN_STRUCTURAL_KEYS = (
    "type", "null", "nullable", "is_nullable", "key", "key_type", "default",
)
_TABLE_STRUCTURAL_KEYS = (
    "columns", "foreign_keys", "primary_keys", "unique_keys", "indexes", "constraints",
)
_FOREIGN_KEY_STRUCTURAL_KEYS = (
    "constraint_name", "column", "referenced_table", "referenced_column",
)
_RELATION_STRUCTURAL_KEYS = (
    "from", "to", "source_column", "target_column",
)


def _stable_canonical(value: Any) -> Any:
    """Canonicalize structural values, including deterministic set ordering."""

    if isinstance(value, Mapping):
        return {
            str(key): _stable_canonical(value[key])
            for key in sorted(value, key=str)
        }
    if isinstance(value, (set, frozenset)):
        values = [_stable_canonical(item) for item in value]
        return sorted(values, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    if isinstance(value, (list, tuple)):
        return [_stable_canonical(item) for item in value]
    return value


def _sorted_structural_items(values: Any) -> list[Any]:
    if isinstance(values, Mapping):
        values = list(values.values())
    elif isinstance(values, (set, frozenset, tuple)):
        values = list(values)
    elif not isinstance(values, list):
        values = [values]
    canonical = [_stable_canonical(item) for item in values]
    return sorted(canonical, key=lambda item: json.dumps(item, sort_keys=True, default=str))


def _structural_column(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return _stable_canonical(value)
    return {
        key: _stable_canonical(value[key])
        for key in _COLUMN_STRUCTURAL_KEYS
        if key in value
    }


def _structural_foreign_key(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return _stable_canonical(value)
    return {
        key: _stable_canonical(value[key])
        for key in _FOREIGN_KEY_STRUCTURAL_KEYS
        if key in value
    }


def _structural_table(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return _stable_canonical(value)
    projection: dict[str, Any] = {}
    columns = value.get("columns")
    if isinstance(columns, Mapping):
        projection["columns"] = {
            str(name): _structural_column(columns[name])
            for name in sorted(columns, key=str)
        }
    if "foreign_keys" in value:
        projection["foreign_keys"] = sorted(
            [_structural_foreign_key(item) for item in _sorted_structural_items(value["foreign_keys"])],
            key=lambda item: json.dumps(item, sort_keys=True, default=str),
        )
    for key in _TABLE_STRUCTURAL_KEYS[2:]:
        if key in value:
            projection[key] = _sorted_structural_items(value[key])
    return projection


def _structural_relationships(value: Any) -> Any:
    if isinstance(value, Mapping):
        groups = []
        for name in sorted(value, key=str):
            rows = []
            for relation in _sorted_structural_items(value[name]):
                if isinstance(relation, Mapping):
                    rows.append({
                        key: _stable_canonical(relation[key])
                        for key in _RELATION_STRUCTURAL_KEYS
                        if key in relation
                    })
                else:
                    rows.append(_stable_canonical(relation))
            rows.sort(key=lambda item: json.dumps(item, sort_keys=True, default=str))
            groups.append({"name": str(name), "relations": rows})
        return groups
    rows = []
    for relation in _sorted_structural_items(value):
        if isinstance(relation, Mapping):
            rows.append({
                key: _stable_canonical(relation[key])
                for key in _RELATION_STRUCTURAL_KEYS
                if key in relation
            })
        else:
            rows.append(_stable_canonical(relation))
    return sorted(rows, key=lambda item: json.dumps(item, sort_keys=True, default=str))


def _structural_projection(
    db_name: str,
    entities: Mapping[str, Any],
    relationships: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep schema structure while excluding descriptions, samples and notes."""

    return {
        "db_name": db_name,
        "entities": {
            str(name): _structural_table(entities[name])
            for name in sorted(entities, key=str)
        },
        "relationships": _structural_relationships(relationships),
    }


def _schema_hash(db_name: str, entities: Mapping[str, Any], relationships: Mapping[str, Any]) -> str:
    canonical = _structural_projection(db_name, entities, relationships)
    payload = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SchemaCapabilityError(RuntimeError):
    """Stable schema capability error; ``cause`` remains private."""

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
            f"SchemaCapabilityError(code={self.code!r}, retryable={self.retryable!r}, "
            f"public_message={self.public_message!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@dataclass(frozen=True, slots=True)
class ExtractedSchema:
    """Immutable, bounded schema snapshot with a deterministic content hash."""

    db_name: str
    entities: Mapping[str, Any]
    relationships: Mapping[str, Any]
    source_hash: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.db_name, str) or not self.db_name.strip():
            raise ValueError("db_name is required")
        if not isinstance(self.entities, Mapping) or not isinstance(self.relationships, Mapping):
            raise ValueError("entities and relationships must be mappings")
        safe_db_name = _safe_text(self.db_name)
        safe_entities = _safe_value(self.entities)
        safe_relationships = _safe_value(self.relationships)
        object.__setattr__(self, "db_name", safe_db_name)
        object.__setattr__(self, "entities", _deep_freeze(safe_entities))
        object.__setattr__(self, "relationships", _deep_freeze(safe_relationships))
        calculated = _schema_hash(safe_db_name, safe_entities, safe_relationships)
        object.__setattr__(self, "source_hash", calculated)

    @classmethod
    def from_parts(
        cls,
        db_name: str,
        entities: Mapping[str, Any],
        relationships: Mapping[str, Any],
    ) -> "ExtractedSchema":
        """Build a safe snapshot from the loader's three-part return value."""

        return cls(db_name, entities, relationships)

    def to_dict(self) -> dict[str, Any]:
        """Return an ordinary JSON-compatible copy, never the internal mappings."""

        return {
            "db_name": self.db_name,
            "entities": _deep_thaw(self.entities),
            "relationships": _deep_thaw(self.relationships),
            "source_hash": self.source_hash,
        }

    def __repr__(self) -> str:
        return (
            f"ExtractedSchema(db_name={self.db_name!r}, "
            f"entity_count={len(self.entities)}, relationship_count={len(self.relationships)}, "
            f"source_hash={self.source_hash!r})"
        )


@runtime_checkable
class SchemaExtractor(Protocol):
    """Async boundary for obtaining one complete schema snapshot."""

    async def extract(self, *, timeout_seconds: Optional[float] = None) -> ExtractedSchema: ...


def _validate_timeout(timeout_seconds: Optional[float]) -> None:
    if timeout_seconds is not None and (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise SchemaCapabilityError("invalid_timeout", False, "timeout_seconds must be positive")


class LoaderSchemaExtractor:
    """Adapter around a loader's existing synchronous ``_extract_schema``."""

    cooperative_cancellation = False

    def __init__(
        self,
        loader_class: Any,
        connection_ref: str,
        resolver: ConnectionResolver,
        dialect: DialectAdapter | str | None = None,
    ):
        if loader_class is None or not hasattr(loader_class, "_extract_schema"):
            raise ValueError("loader_class must provide _extract_schema")
        if not isinstance(connection_ref, str) or not connection_ref:
            raise ValueError("connection_ref is required")
        self.loader_class = loader_class
        self.connection_ref = connection_ref
        self.resolver = resolver
        if isinstance(dialect, str):
            self.dialect = DialectRegistry().get(dialect)
        else:
            self.dialect = dialect

    @property
    def capability_metadata(self) -> dict[str, Any]:
        return {
            "dialect": self.dialect.database_type if self.dialect else None,
            "cooperative_cancellation": self.cooperative_cancellation,
        }

    def __repr__(self) -> str:
        loader_name = getattr(self.loader_class, "__name__", type(self.loader_class).__name__)
        dialect = self.dialect.database_type if self.dialect else None
        return (
            f"LoaderSchemaExtractor(loader={loader_name!r}, connection_ref={self.connection_ref!r}, "
            f"dialect={dialect!r})"
        )

    @staticmethod
    def _normalize_result(raw: Any) -> ExtractedSchema:
        if not isinstance(raw, (tuple, list)) or len(raw) != 3:
            raise SchemaCapabilityError(
                "schema_invalid_result", False,
                "Schema extractor returned an invalid result",
            )
        db_name, entities, relationships = raw
        try:
            return ExtractedSchema.from_parts(db_name, entities, relationships)
        except (TypeError, ValueError) as exc:
            raise SchemaCapabilityError(
                "schema_invalid_result", False,
                "Schema extractor returned an invalid result", cause=exc,
            ) from None

    async def extract(self, *, timeout_seconds: Optional[float] = None) -> ExtractedSchema:
        """Resolve the URL at the call boundary and extract in a worker thread."""

        _validate_timeout(timeout_seconds)
        try:
            connection_url = self.resolver.resolve(self.connection_ref)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaCapabilityError(
                "schema_connection_resolve_failed", True,
                "Database connection capability could not be resolved", cause=exc,
            ) from None
        if not isinstance(connection_url, str) or not connection_url:
            raise SchemaCapabilityError(
                "schema_connection_resolve_failed", True,
                "Database connection capability could not be resolved",
            )

        operation = asyncio.to_thread(  # pylint: disable=protected-access
            self.loader_class._extract_schema,  # pylint: disable=protected-access
            connection_url,
        )
        try:
            if timeout_seconds is None:
                raw_result = await operation
            else:
                raw_result = await asyncio.wait_for(operation, timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise SchemaCapabilityError(
                "schema_timeout", True,
                "Schema extraction timed out; underlying driver cancellation is not guaranteed",
                cause=exc,
            ) from None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise SchemaCapabilityError(
                "schema_extraction_failed", True,
                "Schema extraction failed", cause=exc,
            ) from None
        return self._normalize_result(raw_result)

    async def extract_all(self, *, timeout_seconds: Optional[float] = None) -> ExtractedSchema:
        """Compatibility alias for callers using the pipeline design name."""

        return await self.extract(timeout_seconds=timeout_seconds)

    async def extract_schema(self, *, timeout_seconds: Optional[float] = None) -> ExtractedSchema:
        """Compatibility alias for callers using an explicit schema name."""

        return await self.extract(timeout_seconds=timeout_seconds)


__all__ = [
    "ExtractedSchema",
    "LoaderSchemaExtractor",
    "SchemaCapabilityError",
    "SchemaExtractor",
]
