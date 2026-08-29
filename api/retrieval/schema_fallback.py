"""Safe schema fallback for retrieval outages.

The vector/graph retriever normally supplies a small, ranked schema slice.
When its provider boundary is unavailable (for example, an embedding request
times out), an opt-in best-effort run may obtain the same structural facts from
the request's database capability.  This module deliberately reuses the
loader's existing schema extractor; it does not infer table or column names
from the user question.

Only bounded table/column rows leave this module.  Connection URLs and raw
provider exceptions remain inside the capability call and are never included
in the result metadata.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from api.config import Config


@dataclass(frozen=True, slots=True)
class SchemaFallbackResult:
    """Budgeted schema rows and safe provenance for a retrieval fallback."""

    tables: tuple[list[Any], ...]
    method: str = "database_metadata"
    truncated: bool = False

    @property
    def table_count(self) -> int:
        return len(self.tables)

    @property
    def column_count(self) -> int:
        return sum(
            len(row[3] or ())
            for row in self.tables
            if isinstance(row, (list, tuple)) and len(row) > 3
        )


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "")[:max(0, limit)]


def _column_row(name: Any, value: Any = None) -> Optional[dict[str, Any]]:
    """Normalize one extractor column while retaining structural facts only."""

    if isinstance(value, Mapping):
        column_name = value.get(
            "columnName",
            value.get("column_name", value.get("name", name)),
        )
        data_type = value.get("dataType", value.get("data_type", value.get("type")))
        key_type = value.get("keyType", value.get("key_type", value.get("key")))
        description = value.get("description", "")
        nullable = value.get("nullable", value.get("null", value.get("is_nullable")))
    else:
        column_name = name if name is not None else value
        data_type = key_type = description = nullable = None
    text_name = _bounded_text(column_name, 256).strip()
    if not text_name:
        return None
    result: dict[str, Any] = {"columnName": text_name}
    if data_type not in (None, ""):
        result["dataType"] = _bounded_text(data_type, 96)
    if key_type not in (None, ""):
        result["keyType"] = _bounded_text(key_type, 64)
    if description not in (None, ""):
        result["description"] = _bounded_text(description, 256)
    if nullable not in (None, ""):
        # Keep the value scalar and bounded.  MySQL loaders use YES/NO while
        # graph rows commonly use a boolean.
        result["nullable"] = nullable if isinstance(nullable, bool) else _bounded_text(nullable, 16)
    return result


def _columns(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        source = list(value.items())
    elif isinstance(value, (list, tuple)):
        source = [(None, item) for item in value]
    else:
        return []
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name, item in source:
        column = _column_row(name, item)
        if column is None:
            continue
        folded = column["columnName"].casefold()
        if folded in seen:
            continue
        seen.add(folded)
        output.append(column)
    return output


def _foreign_keys(value: Any) -> str:
    if value in (None, "", [], (), {}):
        return "Foreign keys: []"
    if isinstance(value, str) and value.startswith("Foreign keys: "):
        return _bounded_text(value, 1_024)
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        encoded = "[]"
    return "Foreign keys: " + _bounded_text(encoded, 1_000)


def _entity_rows(entities: Mapping[Any, Any]) -> list[list[Any]]:
    """Convert a loader ``entities`` mapping into canonical retrieval rows."""

    rows: list[list[Any]] = []
    for raw_name, entity in entities.items():
        name = _bounded_text(raw_name, 256).strip()
        if not name or not isinstance(entity, Mapping):
            continue
        columns = _columns(entity.get("columns", entity.get("column_info", [])))
        # A real table with no visible columns is not useful to SQL generation
        # and is intentionally omitted rather than fabricating a placeholder.
        if not columns:
            continue
        description = _bounded_text(entity.get("description", ""), 512)
        rows.append([
            name,
            description,
            _foreign_keys(entity.get("foreign_keys", entity.get("foreignKeys", []))),
            columns,
        ])
    return rows


def _row(value: Any) -> Optional[list[Any]]:
    """Normalize an already materialized row/TableContext value."""

    if hasattr(value, "table_name"):
        name = getattr(value, "table_name", None)
        columns = _columns(getattr(value, "columns", ()))
        description = getattr(value, "description", "")
        return [
            _bounded_text(name, 256).strip(),
            _bounded_text(description, 512),
            "Foreign keys: []",
            columns,
        ] if name and columns else None
    if not isinstance(value, (list, tuple)) or not value:
        return None
    name = _bounded_text(value[0], 256).strip()
    if not name:
        return None
    description = value[1] if len(value) > 1 else ""
    foreign_keys = value[2] if len(value) > 2 else []
    columns = _columns(value[3] if len(value) > 3 else [])
    if not columns:
        return None
    return [
        name,
        _bounded_text(description, 512),
        _foreign_keys(foreign_keys),
        columns,
    ]


def normalize_schema_source(value: Any) -> list[list[Any]]:
    """Extract real table/column rows from common capability result shapes."""

    if value is None:
        return []
    entities = getattr(value, "entities", None)
    if isinstance(entities, Mapping):
        return _entity_rows(entities)
    if isinstance(value, Mapping):
        if isinstance(value.get("entities"), Mapping):
            return _entity_rows(value["entities"])
        for key in ("tables", "table_rows", "results", "data"):
            if key in value:
                return normalize_schema_source(value[key])
        # A direct table-name -> entity map is also accepted when every value
        # looks like an entity.  It remains metadata supplied by the provider.
        if value and all(isinstance(item, Mapping) for item in value.values()):
            return _entity_rows(value)
        return []
    if isinstance(value, (list, tuple)):
        # Loader extractors return (db_name, entities, relationships).
        if len(value) == 3 and isinstance(value[1], Mapping):
            return _entity_rows(value[1])
        return [row for item in value if (row := _row(item)) is not None]
    tables = getattr(value, "tables", None)
    if tables is not None:
        return normalize_schema_source(tables)
    return []


def _budget(rows: list[list[Any]]) -> tuple[list[list[Any]], bool]:
    """Apply the canonical retrieval budget, with a safe local fallback."""

    # Keep one implementation of the character/column budget.  Importing it
    # lazily avoids making the retrieval service depend on this adapter and
    # keeps the capability boundary usable in small unit-test environments.
    try:
        from .service import _apply_prompt_budget  # pylint: disable=import-outside-toplevel

        budgeted, truncated = _apply_prompt_budget(rows, set())
        return [list(row) for row in budgeted], bool(truncated)
    except Exception:  # pragma: no cover - defensive fallback for optional stores
        limit = max(1, int(getattr(Config, "SCHEMA_MAX_CONTEXT_CHARS", 14_000)))
        maximum = max(1, int(getattr(Config, "SCHEMA_MAX_TABLES", 12)))
        max_columns = max(1, int(getattr(Config, "SCHEMA_MAX_COLUMNS_TOTAL", 120)))
        output: list[list[Any]] = []
        column_count = 0
        for row in rows[:maximum]:
            if column_count >= max_columns:
                break
            compact = [
                row[0],
                "",
                "",
                [{"columnName": row[3][0]["columnName"]}],
            ]
            trial = output + [compact]
            if len(json.dumps(trial, ensure_ascii=False, default=str)) > limit:
                if not output:
                    return [], True
                break
            output.append(compact)
            column_count += 1
        return output, len(rows) > len(output)


def _usable(rows: list[list[Any]]) -> bool:
    return any(
        isinstance(row, (list, tuple))
        and row
        and isinstance(row[3] if len(row) > 3 else None, (list, tuple))
        and any(
            isinstance(column, Mapping)
            and str(column.get("columnName") or "").strip()
            for column in row[3]
        )
        for row in rows
    )


def budget_schema_source(value: Any) -> Optional[SchemaFallbackResult]:
    """Normalize and budget a provider result; return ``None`` if unusable."""

    rows = normalize_schema_source(value)
    if not rows:
        return None
    # Metadata extraction can return an entire database.  Emergency fallback
    # is intentionally bounded before the prompt budget is applied, both to
    # keep latency predictable and to preserve the normal Top-N contract.
    maximum = max(1, int(getattr(Config, "SCHEMA_MAX_TABLES", 12)))
    if len(rows) > maximum:
        rows = rows[:maximum]
        input_truncated = True
    else:
        input_truncated = False
    budgeted, truncated = _budget(rows)
    if not _usable(budgeted):
        return None
    return SchemaFallbackResult(
        tuple(budgeted),
        method="database_metadata",
        truncated=input_truncated or truncated or len(budgeted) < len(rows),
    )


async def _call_provider(provider: Any, state: Any = None, *, timeout_seconds: Optional[float]) -> Any:
    target = provider
    for name in ("extract", "extract_schema", "extract_all", "retrieve", "run"):
        candidate = getattr(provider, name, None)
        if callable(candidate):
            target = candidate
            break
    if not callable(target):
        raise TypeError("schema fallback provider is not callable")
    try:
        parameters = inspect.signature(target).parameters
    except (TypeError, ValueError):
        parameters = {}
    kwargs: dict[str, Any] = {}
    if "state" in parameters:
        kwargs["state"] = state
    if "timeout_seconds" in parameters and timeout_seconds is not None:
        kwargs["timeout_seconds"] = timeout_seconds
    if kwargs:
        result = target(**kwargs)
    elif parameters:
        # A simple injected provider commonly accepts the state positionally.
        result = target(state)
    else:
        result = target()
    if inspect.isawaitable(result):
        return await result
    return result


async def fetch_schema_from_loader(
    loader_class: Any,
    connection_url: str,
    *,
    dialect: Any = None,
    timeout_seconds: Optional[float] = None,
) -> Optional[SchemaFallbackResult]:
    """Extract a real schema through a legacy loader at a private boundary."""

    del dialect  # The loader owns dialect-specific metadata extraction.
    extractor = getattr(loader_class, "_extract_schema", None)
    if not callable(extractor):
        return None
    operation = asyncio.to_thread(extractor, connection_url)
    try:
        raw = await asyncio.wait_for(operation, timeout_seconds) if timeout_seconds else await operation
    except asyncio.CancelledError:
        raise
    except Exception:
        # The caller records only the stable fallback reason; provider details
        # (including URLs embedded in driver exceptions) stay private.
        return None
    return budget_schema_source(raw)


async def fetch_schema_fallback(
    state: Any = None,
    *,
    provider: Any = None,
    timeout_seconds: Optional[float] = None,
) -> Optional[SchemaFallbackResult]:
    """Fetch and budget a schema from an injected provider or V2 bundle."""

    if provider is None:
        bundle = getattr(state, "capability_bundle", None)
        extractor = getattr(bundle, "schema_extractor", None) or getattr(bundle, "schema", None)
        if extractor is not None:
            provider = extractor
        else:
            runner = getattr(bundle, "runner", None)
            loader_class = getattr(runner, "loader_class", None)
            resolver = getattr(runner, "resolver", None)
            connection_ref = getattr(runner, "connection_ref", None)
            if loader_class is None or resolver is None or not connection_ref:
                return None
            try:
                from api.capabilities.schema import LoaderSchemaExtractor  # pylint: disable=import-outside-toplevel

                provider = LoaderSchemaExtractor(
                    loader_class,
                    connection_ref,
                    resolver,
                    getattr(runner, "dialect", None),
                )
            except Exception:
                return None
    try:
        operation = _call_provider(provider, state, timeout_seconds=timeout_seconds)
        raw = (
            await asyncio.wait_for(operation, timeout_seconds)
            if timeout_seconds else await operation
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    return budget_schema_source(raw)


__all__ = [
    "SchemaFallbackResult",
    "budget_schema_source",
    "fetch_schema_fallback",
    "fetch_schema_from_loader",
    "normalize_schema_source",
]
